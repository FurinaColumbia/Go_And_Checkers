"""Independent validation of mined input planes, legality, lines and splits."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import subprocess
import numpy as np
from ..m3.store import Store,atomic_write,encode
from .mine53 import ROOT,records,excluded,HERE
from .trials import read
from .focus import Focus
from .mine import run


def verify():
    rows=read(ROOT/"focus.json")
    starts=read(ROOT/"starts.json")
    bank=read(ROOT/"bank53.json")
    blocked=excluded()
    blocked.update(r["key"] for c in bank.values() for r in c)
    keys=[q["key"] for q in rows]+run("exclude",[q["actions"] for q in starts])
    if len(set(keys))!=len(keys) or blocked.intersection(keys):
        raise RuntimeError("重复局面或评测局面混入")
    data=Focus(ROOT/"focus.npz")
    if len(rows)!=len(data.x):
        raise RuntimeError("标签数有误")
    files=["focus.json","focus.npz","data53.json","starts.json"]
    hashes={file:sha256((ROOT/file).read_bytes()).hexdigest() for file in files}
    with Store("Terra-M5-03") as s:
        if not all(s.config["practice"]["files"][k]==v for k,v in hashes.items()):
            raise RuntimeError("训练文件有变化")
    groups={}
    for g in records():
        groups[g["source"],g["game"]]=dict(game=g,rows=[],indices=[])
    for q in starts:
        src,i=divmod(q["source"],100000)
        g=groups["Terra-M5-02" if src==4 else "Terra-M5-01",i]
        if (i+10000)%7==0 or "start" in g:
            raise RuntimeError("起点分组错误")
        g["start"]=q
    for i,q in enumerate(rows):
        g=groups[q["source"],q["game"]]
        held=(q["game"]+(0 if q["source"]=="Luna-M4-05" else 10000))%7==0
        if (q["held"]!=held or data.held[i]!=held or data.side[i]!=q["side"] or
            q["kind"]!=("save","white","rally")[data.kind[i]] or data.actual[i]!=q["actual"] or
            sorted(q.get("good",[]))!=np.flatnonzero(data.good[i]).tolist() or
            sorted(q.get("bad",[]))!=np.flatnonzero(data.bad[i]).tolist()):
            raise RuntimeError("标签和数组不一致")
        g["rows"].append(q)
        g["indices"].append(i)
    def chunk(batch):
        raw=subprocess.check_output(["node",str(HERE/"audit53.js")],input=encode(batch).encode())
        out=json.loads(raw)
        expected=sha256()
        for g in batch:
            for i in g["indices"]:
                expected.update(data.x[i].tobytes())
                expected.update(data.mask[i].tobytes())
        if out["hash"]!=expected.hexdigest():
            raise RuntimeError("特征或合法动作与原棋谱有差异")
        return out["stats"]
    inputs=list(groups.values())
    counts=Counter()
    with ThreadPoolExecutor(max_workers=6) as pool:
        for stats in pool.map(chunk,[inputs[i:i+16] for i in range(0,len(inputs),16)]):
            counts.update(stats)
    if counts["labels"]!=len(rows) or counts["starts"]!=len(starts):
        raise RuntimeError("复核数量有误")
    audit=dict(counts=counts,blocked=len(blocked),hashes=hashes)
    atomic_write(ROOT/"focus-audit.json",encode(audit).encode())
    print(audit,flush=True)


if __name__=="__main__":
    verify()
