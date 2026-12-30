"""Deterministic starts from training records only, with a replayable prefix."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import subprocess

from ..m3.store import encode


def build(source,first):
    cfg=source.config
    # Use the same whole-game split as the previous exercises. Never mine
    # a league or benchmark match, nor choose examples by the eventual result.
    records={i:json.loads(row)["actions"] for i,row in source.db.execute(
        "SELECT id,record FROM games WHERE id>=? ORDER BY id",(first,))
        if ((i-first)//8)%6!=0}
    encoded=encode(dict(maxTurns=cfg["maxTurns"],records=[
        dict(id=i,actions=a) for i,a in records.items()])).encode()
    data=json.loads(subprocess.check_output(["node",str(Path(__file__).with_suffix(".js")),"mine"],
                                             input=encoded))
    buckets=defaultdict(list)
    for row in data:
        buckets[row[3],int(row[4]>=10)+int(row[4]>=17)].append(row)
    rng=random.Random(cfg["seed"]+first)
    for bucket in buckets.values():
        rng.shuffle(bucket)
    seen=set()
    result=[]
    for i in range(len(records)):
        side=1+i%2
        for delta in range(3):
            bucket=buckets[side,(i//2+delta)%3]
            while bucket and bucket[-1][0] in seen:
                bucket.pop()
            if bucket:
                game,n,turn,side,behind=bucket.pop()
                seen.add(game)
                result.append(dict(source=game,offset=n,turn=turn,side=side,behind=behind,
                                   actions=records[game][:n]))
                break
        else:
            break
    return result[:len(result)//2*2]


def catalog(store):
    blob=(store.path/"starts.json").read_bytes()
    if hashlib.sha256(blob).hexdigest()!=store.config["practice"]["files"]["starts.json"]:
        raise ValueError("劣势起点文件已变更")
    data=json.loads(blob)
    if not data or len(data)%2 or len({r["source"] for r in data})!=len(data):
        raise ValueError("起点库局号不唯一或未配对")
    for i,r in enumerate(data):
        if r["offset"]!=len(r["actions"]) or r["side"]!=1+i%2:
            raise ValueError("劣势起点动作数或执色有误")
    return data


def new_game(cfg,starts,index):
    item=dict(id=index,actions=[],policies=[])
    if starts is None:
        return item
    offset=index-cfg["practice"]["start"]
    wave,j=divmod(offset,cfg["actors"])
    cfg0=cfg["starts"]
    cycle,slot=divmod(wave,len(cfg["practice"]["schedule"]))
    if offset<0:
        raise ValueError("起点局号错误")
    if slot==cfg0["empty"]:
        return item
    prior_empty=cycle+int(slot>cfg0["empty"])
    k=(offset-prior_empty*cfg["actors"])%len(starts)
    data=starts[k].copy()
    item.update(actions=data.pop("actions").copy(),start=dict(data,index=k))
    return item


def sample_count(row):
    return len(row["actions"])-row.get("start",{}).get("offset",0)


def summary(wave,row):
    trace=row["trace"]
    if trace["roots"]!=sample_count(row) or trace["full"]<trace["short"]:
        raise RuntimeError("搜索深度统计不一致")
    joined=wave.setdefault("depth",dict.fromkeys(trace,0))
    for k,v in trace.items():
        joined[k]=max(v,joined[k]) if k in ("peak","shortPeak") else joined[k]+v
    if not row.get("start"):
        return
    s=row["start"]
    z=wave.setdefault("restarts",dict(games=0,white=0,whiteWins=0,wins=0,draws=0,behind=0,offset=0,turn=0))
    win=s["side"]==row["summary"]["winner"]
    z["games"]+=1
    z["white"]+=int(s["side"]==2)
    z["whiteWins"]+=int(win and s["side"]==2)
    z["wins"]+=int(win)
    z["draws"]+=int(not row["summary"]["winner"])
    for k in ("behind","offset","turn"):
        z[k]+=s[k]
