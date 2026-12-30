"""Immutable network snapshots, atomic roster changes, and per-tier rollback."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from ..m3.store import directory, atomic_write, encode, lease, TIERS

# The archive and the live line have distinct identities. Never change the
# archive label under a historical verification or resume command.
DEFAULT = "M6-01"
ACTIVE = "M6-160"
NAMES = tuple(TIERS)
KINDS = ("champions", "candidates", "initial")
FORMAT = "chiqi/roster/1"


def _root(label):
    return directory(label) / "models"


def prepare_bundled(label=DEFAULT):
    if label in (DEFAULT,ACTIVE) and not directory(label).exists():
        from .release import BUNDLE, deploy
        if (BUNDLE/"manifest.json").is_file():
            deploy(label)


def _manifest(label):
    prepare_bundled(label)
    path = _root(label) / "roster.json"
    if not path.is_file():
        raise ValueError(f"{label} 尚未准备好，请先运行四档训练的初始化")
    data = json.loads(path.read_bytes())
    if data.get("format") != FORMAT or data["label"] != label:
        raise ValueError("模型清单版本或任务名不匹配")
    for kind in KINDS:
        if set(data[kind]) != set(NAMES):
            raise ValueError("模型清单缺少档位")
    return data


def _resolve(root, tier, entry, verify=True):
    # Never trust an imported path. One immutable file per digest.
    key = entry["sha256"]
    if (tier not in NAMES or entry["tier"] != tier or not re.fullmatch("[0-9a-f]{64}", key)
            or type(entry["step"]) is not int or entry["step"] < 0
            or type(entry["parameters"]) is not int or entry["parameters"] <= 0
            or type(entry["experimental"]) is not bool or not isinstance(entry["source"], str)):
        raise ValueError("无效的模型条目")
    path = (root / (key + ".pt")).resolve()
    if path.parent != root.resolve() or not path.is_file():
        raise ValueError(f"{tier} 权重文件缺失")
    if verify and sha256(path.read_bytes()).hexdigest() != key:
        raise ValueError(f"{tier} 权重校验失败")
    return dict(entry, path=str(path))


def load_roster(label=DEFAULT, kind="champions"):
    if kind not in KINDS:
        raise ValueError("未知模型清单")
    data = _manifest(label)[kind]
    return {tier: _resolve(_root(label), tier, data[tier]) for tier in NAMES}


def training_seed(label):
    """Distributed jobs keep their original baseline, and seed the next run separately."""
    data = _manifest(label)
    table = data.get("seed", data["initial"])
    return {t: _resolve(_root(label),t,table[t]) for t in NAMES}


def snapshot(label, tier, entry):
    """Validate even when the entry came from an unfinished game's pinned roster."""
    return _resolve(_root(label), tier, entry)


def frozen(entries):
    return {k: {f: v for f, v in e.items() if f != "path"} for k, e in entries.items()}


def same_snapshot(a,b):
    # Promotion/rollback only changes the review flag. It cannot change
    # the identity of an immutable model already used in a training plan.
    return all(a[k]==b[k] for k in ("tier","step","parameters","sha256","source"))


def save_file(root, tier, step, payload, parameters, source, experimental):
    digest = sha256(payload).hexdigest()
    path = root / f"{digest}.pt"
    if not path.exists():
        atomic_write(path, payload)
    info = dict(tier=tier, step=step, sha256=digest, parameters=parameters,
                source=source, experimental=experimental)
    _resolve(root, tier, info)
    return info


def initialise(root, label, entries):
    if (root / "roster.json").exists() or set(entries) != set(NAMES):
        raise ValueError("清单已存在或四档未齐")
    for tier, entry in entries.items():
        _resolve(root, tier, entry)
    data = dict(format=FORMAT, label=label, initial=entries, candidates=entries,
                champions=entries, events=[])
    atomic_write(root / "roster.json", encode(data).encode())


@contextmanager
def _change(label):
    prepare_bundled(label)
    root = _root(label)
    if not (root/"roster.json").is_file():
        raise ValueError("此任务尚未初始化模型")
    with lease(root):
        data = _manifest(label)
        yield root, data
        atomic_write(root / "roster.json", encode(data).encode())


def publish(label, tier, step, payload, parameters, source):
    """Publication can be safely completed twice after a crash."""
    if tier not in NAMES:
        raise ValueError("未知档位")
    with _change(label) as (root, data):
        old = data["candidates"][tier]
        if old["parameters"] != parameters or old["step"] > step:
            raise ValueError("参数量不匹配或试图发布过期权重")
        if old["step"] == step:
            if old["sha256"] != sha256(payload).hexdigest():
                raise ValueError("同一步已有不同权重")
            return _resolve(root, tier, old)
        new = save_file(root, tier, step, payload, parameters, source, True)
        data["candidates"][tier] = new
    return _resolve(root, tier, new)


def promote(label, tier, expected_old_sha, expected_new_sha, evidence):
    if tier not in NAMES or not isinstance(evidence, dict) or evidence.get("passed") is not True:
        raise ValueError("缺少通过晋级的实测依据")
    with _change(label) as (root, data):
        old = data["champions"][tier]
        candidate = data["candidates"][tier]
        _resolve(root, tier, candidate)
        _resolve(root, tier, old)
        if old["sha256"] == expected_new_sha:
            return _resolve(root, tier, old)
        if (old["sha256"] != expected_old_sha or candidate["sha256"] != expected_new_sha
                or candidate["step"] <= old["step"]):
            raise RuntimeError("对手或候选已变化，须使用当前权重重新挑战")
        new = dict(candidate, experimental=False)
        data["champions"][tier] = new
        data["candidates"][tier] = new
        data["events"].append(dict(action="promote", time=time.time(), tier=tier,
                                   before=old, after=new, evidence=evidence))
    return _resolve(root, tier, new)


def rollback(label, tier):
    if tier not in NAMES:
        raise ValueError("未知档位")
    with _change(label) as (root, data):
        old = data["champions"][tier]
        event = next((e for e in reversed(data["events"]) if e["tier"] == tier and
                     e["action"] == "promote" and e["after"]["sha256"] == old["sha256"]), None)
        if not event:
            raise ValueError("已处于初始版本")
        new = event["before"]
        _resolve(root, tier, new)
        data["champions"][tier] = new
        if data["candidates"][tier]["sha256"] == old["sha256"]:
            data["candidates"][tier]["experimental"] = True
        data["events"].append(dict(action="rollback", time=time.time(), tier=tier, before=old, after=new))
    return _resolve(root, tier, new)
