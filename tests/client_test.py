import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.client import Chiqi


class BridgeTest(unittest.TestCase):
    def test_vectorized_batch_and_continuation(self):
        with Chiqi() as env:
            topology = env.call("topology")
            self.assertEqual(len(topology["actions"]), 1281)
            self.assertEqual(len(topology["symmetries"]), 12)
            reset = env.batch([dict(op="reset", slot=i) for i in range(8)])
            self.assertTrue(all(r["ok"] and len(r["result"]["legal"]) == 122 for r in reset))
            for action in (60, 61, 53, 120):
                env.call("step", action=action)
            jump = next(a["id"] for a in topology["actions"] if a["from"] == 60 and a["to"] == 62)
            mid = env.call("step", action=jump)
            self.assertFalse(mid["switched"])
            self.assertEqual(mid["chain"], [60, 62])
            self.assertEqual(mid["toPlay"], 1)
            env.call("fork", target=2)
            snapshot = env.call("snapshot")
            self.assertEqual(len(snapshot["actions"]), 5)
            self.assertTrue(env.call("step", 2, action=1280)["switched"])
            self.assertEqual(env.call("observe")["chain"], [60, 62])
            decisions = env.batch([dict(op="decide", slot=i, simulations=8) for i in (0, 1, 2)])
            self.assertIn(decisions[0]["result"]["action"], mid["legal"])
            self.assertEqual(sum(p["visits"] for p in decisions[1]["result"]["policy"]), 8)
            self.assertEqual(sum(env.call("observe", symmetry=3)["mask"]), len(mid["legal"]))
            with self.assertRaisesRegex(ValueError, "CHAIN_ONLY"):
                env.call("step", action=1279)
            self.assertEqual(env.call("snapshot"), snapshot)
        with Chiqi() as env:
            restored = env.call("restore", record=snapshot)
            self.assertEqual(restored["mask"], mid["mask"])
            self.assertEqual(restored["planes"], mid["planes"])
            env.call("step", action=1280)
            env.call("step", action=1279)
            end = env.call("step", action=1279)
            self.assertEqual(end["terminal"], "passes")
            self.assertEqual(sum(end["mask"]), 0)
            self.assertEqual(len(env.call("targets", player=1)["ownership"]), 121)


if __name__ == "__main__":
    unittest.main()
