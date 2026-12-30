"""Prepare an immutable, redistributable M6 training set from local training records."""
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import argparse
import io
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import tempfile
import zipfile
import numpy as np

from ..m3.store import Store, directory, encode, atomic_write
from ..m3.learner import unpack
from ..m4.starts import sample_count
from ..m4.practice import read_asset
from ..m5.mine import run
from .registry import DEFAULT,load_roster,save_file

HERE=Path(__file__).resolve().parent


def read(f):
    return json.loads(f.read_bytes())


def bytes_hash(b):
    return sha256(b).hexdigest()


def checked(label=DEFAULT):
    root=directory(label)/"assets"
    info=read(root/"index.json")
    if info["format"]!="chiqi/lessons/1":
        raise ValueError("训练资料版本不匹配")
    for name,h in info["files"].items():
        if Path(name).name!=name or bytes_hash((root/name).read_bytes())!=h:
            raise ValueError(f"训练资料校验失败 {name}")
    return info


def prepare(label=DEFAULT):
    root=directory(label)
    if (root/"assets").exists():
        return checked(label)
    load_roster(label,"initial")
    from ..m5.mine53 import excluded
    from ..m5.mine import sources
    blocked=excluded()
    prev=directory("M5-03")
    audit=read(prev/"audit.json")
    for entries in read(prev/"bank53.json").values():
        blocked.update(q["key"] for q in entries)
    test_keys=set(blocked)
    records=sources()
    for src in ("Terra-M5-02","Terra-M5-03"):
        with Store(src) as s:
            for i,b in s.db.execute("SELECT id,record FROM games ORDER BY id"):
                g=json.loads(b)
                records.append(dict(source=src,game=i,actions=g["actions"],offset=g.get("start",{}).get("offset",0)))
    for src in ("Terra-M5-01","Terra-M5-03"):
        blocked.update(run("exclude",[q["actions"] for q in read(directory(src)/"starts.json")]))
    for file in (directory("M5-02")/"lessons.json",prev/"focus.json"):
        blocked.update(q["key"] for q in read(file))
    def batch(chunk):
        out=subprocess.check_output(["node",str(HERE/"curriculum.js")],input=encode(chunk).encode())
        return json.loads(out)
    print("筛选",len(records),"局原始训练棋",flush=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=[g for chunk in pool.map(batch,[records[i:i+12] for i in range(0,len(records),12)]) for g in chunk]
    bank=defaultdict(list)
    drills=[]
    for g,found in zip(records,results,strict=True):
        tag=g["game"]+(0 if g["source"]=="Luna-M4-05" else 10000)
        held=tag%7==0
        src=dict(source=g["source"],game=g["game"])
        for d in found["drills"]:
            if d["key"] in blocked:
                continue
            blocked.add(d["key"])
            drills.append(dict(d,**src,held=held,actions=g["actions"][:d["n"]]))
        if not held:
            for q in found["starts"]:
                bank[q["side"],q["group"]].append(dict(q,**src,offset=q["n"],actions=g["actions"][:q["n"]]))
    rng=random.Random(6101)
    groups=("lead","trail","even")
    for choices in bank.values():
        rng.shuffle(choices)
    starts=[]
    used=set()
    # Preserve exact colour and group balance, without inspecting final winners.
    while True:
        block=[]
        for group in groups:
            for side in (1,2):
                choices=bank[side,group]
                while choices:
                    q=choices.pop()
                    src=q["source"],q["game"]
                    if q["key"] in blocked or src in used:
                        continue
                    used.add(src)
                    blocked.add(q["key"])
                    block.append(q)
                    break
        if len(block)!=6:
            break
        starts.extend(block)
    if len(starts)<120 or len(drills)<300:
        raise ValueError("有效训练局面过少")
    if any(q["key"] in test_keys for q in drills+starts):
        raise RuntimeError("检测到评测泄漏")
    n=len(drills)
    x=np.empty((n,14,121),np.float32)
    mask=np.zeros((n,1281),bool)
    good,bad=np.zeros_like(mask),np.zeros_like(mask)
    by_game=defaultdict(list)
    for j,q in enumerate(drills):
        by_game[q["source"],q["game"]].append(j)
        good[j,q["good"]]=True
        bad[j,q["bad"]]=True
    with tempfile.TemporaryDirectory(dir=root,prefix=".m6-lessons-") as tmp:
        dest=Path(tmp)/"assets"
        dest.mkdir()
        paths={}
        def write(name,raw):
            atomic_write(dest/name,raw)
            paths[name]=bytes_hash(raw)
        # A small seed window is useful before the first shared round has finished.
        seeds=[]
        for src in sorted({g["source"] for g in records}):
            with Store(src) as store:
                for g in records:
                    if g["source"]!=src:
                        continue
                    indices=by_game[src,g["game"]]
                    if not indices:
                        continue
                    raw=store.db.execute("SELECT samples FROM games WHERE id=?",(g["game"],)).fetchone()[0]
                    planes,v,m,p=unpack(raw,len(g["actions"])-g["offset"])
                    for j in indices:
                        k=drills[j]["n"]-g["offset"]
                        if k<0 or p[k]!=drills[j]["side"] or not v[k,g["actions"][drills[j]["n"]]]:
                            raise RuntimeError("棋谱前缀或行棋方错位")
                        x[j],mask[j]=planes[k],m[k]
                if src=="Luna-M4-05":
                    continue
                eligible=[r for r in store.db.execute("SELECT id,record,samples FROM games ORDER BY id DESC")
                          if (r[0]+10000)%7 and (src,r[0]) not in used][:16]
                seeds.append([(dict(json.loads(b),sourceJob=src),raw) for i,b,raw in eligible])
        history=io.BytesIO()
        seed_rows=[z for group in zip(*seeds,strict=True) for z in group]
        with zipfile.ZipFile(history,"w") as f:
            f.writestr("index.json",encode([r for r,raw in seed_rows]))
            for j,(row,raw) in enumerate(seed_rows):
                unpack(raw,sample_count(row))
                f.writestr(str(j),raw)
        write("seed.zip",history.getvalue())
        held=np.array([d["held"] for d in drills])
        events=np.array([d["event"] for d in drills])
        white=np.array([d["side"]==2 for d in drills])
        if (not np.isfinite(x).all() or np.any((good|bad)&~mask) or np.any(good&bad) or
                not good.any(1).all() or not bad.any(1).all() or not np.any(events&~held)):
            raise ValueError("中型棋群标签不一致")
        buff=io.BytesIO()
        np.savez_compressed(buff,x=x,mask=mask,bad=bad,good=good,held=held,events=events,white=white)
        write("medium.npz",buff.getvalue())
        write("medium.json",encode(drills).encode())
        write("starts.json",encode(starts).encode())
        with Store("Terra-M5-03") as store:
            for file in ("drills.npz","closing.npz","recovery.npz","reply.npz","lessons.npz","focus.npz"):
                write(file,read_asset(store,file).read())
            older=read_asset(store,"Luna-step7135.pt").read()
        history_models={}
        for job,tier,key,step in (("Luna-M5-01","Luna","Luna",912),("Terra-M5-03","Terra","2496",2496),
                                  ("Luna-M4-05","Luna","Luna7135",7135)):
            raw=older if step==7135 else (directory(job)/f"{tier}-step{step}.pt").read_bytes()
            if step!=7135 and bytes_hash(raw)!=audit["weights"][key]:
                raise ValueError("历史对手发生变化")
            item=save_file(dest,tier,step,raw,load_roster(label,"initial")[tier]["parameters"],job,False)
            history_models[f"{tier}-{step}"]=item
            paths[item["sha256"]+".pt"]=item["sha256"]
        info=dict(format="chiqi/lessons/1",files=paths,opponents=history_models,records=len(records),
                  prior=len(seed_rows),excluded=len(test_keys),medium=int((~held).sum()),held=int(held.sum()),
                  events=int((events&~held).sum()),starts=len(starts),startsPerGroup=len(starts)//6)
        atomic_write(dest/"index.json",encode(info).encode())
        dest.rename(root/"assets")
    return checked(label)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--label",default=DEFAULT)
    result=prepare(parser.parse_args().label)
    print({k:v for k,v in result.items() if k not in ("files","opponents")})
