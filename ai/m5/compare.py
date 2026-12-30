"""Replay the two M5 branches' tests and build a stand-alone comparison."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import subprocess
from .arena import destination, HERE
from .exam import bank, summarize, inspect
from .setup import digest_history
from ..m3.store import Store, atomic_write, encode
from ..m4.comeback import source
from ..m4.league import digest
from ..m4.starts import catalog, sample_count, new_game


def read(p):
    return json.loads(p.read_bytes())


def require(value, message):
    if not value:
        raise ValueError(message)


def checksum(value):
    return sha256(encode(value).encode()).hexdigest()


def branch(store, parent):
    s=store.status()
    cfg=store.config
    spec=cfg["m5"]
    require(s["status"]=="complete" and not s["pending"] and not s["skipped"],"训练还未完整结束")
    audit=read(store.path/"audit.json")
    require(audit["checkpoint"]==sha256(store.load()[2]).hexdigest() and
            audit["history"]==spec["history"] and audit["updates"]==s["updates"] and
            audit["games"]==cfg["games"] and audit["newExamined"]==s["decisions"],"请重新验证本次训练")
    require(digest_history(store.db.execute("SELECT * FROM history ORDER BY id"))==spec["history"],"历史样本不符")
    metrics=[json.loads(row[0]) for row in store.db.execute("SELECT body FROM metrics ORDER BY step")]
    require([r["step"] for r in metrics]==[spec["warm"]+i*spec["steps"] for i in range(len(metrics))]
            and metrics[-1]["step"]==s["updates"],"学习步数不符")
    used={json.loads(r[0]).get("start",{}).get("source") for r in parent.db.execute(
        "SELECT record FROM games WHERE id>=?", (parent.config["practice"]["start"],))}
    starts=catalog(store)
    require(starts==[g for g in catalog(parent) if g["source"] not in used],"起点来源不符")
    plan=[]
    for i,(body,) in enumerate(store.db.execute("SELECT record FROM games ORDER BY id")):
        g=json.loads(body)
        init=new_game(cfg,starts,i)
        require(init.get("start")==g.get("start") and init["actions"]==g["actions"][:-sample_count(g)],
                "起点不一致")
        plan.append([g["student"],g["teacher"],g.get("start")])
    x=[v[2] for v in plan if v[2]]
    require(len(x)==audit["seeded"] and len({v["source"] for v in x})==len(x),"起点复用，不能作为首轮对照")
    info=dict(tier=cfg["tier"],parameters=s["parameters"],updates=s["updates"],games=s["done"],
              decisions=s["decisions"],memory=s["peakMB"],seconds=metrics[-1]["seconds"],
              history=spec["history"],comparison=spec["comparison"],snapshots=metrics,
              weights={m["step"]:digest(store,m["step"]) for m in metrics},initial=spec["initial"],
              seeded=len(x),white=sum(v["side"]==2 for v in x),behind=sum(v["behind"] for v in x)/len(x),
              selfPlay=sum(not v[1] for v in plan),plan=checksum(plan))
    return info


def exam_at(root,tier,step,budget,cases,bank_hash):
    data=read(root/f"exam-{tier}-{step}-{budget}.json")
    require([data[k] for k in ("tier","step","budget","bank")]==[tier,step,budget,bank_hash],
            "不同步的题库或搜索预算")
    rows=data["answers"]
    inputs=[dict(color=q["color"],actions=q["actions"]+a["actions"],threat=q["kind"]=="threat",
                 risk=q["kind"]=="risk") for q,a in zip(cases,rows,strict=True)]
    replayed=inspect(inputs)
    for q,a,result in zip(cases,rows,replayed,strict=True):
        require(not result["chain"] and len(a["actions"]) and all(a[k]==v for k,v in result.items()),"专项重放失败")
        result["actions"]=a["actions"]
    stats=summarize(cases,replayed)
    require(stats==data["summary"] and replayed==rows,"专项汇总不一致")
    return stats,rows


def read_restart(path,command,step,budget):
    data=read(path)
    reviewed=json.loads(subprocess.check_output(command,input=encode(dict(
        step=step,simulations=budget,games=data["games"])).encode()))
    require(data==reviewed,"续弈选题、规则或统计不一致")
    return data


def margin(game):
    r=game["summary"]
    return (r["blackScore"]-r["whiteScore"])*(1 if game["color"]==1 else -1)


def head_to_head(root,step,budget,pairs):
    audits=json.loads(subprocess.check_output(["node",str(HERE.parent/"m3"/"check.js"),"arena",str(root),"300"]))
    answers=[]
    openings=set()
    pairpoints=[]
    for key in ("standard","fresh"):
        file=f"duel-{step}-{budget}-{pairs}-{key}.json"
        data=read(root/file)
        s=data["summary"]
        r=next(p for p in audits if p["file"]==file)
        require(s["candidate"]=="Terra" and s["reference"]=="Luna" and s["step"]==s["incumbent"]==step and
                s["simulations"]==budget and not s["defense"] and s["pairs"]==pairs and
                s["fresh"]==(key=="fresh"),"直接对局的条件不一致")
        for a,b in zip(data["games"][::2],data["games"][1::2],strict=True):
            require(a["actions"][:4]==b["actions"][:4],"换色开局不同")
            openings.add(tuple(a["actions"][:4]))
            pairpoints.append(sum(1 if margin(g)>0 else 0 if margin(g)<0 else .5 for g in (a,b)))
        answers.append(dict(s,**{k:r[k] for k in ("file","student","opponent","loss12","meanMargin",
                                                 "lateLead","converted","behind","reversed","decisions")}))
    require(len(openings)==2*pairs,"存在重复开局")
    return dict(matches=answers,points=pairpoints)

def compare(label="M5-01",budget=32,pairs=20,preview=False):
    root=destination(label)
    cases=bank(label)
    signature=checksum(cases)
    with ExitStack() as stack:
        stores=[stack.enter_context(Store(t+"-"+label)) for t in ("Luna","Terra")]
        spec=stores[0].config["m5"]
        parent=stack.enter_context(Store(spec["parent"]))
        def common(s):
            opt=json.loads(encode(s.config))
            opt.pop("tier")
            for key in ("comparison","initial"):
                opt["m5"].pop(key)
            return opt
        require(common(stores[0])==common(stores[1]),"两组训练条件不一致")
        origin=spec["sourceStep"]
        weights=digest(parent,origin)
        require(weights==stores[0].config["practice"]["files"][f"Luna-step{origin}.pt"],"原冠军快照已更改")
        old=[tuple(r) for r in parent.db.execute("SELECT id,record,samples FROM games WHERE id<? ORDER BY id DESC LIMIT ?",
                                                 (spec["sourceGames"],spec["historyGames"]))][::-1]
        require(digest_history(old)==spec["history"],"原经验池不匹配")
        info=[branch(store,parent) for store in stores]
        require(info[0]["plan"]==info[1]["plan"] and info[0]["updates"]==info[1]["updates"],"对局配置不同")
        step=info[0]["updates"]
        warm=spec["warm"]
        limit=min(r["seconds"] for r in info)
        time_steps=[max(m["step"] for m in r["snapshots"] if m["seconds"]<=limit) for r in info]
        stages=dict(initial=[0,0],warm=[warm,warm],time=time_steps,final=[step,step])
        summary=dict(label=label,parent=spec["parent"],origin=origin,sha256=weights,models=info,limit=limit,
                     budget=budget,stages=stages,bank=signature,questions=len(cases),
                     historyGames=len(old),historyDecisions=sum(sample_count(json.loads(r[1])) for r in old),
                     opponents=spec["opponents"],distill=spec["distill"],scores={},duel=None)
        command=source(parent.config)
        suffix=f"-{budget}" if budget!=16 else ""
        original=read_restart(parent.path/f"comeback-{origin}{suffix}.json",command,origin,budget)
        starts=original["selected"]
        require(len(starts)==36,"续弈题数量不符")
        answers={}
        rows={}
        for index,tier in enumerate(("Luna","Terra")):
            for k in sorted({steps[index] for steps in stages.values()}):
                key=tier+str(k)
                raw=root/f"restart-{tier}-{k}-{budget}.json"
                if preview and (not (root/f"exam-{tier}-{k}-{budget}.json").exists() or
                                not raw.exists() and key!="Luna0"):
                    continue
                stats,a=exam_at(root,tier,k,budget,cases,signature)
                r=original if key=="Luna0" else read_restart(raw,command,k,budget)
                require(r["selected"]==starts,"同题评测起点不一致")
                answers[key]=a
                rows[key]=[dict(actions=g["actions"],margin=margin(g)) for g in r["games"]]
                summary["scores"][key]=dict(exam=stats,restart=r["summary"])
                print(key,stats["unsafe"],r["summary"]["wins"],stats["optimal"],flush=True)
        lines=[ [a["actions"] for a in tests] for tests in answers.values()]
        view=json.loads(subprocess.check_output(["node",str(HERE/"positions.js")],
            input=encode(dict(questions=cases,solutions=lines,starts=starts)).encode()))
        if not preview:
            summary["duel"]=head_to_head(root,step,budget,pairs)
        speed=root/f"speed-{step}.json"
        if speed.exists():
            data=read(speed)
            require(data["weights"]==[r["weights"][step] for r in info],"吞吐测试权重不同")
            summary["speed"]=data
        items=[]
        for i,q in enumerate(cases):
            item=dict(actions=q["actions"],kind=q["kind"],color=q["color"],**view["rows"][i])
            if "options" in q:
                item.update(best=q["best"],worst=q["worst"],
                            optimal=next(o["line"] for o in q["options"] if o["margin"]==q["best"]))
            items.append(item)
        for g,b in zip(starts,view["origins"],strict=True):
            g["board"]=b
        detail=dict(items=items,answers=answers,starts=starts,rows=rows,
                    points=view["points"],neighbors=view["neighbors"],actions=view["actions"])
        if preview:
            print("已校验当前结果，未发布报告")
            return
        audit=dict(source=weights,history=spec["history"],plan=info[0]["plan"],bank=signature,answers=checksum(answers),
                   positions=len(items),tests=len(answers),verifiedAnswers=len(items)*len(answers),
                   restarts=len(starts)*len(rows),duels=4*pairs,training=sum(x["games"] for x in info),
                   decisions=sum(x["decisions"] for x in info),prefixes=checksum(starts),
                   result=checksum(summary),replay=checksum(detail))
        print(audit,flush=True)
        template=(HERE/"comparison.html").read_text(encoding="utf8")
        js=encode(dict(data=summary,detail=detail)).replace("<",r"\u003c")
        page=template.replace("/*REPORT_DATA*/null",js)
        require(page!=template,"模板缺少数据入口")
        for f,x in [("summary.json",summary),("audit.json",audit)]:
            atomic_write(root/f,encode(x).encode())
        atomic_write(root/"report.html",page.encode())
        from .report import report
        for store in stores:
            report(store)
        print(root/"report.html")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--label",default="M5-01")
    p.add_argument("--budget",type=int,default=32,choices=[16,32])
    p.add_argument("--pairs",type=int,default=20)
    p.add_argument("--preview",action="store_true")
    compare(**vars(p.parse_args()))

