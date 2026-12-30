"""Loopback-only operator interface for the existing resumable M6 commands."""
import argparse
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from ..m3 import store
from . import registry, release, state

HERE=Path(__file__).resolve().parent
DEFAULT=registry.ACTIVE


def label_path(label):
    if not isinstance(label,str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}",label):
        raise ValueError("名称使用英文、数字、下划线、短横线，不能以短横线开头。")
    path=store.directory(label)
    if path.resolve().parent!=store.ROOT.resolve():
        raise ValueError("任务路径不在训练目录")
    return path


def build_command(body,status):
    if not isinstance(body,dict) or body.get("label")!=status["label"]:
        raise ValueError("任务名不匹配")
    label=body["label"]
    label_path(label)
    action=body.get("action")
    options={"train":{"device","workers","cycles"},"play":{"kind","device"},
             "challenge":{"tier","device","workers","promote"},"round":{"device","workers"},
             "resumeMatch":{"name"}}
    if not isinstance(action,str) or action not in options or set(body)-options[action]-{"label","action"}:
        raise ValueError("未知操作或参数")
    device=body.get("device","auto")
    workers=body.get("workers",8)
    if device not in ("cpu","cuda","auto") or type(workers)!=int or not 1<=workers<=12:
        raise ValueError("请选择有效设备和 1 至 12 个进程")
    opts=["--label",label]
    if action=="play":
        kind=body.get("kind","champions")
        if kind not in registry.KINDS:
            raise ValueError("无效的权重版本")
        return ["-m","ai.m6.server",*opts,"--port","0","--kind",kind,"--device",device]
    if label.casefold()==registry.DEFAULT.casefold() or status["state"]=="running":
        raise ValueError("历史任务只读，运行中的训练须先暂停。")
    flags=["--device",device,"--workers",str(workers)]
    if action=="train":
        n=body.get("cycles",1)
        if type(n)!=int or not 1<=n<=100:
            raise ValueError("轮次范围为 1 至 100")
        current=status["state"]
        if current not in ("new","complete","ready","interrupted","paused"):
            raise ValueError("未识别的训练状态")
        extra=["--cycles",str(n),"--max-turns","160","--rules","rescue","--warm","32"] if current=="new" else (
            ["--add-cycles",str(n)] if current=="complete" else [])
        return ["-m","ai.m6.cli","start" if current=="new" else "resume",*opts,*flags,*extra]
    base=["-m","ai.m6.league"]
    if action=="resumeMatch":
        name=body.get("name")
        if not isinstance(name,str) or name.startswith("-"):
            raise ValueError("无效的比赛名")
        store.directory(name)
        if not any(e["name"]==name and e["phase"] in ("paused","running","judging","ready") for e in status["events"]):
            raise ValueError("请选择尚未完成的比赛")
        return [*base,"resume",*opts,"--name",name]
    prefix=action+"-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    cmd=[*base,action,*opts,*flags,"--name",prefix,"--rules","rescue","--max-turns","160","--simulations","32"]
    if action=="round":
        return [*cmd,"--kind","candidates","--pairs","10"]
    tier=body.get("tier","Astra")
    promote=body.get("promote",False)
    if tier not in (*registry.NAMES,"all") or type(promote)!=bool:
        raise ValueError("无效的档位或选拔模式")
    return [*cmd,"--tier",tier,"--pairs","20"]+([] if promote else ["--dry-run"])


def files_for(label):
    root=label_path(label)
    files={"training":("本机训练报告",root/"report.html")}
    for name in ("round-160","challenge-160","control-160"):
        title={"round-160":"候选循环赛","challenge-160":"晋级挑战","control-160":"训练前后对照"}[name]
        files["pack-"+name]=(title,HERE/"results160"/"league"/name/"report.html")
    files["original"]=("发行训练报告",HERE/"results160"/"report.html")
    files["compare"]=("160 与 200 手对照",HERE/"局长对照.html")
    events=[]
    for p in sorted((root/"league").glob("*/checkpoint.json"),reverse=True):
        name=p.parent.name
        if not re.fullmatch(r"[\w-]+",name) or not p.resolve().is_relative_to(root.resolve()):
            continue
        try:
            plan=release.read(p.parent/"manifest.json")
            phase=release.read(p)["data"]["phase"]
        except (OSError,KeyError,ValueError):
            continue
        events.append(dict(name=name,phase=phase,mode=plan["mode"]))
        if phase=="complete":
            files["local-"+name]=(name,p.parent/"report.html")
    return {k:(t,p) for k,(t,p) in files.items() if p.is_file()},events


