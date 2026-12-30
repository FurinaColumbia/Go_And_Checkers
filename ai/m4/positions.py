"""Evaluate full root turns, including optional multi-hop continuations."""
import argparse
import json
from pathlib import Path
import subprocess

from ..m3.evaluate import freeze
from ..m3.pool import Pool
from ..m3.store import Store, directory, encode, atomic_write


def run(store,device):
    cfg=store.config
    mix=cfg["practice"]
    command=["node",str(Path(__file__).with_suffix(".js"))]
    if cfg.get("closing"):
        parent=directory(mix["parent"])
        cases=json.loads((parent/"positions.json").read_bytes())["cases"]
        if cfg.get("recovery") and not cfg.get("starts"):
            cases=[c for c in cases if c["kind"]!="threat"]
            sources=[]
            name=mix["parent"]
            while name and name not in sources:
                with Store(name) as ancestor:
                    sources.append(name)
                    name=ancestor.config.get("practice",{}).get("parent")
            cases.extend(json.loads(subprocess.check_output(command+["threat",str(cfg["maxTurns"]),
                          *[str(directory(name)) for name in sources]])))
        elif not cfg.get("starts"):
            cases.extend(json.loads(subprocess.check_output(command+["finish",str(cfg["maxTurns"]),
                          str(parent),str(mix["step"]),str(mix["schedule"][1])])))
    else:
        cases=json.loads(subprocess.check_output(command+["collect",str(cfg["maxTurns"]),
                         str(directory(mix["parent"])),str(mix["step"]),str(mix["schedule"][0])]))
    options=dict(cfg,opponent="random",endgame=False,simulations=16)
    tests=[]
    steps=[r[0] for r in store.db.execute("SELECT step FROM metrics WHERE step>=? ORDER BY step",
                                         (mix["step"],))]
    with Pool(5) as pool:
        for step in steps:
            player,_=freeze(store,argparse.Namespace(step=step,device=device,initial=False))
            if step==mix["step"] and cfg.get("closing"):
                # Score the exact frozen starting weights on the same device.
                player.prepare(store)
                baseline=[dict(step=step,**player.probe())]
                atomic_write(store.path/"practice-baseline.json",encode(baseline).encode())
            pending=[dict(id=i,actions=c["actions"],color=c["color"],policies=[]) for i,c in enumerate(cases)]
            answers=[None]*len(cases)
            while pending:
                updated=[]
                for j in range(0,len(pending),96):
                    pool.reset(pending[j:j+96],options)
                    pool.turn(player.predict)
                    updated.extend(pool.snapshot())
                for g in updated:
                    g["risk"]=cases[g["id"]]["kind"]=="risk"
                    g["threat"]=cases[g["id"]]["kind"]=="threat"
                records=json.loads(subprocess.check_output(command+["inspect",str(cfg["maxTurns"])],
                                                            input=encode(updated).encode()))
                pending=[]
                for g,r in zip(updated,records,strict=True):
                    i=g["id"]
                    path=g["actions"][len(cases[i]["actions"]):]
                    if not path or len(path)>122:
                        raise ValueError("连跳记录不完整")
                    if r["chain"]:
                        pending.append(g)
                    else:
                        answers[i]=dict(actions=path,maxTake=r["maxTake"],margin=r["margin"])
                        if g["threat"]:
                            answers[i]["unsafe"]=r["unsafe"]
            defense=[a for c,a in zip(cases,answers) if c["kind"]=="risk"]
            passes=[a for c,a in zip(cases,answers) if c["kind"]=="pass"]
            row=dict(step=step,riskCases=len(defense),unsafe=sum(a["maxTake"]>=20 for a in defense),
                     passCases=len(passes),passChosen=sum(a["actions"]==[1279] for a in passes))
            late=[(c,a) for c,a in zip(cases,answers) if c["kind"]=="closing"]
            if late:
                row.update(finishCases=len(late),finishPasses=sum(a["actions"]==[1279] for c,a in late),
                           finishGains=sum(a["margin"]>c["margin"] for c,a in late))
            threats=[a for a in answers if "unsafe" in a]
            if threats:
                row.update(threatCases=len(threats),threatRisk=sum(a["unsafe"] for a in threats))
            print(row,flush=True)
            tests.append(dict(row,answers=answers))
    atomic_write(store.path/"positions.json",encode(dict(cases=cases,tests=tests)).encode())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--device",default="auto",choices=["auto","cpu","cuda"])
    args=parser.parse_args()
    with Store(args.name) as s:
        run(s,args.device)
