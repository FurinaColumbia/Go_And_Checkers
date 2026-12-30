"""Single-job audit and status, with a link to the matched comparison."""
import hashlib
import html
import json
from pathlib import Path
import subprocess
from ..m3.store import atomic_write,encode


def report(store):
    with store.db:
        store.db.execute("BEGIN")
        status=store.status()
        metrics=[json.loads(r[0]) for r in store.db.execute("SELECT body FROM metrics ORDER BY step")]
    cfg=store.config
    parent=cfg["m5"]["parent"]
    study=cfg.get("lessons")
    intro=(f'从 {html.escape(study["parent"])} 第 {study["step"]} 步继续，保留优化器、平均权重和经验池。'
           f'冻结 {html.escape(study["control"])} 作对照。' if study else
           f'从 {html.escape(parent)} 的第 {cfg["m5"]["sourceStep"]:,} 步在任权重起步，使用相同历史数据和蒸馏目标。')
    extra="<th>残局最优</th><th>保住胜局</th><th>危险反例</th>" if study else ""
    if cfg.get("focus53"):
        extra+="<th>急救失误</th><th>白方棋谱一致</th><th>反超棋谱一致</th>"
    status_name={"complete":"已完成","running":"训练中","paused":"已暂停","interrupted":"可恢复","ready":"待训练"}
    rows=[]
    for m in metrics:
        step=m["step"]
        file=f'{cfg["tier"]}-step{step}.pt'
        stage="同数据蒸馏" if m["phase"]=="distill" else f'强化学习 {m["round"]}'
        if m["phase"]=="study":
            stage="急救与追分专项" if cfg.get("focus53") else "残局与保气专项"
        scores=(f'<td>{m["solvedOptimal"]}/{m["solvedCases"]}</td>'
                f'<td>{m["solvedWon"]}/{m["solvedCritical"]}</td>'
                f'<td>{m["pairedErrors"]}/{m["pairedCases"]}</td>' if study else "")
        if cfg.get("focus53"):
            scores+=(f'<td>{m["instantErrors"]}/{m["instantCases"]}</td>'
                     f'<td>{m["whiteTrajectoryAgreement"]}/{m["whiteTrajectoryCases"]}</td>'
                     f'<td>{m["rallyAgreement"]}/{m["rallyCases"]}</td>')
        rows.append(f'<tr><td>{stage}</td><td><a href="{file}">{step}</a></td><td>{m["games"]}</td>'
                    f'<td>{m["policy"]:.4f}</td><td>{m["outcome"]:.4f}</td><td>{m["trapBad"]}/{m["trapCases"]}</td>'
                    f'<td>{m["counterTop"]}/{m["counterCases"]}</td><td>{m["whiteMidTop"]}/{m["whiteMidCases"]}</td>'
                    f'<td>{m["winTaken"]}/{m["winReplies"]}</td><td>{m["loseTaken"]}/{m["loseReplies"]}</td>{scores}</tr>')
    name=html.escape(store.name)
    comparison=store.path.parent/cfg["m5"]["label"]/"report.html"
    link=f'<a href="../{comparison.parent.name}/report.html">查看 Terra 与 Luna 同题实测 →</a>' if comparison.exists() else ""
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{name} · 训练记录</title><style>body{{max-width:1040px;margin:auto;padding:24px;background:#f4f5ef;color:#193c37;font:16px/1.7 'Microsoft YaHei',sans-serif}}
    header,section{{padding:24px;background:white;border-radius:16px;margin:18px 0;overflow:auto}}header{{background:#143c34;color:white}}
    table{{width:100%;border-collapse:collapse;white-space:nowrap}}td,th{{text-align:right;padding:10px;border-bottom:1px solid #dce3de;font-size:14px}}
    td:first-child,th:first-child{{text-align:left}}a{{color:#0c745d}}h1{{margin:6px 0}}</style>
    <header>吃棋 / M5 · {status_name[status["status"]]}<h1>{name}</h1>
    {status.get('parameters',0):,} 参数　·　{status.get("updates",0):,} 步更新　·　{status.get("done",0)} / {cfg["games"]} 局　·　{status.get("decisions",0):,} 个新决策</header>
    <section>{link}<h2>独立训练记录</h2>{intro}每步训练搜索 {cfg["simulations"]} 次。点击步数下载推理权重。
    <table><thead><tr><th>阶段</th><th>步数</th><th>新增局数</th><th>策略损失</th><th>价值误差</th><th>危险首选</th><th>追分命中</th><th>执白命中</th><th>跟停胜</th><th>误停</th>{extra}</tr></thead><tbody>{''.join(rows)}</tbody></table>
    <p>专项列只看网络首选。残局最优按精确分差判定，危险反例统计首选落入已证实陷阱的次数。实战与带搜索的同题评测另列。</p>
    <a href="summary.json">训练明细</a>　·　<a href="{cfg['tier']}.pt">最新完整批次权重</a></section></html>"""
    atomic_write(store.path/"summary.json",encode(dict(status=status,metrics=metrics)).encode())
    atomic_write(store.path/"report.html",page.encode())
    print("离线记录",store.path/"report.html")



def verify(store):
    import io
    import numpy as np
    from ..m3.train import torch
    from ..m3.learner import unpack
    from ..m4.starts import catalog,new_game,sample_count,summary
    from .setup import digest_history
    if store.status()["status"]=="running":
        raise ValueError("请先暂停训练或等整批完成")
    if store.db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
        raise RuntimeError("M5 数据库损坏")
    cfg=store.config
    spec=cfg["m5"]
    state,live,blob=store.load()
    if not blob:
        raise ValueError("尚无训练检查点")
    starts=catalog(store)
    if cfg.get("lessons"):
        from .study import Lessons
        from ..m4.practice import read_asset
        from ..m4.league import digest
        from ..m3.store import Store
        Lessons(read_asset(store,"lessons.npz"))
        if cfg.get("focus53"):
            from .focus import Focus
            Focus(read_asset(store,"focus.npz"))
        spec2=cfg["lessons"]
        with Store(spec2["parent"]) as par,Store(spec2["control"]) as luna:
            if digest(par,spec2["step"])!=spec2["parentWeight"] or digest(luna,spec2.get("controlStep",spec2["step"]))!=spec2["controlWeight"]:
                raise RuntimeError("对照权重变化")
            if digest(store,spec2["step"])!=spec2["parentWeight"]:
                raise RuntimeError("续训起点发生变化")
    check_files=dict(cfg["practice"]["files"])
    check_files[cfg["tier"]+"-step0.pt"]=spec["initial"]
    for file,expected in check_files.items():
        if hashlib.sha256((store.path/file).read_bytes()).hexdigest()!=expected:
            raise RuntimeError("文件校验失败 "+file)
    if digest_history(store.db.execute("SELECT * FROM history ORDER BY id"))!=spec["history"]:
        raise RuntimeError("历史经验被修改")
    lines=[]
    waves={}
    for i,r in enumerate(store.db.execute("SELECT * FROM games ORDER BY id")):
        g=json.loads(r["record"])
        n=sample_count(g)
        first=new_game(cfg,starts,i)
        if (r["id"]!=i or g["id"]!=i or n<=0 or first.get("start")!=g.get("start")
                or g["actions"][:-n]!=first["actions"]):
            raise RuntimeError("起点不一致")
        x,counts,legal,sides=unpack(r["samples"],n)
        if (not np.isfinite(x).all() or not (counts.sum(1)==cfg["simulations"]).all() or
                not counts[np.arange(n),g["actions"][-n:]].all() or np.any((counts>0)&(legal==0))):
            raise RuntimeError("M5 训练样本异常")
        h=hashlib.sha256()
        for j in range(n):
            h.update(sides[j:j+1])
            h.update(x[j])
            h.update(legal[j])
        summary(waves.setdefault(r["step"],{}),g)
        lines.append(encode(dict(g,sampleHash=h.hexdigest())))
    prev=spec["warm"]
    for (body,) in store.db.execute("SELECT body FROM metrics ORDER BY step"):
        m=json.loads(body)
        if m["phase"] in ("distill","study"):
            if m["step"]!=prev or m["games"]:
                raise RuntimeError("热身阶段计数错误")
        else:
            data=waves.pop(prev)
            if m["step"]!=prev+spec["steps"] or any(m.get(k)!=data.get(k) for k in ("depth","restarts")):
                raise RuntimeError("强化学习阶段计数错误")
            prev=m["step"]
    if waves and not state["pending"]:
        raise RuntimeError("遗漏对弈批次")
    mix=dict(cfg["practice"],actors=cfg["actors"],cycle=cfg["closing"]["cycle"])
    result=json.loads(subprocess.check_output(["node",str(Path(__file__).parents[1]/"m3"/"check.js"),
        str(cfg["maxTurns"]),"0",encode(mix)],input="\n".join(lines).encode()))
    if result["games"]!=state["done"] or result["newExamined"]!=state["decisions"] or result["decisions"]!=state["decisions"]:
        raise RuntimeError("M5 棋局数或新决策数不符")
    def finite(x):
        if torch.is_tensor(x):
            return bool(torch.isfinite(x).all())
        if isinstance(x,dict):
            return all(map(finite,x.values()))
        if isinstance(x,(list,tuple)):
            return all(map(finite,x))
        return not isinstance(x,float) or np.isfinite(x)
    torch.set_num_threads(2)
    params=torch.load(io.BytesIO(blob),map_location="cpu",weights_only=True)
    if not finite(params):
        raise RuntimeError("训练权重或优化器存在无效值")
    if store.status()["status"]=="complete":
        for tag in ("",f'-step{state["updates"]}'):
            net=torch.load(store.path/f'{cfg["tier"]}{tag}.pt',map_location="cpu",weights_only=True)
            if (net["step"]!=state["updates"] or net["tier"]!=cfg["tier"] or
                    not all(torch.equal(net["net"][k],v) for k,v in params["ema"].items())):
                raise RuntimeError("快照与训练记录不符")
    result.update(updates=state["updates"],live=len(live),tier=cfg["tier"],history=spec["history"],
                  checkpoint=hashlib.sha256(blob).hexdigest())
    atomic_write(store.path/"audit.json",encode(result).encode())
    print(store.name,"校验通过",result["games"],"局",result["decisions"],"个决策",result["seeded"],"个劣势起点")

