"""Evaluate a frozen snapshot with no root noise and identical openings per color."""
import json
import io
from contextlib import ExitStack
from pathlib import Path
import subprocess
import time

from .train import Pool, configure, make_learner
from .store import encode, atomic_write
import torch
import numpy as np
from ..client import Chiqi


def freeze(store, args):
    # Freeze the whole checkpoint once. A running training job may advance independently.
    with store.db:
        store.db.execute("BEGIN")
        p, _, data = store.load()
    cfg = store.config
    learner = make_learner(cfg, configure(args.device))
    if args.initial:
        step = 0
    elif args.step is not None:
        step = args.step
        frozen = torch.load(store.path / f'{cfg["tier"]}-step{step}.pt',
                            map_location="cpu", weights_only=True)
        if frozen["tier"] != cfg["tier"] or frozen["step"] != step:
            raise ValueError("权重与档位或步数不匹配")
        learner.inference_net().load_state_dict(frozen["net"])
        learner.refresh()
    else:
        if not data or not p["updates"]:
            raise ValueError("尚无已更新的模型")
        learner.restore(data)
        step = p["updates"]
        archive = store.path / f'{cfg["tier"]}-step{step}.pt'
        if not archive.exists():
            buf = io.BytesIO()
            torch.save(dict(tier=cfg["tier"], step=step, net=learner.inference_net().state_dict()), buf)
            atomic_write(archive,buf.getvalue())
    return learner, step


def analyze(store, args):
    if not 1 <= args.simulations <= 4096:
        raise ValueError("搜索次数范围为 1 到 4096")
    learner, step = freeze(store,args)
    with Chiqi() as env, Pool(1) as pool:
        topo = env.call("topology")
        def label(a):
            if a == topo["pass"]:
                return "停一手"
            if a == topo["stop"]:
                return "结束连跳"
            info = topo["actions"][a]
            dest = topo["points"][info["to"]]["name"]
            if info["type"] == "place":
                return "落子 "+dest
            origin = topo["points"][info["from"]]["name"]
            return origin+(" 跳到 " if info["type"] == "jump" else " 走到 ")+dest
        for path in args.records:
            record = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            obs = env.call("restore",record=record)
            if obs["terminal"]:
                raise ValueError("请输入尚未结束的棋谱")
            if args.win_pass and obs["passStreak"]:
                forced = json.loads(subprocess.check_output(
                    ["node",str(Path(__file__).with_name("check.js")),"pass"],input=encode(record).encode()))
                if forced is not None:
                    print(json.dumps(dict(file=Path(path).name,step=step,simulations=0,
                          turn=obs["turn"]+1,player=obs["toPlay"],action=forced,choice=label(forced),
                          source="双停即胜规则"),ensure_ascii=False))
                    continue
            # The requested side plays exactly one decision, with evaluation
            # settings. The opposite side never plays in this probe.
            game = dict(id=0,color=obs["toPlay"],actions=record["actions"],policies=[])
            cfg = dict(store.config, maxTurns=record["maxTurns"],simulations=args.simulations,
                       endgame=args.mode=="guarded",
                       opponent="random")
            pool.reset([game],cfg)
            pool.turn(learner.predict)
            action = pool.snapshot()[0]["actions"][-1]
            prediction = learner.predict(np.array([obs["planes"]],dtype=np.float32))[0]
            prior = sorted(obs["legal"],key=lambda i:-prediction[i])
            moved = env.call("step",action=action)
            result = dict(file=Path(path).name,step=step,simulations=args.simulations,mode=args.mode,
                          turn=obs["turn"]+1,player=obs["toPlay"],action=action,choice=label(action),
                          captured=0 if moved["chain"] else len(moved["last"]["captured"]),
                          priorTop=[label(i) for i in prior[:5]],value=float(prediction[-1]))
            print(json.dumps(result,ensure_ascii=False))


def arena(store, args):
    if not 1 <= args.pairs <= 128 or not 1 <= args.simulations <= 4096 or not 1 <= args.workers <= 16:
        raise ValueError("测试范围为 1 到 128 对、1 到 4096 次模拟、1 到 16 个进程")
    learner, step = freeze(store,args)
    cfg = dict(store.config, endgame=args.mode=="guarded")
    # Held-out, reproducible openings never consumed by self-play.
    seed = (cfg["seed"] ^ 0x9F275AF1) & 0xffffffff
    openings = json.loads(subprocess.check_output(
        ["node", str(Path(__file__).with_name("check.js")), "openings",
         str(args.pairs), str(seed), str(cfg["maxTurns"])]))
    matches = [dict(id=i, color=1+i%2, actions=openings[i//2], policies=[])
               for i in range(2*args.pairs)]
    opponents = ["random","greedy","heuristic","uct","mcts"] if args.opponent == "all" else [args.opponent]
    if args.workers < len(opponents):
        raise ValueError("同时测试全部基准选手需要至少 5 个规则进程")
    print(f'{cfg["tier"]} 第 {step} 步 对 {args.opponent}　{args.pairs} 对换色开局　{args.mode}', flush=True)
    start = time.monotonic()
    results = {name:[] for name in opponents}
    with ExitStack() as stack:
        groups = {}
        for i, opponent in enumerate(opponents):
            workers = (args.workers+i)//len(opponents)
            groups[opponent] = stack.enter_context(Pool(workers))
        # All opponents share one network and one batched GPU inference call.
        # Local game IDs (and therefore random streams) are the same as when
        # evaluating that opponent separately.
        batcher = Pool(0)
        size = 2*(128//len(opponents))
        for first in range(0, len(matches), size):
            batcher.current = []
            for opponent, group in groups.items():
                group.reset(matches[first:first+size], dict(cfg, opponent=opponent, seed=seed,
                            simulations=args.simulations, baselineSimulations=args.simulations))
                batcher.current.extend(group.current)
            while batcher.turn(learner.predict)[0]:
                pass
            for opponent, group in groups.items():
                results[opponent].extend(g for g,_ in group.finish())
    seconds = round(time.monotonic()-start, 2)
    for opponent, games in results.items():
        summarize(store, args, opponent, step, seed, openings,
                  sorted(games, key=lambda g:g["id"]), seconds)


def summarize(store, args, opponent, step, seed, openings, rows, seconds):
    if len(rows) != 2*args.pairs:
        raise RuntimeError("对局数量错误")
    wins = draws = black = 0
    for i, g in enumerate(rows):
        opening = openings[i//2]
        if g["id"] != i or g["actions"][:len(opening)] != opening or g["color"] != 1+i%2:
            raise RuntimeError("换色开局不一致")
        winner = g["summary"]["winner"]
        wins += winner == g["color"]
        draws += winner == 0
        black += winner == g["color"] == 1
    summary = dict(tier=store.config["tier"], step=step, opponent=opponent, simulations=args.simulations,
                   pairs=args.pairs, wins=wins, draws=draws, losses=len(rows)-wins-draws,
                   blackWins=black, whiteWins=wins-black, score=(wins+.5*draws)/len(rows),
                   seed=seed, testGroup=args.opponent, groupSeconds=seconds, mode=args.mode,
                   ended=sum(g["summary"]["reason"]=="passes" for g in rows))
    suffix = "-guarded" if args.mode=="guarded" else ""
    path = store.path / f'arena-{step}-{opponent}-{args.simulations}-{args.pairs}{suffix}.json'
    atomic_write(path, encode(dict(summary=summary, games=rows)).encode())
    print(summary)
    print(path)
