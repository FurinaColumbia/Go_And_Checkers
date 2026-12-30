"""Preserve a Luna policy and its three evaluations when expanding the hex net."""
import math
import torch


def _widen(source, target):
    # Make the first n centred projections sqrt(m/n) times larger, pad with
    # the mean. This preserves LayerNorm's variance, including its epsilon.
    before=source.mix.weight.double()
    n,m=before.shape[0],target.mix.weight.shape[0]
    scale=math.sqrt(m/n)
    centre=before.mean(0,keepdim=True)
    old=before.reshape(n,7,-1)
    new=target.mix.weight.view(m,7,-1)
    if n>m or old.shape[2]>new.shape[2] or source.norm.eps!=target.norm.eps:
        raise ValueError("Incompatible hex channels")
    new.zero_()
    new[:n,:,:old.shape[2]].copy_((centre+scale*(before-centre)).reshape_as(old))
    new[n:,:,:old.shape[2]].copy_(centre.reshape(1,7,-1))
    target.norm.weight[:n].copy_(source.norm.weight/scale)
    target.norm.bias[:n].copy_(source.norm.bias)
    # Positive activations let the extra paths learn. Every downstream
    # projection into original channels initially ignores those paths.
    target.norm.bias[n:].uniform_(0.01,0.06)


def _linear(source,target):
    rows,cols=source.weight.shape
    target.weight[:rows].zero_()
    target.weight[:rows,:cols].copy_(source.weight)
    target.bias[:rows].copy_(source.bias)


@torch.no_grad()
def transfer(source,target):
    if len(target.blocks)<len(source.blocks) or not torch.equal(source.gather,target.gather) or not torch.equal(source.output,target.output):
        raise ValueError("Incompatible residual blocks or action geometry")
    if len(source.blocks)==len(target.blocks) and source.local.weight.shape==target.local.weight.shape:
        target.load_state_dict(source.state_dict())
        return
    _widen(source.stem,target.stem)
    for old,new in zip(source.blocks,target.blocks):
        for a,b in zip(old,new,strict=True):
            _widen(a,b)
    # ReLU(h + 0) = h because the previous block already applied ReLU.
    for _,last in target.blocks[len(source.blocks):]:
        last.norm.weight.zero_()
        last.norm.bias.zero_()
    for old,new in [(source.local,target.local),(source.owner,target.owner),
                    (source.global_head[0],target.global_head[0]),
                    (source.global_head[2],target.global_head[2])]:
        _linear(old,new)


@torch.inference_mode()
def check(source,target,x,legal):
    tags=("logits","value","margin","ownership")
    stats=dict.fromkeys(tags,0.)
    different=0
    for start in range(0,len(x),64):
        sample=torch.as_tensor(x[start:start+64],dtype=torch.float32)
        mask=torch.as_tensor(legal[start:start+64],dtype=torch.bool)
        left=source(sample)
        right=target(sample)
        for tag,a,b in zip(tags,left,right,strict=True):
            delta=float((a-b).abs().max())
            if not math.isfinite(delta) or delta>0.001:
                raise RuntimeError(f"Transfer output mismatch {tag} {delta}")
            stats[tag]=max(stats[tag],delta)
        tops=[out[0].masked_fill(~mask,-torch.inf).argmax(1) for out in (left,right)]
        different+=int((tops[0]!=tops[1]).sum())
    return dict(samples=len(x),different=different,**stats)
