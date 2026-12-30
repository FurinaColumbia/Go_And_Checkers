"""Summaries compare exactly the same primary and extension cases for each network."""
from statistics import mean

TITLES = dict(exam="专项题", white="白方中盘", restart="劣势续弈")


def score_exam(cases, answers):
    pairs = list(zip(cases, answers, strict=True))

    def group(kind):
        return [(q, a) for q, a in pairs if q["kind"] == kind]

    def danger(kind):
        rows = group(kind)
        return dict(count=len(rows), immediate=sum(a["immediate"] for q, a in rows),
                    delayed=sum(a["delayed"] for q, a in rows))

    exact = group("exact")
    distinct = [(q, a) for q, a in exact if q["best"] != q["worst"]]
    critical = [(q, a) for q, a in distinct if q["best"] > 0 and q["worst"] <= 0]
    risks, wins, losses = (group(k) for k in ("risk", "winpass", "losepass"))
    return dict(count=len(cases), emergency=danger("emergency"), threat=danger("threat"),
                direct=len(risks), loss20=sum(a["maxTake"] >= 20 for q, a in risks),
                exact=len(exact), distinct=len(distinct),
                optimal=sum(q["best"] == a["guarantee"] for q, a in distinct),
                pointsLost=sum(q["best"] - a["guarantee"] for q, a in distinct),
                critical=len(critical), secured=sum(a["guarantee"] > 0 for q, a in critical),
                white298=group("white298")[0][1]["guarantee"],
                winPass=len(wins), won=sum(a["actions"] == [1279] for q, a in wins),
                losePass=len(losses), lost=sum(a["actions"] == [1279] for q, a in losses))


def score_games(cases, games):
    pairs = list(zip(cases, games, strict=True))
    white = [a for q, a in pairs if q["color"] == 2]
    trailing = [a for q, a in pairs if q["start"] <= -5]
    wins = sum(a["margin"] > 0 for a in games)
    draws = sum(a["margin"] == 0 for a in games)
    passes = sum(a["summary"]["reason"] == "passes" for a in games)
    return dict(games=len(games), wins=wins, draws=draws, losses=len(games)-wins-draws,
                white=len(white), whiteWins=sum(a["margin"] > 0 for a in white),
                trailing=len(trailing), recovered=sum(a["margin"] > 0 for a in trailing),
                start=mean(q["start"] for q in cases), mid=mean(a["mid"] for a in games),
                ahead=sum(a["mid"] > 0 for a in games), margin=mean(a["margin"] for a in games),
                lost12=sum(a["lost"] > 0 for a in games), first=sum(a["first"] for a in games),
                avoidable=sum(a["avoidable"] for a in games), passes=passes, limits=len(games)-passes)


def summarize(plan, state):
    results = {name: {} for name in plan["models"]}
    for row in state["done"]:
        results[row["model"]][row["set"]] = row["summary"]
    return dict(format="chiqi/m6-diagnostics-summary/1", name=plan["name"], phase=state["phase"],
                bank=plan["bank"], code=plan["code"], device=plan["device"], maxTurns=300, simulations=32,
                sample=plan["sample"], models=plan["models"], opponents=plan["opponents"], results=results,
                tasks=len(plan["tasks"]), completed=len(state["done"]), seconds=state["seconds"],
                decisions=state["decisions"], evaluations=state["evaluations"])


def model_title(name, model):
    prefix = "初始" if name.endswith("-initial") else "候选"
    return f'{prefix} {model["tier"]} · {model["step"]:,} 步'


