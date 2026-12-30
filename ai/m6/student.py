"""M6 multi-task learner. The complete search distribution and real outcome stay primary."""
import io
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile
import numpy as np
from ..m3.train import torch
import torch.nn.functional as F
from ..m3.learner import Replay, unpack
from ..m4.practice import PracticeLearner, read_asset
from ..m4.starts import sample_count
from ..m5.study import Lessons
from ..m5.focus import Focus
from .bootstrap import model_from_entry


class Rescues:
    def __init__(self, stream):
        with np.load(stream, allow_pickle=False) as d:
            self.x, self.good, self.bad, self.mask = (d[k] for k in ("x", "good", "bad", "mask"))
            held = d["held"]
            self.validation = np.flatnonzero(held)
            self.groups = [np.flatnonzero(~held & tag) for tag in (d["white"], d["events"], ~held)]
        if (not len(self.validation) or not all(len(g) for g in self.groups)
                or np.any((self.good | self.bad) & ~self.mask) or np.any(self.good & self.bad)
                or not self.good.any(1).all() or not self.bad.any(1).all()):
            raise ValueError("中型棋群专项标签有误")

    def loss(self, learner):
        k = max(1, learner.cfg["batch"] // 12)
        ids = np.concatenate([learner.rng.choice(g,k) for g in self.groups])
        t = learner.rng.integers(12, size=len(ids))
        coords, actions = learner.replay.point_map[t], learner.replay.action_map[t]
        x = np.take_along_axis(self.x[ids], coords[:,None,:], 2)
        safe, bad = (torch.from_numpy(np.take_along_axis(a[ids], actions, 1)).to(learner.device)
                     for a in (self.good, self.bad))
        logits, _ = learner.net(torch.from_numpy(x).to(learner.device), auxiliary=False)
        yes = logits.masked_fill(~safe, -1.e9)
        no = logits.masked_fill(~bad, -1.e9)
        return (F.softplus(no.amax(1) - yes.amax(1).detach() + 1.4)
                + .33 * F.softplus(torch.logsumexp(no,1) - torch.logsumexp(yes,1) + .8)).mean()

    def probe(self, learner):
        ids = self.validation
        scores = np.concatenate([learner.predict(self.x[ids[i:i+64]])[:,:1281] for i in range(0,len(ids),64)])
        moves = np.where(self.mask[ids], scores, -np.inf).argmax(1)
        return dict(mediumErrors=int(self.bad[ids,moves].sum()), mediumCases=len(ids))


class Student(PracticeLearner):
    def __init__(self, cfg, layout, device, assets, origin, mentor, state):
        super().__init__(cfg, layout, device)
        # The curriculum and all opponent snapshots are immutable for this slot.
        store = SimpleNamespace(config=cfg, path=assets)
        from ..m4.conversion import Conversion
        from ..m4.recovery import Recovery
        with np.load(read_asset(store, "reply.npz"), allow_pickle=False) as z:
            self.x,self.mask,self.y,held = (z[k] for k in ("x","mask","y","held"))
        self.validation = np.flatnonzero(held)
        self.positive = np.flatnonzero(~held & self.y)
        self.negative = np.flatnonzero(~held & ~self.y)
        with np.load(read_asset(store, "drills.npz"), allow_pickle=False) as z:
            self.drills = {k:z[k] for k in z.files}
        d = self.drills
        self.defense_ids = np.flatnonzero(~d["held"] & ~d["isPass"])
        self.pass_ids = np.flatnonzero(~d["held"] & d["isPass"])
        self.conversion = Conversion(read_asset(store,"closing.npz"))
        self.recovery = Recovery(read_asset(store,"recovery.npz"))
        self.lessons = Lessons(read_asset(store, "lessons.npz"))
        self.focus = Focus(read_asset(store, "focus.npz"))
        self.rescues = Rescues(read_asset(store, "medium.npz"))
        self.recent = Replay(cfg["actors"], layout)
        if not state:
            model = model_from_entry(layout, origin)
            self.net.load_state_dict(model.state_dict())
            self.ema.load_state_dict(model.state_dict())
            self.refresh()
        teacher = model_from_entry(layout, mentor)
        teacher.requires_grad_(False)
        self.teachers = {1: (teacher.half() if self.cuda else teacher).to(device).eval()}
        self._sample = self.replay.sample
        self.replay.sample = self.sample
        self.distilled = 0
        self.examples = 0
        if state:
            self.restore(state)

    def fill(self, db, assets, end, first, count):
        # All players see the same shared history as of the start of their
        # cycle. The additional live slice belongs to this student alone.
        need = max(0, self.cfg["window"] - end)
        if need:
            with zipfile.ZipFile(assets / "seed.zip") as src:
                seed = json.loads(src.read("index.json"))
                for i in range(max(0,len(seed)-need), len(seed)):
                    g = seed[i]
                    self.replay.add(g,unpack(src.read(str(i)),sample_count(g)))
        for start,stop,target in [(max(0,end-self.cfg["window"]),end,self.replay),
                                  (first,first+count,self.recent)]:
            n = 0
            for idx,row,b in db.execute("SELECT id,record,samples FROM games WHERE id>=? AND id<? ORDER BY id",
                                        (start,stop)):
                if start+n != idx:
                    raise RuntimeError("共享经验缺少棋局")
                g = json.loads(row)
                target.add(g,unpack(b,sample_count(g)))
                n += 1
            if n != stop-start:
                raise RuntimeError("经验窗口记录不完整")

    def sample(self, rng, n):
        if self.recent.window:
            # Exactly half of each reinforcement batch is from this player's new games.
            a,b = self._sample(rng,n//2), self.recent.sample(rng,n-n//2)
            x,pi,legal,y = (np.concatenate([u,v]) for u,v in zip(a,b,strict=True))
        else:
            x,pi,legal,y = self._sample(rng,n)
        # Filter disagreement before soft policy distillation. Never turn a
        # selected winning example or a teacher's scalar into a value target.
        logits = torch.from_numpy(self.predict(x,[1]*n)[:,:-1])
        soft = (logits.masked_fill(~torch.from_numpy(legal), -torch.inf) / 1.15).softmax(1).numpy()
        agree = ((pi>0)*soft).sum(1) >= .30
        alpha = self.cfg["distill"]
        pi[agree] = (1-alpha)*pi[agree]+alpha*soft[agree]
        self.distilled += int(agree.sum())
        self.examples += n
        return x,pi,legal,y

    def endgame_loss(self):
        return (super().endgame_loss() + self.lessons.loss(self) + self.focus.loss(self)
                + self.cfg["mediumWeight"]*self.rescues.loss(self))

    def probe(self):
        return dict(super().probe(), **self.lessons.probe(self),
                    **self.focus.probe(self), **self.rescues.probe(self))
