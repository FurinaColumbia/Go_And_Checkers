"""M6 diagnostic integration, with every write directed at a temporary root."""
from itertools import count
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.m3 import store
from ai.m6 import diagnose as d, diagnose_bank as bank, registry
from ai.m6.diagnose_scores import score_exam, score_games

LABEL = registry.DEFAULT
registry.prepare_bundled(LABEL)
ARCHIVE = (store.directory("M5-03")/"report.html").is_file()
PORTABLE = bank.path_for(LABEL).is_file()
ROSTER = (store.directory(LABEL)/"models"/"roster.json").is_file()


def invoke(text, **kwargs):
    log = []
    d.run(d.parser().parse_args(text.split()), log=log.append, **kwargs)
    return log


@unittest.skipUnless((PORTABLE or ARCHIVE) and (store.directory(LABEL)/"assets"/"medium.json").is_file()
                     and (store.directory(LABEL)/"assets"/"starts.json").is_file(),
                     "requires the training assets and independent diagnostic bank")
class TestHoldout(unittest.TestCase):
    def test_no_overlap_with_m6_starts_or_medium_training_examples(self):
        from ai.m5.mine import run
        data = bank.load(LABEL) if PORTABLE else bank.frozen_source()
        prefixes = [q["actions"] for kind in ("exam", "white", "restart") for q in data[kind]]
        # The same canonical player-relative representation over 12 symmetries
        # used when mining the new M6 starts and tactical training examples.
        keys = set(run("exclude", prefixes))
        self.assertEqual(len(keys), 1188)
        for file in ("starts.json", "medium.json"):
            rows = d.read(store.directory(LABEL)/"assets"/file)
            self.assertFalse(keys.intersection(q["key"] for q in rows))


@unittest.skipUnless(ARCHIVE, "source export checks run on the machine with the original M5 archives")
class TestSource(unittest.TestCase):
    def test_export_and_portability(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)/"diagnostics"/"bank53.json"
            with patch.object(bank, "path_for", return_value=target):
                invoke("export")
                data = bank.load(LABEL)
                self.assertEqual(bank.key(data), bank.BANK_HASH)
                self.assertEqual(len(data["exam"]), 1112)
                self.assertEqual(len(data["white"]), 40)
                self.assertEqual(len(data["restart"]), 36)
                self.assertEqual(sum(q["start"] <= -5 for q in data["white"]), 16)
                self.assertEqual(sum(q["color"] == 2 for q in data["restart"]), 23)
                source = target.read_text(encoding="utf8")
                for token in ("\\", "/", "file", "path", "origin", ".pt", "answers", "checkpoint"):
                    if token == "/":
                        self.assertNotIn(token, source.replace(bank.FORMAT, ""))
                    else:
                        self.assertNotIn(token, source)
                data["white"][0]["seed"] += 1
                d.write(target, data)
                with self.assertRaises(ValueError):
                    bank.load(LABEL)

    def test_archived_terra_1776_reproduces_prior_report(self):
        data = bank.frozen_source()
        prev = store.directory("M5-02")
        last = store.directory("M5-03")
        first = d.read(prev/"test-1776.json")
        second = d.read(last/"instant-1776.json")
        answers = first["answers"] + first["extended"] + second["answers"]
        fresh = d.check("answers", [dict(q=q, actions=v["actions"]) for q, v in
                                    zip(data["exam"], answers, strict=True)])
        stats = score_exam(data["exam"], fresh)
        self.assertEqual(stats["emergency"]["immediate"], 17)
        self.assertEqual(stats["threat"], dict(count=195, immediate=9, delayed=44))
        for k, n in dict(exact=443, distinct=420, optimal=371, pointsLost=174, critical=48,
                         secured=47, winPass=199, won=199, losePass=200, lost=0).items():
            self.assertEqual(stats[k], n)
        for tag, file in [("white", last/"white-1776.json"), ("restart", prev/"restart-Terra-1776-32.json")]:
            cases = data[tag]
            games = d.read(file)["games"]
            rows = d.check("games", [dict(q=q, actions=g["actions"][len(q["actions"]):], summary=g["summary"])
                                     for q, g in zip(cases, games, strict=True)])
            stats = score_games(cases, rows)
            if tag == "white":
                self.assertEqual((stats["wins"], stats["trailing"], stats["recovered"]), (15, 16, 3))
                self.assertAlmostEqual(stats["mid"], -9.85)
            else:
                self.assertEqual((stats["wins"], stats["white"], stats["whiteWins"]), (12, 23, 3))


