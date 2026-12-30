"""Test raw policy and raw PUCT separately on the original league's positions."""
import argparse
import json
from pathlib import Path
import subprocess

from ..m3.evaluate import freeze
from ..m3.pool import Pool
from ..m3.store import Store, directory, encode, atomic_write
import numpy as np


def exam(store, device):
    cfg = store.config
    source = cfg["m4"]
    first = cfg.get("practice",{}).get("step",source["parentStep"]+1)
    steps = [source["parentStep"]]+[r[0] for r in store.db.execute(
        "SELECT step FROM metrics WHERE step>=? ORDER BY step",(first,))]
    cases = json.loads(subprocess.check_output(["node",str(Path(__file__).with_suffix(".js")),
        str(directory(source["parent"])),str(steps[0]),str(cfg["maxTurns"])]))
    x = np.array([c["planes"] for c in cases],dtype=np.float32)
    target = np.array([c["positive"] for c in cases])
    games = [dict(id=i,color=c["color"],actions=c["actions"],policies=[]) for i,c in enumerate(cases)]
    mask = np.zeros((len(cases),1281),bool)
    for i,c in enumerate(cases):
        mask[i,c["legal"]] = True
    options = dict(cfg,opponent="random",endgame=False,simulations=16)
    tests = []
    with Pool(4) as pool:
        for step in steps:
            learner,_ = freeze(store,argparse.Namespace(step=step,device=device,initial=False))
            raw = np.concatenate([learner.predict(x[i:i+96])[:,:1281] for i in range(0,len(x),96)])
            prior = np.argmax(np.where(mask,raw,-np.inf),axis=1)==1279
            actions = []
            for i in range(0,len(games),96):
                pool.reset(games[i:i+96],options)
                pool.turn(learner.predict)
                actions.extend(g["actions"][-1] for g in pool.snapshot())
            chosen = np.array(actions)==1279
            row = dict(step=step,winReplies=int(target.sum()),loseReplies=int((~target).sum()),
                       priorWon=int((target & prior).sum()),priorLost=int((~target & prior).sum()),
                       searchWon=int((target & chosen).sum()),searchLost=int((~target & chosen).sum()))
            print(row,flush=True)
            tests.append(dict(row,actions=actions))
    brief = [{k:c[k] for k in ("opponent","game","color","positive","actions")} for c in cases]
    atomic_write(store.path/"exam.json",encode(dict(tests=tests,cases=brief)).encode())


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--device",default="auto",choices=["auto","cpu","cuda"])
    args = parser.parse_args()
    with Store(args.name) as s:
        exam(s,args.device)
