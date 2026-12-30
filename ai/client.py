"""Synchronous local bridge to the exact game rules. Standard library only."""

import json
import subprocess
from pathlib import Path


class Chiqi:
    def __init__(self, node="node"):
        self.process = subprocess.Popen(
            [node, str(Path(__file__).with_name("bridge.js").resolve())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _exchange(self, payload):
        """Single caller, one line per request. Use a batch for several slots."""
        self.process.stdin.write(json.dumps(payload, allow_nan=False) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("The local game bridge exited")
        return json.loads(line)

    def call(self, op, slot=0, **args):
        reply = self._exchange(dict(op=op, slot=slot, **args))
        if not reply["ok"]:
            raise ValueError(reply["error"])
        return reply["result"]

    def batch(self, requests):
        """Each command returns its own ok/result or ok/error, in input order."""
        return self._exchange(list(requests))

    def close(self):
        if not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


if __name__ == "__main__":
    with Chiqi() as env:
        first = env.call("reset")
        print("Opening legal actions", len(first["legal"]))
        print("Center placed, next player", env.call("step", action=60)["toPlay"])
