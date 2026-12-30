"""Recoverable single-GPU rotation. No time limit, no concurrent weight edits."""
from hashlib import sha256
import gc
import json
import time
from ..m3.store import encode, directory, lease
from ..m3.train import configure, topology, torch
from ..m3.pool import Pool
from ..m3.learner import pack, unpack
from ..m4.starts import sample_count
from . import state
from .assets import checked,read
from .bootstrap import pack_network
from .registry import NAMES,load_roster,frozen,publish,training_seed
from .schedule import slot, partner, learner_config, search_config, games
from .student import Student


def flush(db, label, cfg, p):
    """Crash window between committing a learner and publishing its snapshot."""
    item=db.execute("SELECT * FROM outbox WHERE slot=?",(p["slot"],)).fetchone()
    if item is None or sha256(item["weights"]).hexdigest()!=item["digest"]:
        raise RuntimeError("待发布权重不完整")
    metric=json.loads(item["body"])
    tier,cycle=slot(p["slot"])
    if metric["tier"]!=tier or metric["step"]!=p["updates"][tier] or metric["sha256"]!=item["digest"]:
        raise RuntimeError("权重与完成的更新不一致")
    publish(label,tier,metric["step"],item["weights"],metric["parameters"],
            f"{label} · "+("起步训练" if cycle<0 else f"第 {cycle+1} 轮"))
    p.update(slot=p["slot"]+1,phase="next",active=0,current=0,pending=0)
    if p["slot"]%4==0:
        p.pop("roster",None)
    for k in ("distilled","examples","sums","wave","start","mentor","nsteps","before"):
        p.pop(k,None)
    done=p["slot"]==4*(cfg["cycles"]+1)
    state.save(db,cfg,p,[],"complete" if done else "running",metric=metric)
    return metric


def restore_games(p, live, opening):
    if live:
        for g,base in zip(live,opening,strict=True):
            n=len(base["actions"])
            if (g.get("start")!=base.get("start") or g["actions"][:n]!=base["actions"]
                    or len(g["policies"])!=len(g["actions"])-n):
                raise RuntimeError("恢复时的训练前缀或访问次数错位")
        if p["current"]!=sum(len(g["policies"]) for g in live):
            raise RuntimeError("未完局决策数量不符")
    elif p["current"]:
        raise RuntimeError("缺少当前批棋谱")


