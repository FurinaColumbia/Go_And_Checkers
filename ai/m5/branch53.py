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
from ..m4.practice import read_asset
from ..m4.league import digest
from .setup import digest_history
from .focus import Focus


def create(label="M5-03",focus=320,steps=80):
    name="Terra-"+label
    if directory(name).exists() or focus<=0 or steps<=0:
        raise ValueError("任务已存在或步数无效")
    root=directory(label)
    with Store("Terra-M5-02") as source,lease(source.path),Store("Luna-M5-01") as control:
        p,live,blob=source.load()
        if (source.status()["status"]!="complete" or p["updates"]!=1776 or p["done"]!=160 or
                live or p["pending"] or control.status()["status"]!="complete"):
            raise ValueError("需要已完成的 Terra M5-02 和 Luna M5-01 存档")
        cfg=copy.deepcopy(source.config)
        spec=cfg["m5"]
        step=p["updates"]
        original=digest(source,step)
        verified=json.loads((source.path/"audit.json").read_bytes())
        if verified["checkpoint"]!=hashlib.sha256(blob).hexdigest():
            raise ValueError("训练存档与原校验不一致")
        prior=json.loads((directory("M5-02")/"summary.json").read_bytes())["weights"]
        if original!=prior[str(step)] or digest(control,912)!=prior["Luna"]:
            raise ValueError("历史快照已经改变")
        files={f:read_asset(source,f).read() for f in cfg["practice"]["files"] if f!="starts.json"}
        for f in ("focus.npz","focus.json","data53.json","starts.json"):
            files[f]=(root/f).read_bytes()
        data=Focus(io.BytesIO(files["focus.npz"]))
        stats=json.loads(files["data53.json"])
        if len(data.x)!=sum(stats[group][k] for group in ("train","held") for k in ("save","white","rally")):
            raise ValueError("专项样本数错误")
        starts=json.loads(files["starts.json"])
        if len(starts)!=128 or len({r["source"] for r in starts})!=128:
            raise ValueError("需要128个独立训练起点")
        cfg["starts"]["count"]=len(starts)
        cfg["practice"]["files"]={f:hashlib.sha256(v).hexdigest() for f,v in files.items()}
        cfg["lessons"].update(parent=source.name,step=step,checkpoint=verified["checkpoint"],
                           parentWeight=original,control=control.name,controlStep=912,controlWeight=prior["Luna"],
                           focus=focus,exactWeight=.23,trapWeight=.23)
        cfg["focus53"]=dict(immediate=.46,white=.21,rally=.24,assets=stats)
        # Reproduce the exact effective deque of the preceding run (32 + 160 games).
        records=[tuple(r) for r in source.db.execute("SELECT record,samples FROM history ORDER BY id")]
        records.extend(tuple(r) for r in source.db.execute("SELECT record,samples FROM games ORDER BY id"))
        history=[(i,*record) for i,record in enumerate(records[-cfg["window"]:])]
        spec.update(history=digest_history(history),historyGames=len(history),warm=step+focus,
                    label=label,steps=steps,distill=0.)
        # The child starts at step 1776, and --initial addresses the same inference weights.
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
    p.add_argument("--label",default="M5-03")
    create(**vars(p.parse_args()))
