"""Re-score the frozen tests, finals and complete head-to-head games without a network."""
from hashlib import sha256
from statistics import mean
import argparse
import json
import subprocess
from .eval53 import PREV,ROOT,HERE,SEED,FINAL,freeze_bank,keyinfo,white_stats
from .review import check_answers,paired
from .trials import read,sha,select,ORIGINAL
from .compare import require,read_restart,margin
from .report import report
from ..m3.store import Store,encode,atomic_write
from ..m4.league import digest
from ..m4.comeback import source

KEYS=["Luna","1776","2096",FINAL]


def verify_models(keys):
    result={}
    for k in keys:
        name,step=keyinfo(k)
        with Store(name) as s:
            result[k]=digest(s,step)
    return result


def movement(old,new):
    return dict(gained=sum(a<=0 and b>0 for a,b in zip(old,new,strict=True)),
                lost=sum(a>0 and b<=0 for a,b in zip(old,new,strict=True)))


def panels(keys,weights,bank,base,extra):
    tests,answers={},{}
    cases=base+extra+bank["emergency"]
    for key in keys:
        path=PREV if key in ["Luna","1776"] else ROOT
        q=read(path/f"test-{key}.json")
        require(q["base"]==sha(base) and q["extra"]==sha(extra) and q["weights"]==weights[key] and
                q["key"]==key and q["budget"]==32,"题目或快照变化")
        a=check_answers(key,q["answers"],base)
        b=check_answers(key,q["extended"],extra,True)
        require(a==q["summary"] and b==q["additional"],"题库统计错误")
        more=read(ROOT/f"instant-{key}.json")
        require(more["weights"]==weights[key] and more["budget"]==32 and more["bank"]==sha(bank),"急救题不匹配")
        emergency=check_answers(key,more["answers"],bank["emergency"],True)
        answers[key]=q["answers"]+q["extended"]+more["answers"]
        tests[key]=dict(standard=a,extra=b,emergency=emergency)
    guards=[i for i,q in enumerate(cases) if q["kind"]=="threat"]
    lines=[dict(prefix=cases[i]["actions"],lines=[answers[k][i]["actions"] for k in keys]) for i in guards]
    witnesses=json.loads(subprocess.check_output(["node",str(HERE/"threat_review.js")],input=encode(lines).encode()))
    for i,attacks in zip(guards,witnesses,strict=True):
        for k,attack in zip(keys,attacks,strict=True):
            require(bool(attack)==answers[k][i]["unsafe"],"保气题应手有误")
            answers[k][i]["attack"]=attack
    for key in keys:
        for group,start,end in [("standard",0,len(base)),("extra",len(base),len(base)+len(extra)),
                                ("emergency",len(base)+len(extra),len(cases))]:
            items=[answers[key][i]["attack"] for i in guards if start<=i<end]
            tests[key][group].update(immediate=sum(bool(v and v["immediate"]) for v in items),
                                     delayed=sum(bool(v and not v["immediate"]) for v in items))
        a,b=tests[key]["standard"],tests[key]["extra"]
        tests[key]["combined"]={k:a[k]+b[k] for k in ("threats","immediate","delayed","unsafe",
                            "distinct","optimal","pointsLost","critical","secured")}
        print(key,tests[key]["combined"],"急救失误",tests[key]["emergency"]["immediate"],flush=True)
    return tests,answers,cases


def restarts(keys,weights,bank):
    starts,rows,counts,white=[],{},{},{}
    with Store("Luna-M4-05") as ref:
        cmd=source(ref.config)
    for key in keys:
        name,step=keyinfo(key)
        path=ORIGINAL if key=="Luna" else PREV if key=="1776" else ROOT
        result=read_restart(path/f"restart-{name.split('-')[0]}-{step}-32.json",cmd,step,32)
        if not starts:
            starts=result["selected"]
        require(starts==result["selected"] and len(starts)==36,"续弈题库不一致")
        counts[key]=result["summary"]
        z=read(ROOT/f"white-{key}.json")
        require(z["bank"]==sha(bank) and z["weights"]==weights[key] and z["opponent"]==weights["Luna"]
                and z["seed"]==SEED and z["budget"]==32 and z["key"]==key,"白方复测条件不符")
        fresh=white_stats(bank["white"],z["games"])
        require(fresh==z["summary"],"白方起点统计错误")
        white[key]={k:v for k,v in fresh.items() if k!="rows"}
        trailing=[r for r in fresh["rows"] if r["start"]<=-5]
        white[key].update(trailing=len(trailing),recovered=sum(g["margin"]>0 for g in trailing))
        rows[key]=[dict(margin=margin(g),actions=g["actions"]) for g in result["games"]+z["games"]]
    for q in starts:
        q["kind"]="restart"
    starts.extend(dict(q,kind="white",startMargin=q["diff"]) for q in bank["white"])
    return starts,rows,counts,white


