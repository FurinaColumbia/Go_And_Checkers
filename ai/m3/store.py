"""One FULL-synchronous SQLite transaction per recoverable training state."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

BASE = Path(__file__).resolve().parents[2]
ROOT = Path(os.getenv("CHIQI_TRAINING", BASE / "training-runs")).resolve()
TIERS = json.loads((BASE/"ai/model-tiers.json").read_text())


def version(config=None):
    files = ("engine/board.js", "engine/game.js", "engine/training.js", "ai/environment.js",
             "ai/symmetry.js", "ai/agents.js", "ai/model-tiers.json", "ai/m3/search.js",
             "ai/m3/actor.js", "ai/m3/model.py", "ai/m3/learner.py", "ai/m3/pool.py",
             "ai/m3/train.py")
    if config and config.get("m4"):
        files += ("ai/m4/search.js", "ai/m4/curriculum.js", "ai/m4/learn.py")
    if config and config.get("practice"):
        files += ("ai/m4/practice.js","ai/m4/drills.js","ai/m4/defense.js","ai/m4/practice.py",
                  "ai/m4/closing.js","ai/m4/tactics.js")
    if config and config.get("closing"):
        files += ("ai/m4/conversion.py","ai/m4/closing_data.js")
    if config and config.get("recovery"):
        files += ("ai/m4/recovery.py","ai/m4/recovery_data.js")
    if config and config.get("starts"):
        files += ("ai/m4/starts.py","ai/m4/starts.js")
    if config and config.get("m5"):
        files += ("ai/m5/train.py","ai/m5/transfer.py","ai/m5/learner.py","ai/m5/setup.py")
    if config and config.get("lessons"):
        files += ("ai/m5/study.py","ai/m5/continue_run.py")
    if config and config.get("focus53"):
        files += ("ai/m5/focus.py","ai/m5/branch53.py")
    key = hashlib.sha256()
    for name in files:
        key.update((BASE/name).read_text(encoding="utf8").encode())
    return key.hexdigest()


# Only this reviewed transition is compatible with the original M3 run.
# It adds opt-in search/loss/EMA hooks. The M3 path uses the unmodified
# PUCT, optimizer, sampling, RNG, and network. Never rewrite a parent digest.
M3_HOOKS = ("93d4b3d8bf2a81f70ceb2648673e2a29ebd0705e98f353d1b743816455ee56c1",
            "ec5c43c980de61f95403a31f02303a0a146aae74d8d588906d7f3bce4d87f00e")
# M4 pilot checkpoints keep their original loss unless explicitly upgraded
# at a completed wave. The added ranking branch requires rankFrom.
M4_RANKING = ("d4c3d1227c1c21d8b069752376a6706c79bbdd90073b408dd3aaec4429d311c6",
              "19133e45ef5b211bd2c9333372bfdf15a44e5b80aa993afd98178321a870781b")
# Mixed training adds routing only for jobs with a practice config. Older
# jobs must still match a reviewed fingerprint and never use those hooks.
M3_ROUTING = "7f64480c4bc91d21bca6b1e8c06eb79082e96a0be6670f5d69c74b785de97206"
M4_ROUTING = "9dae5870041c4dbea33304de0210f4720d8d2a7b023f342c7aad06038f9db4e3"
# The two extra training hooks are inactive on original mixed checkpoints.
# Accept only the exact reviewed pair, never a different closing curriculum.
MIXED_HOOKS = {
    "b404cd3c6ae2a4d947f5f1c0caa6554b693069e51d259a1a3ca3e0f9be826e86": {
        "de3341e36de7ae522902cac8900500e669540d9d04c62a766db601ad0e2e8846",
        "f778cec63e8efd11b87607c86957980bed7980b980bca51ca2eb7e7a73af98a2"},
    "277326de0ac941aa8dadd797e60c0c35671a150c204366d26ccc3efb14078286": {
        "7198e739075f6fc31aae57dafbe17c2d409be3a50f2c25c4646b4d28701f95e8"},
}
# Exact pre-restart versions. The prefix is empty and tracing is disabled
# for those jobs. No stored fingerprint is ever rewritten during load.
RESTART_HOOKS = {
    # M5-03 paused before its first probe. Only a diagnostic key changed
    # to avoid shadowing M4's whiteMidCases denominator.
    "1abc8d9dca258ced21f3257dff23c358b17a769c7ceb80f06283b9be5a70cc15":
        "6cd4a38241af2a6782322f7c04a87a03269347423d2f5713045ebd977d0421ca",
    # M5-02 does not activate the additional focus53 training or probe.
    "5ea517cce96f114fc15fc9299103c30eae8d2965cf1323e45d12fa194522cecc":
        "1daeddba31f3f7854641548cb8599b6d39fe17658140c1211c2a31b1e0d1b8e0",
    # M5-01 never dispatches to the lessons learner or the study phase.
    # Only this specific guarded train.py transition is compatible.
    "bbccbc2af657f620f9f4400fc4161f1a94c004202606fc731d46d22b66dc02ba":
        "5270488df0635ddb7c6c2f517393cdacf77121d1af0ac20372109ec1b5f1a062",
    # The first seeded wave was checkpointed before any sample packing.
    "e18481385d133634fffb39ecee26df85148583038df7d3df9c1c15b8e20a9537":
        "896d656759e72b61fd2aee2da6f18b2c8a3f5a73b4a5d4023989d7b14312789e",
    "152181cf862861ad48e2bd952c701e2f28648896b3d22eff9efb6b983be5c5bc": M3_ROUTING,
    "9903395b2f70fc9d5c8ce56d92fc999559c7113b7d9e357bab17a96afe7cdbbe": M4_ROUTING,
    "eda25c5a6d2fd68b5b4101320254ef2b4193913f5871b084650956aa19832dd3":
        "b404cd3c6ae2a4d947f5f1c0caa6554b693069e51d259a1a3ca3e0f9be826e86",
    "68bbc293f77e70975dc77d1e26431a29473d72aaafb3e9c5cc4971f3bbf3db12":
        "277326de0ac941aa8dadd797e60c0c35671a150c204366d26ccc3efb14078286",
    "0ca63e61ab160c78f39d25b5cb029b2600d72cc6cfbddc4e288f70a405b94e6f":
        "c44929f9006d412f733ae8e549a76cb0caaecbf502401c9e0d21492fc9910b82",
}


def directory(name):
    if not re.fullmatch(r"[\w-]{1,64}", name) or re.fullmatch(
            r"(?i)con|prn|nul|aux|com\d|lpt\d", name):
        raise ValueError("任务名称仅限文字、数字、短横线和下划线")
    return ROOT / name


def encode(item):
    return json.dumps(item, separators=(",", ":"), allow_nan=False)


def atomic_write(path, data):
    # Independent frozen evaluations can refresh the report concurrently.
    temp = path.with_suffix(path.suffix+f".{os.getpid()}.tmp")
    with temp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


@contextmanager
def lease(path):
    db = sqlite3.connect(path / "owner.sqlite", timeout=0)
    try:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("此任务正在运行") from exc
        yield
    finally:
        db.close()


class Store:
    def __init__(self, name, config=None, *, staging=None):
        self.name = name
        self.path = directory(name)
        if staging is not None:
            self.path = staging / self.path.name
        dbpath = self.path / "run.sqlite"
        if config is not None:
            if self.path.exists():
                raise ValueError("同名训练已存在，请选择继续或使用新任务名")
            self.path.mkdir(parents=True)
        elif not dbpath.is_file():
            raise ValueError("未找到训练任务 " + name)
        self.db = sqlite3.connect(dbpath, timeout=20)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=FULL")
        if config is not None:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                BEGIN IMMEDIATE;
                CREATE TABLE job(id INTEGER PRIMARY KEY CHECK(id=1), config TEXT, version TEXT,
                    status TEXT, pause INTEGER, updated REAL, progress TEXT, active TEXT,
                    weights BLOB, digest TEXT);
                CREATE TABLE games(id INTEGER PRIMARY KEY, step INTEGER, record TEXT, samples BLOB);
                CREATE TABLE metrics(step INTEGER PRIMARY KEY, body TEXT);
            """)
            self.db.execute("INSERT INTO job VALUES(1,?,?,'ready',0,?, '{}','[]',NULL,NULL)",
                            (encode(config), version(config), time.time()))
            self.db.commit()
        self.config = json.loads(self.db.execute("SELECT config FROM job").fetchone()[0])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    def status(self):
        row = self.db.execute("SELECT status,updated,progress FROM job").fetchone()
        status = row["status"]
        if status == "running":
            try:
                with lease(self.path):
                    status = "interrupted"
            except RuntimeError:
                pass
        return dict(name=self.name, status=status, updated=row["updated"],
                    config=self.config, **json.loads(row["progress"]))

    def begin(self):
        with self.db:
            self.db.execute("UPDATE job SET status='running', pause=0, updated=?", (time.time(),))

    def extend(self, additional, rank_pass=False):
        # The caller holds the training lease. Only a completed run may have
        # its target increased. All existing game IDs and updates stay fixed.
        p, active, _ = self.load()
        if self.status()["status"] != "complete" or active or p["pending"] or p["done"] != self.config["games"]:
            raise ValueError("只能给已完成的任务追加训练。未完成的任务请选择继续。")
        target = self.config["games"]+additional
        if additional <= 0 or target > 1000000 or self.config["window"] < min(target, self.config["actors"]):
            raise ValueError("追加量必须为正，总局数至多 100 万，经验池必须能容纳一批对局")
        cfg = dict(self.config, games=target)
        if rank_pass:
            if not cfg.get("m4") or "rankFrom" in cfg["m4"]:
                raise ValueError("仅首轮 M4 结束时需要切换一次停着排序训练")
            cfg["m4"] = dict(cfg["m4"],rankFrom=p["updates"])
            # Archive the complete pre-upgrade optimizer, RNG, EMA and weights.
            # This phase change is allowed only between completed waves.
            atomic_write(self.path/f'pre-ranking-step{p["updates"]}.pt',self.load()[2])
        with self.db:
            self.db.execute("UPDATE job SET config=?,status='paused',updated=?", (encode(cfg), time.time()))
            if rank_pass:
                self.db.execute("UPDATE job SET version=?", (version(cfg),))
        self.config = cfg

    def pause(self):
        with self.db:
            return self.db.execute("UPDATE job SET pause=1 WHERE status='running'").rowcount

    def pausing(self):
        return self.db.execute("SELECT pause FROM job").fetchone()[0] == 1

    def save(self, progress, active, weights, status, completed, metric=None):
        state, live = encode(progress), encode(active)
        digest = hashlib.sha256(weights).hexdigest()
        with self.db:
            self.db.executemany("INSERT INTO games VALUES(?,?,?,?)", completed)
            if metric:
                self.db.execute("INSERT INTO metrics VALUES(?,?)", (metric["step"], encode(metric)))
            self.db.execute("""UPDATE job SET progress=?, active=?, weights=?, digest=?, status=?,
                             updated=? WHERE id=1""",
                            (state, live, weights, digest, status, time.time()))

    def load(self):
        row = self.db.execute("SELECT * FROM job").fetchone()
        current = version(self.config)
        if row["version"]!=current:
            current=RESTART_HOOKS.get(current,current)
        compatible = False
        if not self.config.get("practice"):
            if self.config.get("m4"):
                old = M4_RANKING if "rankFrom" not in self.config["m4"] else M4_RANKING[1:]
                compatible = current==M4_ROUTING and row["version"] in old
            else:
                compatible = current==M3_ROUTING and row["version"] in M3_HOOKS
        elif not self.config.get("recovery"):
            compatible = row["version"] in MIXED_HOOKS.get(current,())
        if row["version"] != current and not compatible:
            raise RuntimeError("规则或学习代码版本已变动，请保留原目录并用匹配代码恢复")
        progress, active = json.loads(row["progress"]), json.loads(row["active"])
        blob = row["weights"]
        if blob is not None and hashlib.sha256(blob).hexdigest() != row["digest"]:
            raise RuntimeError("训练权重完整性检查失败")
        n = progress.get("done", 0)
        if self.db.execute("SELECT count(*) FROM games").fetchone()[0] != n or (
                [g["id"] for g in active] != list(range(n, n+len(active)))):
            raise RuntimeError("检查点的棋局编号不连续")
        return progress, active, blob

    def replay_rows(self, n):
        first = max(0, n-self.config["window"])
        for i, row in enumerate(self.db.execute(
                "SELECT * FROM games WHERE id>=? ORDER BY id", (first,)), first):
            if row["id"] != i:
                raise RuntimeError("经验池缺少对局")
            yield json.loads(row["record"]), row["samples"]

    def export(self, number):
        row = self.db.execute("SELECT record FROM games WHERE id=?", (number-1,)).fetchone()
        if row is None:
            raise ValueError("此局还未入库")
        path = self.path / f"game-{number}.json"
        data = dict(format="chiqi/1", maxTurns=self.config["maxTurns"],
                    actions=json.loads(row[0])["actions"])
        atomic_write(path, encode(data).encode())
        return path


def jobs():
    out = []
    for path in ROOT.glob("*/run.sqlite"):
        with Store(path.parent.name) as store:
            out.append(store.status())
    return sorted(out, key=lambda s: -s["updated"])
