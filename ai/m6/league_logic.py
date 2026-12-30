"""Pure schedule, scoring, relative ratings and qualification criteria."""
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import json
import math
import sqlite3
import subprocess

from ..m3.store import BASE,directory,encode
from . import registry

HERE=Path(__file__).resolve().parent
NAMES=registry.NAMES
MIN_PAIRS=20
MIN_SIMULATIONS=16
PASS_WINS=.90
PASS_LOSSES=.05
MIN_SCORE=.55
DEFAULT_TURNS=300
FORMAT="chiqi/m6-league/1"
REPLY_HASH="84b2fbe295d0999dd6a716f8ceb33ea11f83dd0b36c9e65150177376754686e8"


def key(data):
    return sha256(json.dumps(data,separators=(",",":"),sort_keys=True,allow_nan=False).encode()).hexdigest()


def signature():
    names=("engine/board.js","engine/game.js","engine/training.js","ai/environment.js","ai/symmetry.js",
           "ai/audit.js","ai/games.js","ai/agents.js","ai/model-tiers.json","ai/m3/model.py","ai/m3/search.js",
           "ai/m3/endgame.js","ai/m4/practice.js","ai/m4/search.js","ai/m4/tactics.js",
           "ai/m6/league_logic.py","ai/m6/league_runtime.py","ai/m6/league_worker.js",
           "ai/m6/league_check.js")
    return key({n:sha256((BASE/n).read_text(encoding="utf8").encode()).hexdigest() for n in names})


def js(op,data):
    return json.loads(subprocess.check_output(["node",str(HERE/"league_check.js"),op],input=encode(data).encode()))


def training_prefixes(label):
    # Only the first four decisions are read. No outcome, targets or weights.
    root=directory(label)
    paths=[directory(name)/"run.sqlite" for name in ("Luna-M4-05","Luna-M5-01",
           "Terra-M5-01","Terra-M5-02","Terra-M5-03")]
    paths.append(root/"academy.sqlite")
    blocked=set()
    starts=root/"assets"/"starts.json"
    if starts.exists():
        for item in json.loads(starts.read_bytes()):
            prefix=item["actions"][:4]
            if len(prefix)==4 and all(type(n) is int and 0<=n<121 for n in prefix):
                blocked.add(tuple(prefix))
    for p in paths:
        if not p.is_file():
            continue
        uri=p.resolve().as_uri()+"?mode=ro"
        db=sqlite3.connect(uri,uri=True,timeout=5)
        try:
            if not any(r[1]=="record" for r in db.execute("PRAGMA table_info(games)")):
                continue
            for row in db.execute("select json_extract(record,'$.actions[0]'),json_extract(record,'$.actions[1]'),"
                                  "json_extract(record,'$.actions[2]'),json_extract(record,'$.actions[3]') from games"):
                if all(type(n) is int and 0<=n<121 for n in row):
                    blocked.add(tuple(row))
        finally:
            db.close()
    return sorted(map(list,blocked))


def make_groups(plan,blocked):
    # Both tiers in a match use the same tie-break stream for both colors.
    # Candidate-specific seeds avoid re-selecting against a single static deck.
    if plan["mode"]=="challenge":
        seeds=[int(key(["challenge",plan["models"][a]["sha256"],plan["models"][b]["sha256"],
                        plan["seed"],j])[:8],16) for a,b in plan["fixtures"] for j in range(2)]
    else:
        seeds=[int(key(["round",plan["seed"],0])[:8],16)]
    return js("openings",dict(seeds=seeds,pairs=plan["pairs"],excluded=blocked))


