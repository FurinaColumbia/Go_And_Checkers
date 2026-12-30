"""A bounded replay window and policy, outcome, margin and ownership losses."""
from collections import deque
import copy
import io
import math
import random
import zlib

import numpy as np
import torch
import torch.nn.functional as F

from .model import Network
from .pool import ACTIONS


def pack(arrays):
    return zlib.compress(b"".join(a.tobytes() for a in arrays), level=1)


def unpack(data, n):
    raw = zlib.decompress(data)
    pos = 0
    arrays = []
    for dtype, shape in (("<f4", (14, 121)), ("<u2", (ACTIONS,)), ("u1", (ACTIONS,)), ("u1", ())):
        a = np.frombuffer(raw, dtype, count=n*int(np.prod(shape)), offset=pos)
        arrays.append(a.reshape(n, *shape))
        pos += a.nbytes
    if pos != len(raw):
        raise ValueError("经验记录长度错误")
    return arrays


class Replay:
    def __init__(self, games, topology):
        self.window = deque(maxlen=games)
        self.point_map = np.argsort([s["points"] for s in topology["symmetries"]], axis=1)
        self.action_map = np.argsort([s["actions"] for s in topology["symmetries"]], axis=1)

    def add(self, row, arrays):
        x, visits, mask, players = arrays
        # Labels are supplied for Black. Consecutive jumps by the same player
        # have the same sign even when the decision index changes parity.
        side = np.where(players == 1, 1., -1.).astype(np.float32)
        owner = np.array(row["ownership"], dtype=np.float32)
        targets = np.concatenate(([row["value"], row["margin"]/121], owner)).astype(np.float32)
        self.window.append((x, visits, mask, side[:, None] * targets))

    def sample(self, rng, n):
        ends = np.cumsum([len(game[0]) for game in self.window])
        indices = rng.integers(ends[-1], size=n)
        games = np.searchsorted(ends, indices, side="right")
        rows = indices - np.r_[0, ends][games]
        transforms = rng.integers(12, size=n)
        x = np.empty((n, 14, 121), np.float32)
        pi = np.empty((n, ACTIONS), np.float32)
        mask = np.empty((n, ACTIONS), bool)
        labels = np.empty((n, 123), np.float32)
        for i, (g, j, t) in enumerate(zip(games, rows, transforms)):
            planes, counts, legal, targets = self.window[int(g)]
            p, a = self.point_map[t], self.action_map[t]
            x[i] = planes[j][:, p]
            pi[i] = counts[j, a]
            mask[i] = legal[j, a]
            labels[i, :2] = targets[j, :2]
            labels[i, 2:] = targets[j, 2:][p]
        pi /= pi.sum(1, keepdims=True)
        return x, pi, mask, labels


class Learner:
    def __init__(self, config, topology, device):
        self.cfg = config
        self.device = device
        self.cuda = device == "cuda"
        seed = config["seed"]
        random.seed(seed)
        torch.manual_seed(seed)
        self.rng = np.random.default_rng(seed)
        self.net = Network(topology, config["tier"]).to(device)
        self.actor = copy.deepcopy(self.net).eval().requires_grad_(False)
        if self.cuda:
            self.actor.half()
        self.replay = Replay(config["window"], topology)
        self.optimizer = torch.optim.AdamW(self.net.parameters(), lr=config["lr"], weight_decay=1e-4)
        self.scheduler = torch.optim.lr_scheduler.StepLR(self.optimizer, step_size=2000, gamma=.75)
        self.scaler = torch.amp.GradScaler("cuda", enabled=self.cuda, init_scale=512)

    def inference_net(self):
        return self.net

    def refresh(self):
        self.actor.load_state_dict(self.inference_net().state_dict())

    @torch.inference_mode()
    def predict(self, x):
        h = torch.from_numpy(x).to(self.device, dtype=torch.float16 if self.cuda else torch.float32)
        logits, value = self.actor(h, auxiliary=False)
        return torch.cat((logits, value[:, None]), dim=1).cpu().numpy()

    def update(self):
        x, pi, mask, targets = (torch.from_numpy(a).to(self.device)
                                for a in self.replay.sample(self.rng, self.cfg["batch"]))
        self.optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device_type=self.device, dtype=torch.float16, enabled=self.cuda):
            logits, value, margin, own = self.net(x)
            log_pi = F.log_softmax(logits.masked_fill(~mask, -1.e9), dim=1)
            policy = -(pi*log_pi).sum(dim=1).mean()
            outcome = F.mse_loss(value, targets[:, 0])
            diff = F.mse_loss(margin, targets[:, 1])
            territory = F.mse_loss(own, targets[:, 2:])
            loss = policy + outcome + .25*diff + .25*territory
            if self.cfg.get("m4"):
                loss = loss + self.endgame_loss()
        self.scaler.scale(loss).backward()
        self.scaler.unscale_(self.optimizer)
        norm = torch.nn.utils.clip_grad_norm_(self.net.parameters(), 2.)
        values = torch.stack([loss, policy, outcome, diff, territory, norm]).detach().tolist()
        if not math.isfinite(values[0]) or (not self.cuda and not math.isfinite(values[-1])):
            raise RuntimeError("检测到非有限训练值，保留上次完整检查点")
        scale = self.scaler.get_scale()
        self.scaler.step(self.optimizer)
        self.scaler.update()
        if self.scaler.get_scale() < scale:
            return None
        self.scheduler.step()
        return values

    def serialize(self):
        stream = io.BytesIO()
        torch.save(dict(net=self.net.state_dict(), optimizer=self.optimizer.state_dict(),
                        scheduler=self.scheduler.state_dict(), scaler=self.scaler.state_dict(),
                        py=random.getstate(), numpy=self.rng.bit_generator.state,
                        cpu=torch.get_rng_state(), gpu=torch.cuda.get_rng_state() if self.cuda else None,
                        **({"ema": self.ema.state_dict()} if self.cfg.get("m4") else {})),
                   stream)
        return stream.getvalue()

    def restore(self, data):
        state = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)
        self.net.load_state_dict(state["net"])
        if self.cfg.get("m4"):
            self.ema.load_state_dict(state.get("ema", state["net"]))
        self.refresh()
        self.optimizer.load_state_dict(state["optimizer"])
        self.scheduler.load_state_dict(state["scheduler"])
        if self.cuda and state["scaler"]:
            self.scaler.load_state_dict(state["scaler"])
        random.setstate(state["py"])
        self.rng.bit_generator.state = state["numpy"]
        torch.set_rng_state(state["cpu"])
        if self.cuda and state["gpu"] is not None:
            torch.cuda.set_rng_state(state["gpu"])
