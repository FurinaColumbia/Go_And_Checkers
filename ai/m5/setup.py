"""Create independent, matched M5 jobs without modifying the M4 parent."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import numpy as np
from ..m3.store import Store, directory, encode, lease
from ..m3.train import configure, topology, torch
from ..m3.model import Network
from ..m4.league import champion
from ..m4.learn import curriculum
from ..m4.practice import read_asset
from ..m4.recovery import Recovery
from ..m4.starts import catalog
from .transfer import transfer,check


def digest_history(rows):
    digest=hashlib.sha256()
    for i,record,samples in rows:
        digest.update(i.to_bytes(8,"little"))
        digest.update(record.encode())
        digest.update(samples)
    return digest.hexdigest()


def create(parent="Luna-M4-05",label="M5-01",actors=32,warm=512,steps=80):
    configure("cpu")
    if not (8<=actors<=64 and actors%8==0 and warm>=1 and steps>=1):
        raise ValueError("每批应为 8 至 64 局且为 8 的倍数，更新步数必须为正")
    names=[f"{tier}-{label}" for tier in ("Luna","Terra")]
    if any(directory(name).exists() for name in names):
        raise ValueError("已存在同名任务。请恢复原任务或选择新编号")
    with Store(parent) as source,lease(source.path):
        cfg=source.config
        if (source.status()["status"]!="complete" or not cfg.get("starts")
                or cfg["tier"]!="Luna" or cfg.get("m5")):
            raise ValueError("需要已完成且带劣势起点的 Luna M4 任务")
        progress,_,_=source.load()
        step=champion(source)
        schedule=cfg["practice"]["schedule"]
        if step not in schedule:
            raise ValueError("需要在历史对手中保留当前冠军")
        files={name:read_asset(source,name).read() for name in
               ["drills.npz","closing.npz","recovery.npz"]+[f"Luna-step{k}.pt" for k in sorted(set(schedule))]}
        x,mask,y,held=curriculum(source)
        buffer=io.BytesIO()
        np.savez_compressed(buffer,x=x,mask=mask,y=y,held=held)
        files["reply.npz"]=buffer.getvalue()
        positions=catalog(source)
        used={json.loads(row[0]).get("start",{}).get("source") for row in source.db.execute(
            "SELECT record FROM games WHERE id>=?",(cfg["practice"]["start"],))}
        remaining=[s for s in positions if s["source"] not in used]
        if len(remaining)<actors*(len(schedule)-1):
            raise ValueError("未使用的劣势起点数量不足")
        files["starts.json"]=encode(remaining).encode()
        history=[tuple(r) for r in source.db.execute(
            "SELECT id, record, samples FROM games ORDER BY id DESC LIMIT ?",(cfg["window"],))][::-1]
        spec=dict(parent=parent,sourceStep=step,sourceGames=progress["done"],history=digest_history(history),
                  historyGames=len(history),warm=warm,steps=steps,distill=.40,label=label,opponents=sorted(set(schedule)))
        base=dict(tier="Luna",seed=20261230,maxTurns=cfg["maxTurns"],batch=128,lr=0.000055,
                  window=cfg["window"],simulations=32,actors=actors,games=actors*len(schedule),endgame=True,
                  m4=dict(parentStep=0,parentGames=0,rankFrom=0,passWeight=cfg["m4"]["passWeight"],emaDecay=.99),
                  practice=dict(start=0,step=0,parent=parent,schedule=schedule,
                  files={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}),
                  starts=dict(previousSimulations=16,empty=cfg["starts"]["empty"],count=len(remaining)),
                  closing=dict(cycle=8,anchor=step),recovery=cfg["recovery"],m5=spec)
        layout=topology()
        old=Network(layout,"Luna").eval()
        old.load_state_dict(torch.load(io.BytesIO(files[f"Luna-step{step}.pt"]),map_location="cpu",weights_only=True)["net"])
        recovery=Recovery(io.BytesIO(files["recovery.npz"]))
        with tempfile.TemporaryDirectory(dir=directory(parent).parent,prefix=".m5-") as temp:
            for tier,name in zip(("Luna","Terra"),names):
                torch.manual_seed(base["seed"])
                new=Network(layout,tier).eval()
                transfer(old,new)
                comparison=check(old,new,recovery.x,recovery.mask)
                if comparison["different"]:
                    raise ValueError("扩容后首选走法不同")
                print(name,comparison,flush=True)
                stream=io.BytesIO()
                torch.save(dict(tier=tier,step=0,net=new.state_dict()),stream)
                data=stream.getvalue()
                run=dict(base,tier=tier,m5=dict(spec,initial=hashlib.sha256(data).hexdigest(),comparison=comparison))
                # Build outside the public job list, then publish a whole folder.
                with Store(name,run,staging=Path(temp)) as dst:
                    for file,raw in files.items():
                        (dst.path/file).write_bytes(raw)
                    (dst.path/f"{tier}-step0.pt").write_bytes(data)
                    (dst.path/f"{tier}.pt").write_bytes(data)
                    with dst.db:
                        dst.db.execute("CREATE TABLE history(id INTEGER PRIMARY KEY,record TEXT,samples BLOB)")
                        dst.db.executemany("INSERT INTO history VALUES (?,?,?)",history)
            for name in names:
                (Path(temp)/name).rename(directory(name))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--parent",default="Luna-M4-05")
    parser.add_argument("--label",default="M5-01")
    args=parser.parse_args()
    create(args.parent,args.label)