def plan_for(label,name,settings,workers,device,blocked):
    mode=settings["mode"]
    models={}
    skipped={}
    fixtures=[]
    if mode=="round":
        models=registry.frozen(registry.load_roster(label,settings["kind"]))
        fixtures=[list(p) for p in combinations(NAMES,2)]
    else:
        new=registry.frozen(registry.load_roster(label,"candidates"))
        old=registry.frozen(registry.load_roster(label,"champions"))
        for tier in NAMES:
            if settings["tier"] not in (tier,"all"):
                continue
            if new[tier]["step"]<=old[tier]["step"] or new[tier]["sha256"]==old[tier]["sha256"]:
                skipped[tier]="没有更新的候选权重"
                continue
            models[tier]=new[tier]
            models[tier+"-old"]=old[tier]
            fixtures.append([tier,tier+"-old"])
    plan=dict(format=FORMAT,label=label,name=name,**settings,workers=workers,device=device,
              models=models,skipped=skipped,fixtures=fixtures,code=signature(),prefixHash=key(blocked),
              replyHash=REPLY_HASH if mode=="challenge" and fixtures else None)
    plan.update(make_groups(plan,blocked))
    return plan


def schedule(plan):
    rows=[]
    challenge=plan["mode"]=="challenge"
    for g,deck in enumerate(plan["groups"]):
        for p,slot in enumerate(deck["positions"]):
            for f,(a,b) in enumerate(plan["fixtures"]):
                if challenge and f!=g//2:
                    continue
                for left,right in ((a,b),(b,a)):
                    rows.append(dict(id=len(rows),black=left,white=right,fixture=f,
                                     group=g%2,pair=p,seed=deck["seed"],stream=slot["index"],
                                     actions=slot["actions"].copy(),summary=None))
    return rows


def batches(plan,rows):
    # Keep candidates of one challenge together, and never split a color pair.
    if plan["mode"]=="challenge":
        buckets=[[r for r in rows if r["fixture"]==i] for i in range(len(plan["fixtures"]))]
    else:
        buckets=[rows]
    n=plan["batch"]
    for group in buckets:
        for i in range(0,len(group),n):
            yield group[i:i+n]


def validate_plan(plan,blocked):
    reply=REPLY_HASH if plan["mode"]=="challenge" and plan["fixtures"] else None
    if (plan["format"]!=FORMAT or plan["code"]!=signature() or plan["prefixHash"]!=key(blocked)
            or plan["replyHash"]!=reply
            or make_groups(plan,blocked)!=dict(groups=plan["groups"],excluded=plan["excluded"])):
        raise ValueError("竞技程序、开局或排除清单已变更")
    if plan["mode"]=="round":
        expected=[list(p) for p in combinations(NAMES,2)]
    else:
        expected=[[n,n+"-old"] for n in NAMES if n in plan["models"]]
    if plan["fixtures"]!=expected or set(plan["models"])!={k for f in expected for k in f}:
        raise ValueError("配对清单不一致")
    for k,entry in plan["models"].items():
        registry.snapshot(plan["label"],k.removesuffix("-old"),entry)


def audit(plan,rows,complete=False):
    expected=schedule(plan)
    for g,s in zip(rows,expected,strict=True):
        if (any(g[k]!=v for k,v in s.items() if k not in ("actions","summary"))
                or g["actions"][:4]!=s["actions"] or (complete and not g["summary"])
                or any(type(a) is not int for a in g["actions"])):
            raise ValueError("对局次序、换色、起点或进度错误")
    return js("audit",dict(rows=rows,maxTurns=plan["maxTurns"]))


def stats(rows,tier):
    games=[g for g in rows if g["summary"] and tier in (g["black"],g["white"])]
    wins=draws=black_wins=white_wins=black=ordinary=late=margin=0
    loss=avoidable=first=white120=white180=0
    endings={name:dict(games=0,wins=0,draws=0,losses=0) for name in ("passes","limit")}
    for g in games:
        z=g["summary"]
        c=1 if g["black"]==tier else 2
        won=z["winner"]==c
        wins+=won
        draws+=not z["winner"]
        black+=c==1
        black_wins+=won and c==1
        white_wins+=won and c==2
        margin+=(z["blackScore"]-z["whiteScore"])*(1 if c==1 else -1)
        ordinary+=z["reason"]=="passes"
        ending=endings[z["reason"]]
        ending["games"]+=1
        ending["wins" if won else "draws" if not z["winner"] else "losses"]+=1
        if "audit" in g:
            details=g["audit"]
            loss+=details["loss"][c]>0
            avoidable+=details["avoidable"][c]
            first+=details["passes"][c]
            if c==2:
                white120+=details["white120"]
                white180+=details["white180"]
                late+=1
    n=len(games)
    return dict(games=n,wins=wins,draws=draws,losses=n-wins-draws,black=black,white=n-black,
                blackWins=black_wins,whiteWins=white_wins,score=(wins+.5*draws)/n if n else None,
                mean=margin/n if n else None,passes=ordinary,limits=n-ordinary,endings=endings,
                first=first,avoidable=avoidable,loss12=loss,
                white120=white120/late if late else None,white180=white180/late if late else None)


