"""Crash-consistent league training state, kept apart from M3-M5 databases."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import time
from ..m3.store import directory, encode, lease, version
from .registry import NAMES, frozen, load_roster, same_snapshot, training_seed
from .schedule import slot

DEFAULT_TURNS=160


def fingerprint(cfg=None):
    base = Path(__file__).resolve().parent
    flags = {k:True for k in ("m4","practice","closing","recovery","starts","m5","lessons","focus53")}
    h = sha256(version(flags).encode())
    sources=("student.py","schedule.py","training.py")
    if cfg and cfg.get("rules")=="rescue":
        sources+=("rescue_actor.js","rescue_pool.py","live_search.js","../../engine/settlement.js")
    for f in sources:
        h.update((base/f).read_text(encoding="utf8").encode())
    return h.hexdigest()


def initial_config(actors=32, simulations=32, batch=48, steps=96, warm=128, cycles=4,
                   seed=20261231, window=192, lr=.000035, distill=.12, maxTurns=DEFAULT_TURNS,
                   rules="rescue"):
    if (actors%8 or not 8<=actors<=128 or not 2<=simulations<=1024 or
            not 16<=batch<=256 or batch%16 or not 1<=steps<=4096 or
            not 1<=warm<=8192 or not 1<=cycles<=10000 or not 1.e-7<=lr<=.01 or
            not 0<=distill<=.5 or not 1<=seed<=4294967291 or not actors<=window<=1024 or
            type(maxTurns) is not int or not 2<=maxTurns<=1000 or rules not in ("rescue","classic")):
        raise ValueError("训练参数不在可用范围")
    return dict(actors=actors,simulations=simulations,batch=batch,steps=steps,warm=warm,cycles=cycles,
                seed=seed,window=window,lr=lr,distill=distill,maxTurns=maxTurns,rules=rules)


def open_db(path):
    db=sqlite3.connect(path,timeout=30)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    return db


def create(label, cfg):
    root=directory(label)
    final=root/"academy.sqlite"
    if final.exists():
        raise ValueError("已有四档训练存档，请继续或增加轮数")
    roster=frozen(training_seed(label))
    candidates=load_roster(label,"candidates")
    if any(not same_snapshot(roster[t],candidates[t]) for t in NAMES):
        raise ValueError("目录已含独立候选，不能覆盖初始化")
    assets=sha256((root/"assets"/"index.json").read_bytes()).hexdigest()
    pending=root/f"academy.{os.getpid()}.tmp"
    p=dict(slot=0,phase="next",done=0,decisions=0,pending=0,current=0,active=0,seconds=0.,
           evaluations=0,updates={k:q["step"] for k,q in roster.items()},skipped=0,seedRoster=roster)
    db=open_db(pending)
    try:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE run(id INTEGER PRIMARY KEY CHECK(id=1),config TEXT,version TEXT,assets TEXT,
                created REAL,updated REAL,status TEXT,pause INTEGER,p TEXT,live TEXT,digest TEXT);
            CREATE TABLE learners(tier TEXT PRIMARY KEY,step INTEGER,blob BLOB,digest TEXT);
            CREATE TABLE games(id INTEGER PRIMARY KEY,slot INTEGER,record TEXT,samples BLOB,digest TEXT);
            CREATE TABLE metrics(slot INTEGER PRIMARY KEY,body TEXT);
            CREATE TABLE outbox(slot INTEGER PRIMARY KEY,body TEXT,weights BLOB,digest TEXT);
        """)
        now=time.time()
        db.execute("INSERT INTO run VALUES(1,?,?,?,?,?,'ready',0,?,'[]',?)",
                   (encode(cfg),fingerprint(cfg),assets,now,now,encode(p),state_digest(cfg,p,[])))
        db.commit()
    finally:
        db.close()
    pending.rename(final)


def state_digest(cfg,p,live):
    return sha256(encode([cfg,p,live]).encode()).hexdigest()


def stored(db):
    row=db.execute("SELECT * FROM run").fetchone()
    cfg,p,live=(json.loads(row[name]) for name in ("config","p","live"))
    if state_digest(cfg,p,live)!=row["digest"]:
        raise RuntimeError("训练进度或当前棋谱已损坏")
    return cfg,p,live


