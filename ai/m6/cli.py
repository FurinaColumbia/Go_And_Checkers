"""User controls for one GPU, four independent models, and an interruptible schedule."""
import argparse
import os
import signal
import sys
from ..m3.store import directory
from .registry import ACTIVE, DEFAULT, NAMES, load_roster, rollback, prepare_bundled
from . import state

LABELS={"running":"训练中","complete":"已完成","paused":"已暂停","interrupted":"可恢复","ready":"待训练"}
PHASES={"warm":"起步训练","update":"更新模型","play":"对弈采样","next":"准备下一批","publish":"保存模型"}


def display(label):
    prepare_bundled(label)
    root=directory(label)
    if not (root/"academy.sqlite").is_file():
        print(f"{label} 尚未启动四档轮训。新训练默认 {state.DEFAULT_TURNS} 手，终局允许守方救一手。")
    else:
        s=state.status(label)
        c,p=s["config"],s["progress"]
        tier,cycle=state.slot(p["slot"])
        phrase="起步" if cycle<0 else f"第 {cycle+1} 轮"
        now="" if s["status"]=="complete" else f'　{tier} {phrase} {PHASES[p["phase"]]}'
        if p["pending"]:
            now+=f'　待更新 {p["pending"]} 步'
        rules="救一手" if c.get("rules")=="rescue" else "经典"
        print(f'{label}　{c["maxTurns"]} 手 · {rules}　{LABELS[s["status"]]}  {p["done"]}/{4*c["cycles"]*c["actors"]} 局'
              f'　{p["decisions"]:,} 个新决策　当前批次 {p["current"]} 个决策{now}')
    if (root/"models"/"roster.json").exists():
        stable,candidates=(load_roster(label,k) for k in ("champions","candidates"))
        for name in NAMES:
            a,b=stable[name],candidates[name]
            mark="（初始扩容）" if a["experimental"] else ""
            print(f'{name:6}  {a["parameters"]:>10,} 参数　常用模型 {a["step"]:,}{mark}　最新候选 {b["step"]:,}')


def training(args):
    stopped=False
    def request(*_):
        nonlocal stopped
        stopped=True
    if os.environ.get("CHIQI_CONSOLE_CHILD")=="1":
        from threading import Thread
        def console_closed():
            try:
                os.read(sys.stdin.fileno(),1)
            finally:
                request()
        Thread(target=console_closed,daemon=True).start()
    def stopping():
        if os.name=="nt" and sys.stdin and sys.stdin.isatty():
            import msvcrt
            while msvcrt.kbhit():
                if msvcrt.getwch().lower()=="p":
                    request()
        return stopped
    for sig in ("SIGINT","SIGTERM","SIGBREAK","SIGHUP"):
        if hasattr(signal,sig):
            signal.signal(getattr(signal,sig),request)
    from .bootstrap import init
    from .assets import prepare
    from .training import train
    if args.mode=="start" and (directory(args.label)/"academy.sqlite").exists():
        raise ValueError("此任务已有存档，请调用 resume 继续")
    if args.mode=="resume" and not (directory(args.label)/"academy.sqlite").is_file():
        raise ValueError("本机尚无此任务的训练断点。请用 start 从发行权重开始，或迁回完整任务目录。")
    init(args.label)
    prepare(args.label)
    if args.mode=="start":
        cfg=state.initial_config(actors=args.actors,cycles=args.cycles,steps=args.steps,batch=args.batch,
                                 warm=args.warm,seed=args.seed,simulations=args.simulations,
                                 maxTurns=args.max_turns,rules=args.rules)
    else:
        cfg=None
    print("四档轮流使用同一设备。按 P 或 Ctrl+C 保存并暂停。无每日时间限制。",flush=True)
    def refresh(metric):
        try:
            from .monitor import write_report
            write_report(args.label)
        except (OSError,ValueError,ImportError,RuntimeError) as e:
            print("可稍后用 report 重建训练报告",e,flush=True)
    train(args.label,device=args.device,workers=args.workers,new=cfg,interval=args.checkpoint,
          add=getattr(args,"add_cycles",0),stop=stopping,on_publish=refresh)
    refresh(None)
    display(args.label)


