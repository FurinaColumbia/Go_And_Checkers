"""Alternate frozen-network self-play waves with replay updates."""
import io
import json
import os
import time

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import torch
from ..client import Chiqi
from .learner import Learner, pack, unpack
from .pool import Pool
from .store import atomic_write, encode


def configure(device):
    torch.set_num_threads(3)
    torch.use_deterministic_algorithms(True)
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("当前环境未检测到 CUDA，请使用项目的训练启动器")
    return device


def topology():
    with Chiqi() as env:
        return env.call("topology")


def export_weights(store, learner, step):
    data = io.BytesIO()
    torch.save(dict(tier=store.config["tier"], step=step, net=learner.inference_net().state_dict()), data)
    atomic_write(store.path / (store.config["tier"]+".pt"), data.getvalue())
    if store.config.get("m4"):
        path = store.path / f'{store.config["tier"]}-step{step}.pt'
        if not path.exists():
            atomic_write(path, data.getvalue())


def make_learner(config, device):
    if config.get("practice"):
        from ..m4.practice import PracticeLearner
        return PracticeLearner(config,topology(),device)
    if config.get("m4"):
        from ..m4.learn import EndgameLearner
        return EndgameLearner(config, topology(), device)
    return Learner(config, topology(), device)


def train(store, workers, device, checkpoint, stopping, log=print):
    device = configure(device)
    cfg = store.config
    p, saved, blob = store.load()
    starts=None
    if cfg.get("starts"):
        from ..m4.starts import catalog,new_game,summary
        starts=catalog(store)
        for g in saved:
            initial=new_game(cfg,starts,g["id"])
            if (g.get("start")!=initial.get("start") or
                    g["actions"][:len(initial["actions"])]!=initial["actions"]):
                raise RuntimeError("恢复时劣势局面与历史前缀不符")
    start = time.monotonic()
    previous = p.get("seconds", 0.)
    initial_evals = p.get("evaluations", 0)
    initial_steps = p.get("updates", 0)
    learner = make_learner(cfg, device)
    if blob is not None:
        learner.restore(blob)
        for row, data in store.replay_rows(p["done"]):
            learner.replay.add(row, unpack(data, len(row["actions"])-row.get("start",{}).get("offset",0)))
    else:
        p = dict(done=0, updates=0, decisions=0, pending=0, round=0, live=0,
                 current=0, active=0, skipped=0, black=0, white=0, draws=0, limits=0)
    p["device"] = device
    p["parameters"] = sum(x.numel() for x in learner.net.parameters())
    log(f'{cfg["tier"]}  {p["parameters"]:,} 参数  {torch.cuda.get_device_name() if device=="cuda" else "CPU"}')
    if p["done"] == cfg["games"] and not p["pending"]:
        export_weights(store, learner, p["updates"])
        return "complete"
    if cfg.get("m4"):
        learner.prepare(store)
        if cfg.get("practice"):
            log(f'历史对手 {list(learner.teachers)}　保气训练 {len(learner.defense_ids)}　主动停着训练 {len(learner.pass_ids)}')
        log(f'收官训练　可跟停胜 {len(learner.positive)}　跟停负且能继续 {len(learner.negative)}')
        if not p["pending"]:
            export_weights(store, learner, p["updates"])
    last_save = last_info = 0.
    last_weights = initial_steps
    with Pool(workers) as pool:
        live = bool(saved)
        if saved:
            pool.reset(saved, cfg)
            del saved

        def save(status="running", completed=(), metric=None):
            nonlocal blob, last_save, last_weights
            if blob is None or last_weights != p["updates"]:
                blob = learner.serialize()
                last_weights = p["updates"]
            active = pool.snapshot() if live else []
            p["seconds"] = previous+time.monotonic()-start
            p["evaluations"] = initial_evals + pool.evaluations
            if device == "cuda":
                p["peakMB"] = round(torch.cuda.max_memory_reserved()/1048576, 1)
            store.save(p, active, blob, status, completed, metric)
            last_save = time.monotonic()

        def boundary():
            nonlocal last_info
            now = time.monotonic()
            if stopping() or store.pausing():
                save("paused")
                export_weights(store, learner, p["updates"])
                log(f'已暂停　完局 {p["done"]}　局中批次 {p["live"]}　更新 {p["updates"]} 步')
                return True
            if now-last_save >= checkpoint:
                save()
            if now-last_info >= 10:
                rate = pool.evaluations / max(.001, now-start)
                log(f'已入库 {p["done"]}/{cfg["games"]} 局　当前批次 {p["current"]} 个决策'
                    f'　更新 {p["updates"]} 步　平均 {rate:.0f} 局面/秒')
                last_info = now
            return False

        save()
        while p["done"] < cfg["games"] or p["pending"]:
            if boundary():
                return "paused"
            if p["pending"]:
                losses = learner.update()
                if losses is None:
                    p["skipped"] += 1
                    last_weights = -1
                    if p["skipped"] > p["updates"]+16:
                        raise RuntimeError("混合精度梯度持续溢出")
                    continue
                p["sums"] = [v+s for v, s in zip(losses, p["sums"])]
                p["updates"] += 1
                p["pending"] -= 1
                if not p["pending"]:
                    learner.refresh()
                    names = ("loss", "policy", "outcome", "margin", "ownership", "gradNorm")
                    metric = dict(step=p["updates"], games=p["done"], round=p["round"],
                                  lr=learner.scheduler.get_last_lr()[0], **p["wave"])
                    metric.update({k: v/p["steps"] for k, v in zip(names, p["sums"])})
                    if cfg.get("m4"):
                        metric.update(learner.probe())
                        export_weights(store, learner, p["updates"])
                    p["latest"] = metric
                    final = p["done"] == cfg["games"]
                    save("complete" if final else "running", metric=metric)
                    if not cfg.get("m4"):
                        export_weights(store, learner, p["updates"])
                    log(f'第 {p["round"]} 批完成　{p["done"]} 局　{p["updates"]} 步'
                        f'　策略损失 {metric["policy"]:.4f}　胜负误差 {metric["outcome"]:.4f}')
                continue
            if not live:
                n = min(cfg["actors"], cfg["games"]-p["done"])
                ids=range(p["done"],p["done"]+n)
                pool.reset([new_game(cfg,starts,i) if starts else dict(id=i,actions=[],policies=[])
                            for i in ids],cfg)
                live = True
                p.update(live=n, active=n, current=0)
            p["active"], p["current"] = pool.turn(learner.predict)
            if p["active"]:
                continue

            # Commit records, new replay cursor and number of owed updates
            # together. Restarting here must never train this wave twice.
            completed = []
            wave = dict(black=0, white=0, draws=0, limits=0, turns=0, records=p["live"])
            for row, arrays in pool.finish():
                s = row["summary"]
                if cfg.get("practice"):
                    if starts:
                        summary(wave,row)
                    offset=row.get("start",{}).get("offset",0)
                    learner.count_match(wave,dict(row,actions=row["actions"][offset:]) if offset else row,arrays)
                wave[("draws", "black", "white")[s["winner"]]] += 1
                wave["limits"] += int(s["reason"] == "limit")
                wave["turns"] += s["turns"]
                completed.append((row["id"], p["updates"], encode(row), pack(arrays)))
            completed.sort()
            if [r[0] for r in completed] != list(range(p["done"], p["done"]+p["live"])):
                raise RuntimeError("Incomplete self-play wave")
            for k in ("black", "white", "draws", "limits"):
                p[k] += wave[k]
            p["done"] += p["live"]
            p["round"] += 1
            p["decisions"] += p["current"]
            steps = max(1, round(p["current"]*cfg["reuse"]/cfg["batch"]))
            p.update(pending=steps, steps=steps, sums=[0.]*6, wave=wave,
                     current=0, live=0, active=0)
            live = False
            save(completed=completed)
            for _, _, record, data in completed:
                row = json.loads(record)
                learner.replay.add(row, unpack(data, len(row["actions"])-row.get("start",{}).get("offset",0)))
            del completed
        return "complete"
