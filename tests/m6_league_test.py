"""M6 evaluation: independent data, color pairing, safety gates and real CPU smoke tests.

Run with CHIQI_M6_BROWSER=1 to exercise the saved offline reports in Chromium.
"""
from contextlib import closing
from hashlib import sha256
from itertools import combinations, count
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.m3 import store
from ai.m6 import league, league_logic as logic, league_v2 as rescue, registry

LABEL = registry.DEFAULT
registry.prepare_bundled(LABEL)


def qualifying_plan():
    return dict(format=logic.FORMAT, mode="challenge", pairs=20, simulations=16, maxTurns=300, dryRun=False,
                models={"Luna": dict(step=2, sha256="a"), "Luna-old": dict(step=1, sha256="b")})


def probe():
    return dict(winReplies=979, winTaken=882, loseReplies=241, loseTaken=12)


def groups():
    return [dict(games=40, black=20, white=20, score=.55, wins=22, draws=0,
                 losses=18, passes=12, limits=28) for _ in range(2)]


class TestScoring(unittest.TestCase):
    def test_inherit_published_training_prefixes_but_not_match_results(self):
        local=[[1,2,3,5]]
        with tempfile.TemporaryDirectory() as tmp,patch.object(league,"HERE",Path(tmp)),\
                patch.object(league,"training_prefixes",return_value=local):
            for i,name in enumerate(("results","results160")):
                root=Path(tmp)/name
                path="league/round-test/excluded.json"
                out=root/path
                out.parent.mkdir(parents=True)
                raw=json.dumps(local+[[5+i,4,2,0]]).encode()
                out.write_bytes(raw)
                info=dict(round="round-test",files={path:sha256(raw).hexdigest()})
                (root/"index.json").write_text(json.dumps(info),encoding="utf8")
            self.assertEqual(league.excluded_openings("fresh",True),local+[[5,4,2,0],[6,4,2,0]])
            self.assertEqual(league.excluded_openings("original",False),local)
            out.write_bytes(b"[]")
            with self.assertRaisesRegex(ValueError,"排除清单"):
                league.excluded_openings("fresh",True)

    def test_play_length_can_change_without_moving_the_qualification_gate(self):
        def parse(args):
            return league.parser().parse_args(args.split())
        for mode in ("round", "challenge"):
            args = parse(mode+" --name games")
            self.assertEqual((args.label, args.max_turns, args.rules), ("M6-160", 160, "rescue"))
            args = parse(mode+" --name history --rules classic --label M6-01")
            self.assertEqual((args.label, args.max_turns, args.rules), ("M6-01", 300, "classic"))
            self.assertEqual(parse(mode+" --name control --max-turns 200").max_turns, 200)
        self.assertTrue(logic.gate(dict(qualifying_plan(),maxTurns=200), "Luna", groups(), probe()))

    def test_separate_protocols_keep_the_same_evidence_bar(self):
        old = qualifying_plan()
        v2 = dict(old, format=rescue.FORMAT, rules="rescue", maxTurns=160, autoResign=False, finalBudget=4096)
        self.assertIs(league.protocol(old), logic)
        self.assertIs(league.protocol(v2), rescue)
        self.assertNotEqual(logic.signature(), rescue.signature())
        self.assertTrue(logic.gate(v2, "Luna", groups(), probe()))
        self.assertTrue(rescue.gate(old, "Luna", groups(), probe()))
        for change in [dict(rules="classic"), dict(autoResign=True), dict(finalBudget=4095),
                       dict(format=logic.FORMAT)]:
            with self.assertRaises(ValueError):
                league.protocol(dict(v2, **change))
        for changes in [dict(maxTurns=300), dict(maxTurns=159), dict(simulations=15),
                        dict(pairs=19), dict(autoResign=True), dict(finalBudget=4097)]:
            self.assertTrue(rescue.gate(dict(v2, **changes), "Luna", groups(), probe()))
        for rules, plan in [(logic, old), (rescue, v2)]:
            self.assertEqual(rules.gate(plan, "Luna", groups(), probe()), [])
            self.assertTrue(rules.gate(plan, "Luna", groups()[:1], probe()))
            for change in [dict(winTaken=881), dict(loseTaken=13), dict(loseReplies=240), dict(winReplies=978)]:
                self.assertTrue(rules.gate(plan, "Luna", groups(), dict(probe(), **change)))
            for i in range(2):
                for change in [dict(score=.525, wins=21, losses=19), dict(black=19), dict(passes=13)]:
                    sets = groups()
                    sets[i].update(**change)
                    self.assertTrue(rules.gate(plan, "Luna", sets, probe()))

    def test_last_turn_settlement_and_mid_chain_checkpoint(self):
        import numpy as np

        class Biased:
            def predict(self, x, owners, ids):
                y = np.zeros((len(x), 1282), np.float32)
                y[:, [5, 1280]] = 100.
                return y

        def fixture(actions, turns):
            groups = [dict(seed=1, positions=[dict(index=1, actions=actions[:4])])]
            plan = dict(mode="round", groups=groups, maxTurns=turns, simulations=2, finalBudget=4096,
                        fixtures=[["Luna", "Terra"]])
            rows = logic.schedule(plan)
            for row in rows:
                row["actions"] = actions.copy()
            return plan, rows

        def reject(row, limit, why):
            payload = dict(rows=[row], maxTurns=limit, finalBudget=4096)
            proc = subprocess.run(["node", str(logic.HERE/"league_v2_check.js")],
                                  input=json.dumps(payload).encode(), capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(why, proc.stderr.decode())

        Batch = rescue.batch_type()
        plan, rows = fixture([0, 1, 118, 3, 119, 4, 60], 8)
        with Batch(plan, Biased(), rows, 1) as batch:
            batch.tick()
            self.assertFalse(batch.live)
        for row in rows:
            self.assertEqual(row["actions"][-1], 5)
            self.assertEqual(row["settlement"], dict(before=[5, 4], removed=[0], unknown=0, contested=False))
            self.assertEqual(row["summary"], dict(turns=8, reason="limit", blackCaptures=0, whiteCaptures=0,
                                                   blackScore=4, whiteScore=6, neutral=111, winner=2))
        self.assertEqual(rescue.audit(plan, rows, True)[0]["white120"], 2)
        reject(dict(rows[0], settlement=dict(rows[0]["settlement"], removed=[])), 8, "settlement mismatch")
        reject(dict(rows[0], actions=rows[0]["actions"]+[1279], summary=None), 160, "Voluntary losing pass")

        plan, rows = fixture([60, 59, 61, 62, 1279, 1279], 6)
        for row in rows:
            row.update(summary=dict(turns=6, reason="passes", blackCaptures=0, whiteCaptures=0,
                                    blackScore=2, whiteScore=2, neutral=117, winner=0),
                       settlement=dict(before=[2, 2], removed=[], contested=False, unknown=0))
        self.assertEqual(sum(rescue.audit(plan, rows, True)[0]["passes"]), 1)

        # One last-turn hop already played. The network wants to stop, but
        # the fixed-budget review can find a complete two-hop winning line.
        plan, rows = fixture([1, 0, 4, 120, 5, 118, 18, 115, 52, 116, 42, 60, 971], 13)
        for row in rows:
            row["endplan"] = dict(line=[], remaining=4096)
        with Batch(plan, Biased(), rows, 1) as batch:
            batch.tick()
            saved = json.loads(json.dumps(rows))
            self.assertEqual(saved[0]["endplan"]["line"], [776])
            self.assertLess(saved[0]["endplan"]["remaining"], 4096)
            count = batch.tick()
        rescue.audit(plan, saved)
        reject(dict(saved[0], endplan=None), 13, "Missing or invalid final-turn continuation")
        reject(dict(saved[0], endplan=dict(line=[776], remaining=4097)), 13, "Missing or invalid final-turn continuation")
        with Batch(plan, Biased(), saved, 2) as restored:
            self.assertEqual(restored.tick(), count)
        self.assertEqual(saved, rows)
        self.assertEqual(saved[0]["actions"][-2:], [866, 776])
        self.assertNotIn("endplan", saved[0])
        rescue.audit(plan, saved, True)

    def test_genuine_double_pass_precedes_limit_even_on_last_turn(self):
        for limit, tail, reason in [(6, [1279, 1279], "passes"), (300, [1279, 1279], "passes"),
                                    (6, [47, 48], "limit")]:
            n = 2 if reason == "passes" else 3
            fields = dict(turns=6, reason=reason, blackCaptures=0, whiteCaptures=0, blackScore=n,
                          whiteScore=n, neutral=121-2*n, winner=0)
            row = dict(id=1, actions=[60, 59, 61, 62, *tail], summary=fields)
            result = logic.js("audit", dict(maxTurns=limit, rows=[row]))[0]
            self.assertEqual(sum(result["passes"]), int(reason == "passes"))

    def test_two_distinct_qualification_groups(self):
        plan = qualifying_plan()

        def reasons(judge=plan, sets=None, reply=None):
            return logic.gate(judge, "Luna", groups() if sets is None else sets,
                              probe() if reply is None else reply)

        self.assertEqual(reasons(), [])
        self.assertTrue(reasons(sets=groups()[:1]))
        for field, value in [("pairs", 19), ("simulations", 15), ("maxTurns", 299)]:
            self.assertTrue(reasons(dict(plan, **{field: value})))
        for k in [0, 1]:
            sets = groups()
            sets[1-k].update(score=1, wins=40, losses=0)
            sets[k].update(score=.5375, wins=21, draws=1)
            self.assertTrue(reasons(sets=sets))
            sets[k].update(score=.55, wins=22, draws=0)
            sets[k]["white"] = 19
            self.assertTrue(reasons(sets=sets))
        for field in ("wins", "draws", "losses", "passes", "limits"):
            sets = groups()
            sets[0][field] += 1
            self.assertTrue(reasons(sets=sets))
        for field, value in [("winTaken", 881), ("loseTaken", 13), ("winReplies", 978), ("loseReplies", 240),
                             ("winTaken", 980), ("loseTaken", -1)]:
            self.assertTrue(reasons(reply=dict(probe(), **{field: value})))
        plan["models"]["Luna"]["step"] = 1
        self.assertTrue(reasons())
        plan["models"]["Luna"].update(step=2, sha256="b")
        self.assertTrue(reasons())

    def test_sweeps_are_finite_and_centered(self):
        fixtures = list(combinations(registry.NAMES, 2))
        plan = dict(pairs=1, models=dict.fromkeys(registry.NAMES), fixtures=fixtures)
        rows = []
        for i, (a, b) in enumerate(fixtures):
            for c, (black, white) in enumerate([(a, b), (b, a)], 1):
                rows.append(dict(fixture=i, black=black, white=white,
                                 summary=dict(winner=c, blackScore=int(c == 1), whiteScore=int(c == 2), reason="passes")))
        ranked, matrix = logic.ratings(plan, rows)
        self.assertEqual(len(matrix), 6)
        self.assertEqual([s["wins"] for s in ranked], [6, 4, 2, 0])
        self.assertAlmostEqual(sum(s["elo"] for s in ranked), 6000)
        with self.assertRaises(ValueError):
            logic.ratings(plan, rows[:-1])

    def test_balanced_paired_decks_and_full_group_gate(self):
        plan = dict(qualifying_plan(), seed=99, fixtures=[["Luna", "Luna-old"]])
        plan.update(logic.make_groups(plan, []))
        rows = logic.schedule(plan)
        self.assertEqual(len(rows), 80)
        self.assertEqual(len({tuple(r["actions"]) for r in rows}), 40)
        for i, row in enumerate(rows):
            color = 1 if row["black"] == "Luna" else 2
            winner = color if i%40 < 22 else 3-color
            row["summary"] = dict(winner=winner, blackScore=int(winner == 1),
                                  whiteScore=int(winner == 2), reason="passes" if i%4 else "limit")

        def result():
            return logic.scorecard(plan, rows, {"Luna":probe()})["challenges"]["Luna"]

        self.assertTrue(result()["passed"])
        self.assertEqual(result()["endings"]["passes"]["games"], 60)
        self.assertEqual(result()["endings"]["limit"]["games"], 20)
        rows[0]["summary"]["winner"] = 2
        rows[-1]["summary"]["winner"] = 2
        self.assertEqual(result()["score"], .55)
        self.assertFalse(result()["passed"])
        rows[1]["actions"] = rows[2]["actions"]
        with self.assertRaises(ValueError):
            logic.audit(plan, rows, complete=True)

    def test_starts_and_committed_games_excluded_up_to_symmetry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, "ROOT", Path(tmp)):
            start = store.directory(LABEL)/"assets"
            start.mkdir(parents=True)
            config = dict(seeds=[100, 103], pairs=20, excluded=[])
            initial = logic.js("openings", config)
            a, b, c = [p["actions"] for p in initial["groups"][0]["positions"][:3]]
            # A half turn reverses all point ids on the 121-point star.
            league.write(start/"starts.json", [dict(actions=[120-n for n in a]), dict(actions=c)])
            with closing(sqlite3.connect(start.parent/"academy.sqlite")) as db:
                db.execute("create table games (record text)")
                for p in [b, c, [0], [1279], [b[2], b[1], b[0], b[3]]]:
                    db.execute("insert into games values (?)", (json.dumps(dict(actions=p)),))
                db.commit()
            blocked = logic.training_prefixes(LABEL)
            updated = logic.js("openings", dict(config, excluded=blocked))
            self.assertEqual(updated["excluded"], 3)
            self.assertEqual(updated["groups"][0]["positions"][0], initial["groups"][0]["positions"][3])
            self.assertEqual(len({tuple(p["actions"]) for g in updated["groups"] for p in g["positions"]}), 40)