class Controller:
    def __init__(self,cuda=False,open_game=True):
        self.cuda=cuda
        self.open_game=open_game
        self.lock=threading.RLock()
        self.process=None
        self.job=None
        self.lines=deque(maxlen=70)
        self.pausing=False

    def snapshot(self,label):
        root=label_path(label)
        labels=[DEFAULT,registry.DEFAULT]
        for f in store.ROOT.glob("*/models/roster.json"):
            n=f.parent.parent.name
            if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}",n) and n not in labels:
                labels.append(n)
        if any(n.lower()==label.lower() and n!=label for n in labels):
            raise ValueError("任务名大小写请与现有名称一致")
        roster=root/"models"/"roster.json"
        if not roster.is_file():
            if root.exists() and label not in labels:
                raise ValueError("此名称已用于其他任务，请换一个名字")
            roster=(release.BUNDLE if label==registry.DEFAULT else release.UPDATE)/"models"/"roster.json"
        doc=release.read(roster)
        models=[dict(tier=t,parameters=doc["candidates"][t]["parameters"],
                     candidate=doc["candidates"][t]["step"],champion=doc["champions"][t]["step"],
                     initial=doc["initial"][t]["step"]) for t in registry.NAMES]
        info=dict(label=label,labels=labels,state="new",maxTurns=160,rules="rescue",cycles=0,
                  done=0,total=0,decisions=0,tier="Luna",phase="next",models=models,cuda=self.cuda)
        if label==registry.DEFAULT:
            info.update(maxTurns=300,rules="classic")
        if (root/"academy.sqlite").is_file():
            s=state.status(label)
            c,p=s["config"],s["progress"]
            info.update(state=s["status"],maxTurns=c["maxTurns"],rules=c.get("rules","classic"),
                        cycles=c["cycles"],total=4*c["cycles"]*c["actors"],done=p["done"],
                        decisions=p["decisions"]+p["current"],tier=state.slot(p["slot"])[0],phase=p["phase"])
        files,events=files_for(label)
        reports=[dict(title=t,url="/report/"+k+"?label="+label) for k,(t,_) in files.items()]
        with self.lock:
            return dict(info,reports=reports,events=events,job=dict(self.job) if self.job else None,log=list(self.lines))

    def collect(self,proc):
        for line in proc.stdout:
            with self.lock:
                self.lines.append(line.rstrip()[:500])
        rc=proc.wait()
        with self.lock:
            self.job.update(running=False,exitCode=rc)
            self.lines.append("任务进程已退出，返回码 "+str(rc))
            self.pausing=False

    def pause(self,job):
        while True:
            with self.lock:
                if job is not self.job or not job["running"]:
                    return
            root=label_path(job["label"])
            try:
                if job["kind"]=="train":
                    if (root/"academy.sqlite").exists() and state.pause(job["label"]):
                        return
                else:
                    folder=root/"league"/job["name"]
                    if (folder/"checkpoint.json").is_file():
                        store.atomic_write(folder/"pause.flag",b"1")
            except (OSError,sqlite3.Error):
                pass
            time.sleep(.5)

    def action(self,body):
        if not isinstance(body,dict):
            raise ValueError("请求格式错误")
        label=body.get("label")
        root=label_path(label)
        op=body.get("action")
        with self.lock:
            active=self.job and self.job["running"]
            if op in ("pause","stopPlay"):
                if set(body)!={"label","action"}:
                    raise ValueError("参数不符")
                if not active and op=="pause" and label.lower()!=registry.DEFAULT.lower() and (root/"academy.sqlite").is_file():
                    if self.snapshot(label)["state"]=="running" and state.pause(label):
                        return "已请求保存并暂停"
                if not active or self.job["label"]!=label or (op=="stopPlay")!=(self.job["kind"]=="play"):
                    raise ValueError("没有对应的活动任务")
                if op=="stopPlay":
                    self.process.stdin.close()
                    return "正在结束试玩服务"
                if not self.pausing:
                    self.pausing=True
                    threading.Thread(target=self.pause,args=(self.job,),daemon=True).start()
                return "已请求暂停，请等保存完成再关机"
            if active:
                raise ValueError("已有任务在运行，请先暂停或等待完成")
            info=self.snapshot(label)
            args=build_command(body,info)
            if op=="play" and not self.open_game:
                args.append("--no-browser")
            if not root.exists():
                release.deploy(label)
            env=dict(os.environ,PYTHONIOENCODING="utf-8",CHIQI_CONSOLE_CHILD="1")
            proc=subprocess.Popen([sys.executable,"-B","-X","utf8","-u",*args],cwd=store.BASE,
                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.PIPE,
                encoding="utf-8",errors="replace",env=env,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0) if op=="play" else 0)
            name=args[args.index("--name")+1] if "--name" in args else ""
            kind=op if op!="resumeMatch" else next(e["mode"] for e in info["events"] if e["name"]==name)
            self.process=proc
            self.job=dict(kind=kind,label=label,name=name,running=True,exitCode=None)
            self.lines.clear()
            self.lines.append("已启动 "+label+" "+kind+" "+name)
            threading.Thread(target=self.collect,args=(proc,),daemon=True).start()
            return "任务正在启动，请在运行日志中查看进度。"


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,status,data,html=False):
        body=data if html else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'"+("; sandbox allow-scripts allow-downloads" if self.path.startswith("/report/") else ""))
        self.end_headers()
        self.wfile.write(body)

    def handle_local(self,post=False):
        host="127.0.0.1:"+str(self.server.server_port)
        if self.headers.get("Host")!=host or self.headers.get("Origin","http://"+host)!="http://"+host:
            return self.reply(403,dict(error="只允许本机同源访问"))
        try:
            self.connection.settimeout(8)
            u=urlsplit(self.path)
            ctrl=self.server.control
            if post:
                if (u.path!="/api/action" or self.headers.get("X-Chiqi")!="1"
                    or self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding")):
                    return self.reply(403,dict(error="请求头不符"))
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=4096:
                    raise ValueError("无效的请求长度")
                return self.reply(200,dict(message=ctrl.action(json.loads(self.rfile.read(n)))))
            label=parse_qs(u.query).get("label",[DEFAULT])[0]
            if u.path=="/":
                return self.reply(200,(HERE/"console.html").read_bytes(),True)
            if u.path=="/api/status":
                return self.reply(200,ctrl.snapshot(label))
            if u.path.startswith("/report/"):
                entry=files_for(label)[0].get(u.path[8:])
                if entry:
                    return self.reply(200,entry[1].read_bytes(),True)
            self.reply(404,dict(error="没有这个页面"))
        except (OSError,ValueError,RuntimeError,KeyError,sqlite3.Error,TypeError) as e:
            self.reply(400,dict(error=str(e)))

    do_GET=handle_local
    def do_POST(self):
        self.handle_local(True)


def main():
    parser=argparse.ArgumentParser(description="吃棋 · 本机训练控制台")
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    import torch
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.control=Controller(torch.cuda.is_available(),not args.no_browser)
        url="http://127.0.0.1:"+str(server.server_port)+"/"
        print("吃棋 · 训练控制台",url,flush=True)
        print("请保留窗口，训练或比赛请先暂停，确认保存后再按 Ctrl+C 退出。",flush=True)
        if not args.no_browser:
            webbrowser.open_new_tab(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            ctrl=server.control
            if ctrl.job and ctrl.job["running"]:
                ctrl.action(dict(action="stopPlay" if ctrl.job["kind"]=="play" else "pause",label=ctrl.job["label"]))
                print("正在等候任务安全退出…",flush=True)
                ctrl.process.wait()


if __name__=="__main__":
    main()