def seal(pool, learner, p, cfg, cycle, opening):
    completed=[]
    stats=dict(games=0,wins=0,draws=0,losses=0,whiteWins=0,blackWins=0,
               passes=0,limits=0,selfplay=0,starts={},decisions=0)
    for row,arrays in pool.finish():
        i=row["id"]
        g=opening[i]
        k=sample_count(row)
        if (k<=0 or row["actions"][:-k]!=g["actions"] or row.get("start")!=g.get("start")
                or len(arrays[0])!=k or not (arrays[1].sum(1)==cfg["simulations"]).all()):
            raise RuntimeError("训练棋谱与开局或访问预算不符")
        row.update(tier=slot(p["slot"])[0],cycle=cycle,opponent=p["mentor"]["sha256"],
                   source=p["roster"][slot(p["slot"])[0]]["sha256"])
        winner=row["summary"]["winner"]
        stats["games"]+=1
        stats["decisions"]+=k
        stats["limits"]+=int(row["summary"]["reason"]=="limit")
        stats["passes"]+=row["actions"][-k:].count(1279)
        kind=g.get("start",{}).get("group","empty")
        stats["starts"][kind]=stats["starts"].get(kind,0)+1
        if row["teacher"]:
            won=winner==row["student"]
            stats["draws" if not winner else "wins" if won else "losses"]+=1
            if won:
                stats["whiteWins" if winner==2 else "blackWins"]+=1
        else:
            stats["selfplay"]+=1
        rec=encode(row)
        raw=pack(arrays)
        completed.append((p["done"]+i,p["slot"],rec,raw,sha256(rec.encode()+raw).hexdigest()))
    completed.sort()
    n=cfg["actors"]
    if ([q[0] for q in completed]!=list(range(p["done"],p["done"]+n)) or
            p["current"]!=stats["decisions"] or stats["selfplay"]!=n//4):
        raise RuntimeError("完局统计错误")
    for _,_,body,raw,_ in completed:
        row=json.loads(body)
        learner.recent.add(row,unpack(raw,sample_count(row)))
    p.update(done=p["done"]+n,decisions=p["decisions"]+stats["decisions"],wave=stats,
             current=0,active=0,phase="update",pending=cfg["steps"])
    return completed


def run_slot(label, db, learner, pool, cfg, p, live, opening, interval, stop, log):
    tier,cycle=slot(p["slot"])
    mentor=p["mentor"]
    start=last_log=time.monotonic()
    seconds,evals=p["seconds"],p["evaluations"]-pool.evaluations
    last_save=0
    dirty=True
    if p["phase"]=="play":
        restore_games(p,live,opening)
        pool.reset(live or opening,search_config(cycle,cfg))
    def checkpoint(mode="running",records=(),outbox=None):
        nonlocal dirty,last_save
        playing=p["phase"]=="play"
        active=pool.snapshot() if playing and p["current"] else []
        p.update(seconds=seconds+time.monotonic()-start,evaluations=evals+pool.evaluations,
                 distilled=learner.distilled,examples=learner.examples)
        if learner.cuda:
            p["peakMiB"]=max(p.get("peakMiB",0.),round(torch.cuda.max_memory_allocated()/2**20,1))
        blob=learner.serialize() if dirty else None
        state.save(db,cfg,p,active,mode,blob,records,outbox)
        dirty=False
        last_save=time.monotonic()
    log(f'{label}  {tier}  '+("起步" if cycle<0 else f'第 {cycle+1}/{cfg["cycles"]} 轮')+
        f'  {p["phase"]}  当前 {p["updates"][tier]} 步  对手 {mentor["tier"]} {mentor["step"]}')
    checkpoint()
    while True:
        if stop() or db.execute("SELECT pause FROM run").fetchone()[0]:
            checkpoint("paused")
            return False
        now=time.monotonic()
        if now-last_save>=interval:
            checkpoint()
        if now-last_log>=45:
            log(f'{tier}  {p["phase"]}  {p["done"]} 局入库，本批 {p["current"]} 个决策，待更新 {p["pending"]} 步')
            last_log=now
        if p["phase"]=="play":
            p["active"],p["current"]=pool.turn(learner.predict)
            if not p["active"]:
                records=seal(pool,learner,p,cfg,cycle,opening)
                checkpoint(records=records)
            continue
        if p["phase"] not in ("warm","update"):
            raise RuntimeError("未知训练阶段")
        if p["pending"]:
            values=learner.update()
            dirty=True
            if values is None:
                p["skipped"]+=1
                if p["skipped"]>16+sum(p["updates"].values())//64:
                    raise RuntimeError("连续数值溢出，停止并保留上一次存档")
                continue
            p["pending"]-=1
            p["updates"][tier]+=1
            p["sums"]=[a+b for a,b in zip(p["sums"],values,strict=True)]
            continue
        learner.refresh()
        step=p["updates"][tier]
        metric=dict(slot=p["slot"],cycle=cycle,tier=tier,step=step,updates=p["nsteps"],
                    mentor=mentor,phase=p["phase"],wave=p["wave"],games=p["done"],
                    parameters=sum(v.numel() for v in learner.net.parameters()),device=learner.device,
                    distilled=learner.distilled,examples=learner.examples,
                    source=p["roster"][tier]["sha256"],sharedEnd=max(0,cycle)*4*cfg["actors"])
        metric.update({k:v/p["nsteps"] for k,v in zip(("loss","policy","outcome","margin","ownership","gradNorm"),
                                                     p["sums"],strict=True)})
        metric.update(learner.probe())
        payload=pack_network(tier,step,learner.ema)
        metric.update(sha256=sha256(payload).hexdigest(),seconds=seconds+time.monotonic()-start-p["before"])
        p["phase"]="publish"
        checkpoint(outbox=(metric,payload))
        return True


def train(label, *, workers=8, device="auto", interval=6., add=0, stop=lambda:False,
          log=lambda s:print(s,flush=True), new=None, on_publish=None):
    if not 1<=workers<=16 or not .1<=interval<=600 or not 0<=add<=10000:
        raise ValueError("进程数、保存周期或追加轮数无效")
    root=directory(label)
    assets=checked(label)
    reference=load_roster(label,"initial")
    initial=training_seed(label)
    starts=read(root/"assets"/"starts.json")
    device=configure(device)
    layout=topology()
    with lease(root):
        if new:
            state.create(label,new)
        with state.connection(label) as db:
            cfg,p,live=state.load(db,label)
            total=4*(1+cfg["cycles"])
            if add:
                if p["slot"]!=total or live or p["phase"]!="next" or cfg["cycles"]+add>10000:
                    raise ValueError("只可对已完成的任务追加整轮，总轮数不得超过 10000")
                cfg["cycles"]+=add
                total+=4*add
                state.save(db,cfg,p,[],"paused")
            if p["slot"]>=total:
                log("本轮任务均已完成。")
                return
            with db:
                db.execute("UPDATE run SET status='running',pause=0")
            db.execute("PRAGMA journal_mode=WAL")
            p["device"]=device
            if cfg.get("rules")=="rescue":
                from .rescue_pool import RescuePool as pool_class
            else:
                pool_class=Pool
            with pool_class(workers) as pool:
                while p["slot"]<total:
                    tier,cycle=slot(p["slot"])
                    if p["phase"]=="publish":
                        metric=flush(db,label,cfg,p)
                        log(f'{tier} 第 {metric["step"]} 步已发布为候选，策略损失 {metric["policy"]:.4f}，'
                            f'中型群失误 {metric["mediumErrors"]}/{metric["mediumCases"]}')
                        if on_publish:
                            on_publish(metric)
                        continue
                    if p["phase"]=="next":
                        if not p["slot"]%4:
                            p["roster"]=frozen(load_roster(label,"candidates"))
                        n=cfg["warm"] if cycle<0 else cfg["steps"]
                        p.update(phase="warm" if cycle<0 else "play",wave={},sums=[0.]*6,start=p["done"],
                                 before=p["seconds"],pending=n if cycle<0 else 0,nsteps=n,distilled=0,examples=0)
                    mentor=partner(label,p,assets,reference)
                    pinned={k:v for k,v in mentor.items() if k!="path"}
                    if p.get("mentor",pinned)!=pinned:
                        raise RuntimeError("训练对手与断点不一致")
                    p["mentor"]=pinned
                    blob=state.state_for(db,tier,p["updates"][tier])
                    if not blob and (cycle>=0 or p["updates"][tier]!=initial[tier]["step"]):
                        raise RuntimeError("未找到应有的训练状态")
                    learner=Student(learner_config(tier,cfg,assets),layout,device,root/"assets",
                                    initial[tier],mentor,blob)
                    del blob
                    learner.distilled,learner.examples=p["distilled"],p["examples"]
                    shared_end=max(0,cycle)*4*cfg["actors"]
                    learner.fill(db,root/"assets",shared_end,p["start"],p["done"]-p["start"])
                    opening=games(cycle,starts,cfg) if cycle>=0 else []
                    ok=run_slot(label,db,learner,pool,cfg,p,live,opening,interval,stop,log)
                    live=[]
                    del learner
                    gc.collect()
                    if device=="cuda":
                        torch.cuda.empty_cache()
                    if not ok:
                        log("已保存四档断点，当前训练暂停。")
                        return