def command(args):
    label=args.label
    if args.mode=="status":
        display(label)
    elif args.mode=="pause":
        print("已请求暂停，在下一个安全点自动保存。" if state.pause(label) else "当前没有运行中的训练。")
    elif args.mode=="init":
        from .bootstrap import init
        init(label)
        display(label)
    elif args.mode=="rollback":
        q=rollback(label,args.tier)
        print(q["tier"],"已回到第",q["step"],"步。重启人机服务后生效。")
    elif args.mode=="verify":
        if (directory(label)/"academy.sqlite").is_file():
            from .verify import verify
            verify(label,ongoing=args.live)
        elif label in (ACTIVE,DEFAULT) and not args.live:
            from . import archive, archive160
            print(f"本机没有 {label} 训练数据库，改为复核该版本随附的历史结果。",flush=True)
            (archive160 if label==ACTIVE else archive).verify()
        else:
            raise ValueError("本机尚无此任务的训练记录。")
    elif args.mode=="report":
        from .monitor import write_report
        from pathlib import Path
        bundled=Path(__file__).with_name("results160" if label==ACTIVE else "results")/"report.html"
        if label in (DEFAULT,ACTIVE) and not (directory(label)/"academy.sqlite").exists() and bundled.is_file():
            print("尚未开始本地训练，随附的首轮训练报告位于",bundled)
        else:
            print(write_report(label))
    else:
        training(args)


def menu():
    print("\n吃棋  /  四档轮训   Luna · Terra · Sol · Astra")
    display(ACTIVE)
    print("\n1  开始或恢复训练      2  保存并暂停       3  刷新训练报告")
    print("4  校验存档            5  追加完整轮次     6  仅查看状态     0  退出")
    sel=input("选择 > ").strip()
    if sel=="1":
        return ["resume" if (directory(ACTIVE)/"academy.sqlite").exists() else "start"]
    if sel=="5":
        return ["resume","--add-cycles",input("追加几轮（每轮四档各一批） > ").strip()]
    return {"2":["pause"],"3":["report"],"4":["verify"],"6":["status"]}.get(sel)


def main():
    parser=argparse.ArgumentParser(description="吃棋四档模型训练")
    sub=parser.add_subparsers(dest="mode",required=True)
    for action in ("init","status","start","resume","pause","report","verify","rollback"):
        cmd=sub.add_parser(action)
        cmd.add_argument("--label",default=ACTIVE)
        if action=="rollback":
            cmd.add_argument("--tier",choices=NAMES,required=True)
        if action=="verify":
            cmd.add_argument("--live",action="store_true",help="只读核对正在训练的快照，不写入复核结果")
        if action in ("start","resume"):
            cmd.add_argument("--device",choices=["cpu","cuda","auto"],default="auto")
            cmd.add_argument("--workers",type=int,default=8)
            cmd.add_argument("--checkpoint",type=float,default=6.)
        if action=="start":
            cmd.add_argument("--max-turns",type=int,default=state.DEFAULT_TURNS,help="新任务的整手上限，默认 160")
            cmd.add_argument("--rules",choices=("rescue","classic"),default="rescue",
                             help="默认允许终局救一手。历史检查点继续沿用原配置")
            for opt,val in dict(actors=32,cycles=4,warm=128,steps=96,batch=48,seed=20261231,simulations=32).items():
                cmd.add_argument("--"+opt,type=int,default=val)
        if action=="resume":
            cmd.add_argument("--add-cycles",type=int,default=0)
    argv=sys.argv[1:] or menu()
    if argv:
        command(parser.parse_args(argv))


if __name__=="__main__":
    try:
        main()
    except (ValueError,RuntimeError,OSError) as exc:
        print("四档训练",exc,file=sys.stderr)
        sys.exit(1)
