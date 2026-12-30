"""Offline training record and an independent replay of the committed games."""
import hashlib
import json
from pathlib import Path
import subprocess

from .store import atomic_write, encode

FOLDER = Path(__file__).parent


def verify(store):
    import numpy as np
    from .learner import unpack
    if store.status()["status"] == "running":
        raise ValueError("请先暂停训练或等待任务完成，再校验整批数据")
    if store.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("训练数据库校验失败")
    progress, active, _ = store.load()
    cfg = store.config
    mix = dict(cfg["practice"],actors=cfg["actors"],cycle=cfg.get("closing",{}).get("cycle",4)) if cfg.get("practice") else None
    if mix:
        for file,digest in mix["files"].items():
            if hashlib.sha256((store.path/file).read_bytes()).hexdigest()!=digest:
                raise RuntimeError("历史模型或专项样本已改变 "+file)
    spec=cfg.get("starts")
    if spec:
        from ..m4.starts import catalog,new_game,summary
        starts=catalog(store)
        if len(starts)!=spec["count"]:
            raise RuntimeError("劣势起点数量不一致")
        measured={}
        first=cfg["recovery"]["first"]
        for start in starts:
            source_id=start["source"]
            if (not first<=source_id<mix["start"] or not 100<=start["turn"]<180 or
                    ((source_id-first)//8)%6==0):
                raise RuntimeError("劣势起点越界")
            source_row=store.db.execute("SELECT record FROM games WHERE id=?",(source_id,)).fetchone()
            if not source_row or json.loads(source_row[0])["actions"][:start["offset"]]!=start["actions"]:
                raise RuntimeError("劣势起点与原局不一致")
    lines = []
    for i, r in enumerate(store.db.execute("SELECT * FROM games ORDER BY id")):
        g = json.loads(r["record"])
        sims=cfg["simulations"]
        offset=g.get("start",{}).get("offset",0)
        n=len(g["actions"])-offset
        if spec and i>=mix["start"]:
            expected=new_game(cfg,starts,i)
            if expected.get("start")!=g.get("start") or g["actions"][:offset]!=expected["actions"]:
                raise RuntimeError(f"第 {i+1} 局续弈起点错误")
            summary(measured.setdefault(r["step"],{}),g)
            trace=g["trace"]
            if not (trace["roots"]==n>0 and 0<=trace["short"]<=trace["full"]<=n*sims
                    and 0<=trace["deeper"]<=min(n,trace["full"]-trace["short"])
                    and 0<=trace["shortPeak"]<=trace["peak"]<=sims):
                raise RuntimeError(f"第 {i+1} 局搜索深度记录错误")
        elif offset or "start" in g:
            raise RuntimeError("非续弈局出现历史前缀")
        elif spec:
            sims=spec["previousSimulations"]
        x, counts, mask, players = unpack(r["samples"], n)
        if (i != g["id"] or r["id"] != i or not np.isfinite(x).all() or
                not np.all(counts.sum(1) == sims) or
                np.any((counts > 0) & (mask == 0)) or
                not np.all(counts[np.arange(n),g["actions"][offset:]])):
            raise RuntimeError(f"第 {i+1} 局训练记录错误")
        h = hashlib.sha256()
        for j in range(n):
            h.update(players[j:j+1])
            if g.get("trace") or j%32 == 0:
                h.update(x[j])
                h.update(mask[j])
        lines.append(encode(dict(g, sampleHash=h.hexdigest())))
    if spec:
        expected_turns=sum(w["depth"]["roots"] for w in measured.values())
        expected_games=sum(w.get("restarts",{}).get("games",0) for w in measured.values())
        expected_skipped=sum(w.get("restarts",{}).get("offset",0) for w in measured.values())
        previous=mix["step"]
        for item in store.db.execute("SELECT body FROM metrics WHERE step>? ORDER BY step",(previous,)):
            metric=json.loads(item[0])
            wave=measured.pop(previous,{})
            if any(metric.get(k)!=wave.get(k) for k in ("depth","restarts")):
                raise RuntimeError("搜索深度或劣势记录与已完成批次不符")
            previous=metric["step"]
        if measured and not progress["pending"]:
            raise RuntimeError("缺少搜索深度记录")
    result = json.loads(subprocess.check_output(
        ["node", str(FOLDER/"check.js"), str(cfg["maxTurns"]),str(cfg.get("m4",{}).get("parentGames","Infinity")),encode(mix)],
        input="\n".join(lines).encode()))
    if result["games"] != progress.get("done", 0) or result["decisions"] != progress.get("decisions", 0):
        raise RuntimeError("训练总数不一致")
    if spec and (result["seeded"]!=expected_games or result["prefixDecisions"]!=expected_skipped
            or result["newExamined"]!=expected_turns or result["decisions"]-mix["startDecisions"]!=expected_turns):
        raise RuntimeError("劣势起点或样本数量不一致")
    result.update(updates=progress.get("updates",0), uncommittedGames=len(active))
    if mix and sum(row["games"] for row in result["partners"].values())!=progress["done"]-mix["start"]:
        raise RuntimeError("历史对局总数不一致")
    result["arenas"] = json.loads(subprocess.check_output([
        "node",str(FOLDER/"check.js"),"arena",str(store.path),str(cfg["maxTurns"])]))
    result["arenaGames"] = sum(a["games"] for a in result["arenas"] if not a["duel"])
    result["duelGames"] = sum(a["games"] for a in result["arenas"] if a["duel"])
    if cfg.get("recovery"):
        from ..m4.comeback import source
        command=source(cfg)
        result["restarts"]=[]
        for path in sorted(store.path.glob("comeback-*.json")):
            data=json.loads(path.read_bytes())
            _,step,*budget=path.stem.split("-")
            step=int(step)
            simulations=int(budget[0]) if budget else 16
            check=dict(step=step,simulations=simulations)
            if step!=int(command[3]) or simulations!=16:
                check["games"]=data["games"]
            verified=json.loads(subprocess.check_output(command,input=encode(check).encode()))
            if data!=verified:
                raise RuntimeError("劣势续弈校验失败 "+path.name)
            result["restarts"].append(data["summary"])
    atomic_write(store.path/"audit.json", encode(result).encode())
    print("已复核自我对局、训练标签与换色赛，抽检输入和掩码。", {k:v for k,v in result.items() if k!="arenas"})


def report(store):
    with store.db:
        store.db.execute("BEGIN")
        status = store.status()
        metrics = [json.loads(r[0]) for r in store.db.execute("SELECT body FROM metrics ORDER BY step")]
        records = []
        starts, played = {0: 1}, {}
        for m in metrics:
            starts[m["step"]] = m["round"]+1
        for r in store.db.execute("SELECT step,record FROM games ORDER BY id DESC"):
            row = json.loads(r["record"])
            round_id = starts[r["step"]]
            counts = played.setdefault(round_id,[0]*5)
            for a in row["actions"][row.get("start",{}).get("offset",0):]:
                counts[0 if a<121 else 1 if a<745 else 2 if a<1279 else 3 if a==1279 else 4]+=1
            if len(records) < 2000:
                records.append(dict(id=row["id"],summary=row["summary"],actions=row["actions"],wave=round_id,
                                    teacher=row.get("teacher"),student=row.get("student"),start=row.get("start")))
        for m in metrics:
            m["counts"] = played[m["round"]]
    audit = store.path/"audit.json"
    reviewed = {r["file"]:r for r in json.loads(audit.read_bytes()).get("arenas",[])} if audit.exists() else {}
    results = []
    for path in store.path.glob("arena-*.json"):
        entry = json.loads(path.read_bytes())
        if path.name in reviewed and path.stat().st_mtime_ns <= audit.stat().st_mtime_ns:
            review = reviewed[path.name]
            entry["summary"]["missed"] = review["missedLosses"]+review["missedDraws"]
            for k in ("ended","taken","turnedDown","losingPasses","forcedLosses","student","gamesWithBigLoss"):
                if k in review:
                    entry["summary"][k] = review[k]
        results.append(entry)
    results.sort(key=lambda r: tuple(r["summary"].get(k,"raw") for k in
                 ("step","mode","simulations","opponent","pairs")))
    arenas = [r["summary"] for r in results]
    info = dict(status=status,metrics=metrics,arenas=arenas)
    if store.config.get("m4"):
        from ..m4.league import champion
        info["champion"] = champion(store)
        duels = []
        for path in store.path.glob("duel-*.json"):
            entry = json.loads(path.read_bytes())
            if path.name in reviewed and path.stat().st_mtime_ns <= audit.stat().st_mtime_ns:
                for key in ("student","opponent","gamesWithBigLoss","turns","passGames","repeatPass",
                            "lateLead","converted","earlyWins","meanMargin","taken","turnedDown","losingPasses",
                            "phases","forcedEndings","loss12","behind","reversed","behind180","reversed180"):
                    if key in reviewed[path.name]:
                        entry["summary"][key]=reviewed[path.name][key]
            duels.append(entry)
        duels.sort(key=lambda entry: (entry["summary"]["step"],entry["summary"].get("fresh",False),
                                      entry["summary"].get("defense",False)))
        info["duels"] = [d["summary"] for d in duels]
        results.extend(duels)
        if store.config.get("recovery"):
            restarts=sorted((json.loads(p.read_bytes()) for p in store.path.glob("comeback-*.json")),
                            key=lambda r:(r["summary"]["simulations"],r["summary"]["step"]))
            info["restarts"]=[r["summary"] for r in restarts]
            info["comparisons"]=[]
            for i,new in enumerate(restarts):
                if new["summary"]["step"]<=store.config["practice"]["step"]:
                    continue
                for j,base in enumerate(restarts):
                    if (base["summary"]["step"]!=store.config["practice"]["step"] or
                            base["summary"]["simulations"]!=new["summary"]["simulations"]):
                        continue
                    if base["selected"]!=new["selected"]:
                        raise RuntimeError("续弈比较必须使用完全相同的局面和执色")
                    gained,lost=[],[]
                    for k,(x,y) in enumerate(zip(base["games"],new["games"],strict=True)):
                        old_win=x["color"]==x["summary"]["winner"]
                        new_win=y["color"]==y["summary"]["winner"]
                        if old_win!=new_win:
                            (gained if new_win else lost).append(k)
                    info["comparisons"].append(dict(before=j,after=i,gained=gained,lost=lost))
            for r in restarts:
                for g,p in zip(r["games"],r["selected"],strict=True):
                    g.update(sourceId=p["sourceId"],sourceFile=p["file"],startMargin=p["startMargin"])
            results.extend(restarts)
        if store.config.get("practice"):
            for file,key in (("practice-baseline.json","baseline"),("positions.json","positions")):
                path=store.path/file
                if not path.exists():
                    continue
                entries=json.loads(path.read_bytes())
                info[key]=entries if key=="baseline" else [
                    {k:v for k,v in r.items() if k!="answers"} for r in entries["tests"]]
        if (store.path/"exam.json").exists():
            tests = json.loads((store.path/"exam.json").read_bytes())["tests"]
            info["exam"] = [{k:v for k,v in t.items() if k!="actions"} for t in tests]
    atomic_write(store.path/"summary.json", encode(info).encode())
    payload = encode(dict(info,records=records,matches=[r["games"] for r in results])).replace("<",r"\u003c")
    page = (FOLDER/"report.html").read_text(encoding="utf8").replace("/*PAYLOAD*/",payload)
    atomic_write(store.path/"report.html", page.encode())
    print("离线报告　"+str(store.path/"report.html"))
