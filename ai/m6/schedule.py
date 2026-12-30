"""A balanced four-player cycle with deterministic openings and historical partners."""
from ..m3.store import directory
from .registry import NAMES, snapshot

# Each tier visits all three peers, then one historical opponent.
HISTORY = ("Terra-2496", "Luna-7135", "Luna-912", "Luna-8989")


def slot(number):
    return NAMES[number % 4], number // 4 - 1


def partner(label, p, assets, initial):
    tier,cycle = slot(p["slot"])
    seat = NAMES.index(tier)
    if cycle % 4 == 3 and cycle >= 0:
        name = HISTORY[(seat+cycle//4)%4]
        if name == "Luna-8989":
            return snapshot(label, "Luna", initial["Luna"])
        return dict(assets["opponents"][name],
                    path=str(directory(label)/"assets"/(assets["opponents"][name]["sha256"]+".pt")))
    offset = 1 if cycle < 0 else 1 + cycle%4
    name = NAMES[(seat+offset)%4]
    return snapshot(label, name, p["roster"][name])


def games(cycle, starts, cfg):
    size = cfg["actors"]
    rescue = cfg.get("rules")=="rescue"
    if rescue:
        # Count whole turns, not individual decisions inside a jump. Leave
        # at least 24 complete turns for the learner on a borrowed position.
        starts = [q for q in starts if q["turn"]+24<=cfg["maxTurns"]]
    groups = {(s,k): [q for q in starts if q["side"]==s and q["group"]==k]
              for s in (1,2) for k in ("lead","trail","even")}
    use_starts = (cfg["maxTurns"]>=160 or all(groups.values())) if rescue else cfg["maxTurns"]>180
    result = []
    for i in range(size):
        g = dict(id=i,actions=[],policies=[])
        # Each consecutive pair of seats alternates black and white. Rotate
        # the self-play pair through all four categories across cycles.
        kind = ("empty","lead","trail","even")[(i//2+cycle)%4]
        if kind != "empty" and use_starts:
            group = groups[1+i%2,kind]
            if not group:
                raise ValueError("缺少配对训练局面")
            index = (cycle*(size//8)+i//8) % len(group)
            item = group[index].copy()
            g["actions"] = item.pop("actions")
            g["start"] = item
        result.append(g)
    return result


def search_config(cycle, cfg):
    # The Node actor's seat 1 denotes the pinned neural partner. All terminal
    # transitions and search priors still pass through the shared rules code.
    config = dict(maxTurns=cfg["maxTurns"], seed=(cfg["seed"]+cycle*1664525)&0xffffffff,
                actors=cfg["actors"], simulations=cfg["simulations"], endgame=True,
                closing=dict(cycle=8), recovery=dict(opening=18,explore=.05,minimum=7),
                practice=dict(start=0,schedule=[1]))
    if cfg.get("rules")=="rescue":
        config["rules"]="rescue"
    return config


def learner_config(tier, job, assets):
    return dict(tier=tier, batch=job["batch"], lr=job["lr"], window=job["window"],
                actors=job["actors"], seed=job["seed"] + NAMES.index(tier),
                practice=dict(schedule=[],files=assets["files"]),
                m4=dict(emaDecay=.985,passWeight=.38,rankFrom=0),
                closing=True, recovery=True, lessons=dict(exactWeight=.24,trapWeight=.20),
                focus53=dict(immediate=.15,white=.035,rally=.035),
                distill=job["distill"], mediumWeight=.20)
