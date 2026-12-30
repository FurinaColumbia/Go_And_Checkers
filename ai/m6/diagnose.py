"""Fixed M5-03 paired diagnostics for the four M6 candidates and two frozen controls.

Export once on a research machine with the original archives. The portable
bundle requires diagnostics/bank53.json plus the ordinary M6 roster and the
Luna 912 / 7135 assets. No training, registry changes or promotion.
"""
import argparse
from collections import Counter
from hashlib import sha256
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from ..m3.store import BASE, atomic_write, directory, encode, lease
from . import diagnose_bank as bank
from . import registry
from .diagnose_bank import check, read
from .diagnose_scores import TITLES, score_exam, score_games, summarize, markdown
from .league import stop_controls
from .league_logic import key, signature

FORMAT = "chiqi/m6-diagnostics/1"
MODELS = (*registry.NAMES, "Luna-initial", "Terra-initial")
SETTINGS = dict(simulations=32, maxTurns=300)
PHASE = dict(ready="已准备", running="进行中", paused="已暂停", complete="已完成")


def code_hash():
    sources = ("ai/m6/diagnose.py", "ai/m6/diagnose_bank.py", "ai/m6/diagnose_scores.py",
               "ai/m6/diagnose_check.js", "ai/m3/actor.js", "ai/m3/pool.py")
    return key([signature(), *[sha256((BASE/f).read_text(encoding="utf8").encode()).hexdigest()
                               for f in sources]])


def write(file, data):
    atomic_write(file, encode(data).encode())


def folder(label, name):
    root = directory(label)/"diagnostics"
    path = root/directory(name).name
    if root.resolve() != path.resolve().parent:
        raise ValueError("无效的诊断目录")
    return path


def pick(data, sample):
    sets = {s: data[s] for s in TITLES}
    if sample:
        count = Counter()
        exam = []
        for q in sets["exam"]:
            count[q["kind"]] += 1
            if count[q["kind"]] <= sample:
                exam.append(q)
        sets = dict(exam=exam, white=sets["white"][:sample], restart=sets["restart"][:sample])
    return sets


def opponent_path(label, group):
    _, _, digest = bank.OPPONENTS[group]
    file = directory(label)/"assets"/(digest+".pt")
    if sha256(file.read_bytes()).hexdigest() != digest:
        raise ValueError(f"{TITLES[group]}的历史对手权重已改变")
    return file


def opponents():
    return {g: dict(name=n, step=step, sha256=digest) for g, (n, step, digest) in bank.OPPONENTS.items()}


def tasks(models):
    return [[model, tag] for tag in TITLES for model in models]


def build(args, data):
    if not 0 <= args.sample <= 40 or (args.only and not args.sample):
        raise ValueError("正式诊断固定为六个模型。调试可用 --sample 1 至 40 并可指定 --only。")
    from .league_runtime import configure
    device = configure(args.device)
    initial = registry.load_roster(args.label, "initial")
    latest = registry.load_roster(args.label, "candidates")
    chosen = [args.only] if args.only else MODELS
    roster = {}
    for name in chosen:
        frozen = name.endswith("-initial")
        tier = name.removesuffix("-initial")
        entry = (initial if frozen else latest)[tier]
        roster[name] = {k: entry[k] for k in ("tier", "parameters", "step", "sha256", "experimental")}
        roster[name]["source"] = "initial" if frozen else "candidates"
    cases = pick(data, args.sample)
    return dict(format=FORMAT, name=args.name, label=args.label, models=roster,
                opponents=opponents(), tasks=tasks(roster), code=code_hash(),
                device=device, workers=args.workers or 8, bank=bank.BANK_HASH,
                sample=args.sample, only=args.only, seed=data["seed"],
                counts={k: len(v) for k, v in cases.items()}, prefixes=key(cases), **SETTINGS)


def checkpoint(root, state):
    write(root/"checkpoint.json", dict(digest=key(state), data=state))


def read_job(root):
    plan = read(root/"manifest.json")
    packet = read(root/"checkpoint.json")
    state = packet["data"]
    if (packet["digest"] != key(state) or state["manifest"] != key(plan) or plan["format"] != FORMAT
            or plan["name"] != root.name or plan["label"] != root.parent.parent.name):
        raise ValueError("检查点或评测清单已改变")
    return plan, state


def validate(plan, data):
    cases = pick(data, plan["sample"])
    expected = [plan["only"]] if plan["only"] and plan["sample"] else list(MODELS)
    if (plan["code"] != code_hash() or plan["bank"] != bank.BANK_HASH or plan["prefixes"] != key(cases)
            or plan["opponents"] != opponents() or data["seed"] != plan["seed"]
            or plan["tasks"] != tasks(expected) or list(plan["models"]) != expected
            or plan["counts"] != {k: len(v) for k, v in cases.items()}
            or any(plan[k] != v for k, v in SETTINGS.items())):
        raise ValueError("评测程序、题目、搜索条件或参评清单不符")
    for name, entry in plan["models"].items():
        registry.snapshot(plan["label"], name.removesuffix("-initial"), entry)
    for group in bank.OPPONENTS:
        opponent_path(plan["label"], group)
    return cases


