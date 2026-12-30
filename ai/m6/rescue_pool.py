"""Opt-in actor pool for the rescue rule. Reuses the original binary protocol."""
import os
from pathlib import Path
import subprocess

from ..m3.pool import Actor, Pool


class _RescueActor(Actor):
    def __init__(self):
        self.proc = subprocess.Popen(
            ["node", str(Path(__file__).with_name("rescue_actor.js"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=256*1024,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt")


class RescuePool(Pool):
    def __init__(self, workers):
        if workers < 1:
            raise ValueError("救棋训练至少需要一个对弈进程")
        super().__init__(0)
        try:
            for _ in range(workers):
                self.actors.append(_RescueActor())
        except BaseException:
            self.close()
            raise

    def reset(self, games, config):
        if config.get("rules") != "rescue" or config["simulations"] < 2:
            raise ValueError("救棋训练需要新版规则和至少两次搜索")
        super().reset(games, config)
