"""Fixed turn-120 restarts and colour-reversed full games. No promotion."""
import argparse
from argparse import Namespace
import json
from pathlib import Path
import subprocess
import time

from ..m3.evaluate import freeze
from ..m3.store import Store,encode,atomic_write,directory
from ..m4.comeback import source
from ..m4.league import match,paired_match

HERE=Path(__file__).resolve().parent


def player(store,step,device):
    if step and not store.db.execute("SELECT 1 FROM metrics WHERE step=?",(step,)).fetchone():
        raise ValueError(f"尚无第 {step} 步的完整快照")
    return freeze(store,Namespace(step=step,initial=False,device=device))[0]


def destination(label):
    root=directory(label)
    root.mkdir(exist_ok=True)
    return root


def recover(store,step,workers,device,budget):
    spec=store.config["m5"]
    root=destination(spec["label"])
    path=root/f'restart-{store.config["tier"]}-{step}-{budget}.json'
    with Store(spec["parent"]) as parent:
        ref=parent.config["starts"]["benchmark"]
        base=player(parent,ref,device)
        command=source(parent.config)
        positions=json.loads((parent.path/f'comeback-{spec["sourceStep"]}.json').read_bytes())["selected"]
    candidate=player(store,step,device)
    cfg=dict(maxTurns=store.config["maxTurns"],simulations=budget,seed=store.config["seed"])
    print(store.name,step,len(positions),"局同题续弈，对手",ref,flush=True)
    rows=match(cfg,[base,candidate],positions,workers)
    result=json.loads(subprocess.check_output(command,input=encode(dict(step=step,simulations=budget,games=rows)).encode()))
    if result["selected"]!=positions:
        raise ValueError("续弈题库或起点发生变化")
    atomic_write(path,encode(result).encode())
    print(path,result["summary"],flush=True)


def cross(label,step,workers,device,budget,pairs,reference="Luna"):
    with Store("Terra-"+label) as terra:
        spec=terra.config.get("lessons")
        if not spec and reference!="Luna":
            raise ValueError("同批规模对照只与 Luna 交手")
        key="control" if reference=="Luna" else "parent"
        incumbent=spec.get(key+"Step",spec["step"]) if spec else step
        with Store(spec[key] if spec else "Luna-"+label) as opponent:
            if spec:
                from ..m4.league import digest
                if digest(opponent,incumbent)!=spec[key+"Weight"]:
                    raise RuntimeError("对照模型已改变")
            elif opponent.config["m5"]["history"]!=terra.config["m5"]["history"]:
                raise RuntimeError("经验池不匹配")
            players=[player(opponent,incumbent,device),player(terra,step,device)]
            mask=0x57293216 if reference=="Luna" else 0x21A549F8
            config=dict(terra.config,seed=terra.config["seed"]^mask)
    args=Namespace(with_retest=True,fresh=False,simulations=budget,pairs=pairs,workers=workers,defense=False)
    root=destination(label)
    print("Terra",step,"vs",reference,incumbent,4*pairs,"局换色",flush=True)
    start=time.monotonic()
    for fresh,seed,original,rows in paired_match(config,players,args):
        for g,o in zip(rows,original,strict=True):
            if g["color"]!=o["color"] or g["actions"][:len(o["actions"])]!=o["actions"]:
                raise RuntimeError("开局不一致")
        wins=[g for g in rows if g["summary"]["winner"]==g["color"]]
        draws=sum(not g["summary"]["winner"] for g in rows)
        black=sum(g["color"]==1 for g in wins)
        z=dict(step=step,incumbent=incumbent,candidate="Terra",reference=reference,fresh=fresh,
               seed=seed,simulations=budget,defense=False,pairs=pairs,draws=draws,wins=len(wins),
               losses=len(rows)-len(wins)-draws,blackWins=black,whiteWins=len(wins)-black,
               ended=sum(g["summary"]["reason"]=="passes" for g in rows),
               score=(len(wins)+draws*.5)/len(rows),seconds=time.monotonic()-start)
        suffix="fresh" if fresh else "standard"
        if spec:
            suffix=reference+"-"+suffix
        atomic_write(root/f"duel-{step}-{budget}-{pairs}-{suffix}.json",encode(dict(summary=z,games=rows)).encode())
        print(z,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["recover","cross"])
    parser.add_argument("step",type=int)
    parser.add_argument("--label",default="M5-01")
    parser.add_argument("--reference",default="Luna",choices=["Luna","Terra"])
    parser.add_argument("--tier",choices=["Luna","Terra","both"],default="both")
    parser.add_argument("--simulations",type=int,choices=[16,32],default=32)
    parser.add_argument("--device",choices=["cpu","cuda","auto"],default="cuda")
    parser.add_argument("--pairs",type=int,choices=range(1,65),default=20)
    parser.add_argument("--workers",type=int,choices=range(1,17),default=5)
    args=parser.parse_args()
    if args.mode=="cross":
        cross(args.label,args.step,args.workers,args.device,args.simulations,args.pairs,args.reference)
    else:
        for tier in (["Luna","Terra"] if args.tier=="both" else [args.tier]):
            with Store(tier+"-"+args.label) as store:
                recover(store,args.step,args.workers,args.device,args.simulations)

