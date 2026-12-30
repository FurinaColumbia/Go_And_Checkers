"""Exercise fresh-install, optimizer, in-game and publish recovery with real networks."""
from contextlib import ExitStack
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai.m3 import store
from ai.m3.train import torch
from ai.m6 import registry, state, training, schedule, release
from ai.m6.verify import verify

LABEL=registry.DEFAULT


class Checkpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix="m6-")
        root=Path(cls.temp.name)
        cls.bundle=release.BUNDLE
        if not (cls.bundle/"manifest.json").is_file():
            cls.bundle=root/"test_bundle"
            release.export(LABEL,cls.bundle)
        cls.ctx=ExitStack()
        cls.ctx.enter_context(patch.object(release,"BUNDLE",cls.bundle))
        cls.ctx.enter_context(patch.object(store,"ROOT",root/"runs"))
        # For routine CPU regression, score just the 104 rescue positions.
        # The full battery adds several minutes per copy without updating weights.
        if not os.getenv("CHIQI_M6_FULL_PROBES"):
            cls.ctx.enter_context(patch.object(training.Student,"probe",lambda learner: learner.rescues.probe(learner)))
        registry.load_roster()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()
        cls.temp.cleanup()

    def test_deploy_only_when_missing(self):
        root=store.directory(LABEL)
        source=release.validate(self.bundle)
        self.assertGreaterEqual(len(source["files"]),19)
        first=(root/"models"/"roster.json").read_bytes()
        self.assertFalse(release.deploy(LABEL))
        self.assertEqual(first,(root/"models"/"roster.json").read_bytes())
        self.assertFalse((root/"academy.sqlite").exists())
        self.assertEqual(registry.load_roster(LABEL,"candidates"),registry.training_seed(LABEL))
        self.assertTrue((root/"assets"/"seed.zip").is_file())
        with self.assertRaises(ValueError):
            release.deploy("../M6")

    def test_balanced_schedule(self):
        cfg=state.initial_config()
        self.assertEqual((cfg["maxTurns"],cfg["rules"]),(160,"rescue"))
        self.assertEqual(schedule.search_config(0,cfg)["rules"],"rescue")
        starts=json.loads((store.directory(LABEL)/"assets"/"starts.json").read_bytes())
        seen=set()
        for cycle in range(4):
            starts_this_cycle=schedule.games(cycle,starts,cfg)
            for side in (1,2):
                for group in ("empty","even","lead","trail"):
                    matching=[q for q in starts_this_cycle if 1+q["id"]%2==side and
                              q.get("start",{}).get("group","empty")==group]
                    self.assertEqual(len(matching),4)
                    for g in matching:
                        if group=="empty":
                            self.assertFalse(g["actions"])
                            continue
                        q=g["start"]
                        self.assertEqual(q["side"],side)
                        self.assertLessEqual(q["turn"],136)
                        self.assertNotIn(q["key"],seen)
                        seen.add(q["key"])
        self.assertEqual(len(seen),96)
        with self.assertRaises(ValueError):
            state.initial_config(actors=10)
        with self.assertRaises(ValueError):
            state.initial_config(rules="unknown")
        legacy=dict(cfg,maxTurns=300)
        del legacy["rules"]
        self.assertNotIn("rules",schedule.search_config(0,legacy))
        self.assertEqual(schedule.games(0,starts,legacy),schedule.games(0,starts,dict(legacy,rules="classic")))
        self.assertFalse(any(g.get("start") for g in schedule.games(0,starts,dict(legacy,maxTurns=160))))

    def test_review_flag_change_before_first_start(self):
        # A fresh installation may run a real challenge before its first
        # local training. Only the flag changes on an immutable candidate.
        label="m6-before-first"
        release.deploy(label)
        root=store.directory(label)
        with registry._change(label) as (_,roster):
            q=roster["candidates"]["Luna"]
            q["experimental"]=not q["experimental"]
        state.create(label,state.initial_config())
        with state.connection(label) as db:
            _,p,_=state.load(db,label)
            self.assertEqual(p["updates"]["Luna"],q["step"])
        self.assertTrue((root/"academy.sqlite").is_file())
        label="m6-reject-drift"
        release.deploy(label)
        with registry._change(label) as (_,roster):
            roster["candidates"]["Terra"]["step"]+=1
        with self.assertRaisesRegex(ValueError,"独立候选"):
            state.create(label,state.initial_config())

    def compare(self,a,b):
        if torch.is_tensor(a):
            self.assertTrue(torch.equal(a,b))
        elif isinstance(a,dict):
            self.assertEqual(set(a),set(b))
            for k in a:
                self.compare(a[k],b[k])
        elif isinstance(a,(list,tuple)):
            for q,r in zip(a,b,strict=True):
                self.compare(q,r)
        else:
            self.assertEqual(a,b)

    def test_recovery_and_proof(self):
        # Train two isolated copies from the same seed, one with several interruptions.
        cfg=state.initial_config(warm=2,steps=2,cycles=1,maxTurns=5,simulations=3,actors=8,batch=16,window=16)
        def run(label,workers=2,**kw):
            training.train(label,workers=workers,device="cpu",log=lambda _:None,**kw)
        a,b="m6-first","m6-second"
        for label in (a,b):
            self.assertTrue(release.deploy(label))
        run(a,new=cfg)
        base=verify(a,workers=2,lessons=False)
        self.assertEqual((base["games"],base["decisions"]),(32,160))
        checks=iter((False,True))
        run(b,new=cfg,stop=lambda:next(checks))
        first=state.status(b)
        self.assertEqual(first["status"],"paused")
        self.assertEqual(first["progress"]["pending"],1)
        self.assertEqual(first["progress"]["updates"]["Luna"],registry.training_seed(b)["Luna"]["step"]+1)
        self.assertEqual(verify(b,lessons=False)["games"],0)
        original=registry.publish
        def interrupt(*args,**kwargs):
            original(*args,**kwargs)
            raise InterruptedError("simulated exit after roster change")
        with patch.object(training,"publish",interrupt),self.assertRaises(InterruptedError):
            run(b)
        self.assertEqual(state.status(b)["status"],"interrupted")
        self.assertEqual(verify(b,lessons=False)["phase"],"publish")
        events=[]
        progress=iter((False,False,True))
        run(b,workers=1,on_publish=events.append,stop=lambda:len(events)==4 and next(progress))
        mid=state.status(b)
        self.assertEqual((mid["progress"]["phase"],mid["progress"]["current"]),("play",16))
        self.assertEqual(verify(b,lessons=False)["activeDecisions"],16)
        checks=iter((False,False,False,False,True))
        run(b,workers=3,stop=lambda:next(checks))
        saving=state.status(b)["progress"]
        self.assertEqual((saving["phase"],saving["done"],saving["pending"]),("update",8,1))
        self.assertEqual(verify(b,lessons=False)["games"],8)
        run(b)
        other=verify(b,lessons=False)
        self.assertEqual(base,other)
        self.assertEqual(state.status(a)["progress"]["evaluations"],state.status(b)["progress"]["evaluations"])
        self.assertEqual(state.status(b)["status"],"complete")
        for t in registry.NAMES:
            with state.connection(a) as db1,state.connection(b) as db2:
                def obj(db):
                    buf=state.state_for(db,t,other["steps"][t])
                    return torch.load(io.BytesIO(buf),weights_only=True,map_location="cpu")
                self.compare(obj(db1),obj(db2))
        with self.assertRaises(ValueError):
            run(b,new=cfg)
        run(b,add=1,stop=lambda:True)
        again=state.status(b)
        self.assertEqual((again["config"]["cycles"],again["progress"]["done"]),(2,32))
        self.assertEqual(verify(b,lessons=False)["games"],32)
        with state.connection(b) as db,db:
            body,raw=db.execute("SELECT record,samples FROM games WHERE id=0").fetchone()
            g=json.loads(body)
            g["margin"]+=1
            value=store.encode(g)
            db.execute("UPDATE games SET record=?,digest=? WHERE id=0",(value,sha256(value.encode()+raw).hexdigest()))
        with self.assertRaisesRegex(RuntimeError,"Training labels differ"):
            verify(b,lessons=False)


if __name__=="__main__":
    unittest.main()
