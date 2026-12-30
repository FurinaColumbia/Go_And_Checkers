"""M4 branch integrity, EMA recovery, optional upgrade and promotion checks."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
temp = tempfile.TemporaryDirectory(prefix="chiqi-m4-")
os.environ["CHIQI_TRAINING"] = temp.name

from ai.m3.store import Store, lease
from ai.m3.train import make_learner, train, configure, torch
from ai.m3.report import verify
from ai.m4.branch import branch
from ai.m4.league import champion, decide
from ai.m4.learn import EndgameLearner

CONFIG = dict(games=12,actors=6,maxTurns=36,simulations=3,seed=71234,batch=32,
              reuse=1.,lr=.0005,tier="Luna",window=12)
DEVICE = os.environ.get("CHIQI_TEST_DEVICE","cpu")


def run(name, stopping=lambda:False, fresh=False):
    with Store(name,CONFIG if fresh else None) as store, lease(store.path):
        store.begin()
        return train(store,2,DEVICE,.2,stopping,lambda _:None)


class TestM4(unittest.TestCase):
    def test_retest_keeps_seeds_and_local_ids(self):
        from argparse import Namespace
        import numpy as np
        from ai.m4.league import paired_match, match
        class Predict:
            def predict(self,x):
                return np.zeros((len(x),1282),dtype=np.float32)
        players=[Predict(),Predict()]
        args=Namespace(fresh=False,with_retest=True,workers=2,pairs=2,simulations=3,defense=False)
        series=list(paired_match(CONFIG,players,args))
        self.assertEqual([r[0] for r in series],[False,True])
        self.assertNotEqual(series[0][1],series[1][1])
        for fresh,seed,games,rows in series:
            # Single match with no ID/seed override is the original protocol.
            plain=match(dict(maxTurns=CONFIG["maxTurns"],seed=seed,simulations=3),
                        players,games,1)
            self.assertEqual(rows,plain)
            self.assertEqual([g["id"] for g in rows],list(range(4)))
            self.assertEqual([g["color"] for g in rows],[1,2,1,2])

    def test_branch_pause_ema(self):
        self.assertEqual(run("base",fresh=True),"complete")
        with Store("base") as s:
            p,_,blob = s.load()
        for name in ("split","whole"):
            branch("base",name,12)
        with self.assertRaises(ValueError):
            branch("base","split",1)
        with Store("split") as s:
            self.assertEqual(s.config["m4"]["parentDigest"],hashlib.sha256(blob).hexdigest())
            self.assertEqual(s.load()[0]["updates"],p["updates"])
            self.assertEqual(champion(s),p["updates"])
        with Store("base") as s:
            self.assertEqual(s.load(),(p,[],blob))
        n=0
        def stop_in_game():
            nonlocal n
            n+=1
            return n==5
        self.assertEqual(run("split",stop_in_game),"paused")
        with Store("split") as s:
            self.assertTrue(s.load()[1])
        original = EndgameLearner.update
        steps = 0
        def update(learner):
            nonlocal steps
            result = original(learner)
            steps += result is not None
            return result
        with patch.object(EndgameLearner,"update",update):
            self.assertEqual(run("split",lambda:steps>=2),"paused")
        with Store("split") as s:
            self.assertGreater(s.load()[0]["pending"],0)
        for name in ("whole","split"):
            self.assertEqual(run(name),"complete")
        with Store("split") as a, Store("whole") as b:
            verify(a)
            for table in ("games","metrics"):
                sql = "SELECT * FROM "+table+" ORDER BY 1"
                self.assertEqual(a.db.execute(sql).fetchall(),b.db.execute(sql).fetchall())
            learners = []
            for s in (a,b):
                learner = make_learner(s.config,configure(DEVICE))
                learner.restore(s.load()[2])
                learners.append(learner)
                snapshot = torch.load(s.path/"Luna.pt",map_location=DEVICE,weights_only=True)
                self.assertTrue((s.path/f'Luna-step{snapshot["step"]}.pt').exists())
                for k,v in learner.ema.state_dict().items():
                    self.assertTrue(torch.equal(v,snapshot["net"][k]),k)
            for key in ("net","ema","actor"):
                left,right = [getattr(t,key) for t in learners]
                for k,v in left.state_dict().items():
                    self.assertTrue(torch.equal(v,right.state_dict()[k]),k)
            self.assertTrue(any(not torch.equal(x,y) for x,y in
                                zip(learners[0].ema.parameters(),learners[0].net.parameters())))
            with self.assertRaises(ValueError):
                a.extend(1,rank_pass=True)
            a.extend(1)
        self.assertEqual(run("split"),"complete")
        with Store("split") as s:
            self.assertEqual(s.status()["done"],25)
            with s.db:
                s.db.execute("UPDATE job SET version='tampered'")
            with self.assertRaises(RuntimeError):
                s.load()

    def test_promotion_requires_all_conditions(self):
        metric = dict(winTaken=90,winReplies=100,loseTaken=5,loseReplies=100)
        self.assertEqual(decide(metric,21,2,40,16),[])
        for spec in [(metric,21,1,40,16),(metric,12,0,20,16),(metric,40,0,40,8),
                     (dict(metric,winTaken=89),40,0,40,16),(dict(metric,loseTaken=6),40,0,40,16)]:
            self.assertTrue(decide(*spec))


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        temp.cleanup()
