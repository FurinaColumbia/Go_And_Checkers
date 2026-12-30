"""Read-only integration test against an installed mixed-training branch."""
import os
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai.m3.store import Store, directory
from ai.m3.train import configure, make_learner, torch
from ai.m3.learner import pack
from ai.m3.pool import Pool
import numpy as np

NAME=os.getenv("CHIQI_PRACTICE_RUN","Luna-M4-02")


@unittest.skipUnless((directory(NAME)/"run.sqlite").is_file(),"mixed job not installed")
class PracticeTest(unittest.TestCase):
    def test_routing_restoration_and_frozen_teachers(self):
        device=configure(os.getenv("CHIQI_TEST_DEVICE","cpu"))
        with Store(NAME) as store:
            with store.db:
                store.db.execute("BEGIN")
                _,_,blob=store.load()
            cfg=dict(store.config,maxTurns=24,simulations=2)
            learner=make_learner(cfg,device)
            learner.restore(blob)
            learner.prepare(store)
        waves=len(cfg["practice"]["schedule"])
        ids=[cfg["practice"]["start"]+b*cfg["actors"]+i for b in range(waves) for i in range(4)]
        games=[dict(id=i,actions=[],policies=[]) for i in ids]
        frozen={i:{k:v.clone() for k,v in net.state_dict().items()} for i,net in learner.teachers.items()}
        calls=[]
        def predict(x,owners):
            calls.append(list(owners))
            return learner.predict(x,owners)
        with Pool(2) as a:
            a.reset(games,cfg)
            for _ in range(5):
                a.turn(predict)
            snapshot=a.snapshot()
            for b in range(waves):
                teacher=cfg["practice"]["schedule"][b]
                self.assertEqual([g["teacher"] for g in snapshot[b*4:b*4+4]],[0,0,teacher,teacher])
                self.assertEqual([g["student"] for g in snapshot[b*4:b*4+4]],[0,0,1,2])
            self.assertEqual(set(calls[0]),{0,*learner.teachers})
            # All leaves, even opponent-to-play leaves, use the root actor.
            self.assertEqual(calls[0],calls[1])
            with Pool(2) as b:
                b.reset(snapshot,cfg)
                while a.turn(predict)[0]:
                    pass
                while b.turn(predict)[0]:
                    pass
                self.assertEqual(a.snapshot(),b.snapshot())
                left,right=list(a.finish()),list(b.finish())
                for (r,x),(s,y) in zip(left,right,strict=True):
                    self.assertEqual(r,s)
                    self.assertEqual(pack(x),pack(y))
                    learner.replay.add(r,x)
        # Ensure the two model groups actually have different logits.
        example=np.repeat(left[0][1][0][:1],1+len(learner.teachers),axis=0)
        output=predict(example,[0,*learner.teachers])
        self.assertFalse(np.array_equal(output[1],output[2]))
        # At the very start the new student can be identical to the frozen
        # incumbent. Distinct historical versions still have to disagree.
        self.assertTrue(any(not np.array_equal(output[0],y) for y in output[1:]))
        data=learner.serialize()
        # The saved mixed-precision scale can overflow on a different,
        # short artificial minibatch. Compare every retry as well as the
        # first successful update, using the same semantics as train().
        def one_step():
            scales=[]
            start=learner.scheduler.last_epoch
            for _ in range(12):
                prior=learner.scaler.get_scale()
                result=learner.update()
                scales.append(learner.scaler.get_scale())
                if result is not None:
                    self.assertEqual(learner.scheduler.last_epoch,start+1)
                    self.assertTrue(np.isfinite(result).all())
                    return scales,result
                self.assertTrue(learner.cuda)
                self.assertLess(scales[-1],prior)
                self.assertEqual(learner.scheduler.last_epoch,start)
            self.fail("No finite update")
        a=one_step()
        weights={k:v.clone() for k,v in learner.net.state_dict().items()}
        ema={k:v.clone() for k,v in learner.ema.state_dict().items()}
        learner.restore(data)
        self.assertEqual(a,one_step())
        for model,expected in [(learner.net,weights),(learner.ema,ema)]+[
                (t,frozen[i]) for i,t in learner.teachers.items()]:
            self.assertTrue(all(torch.equal(v,expected[k]) for k,v in model.state_dict().items()))
        self.assertTrue(all(not p.requires_grad for m in learner.teachers.values() for p in m.parameters()))


if __name__=="__main__":
    unittest.main()