@unittest.skipUnless((store.directory(LABEL)/"models"/"roster.json").is_file(), "requires M6 roster")
class TestLeague(unittest.TestCase):
    def setUp(self):
        # Copy only the four immutable initial snapshots. All publication,
        # rollback and league writes below are confined to the temporary root.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/LABEL
        self.models = self.root/"models"
        self.models.mkdir(parents=True)
        entries = registry.load_roster(LABEL, "initial")
        for entry in entries.values():
            shutil.copyfile(entry["path"], self.models/(entry["sha256"]+".pt"))
        registry.initialise(self.models, LABEL, registry.frozen(entries))
        source = store.directory(LABEL)/"assets"/"reply.npz"
        if source.exists():
            (self.root/"assets").mkdir()
            shutil.copyfile(source, self.root/"assets"/"reply.npz")
        redirect = patch.object(store, "ROOT", self.root.parent)
        redirect.start()
        self.addCleanup(redirect.stop)
        self.assertEqual(store.directory(LABEL), self.root)

    def candidate(self, number=1):
        from ai.m6.league_runtime import torch
        entry = registry.load_roster(LABEL, "initial")["Luna"]
        blob = torch.load(entry["path"], map_location="cpu", weights_only=True)
        blob["step"] += number
        buf = io.BytesIO()
        torch.save(blob, buf)
        return registry.publish(LABEL, "Luna", blob["step"], buf.getvalue(), entry["parameters"], "fixture")

    def command(self, cmd, **kwargs):
        args = league.parser().parse_args([*cmd.split(), "--label", LABEL])
        log = []
        league.run(args, log=log.append, **kwargs)
        return log

    def browser(self, name):
        if os.environ.get("CHIQI_M6_BROWSER") == "1":
            root = self.root/"league"/name
            v2 = league.read(root/"summary.json").get("rules") == "rescue"
            script = "m6_league_v2_browser.js" if v2 else "m6_league_browser.js"
            subprocess.run(["node", str(Path(__file__).with_name(script)), str(root/"report.html")], check=True)

    def test_unchanged_candidates_auto_skip(self):
        root = self.root/"league"/"skip"
        self.command("challenge --tier all --device cpu --name skip")
        self.command("verify --name skip")
        summary = league.read(root/"summary.json")
        self.assertEqual(summary["games"], 0)
        self.assertEqual(set(summary["skipped"]), set(registry.NAMES))
        self.assertFalse((root/"reply.npz").exists())
        self.browser("skip")

    def test_cpu_recovery_and_color_reversal(self):
        spec = "round --rules classic --kind candidates --device cpu --workers 2 --pairs 1 --simulations 2 --max-turns 12"
        root = self.root/"league"/"resume-here"
        ticks = count()
        self.command(spec+" --name resume-here", stopping=lambda: next(ticks) == 5)
        plan, state = league.load(root)
        self.assertNotIn("rules", plan)
        self.assertEqual(plan["code"], logic.signature())
        self.assertEqual(state["phase"], "paused")
        self.assertEqual([len(g["actions"]) for g in state["rows"]], [7]*12)
        self.command("verify --name resume-here")
        with self.assertRaises(ValueError):
            self.command("verify --name resume-here --replay")
        with self.assertRaises(ValueError):
            self.command(spec.replace("--pairs 1", "--pairs 2")+" --name resume-here")
        # An uninterrupted control on the same models should be bit identical.
        self.command(spec+" --name control")
        control = league.read(root.parent/"control"/"games.json")
        new = self.candidate()
        self.assertNotEqual(new["sha256"], plan["models"]["Luna"]["sha256"])
        self.command("resume --workers 1 --name resume-here")
        self.command("report --name resume-here")
        checkpoint = (root/"checkpoint.json").read_bytes()
        log = self.command("verify --name resume-here --replay")
        self.assertTrue(any("12/12" in s for s in log))
        self.assertEqual(checkpoint, (root/"checkpoint.json").read_bytes())
        games = league.read(root/"games.json")
        self.assertEqual(control, games)
        self.assertEqual(league.load(root)[0], plan)
        self.assertEqual(len(games["games"]), 12)
        for g, h in zip(games["games"][::2], games["games"][1::2], strict=True):
            self.assertEqual((g["black"], g["white"]), (h["white"], h["black"]))
            self.assertEqual(g["actions"][:4], h["actions"][:4])
            self.assertEqual(g["seed"], h["seed"])
        self.command("export --game 1 --name resume-here")
        record = league.read(root/"game-1.json")
        self.assertEqual(record, dict(format="chiqi/1", maxTurns=12, actions=games["games"][0]["actions"]))
        self.browser("resume-here")
        games["games"][0]["actions"][0] = 9999
        league.write(root/"games.json", games)
        with self.assertRaises(ValueError):
            self.command("verify --name resume-here")
        packet = league.read(root/"checkpoint.json")
        packet["data"]["rows"][0]["actions"][0] = 9999
        league.write(root/"checkpoint.json", packet)
        with self.assertRaises(RuntimeError):
            self.command("resume --name resume-here")

    def test_rescue_cpu_recovery_and_replay(self):
        root = self.root/"league"/"modern"
        spec = "round --name modern --kind candidates --device cpu --workers 2 --pairs 1 --simulations 2 --max-turns 8"
        ticks = count()
        self.command(spec, stopping=lambda: next(ticks) == 4)
        plan, state = league.load(root)
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(plan["code"], rescue.signature())
        self.assertEqual((plan["format"], plan["rules"], plan["autoResign"], plan["finalBudget"]),
                         (rescue.FORMAT, "rescue", False, 4096))
        with self.assertRaises(ValueError):
            self.command(spec+" --rules classic")
        for changes in [dict(code=logic.signature()), dict(autoResign=True), dict(finalBudget=2048)]:
            with self.assertRaises(ValueError):
                league.check_inputs(root, dict(plan, **changes))
        self.command("verify --name modern")
        self.command("resume --name modern --workers 1")
        self.command("verify --name modern --replay")
        self.command("report --name modern")
        games = league.read(root/"games.json")
        info = league.read(root/"summary.json")
        self.assertEqual((games["rules"], info["rules"], info["turns"]), ("rescue", "rescue", 8))
        self.assertTrue(all("settlement" in g for g in games["games"]))
        self.assertFalse(any("endplan" in g for g in games["games"]))
        self.command("export --name modern --game 1")
        self.assertEqual(league.read(root/"game-1.json"), dict(format="chiqi/2", maxTurns=8,
                                                               actions=games["games"][0]["actions"]))
        self.browser("modern")

    def test_raw_reply_probe_and_undersized_challenge(self):
        if not (self.root/"assets"/"reply.npz").exists():
            self.skipTest("requires the fixed reply split")
        self.candidate()
        registry_before = (self.models/"roster.json").read_bytes()
        root = self.root/"league"/"trial"
        spec = "challenge --tier all --name trial --pairs 1 --device cpu --workers 2 --simulations 2"
        self.command(spec)
        self.command("verify --name trial")
        summary = league.read(root/"summary.json")
        self.assertEqual((summary["rules"], summary["turns"], summary["autoResign"]), ("rescue", 160, False))
        result = summary["challenges"]["Luna"]
        self.assertEqual(result["decision"], "rejected")
        self.assertEqual(result["games"], 4)
        self.assertEqual(result["passes"]+result["limits"], 4)
        self.assertEqual(len(result["groups"]), 2)
        self.assertEqual(league.read(root/"audit.json")["uniqueOpenings"], 2)
        self.assertEqual(result["probe"]["winReplies"], 979)
        self.assertEqual(result["probe"]["loseReplies"], 241)
        self.assertFalse(result["passed"])
        self.assertEqual(set(summary["skipped"]), {"Terra", "Sol", "Astra"})
        self.assertEqual((self.models/"roster.json").read_bytes(), registry_before)
        self.browser("trial")
        (root/"reply.npz").write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            self.command("verify --name trial")

    def test_legacy_challenge_still_uses_300_and_original_replay(self):
        if not (self.root/"assets"/"reply.npz").exists():
            self.skipTest("requires the fixed reply split")
        self.candidate()
        root = self.root/"league"/"legacy"
        spec = "challenge --tier Luna --name legacy --rules classic --device cpu --workers 1 --pairs 1 --simulations 1"
        self.command(spec, stopping=lambda: True)
        plan, state = league.load(root)
        self.assertEqual(state["phase"], "paused")
        self.assertEqual((plan["maxTurns"], plan["code"]), (300, logic.signature()))
        self.assertNotIn("rules", plan)
        self.command("resume --name legacy")
        self.command("verify --name legacy --replay")
        report = league.read(root/"summary.json")
        self.assertNotIn("rules", report)
        self.assertEqual(report["challenges"]["Luna"]["decision"], "rejected")
        self.browser("legacy")

    def test_promotion_cas_recovery_and_rollback(self):
        # Exercise only the commit boundary using synthetic passing metrics.
        root = self.root/"league"/"commit"
        root.mkdir(parents=True)
        old = registry.load_roster()["Luna"]
        entry = self.candidate()
        plan = dict(qualifying_plan(), name="commit", label=LABEL,
                    models=registry.frozen({"Luna": entry, "Luna-old": old}))
        passed = dict(passed=True, games=80, groups=groups(), probe=probe())

        def commit(p=plan):
            return league.disposition(root, p, "Luna", passed, "test")

        self.assertEqual(commit(dict(plan, dryRun=True)), "dry")
        for p in [dict(plan, pairs=1), dict(plan, simulations=8), dict(plan, maxTurns=12)]:
            with self.assertRaises(ValueError):
                commit(p)
        self.assertEqual(registry.load_roster()["Luna"], old)
        self.assertEqual(commit(), "promoted")
        self.assertEqual(commit(), "promoted")
        self.assertEqual(len(league.read(self.models/"roster.json")["events"]), 1)
        self.assertEqual(registry.load_roster()["Luna"]["sha256"], entry["sha256"])
        self.assertEqual(registry.rollback(LABEL, "Luna"), old)
        self.assertEqual(commit(), "promoted")
        self.assertEqual(registry.load_roster()["Luna"], old)
        self.candidate(2)
        self.assertEqual(commit(dict(plan, name="retest")), "stale")
        self.assertEqual(registry.load_roster()["Luna"], old)


if __name__ == "__main__":
    unittest.main()
