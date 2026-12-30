"""Export the finished M6 matches and reproduce their scoring off the training machine."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from ..m3 import store
from . import diagnose, diagnose_bank, league, registry, release
from .monitor import write_report

RESULTS=Path(__file__).with_name("results")
FORMAT="chiqi/m6-finished/1"


def expect(ok,why):
    if not ok:
        raise ValueError(why)


def public_notes(text):
    # The released case bank lives next to the model files. The training
    # machine keeps it next to the individual diagnostic runs instead.
    return text.replace("上级目录的 bank53.json",
                        "[固定题库 bank53.json](../../../bundle/diagnostics/bank53.json)")


def check_lineup(mode,plan,roster,initial):
    """Require the four released networks and the exact original controls."""
    expected=dict(roster)
    if mode in ("challenge","control"):
        expect(plan["dryRun"] is (mode=="control") and plan["tier"]=="all" and not plan["skipped"],
               "正式晋级与只评测的训练前后对照必须分开，四个档位都须参赛")
        expected.update({t+"-old":q for t,q in initial.items()})
    elif mode=="round":
        expect(plan["kind"]=="candidates","须提供四档候选循环赛")
    elif mode=="exam":
        expected.update({t+"-initial":initial[t] for t in ("Luna","Terra")})
    else:
        raise ValueError("未知评测类型")
    actual=plan["models"]
    fields=("tier","step","parameters","sha256")
    expect(set(actual)==set(expected) and
           all(actual[k][f]==q[f] for k,q in expected.items() for f in fields),
           "参赛模型或对照与发行快照不同")


def check_pair(long,short,limits=(300,200)):
    expect((long["maxTurns"],short["maxTurns"])==limits,"对照局长不符")
    expect({k:v for k,v in long.items() if k not in ("name","maxTurns")}==
           {k:v for k,v in short.items() if k not in ("name","maxTurns")},
           "两场循环赛须沿用同一开局、搜索、权重与随机种子")


def training_games(label):
    """Anonymized machine games, without samples, replay weights, or optimization data."""
    from . import state
    games=[]
    with state.connection(label) as db:
        for i,raw in db.execute("SELECT id,record FROM games ORDER BY id"):
            g=json.loads(raw)
            if not g.get("start"):
                games.append(dict(id=i,actions=g["actions"],summary=g["summary"]))
    return dict(maxTurns=300,games=games)


def duration(root,round_name,challenge,short,fast):
    return subprocess.check_output(["node",str(Path(__file__).with_name("duration.js")),
            str(root/"training-empty.json"),
            *(str(root/"league"/name/"games.json") for name in (round_name,challenge,short,fast))])


def file_list(round_name,challenge,exam,short,fast):
    files=["report.html","audit.json","training-empty.json","duration.html"]
    for name in (round_name,challenge,short,fast):
        files.extend(f"league/{name}/{n}" for n in ("manifest.json","checkpoint.json","excluded.json",
                    "games.json","summary.json","audit.json","report.html"))
    base=f"diagnostics/{exam}/"
    files.extend(base+n for n in ("manifest.json","checkpoint.json","summary.json","summary.md"))
    files.extend(f"{base}{m}-{s}.json" for m in diagnose.MODELS for s in ("exam","white","restart"))
    return files


def export(label,round_name,challenge,exam,dest,bundle,short="round-200",fast="round-160"):
    """Keep only finished, public match proofs. No private training or optimizer database."""
    expect(not dest.exists(),"请指定尚未使用的结果目录")
    for name in (round_name,challenge,exam,short,fast):
        store.directory(name)
    root=store.directory(label)
    with store.lease(root):
        from . import state
        task=state.status(label)
        report=release.read(root/"audit.json")
        p=task["progress"]
        expect(task["status"]=="complete" and report["slot"]==p["slot"] and report["steps"]==p["updates"]
               and report["games"]==p["done"] and report["decisions"]==p["decisions"],"请先复核完整训练")
        check_pair(release.read(root/"league"/round_name/"manifest.json"),
                   release.read(root/"league"/short/"manifest.json"))
        check_pair(release.read(root/"league"/short/"manifest.json"),
                   release.read(root/"league"/fast/"manifest.json"),(200,160))
        store.atomic_write(root/"training-empty.json",store.encode(training_games(label)).encode())
        store.atomic_write(root/"duration.html",duration(root,round_name,challenge,short,fast))
        write_report(label)
        names=file_list(round_name,challenge,exam,short,fast)
        for tier in registry.NAMES:
            proof=f"league/{challenge}/evidence-{tier}.json"
            if (root/proof).exists():
                names.append(proof)
        dest.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".results-") as tmp:
            stage=Path(tmp)/"results"
            files={}
            for name in names:
                target=stage/name
                target.parent.mkdir(parents=True,exist_ok=True)
                raw=(root/name).read_bytes()
                if name.endswith("/summary.md"):
                    raw=public_notes(raw.decode()).encode()
                target.write_bytes(raw)
                files[name]=sha256(raw).hexdigest()
            index=dict(format=FORMAT,label=label,round=round_name,challenge=challenge,exam=exam,short=short,fast=fast,
                       bundle=sha256((bundle/"manifest.json").read_bytes()).hexdigest(),files=files)
            (stage/"index.json").write_bytes(store.encode(index).encode())
            verify(stage,bundle)
            stage.rename(dest)


def verify(results=RESULTS,bundle=release.BUNDLE,replay=None):
    index=release.read(results/"index.json")
    expect(index["format"]==FORMAT and
           index["bundle"]==sha256((bundle/"manifest.json").read_bytes()).hexdigest(),"模型与档案版本不一致")
    label=index["label"]
    a,b,d,s,f=(store.directory(index[k]).name for k in ("round","challenge","exam","short","fast"))
    required=set(file_list(a,b,d,s,f))
    proofs={f"league/{b}/evidence-{t}.json" for t in registry.NAMES}
    expect(required<=set(index["files"])<=required|proofs,"结果清单缺失或包含未知文件")
    with tempfile.TemporaryDirectory(prefix="verify-m6-") as tmp:
        previous=store.ROOT
        store.ROOT=Path(tmp)
        try:
            release.deploy(label,bundle)
            root=store.directory(label)
            for name,key in index["files"].items():
                raw=(results/name).read_bytes()
                expect(sha256(raw).hexdigest()==key,"文件摘要变化 "+name)
                target=root/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(raw)
            # This is a fresh temporary installation. Its data and history come
            # exclusively from the release, not the user's installed models.
            roster=registry.load_roster(label,"candidates")
            initial=registry.load_roster(label,"initial")
            champions=registry.load_roster(label,"champions")
            audit=release.read(root/"audit.json")
            expect(audit["steps"]=={t:q["step"] for t,q in roster.items()},"模型与训练汇总不符")
            reference=None
            for name,mode in ((a,"round"),(s,"round"),(f,"round"),(b,"challenge")):
                base=root/"league"/name
                plan,state=league.load(base)
                expect(state["phase"]=="complete" and plan["mode"]==mode,"赛事阶段错误")
                check_lineup(mode,plan,roster,initial)
                if name==a:
                    reference=plan
                elif name==s:
                    check_pair(reference,plan)
                elif name==f:
                    check_pair(reference,plan,(300,160))
                if plan["replyHash"]:
                    shutil.copyfile(root/"assets"/"reply.npz",base/"reply.npz")
                rerun=replay in ({s:"short",f:"fast"}.get(name,mode),"all")
                league.verify(base,plan,state,probe=rerun,replay=rerun)
                if mode=="challenge":
                    for t in roster:
                        decision=state["decisions"][t]
                        chosen=roster if decision=="promoted" else initial
                        expect(decision in ("promoted","rejected") and
                               registry.same_snapshot(champions[t],chosen[t]),t+" 常用模型不符合晋级结果")
                print(f'{name}　已复核 {len(state["rows"])} 局的合法性、计分和统计',flush=True)
            expect(len(release.read(root/"training-empty.json")["games"])==audit["starts"]["empty"],
                   "空盘训练局数不符")
            expect((root/"duration.html").read_bytes()==duration(root,a,b,s,f),"局长报告与棋谱不符")
            print("已逐手复算空盘训练棋、160/200/300 手对照与终局新规试算",flush=True)
            base=root/"diagnostics"/d
            plan,state=diagnose.read_job(base)
            expect(state["phase"]=="complete" and not plan["sample"] and not plan["only"],"固定诊断不完整")
            check_lineup("exam",plan,roster,initial)
            cases=diagnose.validate(plan,diagnose_bank.load(label))
            diagnose.verify(base,plan,state,cases)
            from .diagnose_scores import markdown
            expect((base/"summary.md").read_text(encoding="utf8")==
                   public_notes(markdown(release.read(base/"summary.json"))),"固定题摘要与答卷不符")
            print(f'{d}　已复核 {len(state["done"])} 组固定题、续弈和统计',flush=True)
        finally:
            store.ROOT=previous


if __name__=="__main__":
    parser=ArgumentParser(description="吃棋 · 导出或复核随附的完整评测")
    parser.add_argument("action",choices=["export","verify"])
    parser.add_argument("--label",default=registry.DEFAULT)
    parser.add_argument("--round",default="round-01")
    parser.add_argument("--short",default="round-200")
    parser.add_argument("--fast",default="round-160")
    parser.add_argument("--challenge",default="challenge-01")
    parser.add_argument("--exam",default="fixed-01")
    parser.add_argument("--path",type=Path,default=RESULTS)
    parser.add_argument("--bundle",type=Path,default=release.BUNDLE)
    parser.add_argument("--replay",choices=("round","short","fast","challenge","all"),nargs="?",const="all",
                        help="按冻结的原设备及搜索配置重算循环赛或晋级挑战")
    args=parser.parse_args()
    if args.action=="export":
        if args.replay:
            parser.error("只有 verify 支持 --replay")
        export(args.label,args.round,args.challenge,args.exam,args.path,args.bundle,args.short,args.fast)
    else:
        verify(args.path,args.bundle,args.replay)
