"""160-turn rescue league. Historical manifests retain the original protocol."""
from contextlib import ExitStack
from hashlib import sha256
from itertools import combinations
import json
import os
import subprocess

from ..m3.store import BASE, encode
from . import league_logic as classic, registry
from .league_logic import (HERE, NAMES, MIN_PAIRS, MIN_SCORE, MIN_SIMULATIONS,
                           PASS_LOSSES, PASS_WINS, REPLY_HASH, key, stats)

FORMAT = "chiqi/m6-league/2"
DEFAULT_TURNS = 160
FINAL_BUDGET = 4096


def signature():
    # The shared opening generator, independent auditor, network, inference
    # and rating code are already covered by the original signature.
    files = ("engine/index.js", "engine/settlement.js", "ai/m3/pool.py",
             "ai/m6/live_search.js", "ai/m6/league_v2.py", "ai/m6/league_v2_worker.js",
             "ai/m6/league_v2_rules.js", "ai/m6/league_v2_check.js")
    hashes = {n: sha256((BASE/n).read_text(encoding="utf8").encode()).hexdigest() for n in files}
    return key(dict(shared=classic.signature(), rescue=hashes))


def plan_for(label, name, settings, workers, device, blocked):
    # Freeze the same owners, pairing streams and excluded opening prefixes.
    base = classic.plan_for(label, name, settings, workers, device, blocked)
    return dict(base, format=FORMAT, rules="rescue", autoResign=False,
                finalBudget=FINAL_BUDGET, code=signature())


def protocol_ok(plan):
    return (plan.get("format") == FORMAT and plan.get("rules") == "rescue"
            and plan.get("autoResign") is False and plan.get("finalBudget") == FINAL_BUDGET)


def validate_plan(plan, blocked):
    if (not protocol_ok(plan) or plan["code"] != signature() or plan["prefixHash"] != key(blocked)
            or plan["mode"] not in ("round", "challenge") or plan["device"] not in ("cpu", "cuda")
            or not 1 <= plan["pairs"] <= 128 or not 1 <= plan["simulations"] <= 4096
            or not 6 <= plan["maxTurns"] <= 1000 or not 0 <= plan["seed"] <= 0xffffffff
            or not 1 <= plan["workers"] <= 16 or not 2 <= plan["batch"] <= 384 or plan["batch"] % 2):
        raise ValueError("判死竞技程序、参数或排除清单已变更")
    if plan["mode"] == "round":
        if plan["kind"] not in ("champions", "candidates") or plan["skipped"]:
            raise ValueError("循环赛选手来源错误")
        expected = [list(p) for p in combinations(NAMES, 2)]
    else:
        if plan["tier"] not in (*NAMES, "all") or type(plan["dryRun"]) is not bool:
            raise ValueError("挑战配置无效")
        tiers = [t for t in NAMES if plan["tier"] in (t, "all")]
        if not set(plan["skipped"]) <= set(tiers):
            raise ValueError("跳过的档位不在挑战范围内")
        expected = [[t, t+"-old"] for t in tiers if t not in plan["skipped"]]
    reply = REPLY_HASH if plan["mode"] == "challenge" and expected else None
    if (plan["fixtures"] != expected or set(plan["models"]) != {k for f in expected for k in f}
            or plan["replyHash"] != reply
            or classic.make_groups(plan, blocked) != dict(groups=plan["groups"], excluded=plan["excluded"])):
        raise ValueError("配对、跟停集或开局清单不一致")
    for k, entry in plan["models"].items():
        registry.snapshot(plan["label"], k.removesuffix("-old"), entry)


def audit(plan, rows, complete=False):
    for row, expected in zip(rows, classic.schedule(plan), strict=True):
        if (any(row[k] != v for k, v in expected.items() if k not in ("actions", "summary"))
                or row["actions"][:4] != expected["actions"] or (complete and not row["summary"])
                or any(type(a) is not int for a in row["actions"])):
            raise ValueError("对局次序、换色、起点或进度错误")
    payload = dict(rows=rows, maxTurns=plan["maxTurns"], finalBudget=plan["finalBudget"])
    return json.loads(subprocess.check_output(["node", str(HERE/"league_v2_check.js")],
                                              input=encode(payload).encode()))


