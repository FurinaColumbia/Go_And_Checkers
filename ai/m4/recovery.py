"""Midgame, comeback and multi-turn tactical exercises for a mixed branch."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import subprocess

import numpy as np
import torch
import torch.nn.functional as F

from ..m3.store import encode


def build(source, first, minimum):
    records=[dict(id=i,held=((i-first)//8)%6==0,actions=json.loads(row)["actions"])
             for i,row in source.db.execute("SELECT id,record FROM games WHERE id>=? ORDER BY id",(first,))]
    if not records or len(records)!=source.status()["done"]-first:
        raise ValueError("专项训练源棋谱不完整")
    def generate(group):
        data=encode(dict(games=group,maxTurns=source.config["maxTurns"],minimum=minimum)).encode()
        return subprocess.check_output(["node",str(Path(__file__).with_name("recovery_data.js"))],input=data)
    with ThreadPoolExecutor(max_workers=6) as workers:
        blob=b"".join(workers.map(generate,[records[i:i+32] for i in range(0,len(records),32)]))
    f=8+14*121
    rows=np.frombuffer(blob,dtype="<f4").reshape(-1,f+3*1281)
    out=io.BytesIO()
    np.savez_compressed(out,games=rows[:,0].astype(int),held=rows[:,1].astype(bool),
                       kind=rows[:,2].astype(int),turn=rows[:,3],side=rows[:,4],margin=rows[:,5],
                       winner=rows[:,6],played=rows[:,7].astype(int),x=rows[:,8:f].reshape(-1,14,121),
                       mask=rows[:,f:f+1281].astype(bool),good=rows[:,f+1281:f+2562].astype(bool),
                       bad=rows[:,f+2562:].astype(bool))
    exercises=Recovery(io.BytesIO(out.getvalue()))
    print("训练与诊断题数",[(len(a),len(b)) for a,b in zip(exercises.train,exercises.held)],
          "其中落后并最终取胜的训练题",len(exercises.won),flush=True)
    return out.getvalue()


class Recovery:
    def __init__(self,stream):
        with np.load(stream,allow_pickle=False) as d:
            self.x,self.mask,self.good,self.bad=[d[k] for k in ("x","mask","good","bad")]
            kind,held,side,turn,margin,winner,games=[d[k] for k in
                ("kind","held","side","turn","margin","winner","games")]
        self.train=[np.flatnonzero((kind==k)&~held) for k in range(3)]
        self.held=[np.flatnonzero((kind==k)&held) for k in range(3)]
        self.won=np.flatnonzero((kind==1)&~held&(side==winner))
        if (not all(a.size for a in self.train+self.held+[self.won]) or
                np.intersect1d(games[held],games[~held]).size or
                np.any((kind==0)&((turn<60)|(turn>=180)|(side!=2))) or np.any((kind==1)&(margin>-5)) or
                not self.good.any(1).all() or np.any(self.good & self.bad) or
                np.any((self.good|self.bad)&~self.mask) or np.any(self.good[:,1279]) or
                not np.array_equal(self.bad.any(1),kind==2)):
            raise ValueError("中盘、反击或保气题缺失，或棋局划分与动作掩码不一致")

    def loss(self,learner):
        rng=learner.rng
        k=max(1,learner.cfg["batch"]//16)
        white,counter,defense=self.train
        ids=np.concatenate([rng.choice(white,2*k),rng.choice(counter,k),
                            rng.choice(self.won,k),rng.choice(defense,2*k)])
        t=rng.integers(12,size=len(ids))
        points=learner.replay.point_map[t]
        actions=learner.replay.action_map[t]
        x=torch.from_numpy(np.take_along_axis(self.x[ids],points[:,None,:],axis=2)).to(learner.device)
        legal,good,bad=(torch.from_numpy(np.take_along_axis(a[ids],actions,axis=1)).to(learner.device)
                        for a in (self.mask,self.good,self.bad))
        logits,_=learner.net(x,auxiliary=False)
        positive=logits.masked_fill(~good,-1.e9)
        mass=torch.logsumexp(logits.masked_fill(~legal,-1.e9),1)-torch.logsumexp(positive,1)
        danger=logits[4*k:].masked_fill(~bad[4*k:],-1.e9)
        gap=danger.amax(1)-positive[4*k:].amax(1).detach()
        # Push down the provably bad line without forcing a unique defense.
        return (.17*mass[:2*k].mean()+.13*mass[2*k:4*k].mean()+
                .06*mass[4*k:].mean()+.31*F.softplus(gap+1.65).mean())

    def probe(self,learner):
        result={}
        for tag,rows in zip(("whiteMid","counter","trap"),self.held):
            right=bad=errors=0
            for start in range(0,len(rows),96):
                ids=rows[start:start+96]
                pred=learner.predict(self.x[ids])[:,:1281]
                chosen=np.where(self.mask[ids],pred,-np.inf).argmax(1)
                right+=int(self.good[ids,chosen].sum())
                if tag=="trap":
                    bad+=int(self.bad[ids,chosen].sum())
                    danger=np.where(self.bad[ids],pred,-np.inf).max(1)
                    safe=np.where(self.good[ids],pred,-np.inf).max(1)
                    errors+=int((danger>=safe).sum())
            result[tag+"Cases"]=len(rows)
            result[tag+"Top"]=right
            if tag=="trap":
                result.update(trapBad=bad,trapErrors=errors)
        return result
