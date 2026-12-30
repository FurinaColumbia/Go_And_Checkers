"""Balanced pass supervision and slow-moving inference weights."""
import copy
import json
from pathlib import Path
import subprocess

import numpy as np
import torch
import torch.nn.functional as F

from ..m3.learner import Learner


def curriculum(store):
    cfg = store.config
    n = cfg["m4"]["parentGames"]
    start = max(0, n-min(cfg["window"],256))
    records = []
    for r in store.db.execute("SELECT id,record FROM games WHERE id>=? AND id<? ORDER BY id",(start,n)):
        records.append(dict(id=r[0],actions=json.loads(r[1])["actions"],held=(r[0]-start)%6 == 0))
    if len(records) != n-start:
        raise ValueError("收官训练缺少原始自我对局")
    data = json.dumps(dict(records=records,maxTurns=cfg["maxTurns"])).encode()
    out = subprocess.check_output(["node",str(Path(__file__).with_name("curriculum.js"))],input=data)
    a = np.frombuffer(out,dtype="<f4").reshape(-1,2+14*121+1281)
    h, y = a[:,0].astype(bool), a[:,1].astype(bool)
    x = a[:,2:2+14*121].reshape(-1,14,121)
    mask = a[:,2+14*121:].astype(bool)
    if not np.all(x[:,13] == 1) or not np.all(mask[:,1279]) or np.any(mask[:,1280]):
        raise ValueError("收官样本与停着语义不一致")
    return x, mask, y, h


class EndgameLearner(Learner):
    def __init__(self, config, topology, device):
        super().__init__(config,topology,device)
        self.ema = copy.deepcopy(self.net).eval().requires_grad_(False)

    def inference_net(self):
        return self.ema

    def prepare(self, store):
        self.x, self.mask, self.y, held = curriculum(store)
        self.positive = np.flatnonzero(~held & self.y)
        self.negative = np.flatnonzero(~held & ~self.y)
        self.validation = np.flatnonzero(held)
        if not len(self.positive) or not len(self.negative):
            raise ValueError("原始对局未提供足够的跟停正负样本")

    def endgame_loss(self):
        # A losing pass says nothing about which OTHER action is best or
        # who eventually wins. Only teach the binary decision in that case.
        k = max(1, self.cfg["batch"]//8)
        idx = np.concatenate([self.rng.choice(group,k) for group in (self.positive,self.negative)])
        t = self.rng.integers(12,size=2*k)
        planes = np.take_along_axis(self.x[idx], self.replay.point_map[t,None,:], axis=2)
        mask = np.take_along_axis(self.mask[idx], self.replay.action_map[t], axis=1)
        mask[:,1279] = False
        x, alternatives, target = (torch.from_numpy(a).to(self.device)
                                   for a in (planes,mask,self.y[idx].astype(np.float32)))
        logits, value = self.net(x, auxiliary=False)
        other = logits.masked_fill(~alternatives,-1.e9)
        rest = torch.logsumexp(other,dim=1)
        if "rankFrom" in self.cfg["m4"]:
            # With many moves a losing pass can have low probability and
            # still be the modal action. Penalise it against the best single
            # alternative. Do not teach an arbitrary alternative as correct.
            floor = other[k:].amax(dim=1).detach()-1.25
            rest = torch.cat((rest[:k],floor))
        decision = F.binary_cross_entropy_with_logits(logits[:,1279]-rest,target)
        return self.cfg["m4"]["passWeight"]*(decision+.25*F.mse_loss(value[:k],torch.ones_like(value[:k])))

    def update(self):
        losses = super().update()
        if losses is not None:
            with torch.no_grad():
                torch._foreach_lerp_(list(self.ema.parameters()),list(self.net.parameters()),
                                     1-self.cfg["m4"]["emaDecay"])
        return losses

    def probe(self):
        # No search or rule intervention here. Held-out whole self-play games
        # are diagnostic only. The actual arena is kept outside this dataset.
        ids = self.validation
        passes = []
        for start in range(0,len(ids),128):
            idx = ids[start:start+128]
            logits = self.predict(self.x[idx])[:,:1281]
            passes.extend(np.argmax(np.where(self.mask[idx],logits,-np.inf),axis=1)==1279)
        y = self.y[ids]
        chosen = np.asarray(passes,dtype=bool)
        return dict(winReplies=int(y.sum()),winTaken=int((y & chosen).sum()),
                    loseReplies=int((~y).sum()),loseTaken=int((~y & chosen).sum()))
