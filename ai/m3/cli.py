"""Command-line and double-click controls. Status and pause need no torch import."""
import argparse
import datetime
import os
import signal
import sys
import time

from .store import Store, TIERS, jobs, lease

LABEL = {"ready":"准备就绪", "running":"训练中", "paused":"已暂停",
         "interrupted":"意外中断，可恢复", "complete":"已完成"}


def show(s):
    c = s["config"]
    print(f'{s["name"]}　{c["tier"]}　{LABEL[s["status"]]}　已入库 {s.get("done",0)}/{c["games"]} 局'
          f'　更新 {s.get("updates",0)} 步　当前批次 {s.get("current",0)} 个决策'
          f'　累计 {datetime.timedelta(seconds=int(s.get("seconds",0)))}')


def configuration(a):
    cfg = dict(tier=a.tier, games=a.games, actors=a.actors, maxTurns=a.max_turns,
               simulations=a.simulations, batch=a.batch, lr=a.lr, seed=a.seed,
               window=a.window, reuse=a.reuse)
    limits = dict(games=(1,1000000), actors=(1,256), simulations=(1,4096),
                  maxTurns=(2,1000), batch=(1,1024), seed=(0,4294967295),
                  window=(1,4096), lr=(1.e-7,.01), reuse=(.1,16))
    for k, (lo, hi) in limits.items():
        if not lo <= cfg[k] <= hi:
            raise ValueError(f"{k} 范围为 {lo} 至 {hi}")
    if cfg["window"] < min(cfg["actors"], cfg["games"]):
        raise ValueError("经验池至少需要容纳一批自我对局")
    return cfg


def execute(a):
    if not 1 <= a.workers <= 16 or not .1 <= a.checkpoint <= 600:
        raise ValueError("规则进程数应为 1 到 16，检查点间隔应为 0.1 到 600 秒")
    config = configuration(a) if a.cmd == "run" else None
    if a.cmd == "m4":
        from ..m4.branch import branch
        branch(a.parent, a.name, a.add_games, a.actors)
    if a.cmd == "mix":
        from ..m4.mix import branch
        branch(a.parent,a.name,a.add_games,a.mentor)
    if a.cmd=="closing":
        from ..m4.mix import branch
        branch(a.parent,a.name,a.add_games,closing=True,actors=a.actors,recovery=a.midgame,
               disadvantage=a.disadvantage,simulations=a.simulations)
    with Store(a.name, config) as store, lease(store.path):
        if a.cmd == "resume" and a.add_games is not None:
            store.extend(a.add_games, a.rank_pass)
        elif a.cmd == "resume" and a.rank_pass:
            raise ValueError("请同时指定 --add-games 追加局数")
        status = store.status()
        if status["status"] == "complete":
            show(status)
            return
        stopped = False

        def request(*_):
            nonlocal stopped
            stopped = True

        def stopping():
            if os.name == "nt" and sys.stdin and sys.stdin.isatty():
                import msvcrt
                while msvcrt.kbhit():
                    if msvcrt.getwch().lower() == "p":
                        request()
            return stopped

        for sig in ("SIGINT","SIGTERM","SIGBREAK","SIGHUP"):
            if hasattr(signal, sig):
                signal.signal(getattr(signal, sig), request)
        print(f"任务 {a.name}　不限时　按 P 或 Ctrl+C 保存并暂停。也可另开训练菜单请求暂停。", flush=True)
        store.load()
        store.begin()
        if store.config.get("m5"):
            from ..m5.train import train
        else:
            from .train import train
        train(store, a.workers, a.device, a.checkpoint, stopping, log=lambda s: print(s, flush=True))
        show(store.status())
        print("存档目录　" + str(store.path))
        if store.config.get("m5"):
            from ..m5.report import report
        else:
            from .report import report
        report(store)


