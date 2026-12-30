"""Promote only after a paired match against the previous accepted snapshot."""
from argparse import Namespace
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from ..m3.store import atomic_write, encode, lease


def champion(store):
    m4 = store.config.get("m4")
    if not m4:
        raise ValueError("请对 M4 分支使用选拔功能")
    file = store.path/"champion.json"
    if not file.exists():
        return m4["parentStep"]
    saved = json.loads(file.read_bytes())
    if digest(store,saved["step"]) != saved["sha256"]:
        raise ValueError("在任模型文件已改变，请先检查权重")
    return saved["step"]


def digest(store, step):
    path = store.path/f'{store.config["tier"]}-step{step}.pt'
    return hashlib.sha256(path.read_bytes()).hexdigest()


def match(config, players, games, workers):
    import numpy as np
    from ..m3.pool import Actor, ACTIONS

    class DuelActor(Actor):
        def __init__(self):
            self.proc = subprocess.Popen(["node",str(Path(__file__).with_name("duel.js"))],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=256*1024,
                start_new_session=os.name!="nt",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

    with ExitStack() as stack:
        live, rows = [], []
        count = min(workers,len(games))
        for i in range(count):
            actor = DuelActor()
            stack.callback(actor.close)
            actor.send("reset",games=games[i::count],config=config)
            live.append(actor)
        while live:
            need, parts, indices = [], [], []
            for actor in live:
                header, buf = actor.receive()
                if "rows" in header:
                    rows.extend(header["rows"])
                else:
                    indices += header["which"]
                    need.append(actor)
                    parts.append(np.frombuffer(buf,dtype="<f4").reshape(len(header["which"]),14,121))
            live = need
            if not need:
                break
            x = np.concatenate(parts)
            y = np.empty((len(x),ACTIONS+1),dtype="<f4")
            for i, player in enumerate(players):
                chosen = np.flatnonzero(np.asarray(indices)==i)
                if len(chosen):
                    y[chosen] = player.predict(x[chosen])
            start = 0
            for actor, batch in zip(need,parts):
                actor.send("predict",y[start:start+len(batch)])
                start += len(batch)
    return sorted(rows,key=lambda g:g["id"])


def decide(metric, wins, draws, games, simulations):
    reasons = []
    if games < 40 or simulations < 16:
        reasons.append("选拔至少需 20 对开局及每步 16 次模拟")
    if (wins+.5*draws)/games < .55:
        reasons.append("直接交手得分率不足 55%")
    if not metric.get("winReplies") or metric["winTaken"]/metric["winReplies"] < .90:
        reasons.append("跟停胜题首选正确率不足 90%")
    if not metric.get("loseReplies") or metric["loseTaken"]/metric["loseReplies"] > .05:
        reasons.append("跟停负题误停率超过 5% 或缺少反例")
    return reasons


def paired_match(cfg, players, args):
    """Share inference across paired sets, retaining local IDs and per-set RNG."""
    batches=[]
    queue=[]
    for fresh in ([False, True] if getattr(args,"with_retest",False) else [args.fresh]):
        seed=(cfg["seed"] ^ (0x7EB86D11 if fresh else 0x41C3DE29)) & 0xffffffff
        openings=json.loads(subprocess.check_output(["node",str(Path(__file__).parents[1]/"m3/check.js"),
                     "openings",str(args.pairs+1),str(seed),str(cfg["maxTurns"])]))[1:]
        games=[dict(id=i,color=1+i%2,actions=openings[i//2]) for i in range(2*args.pairs)]
        first=len(queue)
        batches.append((fresh,seed,first,games))
        for g in games:
            queue.append(dict(g,id=first+g["id"],sourceSeed=seed,sourceId=g["id"]))
    rows=match(dict(maxTurns=cfg["maxTurns"],seed=batches[0][1],simulations=args.simulations,
                    defense=args.defense),players,queue,args.workers)
    if len(rows)!=len(queue) or any(g["id"]!=i for i,g in enumerate(rows)):
        raise RuntimeError("选拔记录数量或顺序错误")
    for fresh,seed,first,games in batches:
        local=[dict(g,id=g["id"]-first) for g in rows[first:first+len(games)]]
        yield fresh,seed,games,local


def challenge(store, args):
    from ..m3.evaluate import freeze
    if not 1<=args.pairs<=128 or not 1<=args.workers<=16 or not 1<=args.simulations<=4096:
        raise ValueError("选拔范围为 1 到 128 对、1 到 16 个进程、1 到 4096 次模拟")
    folder = store.path/"league"
    folder.mkdir(exist_ok=True)
    with ExitStack() as locks:
        # A promotion or a match against the current holder needs a stable
        # champion. Explicit reference matches cannot write champion.json.
        if args.reference is None:
            locks.enter_context(lease(folder))
        incumbent = champion(store)
        base = args.reference if args.reference is not None else incumbent
        if base<1:
            raise ValueError("对手步数必须为正")
        group = folder/f"opponent-{base}-sim-{args.simulations}"
        group.mkdir(exist_ok=True)
        locks.enter_context(lease(group))
        comparison = args.fresh or args.reference is not None
        cfg = store.config
        candidate = args.step if args.step is not None else store.status()["latest"]["step"]
        if candidate == base or (candidate < base and not comparison):
            raise ValueError(f"请选择比对手第 {base} 步更新的完整批次")
        row = store.db.execute("SELECT body FROM metrics WHERE step=?",(candidate,)).fetchone()
        if not row:
            raise ValueError("只能选拔已完成整批更新的快照")
        metric = json.loads(row[0])
        players = [freeze(store,Namespace(device=args.device,initial=False,step=step))[0]
                   for step in (base,candidate)]
        print(f'换色赛　{candidate} 步 对 {base} 步　每组 {args.pairs} 对开局　双方均启用收官保护',flush=True)
        started = time.monotonic()
        for fresh,seed,games,rows in paired_match(cfg,players,args):
            # The second set always remains a comparison against the original
            # reference, even after a successful standard match.
            save_result(store,args,candidate,base,metric,fresh,seed,games,rows,started)


def save_result(store,args,candidate,base,metric,fresh,seed,games,rows,started):
    if not len(rows)==len(games)==2*args.pairs:
        raise RuntimeError("选拔记录数量错误")
    comparison = fresh or args.reference is not None
    incumbent = champion(store)
    wins = draws = black = 0
    for g, original in zip(rows,games):
        opening = original["actions"]
        if (g["id"]!=original["id"] or g["color"]!=original["color"]
                or g["actions"][:len(opening)]!=opening):
            raise RuntimeError("换色开局不匹配")
        winner = g["summary"]["winner"]
        wins += winner == g["color"]
        black += winner == g["color"] == 1
        draws += not winner
    reasons = decide(metric,wins,draws,len(rows),args.simulations)
    if args.defense:
        reasons.append("防守对照不参与晋级")
    if comparison:
        reasons.append("对照赛不参与晋级")
    summary = dict(step=candidate,incumbent=base,seed=seed,pairs=args.pairs,simulations=args.simulations,
                   defense=args.defense,comparison=comparison,fresh=fresh,
                   wins=wins,draws=draws,losses=len(rows)-wins-draws,blackWins=black,whiteWins=wins-black,
                   score=(wins+.5*draws)/len(rows),promoted=not reasons,reasons=reasons,
                   ended=sum(g["summary"]["reason"]=="passes" for g in rows),
                   seconds=round(time.monotonic()-started,2))
    if getattr(args,"with_retest",False):
        summary["sharedTiming"]=True
    suffix = "-defense" if args.defense else ""
    if comparison:
        suffix += "-fresh" if fresh else "-compare"
    path = store.path/f'duel-{candidate}-{base}-{args.simulations}-{args.pairs}{suffix}.json'
    atomic_write(path,encode(dict(summary=summary,games=rows)).encode())
    best = incumbent if reasons else candidate
    if not comparison and not args.defense and (not reasons or not (store.path/"champion.json").exists()):
        atomic_write(store.path/"champion.json",encode(dict(step=best,sha256=digest(store,best),
                     approvedBy=path.name if not reasons else None)).encode())
    print(summary)
    print(f'在任模型　{best} 步　{path}')