def arena_results():
    def audit(root):
        cmd=["node",str(HERE.parent/"m3"/"check.js"),"arena",str(root),"300"]
        return {a["file"]:a for a in json.loads(subprocess.check_output(cmd))}
    sources={root:audit(root) for root in (PREV,ROOT)}
    results,old={},[]
    openings=set()
    for key,root,step,ref,incumbent in [("previous",PREV,1776,"Luna",912),
                           ("Luna",ROOT,int(FINAL),"Luna",912),("Terra",ROOT,int(FINAL),"Terra",1776)]:
        sets=[]
        games=[]
        for tag in ["standard","fresh"]:
            name=f"duel-{step}-32-20-{ref}-{tag}.json"
            data=read(root/name)
            z=data["summary"]
            a=sources[root][name]
            require(z["incumbent"]==incumbent and z["step"]==step and z["reference"]==ref and
                    z["candidate"]=="Terra" and z["simulations"]==32 and z["pairs"]==20 and
                    z["fresh"]==(tag=="fresh") and not z["defense"],"换色赛条件变化")
            sets.append(dict(z,file=name,mean=a["meanMargin"],loss12=a["loss12"],phases=a["phases"],
                      avoidable=a["student"]["avoidable"],behind=a["behind"],reversed=a["reversed"]))
            games.extend(data["games"])
            if key=="Luna":
                require(z["seed"]==results["previous"]["sets"][int(z["fresh"])]["seed"],"开局种子变化")
            for l,r in zip(data["games"][::2],data["games"][1::2],strict=True):
                require(l["actions"][:4]==r["actions"][:4] and (l["color"],r["color"])==(1,2),"配对开局错误")
                if root==ROOT:
                    openings.add(tuple(l["actions"][:4]))
        phases=[]
        for i in range(5):
            p=[s["phases"][i] for s in sets]
            phases.append(dict(turn=p[0]["turn"],white=sum(t["white"]["margin"] for t in p)/40,
                 black=sum(t["black"]["margin"] for t in p)/40,ahead=sum(t["white"]["ahead"] for t in p)))
        totals={k:sum(z[k] for z in sets) for k in ("wins","draws","losses","whiteWins","blackWins","loss12","avoidable")}
        results[key]=dict(sets=sets,phases=phases,mean=mean(margin(g) for g in games),**totals)
        if key=="previous":
            old=games
        elif key=="Luna":
            require(all(a["color"]==b["color"] and a["actions"][:4]==b["actions"][:4] for a,b in
                       zip(games,old,strict=True)),"新旧 Terra 开局不一致")
            for kind,c in [("all",0),("white",2)]:
                results[key][kind]=movement(*([margin(g) for g in group if not c or c==g["color"]] for group in (old,games)))
    require(len(openings)==80,"重复开局")
    return results


