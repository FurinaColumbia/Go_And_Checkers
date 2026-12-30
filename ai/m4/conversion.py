"""Auxiliary training on advantageous late positions, with a fixed game split."""
import numpy as np
import torch
import torch.nn.functional as F


class Conversion:
    def __init__(self,stream):
        with np.load(stream,allow_pickle=False) as z:
            self.x,self.mask,self.safe,self.top,self.held,self.margin,self.games=(
                z[k] for k in ("x","legal","safe","preferred","held","margin","games"))
        self.ids=np.flatnonzero(~self.held)
        self.large=np.flatnonzero((~self.held)&(self.margin>=25))
        self.test=np.flatnonzero(self.held)
        if (not self.large.size or not self.test.size or np.any(self.top&~self.safe)
                or np.any(self.safe&~self.mask[:,:121]) or not self.top.any(1).all()
                or not self.mask[:,1279].all() or self.x[:,13].any()
                or np.intersect1d(self.games[self.ids],self.games[self.test]).size):
            raise ValueError("收官题划分或动作掩码不一致")

    def loss(self,learner):
        k=max(1,learner.cfg["batch"]//8)
        rng=learner.rng
        idx=np.concatenate((rng.choice(self.ids,k),rng.choice(self.large,k)))
        transform=rng.integers(12,size=len(idx))
        points=learner.replay.point_map[transform]
        actions=learner.replay.action_map[transform]
        x,legal,safe,top=[torch.from_numpy(a).to(learner.device) for a in (
            np.take_along_axis(self.x[idx],points[:,None,:],axis=2),
            np.take_along_axis(self.mask[idx],actions,axis=1),
            np.take_along_axis(self.safe[idx],points,axis=1),
            np.take_along_axis(self.top[idx],points,axis=1))]
        logits,_=learner.net(x,auxiliary=False)
        # Set-valued labels: no individual point is assumed to be a forced win.
        stones=logits[:,:121]
        good=stones.masked_fill(~safe,-1.e9)
        pressure=stones.masked_fill(~top,-1.e9)
        all_mass=torch.logsumexp(logits.masked_fill(~legal,-1.e9),dim=1)
        safe_mass=torch.logsumexp(good,dim=1)
        best_mass=torch.logsumexp(pressure,dim=1)
        delay=F.softplus(logits[:,1279]-good.amax(1).detach()+3.)
        return (.28*delay+.12*(all_mass-safe_mass)+.035*(safe_mass-best_mass)).mean()

    def probe(self,learner):
        errors=gains=0
        for begin in range(0,len(self.test),96):
            idx=self.test[begin:begin+96]
            logits=learner.predict(self.x[idx])[:,:1281]
            chosen=np.where(self.mask[idx],logits,-np.inf).argmax(1)
            errors+=int((chosen==1279).sum())
            gains+=int(((chosen<121)&self.safe[idx,np.minimum(chosen,120)]).sum())
        return dict(closeCases=len(self.test),closePasses=errors,closeGains=gains)
