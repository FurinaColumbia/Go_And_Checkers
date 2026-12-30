"""Pinned networks with independent rule replay and versioned search workers."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as WaitTimeout
from contextlib import suppress
import logging
import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore, Event, Lock
import time

import numpy as np

from ..client import Chiqi
from ..m3.train import configure, torch
from ..m3.pool import Actor, Pool
from .bootstrap import model_from_entry
from .registry import ACTIVE, load_roster

LEVELS = {"fast": 8, "standard": 32, "deep": 64, "extreme": 128}
PUBLIC = ("tier", "step", "sha256", "parameters", "experimental", "source")
TIMEOUT = 45
SEED = 20261230


class _LiveActor(Actor):
    """Same binary leaf protocol as M3. No changes to historical search or training."""

    def __init__(self):
        self.proc = subprocess.Popen(
            ["node", str(Path(__file__).with_name("live_worker.js"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=256*1024,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt")


class _LivePool(Pool):
    def __init__(self):
        super().__init__(0)
        self.actors.append(_LiveActor())


class InvalidRequest(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def decode_move(data, roster):
    """Accept only the wire format. Never accept a path, board, rules or search code."""
    if type(data) is not dict or set(data) != {"record", "tier", "level", "sha256"}:
        raise InvalidRequest(400, "请提供棋谱、模型、思考档位和模型校验值。")
    tier, level, r = data["tier"], data["level"], data["record"]
    if type(tier) is not str or tier not in roster or type(level) is not str or level not in LEVELS:
        raise InvalidRequest(400, "未知的模型或思考档位。")
    entry = roster[tier]
    if data["sha256"] != entry["sha256"]:
        raise InvalidRequest(409, "当前启动的模型与本局不同。请重新启动原模型，或导出棋谱后开始新局。")
    if (type(r) is not dict or set(r) != {"format", "maxTurns", "actions"}
            or r["format"] not in ("chiqi/1", "chiqi/2")
            or type(r["maxTurns"]) is not int or not 2 <= r["maxTurns"] <= 1000
            or type(r["actions"]) is not list or len(r["actions"]) > 121 * r["maxTurns"]
            or any(type(a) is not int or not 0 <= a <= 1280 for a in r["actions"])):
        raise InvalidRequest(400, "棋谱格式、手数上限或动作编号无效。")
    return entry, LEVELS[level], r


class Inference:
    """Serialize GPU and rule calls while allowing the UI to fetch pages during search.

    Only two requests can be outstanding. A timeout is attached to a particular
    job so it cannot kill the next request's rule processes.
    """

    def __init__(self, label=ACTIVE, kind="champions", device="auto", timeout=TIMEOUT):
        self.label, self.kind = label, kind
        self.timeout = timeout
        self.roster = load_roster(label, kind)
        self._slots = BoundedSemaphore(2)
        self._guard = Lock()
        self._active = None
        self._closing = False
        self._env = self._pool = self._live = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chiqi")
        try:
            self._worker.submit(self._load, device).result()
        except BaseException:
            self.close()
            raise

    def _load(self, preferred):
        if preferred == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("当前环境无法使用 CUDA。请省略 --device 或指定 --device cpu。")
        self.device = configure(preferred)
        self._env = Chiqi()
        layout = self._env.call("topology")
        self._pool = Pool(1)
        warmup = np.asarray([self._env.call("reset")["planes"]], dtype=np.float32)

        def prepare():
            self._networks = {}
            for tier, entry in self.roster.items():
                model = model_from_entry(layout, entry).requires_grad_(False)
                if entry["parameters"] != sum(p.numel() for p in model.parameters()):
                    raise ValueError(f"{tier} 参数量与清单不符")
                if self.device == "cuda":
                    model.half()
                self._networks[tier] = model.to(self.device)
                self._predict(tier, warmup)

        try:
            prepare()
        except RuntimeError:
            if preferred != "auto" or self.device != "cuda":
                raise
            logging.warning("显卡未能预热模型，改用 CPU。")
            self.device = configure("cpu")
            self._networks.clear()
            torch.cuda.empty_cache()
            prepare()

    def info(self):
        return dict(models=[{key: entry[key] for key in PUBLIC} for entry in self.roster.values()],
                    device=self.device, levels=LEVELS, label=self.label, kind=self.kind)

    @torch.inference_mode()
    def _predict(self, tier, x):
        t = torch.float16 if self.device == "cuda" else torch.float32
        inp = torch.as_tensor(x, device=self.device, dtype=t)
        logits, value = self._networks[tier](inp, auxiliary=False)
        y = torch.cat([logits, value[:, None]], dim=1).cpu().numpy()
        if not np.isfinite(y).all():
            raise RuntimeError("无效的模型输出")
        return y

    def _turn(self, cancel, entry, budget, record):
        # Chiqi independently replays both the request and every returned action.
        # Movement, superko and stops are identical. Only scoring has changed.
        # The legacy bridge receives just a replayable v1 prefix, never a board.
        pool = self._live if record["format"] == "chiqi/2" else self._pool
        try:
            state = self._env.call("restore", record=dict(record, format="chiqi/1"))
        except ValueError as err:
            raise InvalidRequest(422, "棋谱含有非法走法，请检查棋谱。") from err
        if state["terminal"]:
            raise InvalidRequest(422, "本局已经结束。")
        player, turn = state["toPlay"], state["turn"]
        prefix = record["actions"]
        cfg = dict(maxTurns=record["maxTurns"], simulations=budget, seed=SEED,
                   endgame=True, opponent="random")
        # Opponent sets the tree's evaluation mode. We never ask for its turn.
        game = dict(id=0, color=player, actions=prefix, policies=[])
        pool.reset([game], cfg)

        def predict(x):
            if cancel.is_set():
                raise RuntimeError("已取消")
            return self._predict(entry["tier"], x)

        line = []
        for _ in range(121):
            pool.turn(predict)
            snapshot = pool.snapshot()[0]
            actions = snapshot["actions"]
            action = actions[-1]
            if actions[:-1] != prefix + line or action not in state["legal"]:
                raise RuntimeError("搜索与规则引擎不一致")
            state = self._env.call("step", action=action)
            line.append(action)
            if not state["chain"]:
                if state["turn"] != turn + 1 or state["toPlay"] == player:
                    raise RuntimeError("搜索回合不完整")
                response = dict(actions=line, tier=entry["tier"], step=entry["step"],
                                sha256=entry["sha256"], simulations=budget)
                if record["format"] == "chiqi/2" and "assessment" in snapshot:
                    a = snapshot["assessment"]
                    if (type(a) is dict and set(a) == {"value", "chosen"} and
                            all(type(v) in (int, float) and -1 <= v <= 1 for v in a.values())):
                        response["assessment"] = a
                return response
            if state["terminal"] or state["toPlay"] != player or state["turn"] != turn:
                raise RuntimeError("连跳期间意外交手")
        raise RuntimeError("连跳长度超过棋盘容量")

    def _children(self):
        if self._env is not None:
            yield self._env.process
        for pool in (self._pool, self._live):
            if pool is not None:
                for actor in pool.actors:
                    yield actor.proc

    def _drop_rules(self):
        # A killed child can leave a buffered Windows pipe whose close raises
        # OSError. Still reap its process and close the other end in that case.
        for proc in self._children():
            with suppress(OSError):
                proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    proc.kill()
                proc.wait(timeout=3)
            finally:
                with suppress(OSError):
                    proc.stdout.close()
        self._env = self._pool = self._live = None

    def _interrupt(self, token):
        if token is None:
            return
        token.set()
        if self._active is token:
            # Unblock stalled pipe reads. These processes are private to this server.
            for proc in self._children():
                if proc.poll() is None:
                    with suppress(OSError):
                        proc.kill()

    def _run(self, token, args):
        with self._guard:
            if token.is_set() or self._closing:
                raise InvalidRequest(503, "本地推理已停止。")
            if self._env is None:
                self._env = Chiqi()
                try:
                    self._pool = Pool(1)
                except Exception:
                    self._drop_rules()
                    raise
            if args[2]["format"] == "chiqi/2" and self._live is None:
                self._live = _LivePool()
            self._active = token
        failed = False
        try:
            return self._turn(token, *args)
        except InvalidRequest:
            raise
        except Exception:
            failed = True
            raise
        finally:
            with self._guard:
                self._active = None
            if failed or token.is_set():
                self._drop_rules()

    def move(self, data):
        args = decode_move(data, self.roster)
        if not self._slots.acquire(blocking=False):
            raise InvalidRequest(503, "本地 AI 正忙，请稍后重试。")
        started, token = time.monotonic(), Event()
        try:
            with self._guard:
                if self._closing:
                    raise InvalidRequest(503, "服务已停止。")
                job = self._worker.submit(self._run, token, args)
        except BaseException:
            self._slots.release()
            raise
        job.add_done_callback(lambda _: self._slots.release())
        try:
            result = job.result(timeout=self.timeout)
        except InvalidRequest:
            raise
        except WaitTimeout as err:
            with self._guard:
                self._interrupt(token)
            job.cancel()
            raise InvalidRequest(504, "思考时间过长，请降低思考档位后重试。") from err
        except Exception as err:
            logging.exception("本地推理失败")
            raise InvalidRequest(503, "本地推理暂时中断，请重试。") from err
        return dict(result, elapsedMs=round((time.monotonic() - started) * 1000, 1))

    def close(self):
        with self._guard:
            self._closing = True
            self._interrupt(self._active)
        self._worker.shutdown(wait=True, cancel_futures=True)
        self._drop_rules()
