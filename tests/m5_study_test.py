"""Resume an inherited Terra during the new objectives and midway through a wave."""
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai.m3 import store as api
from ai.m3.store import Store, directory, encode
from ai.m3.train import torch
from ai.m5.train import train
from ai.m5.setup import digest_history
from ai.m5.study import Lessons


@unittest.skipUnless((directory("Terra-M5-02")/"lessons.npz").exists(),"requires M5-02 assets")
class Study(unittest.TestCase):
    def test_label_rejection(self):
        with np.load(directory("Terra-M5-02")/"lessons.npz") as z:
            d={k:z[k] for k in z.files}
        idx=np.flatnonzero(d["exact"])[0]
        a=np.flatnonzero(d["good"][idx])[0]
        d["targets"][idx,a]=-127
        buf=io.BytesIO()
        np.savez_compressed(buf,**d)
        with self.assertRaises(ValueError):
            Lessons(io.BytesIO(buf.getvalue()))

    def test_same_after_interruptions(self):
        self.resume_pair("Terra-M5-01","Terra-M5-02",912,109)

    @unittest.skipUnless((directory("Terra-M5-03")/"focus.npz").exists(),"requires M5-03")
    def test_focus_resume(self):
        self.resume_pair("Terra-M5-02","Terra-M5-03",1776,129)

    def resume_pair(self,parent,child,step,turn):
        with Store(parent) as src,Store(child) as s:
            cfg=copy.deepcopy(s.config)
            blob=src.load()[2]
            self.assertEqual(hashlib.sha256(blob).hexdigest(),cfg["lessons"]["checkpoint"])
            root=s.path
            records=[tuple(r) for r in s.db.execute("SELECT * FROM history ORDER BY id DESC LIMIT 8")][::-1]
        cfg.update(actors=8,window=8,batch=16,games=8,simulations=4,maxTurns=turn+5)
        cfg["starts"]["previousSimulations"]=2
        cfg["lessons"].update(focus=2)
        cfg["m5"].update(historyGames=8,history=digest_history(records),warm=step+2,steps=2)
        starts=json.loads((root/"starts.json").read_bytes())
        ordered=[[q for q in starts if q["side"]==side and turn<=q["turn"]<=turn+2] for side in (1,2)]
        subset=[ordered[i%2][i//2] for i in range(8)]
        raw=encode(subset).encode()
        cfg["practice"]["files"]["starts.json"]=hashlib.sha256(raw).hexdigest()
        def run(s,boundary=-1):
            ticks=0
            def stop():
                nonlocal ticks
                ticks+=1
                return ticks==boundary
            s.begin()
            train(s,2,"cpu",90,stop,lambda _:None)
            return s.load()
        def setup(name):
            with Store(name,cfg) as dst:
                for f in list(cfg["practice"]["files"])+["Terra-step0.pt"]:
                    if f!="starts.json":
                        shutil.copyfile(root/f,dst.path/f)
                (dst.path/"starts.json").write_bytes(raw)
                with dst.db:
                    dst.db.execute("CREATE TABLE history(id INTEGER PRIMARY KEY,record TEXT,samples BLOB)")
                    dst.db.executemany("INSERT INTO history VALUES(?,?,?)",records)
                p=dict(done=0,current=0,updates=step,decisions=0,round=0,active=0,pending=2,
                       phase="study",skipped=0,seconds=0.,evaluations=0,sums=[0.]*6,wave={},
                       limits=0,black=0,white=0,draws=0)
                dst.save(p,[],blob,"ready",[])
        with tempfile.TemporaryDirectory() as temp,patch.object(api,"ROOT",Path(temp)):
            setup("a")
            setup("b")
            with Store("a") as a,Store("b") as b:
                x,_,ba=run(a)
                q,_,_=run(b,2)
                self.assertEqual((q["updates"],q["pending"]),(step+1,1))
                q,active,_=run(b,3)
                self.assertEqual((q["updates"],q["current"],len(active)),(step+2,8,8))
                y,_,bb=run(b)
                self.assertEqual((x["updates"],y["updates"]),(step+4,step+4))
                def games(s):
                    return [tuple(r) for r in s.db.execute("SELECT * FROM games ORDER BY id")]
                self.assertEqual(games(a),games(b))
                def parse(raw):
                    return torch.load(io.BytesIO(raw),map_location="cpu",weights_only=True)
                state1,state2=parse(ba),parse(bb)
                self.assertEqual(state1["numpy"],state2["numpy"])
                for k in ("net","ema"):
                    self.assertTrue(all(torch.equal(w,state2[k][name]) for name,w in state1[k].items()))
                self.assertEqual(x["latest"]["pairedErrors"],y["latest"]["pairedErrors"])
                if cfg.get("focus53"):
                    for key in ("instantErrors","urgentErrors","whiteTrajectoryAgreement","rallyAgreement"):
                        self.assertEqual(x["latest"][key],y["latest"][key])
                    self.assertEqual(x["latest"]["whiteTrajectoryCases"],cfg["focus53"]["assets"]["held"]["white"])
                    self.assertNotEqual(x["latest"]["whiteTrajectoryCases"],x["latest"]["whiteMidCases"])


if __name__=="__main__":
    unittest.main()