def prepare(root, args, data):
    if root.exists():
        plan, _ = read_job(root)
        if plan["sample"] != args.sample or plan["only"] != args.only:
            raise ValueError("同名评测的参评范围不同。请用 resume 恢复，或换一个新名称。")
        return
    plan = build(args, data)
    validate(plan, data)
    state = dict(manifest=key(plan), phase="ready", done=[], active=None, seconds=0.,
                 evaluations=0, decisions=0)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".diagnostic-") as temp:
        path = Path(temp)/args.name
        path.mkdir()
        write(path/"manifest.json", plan)
        checkpoint(path, state)
        path.rename(root)


def load_networks(plan):
    from .league_runtime import Network, Players, torch
    players = Players(plan)
    for tag, (name, step, digest) in bank.OPPONENTS.items():
        raw = opponent_path(plan["label"], tag).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("对手权重校验失败")
        data = torch.load(io.BytesIO(raw), map_location="cpu", weights_only=True)
        if data["step"] != step or data["tier"] != "Luna":
            raise ValueError("对手步数或档位不符")
        model = Network(players.layout, "Luna").eval().requires_grad_(False)
        model.load_state_dict(data["net"])
        players.models[name] = model.to(device=players.device, dtype=players.dtype)
    return players


def duel_rows(model, tag, cases):
    opponent = bank.OPPONENTS[tag][0]
    return [dict(id=i, seed=q["seed"], stream=q["stream"],
                 black=model if q["color"] == 1 else opponent,
                 white=model if q["color"] == 2 else opponent,
                 actions=q["actions"].copy(), summary=None) for i, q in enumerate(cases)]


def start_task(model, tag, cases):
    if tag == "exam":
        waves = [[i for i, q in enumerate(cases) if q["section"] == section]
                 for section in ("base", "extra", "emergency")]
        progress = dict(waves=[w for w in waves if w], more=[], lines=[[] for _ in cases],
                        answers=[None]*len(cases))
    else:
        progress = dict(rows=duel_rows(model, tag, cases))
    return dict(model=model, set=tag, **progress)


def exam_batches(plan, cases, state, players, workers):
    """Reproduce the three independent M5 sweeps, including continuations."""
    from ..m3.pool import Pool
    current = state["active"]
    model = current["model"]
    config = dict(**SETTINGS, opponent="random", endgame=False, seed=plan["seed"])
    waves = current["waves"]
    with Pool(workers) as pool:
        while waves:
            # A fixed batch of at most 96 was used in the M5-03 evaluation.
            indices = waves[0][:96]
            batch = [dict(id=cases[i]["stream"], color=cases[i]["color"], policies=[],
                          actions=cases[i]["actions"] + current["lines"][i]) for i in indices]
            before = pool.evaluations
            pool.reset(batch, config)
            pool.turn(lambda x: players.predict(x, [model]*len(x), range(len(x))))
            choices = []
            for i, row, old in zip(indices, pool.snapshot(), batch, strict=True):
                q = cases[i]
                if (row["id"] != old["id"] or row["color"] != old["color"]
                        or row["actions"][:-1] != old["actions"]):
                    raise ValueError("专项题号或动作前缀不符")
                choices.append(dict(q=q, actions=row["actions"][len(q["actions"]):]))
            verified = check("answers", choices)
            for i, out, row in zip(indices, verified, choices, strict=True):
                current["lines"][i] = row["actions"]
                if out is None:
                    current["more"].append(i)
                else:
                    current["answers"][i] = out
            del waves[0][:len(indices)]
            if not waves[0]:
                waves.pop(0)
                if current["more"]:
                    waves.insert(0, current["more"])
                    current["more"] = []
            state["evaluations"] += pool.evaluations - before
            state["decisions"] += len(indices)
            yield None


def duel_batches(cases, state, players, workers):
    from .league_runtime import Batch
    with Batch(SETTINGS, players, state["active"]["rows"], workers) as work:
        while work.live:
            count = len(work.live)
            state["evaluations"] += work.tick()
            state["decisions"] += count
            yield None


