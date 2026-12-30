"""Compare inference with the same inputs, alternating which network goes first."""
import argparse
from statistics import median
import time
import numpy as np
import torch
from .arena import player,destination
from ..m3.store import Store,encode,atomic_write
from ..m4.league import digest


def bench(label, step, device, repetitions=100, rounds=6):
    tiers=["Luna","Terra"]
    nets=[]
    hashes=[]
    for tier in tiers:
        with Store(tier+"-"+label) as store:
            nets.append(player(store,step,device))
            hashes.append(digest(store,step))
            if tier=="Luna":
                with np.load(store.path/"recovery.npz") as z:
                    x=z["x"][z["held"]].astype(np.float32)
    runs={}
    for n in [1,32]:
        for m in nets:
            for _ in range(15):
                m.predict(x[:n])
        samples=[[],[]]
        for j in range(rounds):
            batches=[x[(i*n)%(len(x)-n): (i*n)%(len(x)-n)+n] for i in range(repetitions)]
            for i in [j%2,1-j%2]:
                start=time.perf_counter()
                for a in batches:
                    # predict returns a host array, including device sync.
                    nets[i].predict(a)
                samples[i].append(1000*(time.perf_counter()-start)/repetitions)
        runs[n]=dict(ms=[median(r) for r in samples],samples=samples)
    data=dict(step=step,weights=hashes,device=torch.cuda.get_device_name() if device=="cuda" else "CPU",
              tiers=tiers,repetitions=repetitions,rounds=rounds,runs=runs)
    atomic_write(destination(label)/f"speed-{step}.json",encode(data).encode())
    print(data)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("step",type=int)
    p.add_argument("--label",default="M5-01")
    p.add_argument("--device",default="cuda",choices=["cuda","cpu"])
    bench(**vars(p.parse_args()))