def load(db,label):
    cfg,p,live=stored(db)
    row=db.execute("SELECT version,assets FROM run").fetchone()
    # The first run paused before self-play for a cumulative counter fix.
    # The second change separates a distribution seed from the history.
    # The third only adds opt-in rescue actors. A checkpoint without a
    # rules field still follows the original schedule and classic actor.
    current=fingerprint(cfg)
    upgrades={"d80891396f91be6d3e5807a5eb6fe166282d0e42ff959fefa5df86ea190f326a",
              "b075325f2de7d6cb67577e2074257fda84b14e45a5e98f0108a304ec3e173d98",
              "b707fad539d7d16310f306dae328879b554e9abcfb65fbee43fbdf9aab2ab67e"}
    classic="7dfb95c51482461c5700ba04e766c96a41f06e997e137cec6be1b795aaa78357"
    legacy="rules" not in cfg and current==classic and row["version"] in upgrades
    if cfg.get("rules","classic") not in ("classic","rescue") or (row["version"]!=current and not legacy):
        raise RuntimeError("学习算法或规则版本与原存档有差异，请保留原代码或另开实验")
    seed=p["seedRoster"] if "seedRoster" in p else frozen(load_roster(label,"initial"))
    if frozen(training_seed(label))!=seed:
        raise RuntimeError("启动模型与训练记录不匹配")
    if row["assets"]!=sha256((directory(label)/"assets"/"index.json").read_bytes()).hexdigest():
        raise RuntimeError("训练资料索引有变化")
    if db.execute("SELECT COUNT(*) FROM games").fetchone()[0]!=p["done"]:
        raise RuntimeError("训练档与已完成棋局总数不一致")
    if db.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]!=p["slot"]:
        raise RuntimeError("轮次与训练记录数不匹配")
    if p["slot"]>4*(cfg["cycles"]+1) or set(p["updates"])!=set(NAMES):
        raise RuntimeError("四档进度不匹配")
    if live and (p["phase"]!="play" or [g["id"] for g in live]!=list(range(cfg["actors"]))):
        raise RuntimeError("未完成对局与进度不匹配")
    return cfg,p,live


def state_for(db,tier,step):
    row=db.execute("SELECT * FROM learners WHERE tier=?",(tier,)).fetchone()
    if row is None:
        return None
    if row["step"]!=step or sha256(row["blob"]).hexdigest()!=row["digest"]:
        raise RuntimeError(f"{tier} 的训练检查点有误")
    return row["blob"]


def save(db,cfg,p,live,state="running",blob=None,records=(),outbox=None,metric=None):
    with db:
        if blob is not None:
            tier,_=slot(p["slot"])
            db.execute("INSERT OR REPLACE INTO learners VALUES(?,?,?,?)",
                       (tier,p["updates"][tier],blob,sha256(blob).hexdigest()))
        if records:
            db.executemany("INSERT INTO games VALUES (?,?,?,?,?)",records)
        if outbox:
            body,raw=outbox
            db.execute("INSERT INTO outbox VALUES(?,?,?,?)",
                (p["slot"],encode(body),raw,sha256(raw).hexdigest()))
        if metric:
            db.execute("INSERT INTO metrics VALUES(?,?)",(metric["slot"],encode(metric)))
            db.execute("DELETE FROM outbox WHERE slot=?",(metric["slot"],))
        db.execute("UPDATE run SET config=?,updated=?,status=?,p=?,live=?,digest=? WHERE id=1",
                  (encode(cfg),time.time(),state,encode(p),encode(live),state_digest(cfg,p,live)))


@contextmanager
def connection(label):
    path=directory(label)/"academy.sqlite"
    if not path.exists():
        raise ValueError("找不到四档训练记录")
    db=open_db(path)
    try:
        yield db
    finally:
        db.close()


def status(label):
    with connection(label) as db:
        with db:
            db.execute("BEGIN")
            row=db.execute("SELECT * FROM run").fetchone()
            cfg,p,_=stored(db)
            stats=[json.loads(r[0]) for r in db.execute("SELECT body FROM metrics ORDER BY slot")]
        mode=row["status"]
        if mode=="running":
            try:
                with lease(directory(label)):
                    mode="interrupted"
            except RuntimeError:
                pass
        return dict(name=label,status=mode,config=cfg,metrics=stats,progress=p,updated=row["updated"])


def pause(label):
    with connection(label) as db,db:
        return db.execute("UPDATE run SET pause=1 WHERE status='running'").rowcount
