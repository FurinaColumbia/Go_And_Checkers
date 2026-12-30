"""One matched 384-step replay. Disable only the two added losses."""
import argparse
import copy
from hashlib import sha256
import io
import json
from ..m3.store import Store,directory,atomic_write,encode
from ..m3.train import torch,topology,configure
from ..m3.learner import unpack
from ..m4.starts import sample_count
from .study import ContinuingStudent
from .setup import digest_history


def rng_state(blob):
    st=torch.load(io.BytesIO(blob),map_location="cpu",weights_only=True)
    return sha256(encode(st["numpy"]).encode()).hexdigest()


def run(label="M5-02",device="cuda"):
    device=configure(device)
    root=directory(label)
    with Store("Terra-"+label) as branch,Store(branch.config["lessons"]["parent"]) as source:
        cfg=copy.deepcopy(branch.config)
        spec=cfg["lessons"]
        # Keep all draws and even the forward passes in the same order.
        spec.update(exactWeight=0.,trapWeight=0.)
        warm=cfg["m5"]["warm"]
        p,_,blob=source.load()
        if p["updates"]!=spec["step"] or sha256(blob).hexdigest()!=spec["checkpoint"]:
            raise RuntimeError("源优化器已变更")
        history=[tuple(g) for g in branch.db.execute("SELECT * FROM history ORDER BY id")]
        if digest_history(history)!=cfg["m5"]["history"]:
            raise RuntimeError("经验池不一致")
        state,_,trained=branch.load()
        proof=root/"study-rng.json"
        if state["updates"]==warm and state["done"]==0:
            atomic_write(proof,encode(dict(step=warm,rng=rng_state(trained))).encode())
        if not proof.exists():
            raise RuntimeError("请在专项批次结束后、首批新对弈入库前保存抽样状态")
        rng=json.loads(proof.read_bytes())
        student=ContinuingStudent(cfg,topology(),device)
        student.prepare(branch)
        student.restore(blob)
        for _,body,samples in history:
            row=json.loads(body)
            student.replay.add(row,unpack(samples,sample_count(row)))
        initial=student.probe()
        print("Initial",initial,flush=True)
        for _ in range(spec["focus"]):
            if student.update() is None:
                raise RuntimeError("对照梯度溢出，抽样顺序无法匹配")
        student.refresh()
        result=student.probe()
        if rng["step"]!=warm or rng_state(student.serialize())!=rng["rng"]:
            raise RuntimeError("对照抽样顺序不一致")
        print("Control",result,flush=True)
        stream=io.BytesIO()
        torch.save(dict(step=warm,tier="Terra",net=student.inference_net().state_dict()),stream)
        raw=stream.getvalue()
        atomic_write(root/f"replay-only-{warm}.pt",raw)
        atomic_write(root/"replay-only.json",encode(dict(step=warm,source=spec["checkpoint"],
            history=cfg["m5"]["history"],rng=rng["rng"],initial=initial,after=result,
            sha256=sha256(raw).hexdigest())).encode())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--label",default="M5-02")
    parser.add_argument("--device",default="cuda")
    run(**vars(parser.parse_args()))

