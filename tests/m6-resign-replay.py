"""Recompute M6-01 resignation evidence using the shipped CPU models.

Run from the project root with python -B -X utf8 tests/m6-resign-replay.py
or select one archived entry with --case round-200-51. Checks the complete
archive and first eligible positions before computing any model scores.
"""
from argparse import ArgumentParser
from contextlib import closing
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai.m3 import store
from ai.m6 import release
from ai.m6.serving import Inference

LABEL = "M6-01"
TOLERANCE = 1e-5


def cases():
    print("正在从 M6-01 的 1,040 局原谱重建首个符合条件的完整手。", flush=True)
    raw = subprocess.check_output(
        ["node", str(Path(__file__).with_name("m6-resign-audit.js")), "--cases"],
        cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(raw)


def compare(bot, row):
    response = bot.move(dict(tier=row["tier"], level="standard", record=row["record"],
                             sha256=row["sha256"]))
    if any(response[k] != row[k] for k in ("tier", "step", "sha256")) or response["simulations"] != 32:
        raise RuntimeError(f'{row["key"]} 使用的模型或搜索预算不符')
    actual = response.get("assessment") or {}
    if set(actual) != {"value", "chosen"} or not all(math.isfinite(v) and -1 <= v <= 1 for v in actual.values()):
        raise RuntimeError(f'{row["key"]} 无有效的双估值')
    expected = row["assessment"]
    drift = max(abs(actual[k]-expected[k]) for k in expected)
    decision = all(v <= -.8 for v in actual.values())
    if (response["actions"] != row["reply"] or drift > TOLERANCE or
            decision != all(v <= -.8 for v in expected.values())):
        raise RuntimeError(f'{row["key"]} 走法或认输证据有变化，最大估值偏差 {drift:.9g}')
    return drift, decision


def run(rows):
    checked = exact = resignations = 0
    maximum = 0.
    for kind in ("candidates", "initial"):
        group = [row for row in rows if row["kind"] == kind]
        if not group:
            continue
        print(f"{LABEL}  {kind}  CPU  标准档每决策 32 次搜索  共 {len(group)} 局", flush=True)
        with closing(Inference(label=LABEL, kind=kind, device="cpu", timeout=90)) as bot:
            for row in group:
                drift, resign = compare(bot, row)
                maximum = max(maximum, drift)
                checked += 1
                resignations += int(resign)
                exact += int(drift == 0)
                if checked % 10 == 0:
                    print(f"{checked}/{len(rows)} 局通过", flush=True)
    if not checked or checked != len(rows):
        raise RuntimeError("复算局数不符")
    print(f"通过 {checked} 局，{exact} 局双估值完全相同，最大绝对偏差 {maximum:.9g}，"
          f"触发认输 {resignations} 局。估值容差 {TOLERANCE:g}，动作和认输结论要求完全一致。")


def main():
    parser = ArgumentParser(description="从随附 M6-01 权重离线重算首个认输窗口的网络估值与实走 Q。")
    parser.add_argument("--case", help="只重算指定局号，例如 round-200-51。默认重算全部。")
    args = parser.parse_args()
    rows = cases()
    if args.case:
        rows = [row for row in rows if row["key"] == args.case]
        if len(rows) != 1:
            parser.error("未找到对应的认输抽检局号")
    # Never resolve the user's current candidates or the newer 160-turn job.
    # Deploy the validated historical bundle to a private temporary root.
    previous = store.ROOT
    with tempfile.TemporaryDirectory(prefix="chiqi-resign-") as tmp:
        try:
            store.ROOT = Path(tmp)
            if not release.deploy(LABEL, ROOT/"ai/m6/bundle"):
                raise RuntimeError("无法独立准备 M6-01 模型")
            run(rows)
        finally:
            store.ROOT = previous


if __name__ == "__main__":
    main()
