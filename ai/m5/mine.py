"""Build auditable solved positions and paired tactical decisions from training records only."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import time
import numpy as np
from ..m3.store import Store,encode,atomic_write,directory

HERE=Path(__file__).resolve().parent
CACHE=directory("M5-02")/"mining"


def run(mode,data):
    raw=subprocess.check_output(["node",str(HERE/"lessons.js"),mode],input=encode(data).encode())
    return raw if mode=="encode" else json.loads(raw)


def sources():
    records=[]
    for origin in ["Terra-M5-01","Luna-M5-01","Luna-M4-05"]:
        with Store(origin) as store:
            if store.config["maxTurns"]!=300 or store.status()["status"]!="complete":
                raise RuntimeError("训练源不完整")
            floor=1536 if origin=="Luna-M4-05" else 0
            end=2656 if floor else 160
            for i,body in store.db.execute("SELECT id,record FROM games WHERE id>=? AND id<? ORDER BY id",(floor,end)):
                if floor and i<2336 and ((i-floor)//8)%6==0:
                    continue
                g=json.loads(body)
                records.append(dict(source=origin,game=i,offset=g.get("start",{}).get("offset",0),
                                    actions=g["actions"]))
    return records


def extract(records,workers,extra=False):
    CACHE.mkdir(parents=True,exist_ok=True)
    version=sha256(b''.join((HERE/f).read_bytes() for f in ("lessons.js","endings.js","../m4/tactics.js",
                            "../environment.js","../../engine/game.js"))).digest()
    if extra:
        version+=sha256((HERE/"traps.js").read_bytes()).digest()
    chunks=[records[i:i+6] for i in range(0,len(records),6)]
    def chunk(batch):
        key=sha256(version+encode(batch).encode()).hexdigest()
        path=CACHE/(key+".json")
        if not path.is_file():
            data=(json.loads(subprocess.check_output(["node",str(HERE/"traps.js"),"pairs"],input=encode(batch).encode()))
                  if extra else run("extract",batch))
            atomic_write(path,encode(data).encode())
        return json.loads(path.read_bytes())
    print(len(records),"盘训练棋，共",len(chunks),"批",flush=True)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        jobs=[executor.submit(chunk,batch) for batch in chunks]
        start=time.perf_counter()
        for i,job in enumerate(as_completed(jobs),1):
            job.result()
            if i%20==0 or i==len(chunks):
                print(i,"/",len(chunks),round(time.perf_counter()-start,1),"s",flush=True)
    return [g for job in jobs for g in job.result()]

def compile_rows(lessons,workers):
    dt=np.dtype([("x","<f4",(14,121)),("mask","u1",(1281,))])
    def chunk(batch):
        raw=subprocess.check_output(["node",str(HERE/"pack.js")],input=encode(batch).encode())
        return np.frombuffer(raw,dtype=dt)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        packed=np.concatenate(list(pool.map(chunk,[lessons[i:i+128] for i in range(0,len(lessons),128)])))
    if len(packed)!=len(lessons):
        raise ValueError("样本编码长度有误")
    return packed


def build(workers=8):
    from .exam import bank
    games=sources()
    main=extract(games,workers)
    extra=extract(games,workers,True)
    # Evaluation inputs contribute only to an exclusion set. Never use their solutions.
    old=directory("M5-01")
    tests=bank("M5-01")+json.loads((old/"restart-Luna-912-32.json").read_bytes())["selected"]
    blocked=set(run("exclude",[q["actions"] for q in tests]))
    rows=[]
    seen=set()
    repeats=excluded=0
    for g,u,v in zip(games,main,extra,strict=True):
        for part in (u,v):
            if (part["source"],part["game"])!=(g["source"],g["game"]):
                raise ValueError("题库来源不一致")
        tag=g["game"]+(0 if g["source"]=="Luna-M4-05" else 10000)
        for q in u["out"]+v["out"]:
            if not g["offset"]<=q["n"]<len(g["actions"]):
                raise ValueError("使用了续弈前缀")
            if q["key"] in blocked:
                excluded+=1
                continue
            if q["key"] in seen:
                repeats+=1
                continue
            seen.add(q["key"])
            actions=g["actions"][:q["n"]]+q.get("path",[])
            rows.append(dict(q,source=g["source"],game=g["game"],held=(tag%7==0),actions=actions))
    n=len(rows)
    packed=compile_rows(rows,workers)
    exact=np.array(["scores" in r for r in rows])
    held=np.array([r["held"] for r in rows])
    good=np.zeros((n,1281),bool)
    bad=np.zeros_like(good)
    # -127 is outside the actual range [-121,121].
    targets=np.full(good.shape,-127,dtype=np.int8)
    decisive=np.zeros(n,bool)
    event=np.zeros(n,bool)
    for i,r in enumerate(rows):
        if exact[i]:
            for action,value in r["scores"]:
                targets[i,action]=value
                good[i,action]=value==r["best"]
            decisive[i]=r["best"]>0 and any(v<=0 for a,v in r["scores"])
        else:
            good[i,r["good"]]=True
            bad[i,r["bad"]]=True
            event[i]=r["event"]
    def stats(mask):
        return dict(exact=int((exact&mask).sum()),critical=int((decisive&mask).sum()),
                    counter=int((~exact&mask).sum()),mistakes=int(bad[mask].sum()),
                    actualLoss=int((event&mask).sum()),jumps=sum(bool(r.get("path")) for i,r in enumerate(rows) if mask[i]),
                    horizons=[sum(bool(exact[i]) and int(r["turn"]==300-k) for i,r in enumerate(rows) if mask[i]) for k in (1,2,3)])
    details=dict(records=len(games),examKeys=len(blocked),excluded=excluded,duplicate=repeats,
                 skipped=sum(g["skipped"] for g in main),solved=sum(g["solved"] for g in main),
                 train=stats(~held),held=stats(held))
    stream=io.BytesIO()
    np.savez_compressed(stream,x=packed["x"],mask=packed["mask"].astype(bool),good=good,bad=bad,
                        targets=targets,exact=exact,held=held,critical=decisive,event=event)
    root=directory("M5-02")
    atomic_write(root/"lessons.npz",stream.getvalue())
    atomic_write(root/"lessons.json",encode(rows).encode())
    atomic_write(root/"dataset.json",encode(details).encode())
    print(details,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--workers",type=int,default=8)
    build(parser.parse_args().workers)
