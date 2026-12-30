"""Frozen pre- and post-training tests, plus held-out matches from the preceding round."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from ..m3.store import Store,directory,encode,atomic_write
from ..m3.train import torch
from ..m3.pool import Pool
from ..m4.league import digest
from .arena import HERE,player
from .exam import bank,turns,summarize
from .mine import run

ROOT=directory("M5-02")
ORIGINAL=directory("M5-01")
FROZEN=("Luna","Terra")
EXTRA=("Luna-M4-04","Luna-M4-05","M5-01")


def read(path):
    return json.loads(path.read_bytes())


def sha(obj):
    return sha256(encode(obj).encode()).hexdigest()


def select():
    base=bank("M5-01")
    if sha(base)!=read(ORIGINAL/"summary.json")["bank"]:
        raise RuntimeError("旧题库发生变化")
    old=base+read(ORIGINAL/"restart-Luna-912-32.json")["selected"]
    blocked=set(run("exclude",[x["actions"] for x in old]))
    lessons={q["key"] for q in read(ROOT/"lessons.json")}
    if lessons.intersection(blocked):
        raise RuntimeError("检测到专项标签和原题重合")
    blocked.update(lessons)
    cases=[]
    for name in EXTRA:
        path=ROOT/("extra-"+name+".json")
        if not path.exists():
            atomic_write(path,subprocess.check_output(["node",str(HERE.parent/"m4"/"positions.js"),
                "threat","300",str(directory(name))]))
        cases.extend(dict(g,origin=name) for g in read(path))
    path=ROOT/"extra-end.json"
    if not path.exists():
        atomic_write(path,subprocess.check_output(["node",str(HERE/"extra.js"),str(ORIGINAL)]))
    extra=read(path)
    cases.extend(extra["results"])
    keys=run("exclude",[x["actions"] for x in cases])
    result=[]
    for q,key in zip(cases,keys,strict=True):
        if key in blocked:
            continue
        result.append(q)
        blocked.add(key)
    if not result:
        raise RuntimeError("没有新题")
    print("原题",len(base),"新增去重后",len(result),"超预算未选",len(extra["skip"]),flush=True)
    return base,result


def summarize_extra(cases,answers):
    # Summarize only the two kinds present in this additional set.
    safe=[r for q,r in zip(cases,answers,strict=True) if q["kind"]=="threat"]
    exact=[]
    for q,r in zip(cases,answers,strict=True):
        if q["kind"]!="exact":
            continue
        r["guarantee"]=next(o["margin"] for o in q["options"] if o["line"]==r["actions"])
        if q["best"]!=q["worst"]:
            exact.append((q,r))
    stakes=[(q,r) for q,r in exact if q["best"]>0 and q["worst"]<=0]
    return dict(threats=len(safe),unsafe=sum(a["unsafe"] for a in safe),
        exact=len(cases)-len(safe),distinct=len(exact),optimal=sum(q["best"]==r["guarantee"] for q,r in exact),
        pointsLost=sum(q["best"]-r["guarantee"] for q,r in exact),
        critical=len(stakes),secured=sum(r["guarantee"]>0 for q,r in stakes))


def load_player(key,s,device):
    if key in FROZEN:
        return player(s,912,device),digest(s,912)
    if key=="control":
        info=read(ROOT/"replay-only.json")
        path=ROOT/f'replay-only-{info["step"]}.pt'
        if sha256(path.read_bytes()).hexdigest()!=info["sha256"]:
            raise RuntimeError("对照模型有变化")
        m=player(s,0,device)
        raw=torch.load(path,map_location="cpu",weights_only=True)
        m.inference_net().load_state_dict(raw["net"])
        m.refresh()
        return m,info["sha256"]
    return player(s,int(key),device),digest(s,int(key))


def test(keys,device,workers):
    base,extra=select()
    with Pool(workers) as pool:
        for key in keys:
            with Store(key+"-M5-01" if key in FROZEN else "Terra-M5-02") as s:
                net,weights=load_player(key,s,device)
                if key in FROZEN:
                    current=read(ORIGINAL/f"exam-{key}-912-32.json")
                    if current["bank"]!=sha(base):
                        raise RuntimeError("旧版题号不匹配")
                    a=current["answers"]
                else:
                    a=turns(s,key,net,pool,base,32)
                b=turns(s,key,net,pool,extra,32)
                summary=summarize(base,a)
                additional=summarize_extra(extra,b)
                data=dict(key=key,weights=weights,base=sha(base),extra=sha(extra),budget=32,summary=summary,
                    additional=additional,answers=a,extended=b)
                atomic_write(ROOT/f"test-{key}.json",encode(data).encode())
                print(key,summary,additional,flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("keys",nargs="+")
    ap.add_argument("--workers",type=int,default=6)
    ap.add_argument("--device",default="cuda")
    args=ap.parse_args()
    test(args.keys,args.device,args.workers)

