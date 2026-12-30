"""Make a self-contained M4 training branch with immutable sparring partners."""
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

from ..m3.store import Store,directory,encode,lease,version
from .league import champion


def bake(source, count):
    import numpy as np
    start=max(0,count-min(source.config["window"],192))
    records=[]
    for key,record in source.db.execute("SELECT id,record FROM games WHERE id>=? AND id<? ORDER BY id",
                                        (start,count)):
        records.append(dict(id=key,held=(key-start)%6==0,actions=json.loads(record)["actions"]))
    if len(records)!=count-start:
        raise ValueError("训练源对局不完整")
    output=subprocess.check_output(["node",str(Path(__file__).with_name("drills.js"))],
        input=encode(dict(records=records,maxTurns=source.config["maxTurns"])).encode())
    rows=np.frombuffer(output,dtype="<f4").reshape(-1,2+14*121+2*1281)
    if not len(rows) or not np.any((rows[:,0]==0)&(rows[:,1]==0)) or not np.any((rows[:,0]==0)&(rows[:,1]==1)):
        raise ValueError("原任务近期对局不足以提取保气和停着训练样本")
    out=io.BytesIO()
    np.savez_compressed(out,x=rows[:,2:2+14*121].reshape(-1,14,121),
                    safe=rows[:,-2562:-1281].astype(bool),bad=rows[:,-1281:].astype(bool),
                    held=rows[:,0].astype(bool),isPass=rows[:,1].astype(bool))
    return out.getvalue()


