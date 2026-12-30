"""M5 checkpoints contain only this branch's updates and new games."""
import json
import time
from ..m3.train import configure,topology,export_weights,torch
from ..m3.store import encode
from ..m3.pool import Pool
from ..m3.learner import pack,unpack
from ..m4.starts import catalog,new_game,sample_count,summary
from .learner import Student
from .setup import digest_history


def train(store,workers,device,checkpoint,stopping,log=print):
    device=configure(device)
    cfg=store.config
    spec=cfg["m5"]
    starts=catalog(store)
    progress,active,weights=store.load()
    history=[tuple(r) for r in store.db.execute("SELECT * FROM history ORDER BY id")]
    if len(history)!=spec["historyGames"] or digest_history(history)!=spec["history"]:
        raise RuntimeError("共享经验池校验失败")
    if cfg.get("lessons"):
        from .study import ContinuingStudent
        learner=ContinuingStudent(cfg,topology(),device)
    else:
        learner=Student(cfg,topology(),device)
    learner.prepare(store)
    if weights is not None:
        learner.restore(weights)
    elif cfg.get("lessons"):
        raise ValueError("专项续训缺少继承的完整检查点")
    else:
        progress=dict(done=0,current=0,updates=0,decisions=0,round=0,active=0,
                      pending=spec["warm"],phase="distill",skipped=0,seconds=0.,
                      evaluations=0,sums=[0.]*6,wave={},limits=0,black=0,white=0,draws=0)
    p=progress
    p.update(parameters=sum(v.numel() for v in learner.net.parameters()),device=device)
    for _,record,data in history[min(p["done"],len(history)):]:
        row=json.loads(record)
        learner.replay.add(row,unpack(data,sample_count(row)))
    del history
    for row,data in store.replay_rows(p["done"]):
        learner.replay.add(row,unpack(data,sample_count(row)))
    for g in active:
        initial=new_game(cfg,starts,g["id"])
        if g.get("start")!=initial.get("start") or g["actions"][:len(initial["actions"])]!=initial["actions"]:
            raise RuntimeError("断点起点与原局不匹配")
    log(f'{cfg["tier"]}  {p["parameters"]:,} 参数  {torch.cuda.get_device_name() if device=="cuda" else "CPU"}  历史权重 {list(learner.teachers)}')
    initial_time,initial_eval=p["seconds"],p["evaluations"]
    with Pool(workers) as pool:
        live=bool(active)
        if live:
            pool.reset(active,cfg)
        start=last_log=time.monotonic()
        last_save=0.
        dirty=weights is None
        def save(status="running",rows=(),metric=None):
            nonlocal dirty,weights,last_save
            if dirty:
                weights=learner.serialize()
                dirty=False
            snapshot=pool.snapshot() if live else []
            p.update(seconds=initial_time+time.monotonic()-start,evaluations=initial_eval+pool.evaluations)
            if device=="cuda":
                p["peakMB"]=round(torch.cuda.max_memory_reserved()/1048576,1)
            store.save(p,snapshot,weights,status,rows,metric)
            last_save=time.monotonic()

        save()
        while p["pending"] or p["done"]<cfg["games"]:
            if stopping() or store.pausing():
                save("paused")
                log("已保存 M5 检查点。")
                return
            now=time.monotonic()
            if now-last_save>=checkpoint:
                save()
            if now-last_log>=25:
                log(f'{cfg["tier"]}  {p["phase"]}  更新 {p["updates"]} 步  完局 {p["done"]}/{cfg["games"]}  本批 {p["current"]} 个决策')
                last_log=now
            if p["pending"]:
                distill=p["phase"]=="distill"
                learner.distilling=distill
                losses=learner.update()
                dirty=True
                if losses is None:
                    p["skipped"]+=1
                    if p["skipped"]>p["updates"]+16:
                        raise RuntimeError("连续梯度溢出")
                    continue
                p["updates"]+=1
                p["pending"]-=1
                p["sums"]=[a+b for a,b in zip(p["sums"],losses,strict=True)]
                if p["pending"]:
                    continue
                learner.refresh()
                n=spec["warm"] if distill else spec["steps"]
                if p["phase"]=="study":
                    n=cfg["lessons"]["focus"]
                names=("loss","policy","outcome","margin","ownership","gradNorm")
                metric=dict(step=p["updates"],phase=p["phase"],games=p["done"],round=p["round"],
                            **p["wave"],**{k:v/n for k,v in zip(names,p["sums"],strict=True)})
                metric.update(learner.probe())
                metric.update(seconds=initial_time+time.monotonic()-start)
                p.update(latest=metric,phase="play",sums=[0.]*6,wave={})
                export_weights(store,learner,p["updates"])
                final=p["done"]==cfg["games"]
                save("complete" if final else "running",metric=metric)
                log(f'{cfg["tier"]} {metric["phase"]}  完局 {p["done"]}  第 {p["updates"]} 步  策略损失 {metric["policy"]:.4f}  价值误差 {metric["outcome"]:.4f}')
                continue
            if not live:
                n=min(cfg["actors"],cfg["games"]-p["done"])
                pool.reset([new_game(cfg,starts,i) for i in range(p["done"],p["done"]+n)],cfg)
                p.update(active=n,current=0)
                live=True
            p["active"],p["current"]=pool.turn(learner.predict)
            if p["active"]:
                continue
            records=[]
            wave=dict(black=0,white=0,draws=0,limits=0,turns=0)
            for row,arrays in pool.finish():
                summary(wave,row)
                learner.count_match(wave,dict(row,actions=row["actions"][-sample_count(row):]),arrays)
                z=row["summary"]
                wave[("draws","black","white")[z["winner"]]]+=1
                wave["limits"]+=int(z["reason"]=="limit")
                wave["turns"]+=z["turns"]
                records.append((row["id"],p["updates"],encode(row),pack(arrays)))
            records.sort()
            n=min(cfg["actors"],cfg["games"]-p["done"])
            if ([r[0] for r in records]!=list(range(p["done"],p["done"]+n)) or
                    p["current"]!=wave["depth"]["roots"]):
                raise RuntimeError("本批棋局或决策数量错误")
            live=False
            for key in ("black","white","draws","limits"):
                p[key]+=wave[key]
            p.update(done=p["done"]+n,round=p["round"]+1,phase="reinforce",
                     decisions=p["decisions"]+p["current"],current=0,pending=spec["steps"],wave=wave)
            save(rows=records)
            for _,_,record,data in records:
                row=json.loads(record)
                learner.replay.add(row,unpack(data,sample_count(row)))
            del records

