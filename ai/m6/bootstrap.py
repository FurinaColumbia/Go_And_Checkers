"""Create a self-contained, four-seat M6 roster without touching any older job."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import numpy as np

from ..m3.store import directory, encode, atomic_write
from ..m3.train import configure, topology, torch
from ..m3.model import Network
from ..m5.transfer import transfer, check
from .registry import DEFAULT, NAMES, initialise, load_roster, save_file


def pack_network(tier, step, net):
    stream = io.BytesIO()
    torch.save(dict(tier=tier, step=step, net=net.state_dict()), stream)
    return stream.getvalue()


def read_network(layout, path, tier, step, digest):
    payload = Path(path).read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"{tier} 第 {step} 步归档内容已变化")
    obj = torch.load(io.BytesIO(payload), map_location="cpu", weights_only=True)
    if obj["step"] != step or obj["tier"] != tier:
        raise ValueError("档位或更新编号不一致")
    net = Network(layout, tier)
    net.load_state_dict(obj["net"], strict=True)
    if not all(torch.isfinite(p).all() for p in net.parameters()):
        raise ValueError("模型含非有限值")
    return net.eval()


def model_from_entry(layout, entry):
    return read_network(layout, entry["path"], entry["tier"], entry["step"], entry["sha256"])


def init(label=DEFAULT):
    dst = directory(label)
    if not dst.exists():
        from .release import BUNDLE, deploy
        if (BUNDLE/"manifest.json").is_file():
            deploy(label)
    if dst.exists():
        return load_roster(label)
    configure("cpu")
    layout = topology()
    proof = json.loads((directory("M5-03") / "audit.json").read_bytes())
    anchors = {
        "Luna": ("Luna-M4-05", 8989, "aa8be97f2777294dff88d99ceebb396af4348920ef257e3025c159fbe4532aa8"),
        "Terra": ("Terra-M5-02", 1776, "8f5cc0349255b30082fbd41e1fd32dbc0738bdfc961d4f99877b156140d602e4"),
    }
    if proof["weights"]["1776"] != anchors["Terra"][2]:
        raise ValueError("未找到原 Terra 对照")
    data = (directory("Terra-M5-03") / "focus.npz").read_bytes()
    if sha256(data).hexdigest() != proof["labels"]["hashes"]["focus.npz"]:
        raise ValueError("扩容测试样本已变更")
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        held = z["held"]
        x, legal = z["x"][held], z["mask"][held]
    entries, checks = {}, {}
    with tempfile.TemporaryDirectory(prefix=".m6-", dir=dst.parent) as stage:
        root = Path(stage) / label / "models"
        root.mkdir(parents=True)
        for tier in NAMES:
            torch.manual_seed(6030)
            if tier in anchors:
                job, step, digest = anchors[tier]
                path = directory(job) / f"{tier}-step{step}.pt"
                net = read_network(layout, path, tier, step, digest)
                payload = path.read_bytes()
                if sha256(payload).hexdigest() != digest:
                    raise ValueError("快照在复制期间发生变化")
                source = f"{job} · {step:,} 步"
                if tier == "Terra":
                    teacher = net
            else:
                step = 0
                net = Network(layout, tier).eval()
                transfer(teacher, net)
                checks[tier] = check(teacher, net, x, legal)
                if checks[tier]["different"]:
                    raise ValueError("扩容前后首选不同")
                payload = pack_network(tier, step, net)
                source = "由 Terra 1,776 步扩容，未独立训练"
            n = sum(p.numel() for p in net.parameters())
            entries[tier] = save_file(root, tier, step, payload, n, source, tier not in anchors)
            print(tier, n, source, checks.get(tier, ""), flush=True)
        initialise(root, label, entries)
        atomic_write(root / "transfer.json", encode(dict(source=entries["Terra"]["sha256"],
                     samples=proof["labels"]["hashes"]["focus.npz"], checks=checks)).encode())
        root.parent.rename(dst)
    return load_roster(label)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default=DEFAULT)
    init(**vars(parser.parse_args()))
