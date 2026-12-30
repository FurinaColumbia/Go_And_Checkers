"""Small tests for the identities and links in the public M6 match archive."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.m6.archive import check_lineup, check_pair, public_notes
from ai.m6.archive160 import names
from ai.m6.registry import NAMES


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.initial = {
            name: dict(tier=name, parameters=100+i, step=1, sha256=str(i)*64)
            for i, name in enumerate(NAMES)
        }
        self.current = {
            name: dict(model, step=513, sha256=str(i+4)*64, experimental=False)
            for i, (name, model) in enumerate(self.initial.items())
        }

    def test_challenge_requires_official_four_controls(self):
        models = {name: dict(model, experimental=True) for name, model in self.current.items()}
        models.update({name+"-old": model for name, model in self.initial.items()})
        plan = dict(models=models, tier="all", skipped={}, dryRun=False)
        check_lineup("challenge", plan, self.current, self.initial)
        for change in [dict(dryRun=True), dict(tier="Terra"), dict(skipped={"Luna":"skipped"})]:
            with self.assertRaises(ValueError):
                check_lineup("challenge", dict(plan, **change), self.current, self.initial)
        for tier in NAMES:
            entry = models.pop(tier+"-old")
            with self.assertRaises(ValueError):
                check_lineup("challenge", plan, self.current, self.initial)
            models[tier+"-old"] = self.current[tier]
            with self.assertRaises(ValueError):
                check_lineup("challenge", plan, self.current, self.initial)
            models[tier+"-old"] = entry

    def test_no_promotion_from_the_pretraining_comparison(self):
        models = dict(self.current)
        models.update({t+"-old":self.initial[t] for t in NAMES})
        plan = dict(models=models,tier="all",skipped={},dryRun=True)
        check_lineup("control",plan,self.current,self.initial)
        with self.assertRaises(ValueError):
            check_lineup("control",dict(plan,dryRun=False),self.current,self.initial)
        with self.assertRaises(ValueError):
            check_lineup("control",plan,self.current,self.current)
        files,proofs = names("round-160","challenge-160","control-160")
        self.assertIn("league/control-160/report.html",files)
        self.assertTrue(all(path.startswith("league/challenge-160/") for path in proofs))
        for bad in ("challenge-160","../my-control"):
            with self.assertRaises(ValueError):
                names("round-160","challenge-160",bad)

    def test_exam_and_round_do_not_accept_the_wrong_seats(self):
        plan = dict(models=self.current.copy(), kind="candidates")
        check_lineup("round", plan, self.current, self.initial)
        plan["models"]["Terra"] = self.initial["Terra"]
        with self.assertRaises(ValueError):
            check_lineup("round", plan, self.current, self.initial)
        plan["models"] = self.current.copy()
        for name in ("Luna", "Terra"):
            plan["models"][name+"-initial"] = self.initial[name]
        check_lineup("exam", plan, self.current, self.initial)
        plan["models"]["Terra-initial"] = self.current["Terra"]
        with self.assertRaises(ValueError):
            check_lineup("exam", plan, self.current, self.initial)

    def test_shipped_question_link(self):
        link = public_notes("与上级目录的 bank53.json 拼接复盘。")
        self.assertIn("(../../../bundle/diagnostics/bank53.json)", link)
        self.assertEqual(link, public_notes(link))

    def test_shorter_trial_only_changes_the_turn_limit_and_name(self):
        long = dict(maxTurns=300,name="long",seed=42,groups=[[1,2,3,4]],simulations=32,models=self.current)
        short = dict(long,maxTurns=200,name="short")
        check_pair(long,short)
        for key,value in (("seed",43),("groups",[[4,3,2,1]]),("models",self.initial),("maxTurns",201)):
            with self.assertRaises(ValueError):
                check_pair(long,dict(short,**{key:value}))


if __name__ == "__main__":
    unittest.main()