def build(preview=False):
    keys=KEYS[:-1] if preview else KEYS
    main=[k for k in keys if k!="2096"]
    bank=freeze_bank()
    base,extra=select()
    w=verify_models(keys)
    tests,answers,cases=panels(keys,w,bank,base,extra)
    starts,rows,rest,white=restarts(main,w,bank)
    shapes=json.loads(subprocess.check_output(["node",str(HERE/"positions.js")],
        input=encode(dict(questions=cases,solutions=[[r["actions"] for r in answers[k]] for k in keys],
                          starts=starts)).encode()))
    items=[]
    for i,(q,board) in enumerate(zip(cases,shapes["rows"],strict=True)):
        item=dict(board,color=q["color"],actions=q["actions"],kind=q["kind"],extra=i>=len(base))
        if i>=len(base)+len(extra):
            item["kind"]="emergency"
        if "options" in q:
            item.update(best=q["best"],worst=q["worst"],optimal=next(x["line"] for x in q["options"] if x["margin"]==q["best"]))
        items.append(item)
    for q,b in zip(starts,shapes["origins"],strict=True):
        q["board"]=b
    detail=dict(items=items,answers=answers,starts=starts,rows=rows,
                points=shapes["points"],neighbors=shapes["neighbors"],actions=shapes["actions"])
    if not preview:
        forks=[dict(prefix=q["actions"],side=q["color"],old=rows["1776"][i]["actions"],
                    latest=rows[FINAL][i]["actions"]) for i,q in enumerate(starts)]
        detail["forks"]=json.loads(subprocess.check_output(["node",str(HERE/"traces53.js")],
                                              input=encode(forks).encode()))
    proof=read(ROOT/"focus-audit.json")
    with Store("Terra-M5-03") as s:
        cfg=s.config
        info=cfg["lessons"]
        for f,h in proof["hashes"].items():
            require(h==cfg["practice"]["files"][f] and h==sha256((ROOT/f).read_bytes()).hexdigest(),"训练数据发生变化")
        require(info["controlWeight"]==w["Luna"] and info["parentWeight"]==w["1776"] and
                digest(s,1776)==w["1776"],"对照或继承权重发生变化")
        with Store(info["parent"]) as old,Store(info["control"]) as control:
            require(sha256(old.load()[2]).hexdigest()==info["checkpoint"] and control.load()[0]["updates"]==912,
                    "原始存档已变化")
        if preview:
            print("固定评测、起点、应手与原始模型复核完成",flush=True)
            return
        arena=arena_results()
        status,live,weights=s.load()
        train=read(s.path/"audit.json")
        metrics=[json.loads(r[0]) for r in s.db.execute("SELECT body FROM metrics ORDER BY step")]
        require(s.status()["status"]=="complete" and not live and not status["skipped"] and not status["pending"]
                and status["done"]==train["games"]==160 and status["updates"]==train["updates"]==int(FINAL)
                and len(metrics)==6 and sha256(weights).hexdigest()==train["checkpoint"],"训练存档有误")
        from .budget53 import validate
        deeper={}
        for k in main:
            source=ROOT if k==FINAL else PREV
            probe=read(ROOT/("budget64.json" if k==FINAL else f"budget64-{k}.json"))
            deeper[k]=validate(probe,base,extra,bank["emergency"],read(source/f"test-{k}.json"))
            require(deeper[k]==probe["summary"] and probe["weights"]==w[k],"64 次搜索复核失败")
        sol=read(ROOT/"sol-probe.json")
        require(sol["source"]==w[FINAL] and sol["updates"]==0,"扩容来源不符")
        reference=read(ROOT/"sol-transfer-1776.json")
        require(reference["source"]==w["1776"] and reference["updates"]==0,"原模型扩容来源不符")
        sol["previous"]=reference
        n=len(base)+len(extra)
        changes=paired(cases[:n],{k:v[:n] for k,v in answers.items()},"1776",FINAL)
        for key in ["restart","white"]:
            changes[key]=movement(*([r["margin"] for r,q in zip(rows[k],starts,strict=True) if q["kind"]==key]
                                    for k in ("1776",FINAL)))
        changes["emergency"]=movement(*([int(not (r["attack"] and r["attack"]["immediate"]))
            for r in answers[k][len(base)+len(extra):]] for k in ("1776",FINAL)))
        stats=dict(keys=keys,tests=tests,white=white,restarts=rest,trajectory=metrics,weights=w,
                   labels=cfg["focus53"]["assets"],proof=proof,config=cfg["focus53"],sol=sol,search64=deeper,
                   duels=arena,decisions=status["decisions"],games=status["done"],seeded=train["seeded"],
                   seconds=status["seconds"],peakMB=status["peakMB"],steps=status["updates"]-info["step"],
                   changes=changes)
        audit=dict(trained=train["games"],decisions=train["newExamined"],positions=len(items),examScores=len(items)*len(keys),
                   search64=len(items)*len(main),newDuels=160,continuations=len(starts)*len(main),labels=proof,tests=sha(cases),bank=sha(bank),
                   summary=sha(stats),detail=sha(detail),weights=stats["weights"],lunaFrozen=True)
        template=(HERE/"focus.html").read_text(encoding="utf8")
        body=encode(dict(data=stats,detail=detail)).replace("<",r"\u003c")
        page=template.replace("/*DATA*/null",body)
        require(page!=template,"缺少数据入口")
        for f,obj in [("summary.json",stats),("audit.json",audit)]:
            atomic_write(ROOT/f,encode(obj).encode())
        atomic_write(ROOT/"report.html",page.encode())
        report(s)
        print(ROOT/"report.html",audit["examScores"],"份答案",changes,flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--preview",action="store_true")
    build(ap.parse_args().preview)
