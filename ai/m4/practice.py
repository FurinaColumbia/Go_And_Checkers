"""Joint policy learning from frozen opponents and local tactical comparisons."""
import copy
import hashlib
import io

import numpy as np
import torch
import torch.nn.functional as F

from .learn import EndgameLearner


def read_asset(store,name):
    blob=(store.path/name).read_bytes()
    if hashlib.sha256(blob).hexdigest()!=store.config["practice"]["files"][name]:
        raise ValueError("混合训练文件校验失败 "+name)
    return io.BytesIO(blob)


class PracticeLearner(EndgameLearner):
    def prepare(self,store):
        super().prepare(store)
        self.teachers={}
        for step in sorted(set(self.cfg["practice"]["schedule"])):
            blob=read_asset(store,f'{self.cfg["tier"]}-step{step}.pt')
            frozen=torch.load(blob,map_location="cpu",weights_only=True)
            if frozen["step"]!=step or frozen["tier"]!=self.cfg["tier"]:
                raise ValueError("历史模型档位或步数不符")
            teacher=copy.deepcopy(self.actor)
            teacher.load_state_dict(frozen["net"])
            self.teachers[step]=teacher.eval().requires_grad_(False)
        with np.load(read_asset(store,"drills.npz"),allow_pickle=False) as rows:
            self.drills={k:rows[k] for k in rows.files}
        d=self.drills
        self.defense_ids=np.flatnonzero(~d["held"] & ~d["isPass"])
        self.pass_ids=np.flatnonzero(~d["held"] & d["isPass"])
        if (not self.defense_ids.size or not self.pass_ids.size or np.any(d["safe"] & d["bad"])
                or not d["safe"].any(axis=1).all() or not d["bad"].any(axis=1).all()):
            raise ValueError("保气及主动停着样本错误")
        if self.cfg.get("closing"):
            from .conversion import Conversion
            self.conversion=Conversion(read_asset(store,"closing.npz"))
        if self.cfg.get("recovery"):
            from .recovery import Recovery
            self.recovery=Recovery(read_asset(store,"recovery.npz"))

    @torch.inference_mode()
    def predict(self,x,teachers=None):
        if teachers is None or not any(teachers):
            return super().predict(x)
        steps=np.asarray(teachers)
        if steps.shape!=(len(x),):
            raise ValueError("推理分组长度错误")
        out=np.empty((len(x),1282),dtype=np.float32)
        for step in np.unique(steps):
            idx=np.flatnonzero(steps==step)
            net=self.teachers[int(step)] if step else self.actor
            h=torch.from_numpy(x[idx]).to(self.device,dtype=torch.float16 if self.cuda else torch.float32)
            logits,value=net(h,auxiliary=False)
            out[idx]=torch.cat([logits,value[:,None]],dim=1).cpu().numpy()
        return out

    def endgame_loss(self):
        reply=super().endgame_loss()
        k=max(1,self.cfg["batch"]//8)
        idx=np.concatenate([self.rng.choice(group,k) for group in (self.defense_ids,self.pass_ids)])
        t=self.rng.integers(12,size=2*k)
        d=self.drills
        x=np.take_along_axis(d["x"][idx],self.replay.point_map[t,None,:],axis=2)
        good,bad=(torch.from_numpy(np.take_along_axis(d[key][idx],self.replay.action_map[t],axis=1))
                  .to(self.device) for key in ("safe","bad"))
        logits,_=self.net(torch.from_numpy(x).to(self.device),auxiliary=False)
        safe=logits.masked_fill(~good,-1.e9)
        risk=logits.masked_fill(~bad,-1.e9)
        # Compare classes of moves. A single safe alternative is not a
        # verified winning move and must not become a one-hot policy target.
        gap=risk.amax(1)-safe.amax(1).detach()
        mass=torch.logsumexp(risk,1)-torch.logsumexp(safe,1)
        penalty=F.softplus(gap+1.5)+.25*F.softplus(mass+1.)
        loss=.70*reply+.30*penalty[:k].mean()+.14*penalty[k:].mean()
        if self.cfg.get("closing"):
            loss=loss+self.conversion.loss(self)
        if self.cfg.get("recovery"):
            loss=loss+self.recovery.loss(self)
        return loss

    def probe(self):
        metrics=super().probe()
        d=self.drills
        for kind,tag in ((False,"defense"),(True,"firstPass")):
            ids=np.flatnonzero(d["held"] & (d["isPass"]==kind))
            errors=0
            for start in range(0,len(ids),96):
                idx=ids[start:start+96]
                pred=self.predict(d["x"][idx])[:,:1281]
                bad=np.where(d["bad"][idx],pred,-np.inf).max(1)
                good=np.where(d["safe"][idx],pred,-np.inf).max(1)
                errors+=int(np.count_nonzero(bad>=good))
            metrics[tag+"Tests"]=len(ids)
            metrics[tag+"Errors"]=errors
        if self.cfg.get("closing"):
            metrics.update(self.conversion.probe(self))
        if self.cfg.get("recovery"):
            metrics.update(self.recovery.probe(self))
        return metrics

    def count_match(self,wave,row,arrays):
        key=str(row["teacher"])
        stats=wave.setdefault("matches",{}).setdefault(key,dict(games=0,black=0,white=0,
                  wins=0,losses=0,draws=0,studentActions=0,teacherActions=0,firstPasses=0))
        stats["games"]+=1
        x,_,_,players=arrays
        if row["teacher"]:
            student=row["student"]
            stats["black" if student==1 else "white"]+=1
            winner=row["summary"]["winner"]
            stats["draws" if not winner else "wins" if winner==student else "losses"]+=1
            mine=players==student
        else:
            mine=np.ones(len(players),bool)
        stats["studentActions"]+=int(mine.sum())
        stats["teacherActions"]+=int((~mine).sum())
        stats["firstPasses"]+=int(np.count_nonzero(mine & (np.asarray(row["actions"])==1279) & (x[:,13,0]==0)))
