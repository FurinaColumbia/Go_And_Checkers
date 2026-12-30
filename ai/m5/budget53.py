"""Double search on identical positions for a scale vs. search diagnostic."""
import json
import subprocess
from .eval53 import ROOT,HERE,FINAL,PREV,keyinfo,select,read,sha,summarize_extra,summarize,turns,player
from .review import check_answers
from ..m3.store import Store,atomic_write,encode
from ..m3.pool import Pool
from ..m4.league import digest


def inspect_budget(cases,answers):
    lines=[dict(prefix=q["actions"],lines=[a["actions"]]) for q,a in zip(cases,answers,strict=True)
           if q["kind"]=="threat"]
    proofs=json.loads(subprocess.check_output(["node",str(HERE/"threat_review.js")],input=encode(lines).encode()))
    return dict(instant=sum(bool(x and x["immediate"]) for x, in proofs),
                delayed=sum(bool(x and not x["immediate"]) for x, in proofs))


def validate(data,a,b,c,earlier):
    if (data["budget"]!=64 or data["weights"]!=earlier["weights"] or data["base"]!=sha(a)
            or data["extra"]!=sha(b) or data["urgent"]!=sha(c)):
        raise RuntimeError("搜索对照条件不一致")
    first=check_answers(FINAL,data["answers"],a)
    second=check_answers(FINAL,data["extended"],b,True)
    check_answers(FINAL,data["emergency"],c,True)
    total=data["answers"]+data["extended"]
    root=inspect_budget(a+b,total)
    more=inspect_budget(c,data["emergency"])
    # Identify the most costly regression from the previous release, not
    # the example on which a larger search happens to do best.
    prev=read(PREV/"test-1776.json")
    old=prev["answers"]+prev["extended"]
    final32=read(ROOT/f"test-{FINAL}.json")
    orig=final32["answers"]+final32["extended"]
    index=max((i for i,q in enumerate(a+b) if q["kind"]=="exact"),
              key=lambda i:old[i]["guarantee"]-orig[i]["guarantee"])
    return dict(**root,urgent=more["instant"],urgentDelayed=more["delayed"],optimal=first["optimal"]+second["optimal"],
        lostPoints=first["pointsLost"]+second["pointsLost"],secured=first["secured"]+second["secured"],
        passErrors=first["lost"],correct=first["won"],case=index,example=total[index],white298=first["white298"])


def measure(key,a,b,c):
    name,step=keyinfo(key)
    with Store(name) as s,Pool(4) as pool:
        weights=digest(s,step)
        net=player(s,step,"cuda")
        def evaluate(test):
            return turns(s,step,net,pool,test,64)
        first,second,more=(evaluate(q) for q in (a,b,c))
        summarize(a,first)
        summarize_extra(b,second)
        data=dict(weights=weights,base=sha(a),extra=sha(b),urgent=sha(c),budget=64,
                  answers=first,extended=second,emergency=more)
        ref=ROOT if key==FINAL else PREV
        data["summary"]=validate(data,a,b,c,read(ref/f"test-{key}.json"))
        out="budget64.json" if key==FINAL else f"budget64-{key}.json"
        atomic_write(ROOT/out,encode(data).encode())
        print(key,data["summary"],flush=True)


if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("keys",nargs="*",default=[FINAL])
    args=ap.parse_args()
    a,b=select()
    c=read(ROOT/"bank53.json")["emergency"]
    for key in args.keys:
        measure(key,a,b,c)