def gate(plan, tier, groups, probe):
    # Keep both qualification protocols explicit. A legacy plan can never
    # qualify by relabelling its turn count or replacing a failure reason.
    old, new = plan["models"][tier+"-old"], plan["models"][tier]
    reasons = []
    if old["sha256"] == new["sha256"] or new["step"] <= old["step"]:
        reasons.append("候选权重未更新")
    if plan["pairs"] < MIN_PAIRS or len(groups) != 2 or any(
            r["games"] != 2*plan["pairs"] or r["black"] != plan["pairs"]
            or r["white"] != plan["pairs"] for r in groups):
        reasons.append("每组至少需要 20 对完整换色开局")
    if plan["simulations"] < MIN_SIMULATIONS:
        reasons.append("每次决策搜索少于 16 次")
    if not protocol_ok(plan) or plan["maxTurns"] != DEFAULT_TURNS:
        reasons.append("判死计分仅标准 160 手、关闭认输且使用固定收官预算可晋级")
    for i, r in enumerate(groups, 1):
        counts = [r.get(k) for k in ("wins", "draws", "losses", "passes", "limits")]
        if (not r["games"] or any(type(k) is not int or k < 0 for k in counts)
                or sum(counts[:3]) != r["games"] or sum(counts[3:]) != r["games"]
                or r["score"] != (r["wins"]+.5*r["draws"])/r["games"]):
            reasons.append(f"第 {i} 组胜负或终局记录不完整")
        elif r["score"] < MIN_SCORE:
            reasons.append(f"第 {i} 组得分率不足 55%")
    if (probe.get("winReplies") != 979 or probe.get("loseReplies") != 241 or any(
            type(probe.get(k)) is not int or not 0 <= probe[k] <= n
            for k, n in (("winTaken", 979), ("loseTaken", 241)))):
        reasons.append("跟停诊断样本不足")
    else:
        if probe["winTaken"]/probe["winReplies"] < PASS_WINS:
            reasons.append("胜题跟停首选率低于 90%")
        if probe["loseTaken"]/probe["loseReplies"] > PASS_LOSSES:
            reasons.append("负题误停首选率超过 5%")
    return reasons


def scorecard(plan, games, probes):
    if plan["mode"] == "round":
        return classic.scorecard(plan, games, probes)
    challenges = {}
    for f, (tier, _) in enumerate(plan["fixtures"]):
        rows = [g for g in games if g["fixture"] == f]
        groups = [stats([r for r in rows if r["group"] == group], tier) for group in range(2)]
        reasons = gate(plan, tier, groups, probes[tier])
        challenges[tier] = dict(**stats(rows, tier), groups=groups, probe=probes[tier],
                                passed=not reasons, reasons=reasons)
    return dict(challenges=challenges)


def batch_type():
    # Keep status, export, audits and report regeneration free of torch.
    from ..m3.pool import Actor
    from .league_runtime import Batch

    class Worker(Actor):
        def __init__(self, staged):
            self.staged = staged
            self.proc = subprocess.Popen(["node", str(HERE/"league_v2_worker.js")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=256*1024,
                start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def receive(self):
            header, blob = super().receive()
            if header.get("kind") == "moved":
                self.staged.extend(header["moves"])
            return header, blob

    class RescueBatch(Batch):
        def __init__(self, plan, players, rows, workers):
            self.players = players
            self.live = {g["id"]: g for g in rows if g["summary"] is None}
            self.staged, self.work = [], []
            config = {k: plan[k] for k in ("maxTurns", "simulations", "finalBudget")}
            with ExitStack() as stack:
                count = min(workers, len(self.live))
                for i in range(count):
                    actor = Worker(self.staged)
                    stack.callback(actor.close)
                    actor.send("reset", games=list(self.live.values())[i::count], config=config)
                    self.work.append(actor)
                if not all(a.receive()[0]["ok"] for a in self.work):
                    raise RuntimeError("判死对弈进程初始化失败")
                self.stack = stack.pop_all()

        def tick(self):
            # Commit continuation plans only after all owners' responses pass
            # the original batch checks. A checkpoint is always a whole tick.
            before = self.live.copy()
            leaves = super().tick()
            for move in self.staged:
                row = before[move["id"]]
                row.pop("endplan", None)
                for k in ("endplan", "settlement"):
                    if k in move:
                        row[k] = move[k]
            self.staged.clear()
            return leaves

    return RescueBatch