@unittest.skipUnless((PORTABLE or ARCHIVE) and ROSTER, "requires the M6 package with the diagnostic bank")
class TestPortable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank = bank.load(LABEL) if PORTABLE else bank.frozen_source()
        cls.initial = registry.load_roster(LABEL, "initial")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)/LABEL
        self.root = self.base/"diagnostics"
        self.root.mkdir(parents=True)
        self.models = self.base/"models"
        self.models.mkdir()
        (self.base/"assets").mkdir()
        for entry in self.initial.values():
            shutil.copyfile(entry["path"], self.models/(entry["sha256"]+".pt"))
        for tag in bank.OPPONENTS:
            original = d.opponent_path(LABEL, tag)
            shutil.copyfile(original, self.base/"assets"/original.name)
        registry.initialise(self.models, LABEL, registry.frozen(self.initial))
        patcher = patch.object(store, "ROOT", self.base.parent)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(store.directory(LABEL), self.base)
        d.write(bank.path_for(LABEL), self.bank)

    def test_complete_six_model_plan_and_corrupt_checkpoint(self):
        root = self.root/"official"
        invoke("run --name official --device cpu", stopping=lambda:True)
        plan, state = d.read_job(root)
        self.assertEqual(list(plan["models"]), list(d.MODELS))
        self.assertEqual(len(plan["tasks"]), 18)
        self.assertEqual(plan["counts"], dict(exam=1112, white=40, restart=36))
        self.assertEqual(plan["simulations"], 32)
        self.assertEqual(plan["maxTurns"], 300)
        self.assertEqual(state["phase"], "paused")
        self.assertNotIn(str(self.base), (root/"manifest.json").read_text(encoding="utf8"))
        invoke("verify --name official")
        with self.assertRaises(ValueError):
            invoke("run --name official --sample 1")
        with self.assertRaises(ValueError):
            invoke("run --name invalid --only Luna")
        record = d.read(root/"checkpoint.json")
        record["data"]["decisions"] += 1
        d.write(root/"checkpoint.json", record)
        with self.assertRaises(ValueError):
            invoke("resume --name official")

    def test_32_search_actual_cpu_pause_and_resume(self):
        root = self.root/"small"
        ticks = count()
        invoke("run --name small --sample 1 --only Luna --workers 2 --device cpu",
               stopping=lambda:next(ticks)==2)
        initial_plan, state = d.read_job(root)
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(state["active"]["set"], "exam")
        self.assertGreater(state["decisions"], 0)
        invoke("verify --name small")
        # Publishing a later candidate cannot change the pinned comparison.
        from ai.m6.league_runtime import torch
        entry = registry.load_roster(LABEL)["Luna"]
        raw = torch.load(entry["path"], map_location="cpu", weights_only=True)
        raw["step"] += 1
        buf = io.BytesIO()
        torch.save(raw, buf)
        registry.publish(LABEL, "Luna", raw["step"], buf.getvalue(), entry["parameters"], "test")
        before = (self.models/"roster.json").read_bytes()
        ticks = count()
        invoke("resume --name small --workers 1", stopping=lambda:next(ticks)==14)
        plan, state = d.read_job(root)
        self.assertEqual(plan, initial_plan)
        self.assertEqual(state["active"]["set"], "white")
        self.assertGreater(len(state["active"]["rows"][0]["actions"]), len(self.bank["white"][0]["actions"]))
        invoke("verify --name small")
        invoke("resume --name small --workers 1")
        invoke("verify --name small")
        invoke("report --name small")
        self.assertEqual(before, (self.models/"roster.json").read_bytes())
        summary = d.read(root/"summary.json")
        self.assertEqual(summary["phase"], "complete")
        self.assertEqual(summary["completed"], 3)
        self.assertEqual(summary["models"]["Luna"]["step"], entry["step"])
        self.assertEqual(summary["results"]["Luna"]["exam"]["count"], 7)
        self.assertIn("小样本", (root/"summary.md").read_text(encoding="utf8"))
        for tag in ("white", "restart"):
            self.assertEqual(summary["results"]["Luna"][tag]["games"], 1)
            record = d.read(root/f"Luna-{tag}.json")["records"][0]
            self.assertIn(record["summary"]["reason"], ["passes", "limit"])
        damaged = d.read(root/"Luna-exam.json")
        damaged["records"][0]["actions"] = [99999]
        d.write(root/"Luna-exam.json", damaged)
        with self.assertRaises(ValueError):
            invoke("verify --name small")


if __name__ == "__main__":
    unittest.main()
