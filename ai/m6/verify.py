"""Independently replay the logged decisions and the complete M6 curriculum."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import subprocess
import numpy as np

from ..m3.store import directory, lease, encode, atomic_write
from ..m3.train import configure, torch, topology
from ..m3.learner import unpack
from ..m4.starts import sample_count
from . import registry, state
from .assets import checked, read
from .bootstrap import model_from_entry
from .schedule import slot, games, partner
from .training import restore_games

HERE=Path(__file__).resolve().parent


def require(ok,description):
    if not ok:
        raise RuntimeError("四档训练校验未通过 · "+description)


def audit(**data):
    raw=subprocess.run(["node",str(HERE/"audit.js")],input=encode(data).encode(),
                       capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if raw.returncode:
        raise RuntimeError(raw.stderr.decode("utf8","replace")[:1500])
    return json.loads(raw.stdout)


def add_hash(h,side,x,mask):
    h.update(bytes([int(side)]))
    h.update(np.ascontiguousarray(x,dtype="<f4"))
    h.update(np.ascontiguousarray(mask,dtype="u1"))


def exercises(root,info,starts,workers):
    drills=read(root/"medium.json")
    with np.load(root/"medium.npz",allow_pickle=False) as z:
        inputs,legal,held,white,events,good,bad=(z[k] for k in
            ("x","mask","held","white","events","good","bad"))
    require(len(drills)==len(inputs)==info["medium"]+info["held"] and int(held.sum())==info["held"],"题数")
    for i,q in enumerate(drills):
        h=sha256()
        add_hash(h,q["side"],inputs[i],legal[i])
        q["sampleHash"]=h.hexdigest()
        require(q["held"]==held[i] and q["event"]==events[i] and (q["side"]==2)==white[i]
                and sorted(q["good"])==np.flatnonzero(good[i]).tolist()
                and sorted(q["bad"])==np.flatnonzero(bad[i]).tolist(),"保气题分组")
    qty=Counter((q["side"],q["group"]) for q in starts)
    require(len(starts)==len({(q["source"],q["game"]) for q in starts})==info["starts"] and
            len(qty)==6 and set(qty.values())=={info["startsPerGroup"]},"开局平衡")
    all_rows=drills+starts
    require(len({q["key"] for q in all_rows})==len(all_rows),"对称去重")
    parts=[all_rows[j:j+42] for j in range(0,len(all_rows),42)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        require(sum(pool.map(lambda rows:audit(exercises=rows),parts))==len(all_rows),"教材重放")
    return len(all_rows)


def samples(row,raw,cfg):
    n=sample_count(row)
    require(n>0,"有效样本")
    x,v,m,s=unpack(raw,n)
    actions=row["actions"][-n:]
    require(np.isfinite(x).all() and np.all((s==1)|(s==2)) and m.max()<=1 and
            np.all(v.sum(1)==cfg["simulations"]) and not np.any(v[m==0]) and
            all(type(a) is int and 0<=a<1281 for a in actions) and
            np.all(v[np.arange(n),actions]>0),"访问次数和合法动作")
    h=sha256()
    for i in range(n):
        add_hash(h,s[i],x[i],m[i])
    row["sampleHash"]=h.hexdigest()


def verify_games(db,cfg,p,live,starts,known,workers):
    all_rows=[]
    wave=None
    def new_wave():
        return dict(games=0,wins=0,draws=0,losses=0,whiteWins=0,blackWins=0,passes=0,
                    limits=0,selfplay=0,starts={},decisions=0)
    digest=sha256()
    hist=Counter()
    for j,r in enumerate(db.execute("SELECT * FROM games ORDER BY id")):
        num=4+j//cfg["actors"]
        i=j%cfg["actors"]
        tier,cycle=slot(num)
        require(r["id"]==j and r["slot"]==num and
                sha256(r["record"].encode()+r["samples"]).hexdigest()==r["digest"],"棋局序号或校验值")
        digest.update(r["digest"].encode())
        if not i:
            expected=games(cycle,starts,cfg)
            wave=new_wave()
        q=json.loads(r["record"])
        g=expected[i]
        a=q["actions"]
        meta=known[num]
        teaching=int(i%8>=2)
        require(q["id"]==i and q["tier"]==tier and q["cycle"]==cycle and
                q["teacher"]==teaching and q["student"]==(1+i%2 if teaching else 0) and
                q["source"]==meta["source"] and q["opponent"]==meta["mentor"]["sha256"] and
                g.get("start")==q.get("start") and a[:len(g["actions"])]==g["actions"],"训练席位或来源")
        samples(q,r["samples"],cfg)
        wave["games"]+=1
        wave["decisions"]+=sample_count(q)
        wave["limits"]+=int(q["summary"]["reason"]=="limit")
        wave["passes"]+=a[len(g["actions"]):].count(1279)
        kind=g.get("start",{}).get("group","empty")
        wave["starts"][kind]=1+wave["starts"].get(kind,0)
        if teaching:
            winner=q["summary"]["winner"]
            won=winner==q["student"]
            wave["draws" if not winner else "wins" if won else "losses"]+=1
            if won:
                wave["blackWins" if winner==1 else "whiteWins"]+=1
        else:
            wave["selfplay"]+=1
        if i+1==cfg["actors"]:
            require(wave==meta["wave"],"本批对局统计")
        all_rows.append(q)
        hist[kind]+=1
    def check(rows):
        return audit(rows=rows,maxTurns=cfg["maxTurns"],simulations=cfg["simulations"],
                     rules=cfg.get("rules","classic"))
    stats=Counter()
    batches=[all_rows[j:j+16] for j in range(0,len(all_rows),16)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rows in pool.map(check,batches):
            for r in rows:
                longest=max(stats["longest"],r.pop("longest"))
                stats.update(r)
                stats["longest"]=longest
    require(len(all_rows)==p["done"] and stats["decisions"]==p["decisions"]
            and stats["limits"]+stats["doublePasses"]==p["done"],"决策合计")
    if p["phase"]=="play":
        restore_games(p,live,games(slot(p["slot"])[1],starts,cfg))
        if live:
            require(sum(r["active"] for r in check(live))==p["active"],"未完局数量")
    else:
        require(not live and not p["current"],"对局阶段")
    count=p["decisions"]+p["current"]
    require(count<=p["evaluations"]<=(cfg["simulations"]+1)*count,"搜索推理次数")
    return dict(stats,games=len(all_rows),decisions=stats["decisions"],starts=dict(hist),
                activeDecisions=p["current"],records=digest.hexdigest())


def finite(v):
    if isinstance(v,dict):
        return all(map(finite,v.values()))
    if isinstance(v,(tuple,list)):
        return all(map(finite,v))
    if torch.is_tensor(v):
        return bool(torch.isfinite(v).all())
    return not isinstance(v,float) or math.isfinite(v)


def check_models(db,cfg,p,label,info):
    layout=topology()
    reference=registry.load_roster(label,"initial")
    seed=registry.training_seed(label)
    latest=registry.load_roster(label,"candidates")
    entries=registry.frozen(seed)
    for group in (reference,registry.load_roster(label,"champions")):
        for t,r in group.items():
            require(sum(x.numel() for x in model_from_entry(layout,r).parameters())==r["parameters"],t+" 参数总数")
    metrics={}
    same=registry.same_snapshot
    for num,row in enumerate(db.execute("SELECT * FROM metrics ORDER BY slot")):
        t,cycle=slot(num)
        if num%4==0:
            block=entries.copy()
        q=json.loads(row["body"])
        opponent=partner(label,dict(slot=num,roster=block),info,reference)
        opponent.pop("path")
        n=cfg["warm"] if cycle<0 else cfg["steps"]
        require(row["slot"]==num==q["slot"] and q["tier"]==t and q["cycle"]==cycle and
                same(q["mentor"],opponent) and q["source"]==entries[t]["sha256"] and
                q["sharedEnd"]==max(0,cycle)*4*cfg["actors"] and q["updates"]==n and
                q["step"]==entries[t]["step"]+n and q["parameters"]==entries[t]["parameters"] and
                q["games"]==max(0,num-3)*cfg["actors"] and finite(q) and
                0<=q["distilled"]<=q["examples"] and q["examples"]>=n*cfg["batch"],"更新进度或搭档")
        metrics[num]=q
        item=dict(entries[t],sha256=q["sha256"],step=q["step"],experimental=True,
                  source=f"{label} · "+("起步训练" if cycle<0 else f"第 {cycle+1} 轮"))
        registry.snapshot(label,t,item)
        entries[t]=item
    phase=p["phase"]
    current,cycle=slot(p["slot"])
    require(phase in {"next","play","update","warm","publish"},"阶段标记")
    require(p["done"]==(max(0,p["slot"]-4)+int(cycle>=0 and phase in {"update","publish"}))*cfg["actors"],
            "已完成批次数")
    package=db.execute("SELECT * FROM outbox").fetchall()
    require(len(package)==int(phase=="publish"),"待发布数")
    if phase!="next":
        if not p["slot"]%4:
            block=entries.copy()
        mentor=partner(label,p,info,reference)
        mentor.pop("path")
        require(all(same(block[t],p["roster"][t]) for t in registry.NAMES)
                and same(p["mentor"],mentor),"锁定轮次或对手")
        metrics[p["slot"]]=dict(source=entries[current]["sha256"],mentor=mentor,wave=p["wave"])
    for t in registry.NAMES:
        active=t==current and phase!="next"
        delta=p["nsteps"]-p["pending"] if active and phase!="play" else 0
        step=p["updates"][t]
        require(step==entries[t]["step"]+delta and delta>=0,"分档步数")
        expected=entries[t]["sha256"]
        if active and phase=="publish":
            q=package[0]
            require(sha256(q["weights"]).hexdigest()==q["digest"]==json.loads(q["body"])["sha256"],"发布凭证")
            if latest[t]["sha256"]==q["digest"]:
                expected=q["digest"]
        require(latest[t]["sha256"]==expected,t+" 候选权重")
        blob=state.state_for(db,t,step)
        if not blob:
            require(step==seed[t]["step"] and not active,"缺少训练断点")
            continue
        saved=torch.load(io.BytesIO(blob),map_location="cpu",weights_only=True)
        require(finite(saved) and saved["scheduler"]["last_epoch"]==step-seed[t]["step"] and
                all(k in saved for k in ("net","ema","optimizer","scaler","py","numpy","cpu","gpu")),"优化器或数值")
        model=model_from_entry(layout,latest[t])
        if not delta or phase=="publish":
            net= (torch.load(io.BytesIO(package[0]["weights"]),map_location="cpu",weights_only=True)["net"]
                  if active and phase=="publish" else model.state_dict())
            require(net.keys()==saved["ema"].keys() and
                    all(torch.equal(net[k],x) for k,x in saved["ema"].items()),t+" 指数平均模型")
        model.load_state_dict(saved["net"])
        model.load_state_dict(saved["ema"])
        del model,saved,blob
    return metrics


def verify(label,*,workers=4,ongoing=False,lessons=True):
    if not 1<=workers<=12:
        raise ValueError("校验进程数不正确")
    configure("cpu")
    root=directory(label)
    with (nullcontext() if ongoing else lease(root)), state.connection(label) as db:
        db.execute("BEGIN")
        require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok","数据库完整性")
        cfg,p,live=state.load(db,label)
        info=checked(label)
        starts=read(root/"assets"/"starts.json")
        known=check_models(db,cfg,p,label,info)
        stats=verify_games(db,cfg,p,live,starts,known,workers)
        stats.update(slot=p["slot"],phase=p["phase"],steps=p["updates"],code=state.fingerprint(cfg))
        if cfg.get("rules")=="rescue":
            stats.update(rules="rescue",maxTurns=cfg["maxTurns"])
        if lessons:
            stats["exercises"]=exercises(root/"assets",info,starts,workers)
        if not ongoing and lessons:
            atomic_write(root/"audit.json",encode(stats).encode())
    if not ongoing and lessons:
        from .monitor import write_report
        write_report(label)
    print(f'校验通过　{stats["games"]} 局　{stats["decisions"]:,} 个新决策　'
          f'{stats.get("exercises",0):,} 个训练起点或专项题')
    return stats
