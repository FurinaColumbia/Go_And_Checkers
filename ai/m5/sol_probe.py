"""Cost and startup fidelity only. No optimizer steps or persistent Sol weights."""
import copy
import gc
import json
from statistics import median
import time
import numpy as np
import torch
import torch.nn.functional as F
from ..m3.learner import unpack
from ..m3.model import Network,TIERS
from ..m3.train import topology,configure
from ..m3.store import Store,encode,atomic_write
from ..m4.starts import sample_count
from ..m4.league import digest
from .study import ContinuingStudent
from .transfer import transfer,check
from .mine53 import ROOT


def measure(learner,net,repeats=6):
    # Repeat a real float16 forward and backward, without applying gradients.
    learner.net=copy.deepcopy(net).cuda()
    learner.cuda=True
    learner.device="cuda"
    learner.rng=np.random.default_rng(5303)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    times=[]
    for _ in range(repeats+2):
        torch.cuda.synchronize()
        start=time.perf_counter()
        x,pi,mask,y=[torch.from_numpy(a).cuda() for a in learner.replay.sample(learner.rng,learner.cfg["batch"])]
        learner.net.zero_grad(set_to_none=True)
        with torch.autocast(device_type="cuda",dtype=torch.float16):
            logits,v,m,o=learner.net(x)
            policy=-(pi*F.log_softmax(logits.masked_fill(~mask,-1.e9),1)).sum(1).mean()
            loss=policy+F.mse_loss(v,y[:,0])+.25*F.mse_loss(m,y[:,1])+.25*F.mse_loss(o,y[:,2:])+learner.endgame_loss()
        (loss*64).backward()
        torch.cuda.synchronize()
        times.append(1000*(time.perf_counter()-start))
        grads=[p.grad.abs().max() for p in learner.net.parameters() if p.grad is not None]
        if not torch.isfinite(loss) or not torch.stack(grads).isfinite().all():
            raise RuntimeError("梯度异常")
        del x,pi,mask,y,grads,loss,v,m,o,policy,logits
    peak=round(torch.cuda.max_memory_allocated()/1048576,1)
    learner.net.cpu()
    gc.collect()
    torch.cuda.empty_cache()
    return dict(ms=median(times[2:]),samples=times[2:],allocatedMiB=peak)


@torch.inference_mode()
def inference(actors,x,n=32):
    def predict(m,b):
        a=torch.as_tensor(b,dtype=torch.float16,device="cuda")
        logits,value=m(a,auxiliary=False)
        return torch.cat([logits,value[:,None]],1).cpu().numpy()
    for m in actors:
        for _ in range(12):
            predict(m,x[:n])
    times=[[],[]]
    for j in range(6):
        batches=[x[(i*n)%(len(x)-n):(i*n)%(len(x)-n)+n] for i in range(64)]
        for k in (j%2,1-j%2):
            start=time.perf_counter()
            for batch in batches:
                predict(actors[k],batch)
            times[k].append(1000*(time.perf_counter()-start)/len(batches))
    return [dict(ms=median(t),samples=t) for t in times]


def probe():
    torch.manual_seed(5303)
    configure("cuda")
    layout=topology()
    with Store("Terra-M5-03") as s:
        p=s.status()
        if p["status"]!="complete" or p["updates"]!=2496:
            raise ValueError("等待本轮 Terra 完成")
        frozen=digest(s,2496)
        learner=ContinuingStudent(s.config,layout,"cpu")
        learner.prepare(s)
        for row,data in s.db.execute("SELECT record,samples FROM games ORDER BY id DESC LIMIT 8"):
            row=json.loads(row)
            learner.replay.add(row,unpack(data,sample_count(row)))
        terra=Network(layout,"Terra").eval()
        terra.load_state_dict(torch.load(s.path/"Terra-step2496.pt",map_location="cpu",weights_only=True)["net"])
        sol=Network(layout,"Sol").eval()
        transfer(terra,sol)
        ids=learner.focus.held
        x=learner.focus.x[ids]
        check_result=check(terra,sol,x,learner.focus.mask[ids])
        models=(terra,sol)
        actors=[copy.deepcopy(m).cuda().half().eval() for m in models]
        times=inference(actors,x)
        del actors
        gc.collect()
        results=[]
        for tag,model,timing in zip(["Terra","Sol"],models,times,strict=True):
            memory=measure(learner,model)
            results.append(dict(tier=tag,**TIERS[tag],parameters=sum(v.numel() for v in model.parameters()),
                                inference32=timing,backward128=memory))
        if frozen!=digest(s,2496):
            raise RuntimeError("原模型发生改变")
        result=dict(source=frozen,updates=0,device=torch.cuda.get_device_name(),check=check_result,models=results)
        atomic_write(ROOT/"sol-probe.json",encode(result).encode())
        print(result,flush=True)


def verify_previous():
    """Check the stronger of the last two candidates as a second possible starting point."""
    configure("cpu")
    torch.manual_seed(5303)
    layout=topology()
    with Store("Terra-M5-02") as s:
        frozen=digest(s,1776)
        terra=Network(layout,"Terra").eval()
        terra.load_state_dict(torch.load(s.path/"Terra-step1776.pt",map_location="cpu",weights_only=True)["net"])
        sol=Network(layout,"Sol").eval()
        transfer(terra,sol)
        with np.load(ROOT/"focus.npz",allow_pickle=False) as z:
            held=z["held"]
            result=check(terra,sol,z["x"][held],z["mask"][held])
        if digest(s,1776)!=frozen:
            raise RuntimeError("原模型发生改变")
        data=dict(source=frozen,step=1776,updates=0,check=result)
        atomic_write(ROOT/"sol-transfer-1776.json",encode(data).encode())
        print(data,flush=True)


if __name__=="__main__":
    probe()
    verify_previous()
