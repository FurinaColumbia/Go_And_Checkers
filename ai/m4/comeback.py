"""Continue identical disadvantage positions against the same frozen player."""
import argparse
import json
from pathlib import Path
import subprocess

from ..m3.store import Store, directory, encode, atomic_write
from ..m3.evaluate import freeze
from .league import match


def source(cfg):
    """Keep the held-out opening set fixed across training branches."""
    spec=cfg.get("starts",{})
    parent=directory(spec.get("benchmarkParent",cfg["practice"]["parent"]))
    original=spec.get("benchmarkStep",cfg["practice"]["step"])
    reference=spec.get("benchmark",cfg["closing"]["anchor"])
    return ["node",str(Path(__file__).with_suffix(".js")),str(parent),str(original),
            str(reference),str(cfg["maxTurns"])]


def evaluate(store,step,workers,device,simulations=16):
    cfg=store.config
    start=cfg["practice"]["step"]
    command=source(cfg)
    reference=int(command[4])
    if step==reference:
        raise ValueError("候选和固定对手必须不同")
    def review(**data):
        return json.loads(subprocess.check_output(command,input=encode(data).encode()))
    if cfg.get("starts"):
        previous=directory(cfg["practice"]["parent"])/f"comeback-{start}.json"
        saved=json.loads(previous.read_bytes())
        baseline=review(step=start,games=saved["games"])
        if baseline!=saved:
            raise ValueError("旧版同题基线与原始对局不一致")
    else:
        baseline=review(step=start)
    atomic_write(store.path/f"comeback-{start}.json",encode(baseline).encode())
    print("原有 16 次模拟基线",baseline["summary"],flush=True)
    if step==start and simulations==16:
        return
    players=[freeze(store,argparse.Namespace(step=k,device=device,initial=False))[0]
             for k in (reference,step)]
    rows=match(dict(maxTurns=cfg["maxTurns"],simulations=simulations,seed=cfg["seed"]),players,
               baseline["selected"],workers)
    result=review(step=step,games=rows,simulations=simulations)
    suffix="" if simulations==16 else f"-{simulations}"
    atomic_write(store.path/f"comeback-{step}{suffix}.json",encode(result).encode())
    print("相同劣势局面续下",result["summary"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--step",type=int)
    parser.add_argument("--device",choices=["auto","cpu","cuda"],default="auto")
    parser.add_argument("--workers",type=int,choices=range(1,17),default=5)
    parser.add_argument("--simulations",type=int,choices=(16,32),default=16)
    args=parser.parse_args()
    with Store(args.name) as store:
        evaluate(store,args.step or store.status()["latest"]["step"],args.workers,args.device,args.simulations)
