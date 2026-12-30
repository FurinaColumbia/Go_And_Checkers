"""Batched, owner-aware PUCT for paired M6 evaluations. No updates."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import io
import os
import subprocess

import numpy as np
from ..m3.train import configure,torch,topology
from ..m3.model import Network
from ..m3.pool import Actor,ACTIONS
from ..m3.store import directory
from .registry import snapshot
from .league_logic import REPLY_HASH


class BoardWorker(Actor):
    def __init__(self):
        self.proc=subprocess.Popen(["node",str(Path(__file__).with_name("league_worker.js"))],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=256*1024,
            start_new_session=os.name!="nt",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


class Players:
    def __init__(self,plan):
        self.device=configure(plan["device"])
        self.dtype=torch.float16 if self.device=="cuda" else torch.float32
        self.models={}
        self.layout=topology()
        for key,entry in plan["models"].items():
            tier=entry["tier"]
            path=Path(snapshot(plan["label"],tier,entry)["path"])
            raw=path.read_bytes()
            if sha256(raw).hexdigest()!=entry["sha256"]:
                raise ValueError(f"{key} 权重发生变化")
            data=torch.load(io.BytesIO(raw),map_location="cpu",weights_only=True)
            if data["tier"]!=tier or data["step"]!=entry["step"]:
                raise ValueError(f"{key} 权重档位或步数不符")
            model=Network(self.layout,tier).eval().requires_grad_(False)
            model.load_state_dict(data["net"])
            if entry["parameters"]!=sum(p.numel() for p in model.parameters()):
                raise ValueError(f"{key} 参数量不符")
            self.models[key]=model.to(device=self.device,dtype=self.dtype)

    @torch.inference_mode()
    def predict(self,x,owners,ids):
        # Keep order within each model stable across actor counts and resumes.
        # All models share one upload and one download per set of leaves.
        order=sorted(range(len(ids)),key=lambda i:(owners[i],ids[i]))
        h=torch.as_tensor(x[order],device=self.device,dtype=self.dtype)
        output=[]
        start=0
        while start<len(order):
            key=owners[order[start]]
            end=start+1
            while end<len(order) and owners[order[end]]==key:
                end+=1
            logits,value=self.models[key](h[start:end],auxiliary=False)
            output.append(torch.cat([logits,value[:,None]],1))
            start=end
        rows=torch.cat(output,0).float().cpu().numpy()
        if rows.shape!=(len(order),ACTIONS+1) or not np.isfinite(rows).all():
            raise ValueError("无效评估值")
        result=np.empty_like(rows)
        result[order]=rows
        return result


class Batch:
    """An unfinished tick is retried from the last complete set of prefixes."""
    def __init__(self,plan,players,rows,workers):
        self.stack=ExitStack()
        self.players=players
        self.live={g["id"]:g for g in rows if g["summary"] is None}
        self.work=[]
        try:
            count=min(workers,len(self.live))
            for i in range(count):
                actor=BoardWorker()
                self.stack.callback(actor.close)
                actor.send("reset",games=list(self.live.values())[i::count],
                           config={k:plan[k] for k in ("maxTurns","simulations")})
                self.work.append(actor)
            for a in self.work:
                if not a.receive()[0]["ok"]:
                    raise RuntimeError("对弈进程初始化失败")
        except BaseException:
            self.stack.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.stack.close()

    def tick(self):
        waiting=self.work
        for a in waiting:
            a.send("tick")
        moves=[]
        next_work=[]
        leaves=0
        while waiting:
            active,parts,owners,ids=[],[],[],[]
            for a in waiting:
                h,buf=a.receive()
                if h["kind"]=="moved":
                    moves.extend(h["moves"])
                    if any(g["summary"] is None for g in h["moves"]):
                        next_work.append(a)
                elif h["kind"]=="leaf":
                    active.append(a)
                    owners.extend(h["owners"])
                    ids.extend(h["ids"])
                    parts.append(np.frombuffer(buf,dtype="<f4").reshape(len(h["ids"]),14,121))
                else:
                    raise RuntimeError("意外的对弈消息")
            waiting=active
            if parts:
                leaves+=len(ids)
                y=self.players.predict(np.concatenate(parts),owners,ids)
                off=0
                for a,part in zip(active,parts,strict=True):
                    a.send("predict",y[off:off+len(part)])
                    off+=len(part)
        if len(moves)!=len(self.live) or {m["id"] for m in moves}!=set(self.live):
            raise RuntimeError("对弈批次缺少回应或发生重复")
        for m in moves:
            g=self.live[m["id"]]
            g["actions"].append(m["action"])
            if m["summary"] is not None:
                g["summary"]=m["summary"]
                del self.live[g["id"]]
        self.work=next_work
        return leaves


# Once frozen with a challenge, this exact M4/M5 diagnostic remains independent
# of the M5 exam. It is the same held split used by prior promotion gates.
def reply_bytes(label):
    for folder in (directory(label)/"assets",directory(label)/"models",directory(label),directory("Terra-M5-03"),directory("Terra-M5-02"),
                   directory("Luna-M5-01"),directory("Terra-M5-01")):
        p=folder/"reply.npz"
        if p.is_file() and sha256(p.read_bytes()).hexdigest()==REPLY_HASH:
            return p.read_bytes()
    raise ValueError("缺少有效的晋级保留集 assets/reply.npz，无法选拔")


def reply_probe(players,keys,raw):
    if sha256(raw).hexdigest()!=REPLY_HASH:
        raise ValueError("跟停题保护集已改变")
    with np.load(io.BytesIO(raw),allow_pickle=False) as z:
        x,y,held,mask=(z[k] for k in ("x","y","held","mask"))
    seen=set()
    ids=[]
    transforms=np.array([s["points"] for s in players.layout["symmetries"]])
    boards=(x[:,0]+2*x[:,1]).astype(np.uint8)
    for i in np.argsort(held,kind="stable"):
        sig=min(boards[i,p].tobytes() for p in transforms)
        if held[i] and sig not in seen:
            ids.append(i)
        seen.add(sig)
    ids.sort()
    target=y[ids]
    legal=mask[ids]
    if (not legal[:,1279].all() or legal[:,1280].any() or np.any(legal.sum(1)<2)
            or not np.all(x[ids,13]==1) or len(ids)!=1220 or int(target.sum())!=979):
        raise ValueError("跟停题标签数量或条件有误")
    result={}
    for key in keys:
        scores=[]
        for i in range(0,len(ids),64):
            part=ids[i:i+64]
            scores.append(players.predict(x[part],[key]*len(part),part)[:,:1281])
        choice=np.argmax(np.where(legal,np.concatenate(scores),-np.inf),axis=1)
        passed=choice==1279
        result[key]=dict(winReplies=int(target.sum()),winTaken=int((target & passed).sum()),
                         loseReplies=int((~target).sum()),loseTaken=int((~target & passed).sum()),
                         choiceHash=sha256(choice.astype("<i4").tobytes()).hexdigest())
    return result
