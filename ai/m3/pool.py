"""Batch neural evaluations across independent Node rule engines."""
import json
import os
from pathlib import Path
import struct
import subprocess
import numpy as np

FEATURES = 14 * 121
ACTIONS = 1281
FOLDER = Path(__file__).parent


class Actor:
    def __init__(self):
        self.proc = subprocess.Popen(
            ["node", str(FOLDER / "actor.js")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt", bufsize=256*1024)

    def send(self, op, data=None, **kwargs):
        b = json.dumps(dict(op=op, bytes=0 if data is None else data.nbytes, **kwargs),
                       separators=(",", ":"), allow_nan=False).encode()
        stream = self.proc.stdin
        stream.write(struct.pack("<I", len(b)))
        stream.write(b)
        if data is not None:
            stream.write(memoryview(data).cast("B"))
        stream.flush()

    def receive(self):
        stream = self.proc.stdout
        size = stream.read(4)
        if len(size) != 4:
            raise RuntimeError("规则进程意外退出，可恢复上一次检查点")
        header = json.loads(stream.read(struct.unpack("<I", size)[0]))
        if "error" in header:
            raise RuntimeError(header["error"])
        blob = stream.read(header["bytes"])
        if len(blob) != header["bytes"]:
            raise RuntimeError("规则进程返回不完整")
        return header, blob

    def close(self):
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()


class Pool:
    def __init__(self, workers):
        self.actors = [Actor() for _ in range(workers)]
        self.current = []
        self.evaluations = 0

    def reset(self, games, config):
        self.current = self.actors[:len(games)]
        for i, a in enumerate(self.current):
            a.send("reset", games=games[i::len(self.current)], config=config)
        for a in self.current:
            a.receive()

    def turn(self, predict):
        waiting = self.current
        active = decisions = 0
        for a in waiting:
            a.send("turn")
        while waiting:
            need, arrays, teachers = [], [], []
            for a in waiting:
                h, data = a.receive()
                if h["kind"] == "leaf":
                    need.append(a)
                    arrays.append(np.frombuffer(data, dtype="<f4").reshape(h["n"], 14, 121))
                    teachers.extend(h.get("teachers",[]))
                else:
                    active += h["active"]
                    decisions += h["decisions"]
            waiting = need
            if arrays:
                batch = np.concatenate(arrays)
                self.evaluations += len(batch)
                if teachers and len(teachers)!=len(batch):
                    raise ValueError("历史模型推理路由错误")
                result = np.ascontiguousarray(predict(batch,teachers) if teachers else predict(batch), dtype="<f4")
                if result.shape != (len(batch), ACTIONS+1):
                    raise ValueError("Unexpected inference shape")
                offset = 0
                for a, x in zip(need, arrays):
                    a.send("predict", result[offset:offset+len(x)])
                    offset += len(x)
        return active, decisions

    def snapshot(self):
        for a in self.current:
            a.send("snapshot")
        games = [g for a in self.current for g in a.receive()[0]["games"]]
        return sorted(games, key=lambda g: g["id"])

    def finish(self):
        for a in self.current:
            a.send("training")
        for a in self.current:
            h, data = a.receive()
            if not data:
                for row in h["rows"]:
                    yield row, None
                continue
            n = h["total"]
            pos = 0

            def extract(dtype, *shape):
                nonlocal pos
                array = np.frombuffer(data, dtype, count=n*int(np.prod(shape)), offset=pos)
                pos += array.nbytes
                return array.reshape(n, *shape)

            x = extract("<f4", 14, 121)
            counts = extract("<u2", ACTIONS)
            legal = extract("u1", ACTIONS)
            player = extract("u1")
            i = 0
            for row in h["rows"]:
                j = i + len(row["actions"]) - row.get("start",{}).get("offset",0)
                yield row, (x[i:j], counts[i:j], legal[i:j], player[i:j])
                i = j
            if i != n or pos != len(data):
                raise RuntimeError("Sample count mismatch")

    def close(self):
        for a in self.actors:
            a.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
