"""Small deterministic CPU fixtures. No replay database or trained model is written."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ai.m3.learner import pack
from ai.m3.pool import Pool
from ai.m6.rescue_pool import RescuePool
from ai.m6.schedule import games, search_config
from ai.m6.verify import audit, samples


def config(limit, visits=2):
    return search_config(0, dict(actors=8, seed=23, maxTurns=limit, simulations=visits, rules="rescue"))


def neutral(x, teachers):
    return np.zeros((len(x), 1282), np.float32)


def check(rows, cfg):
    data = dict(rows=rows, maxTurns=cfg["maxTurns"], simulations=cfg["simulations"])
    if "rules" in cfg:
        data["rules"] = cfg["rules"]
    return audit(**data)


def finish(pool, cfg):
    result = []
    for row, arrays in sorted(pool.finish(), key=lambda item: item[0]["id"]):
        raw = pack(arrays)
        samples(row, raw, cfg)
        result.append((row, raw))
    return result


class RescueActorTest(unittest.TestCase):
    def test_settled_result_removal_and_ownership(self):
        # Trap black A1. Black leads on the board, White wins after adjudication.
        actions = [0, 1, 118, 3, 119, 4, 60, 5]
        cfg = config(8)

        def play_sequence(x, teachers):
            predictions = np.full((len(x), 1282), -100., np.float32)
            for i, p in enumerate(x):
                turn = round((1-float(p[12, 0]))*8)
                predictions[i, actions[turn]] = 100.
                predictions[i, -1] = 0.
            return predictions

        with RescuePool(1) as p:
            p.reset([dict(id=0, actions=[], policies=[])], cfg)
            for n in range(8):
                self.assertEqual(p.turn(play_sequence), (int(n < 7), n+1))
            [(row, _)] = finish(p, cfg)
        self.assertEqual(row["actions"], actions)
        self.assertEqual(row["settlement"], dict(before=[5, 4], removed=[0], contested=False, unknown=0))
        summary = row["summary"]
        self.assertEqual((summary["blackScore"], summary["whiteScore"], summary["winner"]), (4, 6, 2))
        self.assertEqual(summary["whiteCaptures"], 0)
        self.assertEqual((row["value"], row["margin"], row["ownership"][0]), (-1, -2, -1))
        [stats] = check([row], cfg)
        self.assertEqual((stats["changedWinners"], stats["removedStones"]), (1, 1))
        with self.assertRaisesRegex(RuntimeError, "Training labels differ"):
            check([dict(row, margin=1)], cfg)
        with self.assertRaisesRegex(RuntimeError, "Settlement mismatch"):
            check([dict(row, summary=dict(summary, winner=1))], cfg)
        with self.assertRaisesRegex(RuntimeError, "Rescue adjudication"):
            check([dict(row, settlement=dict(row["settlement"], removed=[]))], cfg)

    def test_resume_with_different_worker_count(self):
        cfg = config(5, 3)
        opening = games(0, [], cfg)
        with RescuePool(1) as p:
            p.reset(opening, cfg)
            for _ in range(5):
                active, decisions = p.turn(neutral)
            self.assertEqual((active, decisions), (0, 40))
            expected = finish(p, cfg)
            count = p.evaluations
        with RescuePool(2) as p:
            p.reset(opening, cfg)
            p.turn(neutral)
            self.assertEqual(p.turn(neutral), (8, 16))
            saved = p.snapshot()
            partial = p.evaluations
            self.assertEqual(sum(q["active"] for q in check(saved, cfg)), 8)
        with RescuePool(3) as p:
            p.reset(saved, cfg)
            for _ in range(3):
                p.turn(neutral)
            self.assertEqual(finish(p, cfg), expected)
            self.assertEqual(partial+p.evaluations, count)
        self.assertEqual(len(check([row for row, _ in expected], cfg)), 8)

    def test_mid_jump_resume_with_unvisited_winning_line(self):
        # A saved test prefix partway through the last hand. Deliberately
        # prefer stopping. A genuine extra simulation must visit the win.
        actions = [1, 0, 4, 120, 5, 118, 18, 115, 52, 116, 42, 60, 971]
        fixture = dict(id=0, actions=actions, policies=[[a, 2] for a in actions],
                       rules="rescue", endplan=dict(line=[], remaining=4096))
        cfg = config(13)

        def prefer_stop(x, teachers):
            y = neutral(x, teachers)
            y[:, 1280] = 100.
            return y

        with RescuePool(1) as p:
            p.reset([fixture], cfg)
            self.assertEqual(p.turn(prefer_stop), (1, 14))
            saved = p.snapshot()
            self.assertEqual(saved[0]["actions"][-1], 866)
            self.assertEqual(saved[0]["endplan"]["line"], [776])
            self.assertEqual(saved[0]["policies"][-1], [866, 1, 1280, 1])
            self.assertEqual(check(saved, cfg), [dict(active=1)])
            self.assertEqual(p.turn(prefer_stop), (0, 15))
            expected = finish(p, cfg)
        with RescuePool(1) as p:
            p.reset(saved, cfg)
            self.assertEqual(p.turn(prefer_stop), (0, 15))
            self.assertEqual(finish(p, cfg), expected)
        [(row, _)] = expected
        self.assertEqual(row["actions"][-2:], [866, 776])
        self.assertEqual(row["summary"]["winner"], 1)
        self.assertEqual(check([row], cfg)[0]["longest"], 3)

    def test_160_turn_seats_and_historical_prefixes(self):
        cfg = config(160)
        starts = json.loads((ROOT/"ai/m6/bundle/assets/starts.json").read_bytes())
        opening = games(0, starts, cfg)
        seen = set()

        def track(x, teachers):
            seen.update(teachers)
            return neutral(x, teachers)

        with RescuePool(2) as p:
            p.reset(opening, cfg)
            self.assertEqual(p.turn(track), (8, 8))
            self.assertEqual(p.turn(track), (8, 16))
            saved = p.snapshot()
        self.assertEqual(seen, {0, 1})
        self.assertEqual(sum("start" in g for g in saved), 6)
        for i, (g, base) in enumerate(zip(saved, opening, strict=True)):
            self.assertEqual(g["actions"][:-2], base["actions"])
            self.assertEqual(len(g["policies"]), 2)
            self.assertEqual((g["teacher"], g["student"]), (0, 0) if i < 2 else (1, 1+i%2))
        self.assertEqual(len(check(saved, cfg)), 8)

    def test_unversioned_classic_archive(self):
        cfg = config(5)
        del cfg["rules"]
        opening = [dict(id=0, actions=[], policies=[])]
        with RescuePool(1) as p, self.assertRaises(ValueError):
            p.reset(opening, cfg)
        with Pool(1) as p:
            p.reset(opening, cfg)
            for _ in range(8):
                if not p.turn(neutral)[0]:
                    break
            [(row, _)] = finish(p, cfg)
        self.assertNotIn("rules", row)
        self.assertEqual(len(check([row], cfg)), 1)
        with self.assertRaisesRegex(RuntimeError, "rules do not match"):
            check([row], config(5))


if __name__ == "__main__":
    unittest.main()