def ratings(plan,rows):
    # Least-squares Elo differences on a complete graph, with one pseudo-draw
    # per pairing to keep the log odds finite for sweeps. No historical prior.
    values={k:1500. for k in plan["models"]}
    matrix=[]
    for i,(a,b) in enumerate(plan["fixtures"]):
        games=[r for r in rows if r["fixture"]==i]
        result=stats(games,a)
        if result["games"]!=2*plan["pairs"]:
            raise ValueError("对局不完整，无法评级")
        s=result["wins"]+.5*result["draws"]
        diff=400*math.log10((s+.5)/(result["games"]-s+.5))
        values[a]+=diff/len(values)
        values[b]-=diff/len(values)
        matrix.append(dict(left=a,right=b,**result))
    ranked=[dict(tier=k,elo=round(v,1),**stats(rows,k)) for k,v in values.items()]
    ranked.sort(key=lambda item:-item["elo"])
    return ranked,matrix


def gate(plan,keyname,groups,probe):
    incumbent=plan["models"][keyname+"-old"]
    challenger=plan["models"][keyname]
    reasons=[]
    if incumbent["sha256"]==challenger["sha256"] or challenger["step"]<=incumbent["step"]:
        reasons.append("候选权重未更新")
    if plan["pairs"]<MIN_PAIRS or len(groups)!=2 or any(r["games"]!=2*plan["pairs"] or
        r["black"]!=plan["pairs"] or r["white"]!=plan["pairs"] for r in groups):
        reasons.append("每组至少需要 20 对完整换色开局")
    if plan["simulations"]<MIN_SIMULATIONS:
        reasons.append("每次决策搜索少于 16 次")
    if plan["maxTurns"]!=DEFAULT_TURNS:
        reasons.append("只有标准 300 手上限可晋级")
    for i,r in enumerate(groups,1):
        counts=[r.get(k) for k in ("wins","draws","losses","passes","limits")]
        if (not r["games"] or any(type(k) is not int or k<0 for k in counts)
                or sum(counts[:3])!=r["games"] or sum(counts[3:])!=r["games"]
                or r["score"]!=(r["wins"]+.5*r["draws"])/r["games"]):
            reasons.append(f"第 {i} 组胜负或终局记录不完整")
        elif r["score"]<MIN_SCORE:
            reasons.append(f"第 {i} 组得分率不足 55%")
    if (probe.get("winReplies")!=979 or probe.get("loseReplies")!=241 or
            any(type(probe.get(k)) is not int or not 0<=probe[k]<=n for k,n in
                (("winTaken",979),("loseTaken",241)))):
        reasons.append("跟停诊断样本不足")
    else:
        if probe["winTaken"]/probe["winReplies"]<PASS_WINS:
            reasons.append("胜题跟停首选率低于 90%")
        if probe["loseTaken"]/probe["loseReplies"]>PASS_LOSSES:
            reasons.append("负题误停首选率超过 5%")
    return reasons


def scorecard(plan,games,probes):
    if plan["mode"]=="round":
        ranked,matrix=ratings(plan,games)
        return dict(rankings=ranked,matchups=matrix)
    challenge={}
    for f,(name,_) in enumerate(plan["fixtures"]):
        rows=[g for g in games if g["fixture"]==f]
        groups=[stats([r for r in rows if r["group"]==group],name) for group in range(2)]
        reasons=gate(plan,name,groups,probes[name])
        challenge[name]=dict(**stats(rows,name),groups=groups,probe=probes[name],
                             passed=not reasons,reasons=reasons)
    return dict(challenges=challenge)
