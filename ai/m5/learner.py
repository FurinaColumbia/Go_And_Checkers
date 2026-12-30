"""Matched historical replay, policy/value distillation and independent RL."""
import hashlib
import io
import numpy as np
from ..m3.train import torch
from ..m3.model import Network
from ..m4.conversion import Conversion
from ..m4.practice import PracticeLearner,read_asset
from ..m4.recovery import Recovery


class Student(PracticeLearner):
    def __init__(self,cfg,topology,device):
        super().__init__(cfg,topology,device)
        self.layout=topology
        self.distilling=False

    def prepare(self,store):
        cfg=self.cfg
        spec=cfg["m5"]
        init=(store.path/f'{cfg["tier"]}-step0.pt').read_bytes()
        if hashlib.sha256(init).hexdigest()!=spec["initial"]:
            raise ValueError("初始权重已变更")
        frozen=torch.load(io.BytesIO(init),map_location="cpu",weights_only=True)
        self.net.load_state_dict(frozen["net"])
        self.ema.load_state_dict(frozen["net"])
        self.refresh()
        self.teachers={}
        for step in spec["opponents"]:
            weights=torch.load(read_asset(store,f"Luna-step{step}.pt"),map_location="cpu",weights_only=True)
            if weights["tier"]!="Luna" or weights["step"]!=step:
                raise ValueError("历史对手档位或步数错误")
            model=Network(self.layout,"Luna")
            model.load_state_dict(weights["net"])
            if self.cuda:
                model.half()
            self.teachers[step]=model.to(self.device).eval().requires_grad_(False)
        with np.load(read_asset(store,"reply.npz"),allow_pickle=False) as z:
            self.x,self.mask,self.y,held=(z[k] for k in ("x","mask","y","held"))
        self.validation=np.flatnonzero(held)
        self.positive=np.flatnonzero(~held & self.y)
        self.negative=np.flatnonzero(~held & ~self.y)
        with np.load(read_asset(store,"drills.npz"),allow_pickle=False) as z:
            self.drills={k:z[k] for k in z.files}
        d=self.drills
        self.defense_ids=np.flatnonzero(~d["held"] & ~d["isPass"])
        self.pass_ids=np.flatnonzero(~d["held"] & d["isPass"])
        self.conversion=Conversion(read_asset(store,"closing.npz"))
        self.recovery=Recovery(read_asset(store,"recovery.npz"))
        self._sample=self.replay.sample
        self.replay.sample=self.sample

    def sample(self,rng,n):
        x,pi,mask,labels=self._sample(rng,n)
        if self.distilling:
            # Keep real scores and ownership. Teacher is frozen, including
            # in the Luna control, and no held-out question is a source.
            alpha=self.cfg["m5"]["distill"]
            predictions=self.predict(x,[self.cfg["m5"]["sourceStep"]]*n)
            logits=torch.from_numpy(predictions[:,:-1])
            prior=logits.masked_fill(~torch.from_numpy(mask),-torch.inf).softmax(1).numpy()
            pi*=1-alpha
            pi+=alpha*prior
            labels[:,0]=(1-alpha)*labels[:,0]+alpha*predictions[:,-1]
        return x,pi,mask,labels

