"""Additional supervised objectives for the Terra continuation. No runtime rules."""
import numpy as np
import torch
import torch.nn.functional as F
from ..m4.practice import read_asset
from .learner import Student


class Lessons:
    def __init__(self,stream):
        with np.load(stream,allow_pickle=False) as z:
            self.x=z["x"]
            self.mask=z["mask"]
            self.good=z["good"]
            self.bad=z["bad"]
            self.targets=z["targets"]
            self.exact=z["exact"]
            self.held=z["held"]
            self.critical=z["critical"]
            self.event=z["event"]
        e,h=self.exact,self.held
        self.standard=np.flatnonzero(e & ~h & ~self.critical)
        self.stakes=np.flatnonzero(e & ~h & self.critical)
        self.traps=np.flatnonzero(~e & ~h)
        self.actual=np.flatnonzero(~e & ~h & self.event)
        self.solved=np.flatnonzero(e & h)
        self.risky=np.flatnonzero(~e & h)
        scores=self.targets[e]
        optimal=scores==scores.max(1,keepdims=True)
        critical=(scores.max(1)>0)&((scores<=0)&self.mask[e]).any(1)
        if (not all(len(group) for group in (self.standard,self.stakes,self.traps,self.actual,self.solved,self.risky))
                or not self.good.any(1).all() or np.any(self.bad & self.good)
                or np.any((self.good|self.bad)&~self.mask)
                or not np.array_equal(self.bad.any(1),~e)
                or not np.array_equal(self.targets!=-127,self.mask&e[:,None])
                or np.any(abs(scores.astype(np.int16)[self.mask[e]])>121)
                or not np.array_equal(optimal,self.good[e])
                or not np.array_equal(critical,self.critical[e]) or self.critical[~e].any()
                or self.good[~e,1279].any()):
            raise ValueError("专项标签、掩码或分组有误")

    def loss(self,learner):
        rng=learner.rng
        k=max(1,learner.cfg["batch"]//16)
        # Stratify rare win-or-lose positions, including jump stop decisions.
        rows=np.concatenate([rng.choice(group,n*k) for group,n in
             [(self.standard,3),(self.stakes,1),(self.traps,2),(self.actual,1)]])
        transform=rng.integers(12,size=len(rows))
        points=learner.replay.point_map[transform]
        actions=learner.replay.action_map[transform]
        x=torch.from_numpy(np.take_along_axis(self.x[rows],points[:,None,:],axis=2)).to(learner.device)
        legal,good,bad,label=(torch.from_numpy(np.take_along_axis(a[rows],actions,axis=1)).to(learner.device)
                               for a in (self.mask,self.good,self.bad,self.targets))
        logits,value,margin,_=learner.net(x)
        n=4*k
        # Each solver label is from the perspective of the player to move.
        # Reward total probability on all equally optimal decisions.
        score=label[:n].float()
        best=score.max(1).values
        policy=logits[:n].masked_fill(~legal[:n],-1.e9)
        optimal=policy.masked_fill(~good[:n],-1.e9)
        nll=torch.logsumexp(policy,1)-torch.logsumexp(optimal,1)
        regret=(best[:,None]-score).clamp(0,12)/12
        cost=(policy.softmax(1)*regret).sum(1)
        exact=(nll+.45*cost).mean()+.38*F.mse_loss(value[:n],best.sign())+.45*F.mse_loss(margin[:n],best/121)
        # A forced capture is not proof of a lost game. Supply ONLY a local
        # ranking objective, never a fabricated winner or territory target.
        save=logits[n:].masked_fill(~good[n:],-1.e9)
        trap=logits[n:].masked_fill(~bad[n:],-1.e9)
        gap=trap.amax(1)-save.amax(1).detach()
        mass=torch.logsumexp(trap,1)-torch.logsumexp(save,1)
        contrast=F.softplus(gap+1.8).mean()+.45*F.softplus(mass+1.).mean()
        cfg=learner.cfg["lessons"]
        return cfg["exactWeight"]*exact+cfg["trapWeight"]*contrast

    def probe(self,learner):
        def pick(indices):
            y=np.concatenate([learner.predict(self.x[indices[j:j+96]]) for j in range(0,len(indices),96)])
            return np.where(self.mask[indices],y[:,:1281],-np.inf).argmax(1),y[:,-1]
        idx=self.solved
        top,v=pick(idx)
        best=self.targets[idx].max(1).astype(int)
        got=self.targets[idx,top].astype(int)
        select=self.critical[idx]
        trap=self.risky
        alt,_=pick(trap)
        return dict(solvedCases=len(idx),solvedOptimal=int((got==best).sum()),
                    solvedCost=int((best-got).sum()),solvedCritical=int(select.sum()),
                    solvedWon=int((got[select]>0).sum()),solvedValue=float(np.mean((v-np.sign(best))**2)),
                    pairedCases=len(trap),pairedErrors=int(self.bad[trap,alt].sum()),
                    pairedGood=int(self.good[trap,alt].sum()))


class ContinuingStudent(Student):
    def prepare(self,store):
        super().prepare(store)
        self.lessons=Lessons(read_asset(store,"lessons.npz"))
        if self.cfg.get("focus53"):
            from .focus import Focus
            self.focus=Focus(read_asset(store,"focus.npz"))

    def endgame_loss(self):
        loss=super().endgame_loss()+self.lessons.loss(self)
        return loss+self.focus.loss(self) if self.cfg.get("focus53") else loss

    def probe(self):
        metrics=dict(super().probe(),**self.lessons.probe(self))
        if self.cfg.get("focus53"):
            metrics.update(self.focus.probe(self))
        return metrics

