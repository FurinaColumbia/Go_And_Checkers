"""Fork the finished Terra job, retain its entire optimizer state and replay window."""
import argparse
import copy
import hashlib
import io
import json
import tempfile
from pathlib import Path
import torch
from ..m3.store import Store,directory,encode,lease
from ..m4.starts import catalog
from ..m4.practice import read_asset
from ..m4.league import digest
from .setup import digest_history
from .study import Lessons


def create(label="M5-02",focus=384,steps=96):
    name="Terra-"+label
    if directory(name).exists() or focus<=0 or steps<=0:
        raise ValueError("任务已存在或步数无效")
    root=directory(label)
    with Store("Terra-M5-01") as source,lease(source.path),Store("Luna-M5-01") as control:
        p,live,blob=source.load()
        if (source.status()["status"]!="complete" or p["updates"]!=912 or p["done"]!=160 or
                live or p["pending"] or control.status()["status"]!="complete"):
            raise ValueError("需要两个已完成的 M5-01 存档")
        cfg=copy.deepcopy(source.config)
        spec=cfg["m5"]
        step=p["updates"]
        original=digest(source,step)
        verified=json.loads((source.path/"audit.json").read_bytes())
        if verified["checkpoint"]!=hashlib.sha256(blob).hexdigest():
            raise ValueError("训练存档与原校验不一致")
        snapshots=json.loads((directory("M5-01")/"summary.json").read_bytes())["models"]
        for store,record in zip((control,source),snapshots,strict=True):
            if digest(store,step)!=record["weights"][str(step)]:
                raise ValueError("历史快照已经改变")
        files={f:read_asset(source,f).read() for f in cfg["practice"]["files"]}
        assets=json.loads((root/"dataset.json").read_bytes())
        for f in ("lessons.npz","lessons.json","dataset.json"):
            files[f]=(root/f).read_bytes()
        data=Lessons(io.BytesIO(files["lessons.npz"]))
        if len(data.x)!=sum(c[k] for c in (assets["train"],assets["held"]) for k in ("exact","counter")):
            raise ValueError("题目数与索引不一致")
        used={json.loads(r[0]).get("start",{}).get("source") for r in source.db.execute("SELECT record FROM games")}
        remaining=[q for q in catalog(source) if q["source"] not in used]
        if len(remaining)<128:
            raise ValueError("可用起点过少")
        files["starts.json"]=encode(remaining).encode()
        cfg["starts"]["count"]=len(remaining)
        cfg["practice"]["files"]={f:hashlib.sha256(v).hexdigest() for f,v in files.items()}
        cfg["lessons"]=dict(parent=source.name,step=step,checkpoint=verified["checkpoint"],
                           parentWeight=original,control=control.name,controlWeight=digest(control,step),
                           focus=focus,exactWeight=.32,trapWeight=.28,assets=assets)
        # Reproduce the exact effective deque of the preceding run (32 + 160 games).
        records=[tuple(r) for r in source.db.execute("SELECT record,samples FROM history ORDER BY id")]
        records.extend(tuple(r) for r in source.db.execute("SELECT record,samples FROM games ORDER BY id"))
        history=[(i,*record) for i,record in enumerate(records[-cfg["window"]:])]
        spec.update(history=digest_history(history),historyGames=len(history),warm=step+focus,
                    label=label,steps=steps,distill=0.)
        # The child starts at step 912, and --initial addresses the same inference weights.
        saved=(source.path/f"Terra-step{step}.pt").read_bytes()
        snapshot=torch.load(io.BytesIO(saved),map_location="cpu",weights_only=True)
        snapshot["step"]=0
        f=io.BytesIO()
        torch.save(snapshot,f)
        files["Terra-step0.pt"]=f.getvalue()
        spec["initial"]=hashlib.sha256(files["Terra-step0.pt"]).hexdigest()
        files["Terra.pt"]=files[f"Terra-step{step}.pt"]=saved
        progress=dict(done=0,current=0,updates=step,decisions=0,round=0,active=0,
                      pending=focus,phase="study",skipped=0,seconds=0.,latest=dict(step=step),
                      evaluations=0,sums=[0.]*6,wave={},limits=0,black=0,white=0,draws=0,
                      parameters=p["parameters"])
        with tempfile.TemporaryDirectory(dir=root.parent,prefix=".m5-study-") as tmp:
            with Store(name,cfg,staging=Path(tmp)) as dst:
                for fn,raw in files.items():
                    (dst.path/fn).write_bytes(raw)
                with dst.db:
                    dst.db.execute("CREATE TABLE history(id INTEGER PRIMARY KEY,record TEXT,samples BLOB)")
                    dst.db.executemany("INSERT INTO history VALUES(?,?,?)",history)
                dst.save(progress,[],blob,"ready",[])
                if dst.load()[2]!=blob:
                    raise ValueError("优化器和模型状态继承失败")
            (Path(tmp)/name).rename(directory(name))
    print(name,"继承",step,"步和",len(history),"盘经验，专项更新",focus,"步，再训练",cfg["games"],"局",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--label",default="M5-02")
    create(**vars(p.parse_args()))

