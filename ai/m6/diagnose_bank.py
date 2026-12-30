"""Portable M5-03 test data. The exporter alone needs the local research archives."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from ..m3.store import atomic_write, directory, encode
from .league_logic import key

HERE = Path(__file__).resolve().parent
FORMAT = "chiqi/m6-diagnostic-bank/1"
# Hash of the detailed adjudication data from the sealed M5-03 audit.
SOURCE_HASH = "d0651372500d9b3f73496f61978516550841be101a96a8df3b200d37ec0f7eef"
BANK_HASH = "eb18aaaedcebb63936ce9f578b74f66c0e94f12cfc71c74934ec4fb43016f31e"
OPPONENTS = {
    "white": ("Luna-912", 912, "746e4bdde9cf96f6ede1239e4ee5ac9262d165caf095cec94ab45a6fa650e5b9"),
    "restart": ("Luna-7135", 7135, "62066a980b179d7fff5c70552c645ae166feb8aeb01c6eb8ea82891953a2e6a5"),
}


def read(path):
    return json.loads(path.read_bytes())


def check(mode, data):
    x = subprocess.check_output(["node", str(HERE/"diagnose_check.js"), mode], input=encode(data).encode(),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(x)


def frozen_source():
    # The report includes the preselected cases in the original search order.
    # Read JSON only, never execute the report. Do not open or rewrite old DBs.
    report = directory("M5-03")/"report.html"
    if not report.is_file():
        raise ValueError("只有导出题库依赖原机 M4/M5 研究档案。已有 bank53.json 时请直接使用 run。")
    payload = report.read_text(encoding="utf8").split("const {data:d,detail:h}=", 1)
    if len(payload) != 2:
        raise ValueError("封存报告缺少数据")
    source = json.JSONDecoder().raw_decode(payload[1])[0]["detail"]
    if sha256(encode(source).encode()).hexdigest() != SOURCE_HASH:
        raise ValueError("M5-03 封存题库已改变")
    endings = {}
    for i in range(160):
        for q in read(directory("M5-01")/"endings"/f"end-{i:03}.json"):
            endings[tuple(q["actions"])] = q["options"]
    for q in read(directory("M5-02")/"extra-end.json")["results"]:
        endings[tuple(q["actions"])] = q["options"]
    special = read(directory("Luna-M4-05")/"white-298-analysis.json")["results"]

    data = dict(format=FORMAT, source="M5-03", maxTurns=300, simulations=32,
                seed=20261230, exam=[], restart=[], white=[])
    # Explicit field allow-list. No names of files, paths, model answers,
    # training samples, weights or historical game outcomes in this export.
    counters = Counter()
    for q in source["items"]:
        kind = q["kind"]
        section = "emergency" if kind == "emergency" else "extra" if q["extra"] else "base"
        item = dict(kind=kind, section=section, stream=counters[section], turn=q["turn"],
                    color=q["color"], actions=q["actions"])
        counters[section] += 1
        if kind in ("exact", "white298"):
            options = ([[v["actions"], v["margin"]] for v in special] if kind == "white298" else
                       [[v["line"], v["margin"]] for v in endings[tuple(q["actions"])]])
            scores = [v for _, v in options]
            if (max(scores) != q["best"] or min(scores) != q["worst"]
                    or [q["optimal"], q["best"]] not in options):
                raise ValueError("精确残局与原报告不符")
            item.update(options=options, best=q["best"], worst=q["worst"])
        data["exam"].append(item)
    for q in source["starts"]:
        group = q["kind"]
        if q["id"] != len(data[group]):
            raise ValueError("固定起点顺序错误")
        data[group].append(dict(color=q["color"], actions=q["actions"], stream=q["sourceId"],
                                seed=q["sourceSeed"] if group == "restart" else 5300121,
                                start=q["startMargin"], turn=120 if group == "restart" else q["turn"]))
    if (counters != {"base":798, "extra":269, "emergency":45}
            or len(data["restart"]) != 36 or len(data["white"]) != 40):
        raise ValueError("封存题数不符")
    return data


def path_for(label):
    return directory(label)/"diagnostics"/"bank53.json"


def export(label):
    file = path_for(label)
    data = frozen_source()
    if key(data) != BANK_HASH:
        raise ValueError("原机档案与固定版本不符")
    stats = check("bank", data)
    if file.is_file() and read(file) != data:
        raise ValueError("已有其他内容的同名文件，未覆盖")
    if not file.is_file():
        file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(file, encode(data).encode())
    return stats


def load(label):
    file = path_for(label)
    if not file.is_file():
        raise ValueError("缺少 diagnostics/bank53.json。请复制已导出题库，或在有 M5-03 研究档案的原机运行 export。")
    data = read(file)
    if key(data) != BANK_HASH:
        raise ValueError("评测题库与封存版本不符")
    return data