def markdown(data):
    count = data["completed"]
    sample = data["sample"]
    status = "全部完成" if data["phase"] == "complete" else "阶段进度"
    lines = [f'# 吃棋 · 固定局面诊断 · {data["name"]}', "",
             f'{status}　{count}/{data["tasks"]} 组　·　{data["device"].upper()}　·　'
             f'{data["decisions"]:,} 个决策　·　{data["seconds"]/60:.1f} 分钟', ""]
    if sample:
        lines += [f"**小样本试运行**　各题型和续弈组至多取前 {sample} 项，仅用于检查流程。", ""]
    lines += ["每个决策搜索 32 次，连跳一直算到本手结束。各模型使用相同前缀和随机流。专项题关闭收官辅助，"
              "续弈双方启用相同的收官保护。未完成的项目暂留空。", "",
              "## 即时防守与多步保气", "",
              "| 模型 | 急救失误 | 保气题即时失守 | 保气题多步风险 | 直接丢至少 20 子 |",
              "| --- | ---: | ---: | ---: | ---: |"]
    groups = [(model_title(k, model), data["results"][k]) for k, model in data["models"].items()]

    def fraction(d, key, total):
        return f'{d[key]}/{d[total]}' if d[total] else "—"

    def row(title, cells):
        lines.append("| " + title + " | " + " | ".join(map(str, cells)) + " |")

    for title, entry in groups:
        if "exam" in entry:
            e = entry["exam"]
            row(title, [fraction(e["emergency"], "immediate", "count"),
                        fraction(e["threat"], "immediate", "count"),
                        fraction(e["threat"], "delayed", "count"), fraction(e, "loss20", "direct")])
    lines += ["", "以上四项均越少越好。急救题要求存在可验证的解救手段。原保气题优先统计对方下一手落子即可提走至少 "
              "12 子的情形，其余再检查能否构成多步强制提子。未找到攻击证据仍可能存在其他风险。", "",
              "## 残局与停着", "",
              "| 模型 | 最优 | 累计损失 | 关键保胜 | 白 298 手净分 | 胜题跟停 | 负题误停 |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for title, entry in groups:
        if "exam" in entry:
            e = entry["exam"]
            row(title, [fraction(e, "optimal", "distinct"), e["pointsLost"], fraction(e, "secured", "critical"),
                        e["white298"], fraction(e, "won", "winPass"), fraction(e, "lost", "losePass")])
    lines += ["", "残局最优率只统计完整一手之间有得分差异的题。累计损失为最佳保证净分减所选走法的保证净分之和。"
              "关键题有获胜手段且存在不能获胜的走法。白 298 手为独立难题，单列净分。", ""]
    for tag, title, spec in [
        ("white", "白方中盘", "走完 121 手后接手白方，黑方固定为 Luna 912。另列起点落后至少 5 分的胜局。"),
        ("restart", "劣势翻盘", "走完 120 手后接手，按来源局面保留执色，固定对手为 Luna 7,135。另列执白胜局。")]:
        split = "落后时获胜" if tag == "white" else "其中执白获胜"
        lines += [f"## {title}", "", spec, "",
                  f"| 模型 | 胜 / 和 / 负 | {split} | 180 手净分 | 终局净分 | 丢大群局数 | 双停 / 上限 |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for model, entry in groups:
            if tag in entry:
                g = entry[tag]
                part = fraction(g, "recovered", "trailing") if tag == "white" else fraction(g, "whiteWins", "white")
                row(model, [f'{g["wins"]} / {g["draws"]} / {g["losses"]}', part,
                            f'{g["mid"]:+.2f}', f'{g["margin"]:+.2f}', g["lost12"], f'{g["passes"]} / {g["limits"]}'])
        lines.append("")
    lines += ["净分取接手方视角下的平均盘面分差，提前结束的局面沿用终局净分。丢大群统计接手后单次被提至少 "
              "12 子的局数。上限 300 手，双方连续停着优先结束。", "",
              "## 复核说明", "", "固定题库沿用 M5-03 的历史诊断，属于同题配对比较。它不会参与晋级，不向训练写入样本，"
              "也无法替代独立新开局实战。历史报告里的 Luna 912 与本次初始 Luna 的训练步数不同。", "",
              "模型的完整权重摘要、题库摘要和设备记录见 manifest.json。逐题答案与续弈文件只保存起点后的完整动作序列，"
              "可按题号与上级目录的 bank53.json 拼接复盘。", ""]
    return "\n".join(lines)
