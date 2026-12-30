"""Small, immutable distribution. Do not publish SQLite files or local run directories."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from ..m3.store import directory, encode
from . import registry

BUNDLE=Path(__file__).with_name("bundle")
UPDATE=Path(__file__).with_name("bundle160")
FORMAT="chiqi/bundle/1"
DELTA_FORMAT="chiqi/weights/1"
ASSETS={"medium.npz","medium.json","starts.json","lessons.npz","focus.npz",
        "reply.npz","drills.npz","closing.npz","recovery.npz","seed.zip"}


def read(path):
    return json.loads(path.read_bytes())


def digest(raw):
    return sha256(raw).hexdigest()


def files(root):
    """Build a strict allowlist from the two indexes, including historical rollback targets."""
    models=root/"models"
    roster=read(models/"roster.json")
    if roster["format"]!=registry.FORMAT:
        raise ValueError("模型清单格式不支持")
    paths={"models/roster.json","models/transfer.json","assets/index.json"}
    if (root/"diagnostics"/"bank53.json").is_file():
        paths.add("diagnostics/bank53.json")
    groups=[roster[k] for k in registry.KINDS]
    if "seed" in roster:
        groups.append(roster["seed"])
    for group in groups:
        if set(group)!=set(registry.NAMES):
            raise ValueError("有模型缺失，无法导出")
    for event in roster["events"]:
        groups.extend([{event["tier"]:event[k]} for k in ("before","after")])
    for group in groups:
        for tier,entry in group.items():
            registry._resolve(models,tier,entry)
            paths.add("models/"+entry["sha256"]+".pt")
    assets=read(root/"assets"/"index.json")
    if assets["format"]!="chiqi/lessons/1" or not ASSETS.issubset(assets["files"]):
        raise ValueError("训练资料不完整")
    for name,key in assets["files"].items():
        if name not in ASSETS and name!=key+".pt":
            raise ValueError("清单混入未知文件")
        if not re.fullmatch(r"[0-9a-f]{64}",key) or digest((root/"assets"/name).read_bytes())!=key:
            raise ValueError("训练资料不匹配 "+name)
        paths.add("assets/"+name)
    for q in assets["opponents"].values():
        registry._resolve(root/"assets",q["tier"],q)
        if "assets/"+q["sha256"]+".pt" not in paths:
            raise ValueError("历史对手未纳入清单")
    return sorted(paths)


def validate(root):
    manifest=read(root/"manifest.json")
    if manifest["format"]!=FORMAT or manifest["label"]!=read(root/"models"/"roster.json")["label"]:
        raise ValueError("预置包格式或名称不一致")
    expected=files(root)
    if expected!=sorted(manifest["files"]):
        raise ValueError("预置包清单不完整")
    for name in expected:
        if digest((root/name).read_bytes())!=manifest["files"][name]:
            raise ValueError("预置包内容变化 "+name)
    return manifest


def validate_update(root,base=BUNDLE):
    """The 160-hand line adds only new networks. All shared assets stay in the base."""
    index=read(root/"manifest.json")
    roster=read(root/"models"/"roster.json")
    parent=read(base/"models"/"roster.json")
    if (index.get("format")!=DELTA_FORMAT or index.get("label")!=registry.ACTIVE
            or index.get("parent")!=digest((base/"manifest.json").read_bytes())
            or roster.get("format")!=registry.FORMAT or roster.get("label")!=index["label"]
            or roster.get("initial")!=parent["initial"] or roster.get("seed")!=parent["candidates"]):
        raise ValueError("160 手权重与基础包不匹配")
    needed={"models/roster.json"}
    if any(set(roster[k])!=set(registry.NAMES) for k in registry.KINDS):
        raise ValueError("四档权重不完整")
    for t in registry.NAMES:
        old=parent["champions"][t]
        q=roster["candidates"][t]
        if (q["step"]<=roster["seed"][t]["step"] or q["parameters"]!=old["parameters"]
                or roster["champions"][t] not in (old,q)):
            raise ValueError("160 手模型来源或晋级身份有误")
        if roster["champions"][t]==q:
            events=[e for e in roster.get("events",[]) if e.get("tier")==t]
            if (q["experimental"] or not events or events[-1].get("action")!="promote"
                    or events[-1].get("after")!=q or events[-1].get("before")!=old
                    or events[-1].get("evidence",{}).get("passed") is not True):
                raise ValueError("常用版本缺少可回退的晋级记录")
        elif not q["experimental"]:
            raise ValueError("未晋级的候选缺少试验标记")
        registry._resolve(root/"models",t,q)
        needed.add("models/"+q["sha256"]+".pt")
    if (set(index["files"])!=needed or len(needed)!=5 or
            any(digest((root/name).read_bytes())!=index["files"][name] for name in needed)):
        raise ValueError("160 手增量权重摘要不一致")
    return index


def export_update(dest=UPDATE,base=BUNDLE):
    """Only publish a complete, independently audited local training line."""
    from . import state
    from ..m3.store import lease
    label=registry.ACTIVE
    source=directory(label)
    validate(base)
    dest=Path(dest).resolve()
    if dest.exists():
        raise ValueError("禁止覆盖现有发布快照")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with lease(source),tempfile.TemporaryDirectory(prefix=".weights-",dir=dest.parent) as tmp:
        s=state.status(label)
        checked=read(source/"audit.json")
        if (s["status"]!="complete" or s["config"].get("rules")!="rescue"
                or s["config"]["maxTurns"]!=160 or checked["steps"]!=s["progress"]["updates"]
                or checked["games"]!=s["progress"]["done"] or checked["slot"]!=s["progress"]["slot"]
                or checked["decisions"]!=s["progress"]["decisions"] or checked.get("phase")!="next"
                or checked.get("rules")!="rescue" or checked.get("maxTurns")!=160
                or checked["code"]!=state.fingerprint(s["config"]) or not checked.get("exercises")):
            raise ValueError("请先校验完成的 160 手训练")
        with state.connection(label) as db:
            cfg,p,live=state.load(db,label)
            if cfg!=s["config"] or live or p!=s["progress"] or p["slot"]!=4*(cfg["cycles"]+1):
                raise ValueError("训练进度不完整")
            records=sha256()
            for i,r in enumerate(db.execute("SELECT * FROM games ORDER BY id")):
                if i!=r["id"] or digest(r["record"].encode()+r["samples"])!=r["digest"]:
                    raise ValueError("训练记录已损坏")
                records.update(r["digest"].encode())
            if checked["records"]!=records.hexdigest():
                raise ValueError("校验后训练棋谱已变化")
        final={q["tier"]:q for q in s["metrics"][-4:]}
        stage=Path(tmp)/"weights"
        (stage/"models").mkdir(parents=True)
        raw=(source/"models"/"roster.json").read_bytes()
        roster=json.loads(raw)
        (stage/"models"/"roster.json").write_bytes(raw)
        hashes={"models/roster.json":digest(raw)}
        for t,q in roster["candidates"].items():
            item=registry._resolve(source/"models",t,q)
            if item["step"]!=checked["steps"][t] or item["sha256"]!=final[t]["sha256"]:
                raise ValueError("校验后权重版本已变化")
            name="models/"+q["sha256"]+".pt"
            (stage/name).write_bytes(Path(item["path"]).read_bytes())
            hashes[name]=q["sha256"]
        data=dict(format=DELTA_FORMAT,label=label,parent=digest((base/"manifest.json").read_bytes()),files=hashes)
        (stage/"manifest.json").write_bytes(encode(data).encode())
        validate_update(stage,base)
        stage.rename(dest)
    return len(hashes)


def deploy(label,source=None,*,update=None):
    """Publish to a *new* run by a directory rename. Existing runs are never overwritten."""
    dst=directory(label)
    if dst.exists():
        return False
    src=Path(source) if source else BUNDLE
    manifest=validate(src)
    # Reserve the original four candidates for M6-01. A fresh named fork
    # starts at the live weights, unless an explicit standalone source is given.
    if update is None and source is None and label!=registry.DEFAULT:
        update=UPDATE
    extra=validate_update(update,src) if update else None
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".first-run-",dir=dst.parent) as tmp:
        stage=Path(tmp)/label
        selected={k:(src,v) for k,v in manifest["files"].items()}
        if extra:
            selected.update({k:(update,v) for k,v in extra["files"].items()})
        for name,(folder,key) in selected.items():
            target=stage/name
            target.parent.mkdir(parents=True,exist_ok=True)
            raw=(folder/name).read_bytes()
            if digest(raw)!=key:
                raise ValueError("预置包在复制期间变更")
            target.write_bytes(raw)
        page=stage/"models"/"roster.json"
        roster=read(page)
        roster["label"]=label
        # A clone can start a fresh optimizer from the exact released candidates.
        # Retain the pre-training reference and the last qualified player separately.
        roster["seed"]=roster["candidates"]
        page.write_bytes(encode(roster).encode())
        origin=dict(source=manifest["label"],manifest=digest((src/"manifest.json").read_bytes()))
        if extra:
            origin.update(update=extra["label"],weights=digest((update/"manifest.json").read_bytes()))
            files(stage)
        (stage/"origin.json").write_bytes(encode(origin).encode())
        try:
            stage.rename(dst)
        except OSError:
            if not (dst/"models"/"roster.json").is_file():
                raise
            return False
    return True


def export(label,destination):
    """Explicit immutable snapshot only. Export never merges with an existing bundle."""
    src=directory(label)
    dest=Path(destination).resolve()
    if dest.exists():
        raise ValueError("输出目录已存在，请指定空闲路径")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".release-",dir=dest.parent) as tmp:
        stage=Path(tmp)/"bundle"
        hashes={}
        for name in files(src):
            dest_file=stage/name
            dest_file.parent.mkdir(parents=True,exist_ok=True)
            raw=(src/name).read_bytes()
            dest_file.write_bytes(raw)
            hashes[name]=digest(raw)
        manifest=dict(format=FORMAT,label=label,files=hashes)
        (stage/"manifest.json").write_bytes(encode(manifest).encode())
        validate(stage)
        size=sum((stage/k).stat().st_size for k in hashes)
        stage.rename(dest)
    return len(hashes),size


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="吃棋 · 离线模型包")
    parser.add_argument("command",choices=["export","export160","check","install"])
    parser.add_argument("--label",default=registry.DEFAULT)
    parser.add_argument("--path",type=Path)
    args=parser.parse_args()
    if args.command=="export":
        n,size=export(args.label,args.path or BUNDLE)
        print(f"已导出 {n} 个文件，{size/1024**2:.1f} MiB")
    elif args.command=="export160":
        print("已导出 160 手更新",export_update(args.path or UPDATE),"个文件")
    elif args.command=="check":
        print("已校验基础包",len(validate(args.path or BUNDLE)["files"]),"个文件")
        if not args.path:
            print("已校验 160 手更新",len(validate_update(UPDATE)["files"]),"个文件")
    else:
        print("已安装" if deploy(args.label,args.path) else "已有本地任务，未覆盖")
