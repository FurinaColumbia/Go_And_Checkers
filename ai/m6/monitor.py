"""A self-contained local dashboard, generated from a consistent read transaction."""
from datetime import datetime
import json
from pathlib import Path
from ..m3.store import atomic_write, directory, encode
from .state import status
from .registry import frozen, load_roster, KINDS, NAMES


def snapshot(label):
    data=status(label)
    root=directory(label)
    data["roster"]={k:frozen(load_roster(label,k)) for k in KINDS}
    data["tiers"]=list(NAMES)
    data["time"]=datetime.fromtimestamp(data["updated"]).strftime("%Y-%m-%d %H:%M")
    data.update(league=[],diagnostics=[],decisions={},rounds={},exam={},
                duration=(root/"duration.html").is_file())
    def matches(q,t):
        return q.get("models",{}).get(t,{}).get("sha256")==data["roster"]["candidates"][t]["sha256"]
    for f in sorted((root/"league").glob("*/summary.json"),key=lambda p:p.stat().st_mtime_ns):
        if not (f.parent/"report.html").is_file():
            continue
        q=json.loads(f.read_bytes())
        data["league"].append(f.parent.name)
        if q.get("mode")=="round" and all(matches(q,t) for t in NAMES):
            data["rounds"][str(q["turns"])]=dict(name=f.parent.name,simulations=q["simulations"],
                    ratings={r["tier"]:r for r in q["rankings"]})
        for t,x in q.get("challenges",{}).items():
            if matches(q,t) and x.get("decision") in ("promoted","rejected"):
                data["decisions"][t]=x
    for f in sorted((root/"diagnostics").glob("*/summary.json"),key=lambda p:p.stat().st_mtime_ns):
        q=json.loads(f.read_bytes())
        if q["phase"]!="complete" or q["sample"] or not (f.parent/"summary.md").is_file():
            continue
        data["diagnostics"].append(f.parent.name)
        if all(matches(q,t) for t in NAMES):
            data["exam"]=q["results"]
            data["examName"]=f.parent.name
    data["audit"]=None
    if (root/"audit.json").is_file():
        audit=json.loads((root/"audit.json").read_bytes())
        if (audit.get("slot")==data["progress"]["slot"] and data["progress"]["phase"]=="next"
                and audit.get("games")==data["progress"]["done"] and audit.get("steps")==data["progress"]["updates"]):
            data["audit"]=audit
    return data


def write_report(label):
    data=snapshot(label)
    template=Path(__file__).with_name("monitor.html").read_text(encoding="utf8")
    body=template.replace("/*DATA*/",encode(data).replace("<",r"\u003c"))
    path=directory(label)/"report.html"
    atomic_write(path,body.encode())
    return path
