"""Unassisted complete-turn search on a fixed bank of external positions."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
import time

from .arena import player,destination,HERE
from ..m3.pool import Pool
from ..m3.store import Store,directory,encode,atomic_write

INSPECT=["node",str(HERE.parent/"m4"/"positions.js"),"inspect","300"]


def bank(label):
    root=destination(label)
    with Store("Luna-"+label) as s:
        base=directory(s.config["m5"]["parent"])
    def read(file):
        return json.loads((base/file).read_bytes())
    records=[r for r in read("positions.json")["cases"] if r["kind"] in ("threat","risk")]
    for c in read("exam.json")["cases"]:
        records.append(dict(c,kind="winpass" if c["positive"] else "losepass"))
    if len(records)!=503:
        raise ValueError("历史专项题不完整")
    seen=set()
    for i in range(160):
        items=json.loads((root/"endings"/f"end-{i:03}.json").read_bytes())
        for item in items:
            tag=tuple(item["actions"])
            if tag not in seen:
                seen.add(tag)
                records.append(dict(item,kind="exact"))
    special=json.loads(subprocess.check_output(["node",str(HERE/"endings.js"),"example",str(base/"white-298-start.json")]))
    oracle=read("white-298-analysis.json")
    if {tuple(q["line"]):q["margin"] for q in special["options"]}!={tuple(q["actions"]):q["margin"] for q in oracle["results"]}:
        raise RuntimeError("穷举与剪枝搜索不一致")
    records.append(dict(special,kind="white298"))
    return records


def inspect(games):
    return json.loads(subprocess.check_output(INSPECT,input=encode(games).encode()))


def summarize(cases,answers):
    if len(cases)!=len(answers) or len(cases)==0:
        raise RuntimeError("题数错误")
    def group(name):
        return [(q,r) for q,r in zip(cases,answers,strict=True) if q["kind"]==name]
    exact=[]
    for q,r in group("exact")+group("white298"):
        found=next((o for o in q["options"] if o["line"]==r["actions"]),None)
        if found is None:
            raise ValueError("所选走法未出现在穷举结果中")
        r["guarantee"]=found["margin"]
        if q["kind"]=="exact":
            exact.append((q,r))
    playable=[(q,r) for q,r in exact if q["best"]!=q["worst"]]
    stakes=[(q,r) for q,r in playable if q["best"]>0 and q["worst"]<=0]
    stats=dict(threats=len(group("threat")),unsafe=sum(r["unsafe"] for q,r in group("threat")),
        direct=len(group("risk")),loss20=sum(r["maxTake"]>=20 for q,r in group("risk")),
        winPass=len(group("winpass")),won=sum(r["actions"]==[1279] for q,r in group("winpass")),
        losePass=len(group("losepass")),lost=sum(r["actions"]==[1279] for q,r in group("losepass")),
        exact=len(exact),distinct=len(playable),optimal=sum(q["best"]==r["guarantee"] for q,r in playable),
        pointsLost=sum(q["best"]-r["guarantee"] for q,r in playable),critical=len(stakes),
        secured=sum(r["guarantee"]>0 for q,r in stakes),white298=group("white298")[0][1]["guarantee"])
    return stats


def turns(store,step,model,pool,cases,sims):
    options=dict(store.config,opponent="random",endgame=False,simulations=sims)
    pending=[dict(id=i,color=q["color"],actions=q["actions"],policies=[]) for i,q in enumerate(cases)]
    answers=[None]*len(cases)
    while pending:
        moved=[]
        for j in range(0,len(pending),96):
            pool.reset(pending[j:j+96],options)
            pool.turn(model.predict)
            moved.extend(pool.snapshot())
        for g in moved:
            kind=cases[g["id"]]["kind"]
            g.update(threat=kind=="threat",risk=kind=="risk")
        pending=[]
        for g,test in zip(moved,inspect(moved),strict=True):
            i=g["id"]
            suffix=g["actions"][len(cases[i]["actions"]):]
            if not suffix or len(suffix)>122:
                raise RuntimeError("未走完一手")
            if test["chain"]:
                pending.append(g)
            else:
                answers[i]=dict(test,actions=suffix)
    return answers


def run(label,steps,device,workers,budget,tiers):
    root=destination(label)
    cases=bank(label)
    digest=hashlib.sha256(encode(cases).encode()).hexdigest()
    with Pool(workers) as pool:
        for step in steps:
            for tier in tiers:
                with Store(tier+"-"+label) as store:
                    path=root/f"exam-{tier}-{step}-{budget}.json"
                    model=player(store,step,device)
                    start=time.monotonic()
                    answers=turns(store,step,model,pool,cases,budget)
                    stats=summarize(cases,answers)
                    data=dict(tier=tier,step=step,budget=budget,bank=digest,summary=stats,
                              seconds=time.monotonic()-start,answers=answers)
                    atomic_write(path,encode(data).encode())
                    print(tier,step,stats,flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("steps",nargs="+",type=int)
    ap.add_argument("--label",default="M5-01")
    ap.add_argument("--device",default="cuda",choices=["auto","cuda","cpu"])
    ap.add_argument("--workers",default=5,type=int)
    ap.add_argument("--budget",default=32,type=int,choices=[16,32])
    ap.add_argument("--tier",choices=["Luna","Terra","both"],default="both")
    args=ap.parse_args()
    run(args.label,args.steps,args.device,args.workers,args.budget,
        ["Luna","Terra"] if args.tier=="both" else [args.tier])

