"""Check origin, whole-game partition, exact action scores and attack proofs."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from hashlib import sha256
import json
import subprocess
import numpy as np
from .mine import HERE,sources,compile_rows
from ..m3.store import directory,encode,atomic_write


def verify(workers=7):
    base=directory("M5-02")
    blob=(base/"lessons.json").read_bytes()
    questions=json.loads(blob)
    games={(r["source"],r["game"]):r for r in sources()}
    keys=set()
    roles={}
    for q in questions:
        game=games[q["source"],q["game"]]
        take=q["n"]
        if (take<game["offset"] or q["actions"]!=game["actions"][:take]+q.get("path",[]) or
                q["key"] in keys):
            raise RuntimeError("棋谱来源不一致或重复")
        keys.add(q["key"])
        group=("Luna-M4-05"==q["source"],q["game"])
        if roles.setdefault(group,q["held"])!=q["held"]:
            raise RuntimeError("同一源局跨分组")
    totals=Counter()
    def run(rows):
        return json.loads(subprocess.check_output(["node",str(HERE/"audit_lessons.js")],input=encode(rows).encode()))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks=[pool.submit(run,questions[i:i+80]) for i in range(0,len(questions),80)]
        for i,job in enumerate(as_completed(tasks),1):
            totals.update(job.result())
            if i%10==0:
                print("verified",i,"/",len(tasks),flush=True)
    regenerated=compile_rows(questions,workers)
    with np.load(base/"lessons.npz") as z:
        if not np.array_equal(z["x"],regenerated["x"]) or not np.array_equal(z["mask"],regenerated["mask"]):
            raise RuntimeError("网络输入与局面不一致")
        data={k:z[k] for k in z.files}
    for i,q in enumerate(questions):
        if data["held"][i]!=q["held"] or data["exact"][i]!=("scores" in q):
            raise RuntimeError("标签类型错误")
        if "scores" in q:
            for a,v in q["scores"]:
                if data["targets"][i,a]!=v or data["good"][i,a]!=(v==q["best"]):
                    raise RuntimeError("训练动作分差不一致")
        elif (sorted(q["bad"])!=np.flatnonzero(data["bad"][i]).tolist() or
              sorted(q["good"])!=np.flatnonzero(data["good"][i]).tolist() or data["event"][i]!=q["event"]):
            raise RuntimeError("训练反例不一致")
    out=dict(totals,positions=len(keys),sourceFiles=sha256(blob).hexdigest(),
             arrays=sha256((base/"lessons.npz").read_bytes()).hexdigest())
    atomic_write(base/"label-audit.json",encode(out).encode())
    print(out)


if __name__=="__main__":
    verify()
