"""Read-only regression checks for replaying true midgames and packing their suffixes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ai.m3.pool import Pool, ACTIONS
from ai.m3.store import Store, directory, encode
from ai.m3.learner import pack, unpack
from ai.m4.starts import catalog, new_game, sample_count

NAME=os.getenv("CHIQI_STARTS_RUN","Luna-M4-05")


@unittest.skipUnless((directory(NAME)/"starts.json").is_file(),"seeded branch not installed")
class StartTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with Store(NAME) as store:
            cls.cfg=store.config
            cls.starts=catalog(store)
        cls.first=cls.cfg["practice"]["start"]

    def test_cycle_and_holdouts(self):
        cfg=self.cfg
        count=cfg["actors"]
        seen=set()
        for wave,teacher in enumerate(cfg["practice"]["schedule"]):
            for j in range(count):
                g=new_game(cfg,self.starts,self.first+wave*count+j)
                if wave==cfg["starts"]["empty"]:
                    self.assertNotIn("start",g)
                    self.assertFalse(g["actions"])
                    continue
                start=g["start"]
                self.assertEqual(start["side"],1+j%2)
                self.assertEqual(start["offset"],len(g["actions"]))
                self.assertNotIn(start["source"],seen)
                self.assertNotEqual(((start["source"]-cfg["recovery"]["first"])//8)%6,0)
                seen.add(start["source"])
        self.assertIn(cfg["practice"]["step"],cfg["practice"]["schedule"])

    def test_snapshot_and_samples(self):
        cfg=self.cfg
        # Two games with the same turn number but different prefix lengths
        # share one batch. One is assigned a teacher, one is self-play.
        pairs={}
        for j in range(cfg["actors"]):
            g=new_game(cfg,self.starts,self.first+j)
            a=g["start"]
            for h in pairs.get(a["turn"],[]):
                if ((h["id"]-self.first)%8<2)!=(j%8<2) and a["offset"]!=len(h["actions"]):
                    games=[h,g]
                    break
            else:
                pairs.setdefault(a["turn"],[]).append(g)
                continue
            break
        else:
            self.fail("Missing mixed test pair")
        options=dict(cfg,maxTurns=a["turn"]+3)
        def uniform(x,owners):
            return np.zeros((len(x),ACTIONS+1),dtype="<f4")
        with Pool(1) as one,Pool(2) as two:
            one.reset(games,options)
            self.assertEqual(one.turn(uniform),(2,2))
            snap=one.snapshot()
            two.reset(snap,options)
            for pool in [one,two]:
                while pool.turn(uniform)[0]:
                    pass
            self.assertEqual(one.snapshot(),two.snapshot())
            left,right=list(one.finish()),list(two.finish())
        for (row,arrays),(other,copy) in zip(left,right,strict=True):
            self.assertEqual(row,other)
            self.assertEqual(pack(arrays),pack(copy))
            start=row["start"]
            n=sample_count(row)
            x,counts,mask,players=unpack(pack(arrays),n)
            self.assertEqual(players[0],start["side"])
            self.assertTrue((counts.sum(1)==cfg["simulations"]).all())
            self.assertTrue(counts[np.arange(n),row["actions"][start["offset"]:]].all())
            self.assertEqual(row["trace"]["roots"],n)
            self.assertGreaterEqual(row["trace"]["full"],row["trace"]["short"])
            script="""import { replay, encode } from './ai/environment.js'
import { readFileSync } from 'node:fs'
const [a,limit]=JSON.parse(readFileSync(0,'utf8'))
const obs=encode(replay(a,limit))
console.log(JSON.stringify([obs.planes.map(p=>[...p]),[...obs.mask]]))"""
            obs,legal=json.loads(subprocess.check_output(["node","--input-type=module","-e",script],
                cwd=ROOT,input=encode([row["actions"][:start["offset"]],options["maxTurns"]]).encode()))
            np.testing.assert_array_equal(x[0],obs)
            np.testing.assert_array_equal(mask[0],legal)

    def test_bad_start_refused(self):
        game=new_game(self.cfg,self.starts,self.first)
        game["start"]["behind"]+=1
        with self.assertRaisesRegex(RuntimeError,"Invalid disadvantage"):
            with Pool(1) as pool:
                pool.reset([game],self.cfg)


if __name__=="__main__":
    unittest.main()
