"""Four-model tournaments and two-cohort, color-reversed promotion trials."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import signal
import subprocess
import sys
import tempfile
import time

from ..m3.store import atomic_write,directory,encode,lease
from . import registry, league_logic as classic, league_v2 as rescue
from .league_logic import HERE,NAMES,batches,key,schedule,training_prefixes


def protocol(plan):
    # Existing plans have no rules key. Never upgrade them at resume time or
    # compute their evidence from a different adjudication or search tree.
    if plan.get("format")==classic.FORMAT and not {"rules","autoResign","finalBudget"} & plan.keys():
        return classic
    if rescue.protocol_ok(plan):
        return rescue
    raise ValueError("赛事规则或版本不匹配")


def batch_type(plan):
    if protocol(plan) is rescue:
        return rescue.batch_type()
    from .league_runtime import Batch
    return Batch


def read(path):
    return json.loads(path.read_bytes())


def write(path,data):
    atomic_write(path,encode(data).encode())


def folder(label,name):
    root=directory(label)/"league"
    p=root/directory(name).name
    if p.resolve().parent!=root.resolve():
        raise ValueError("无效的赛事目录")
    return p


def checkpoint(root,state):
    write(root/"checkpoint.json",dict(data=state,digest=key(state)))


def load(root):
    plan=read(root/"manifest.json")
    packet=read(root/"checkpoint.json")
    state=packet["data"]
    if (root.name!=plan["name"] or root.parent.parent.name!=plan["label"]
            or packet["digest"]!=key(state) or state["manifest"]!=key(plan)):
        raise RuntimeError("赛事清单或检查点已损坏，请保留原始记录")
    protocol(plan)
    return plan,state


def excluded_openings(label,modern):
    """A clean install inherits the same known openings as its source weights.

    Only the four opening moves are needed. Never read a test score or choose
    a matchup based on a recorded outcome. Classic tournaments keep V1 inputs.
    """
    local=training_prefixes(label)
    if not modern:
        return local
    blocked=set(map(tuple,local))
    for name in ("results","results160"):
        archive=HERE/name
        if not (archive/"index.json").is_file():
            continue
        index=read(archive/"index.json")
        event=directory(index["round"]).name
        path=f"league/{event}/excluded.json"
        raw=(archive/path).read_bytes()
        if sha256(raw).hexdigest()!=index["files"].get(path):
            raise ValueError("随附的训练开局排除清单已变更")
        for prefix in json.loads(raw):
            if (not isinstance(prefix,list) or len(prefix)!=4 or
                    any(type(i) is not int or not 0<=i<121 for i in prefix)):
                raise ValueError("无效的历史训练前缀")
            blocked.add(tuple(prefix))
    return sorted(map(list,blocked))


def prepare(args,root):
    mode=args.mode
    rules=rescue if args.rules=="rescue" else classic
    values=dict(mode=mode,pairs=args.pairs,simulations=args.simulations,seed=args.seed,
                maxTurns=args.max_turns,batch=args.batch)
    if mode=="round":
        values["kind"]=args.kind
    else:
        values.update(tier=args.tier,dryRun=args.dry_run)
    if root.exists():
        existing,_=load(root)
        if protocol(existing) is not rules or any(existing.get(k)!=v for k,v in values.items()):
            raise ValueError("同名赛事采用其他参数。请用 resume 继续，或以新名称创建另一场。")
        return
    from .league_runtime import configure,reply_bytes
    registry.prepare_bundled(args.label)
    blocked=excluded_openings(args.label,rules is rescue)
    plan=rules.plan_for(args.label,args.name,values,args.workers or 8,configure(args.device),blocked)
    root.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent,prefix=".league-") as t:
        temp=type(root)(t)/args.name
        temp.mkdir()
        if mode=="challenge" and plan["fixtures"]:
            raw=reply_bytes(args.label)
            atomic_write(temp/"reply.npz",raw)
        write(temp/"excluded.json",blocked)
        write(temp/"manifest.json",plan)
        state=dict(manifest=key(plan),phase="ready",seconds=0.,leaves=0,probes={},
                   decisions={},rows=schedule(plan))
        checkpoint(temp,state)
        temp.rename(root)


@contextmanager
def stop_controls(root):
    request=root/"pause.flag"
    request.unlink(missing_ok=True)
    interrupted=False

    def handle(*args):
        nonlocal interrupted
        interrupted=True

    if os.environ.get("CHIQI_CONSOLE_CHILD")=="1":
        from threading import Thread
        def console_closed():
            try:
                os.read(sys.stdin.fileno(),1)
            finally:
                handle()
        Thread(target=console_closed,daemon=True).start()

    def stopping():
        if os.name=="nt" and sys.stdin and sys.stdin.isatty():
            import msvcrt
            while msvcrt.kbhit():
                if msvcrt.getwch().lower()=="p":
                    handle()
        return interrupted or request.exists()

    original=signal.signal(signal.SIGINT,handle)
    try:
        yield stopping
    finally:
        signal.signal(signal.SIGINT,original)


def describe(plan,state):
    rows=state["rows"]
    decisions=sum(len(r["actions"])-4 for r in rows)
    done=sum(r["summary"] is not None for r in rows)
    current=sum(len(r["actions"])>4 and r["summary"] is None for r in rows)
    phase=dict(ready="已准备",running="训练外评测",paused="已暂停",
               judging="正核对结果",complete="已完成")[state["phase"]]
    rules="判死计分" if protocol(plan) is rescue else "经典计分"
    return (f'{plan["name"]}　{rules} {plan["maxTurns"]} 手　{phase}　完局 {done}/{len(rows)}　局中 {current}　'
            f'{decisions:,} 个决策　{state["seconds"]:.1f} 秒')


def play(root,plan,state,workers,stopping,log=print):
    from .league_runtime import Players,reply_probe
    Batch=batch_type(plan)
    start=last_log=last_save=time.monotonic()
    previous=state["seconds"]

    def save(phase):
        nonlocal last_save
        last_save=time.monotonic()
        state.update(phase=phase,seconds=previous+last_save-start)
        checkpoint(root,state)

    def pause():
        if not stopping():
            return False
        save("paused")
        log(describe(plan,state))
        return True

    if pause():
        return
    save("running")
    if state["rows"]:
        players=Players(plan)
        if plan["mode"]=="challenge" and not state["probes"]:
            state["probes"]=reply_probe(players,[f[0] for f in plan["fixtures"]],(root/"reply.npz").read_bytes())
            save("running")
        for rows in batches(plan,state["rows"]):
            if all(g["summary"] for g in rows):
                continue
            if pause():
                return
            with Batch(plan,players,rows,workers) as batch:
                while batch.live:
                    if pause():
                        return
                    state["leaves"]+=batch.tick()
                    now=time.monotonic()
                    if now-last_save>=5:
                        save("running")
                    if now-last_log>=30:
                        last_log=now
                        log(describe(plan,state))
            save("running")
            log(describe(plan,state))
    save("judging")


def validated_games(plan,state):
    expected={a for a,_ in plan["fixtures"]} if plan["mode"]=="challenge" else set()
    if set(state["probes"])!=expected:
        raise ValueError("跟停结果缺失或包含未参赛档位")
    rules=protocol(plan)
    details=rules.audit(plan,state["rows"],True)
    games=[]
    for row,d in zip(state["rows"],details,strict=True):
        if row["id"]!=d["id"]:
            raise ValueError("棋谱复核索引不符")
        games.append(dict(row,audit=d))
    if rules is rescue:
        return dict(format="chiqi/m6-league-games/2",rules="rescue",autoResign=False,
                    maxTurns=plan["maxTurns"],games=games)
    return dict(format="chiqi/m6-league-games/1",maxTurns=plan["maxTurns"],games=games)


def disposition(root,plan,tier,result,game_hash):
    if not result["passed"]:
        return "rejected"
    if (plan["mode"]!="challenge" or result["games"]!=4*plan["pairs"]
            or protocol(plan).gate(plan,tier,result["groups"],result["probe"])):
        raise ValueError("晋级判定与选拔条件不符")
    if plan["dryRun"]:
        return "dry"
    old=plan["models"][tier+"-old"]["sha256"]
    candidate=plan["models"][tier]["sha256"]
    path="evidence-"+tier+".json"
    proof=dict(tier=tier,incumbent=old,candidate=candidate,manifest=key(plan),games=game_hash,
               result=result)
    write(root/path,proof)
    ref=dict(passed=True,match=plan["name"],sha256=key(proof),
             file=f'league/{plan["name"]}/{path}',games=result["games"],
             scores=[g["score"] for g in result["groups"]],simulations=plan["simulations"])
    # If a process died between the roster commit and the league checkpoint,
    # recover that decision from its proof. Never replay a later rollback.
    history=read(directory(plan["label"])/"models"/"roster.json")
    if any(e.get("evidence")==ref and e["tier"]==tier for e in history["events"]):
        return "promoted"
    if (history["champions"][tier]["sha256"]!=old or
            history["candidates"][tier]["sha256"]!=candidate):
        return "stale"
    try:
        registry.promote(plan["label"],tier,old,candidate,ref)
    except RuntimeError:
        current=registry.load_roster(plan["label"])[tier]["sha256"]
        latest=registry.load_roster(plan["label"],"candidates")[tier]["sha256"]
        if current!=old or latest!=candidate:
            return "stale"
        raise
    return "promoted"


def summary(plan,state,games):
    rules=protocol(plan)
    card=rules.scorecard(plan,games["games"],state["probes"])
    for tier,item in card.get("challenges",{}).items():
        item["decision"]=state["decisions"][tier]
    result=dict(format="chiqi/m6-league-summary/1",label=plan["label"],name=plan["name"],
                mode=plan["mode"],pairs=plan["pairs"],simulations=plan["simulations"],
                turns=plan["maxTurns"],games=len(games["games"]),models=plan["models"],
                seconds=state["seconds"],evaluations=state["leaves"],
                actions=sum(len(g["actions"])-4 for g in games["games"]),skipped=plan["skipped"],**card)
    if rules is rescue:
        reviews=[g["settlement"] for g in games["games"]]
        result.update(format="chiqi/m6-league-summary/2",rules="rescue",autoResign=False,
                      finalBudget=plan["finalBudget"],adjudication=dict(
                          games=sum(bool(v["removed"]) for v in reviews),
                          removed=sum(len(v["removed"]) for v in reviews),
                          contested=sum(v["contested"] for v in reviews),
                          unknown=sum(v["unknown"] for v in reviews)))
    return result


def audit_index(plan,games,results):
    return dict(manifest=key(plan),records=key(games),summary=key(results),code=plan["code"],
               games=len(games["games"]),excluded=plan["excluded"],
               uniqueOpenings=sum(len(g["positions"]) for g in plan["groups"]),
               decisions=results["actions"])


def check_inputs(root,plan):
    protocol(plan).validate_plan(plan,read(root/"excluded.json"))
    if plan["replyHash"] and sha256((root/"reply.npz").read_bytes()).hexdigest()!=plan["replyHash"]:
        raise ValueError("跟停留出集已改变，停止选拔")


def report_rules():
    # The shipped viewer needs no npm installation. A source edit invalidates
    # it, so developers still get fresh rules from their local esbuild.
    from hashlib import sha256
    cached=HERE/"replay.json"
    if cached.is_file():
        data=read(cached)
        files={p.relative_to(HERE.parents[1]).as_posix():sha256(p.read_text(encoding="utf8").encode()).hexdigest()
               for p in (HERE.parents[1]/"engine").glob("*.js")}
        if data["files"]==files:
            return data["script"]
    return subprocess.check_output(["node",str(HERE/"league_check.js"),"bundle"]).decode()


def render(root,plan,games,results,*,before_after=False):
    if before_after and not (plan["mode"]=="challenge" and plan["dryRun"]):
        raise ValueError("仅独立评测可按训练前后对照展示")
    template=(HERE/"league.html").read_text(encoding="utf8")
    rules=report_rules()
    mode="control" if before_after else plan.get("kind","challenge")
    data=encode(dict(info=results,games=games["games"],mode=mode,
                     seed=plan["seed"],device=plan["device"],excluded=plan["excluded"])).replace("<",r"\u003c")
    html=template.replace("/*RULES*/",rules.replace("</script",r"<\/script")).replace("/*DATA*/null",data)
    atomic_write(root/"report.html",html.encode())


def finish(root,plan,state,log=print):
    if state["phase"]!="judging":
        raise ValueError("选拔只能在所有棋局结束后进行")
    check_inputs(root,plan)
    games=validated_games(plan,state)
    write(root/"games.json",games)
    if plan["mode"]=="challenge":
        results=protocol(plan).scorecard(plan,games["games"],state["probes"])["challenges"]
        for tier,result in results.items():
            if tier not in state["decisions"]:
                state["decisions"][tier]=disposition(root,plan,tier,result,key(games))
                checkpoint(root,state)
    results=summary(plan,state,games)
    write(root/"summary.json",results)
    write(root/"audit.json",audit_index(plan,games,results))
    render(root,plan,games,results)
    state["phase"]="complete"
    checkpoint(root,state)
    log(describe(plan,state))
    for tier,reason in plan["skipped"].items():
        log(f"{tier}　跳过　{reason}")
    for row in results.get("rankings",[]):
        log(f'{row["tier"]}　相对分 {row["elo"]}　{row["wins"]} 胜 {row["draws"]} 和 {row["losses"]} 负')
    for tier,row in results.get("challenges",{}).items():
        status=dict(dry="预演通过",rejected="未通过",promoted="已晋级",stale="权重已改变，未晋级")
        log(f'{tier}　{status[row["decision"]]}　{row["wins"]} 胜 {row["draws"]} 和 {row["losses"]} 负　'
            +'，'.join(row["reasons"]))
    log(str(root/"report.html"))


def replay_search(plan,state,players,log):
    """Read-only deterministic rerun from the original opening and model files."""
    Batch=batch_type(plan)
    original=state["rows"]
    leaves=done=0
    progress=time.monotonic()
    for rows in batches(plan,schedule(plan)):
        with Batch(plan,players,rows,plan["workers"]) as batch:
            while batch.live:
                active=list(batch.live.values())
                leaves+=batch.tick()
                for row in active:
                    target=original[row["id"]]
                    n=len(row["actions"])
                    if n>len(target["actions"]) or row["actions"][-1]!=target["actions"][n-1]:
                        raise ValueError(f'第 {row["id"]+1} 局第 {n} 个动作与原搜索不符')
                if time.monotonic()-progress>=30:
                    log(f'已重算 {leaves:,} 次网络评估，核对中。')
                    progress=time.monotonic()
        if any(row!=original[row["id"]] for row in rows):
            raise ValueError("重算棋谱或终局与原搜索不符")
        done+=len(rows)
        log(f"搜索复算一致　{done}/{len(original)} 局")
    if leaves!=state["leaves"]:
        raise ValueError("网络评估次数与原记录不符")


def verify(root,plan,state,probe=True,replay=False,log=print):
    check_inputs(root,plan)
    if state["phase"]!="complete":
        if replay:
            raise ValueError("只有已完成赛事可以复算完整搜索。暂停的赛事请使用普通 verify。")
        protocol(plan).audit(plan,state["rows"])
        return
    games=validated_games(plan,state)
    if state["rows"] and (replay or (state["probes"] and probe)):
        from .league_runtime import Players,reply_probe
        players=Players(plan)
    if plan["mode"]=="challenge" and state["probes"] and probe:
        actual=reply_probe(players,[g[0] for g in plan["fixtures"]],(root/"reply.npz").read_bytes())
        if actual!=state["probes"]:
            raise ValueError("跟停复算与原记录不符")
    results=summary(plan,state,games)
    if (read(root/"games.json")!=games or read(root/"summary.json")!=results
            or read(root/"audit.json")!=audit_index(plan,games,results)):
        raise ValueError("对局、汇总或审计记录不符")
    for tier,item in results.get("challenges",{}).items():
        status=item["decision"]
        if status=="promoted":
            proof=read(root/f"evidence-{tier}.json")
            registry_data=read(directory(plan["label"])/"models"/"roster.json")
            if (not item["passed"] or plan["dryRun"] or proof["games"]!=key(games)
                    or proof["manifest"]!=key(plan) or proof["result"]!={k:v for k,v in item.items() if k!="decision"}
                    or not any(e["tier"]==tier and e.get("evidence",{}).get("sha256")==key(proof)
                        for e in registry_data["events"])):
                raise ValueError("晋级记录缺少可复核证据")
        elif status!=("rejected" if not item["passed"] else "dry" if plan["dryRun"] else "stale"):
            raise ValueError("晋级判定不符")
    if replay and state["rows"]:
        replay_search(plan,state,players,log)


def run(args,stopping=None,log=print):
    root=folder(args.label,args.name)
    if args.mode in ("round","challenge"):
        prepare(args,root)
    if args.mode in ("pause","status"):
        plan,state=load(root)
        if args.mode=="pause" and state["phase"] in ("ready","running"):
            atomic_write(root/"pause.flag",b"1")
            log("已请求保存暂停。")
        log(describe(plan,state))
        return
    if args.mode=="export":
        plan,state=load(root)
        if not 1<=args.game<=len(state["rows"]):
            raise ValueError("局号超出范围")
        g=state["rows"][args.game-1]
        path=root/f'game-{args.game}.json'
        record="chiqi/2" if protocol(plan) is rescue else "chiqi/1"
        write(path,dict(format=record,actions=g["actions"],maxTurns=plan["maxTurns"]))
        log(str(path))
        return
    if not root.is_dir():
        raise ValueError("找不到赛事目录")
    with lease(root):
        plan,state=load(root)
        if args.mode in ("verify","report"):
            verify(root,plan,state,probe=args.mode=="verify",replay=getattr(args,"replay",False),log=log)
            if args.mode=="report":
                if state["phase"]!="complete":
                    raise ValueError("请先完成本次赛事")
                render(root,plan,read(root/"games.json"),read(root/"summary.json"))
                log(str(root/"report.html"))
            else:
                log("赛事校验通过　"+describe(plan,state))
            return
        log(describe(plan,state))
        if state["phase"]=="complete":
            log(str(root/"report.html"))
            return
        if args.device not in ("auto",plan["device"]):
            raise ValueError("请沿用原设备恢复，避免混用不同计算精度")
        if state["phase"]!="judging":
            check_inputs(root,plan)
            if state["phase"]!="ready":
                protocol(plan).audit(plan,state["rows"])
            log(f'{plan["device"]}　每决策搜索 {plan["simulations"]} 次　按 P 或 Ctrl+C 保存暂停')
            if stopping is not None:
                play(root,plan,state,args.workers or plan["workers"],stopping,log)
            else:
                with stop_controls(root) as requested:
                    play(root,plan,state,args.workers or plan["workers"],requested,log)
        if state["phase"]=="judging":
            finish(root,plan,state,log)


class LeagueParser(argparse.ArgumentParser):
    def parse_args(self,*args,**kwargs):
        options=super().parse_args(*args,**kwargs)
        if options.mode in ("round","challenge") and options.max_turns is None:
            options.max_turns=(rescue if options.rules=="rescue" else classic).DEFAULT_TURNS
        return options


def parser():
    p=LeagueParser(description="M6 四档同开局换色竞技")
    commands=p.add_subparsers(dest="mode",required=True)
    for mode,help_ in [("round","四档循环赛"),("challenge","候选挑战在任"),
                       ("resume","从检查点恢复"),("status","查看进度"),("pause","请求暂停"),
                       ("verify","独立规则与结果复核"),("report","重建离线报告"),("export","导出指定棋谱")]:
        sub=commands.add_parser(mode,help=help_)
        sub.add_argument("--label",default=registry.ACTIVE,help=f"默认 {registry.ACTIVE}，历史赛事请指定 {registry.DEFAULT}")
        sub.add_argument("--name",required=True,help="同名重复命令恢复原赛事，换新权重请更换名称")
        if mode in ("round","challenge","resume"):
            sub.add_argument("--device",choices=("auto","cpu","cuda"),default="auto")
            sub.add_argument("--workers",type=int,choices=range(1,17),metavar="1…16")
        if mode in ("round","challenge"):
            sub.add_argument("--seed",type=int,default=20261230)
            sub.add_argument("--pairs",type=int,default=10 if mode=="round" else 20,help="每组开局对数")
            sub.add_argument("--simulations",type=int,default=32,help="每次决策的搜索次数")
            sub.add_argument("--rules",choices=("rescue","classic"),default="rescue",
                             help="默认判死计分，classic 为历史经典计分。竞技关闭认输")
            sub.add_argument("--max-turns",type=int,help="判死计分默认 160 手，经典计分默认 300 手。自选非标准手数不可晋级")
            sub.add_argument("--batch",type=int,default=128,help="并行局数上限，取偶数")
        if mode=="round":
            sub.add_argument("--kind",choices=("champions","candidates"),default="champions")
        if mode=="challenge":
            sub.add_argument("--tier",choices=("all",*NAMES),default="all")
            sub.add_argument("--dry-run",action="store_true",help="只评测且不写入晋级结果")
        if mode=="export":
            sub.add_argument("--game",type=int,required=True,help="从第 1 局开始编号")
        if mode=="verify":
            sub.add_argument("--replay",action="store_true",help="用原始权重重跑每个搜索并逐动作比较，耗时接近完整比赛")
    return p


def menu():
    print("吃棋　四档竞技　M6\n1　在任循环赛　2　候选循环赛　3　挑战选拔　4　恢复\n"
          "5　暂停　6　状态　7　复核　8　重建报告　9　导出棋谱\n"
          "10　固定题与白方、劣势续弈诊断　0　退出")
    choice=input("选择　").strip()
    if choice in ("0",""):
        return None
    if choice=="10":
        print("固定档案　1　新建评测　2　恢复　3　暂停　4　进度　5　复核　6　重建报告　0　退出")
        op=input("选择　").strip()
        if op in ("0",""):
            return None
        if op not in list("123456"):
            raise ValueError("请选择 0 至 6")
        mode=("run","resume","pause","status","verify","report")[int(op)-1]
        label=input(f"任务名 [{registry.DEFAULT}]　").strip() or registry.DEFAULT
        base=directory(label)/"diagnostics"
        if base.is_dir():
            names=sorted(p.name for p in base.iterdir() if (p/"manifest.json").is_file())
            if names:
                print("已有诊断　"+"　".join(names))
        default=time.strftime("fixed-%m%d-%H%M%S") if op=="1" else ""
        name=input(f"诊断名 [{default}]　").strip() or default
        return ["diagnose",mode,"--label",label,"--name",name]
    if choice not in list("123456789"):
        raise ValueError("请选择 0 至 10")
    mode=("round","round","challenge","resume","pause","status","verify","report","export")[int(choice)-1]
    label=input(f"任务名 [{registry.ACTIVE}]，历史赛事填 {registry.DEFAULT}　").strip() or registry.ACTIVE
    base=directory(label)/"league"
    if base.is_dir():
        print("已有赛事　"+"　".join(sorted(p.name for p in base.iterdir() if (p/"manifest.json").exists())))
    default=f"{mode}-{time.strftime('%m%d-%H%M%S')}" if choice in "123" else ""
    name=input(f"赛事名 [{default}]　").strip() or default
    args=[mode,"--label",label,"--name",name]
    if mode=="round":
        args+=["--kind","champions" if choice=="1" else "candidates"]
    if mode in ("round","challenge"):
        variant=input("计分方式　1　判死 160 手　2　经典 300 手　[1]　").strip() or "1"
        if variant not in ("1","2"):
            raise ValueError("请选择 1 或 2")
        args+=["--rules","rescue" if variant=="1" else "classic"]
        if mode=="round":
            turns=str((rescue if variant=="1" else classic).DEFAULT_TURNS)
            args+=["--max-turns",input(f"手数上限 [{turns}]　").strip() or turns]
    if mode=="challenge":
        args+=["--tier",input("挑战档位 Luna / Terra / Sol / Astra / all [all]　").strip() or "all"]
        print("两组各至少 20 对换色开局，各组得分不低于 55% 且通过跟停诊断后自动晋级。")
        if input("只评测、不晋级？[y/N]　").strip().lower()=="y":
            args.append("--dry-run")
    if mode in ("round","challenge"):
        pairs="10" if mode=="round" else "20"
        args+=["--pairs",input(f"每组开局数 [{pairs}]　").strip() or pairs,
               "--simulations",input("每次决策搜索次数 [32]　").strip() or "32"]
    if mode=="export":
        args+=["--game",input("局号　").strip()]
    return args


def main(argv=None):
    if argv is None:
        argv=sys.argv[1:]
    if not argv or argv==["menu"]:
        argv=menu()
        if not argv:
            return
    if argv[0]=="diagnose":
        from . import diagnose
        diagnose.run(diagnose.parser().parse_args(argv[1:]),log=lambda message:print(message,flush=True))
        return
    args=parser().parse_args(argv)
    if args.mode in ("round","challenge"):
        if (not 1<=args.pairs<=128 or not 1<=args.simulations<=4096 or
            not 0<=args.seed<=0xffffffff or not 6<=args.max_turns<=1000 or
            not 2<=args.batch<=384 or args.batch%2):
            raise ValueError("每组开局 1–128 对，搜索 1–4096 次，种子为 uint32，手数 6–1000，批量为 2–384 的偶数")
    run(args,log=lambda message:print(message,flush=True))


if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("操作已中断，已保存的赛事记录仍可继续使用。")
    except (KeyError,ValueError,RuntimeError,OSError,subprocess.CalledProcessError) as error:
        sys.exit(f"竞技未完成　{error}")
