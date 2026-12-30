"""A short disposable Terra fork exercises real history and both resume phases."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai.m3 import store as api
from ai.m3.store import Store, directory, encode, lease
from ai.m3.train import configure, topology, torch
from ai.m3.model import Network
from ai.m5.transfer import transfer,check
from ai.m5.train import train
from ai.m5.setup import digest_history
from ai.m5.report import verify

class M5(unittest.TestCase):
    def test_transfer_and_gradient(self):
        configure("cpu")
        torch.manual_seed(98)
        t=topology()
        a,b=Network(t,"Luna"),Network(t,"Terra")
        original=copy.deepcopy(a.state_dict())
        transfer(a,b)
        x=torch.rand((8,14,121))
        result=check(a,b,x,torch.ones((len(x),1281),dtype=torch.bool))
        self.assertEqual(result["different"],0)
        sum(v.square().mean() for v in b(x)).backward()
        self.assertGreater(float(b.local.weight.grad[:,64:].abs().sum()),0)
        self.assertGreater(float(b.blocks[-1][1].norm.weight.grad.abs().sum()),0)
        for k,v in a.state_dict().items():
            self.assertTrue(torch.equal(original[k],v))

    @unittest.skipUnless((directory("Terra-M5-01")/"run.sqlite").exists(),"needs real M5 assets")
    def test_mixed_resume(self):
        with Store("Terra-M5-01") as source:
            path=source.path
            cfg=copy.deepcopy(source.config)
            data=source.db.execute("SELECT * FROM history ORDER BY id DESC LIMIT 8").fetchall()[::-1]
        starts=json.loads((path/"starts.json").read_bytes())
        by_colour=[[s for s in starts if s["side"]==c and 108<=s["turn"]<=111] for c in (1,2)]
        subset=[by_colour[i%2][i//2] for i in range(8)]
        raw=encode(subset).encode()
        cfg.update(actors=8,games=8,batch=32,window=8,simulations=4,maxTurns=114)
        cfg["starts"].update(previousSimulations=2,count=8)
        cfg["practice"]["files"]["starts.json"]=hashlib.sha256(raw).hexdigest()
        cfg["m5"].update(warm=2,steps=2,historyGames=8,history=digest_history(data))
        def run(name,boundary):
            calls=0
            def stop():
                nonlocal calls
                calls+=1
                return calls==boundary
            with Store(name) as store,lease(store.path):
                store.begin()
                train(store,2,"cpu",120,stop,lambda _:None)
                return store.load()[:2]
        with tempfile.TemporaryDirectory() as tmp,patch.object(api,"ROOT",Path(tmp)):
            for name in ("a","b"):
                with Store(name,cfg) as store:
                    for f in list(cfg["practice"]["files"])+["Terra-step0.pt"]:
                        if f!="starts.json":
                            shutil.copyfile(path/f,store.path/f)
                    (store.path/"starts.json").write_bytes(raw)
                    with store.db:
                        store.db.execute("CREATE TABLE history(id INTEGER PRIMARY KEY,record TEXT,samples BLOB)")
                        store.db.executemany("INSERT INTO history VALUES(?,?,?)",data)
            run("a",-1)
            p,_=run("b",2)
            self.assertEqual(p["updates"],1)
            p,live=run("b",3)
            self.assertEqual(len(live),8)
            self.assertEqual(p["current"],8)
            run("b",-1)
            with Store("a") as a,Store("b") as b:
                self.assertEqual([tuple(r) for r in a.db.execute("SELECT * FROM games")],
                                 [tuple(r) for r in b.db.execute("SELECT * FROM games")])
                for store in [a,b]:
                    verify(store)
                    self.assertEqual(store.status()["updates"],4)
                def net(s):
                    return torch.load(s.path/"Terra.pt",map_location="cpu",weights_only=True)["net"]
                left,right=net(a),net(b)
                self.assertTrue(all(torch.equal(left[k],right[k]) for k in left))


if __name__=="__main__":
    unittest.main()

