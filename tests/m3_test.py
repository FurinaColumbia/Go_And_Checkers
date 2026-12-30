"""Isolated reproducibility tests. Run with the project's training interpreter."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
tmp = None
if "--crash-child" not in sys.argv:
    tmp = tempfile.TemporaryDirectory(prefix="chiqi-m3-")
    os.environ["CHIQI_TRAINING"] = tmp.name

from ai.m3.store import Store, lease
from ai.m3.train import Learner, configure, topology, train
from ai.m3.report import verify
import torch
import numpy as np

DEVICE = os.environ.get("CHIQI_TEST_DEVICE", "cpu")
CONFIG = dict(games=16, actors=8, maxTurns=48, simulations=4, seed=71234, batch=32,
              reuse=1., lr=.0005, tier="Luna", window=12)


def execute(name, fresh, stopping):
    with Store(name, CONFIG if fresh else None) as store, lease(store.path):
        store.begin()
        return train(store, 2, DEVICE, .2, stopping, log=lambda _: None)


if "--crash-child" in sys.argv:
    # Exit our own isolated interpreter immediately after a committed snapshot.
    # No finally blocks, explicit unlock, model export or graceful pause.
    original = Store.save

    def abort_after_snapshot(self, progress, active, *args, **kwargs):
        original(self, progress, active, *args, **kwargs)
        if progress["current"] > 0 and active:
            os._exit(75)

    with patch.object(Store, "save", abort_after_snapshot):
        execute("interrupt", True, lambda: False)
    raise SystemExit("no active checkpoint")


class TrainingTest(unittest.TestCase):
    def test_crash_and_pause_resume(self):
        child = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--crash-child"],
                               cwd=BASE, timeout=180)
        self.assertEqual(child.returncode, 75)
        with Store("interrupt") as store:
            self.assertEqual(store.status()["status"], "interrupted")
            p, active, _ = store.load()
            self.assertEqual(p["current"], sum(len(g["actions"]) for g in active))
            self.assertGreater(p["current"], 0)
            with lease(store.path):
                with self.assertRaises(RuntimeError), lease(store.path):
                    pass
        # Stop in an optimization phase, with outstanding updates from a wave
        # that has already been inserted in the database.
        original = Learner.update
        steps = 0

        def count(learner):
            nonlocal steps
            result = original(learner)
            steps += result is not None
            return result

        with patch.object(Learner, "update", count):
            self.assertEqual(execute("interrupt", False, lambda: steps >= 3), "paused")
        with Store("interrupt") as s:
            p, active, _ = s.load()
            self.assertEqual((p["done"], p["updates"], active), (8, 3, []))
            self.assertGreater(p["pending"], 0)
        self.assertEqual(execute("interrupt", False, lambda: False), "complete")
        self.assertEqual(execute("control", True, lambda: False), "complete")
        with Store("interrupt") as a, Store("control") as b:
            verify(a)
            for query in ("SELECT * FROM games ORDER BY id", "SELECT * FROM metrics ORDER BY step"):
                self.assertEqual(a.db.execute(query).fetchall(), b.db.execute(query).fetchall())
            for key in ("updates", "decisions", "evaluations", "latest", "limits"):
                self.assertEqual(a.status()[key], b.status()[key])
            states = [torch.load(s.path/"Luna.pt", weights_only=True, map_location="cpu")
                      for s in (a,b)]
            for k, w in states[0]["net"].items():
                self.assertTrue(torch.equal(w, states[1]["net"][k]), k)
            # Include the very next replay draw and gradient step after load.
            def next_step(store):
                from ai.m3.learner import unpack
                learner = Learner(CONFIG, topology(), configure(DEVICE))
                progress, _, data = store.load()
                learner.restore(data)
                for row, compressed in store.replay_rows(progress["done"]):
                    learner.replay.add(row, unpack(compressed, len(row["actions"])))
                batch = learner.replay.sample(learner.rng, 8)
                return batch, learner.update(), learner.net.state_dict()
            x, loss, state = next_step(a)
            y, reference_loss, reference = next_step(b)
            for left, right in zip(x,y):
                np.testing.assert_array_equal(left, right)
            self.assertEqual(loss, reference_loss)
            self.assertTrue(all(torch.equal(w, reference[k]) for k,w in state.items()))

    def test_network_geometry_and_signs(self):
        from ai.m3.learner import Replay
        from ai.m3.model import Network
        info = topology()
        net = Network(info)
        self.assertEqual(sum(x.numel() for x in net.parameters()), 357330)
        for i, entry in enumerate(net.gather.view(-1,7)):
            self.assertEqual(int(entry[0]), i)
            self.assertEqual(sorted(int(k) for k in entry[1:] if k != 121), sorted(info["neighbors"][i]))
        replay = Replay(1, info)
        player = np.array([1,1,1,2])
        replay.add(dict(ownership=[1]*121, value=1, margin=20), (None,None,None,player))
        np.testing.assert_array_equal(replay.window[0][-1][:,0], [1,1,1,-1])
        self.assertTrue(np.all(replay.action_map[:,-2:] == [1279,1280]))


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        if tmp is not None:
            tmp.cleanup()