def menu():
    rows = jobs()
    print("\n  吃棋  /  神经网络训练     M3 · M4 · M5    Luna · Terra · Sol · Astra\n")
    for i, s in enumerate(rows, 1):
        print(f"  {i}. ", end="")
        show(s)
    print("\n  1  继续训练    2  新建训练    3  暂停并保存    4  导出棋谱")
    print("  5  查看详情    6  生成报告    7  换色测试      8  追加训练")
    print("  9  从 M3 建立 M4 分支       10  M4 换色选拔    0  退出\n")
    def ask(label, default):
        return input(f"{label} [{default}] ").strip() or str(default)
    pending = next((i for i,s in enumerate(rows,1) if s["status"] in ("paused","interrupted","ready")), 0)
    running = next((i for i,s in enumerate(rows,1) if s["status"] == "running"), 0)
    cmd = ask("选择功能", 1 if pending else 5 if rows else 2)
    if cmd == "0":
        return
    if cmd == "2":
        tier = ask("模型档位", "Luna")
        name = ask("新任务名", tier+"-"+time.strftime("%Y%m%d-%H%M%S"))
        games = ask("目标自我对弈局数", 1056)
        return main(["run", name, "--tier", tier, "--games", games])
    if not rows:
        raise ValueError("暂无任务")
    index = int(ask("任务序号", (running if cmd == "3" else pending if cmd == "1" else 1) or 1))
    if not 1 <= index <= len(rows):
        raise ValueError("任务序号无效")
    name = rows[index-1]["name"]
    if cmd == "10":
        return main(["challenge",name])
    if cmd == "9":
        return main(["m4",ask("新任务名",name+"-M4"),"--parent",name,
                     "--add-games",ask("追加局数",288)])
    if cmd == "4":
        return main(["export", name, ask("局号", 1)])
    if cmd == "7":
        return main(["arena", name, "--opponent", ask("基准选手 all / random / greedy / heuristic / uct / mcts","all"),
                     "--mode",ask("raw 原始搜索 / guarded 收官保护","raw")])
    if cmd == "8":
        return main(["resume",name,"--add-games",ask("在原模型上追加的局数",rows[index-1]["config"]["actors"])])
    options = {"1":"resume","3":"pause","5":"status","6":"report"}
    if cmd not in options:
        raise ValueError("功能编号无效")
    main([options[cmd],name])