def duel_answers(current, cases, complete=True):
    original = duel_rows(current["model"], current["set"], cases)
    inputs = []
    for g, base, q in zip(current["rows"], original, cases, strict=True):
        n = len(q["actions"])
        if (g["actions"][:n] != base["actions"] or (complete and not g["summary"])
                or any(g[k] != base[k] for k in ("id", "seed", "stream", "black", "white"))):
            raise ValueError("续弈对手、执色或前缀不符")
        inputs.append(dict(q=q, actions=g["actions"][n:], summary=g["summary"]))
    return check("games", inputs)


def verify_active(state, plan, sets):
    current = state["active"]
    if not current:
        return
    model, tag = plan["tasks"][len(state["done"])]
    if (model, tag) != (current["model"], current["set"]):
        raise ValueError("未完成任务的模型或题库不符")
    cases = sets[tag]
    if tag != "exam":
        duel_answers(current, cases, complete=False)
        return
    open_ids = [i for w in current["waves"] for i in w] + current["more"]
    missing = [i for i, a in enumerate(current["answers"]) if a is None]
    if sorted(open_ids) != missing:
        raise ValueError("专项续测队列缺项或重复")
    rows = [(dict(q=q, actions=line), a) for q, line, a in
            zip(cases, current["lines"], current["answers"], strict=True) if line]
    if rows and check("answers", [r for r, a in rows]) != [a for r, a in rows]:
        raise ValueError("专项答题前缀或计分不符")

def compact(root, plan, state):
    data = summarize(plan, state)
    write(root/"summary.json", data)
    atomic_write(root/"summary.md", markdown(data).encode())


def describe(plan, state):
    active = state["active"]
    text = (f'{plan["name"]}　{PHASE[state["phase"]]}　{len(state["done"])}/{len(plan["tasks"])} 组　'
            f'{state["decisions"]:,} 个决策　{state["seconds"]:.1f} 秒')
    if active:
        tag = active["set"]
        count = (sum(a is not None for a in active["answers"]) if tag == "exam" else
                 sum(g["summary"] is not None for g in active["rows"]))
        text += f'　{active["model"]} {TITLES[tag]} {count}/{plan["counts"][tag]}'
    return text


def report_done(root, current, cases, seconds):
    model, tag = current["model"], current["set"]
    if tag == "exam":
        rows = current["answers"]
        if current["waves"] or any(a is None for a in rows):
            raise ValueError("专项尚未全部答完")
        summary = score_exam(cases, rows)
    else:
        rows = duel_answers(current, cases)
        summary = score_games(cases, rows)
    result = dict(model=model, set=tag, bank=bank.BANK_HASH, records=rows)
    file = f"{model}-{tag}.json"
    write(root/file, result)
    return dict(file=file, model=model, set=tag, digest=key(result), seconds=seconds, summary=summary)


def verify(root, plan, state, sets):
    decisions = 0
    for i, item in enumerate(state["done"]):
        model, tag = plan["tasks"][i]
        file = f"{model}-{tag}.json"
        if item["file"] != file or item["model"] != model or item["set"] != tag:
            raise ValueError("专项成绩的文件名或次序有误")
        z = read(root/file)
        if z["model"] != model or z["set"] != tag or z["bank"] != bank.BANK_HASH or key(z) != item["digest"]:
            raise ValueError("答卷摘要不符")
        rows, cases = z["records"], sets[tag]
        jobs = [dict(q=q, actions=r["actions"]) for q, r in zip(cases, rows, strict=True)]
        decisions += sum(len(r["actions"]) for r in rows)
        if tag == "exam":
            replay = check("answers", jobs)
            summary = score_exam(cases, replay)
        else:
            replay = check("games", [dict(j, summary=r["summary"]) for j, r in zip(jobs, rows, strict=True)])
            summary = score_games(cases, replay)
        if replay != rows or summary != item["summary"]:
            raise ValueError("逐手复算有差异，涉及 "+file)
    verify_active(state, plan, sets)
    if state["phase"] == "complete":
        if (len(state["done"]) != len(plan["tasks"]) or state["active"] or decisions != state["decisions"]
                or read(root/"summary.json") != summarize(plan, state)):
            raise ValueError("最终汇总、决策数或任务进度不符")


