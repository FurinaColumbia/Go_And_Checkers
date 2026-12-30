"""Emergency contrast plus policy replay. No changes to inference or legal moves."""
import numpy as np
import torch
import torch.nn.functional as F


class Focus:
    def __init__(self,stream):
        with np.load(stream,allow_pickle=False) as z:
            self.x,self.mask,self.good,self.bad=(z[k] for k in ("x","mask","good","bad"))
            self.kind,self.side,self.held,self.actual=(z[k] for k in ("kind","side","held","actual"))
            self.urgent,self.event=z["urgent"],z["event"]
            visits=z["counts"]
        save,white,rally=[self.kind==i for i in range(3)]
        a=np.arange(len(save))
        if (not (save|white|rally).all() or not np.isin(self.side,[1,2]).all() or
                not np.all(self.side[white]==2) or not np.isfinite(self.x).all() or
                not np.array_equal(save,self.good.any(1)) or not np.array_equal(save,self.bad.any(1)) or
                np.any((self.good|self.bad|(visits>0)) & ~self.mask) or np.any(self.good & self.bad) or
                np.any(self.good[:,1279]) or not visits[a,self.actual].all() or
                np.any((self.urgent|self.event)&~save)):
            raise ValueError("即时防守或中盘样本校验失败")
        self.policy=visits.astype(np.float32)
        self.policy/=self.policy.sum(1,keepdims=True)
        # The played move is evidence from a successful trajectory, not a solver label.
        self.policy*=.65
        self.policy[a,self.actual]+=.35
        self.groups=[np.flatnonzero(g & ~self.held) for g in (
            save,self.urgent,self.event,white,rally&(self.side==1),rally&(self.side==2))]
        self.tests=[np.flatnonzero(g & self.held) for g in (save,white,rally)]
        if any(len(g)==0 for g in self.groups+self.tests):
            raise ValueError("专项子集为空")

    def loss(self,learner):
        rng=learner.rng
        cfg=learner.cfg["focus53"]
        k=max(1,learner.cfg["batch"]//16)
        rows=np.concatenate([rng.choice(group,k*n) for group,n in zip(self.groups,[2,1,1,3,1,2],strict=True)])
        t=rng.integers(12,size=len(rows))
        pos=learner.replay.point_map[t]
        perm=learner.replay.action_map[t]
        features=np.take_along_axis(self.x[rows],pos[:,None,:],axis=2)
        x=torch.from_numpy(features).to(learner.device)
        def transform(arr,part):
            return torch.from_numpy(np.take_along_axis(arr[rows[part]],perm[part],axis=1)).to(learner.device)
        logits,_=learner.net(x,auxiliary=False)
        left=slice(0,4*k)
        right=slice(4*k,None)
        good=logits[left].masked_fill(~transform(self.good,left),-1.e9)
        bad=logits[left].masked_fill(~transform(self.bad,left),-1.e9)
        gap=bad.amax(1)-good.amax(1).detach()
        mass=torch.logsumexp(bad,1)-torch.logsumexp(good,1)
        risk=(F.softplus(gap+2.)+.5*F.softplus(mass+1.2)).mean()
        p=F.log_softmax(logits[right].masked_fill(~transform(self.mask,right),-1.e9),dim=1)
        policy=-(transform(self.policy,right)*p).sum(1)
        # Never shift value or territory predictions toward wins on this success-only sample.
        return cfg["immediate"]*risk+cfg["white"]*policy[:3*k].mean()+cfg["rally"]*policy[3*k:].mean()

    def probe(self,learner):
        results={}
        for name,idx in zip(("instant","whiteTrajectory","rally"),self.tests,strict=True):
            logits=np.concatenate([learner.predict(self.x[idx[i:i+96]])[:,:1281] for i in range(0,len(idx),96)])
            top=np.where(self.mask[idx],logits,-np.inf).argmax(1)
            results[name+"Cases"]=len(idx)
            if name=="instant":
                results["instantErrors"]=int(self.bad[idx,top].sum())
                results["urgentErrors"]=int((self.bad[idx,top]&self.urgent[idx]).sum())
            else:
                results[name+"Agreement"]=int((self.actual[idx]==top).sum())
        return results
