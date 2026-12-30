"""Branch a completed pre-M4 job without writing to its training database."""
import hashlib
import io
import sqlite3
import tempfile
import time
from pathlib import Path

from ..m3.store import Store, directory, encode, lease, version


def branch(parent, name, games, actors=None):
    from ..m3.train import torch
    dst = directory(name)
    if dst.exists():
        raise ValueError("目标任务已存在，请使用继续训练")
    with Store(parent) as source, lease(source.path):
        p, active, data = source.load()
        original = source.config
        if (source.status()["status"] != "complete" or active or not data or p["pending"]
                or p["done"] != original["games"] or original.get("m4")):
            raise ValueError("需要已完成全部更新的 M3 任务。M4 任务请直接追加训练。")
        if actors is None:
            actors = original["actors"]
        if not 1 <= actors <= min(256,original["window"]) or not 1 <= games <= 1000000-p["done"]:
            raise ValueError("追加局数或并发数超出范围")
        if min(original["window"],p["done"]) < 6:
            raise ValueError("收官训练需要至少六局历史对局以分离训练和诊断样本")
        state = torch.load(io.BytesIO(data),map_location="cpu",weights_only=True)
        # Retain moment estimates, step count, scheduler phase, scaler and all
        # RNG states. Lower the learning rate once, never on resume.
        factor = .35
        for group in state["optimizer"]["param_groups"]:
            group["lr"] *= factor
            group["initial_lr"] *= factor
        for key in ("base_lrs","_last_lr"):
            state["scheduler"][key] = [x*factor for x in state["scheduler"][key]]
        m4 = dict(parent=parent,parentGames=p["done"],parentStep=p["updates"],parentRound=p["round"],
                  parentDecisions=p["decisions"],parentLimits=p["limits"],parentSeconds=p["seconds"],
                  parentDigest=hashlib.sha256(data).hexdigest(),lrScale=factor,emaDecay=.99,passWeight=.35,
                  rankFrom=p["updates"])
        cfg = dict(original,games=p["done"]+games,actors=actors,lr=original["lr"]*factor,m4=m4,endgame=True)
        out = io.BytesIO()
        torch.save(state,out)
        weights = out.getvalue()
        with tempfile.TemporaryDirectory(dir=source.path.parent,prefix=".fork-") as temp:
            folder = Path(temp)/"new"
            folder.mkdir()
            db = sqlite3.connect(folder/"run.sqlite")
            try:
                source.db.backup(db)
                with db:
                    db.execute("""UPDATE job SET config=?,version=?,updated=?,status='paused',
                                  pause=0,weights=?,digest=?""",(encode(cfg),version(cfg),time.time(),
                                  weights,hashlib.sha256(weights).hexdigest()))
            finally:
                db.close()
            folder.rename(dst)
    print(f'从 {parent} 的第 {p["updates"]} 步创建 {name}，追加 {games} 局。原任务保留。',flush=True)