def main(argv=None):
    parser = argparse.ArgumentParser(description="吃棋 · M3 / M4 / M5")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("menu")
    sub.add_parser("status").add_argument("name", nargs="?")
    for k in ("run","m4","mix","closing","resume","pause","export","report","arena","analyze","verify","challenge"):
        s = sub.add_parser(k)
        s.add_argument("name")
        if k in ("run","m4","mix","closing","resume","arena","challenge"):
            s.add_argument("--workers", type=int, default=6)
        if k in ("run","m4","mix","closing","resume","arena","analyze","challenge"):
            s.add_argument("--device", choices=["auto","cuda","cpu"], default="auto")
        if k in ("run","m4","mix","closing","resume"):
            s.add_argument("--checkpoint", type=float, default=5)
        if k=="closing":
            s.add_argument("--parent",required=True)
            s.add_argument("--midgame",action="store_true",help="沿用收官专项并增加执白中盘、追分和多步保气训练")
            s.add_argument("--disadvantage",action="store_true",help="从训练棋谱的劣势局面续弈，保留深度统计")
            s.add_argument("--simulations",type=int,default=32,help="劣势续训每次决策模拟次数")
            s.add_argument("--actors",type=int,default=64)
            s.add_argument("--add-games",type=int,default=256)
        if k=="mix":
            s.add_argument("--parent",required=True)
            s.add_argument("--mentor",type=int,required=True,help="在任模型以外的另一历史权重步数")
            s.add_argument("--add-games",type=int,default=288)
        if k == "m4":
            s.add_argument("--parent",required=True)
            s.add_argument("--add-games",type=int,default=288)
            s.add_argument("--actors",type=int)
        if k == "resume":
            s.add_argument("--add-games", type=int, help="仅对已完成任务追加局数")
            s.add_argument("--rank-pass",action="store_true",help="将早期 M4 转入停着排序训练")
        if k == "run":
            s.add_argument("--tier", choices=list(TIERS), default="Luna")
            for key, default in dict(games=1056, actors=96, simulations=16, batch=128, window=192,
                                     max_turns=300, seed=20261229, lr=.0005, reuse=1.5).items():
                s.add_argument("--"+key.replace("_","-"), type=type(default), default=default)
        if k == "export":
            s.add_argument("number", type=int)
        if k == "challenge":
            s.add_argument("--defense",action="store_true",help="双方检查是否会被落子提走至少 20 子，只做对照不晋级")
            s.add_argument("--reference",type=int,help="指定对手步数，仅比较，不改变在任模型")
            seeds=s.add_mutually_exclusive_group()
            seeds.add_argument("--fresh",action="store_true",help="使用新的一组独立对照开局，结果不参与选拔")
            seeds.add_argument("--with-retest",action="store_true",help="同时进行标准开局和复测，复测永不参与晋级")
            s.add_argument("--pairs",type=int,default=20)
            s.add_argument("--simulations",type=int,default=16)
            s.add_argument("--step",type=int,help="候选模型步数，默认为最近一个完整批次")
        if k in ("arena","analyze"):
            s.add_argument("--mode",choices=["raw","guarded"],help="原始搜索或启用收官保护。--best 默认启用保护")
            snapshot = s.add_mutually_exclusive_group()
            snapshot.add_argument("--best",action="store_true",help="使用当前通过选拔的在任模型")
            snapshot.add_argument("--initial", action="store_true", help="使用初始网络。M5 使用从冠军继承的第 0 步权重")
            snapshot.add_argument("--step", type=int, help="选用已保存的对应步数权重")
            s.add_argument("--simulations", type=int, default=16 if k=="arena" else None)
        if k == "analyze":
            s.add_argument("--win-pass",action="store_true",help="仅在明确跟停即胜时直接取胜")
            s.add_argument("records", nargs="+")
        if k == "arena":
            s.add_argument("--pairs", type=int, default=10)
            s.add_argument("--opponent", choices=["all","random","greedy","heuristic","uct","mcts"], default="random")
    a = parser.parse_args(argv)
    if a.cmd == "menu":
        return menu()
    if a.cmd in ("run","resume","m4","mix","closing"):
        return execute(a)
    if a.cmd == "status" and a.name is None:
        for s in jobs():
            show(s)
        return
    with Store(a.name) as store:
        if store.config.get("m5"):
            if a.cmd=="challenge":
                raise ValueError("M5 不参与 M4 选拔。换色交手用 python -m ai.m5.arena cross，汇总用 python -m ai.m5.compare")
            if a.cmd in ("report","verify"):
                from ..m5.report import report,verify
                return (report if a.cmd=="report" else verify)(store)
            if getattr(a,"best",False):
                raise ValueError("M5 未设在任模型，请选择 --step 或使用最新快照")
            if a.cmd in ("arena","analyze") and a.step is None:
                # The M5 initial snapshot is the transferred champion.
                a.step=0 if a.initial else store.status().get("latest",{}).get("step",0)
                a.initial=False
        if a.cmd=="analyze" and a.simulations is None:
            a.simulations=store.config["simulations"] if store.config.get("starts") else 16
        if a.cmd in ("arena","analyze") and not a.mode:
            a.mode = "guarded" if a.best else "raw"
        if getattr(a,"best",False):
            from ..m4.league import champion
            a.step = champion(store)
        if a.cmd == "status":
            s = store.status()
            show(s)
            if store.config.get("m5"):
                spec=store.config["m5"]
                if store.config.get("lessons"):
                    prev=store.config["lessons"]
                    print(f'专项续训　从 {prev["parent"]} 第 {prev["step"]} 步继续　专项 {prev["focus"]} 步　阶段 {s.get("phase","ready")}')
                    print(f'冻结对照　{prev["control"]} 第 {prev["step"]} 步')
                else:
                    print(f'M5 同起点对照　初始 Luna 第 {spec["sourceStep"]} 步　蒸馏 {spec["warm"]} 步　阶段 {s.get("phase","ready")}')
            elif store.config.get("m4"):
                from ..m4.league import champion
                parent = store.config["m4"]
                print(f'M4 新增 {s["done"]-parent["parentGames"]} 局、{s["updates"]-parent["parentStep"]} 步'
                      f'　当前在任 {champion(store)} 步　选拔时双方启用收官保护')
            if store.config.get("practice"):
                mix = store.config["practice"]
                print(f'本轮混合训练 {s["done"]-mix["start"]}/{store.config["games"]-mix["start"]} 局'
                      f'　新增 {s["updates"]-mix["step"]} 步　历史对手轮换 {mix["schedule"]}')
            if store.config.get("starts"):
                previous=store.config["starts"]["previousSimulations"]
                print(f'劣势起点库 {store.config["starts"]["count"]} 局　每次训练搜索 {previous} → {store.config["simulations"]} 次模拟')
                d=s.get("latest",{}).get("depth")
                if d:
                    print(f'上批平均最深路径 {d["short"]/d["roots"]:.2f} → {d["full"]/d["roots"]:.2f} 手'
                          f'　{d["deeper"]/d["roots"]:.1%} 的决策搜索更深')
            print("训练配置", s["config"])
            print("最近一批", s.get("latest","尚无完整批次"))
            print("目录", store.path)
        elif a.cmd == "pause":
            if store.status()["status"] == "running" and store.pause():
                print("已请求暂停，正在等待完整检查点。",flush=True)
                while store.status()["status"] == "running":
                    time.sleep(.5)
            show(store.status())
        elif a.cmd == "export":
            print(store.export(a.number))
        elif a.cmd == "analyze":
            from .evaluate import analyze
            analyze(store, a)
        elif a.cmd == "challenge":
            from ..m4.league import challenge
            challenge(store, a)
            from .report import report
            report(store)
        elif a.cmd == "arena":
            from .evaluate import arena
            arena(store, a)
            if store.config.get("m5"):
                from ..m5.report import report
            else:
                from .report import report
            report(store)
        else:
            from .report import report, verify
            (verify if a.cmd == "verify" else report)(store)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as e:
        sys.exit("操作失败　"+str(e))
