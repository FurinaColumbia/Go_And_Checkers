"""Portable proof of the 160-hand training games, challenge and round robin.

No optimizer, local paths, database or replay arrays are shipped. The feature
digest of each played position is computed from the stored training arrays,
then checked again by the JavaScript evaluator from the published actions.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from ..m3 import store
from . import registry, release, state, league, league_logic, schedule
from .archive import check_lineup, expect
from .monitor import write_report

ROOT=Path(__file__).with_name("results160")
FORMAT="chiqi/rescue-results/1"
LABEL=registry.ACTIVE
CONTROL_LABEL="M6-control"
CONTROL_NAME="control-160"
BASE_FILES={"audit.json","training.json","report.html"}
MATCH_FILES=("manifest.json","excluded.json","games.json","checkpoint.json",
             "summary.json","audit.json","report.html")


def names(round_name,challenge,control=None):
    expect(control in (None,CONTROL_NAME) and len({round_name,challenge,control})==3,
           "赛事名重复或训练前后对照名称错误")
    files=BASE_FILES.copy()
    for name in (round_name,challenge,control):
        if name is None:
            continue
        store.directory(name)
        files.update(f"league/{name}/{f}" for f in MATCH_FILES)
    proofs={f"league/{challenge}/evidence-{t}.json" for t in registry.NAMES}
    return files,proofs


def write_games(path):
    from .verify import samples
    games=[]
    with state.connection(LABEL) as db:
        db.execute("BEGIN")
        cfg,p,live=state.load(db,LABEL)
        expect(not live and p["phase"]=="next" and cfg["maxTurns"]==160
               and cfg["rules"]=="rescue" and p["slot"]==4*(1+cfg["cycles"]),"训练尚未完成")
        records=sha256()
        for i,r in enumerate(db.execute("SELECT * FROM games ORDER BY id")):
            expect(i==r["id"] and sha256(r["record"].encode()+r["samples"]).hexdigest()==r["digest"],
                   "训练日志内容已变更")
            game=json.loads(r["record"])
            samples(game,r["samples"],cfg)
            games.append(game)
            records.update(r["digest"].encode())
        checked=release.read(store.directory(LABEL)/"audit.json")
        expect(checked["records"]==records.hexdigest() and checked["decisions"]==p["decisions"]
               and checked["code"]==state.fingerprint(cfg),"请使用经过最新校验的训练记录")
        metrics=[json.loads(r[0]) for r in db.execute("SELECT body FROM metrics ORDER BY slot")]
    fields=("tier","step","source","sha256","mentor","slot","cycle")
    path.write_bytes(store.encode(dict(config=cfg,games=games,
        updates=[{k:q[k] for k in fields} for q in metrics])).encode())


def verify_games(root):
    from .verify import audit
    from .bootstrap import model_from_entry
    from ..m3.train import configure,topology
    training=release.read(root/"training.json")
    results=release.read(root/"audit.json")
    starts=release.read(root/"assets"/"starts.json")
    cfg=training["config"]
    rows,updates=training["games"],training["updates"]
    expect(cfg["rules"]==results["rules"]=="rescue" and cfg["maxTurns"]==results["maxTurns"]==160
           and results["code"]==state.fingerprint(cfg) and results["phase"]=="next"
           and results["slot"]==len(updates)==4*(cfg["cycles"]+1)
           and results["games"]==len(rows)==4*cfg["cycles"]*cfg["actors"],"手数、批次或训练版本不匹配")
    original=release.read(release.BUNDLE/"models"/"roster.json")
    active=registry.load_roster(LABEL,"candidates")
    configure("cpu")
    layout=topology()
    for table in (active,registry.load_roster(LABEL,"initial")):
        for tier,entry in table.items():
            net=model_from_entry(layout,entry)
            expect(sum(v.numel() for v in net.parameters())==entry["parameters"],tier+" 参数量错误")
            del net
    prev={t:q.copy() for t,q in original["candidates"].items()}
    historical=release.read(root/"assets"/"index.json")["opponents"]
    for slot,q in enumerate(updates):
        tier,cycle=schedule.slot(slot)
        if slot%4==0:
            pinned={t:v.copy() for t,v in prev.items()}
        if cycle>=0 and cycle%4==3:
            name=schedule.HISTORY[(slot%4+cycle//4)%4]
            mentor=original["initial"]["Luna"] if name=="Luna-8989" else historical[name]
        else:
            mentor=pinned[registry.NAMES[(slot+1+max(0,cycle)%4)%4]]
        step=prev[tier]["step"]+cfg["warm" if cycle<0 else "steps"]
        expect((q["tier"],q["slot"],q["cycle"],q["step"],q["source"],q["mentor"]["sha256"])==
               (tier,slot,cycle,step,prev[tier]["sha256"],mentor["sha256"]),"搭档或权重更新顺序异常")
        prev[tier]=dict(step=step,sha256=q["sha256"])
    for t in registry.NAMES:
        expect(prev[t]["step"]==results["steps"][t]==active[t]["step"]
               and prev[t]["sha256"]==active[t]["sha256"],"发行权重与训练记录不匹配")
    groups=Counter()
    for j,q in enumerate(rows):
        wave,i=divmod(j,cfg["actors"])
        tier,cycle=schedule.slot(wave+4)
        if i==0:
            opening=schedule.games(cycle,starts,cfg)
        g=opening[i]
        meta=updates[wave+4]
        teaching=int(i%8>=2)
        expect(q["tier"]==tier and q["cycle"]==cycle and q["id"]==i
               and q["teacher"]==teaching and q["student"]==(1+i%2 if teaching else 0)
               and q["source"]==meta["source"] and q["opponent"]==meta["mentor"]["sha256"]
               and q.get("start")==g.get("start") and q["actions"][:len(g["actions"])]==g["actions"],
               "训练记录的开局、席位或对手变化")
        groups[q.get("start",{}).get("group","empty")]+=1
    expect(dict(groups)==results["starts"],"训练起点分布有误")
    def batch(part):
        return audit(rows=part,maxTurns=160,rules="rescue",simulations=cfg["simulations"])
    totals=Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for items in pool.map(batch,[rows[i:i+16] for i in range(0,len(rows),16)]):
            for r in items:
                totals["longest"]=max(totals["longest"],r.pop("longest"))
                totals.update(r)
    expect(all(v==results[k] for k,v in totals.items()),"终局或判死统计不一致")
    print(f'160 手训练　{len(rows)} 局　{totals["decisions"]:,} 个决策　重新核对特征、胜负、分差和归属通过',flush=True)


def verify(results=ROOT,replay=False):
    index=release.read(results/"index.json")
    expect(index["format"]==FORMAT and index["label"]==LABEL and
           index["weights"]==release.digest((release.UPDATE/"manifest.json").read_bytes()),"模型包版本有误")
    a,b=index["round"],index["challenge"]
    control=index.get("control")
    files,proofs=names(a,b,control)
    expect(files<=set(index["files"])<=files|proofs,"缺少必要文件或存在未知路径")
    with tempfile.TemporaryDirectory(prefix="chiqi-160-") as tmp:
        previous=store.ROOT
        store.ROOT=Path(tmp)
        try:
            release.deploy(LABEL)
            root=store.directory(LABEL)
            for f,key in index["files"].items():
                raw=(results/f).read_bytes()
                expect(release.digest(raw)==key,"数据摘要不匹配 "+f)
                (root/f).parent.mkdir(parents=True,exist_ok=True)
                (root/f).write_bytes(raw)
            verify_games(root)
            new=registry.load_roster(LABEL,"candidates")
            base=release.read(release.BUNDLE/"models"/"roster.json")
            old=base["champions"]
            regular=registry.load_roster(LABEL,"champions")
            for name,mode in ((a,"round"),(b,"challenge")):
                dest=root/"league"/name
                plan,data=league.load(dest)
                expect(plan["rules"]=="rescue" and not plan["autoResign"] and plan["maxTurns"]==160
                       and plan["mode"]==mode and data["phase"]=="complete","非正式 160 手比赛")
                check_lineup(mode,plan,new,old)
                if mode=="challenge":
                    reference,probes=plan,data["probes"]
                    expect(plan["pairs"]>=league_logic.MIN_PAIRS
                           and plan["simulations"]>=league_logic.MIN_SIMULATIONS,
                           "晋级赛须满足正式评测的开局数与搜索预算")
                    shutil.copyfile(root/"assets"/"reply.npz",dest/"reply.npz")
                    for t,d in data["decisions"].items():
                        model=new[t] if d=="promoted" else old[t]
                        expect(d in ("promoted","rejected") and registry.same_snapshot(regular[t],model),
                               "常用权重与晋级结果不符")
                league.verify(dest,plan,data,probe=replay,replay=replay)
                print(f'{name}　已核验 {len(data["rows"])} 局判死计分和赛事结果',flush=True)
            if control:
                # The reference in this event is the network just before
                # training. Keep it separate from the promotion roster.
                sandbox=store.directory(CONTROL_LABEL)
                # Even a score-only audit validates every participant's
                # immutable tensor hash, including both reference and learner.
                release.deploy(CONTROL_LABEL)
                dest=sandbox/"league"/control
                dest.parent.mkdir(parents=True,exist_ok=True)
                (root/"league"/control).rename(dest)
                trial,record=league.load(dest)
                check_lineup("control",trial,new,base["candidates"])
                fields=("mode","pairs","simulations","maxTurns","prefixHash","code",
                        "device","rules","autoResign","replyHash","finalBudget","seed")
                expect(record["phase"]=="complete" and record["probes"]==probes
                       and all(trial[k]==reference[k] for k in fields),
                       "训练前后对照与正式挑战的条件或跟停测试不一致")
                shutil.copyfile(root/"assets"/"reply.npz",dest/"reply.npz")
                league.verify(dest,trial,record,probe=replay,replay=replay)
                print(f'{control}　已核验 {len(record["rows"])} 局训练前后对照，未参与晋级',flush=True)
        finally:
            store.ROOT=previous


def export(dest,round_name,challenge,control_dir=None):
    root=store.directory(LABEL)
    if dest.exists():
        raise ValueError("请另选尚未使用的输出目录")
    control=CONTROL_NAME if control_dir is not None else None
    files,proofs=names(round_name,challenge,control)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with store.lease(root),tempfile.TemporaryDirectory(prefix=".results160-",dir=dest.parent) as tmp:
        stage=Path(tmp)/"results"
        stage.mkdir()
        write_report(LABEL)
        write_games(stage/"training.json")
        files.update(f for f in proofs if (root/f).is_file())
        for f in sorted(files-{"training.json"}):
            (stage/f).parent.mkdir(parents=True,exist_ok=True)
            source=control_dir/Path(f).name if control and f.startswith(f"league/{control}/") else root/f
            shutil.copyfile(source,stage/f)
        # An independent comparison must never identify a previous candidate
        # as the actual incumbent in the published viewer.
        if control:
            page=stage/"league"/control
            league.render(page,release.read(page/"manifest.json"),release.read(page/"games.json"),
                          release.read(page/"summary.json"),before_after=True)
        index=dict(format=FORMAT,label=LABEL,round=round_name,challenge=challenge,
                   weights=release.digest((release.UPDATE/"manifest.json").read_bytes()),
                   files={f:release.digest((stage/f).read_bytes()) for f in sorted(files)})
        if control:
            index["control"]=control
        (stage/"index.json").write_bytes(store.encode(index).encode())
        verify(stage)
        stage.rename(dest)


if __name__=="__main__":
    p=argparse.ArgumentParser(description="160 手训练及竞技复核")
    p.add_argument("action",choices=("export","verify"))
    p.add_argument("--path",type=Path,default=ROOT)
    p.add_argument("--round",default="round-160")
    p.add_argument("--challenge",default="challenge-160")
    p.add_argument("--control-dir",type=Path,help="只评测训练前后同档对局的独立目录")
    p.add_argument("--replay",action="store_true",help="在相同的设备上重算所有比赛搜索")
    args=p.parse_args()
    if args.action=="export":
        if args.replay:
            p.error("仅 verify 支持 --replay")
        export(args.path,args.round,args.challenge,args.control_dir)
    else:
        verify(args.path,args.replay)
