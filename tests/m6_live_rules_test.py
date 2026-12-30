"""CPU-only end-to-end checks for the two human-play rule versions."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.m6.serving import Inference, InvalidRequest

PASS, STOP = 1279, 1280
TRAP = [0, 1, 118, 3, 119, 4, 60, 5]
ROUTE = [1, 0, 4, 120, 5, 118, 18, 115, 52, 116, 42, 60]


class LiveRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Inference(kind="initial", device="cpu")
        cls.addClassCleanup(cls.engine.close)

    def move(self, actions, fmt="chiqi/2", limit=300, **extra):
        r = dict(format=fmt, maxTurns=limit, actions=actions, **extra)
        request = dict(tier="Luna", level="fast", record=r, sha256=self.engine.roster["Luna"]["sha256"])
        data = self.engine.move(request)
        self.assertEqual(data["simulations"], 8)
        self.assertEqual(r["format"], fmt)
        return json.loads(json.dumps(data, allow_nan=False))

    def test_strict_protocol_and_illegal_replay(self):
        for extra in (dict(resigned=2), dict(assessment={}), dict(autoResign=True),
                      dict(rules="classic"), dict(board=[]), dict(fmt="chiqi/3"),
                      dict(fmt=[]), dict(limit=1001)):
            with self.subTest(extra=extra), self.assertRaises(InvalidRequest) as result:
                self.move([], **extra)
            self.assertEqual(result.exception.status, 400)
        for actions in ([60, 60], [PASS, PASS], [STOP], ROUTE+[971, PASS]):
            with self.assertRaises(InvalidRequest) as result:
                self.move(actions)
            self.assertEqual(result.exception.status, 422)

    def test_two_versions_with_opposite_winners(self):
        # Dead A1 flips a 5:4 Black win to 4:6 White. One additional stone
        # keeps that reversal but switches the party offered the final pass.
        winning = self.move(TRAP+[PASS])
        self.assertEqual(winning["actions"], [PASS])
        self.assertEqual(set(winning["assessment"]), {"value", "chosen"})
        self.assertTrue(-1 <= winning["assessment"]["value"] <= 1)
        self.assertEqual(winning["assessment"]["chosen"], 1)
        self.assertNotIn(PASS, self.move(TRAP+[PASS], fmt="chiqi/1")["actions"])
        classic = self.move(TRAP+[6, PASS], fmt="chiqi/1")
        self.assertEqual(classic["actions"], [PASS])
        self.assertNotIn("assessment", classic)
        for actions in (TRAP, TRAP+[6, PASS]):
            self.assertNotIn(PASS, self.move(actions)["actions"])

    def test_evidence_is_only_the_first_decision(self):
        def bias(tier, x):
            y = np.full((len(x), 1282), -100., np.float32)
            for i, p in enumerate(x):
                action = 866 if p[10, 31] else 776 if p[10, 9] else 971
                y[i, action] = 100.
                y[i, -1] = .25 if p[10].any() else -.875
            return y

        with patch.object(self.engine, "_predict", bias):
            result = self.move(ROUTE)
            self.assertEqual(result["actions"], [971, 866, 776])
            self.assertEqual(result["assessment"]["value"], -.875)
            self.assertTrue(-1 <= result["assessment"]["chosen"] <= 1)
            self.assertNotIn("assessment", self.move(ROUTE+[971]))

    def test_last_hand_override_and_partial_jump(self):
        def bias(tier, x):
            y = np.full((len(x), 1282), -100., np.float32)
            y[:, [PASS, STOP]] = 100.
            y[:, -1] = -.875
            return y

        with patch.object(self.engine, "_predict", bias):
            changed = self.move(ROUTE, limit=13)
            self.assertEqual(changed["actions"], [2])
            self.assertNotIn("assessment", changed)
            jumped = self.move(ROUTE+[971], limit=13)
            self.assertEqual(jumped["actions"], [866, 776])
            self.assertNotIn("assessment", jumped)


if __name__ == "__main__":
    unittest.main()