def closing_data(source,first):
    import numpy as np
    # Group the split in sets of eight so that both colours and all
    # opponent types have examples on both sides of the split.
    records=[dict(id=k,held=((k-first)//8)%6==0,actions=json.loads(row)["actions"])
             for k,row in source.db.execute("SELECT id,record FROM games WHERE id>=? ORDER BY id",(first,))]
    output=subprocess.check_output(["node",str(Path(__file__).with_name("closing_data.js"))],
        input=encode(dict(games=records,maxTurns=source.config["maxTurns"])).encode())
    f=4+14*121
    rows=np.frombuffer(output,dtype="<f4").reshape(-1,f+1281+242)
    stream=io.BytesIO()
    np.savez_compressed(stream,games=rows[:,0].astype(int),held=rows[:,1].astype(bool),margin=rows[:,2],
                        turns=rows[:,3],x=rows[:,4:f].reshape(-1,14,121),legal=rows[:,f:f+1281].astype(bool),
                        safe=rows[:,-242:-121].astype(bool),preferred=rows[:,-121:].astype(bool))
    from .conversion import Conversion
    data=Conversion(io.BytesIO(stream.getvalue()))
    print(f"收官训练题 {len(data.ids)}　独立诊断 {len(data.test)}　训练题中领先至少 25 分 {len(data.large)}",flush=True)
    return stream.getvalue()


def branch(parent,name,games,mentor=None,closing=False,actors=64,recovery=False,disadvantage=False,simulations=32):
    from ..m3.train import torch
    dst=directory(name)
    if dst.exists():
        raise ValueError("同名训练已存在，请使用继续训练")
    with Store(parent) as source,lease(source.path):
        p,active,data=source.load()
        cfg=source.config
        recovery=recovery or bool(cfg.get("recovery"))
        if (source.status()["status"]!="complete" or active or not data or p["pending"]
                or p["done"]!=cfg["games"] or not cfg.get("m4") or bool(cfg.get("practice"))!=closing):
            raise ValueError("收官分支需要已完成的混合训练，首次混合需要已完成的原 M4 任务")
        if not 1<=games<=1000000-p["done"]:
            raise ValueError("追加局数超出范围")
        if recovery and not cfg.get("closing"):
            raise ValueError("中盘训练需要已完成的强手收官任务")
        if disadvantage and (not cfg.get("recovery") or not cfg["simulations"]<simulations<=4096):
            raise ValueError("劣势续训需要已完成的中盘分支，模拟次数要高于上轮且不超过 4096")
        if cfg.get("starts"):
            raise ValueError("给已有劣势起点任务追加训练请用 resume --add-games")
        base=champion(source)
        if closing:
            if not 8<=actors<=min(256,cfg["window"]) or actors%8:
                raise ValueError("并行局数需为 8 的倍数且不超过经验池")
            previous=list(dict.fromkeys(cfg["practice"]["schedule"]))
            schedule=[base]+[k for k in previous if k!=base]+[base]
            if disadvantage:
                # Place an empty-board wave in the middle. Each frozen
                # opponent also gets a full wave with the learner behind.
                others=[k for k in previous if k!=base]
                schedule=others[:2]+[base]+others[2:]+[base]
        else:
            schedule=[base,mentor,base]
            if not mentor or not 0<mentor<p["updates"] or base==mentor:
                raise ValueError("请选择一个不同于在任模型的历史步数")
        files={}
        for step in sorted(set(schedule+[p["updates"]])):
            filename=f'{cfg["tier"]}-step{step}.pt'
            blob=(source.path/filename).read_bytes()
            frozen=torch.load(io.BytesIO(blob),map_location="cpu",weights_only=True)
            if frozen["step"]!=step or frozen["tier"]!=cfg["tier"]:
                raise ValueError("历史模型与指定步数不一致")
            files[filename]=blob
        if closing:
            from .practice import read_asset
            files["drills.npz"]=read_asset(source,"drills.npz").getvalue()
            if disadvantage:
                from .starts import build
                settings=cfg["recovery"]
                files["closing.npz"]=read_asset(source,"closing.npz").getvalue()
                files["recovery.npz"]=read_asset(source,"recovery.npz").getvalue()
                positions=build(source,settings["first"])
                if len(positions)<actors:
                    raise ValueError("缺少成对的黑白劣势起点")
                files["starts.json"]=encode(positions).encode()
                print(f"已选 {len(positions)} 个不同训练局的中盘起点，模拟次数 {cfg['simulations']} → {simulations}",flush=True)
            elif recovery:
                from .recovery import build
                print("从混合训练棋谱提取执白中盘、劣势反击和多步保气题。",flush=True)
                settings=dict(first=cfg.get("recovery",{}).get("first",cfg["closing"]["previousStart"]),
                              minimum=12,opening=18,explore=.06)
                files["closing.npz"]=read_asset(source,"closing.npz").getvalue()
                files["recovery.npz"]=build(source,settings["first"],settings["minimum"])
            else:
                print("正在从上轮混合训练对局提取优势收官题。",flush=True)
                files["closing.npz"]=closing_data(source,cfg["practice"]["start"])
        else:
            print("从训练库提取保气和主动停着样本，按整局留出诊断题。",flush=True)
            files["drills.npz"]=bake(source,p["done"])
        digests={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
        practice=dict(parent=parent,start=p["done"],step=p["updates"],startRound=p["round"],
                      startSeconds=p["seconds"],startDecisions=p["decisions"],startLimits=p["limits"],
                      digest=hashlib.sha256(data).hexdigest(),schedule=schedule,files=digests)
        config=dict(cfg,games=p["done"]+games,practice=practice)
        if closing:
            config.update(actors=actors,closing=dict(previousStart=cfg["practice"]["start"],
                          previousStep=cfg["practice"]["step"],anchor=base,cycle=8))
            if recovery:
                config["recovery"]=settings
            if disadvantage:
                config.update(simulations=simulations,starts=dict(empty=min(2,len(others)),
                    previousSimulations=cfg["simulations"],count=len(positions),
                    benchmark=cfg["closing"]["anchor"],benchmarkParent=cfg["practice"]["parent"],
                    benchmarkStep=cfg["practice"]["step"]))
        files["champion.json"]=encode(dict(step=base,sha256=digests[f'{cfg["tier"]}-step{base}.pt'],
                                          approvedBy=None,inherited=parent)).encode()
        with tempfile.TemporaryDirectory(dir=source.path.parent,prefix=".mix-") as temp:
            folder=Path(temp)/"new"
            folder.mkdir()
            for filename,blob in files.items():
                (folder/filename).write_bytes(blob)
            if disadvantage:
                # Paired games are copied for reports after the training
                # assets have been finalized. Never mine them as starts.
                step=p["updates"]
                for pattern in (f"duel-{step}-{config['starts']['benchmark']}-16-20*.json",
                                f"arena-{step}-*-16-20.json"):
                    for path in source.path.glob(pattern):
                        row=json.loads(path.read_bytes())
                        row["summary"]["inherited"]=parent
                        (folder/path.name).write_bytes(encode(row).encode())
            db=sqlite3.connect(folder/"run.sqlite")
            try:
                source.db.backup(db)
                with db:
                    db.execute("""UPDATE job SET config=?,version=?,updated=?,status='paused',pause=0""",
                               (encode(config),version(config),time.time()))
            finally:
                db.close()
            folder.rename(dst)
        print(f'从 {parent} 第 {p["updates"]} 步继续，计划新增 {games} 局。历史对手轮换 {schedule}。',flush=True)
