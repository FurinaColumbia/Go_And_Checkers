"""Mine train-only emergency contrasts and winning midgame decisions."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from hashlib import sha256
import io
import json
import random
import subprocess
import time
import numpy as np
from ..m3.store import Store,encode,directory,atomic_write
from .mine import HERE,sources,run
ROOT=directory("M5-03")


def records():
    games=sources()
    with Store("Terra-M5-02") as s:
        for i,r in s.db.execute("SELECT id,record FROM games ORDER BY id"):
            g=json.loads(r)
            games.append(dict(game=i,source=s.name,actions=g["actions"],offset=g.get("start",{}).get("offset",0)))
    return games


def extract(games,workers=10):
    cache=ROOT/"mining"
    cache.mkdir(parents=True,exist_ok=True)
    key=sha256(b"".join((HERE/f).read_bytes() for f in ("focus_data.js","lessons.js","../m4/tactics.js",
                "../environment.js","../../engine/game.js","../../engine/board.js","../symmetry.js"))).digest()
    def batch(g):
        raw=encode(g).encode()
        file=cache/(sha256(key+raw).hexdigest()+".json")
        if not file.exists():
            atomic_write(file,subprocess.check_output(["node",str(HERE/"focus_data.js"),"focus53"],input=raw))
        return json.loads(file.read_bytes())
    t=time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs=[pool.submit(batch,games[i:i+10]) for i in range(0,len(games),10)]
        for i,item in enumerate(as_completed(jobs),1):
            item.result()
            if i%25==0 or i==len(jobs):
                print(i,len(jobs),round(time.monotonic()-t,1),flush=True)
    return [q for job in jobs for q in job.result()]


def excluded():
    from .trials import select,read
    a,b=select()
    restarts=read(directory("M5-02")/"restart-Terra-1776-32.json")["selected"]
    return set(run("exclude",[q["actions"] for q in a+b+restarts]))


def build():
    from ..m3.learner import unpack
    games=records()
    data=extract(games)
    tests=excluded()
    seen=set(tests)
    # Block previous held-out lessons, and every previous restart board, too.
    old=json.loads((directory("M5-02")/"lessons.json").read_bytes())
    seen.update(q["key"] for q in old if q["held"])
    with Store("Terra-M5-01") as store:
        seen.update(run("exclude",[q["actions"] for q in json.loads((store.path/"starts.json").read_bytes())]))
    origin=["Luna-M4-05","Luna-M5-01","Terra-M5-01","Terra-M5-02"]
    rows=[]
    pool=[]
    excluded_count=0
    for g,d in zip(games,data,strict=True):
        src,i=g["source"],g["game"]
        if (src,i)!=(d["source"],d["game"]):
            raise ValueError("记录错位")
        held=(i+(0 if src=="Luna-M4-05" else 10000))%7==0
        for q in d["out"]:
            if q["key"] in seen:
                excluded_count+=q["key"] in tests
                continue
            seen.add(q["key"])
            if not g["offset"]<=q["n"]<len(g["actions"]):
                raise ValueError("起点前缀混入训练")
            rows.append(dict(q,source=src,game=i,held=held,actions=g["actions"][:q["n"]]))
        if not held and src.startswith("Terra-"):
            for r in d["starts"]:
                pool.append((g,r))
    rng=random.Random(5301)
    rng.shuffle(pool)
    pool.sort(key=lambda t:t[0]["source"],reverse=True)
    starts=[]
    used=set()
    for j in range(128):
        side=1+j%2
        bucket=(j//2)%3
        for g,r in pool:
            uid=100000*(1+origin.index(g["source"]))+g["game"]
            if uid in used or r["side"]!=side or (r["behind"]>=10)+(r["behind"]>=17)!=bucket:
                continue
            if r["key"] in seen:
                continue
            seen.add(r["key"])
            used.add(uid)
            starts.append(dict(source=uid,offset=r["n"],turn=r["turn"],side=side,behind=r["behind"],
                               actions=g["actions"][:r["n"]]))
            break
        else:
            raise ValueError("起点不足")
    n=len(rows)
    x=np.empty((n,14,121),np.float32)
    mask=np.zeros((n,1281),bool)
    good,bad=np.zeros_like(mask),np.zeros_like(mask)
    counts=np.zeros(mask.shape,np.uint16)
    kind=np.array([["save","white","rally"].index(r["kind"]) for r in rows],np.int8)
    actual=np.array([q["actual"] for q in rows])
    side=np.array([q["side"] for q in rows])
    held=np.array([q["held"] for q in rows])
    urgent=np.array([q.get("urgent",False) for q in rows])
    event=np.array([q.get("event",False) for q in rows])
    by_game={}
    for j,q in enumerate(rows):
        by_game.setdefault((q["source"],q["game"]),[]).append(j)
        if q["kind"]=="save":
            good[j,q["good"]]=True
            bad[j,q["bad"]]=True
    for src in origin:
        with Store(src) as store:
            for g in games:
                if g["source"]!=src or (src,g["game"]) not in by_game:
                    continue
                raw=store.db.execute("SELECT samples FROM games WHERE id=?",(g["game"],)).fetchone()[0]
                planes,v,m,p=unpack(raw,len(g["actions"])-g["offset"])
                for j in by_game[src,g["game"]]:
                    k=rows[j]["n"]-g["offset"]
                    if p[k]!=side[j] or v[k,actual[j]]==0:
                        raise ValueError("搜索记录错位")
                    x[j],mask[j],counts[j]=planes[k],m[k],v[k]
    def stats(use):
        return dict(save=int((use&(kind==0)).sum()),exposed=int((use&urgent).sum()),
                    hit=int((use&event).sum()),bad=int(bad[use].sum()),white=int((use&(kind==1)).sum()),
                    rally=int((use&(kind==2)).sum()),rallyWhite=int((use&(kind==2)&(side==2)).sum()))
    details=dict(records=len(games),examKeys=len(tests),excluded=excluded_count,train=stats(~held),held=stats(held),
                 starts=len(starts),freshest=sum(r["source"]>=400000 for r in starts),
                 minTurn=min(r["turn"] for r in starts),maxTurn=max(r["turn"] for r in starts))
    f=io.BytesIO()
    np.savez_compressed(f,x=x,mask=mask,counts=counts,side=side,kind=kind,held=held,actual=actual,good=good,
                        bad=bad,urgent=urgent,event=event)
    atomic_write(ROOT/"focus.npz",f.getvalue())
    for file,obj in [("focus.json",rows),("data53.json",details),("starts.json",starts)]:
        atomic_write(ROOT/file,encode(obj).encode())
    print(details,flush=True)


if __name__=="__main__":
    build()
