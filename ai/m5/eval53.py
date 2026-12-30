"""Matched restarts, immediate defense and the original M5 exams. Never trains."""
import argparse
import json
import subprocess
from statistics import mean
from .arena import player,HERE
from .exam import turns,summarize
from .trials import select,summarize_extra,read,sha
from .mine import run
from .mine53 import ROOT
from ..m3.pool import Pool
from ..m3.store import Store,encode,directory,atomic_write
from ..m4.league import digest,match

PREV=directory("M5-02")
SEED=5300121
FINAL="2496"


def js(mode,data):
    raw=subprocess.check_output(["node",str(HERE/"bank53.js"),mode],input=encode(data).encode())
    return json.loads(raw)


def freeze_bank():
    from .mine53 import excluded
    blocked=excluded()
    blocked.update(q["key"] for q in read(ROOT/"focus.json"))
    blocked.update(q["key"] for q in read(PREV/"lessons.json"))
    blocked.update(run("exclude",[q["actions"] for q in read(ROOT/"starts.json")]))
    games=[]
    for ref in ("Terra","Luna"):
        for tag in ("standard","fresh"):
            name=f"duel-1776-32-20-{ref}-{tag}.json"
            games.extend(dict(g,file=name,ref=ref) for g in read(PREV/name)["games"])
    bank=js("select53",dict(games=games,blocked=sorted(blocked)))
    output=ROOT/"bank53.json"
    if output.exists() and read(output)!=bank:
        raise RuntimeError("复测题库有变化")
    if not output.exists():
        atomic_write(output,encode(bank).encode())
    print("白方固定起点",len(bank["white"]),"一手可救",len(bank["emergency"]),sha(bank),flush=True)
    return bank


def white_stats(cases,games):
    result=js("check53",dict(tests=cases,games=games))
    return dict(games=len(result),wins=sum(g["margin"]>0 for g in result),draws=sum(g["margin"]==0 for g in result),
                lost12=sum(g["loss"]>0 for g in result),start=mean(g["start"] for g in result),
                mid=mean(g["mid"] for g in result),ahead=sum(g["mid"]>0 for g in result),
                margin=mean(g["margin"] for g in result),rows=result)


def keyinfo(key):
    if key=="Luna":
        return "Luna-M5-01",912
    return ("Terra-M5-02" if key=="1776" else "Terra-M5-03"),int(key)


def test(keys,workers,device,with_white=True):
    bank=read(ROOT/"bank53.json")
    classes=None
    with Store("Luna-M5-01") as luna, Pool(workers) as pool:
        base=player(luna,912,device)
        for key in keys:
            name,step=keyinfo(key)
            with Store(name) as s:
                net=base if key=="Luna" else player(s,step,device)
                meta=dict(key=key,weights=digest(s,step),budget=32)
                if name=="Terra-M5-03":
                    if classes is None:
                        classes=select()
                    a,b=classes
                    first=turns(s,step,net,pool,a,32)
                    second=turns(s,step,net,pool,b,32)
                    record=dict(meta,base=sha(a),extra=sha(b),answers=first,extended=second,
                                summary=summarize(a,first),additional=summarize_extra(b,second))
                    atomic_write(ROOT/f"test-{key}.json",encode(record).encode())
                    print(key,record["summary"],record["additional"],flush=True)
                response=turns(s,step,net,pool,bank["emergency"],32)
                meta.update(bank=sha(bank),opponent=digest(luna,912),seed=SEED)
                atomic_write(ROOT/f"instant-{key}.json",encode(dict(meta,answers=response)).encode())
                print(key,"急救题已完成",len(response),flush=True)
                if with_white:
                    cfg=dict(seed=SEED,maxTurns=300,simulations=32,defense=False)
                    rows=match(cfg,[base,net],bank["white"],workers)
                    result=white_stats(bank["white"],rows)
                    atomic_write(ROOT/f"white-{key}.json",encode(dict(meta,games=rows,summary=result)).encode())
                    print(key,"白方中盘",{k:v for k,v in result.items() if k!="rows"},flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("keys",nargs="*")
    ap.add_argument("--freeze",action="store_true")
    ap.add_argument("--quick",action="store_true")
    ap.add_argument("--device",default="cuda")
    ap.add_argument("--workers",type=int,default=5)
    args=ap.parse_args()
    if args.freeze:
        freeze_bank()
    if args.keys:
        test(args.keys,args.workers,args.device,not args.quick)
