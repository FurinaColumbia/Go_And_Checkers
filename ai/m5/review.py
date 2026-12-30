"""Verify the complete M5-02 results and generate the local comparison."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
import subprocess
from .trials import ROOT,ORIGINAL,read,select,sha,summarize_extra
from .compare import require,read_restart,margin
from .exam import summarize,inspect,HERE
from .report import report
from ..m3.store import Store,encode,atomic_write
from ..m4.comeback import source
from ..m4.league import digest
from ..m4.starts import catalog

ANCHORS=["Luna","Terra","control","1296"]
FINAL="1776"


def check_answers(key,rows,cases,extra=False):
    inputs=[dict(color=q["color"],actions=q["actions"]+a["actions"],threat=q["kind"]=="threat",
                 risk=q["kind"]=="risk") for q,a in zip(cases,rows,strict=True)]
    replayed=inspect(inputs)
    for q,a,r in zip(cases,rows,replayed,strict=True):
        require(not r["chain"] and a["actions"] and all(a[k]==v for k,v in r.items()),"题库复盘错误 "+key)
        r["actions"]=a["actions"]
    metrics=summarize_extra(cases,replayed) if extra else summarize(cases,replayed)
    require(replayed==rows,"题目分数不符")
    return metrics


def panels(keys,base,extra,s,info):
    meta=read(ROOT/"replay-only.json")
    charts={}
    answers={}
    weights={"Luna":info["controlWeight"],"Terra":info["parentWeight"],"control":meta["sha256"]}
    for key in keys:
        z=read(ROOT/f"test-{key}.json")
        if key not in weights:
            weights[key]=digest(s,int(key))
        require(z["key"]==key and z["weights"]==weights[key] and z["budget"]==32 and
                sha(base)==z["base"] and sha(extra)==z["extra"],"题库或推理条件不匹配")
        if key in ("Luna","Terra"):
            require(z["answers"]==read(ORIGINAL/f"exam-{key}-912-32.json")["answers"],"旧模型答卷变化")
        a=check_answers(key,z["answers"],base)
        b=check_answers(key,z["extended"],extra,True)
        require(a==z["summary"] and b==z["additional"],"题库统计不符")
        charts[key]=dict(standard=a,extra=b)
        answers[key]=z["answers"]+z["extended"]
        print(key,"保气 / 残局 / 失分",[(r["threats"]-r["unsafe"],r["optimal"],r["pointsLost"]) for r in (a,b)],flush=True)
    return charts,answers,weights


def restarts(keys):
    with Store("Luna-M4-05") as ref:
        command=source(ref.config)
    summaries={}
    records={}
    starts=None
    for k in keys:
        if k=="control":
            continue
        step=912 if k in ("Luna","Terra") else int(k)
        tier="Luna" if k=="Luna" else "Terra"
        path=(ORIGINAL if step==912 else ROOT)/f"restart-{tier}-{step}-32.json"
        result=read_restart(path,command,step,32)
        if starts is None:
            starts=result["selected"]
        require(result["selected"]==starts and len(starts)==36,"续弈来源变化")
        records[k]=[dict(margin=margin(g),actions=g["actions"]) for g in result["games"]]
        summaries[k]=result["summary"]
    return starts,records,summaries


def match_results():
    audits=json.loads(subprocess.check_output(["node",str(HERE.parent/"m3"/"check.js"),"arena",str(ROOT),"300"]))
    results={}
    opening_keys=set()
    for ref in ("Luna","Terra"):
        rows=[]
        totals=[]
        for key in ("standard","fresh"):
            file=f"duel-{FINAL}-32-20-{ref}-{key}.json"
            data=read(ROOT/file)
            z=data["summary"]
            r=next(a for a in audits if a["file"]==file)
            require(z["reference"]==ref and z["candidate"]=="Terra" and z["incumbent"]==912 and
                    z["step"]==int(FINAL) and z["simulations"]==32 and z["pairs"]==20 and
                    z["fresh"]==(key=="fresh") and not z["defense"],"换色对局设置不符")
            previous=read(ORIGINAL/f"duel-912-32-20-{key}.json")
            if ref=="Luna":
                require(previous["summary"]["seed"]==z["seed"] and all(a["actions"][:4]==b["actions"][:4]
                        for a,b in zip(data["games"],previous["games"],strict=True)),"Luna 对照开局改动")
            for a,b in zip(data["games"][::2],data["games"][1::2],strict=True):
                opening_keys.add(tuple(a["actions"][:4]))
                require(a["actions"][:4]==b["actions"][:4],"开局不匹配")
                totals.append(sum(1 if margin(g)>0 else .5 if margin(g)==0 else 0 for g in (a,b)))
            rows.append(dict(z,file=file,mean=r["meanMargin"],loss12=r["loss12"],avoidable=r["student"]["avoidable"]))
        results[ref]=dict(sets=rows,points=totals)
    require(len(opening_keys)==80,"开局重复")
    return results


def paired(cases,answers,old,new):
    result={}
    for i,(q,a,b) in enumerate(zip(cases,answers[old],answers[new],strict=True)):
        if q["kind"]=="exact" and q["best"]!=q["worst"]:
            left,right=a["guarantee"]==q["best"],b["guarantee"]==q["best"]
        elif q["kind"]=="threat":
            left,right=not a["unsafe"],not b["unsafe"]
        else:
            continue
        counts=result.setdefault(q["kind"],dict(improved=0,worse=0,same=0))
        counts["same" if left==right else "improved" if right else "worse"]+=1
    return result

def build(preview=False):
    keys=ANCHORS+([] if preview else [FINAL])
    base,extra=select()
    with Store("Terra-M5-02") as s:
        cfg=s.config
        info=cfg["lessons"]
        proof=read(ROOT/"label-audit.json")
        ablation=read(ROOT/"replay-only.json")
        require(proof["sourceFiles"]==sha256((ROOT/"lessons.json").read_bytes()).hexdigest() and
                proof["arrays"]==sha256((ROOT/"lessons.npz").read_bytes()).hexdigest() and
                proof["arrays"]==cfg["practice"]["files"]["lessons.npz"],"训练标签发生变化")
        require(ablation["source"]==info["checkpoint"] and ablation["history"]==cfg["m5"]["history"] and
                ablation["rng"]==read(ROOT/"study-rng.json")["rng"] and
                sha256((ROOT/"replay-only-1296.pt").read_bytes()).hexdigest()==ablation["sha256"],"抽样对照不一致")
        with Store(info["parent"]) as parent,Store(info["control"]) as control:
            old,_,blob=parent.load()
            require(old["updates"]==912 and sha256(blob).hexdigest()==info["checkpoint"] and
                    digest(parent,912)==info["parentWeight"] and digest(control,912)==info["controlWeight"],
                    "对照组变化")
            used={json.loads(row[0]).get("start",{}).get("source")
                  for row in parent.db.execute("SELECT record FROM games")}
            require([q for q in catalog(parent) if q["source"] not in used]==catalog(s),"劣势起点重复")
        tests,answers,weights=panels(keys,base,extra,s,info)
        starts,restarts_data,rest=restarts(keys)
        cases=base+extra
        guards=[i for i,q in enumerate(cases) if q["kind"]=="threat"]
        lines=[dict(prefix=cases[i]["actions"],lines=[answers[k][i]["actions"] for k in keys]) for i in guards]
        attacks=json.loads(subprocess.check_output(["node",str(HERE/"threat_review.js")],
                         input=encode(lines).encode()))
        for i,choices in zip(guards,attacks,strict=True):
            for k,attack in zip(keys,choices,strict=True):
                require(bool(attack)==answers[k][i]["unsafe"],"危险走法证据错误")
                answers[k][i]["attack"]=attack
        for name,idx in (("standard",[i for i in guards if i<len(base)]),("extra",[i for i in guards if i>=len(base)])):
            for k in keys:
                examined=[answers[k][i]["attack"] for i in idx if answers[k][i]["attack"]]
                tests[k][name]["immediate"]=sum(q["immediate"] for q in examined)
                tests[k][name]["delayed"]=sum(not q["immediate"] for q in examined)
        shapes=json.loads(subprocess.check_output(["node",str(HERE/"positions.js")],
            input=encode(dict(questions=cases,solutions=[[r["actions"] for r in answers[key]] for key in keys],
                              starts=starts)).encode()))
        for p,b in zip(starts,shapes["origins"],strict=True):
            p["board"]=b
        items=[]
        for i,(q,r) in enumerate(zip(cases,shapes["rows"],strict=True)):
            info_q=dict(r,kind=q["kind"],color=q["color"],actions=q["actions"],extra=i>=len(base))
            if "options" in q:
                info_q.update(best=q["best"],worst=q["worst"],
                              optimal=next(t["line"] for t in q["options"] if t["margin"]==q["best"]))
            items.append(info_q)
        detail=dict(items=items,rows=restarts_data,answers=answers,starts=starts,
                    points=shapes["points"],neighbors=shapes["neighbors"],actions=shapes["actions"])
        metrics=[json.loads(row[0]) for row in s.db.execute("SELECT body FROM metrics ORDER BY step")]
        stats=dict(keys=keys,tests=tests,restarts=rest,trajectory=metrics,controls=ablation,weights=weights,
                   labels=info["assets"],witness=proof,config=info,skip=len(read(ROOT/"extra-end.json")["skip"]))
        if preview:
            print("题库通过预检")
            return
        status,live,weights=s.load()
        train=read(s.path/"audit.json")
        require(s.status()["status"]=="complete" and not live and not status["skipped"] and not status["pending"]
                and status["done"]==train["games"]==160 and status["updates"]==train["updates"]==int(FINAL)
                and sha256(weights).hexdigest()==train["checkpoint"],"训练尚未校验完成")
        stats.update(duels=match_results(),decisions=status["decisions"],games=status["done"],seeded=train["seeded"],
                     seconds=status["seconds"],peakMB=status["peakMB"],steps=status["updates"]-info["step"],
                     changes={k:paired(cases,answers,k,FINAL) for k in ("Terra","Luna","1296")})
        audit=dict(trained=train["games"],decisions=train["newExamined"],positions=len(items),examScores=len(items)*len(keys),
                   games=160,continuations=len(starts)*len(rest),labels=proof,tests=sha(cases),
                   summary=sha(stats),detail=sha(detail),weights=stats["weights"],lunaFrozen=True)
        template=(HERE/"study.html").read_text(encoding="utf8")
        body=encode(dict(data=stats,detail=detail)).replace("<",r"\u003c")
        page=template.replace("/*DATA*/null",body)
        require(page!=template,"缺少数据入口")
        for f,obj in [("summary.json",stats),("audit.json",audit)]:
            atomic_write(ROOT/f,encode(obj).encode())
        atomic_write(ROOT/"report.html",page.encode())
        report(s)
        print(ROOT/"report.html",audit["examScores"],"份答案",stats["changes"],flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--preview",action="store_true")
    build(ap.parse_args().preview)

