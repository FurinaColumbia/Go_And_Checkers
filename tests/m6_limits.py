"""Paired live-rules check. Uses frozen candidates without writing to a league or optimizer."""
from contextlib import ExitStack
from pathlib import Path
from hashlib import sha256
import argparse
import json
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai.m3.pool import Actor
from ai.m3.store import atomic_write, directory
from ai.m6 import registry
from ai.m6.league_logic import schedule
from ai.m6.league_runtime import Batch, Players
from ai.m6.serving import SEED

WORKER = ROOT/"tests"/"m6-limits.js"
PUBLISHED = ROOT/"ai/m6/results/league/round-200/manifest.json"
DEFAULT_PLAN = PUBLISHED if PUBLISHED.is_file() else directory(registry.DEFAULT)/"league/round-200/manifest.json"


class LiveActor(Actor):
    def __init__(self):
        self.proc = subprocess.Popen(["node", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                     start_new_session=os.name!="nt", bufsize=256*1024)


class Games(Batch):
    def __init__(self, stack, players, rows, workers):
        self.stack = stack
        self.players = players
        self.live = {r["id"]:r for r in rows}
        self.work = []
        workers = min(workers, len(rows))
        for n in range(workers):
            actor = LiveActor()
            stack.callback(actor.close)
            actor.send("reset",games=rows[n::workers],config=dict(simulations=32,seed=SEED))
            self.work.append(actor)
        for actor in self.work:
            if not actor.receive()[0]["ok"]:
                raise RuntimeError("规则进程未能启动")


def run(args):
    if args.out.exists():
        raise FileExistsError("请换一个输出文件，原来的棋谱不会被覆盖")
    raw = args.plan.read_bytes()
    plan = json.loads(raw)
    # Check the exact candidate lineup and opening deck before loading networks.
    subprocess.run(["node", str(WORKER), "--check-plan"], input=raw, check=True)
    if SEED != plan["seed"]:
        raise ValueError("实战搜索种子与候选循环赛不一致")
    rows = []
    for g in schedule(plan)[:48]:
        for limit in (160,200):
            rows.append(dict(id=len(rows),number=g["id"]+1,black=g["black"],white=g["white"],maxTurns=limit,
                             actions=g["actions"].copy(),summary=None))
    if len(rows) != 96:
        raise ValueError("开局与换色对照不完整")
    registry.prepare_bundled(plan["label"])
    # Players verifies each immutable checkpoint's digest, tier, step and parameter count.
    players = Players(dict(plan,device=args.device))
    print(f"判死计分，允许认输，设备 {players.device}，每次决策搜索 32 次，160 和 200 手各 48 局", flush=True)
    leaves=ticks=0
    start=time.monotonic()
    with ExitStack() as stack:
        batch=Games(stack,players,rows,args.workers)
        while batch.live:
            leaves+=batch.tick()
            ticks+=1
            if ticks%15==0 or not batch.live:
                print(f"新规则　已完成 {len(rows)-len(batch.live)}/{len(rows)} 局　"
                      f"{ticks} 次批处理　{leaves:,} 次网络评估　{time.monotonic()-start:.1f} 秒",flush=True)
    for row in rows:
        info=row["summary"]
        if info["reason"]=="resign":
            # A worker communicates a resignation using a null transition,
            # never an invented policy action or an extra pass.
            if row["actions"].pop() is not None or not info.get("assessment") or not info.get("resigned"):
                raise ValueError("认输动作异常")
        row["record"]=dict(format="chiqi/2",maxTurns=row.pop("maxTurns"),
                           actions=row.pop("actions"),autoResign=True)
        if "assessment" in info:
            row["record"].update(resigned=info.pop("resigned"),assessment=info.pop("assessment"))
    data=dict(format="chiqi/m6-live-comparison/1",plan=sha256(raw).hexdigest(),models=plan["models"],device=players.device,
              simulations=32,workers=args.workers,seed=SEED,leaves=leaves,games=rows)
    args.out.parent.mkdir(exist_ok=True,parents=True)
    atomic_write(args.out,json.dumps(data,separators=(",",":"),allow_nan=False).encode())
    subprocess.run(["node",str(WORKER),str(args.out),str(args.plan)],check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="按新规则，四组相同开局对比 160 手和 200 手")
    parser.add_argument("--plan",type=Path,default=DEFAULT_PLAN)
    parser.add_argument("--out",type=Path,default=ROOT/"test-output/m6-limits.json")
    parser.add_argument("--workers",type=int,choices=range(1,13),default=6)
    parser.add_argument("--device",choices=("cuda","cpu","auto"),default="auto")
    run(parser.parse_args())
