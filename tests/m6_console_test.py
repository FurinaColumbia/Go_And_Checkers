"""Local training-console contract. No training, model loads or real run directories."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.m3 import store
from ai.m6 import cli, league


def training_options(args):
    """Exercise the real CLI parser, stopping before it can open any job."""
    with patch.object(sys, "argv", ["train", *args]), patch.object(cli, "command") as dispatch:
        cli.main()
        dispatch.assert_called_once()
        return dispatch.call_args.args[0]


class TestConsoleCommands(unittest.TestCase):
    label = "Test_M6-160"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory(prefix="chiqi-console-")))
        stack.enter_context(patch.dict(os.environ, {
            "CHIQI_TRAINING": str(self.root), "CUDA_VISIBLE_DEVICES": "-1",
        }))
        stack.enter_context(patch.object(store, "ROOT", self.root))
        self.spawn = stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        from ai.m6.console import build_command
        self.build = build_command

    def tearDown(self):
        self.spawn.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [], "building argv must not create a run")

    def status(self, state="complete", events=(), label=None):
        return dict(label=self.label if label is None else label, state=state, events=list(events))

    def command(self, module, action, *, state="complete", label=None, events=(), **options):
        status = self.status(state, events, label)
        body = dict(label=status["label"], action=action, **options)
        argv = self.build(body, status)
        self.assertIsInstance(argv, list)
        self.assertTrue(all(isinstance(item, str) for item in argv))
        self.assertEqual(argv[:2], ["-m", "ai.m6."+module])
        self.assertEqual(argv.count("--label"), 1)
        self.assertEqual(argv[argv.index("--label")+1], status["label"])
        return argv[2:]

    def train(self, state, **options):
        return training_options(self.command("cli", "train", state=state, **options))

    def match(self, action, **options):
        args = league.parser().parse_args(self.command("league", action, **options))
        self.assertEqual(store.directory(args.name).parent, self.root)
        return args

    def reject(self, body, **state):
        with self.subTest(body=body, state=state), self.assertRaises(ValueError):
            self.build(body, self.status(**state))

    def test_new_training_and_complete_cycle_extension(self):
        new = self.train("new")
        self.assertEqual((new.mode, new.cycles, new.rules, new.max_turns), ("start", 1, "rescue", 160))
        self.assertEqual((new.warm, new.steps), (32, 96))
        new = self.train("new", cycles=100, workers=12, device="cpu")
        self.assertEqual((new.mode, new.cycles, new.device, new.workers), ("start", 100, "cpu", 12))
        resumed = self.train("complete")
        self.assertEqual((resumed.mode, resumed.add_cycles), ("resume", 1))
        resumed = self.train("complete", cycles=3, workers=1, device="cuda")
        self.assertEqual((resumed.mode, resumed.add_cycles, resumed.workers, resumed.device),
                         ("resume", 3, 1, "cuda"))

    def test_interruption_restores_original_plan_without_extending(self):
        for state in ("ready", "paused", "interrupted"):
            with self.subTest(state=state):
                # The form submits 1 even when its cycle field is hidden.
                args = self.train(state, cycles=1, workers=4, device="auto")
                self.assertEqual((args.mode, args.add_cycles, args.workers, args.device),
                                 ("resume", 0, 4, "auto"))
                self.assertFalse(hasattr(args, "cycles"))
                self.assertFalse(hasattr(args, "rules"))
                self.assertFalse(hasattr(args, "max_turns"))
        self.reject(dict(label=self.label, action="train"), state="running")
        self.reject(dict(label=self.label, action="train"), state="unknown")

    def test_play_only_opens_requested_model_group(self):
        for label in (self.label, "M6-160", "M6-01"):
            for kind in ("champions", "candidates", "initial"):
                with self.subTest(label=label, kind=kind):
                    args = self.command("server", "play", label=label, kind=kind)
                    self.assertEqual(args.count("--kind"), 1)
                    self.assertEqual(args[args.index("--kind")+1], kind)
                    self.assertEqual(args[args.index("--port")+1], "0")
        args = self.command("server", "play", device="cpu")
        self.assertEqual(args[args.index("--kind")+1], "champions")
        self.assertEqual(args[args.index("--device")+1], "cpu")

    def test_round_and_challenge_use_rescue_rules(self):
        args = self.match("round", workers=2, device="cpu")
        self.assertEqual((args.mode, args.workers, args.device, args.rules, args.max_turns),
                         ("round", 2, "cpu", "rescue", 160))
        self.assertEqual((args.kind, args.pairs, args.simulations), ("candidates", 10, 32))
        default = self.match("challenge")
        self.assertEqual((default.mode, default.tier, default.dry_run), ("challenge", "Astra", True))
        self.assertEqual((default.pairs, default.simulations), (20, 32))
        for tier in ("Luna", "Terra", "Sol", "Astra", "all"):
            for promote in (False, True):
                with self.subTest(tier=tier, promote=promote):
                    match = self.match("challenge", tier=tier, workers=3, device="cpu", promote=promote)
                    self.assertEqual((match.mode, match.tier, match.dry_run), ("challenge", tier, not promote))
                    self.assertEqual((match.workers, match.device, match.rules, match.max_turns),
                                     (3, "cpu", "rescue", 160))
                    if promote:
                        self.assertGreaterEqual(match.pairs, 20)
                        self.assertGreaterEqual(match.simulations, 16)

    def test_resume_match_restricts_names_to_unfinished_events(self):
        paused = dict(name="arena-01", mode="challenge", phase="paused")
        done = dict(name="arena-02", mode="round", phase="complete")
        events = [paused, done]
        resumed = self.match("resumeMatch", name=paused["name"], events=events)
        self.assertEqual((resumed.mode, resumed.name), ("resume", paused["name"]))
        self.assertFalse(hasattr(resumed, "max_turns"))
        self.assertFalse(hasattr(resumed, "dry_run"))
        for phase in ("ready", "running", "judging"):
            event = dict(name="round-03", mode="round", phase=phase)
            resumed = self.match("resumeMatch", name=event["name"], events=[event])
            self.assertEqual((resumed.mode, resumed.name), ("resume", event["name"]))
        for name in ("absent", "arena-02", "", "../arena-01", None):
            self.reject(dict(label=self.label, action="resumeMatch", name=name), events=events)
        for name in ("../arena-01", "--help", "NUL"):
            self.reject(dict(label=self.label, action="resumeMatch", name=name), events=[dict(paused, name=name)])

    def test_denies_writes_to_historical_line(self):
        events = [dict(name="old", mode="challenge", phase="paused")]
        for body in (dict(action="train"), dict(action="round"), dict(action="challenge"),
                     dict(action="challenge", promote=True),
                     dict(action="resumeMatch", name="old")):
            self.reject(dict(label="M6-01", **body), label="M6-01", events=events)
        # The same Windows directory can be addressed with a different case.
        self.reject(dict(label="m6-01", action="train"), label="m6-01")

    def test_rejects_non_objects_unknown_fields_and_label_confusion(self):
        body = dict(label=self.label, action="train")
        for invalid in (None, [], "train", {}, dict(label=self.label), dict(action="train"),
                        dict(body, action="shell"), dict(body, action=[]),
                        dict(body, argv=["--max-turns", "300"]), dict(body, executable="other"),
                        dict(body, maxTurns=300), dict(body, rules="classic"),
                        dict(label=self.label, action="challenge", pairs=1)):
            self.reject(invalid)
        self.reject(body, label="other")
        for label in ("", "CON", "../outside", "A/B", "A\\B", "A B", "a&b", "--help", "a"*65):
            self.reject(dict(body, label=label), label=label)

    def test_numeric_types_bounds_and_fixed_choices(self):
        for action in ("train", "round", "challenge"):
            body = dict(label=self.label, action=action)
            for workers in (0, 13, True, 1.0, "2", [], None):
                self.reject(dict(body, workers=workers))
            for device in ("gpu", "cpu --workers 4", [], None):
                self.reject(dict(body, device=device))
        for cycles in (0, 101, False, True, 2.5, "3", None):
            self.reject(dict(label=self.label, action="train", cycles=cycles), state="new")
        for promote in ("false", "true", 0, 1, [], None):
            self.reject(dict(label=self.label, action="challenge", promote=promote))
        for tier in ("luna", "other", "--help", [], None):
            self.reject(dict(label=self.label, action="challenge", tier=tier))
        for kind in ("latest", "unknown", [], None):
            self.reject(dict(label=self.label, action="play", kind=kind))


if __name__ == "__main__":
    unittest.main()