def play(root, plan, state, sets, workers, stopping, log):
    start = shown = saved = time.monotonic()
    elapsed = state["seconds"]

    def save(phase, summary=False):
        nonlocal saved
        saved = time.monotonic()
        state.update(phase=phase, seconds=elapsed + saved - start)
        if summary:
            compact(root, plan, state)
        checkpoint(root, state)

    def pause():
        if not stopping():
            return False
        save("paused", True)
        log(describe(plan, state))
        return True

    if pause():
        return
    save("running", True)
    players = load_networks(plan)
    for model, tag in plan["tasks"][len(state["done"]):]:
        cases = sets[tag]
        if state["active"] is None:
            state["active"] = start_task(model, tag, cases)
            state["active"]["began"] = elapsed + time.monotonic() - start
            save("running")
        active = state["active"]
        log(describe(plan, state))
        if pause():
            return
        batches = (exam_batches(plan, cases, state, players, workers) if tag == "exam"
                   else duel_batches(cases, state, players, workers))
        try:
            for _ in batches:
                if pause():
                    return
                now = time.monotonic()
                if now-saved >= 5:
                    save("running")
                if now-shown >= 30:
                    shown = now
                    log(describe(plan, state))
        finally:
            batches.close()
        seconds = elapsed + time.monotonic() - start - active["began"]
        entry = report_done(root, active, cases, seconds)
        state["done"].append(entry)
        state["active"] = None
        save("running", True)
        z = entry["summary"]
        if tag == "exam":
            log(f'{model}　急救失误 {z["emergency"]["immediate"]}/{z["emergency"]["count"]}　'
                f'即时失守 {z["threat"]["immediate"]}　多步风险 {z["threat"]["delayed"]}　'
                f'残局最优 {z["optimal"]}/{z["distinct"]}　关键保胜 {z["secured"]}/{z["critical"]}')
        else:
            log(f'{model}　{TITLES[tag]}　{z["wins"]} 胜 {z["draws"]} 和 {z["losses"]} 负　'
                f'180 手净分 {z["mid"]:+.2f}　终局净分 {z["margin"]:+.2f}')
    save("complete", True)
    log(describe(plan, state))
    log(str(root/"summary.md"))


def run(args, stopping=None, log=print):
    if args.mode == "export":
        stats = bank.export(args.label)
        log(f'已核对并导出 {stats["exam"]} 道专项题、{stats["white"]} 个白方起点和 {stats["restart"]} 个劣势起点')
        log(str(bank.path_for(args.label)))
        return
    root = folder(args.label, args.name)
    if args.mode in ("status", "pause"):
        plan, state = read_job(root)
        if args.mode == "pause" and state["phase"] in ("ready", "running"):
            atomic_write(root/"pause.flag", b"1")
            log("已请求保存并暂停。")
        log(describe(plan, state))
        return
    registry.prepare_bundled(args.label)
    data = bank.load(args.label)
    if args.mode == "run":
        prepare(root, args, data)
    if not root.is_dir():
        raise ValueError("找不到指定诊断任务")
    with lease(root):
        plan, state = read_job(root)
        sets = validate(plan, data)
        if args.mode == "verify":
            verify(root, plan, state, sets)
            log("题目、固定模型摘要、逐手复盘与统计复核通过　" + describe(plan, state))
            return
        if args.mode == "report":
            compact(root, plan, state)
            log(str(root/"summary.md"))
            return
        if state["phase"] == "complete":
            log(describe(plan, state))
            log(str(root/"summary.md"))
            return
        if args.device not in ("auto", plan["device"]):
            raise ValueError("恢复时请保持设备一致")
        workers = args.workers or plan["workers"]
        verify_active(state, plan, sets)
        log(f'{plan["device"]}　每决策 32 次搜索　按 P 或 Ctrl+C 保存并暂停')
        if stopping is not None:
            play(root, plan, state, sets, workers, stopping, log)
        else:
            with stop_controls(root) as requested:
                play(root, plan, state, sets, workers, requested, log)


def parser():
    p = argparse.ArgumentParser(description="M6 独立诊断 · 沿用 M5-03 固定题库，不训练、不晋级")
    subs = p.add_subparsers(dest="mode", required=True)
    for mode, tip in [("export","从原机 M4/M5 档案导出可移植题库"),
                      ("run","冻结四档候选及初始 Luna、Terra，开始诊断"),
                      ("resume","恢复已保存的诊断"), ("status","查看进度"), ("pause","请求暂停"),
                      ("report","重建汇总 JSON 和 Markdown"), ("verify","复核题目、动作及统计")]:
        sub = subs.add_parser(mode, help=tip)
        sub.add_argument("--label", default=registry.DEFAULT)
        if mode != "export":
            sub.add_argument("--name", required=True, help="同名任务沿用冻结快照，更换候选需更换名称")
        if mode in ("run", "resume"):
            sub.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
            sub.add_argument("--workers", type=int, choices=range(1,17), metavar="1…16")
        if mode == "run":
            sub.add_argument("--sample", type=int, default=0, help="调试时只取每类前 1–40 个样本")
            sub.add_argument("--only", choices=MODELS, help="仅限小样本调试，可指定单一参评模型")
    return p


if __name__ == "__main__":
    try:
        run(parser().parse_args(), log=lambda msg: print(msg, flush=True))
    except KeyboardInterrupt:
        sys.exit("命令已中断，可从上一次完整保存点继续。")
    except (KeyError, ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"诊断未完成　{e}")
