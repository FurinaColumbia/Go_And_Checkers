"""Local M6 service contract, rule replay, background worker recovery and real CPU models."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from threading import Event, Thread
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai.client import Chiqi
from ai.m6.server import GAME, HOST, MAX_BODY, LocalServer
from ai.m6.serving import Inference, LEVELS
from ai.m6.registry import DEFAULT, NAMES, load_roster


def record(actions=(), limit=300):
    return dict(format="chiqi/1", maxTurns=limit, actions=list(actions))


class TestLocalAddress(unittest.TestCase):
    def test_browser_omits_default_http_port(self):
        # Avoid claiming the machine's real HTTP port in this test.
        with patch("http.server.ThreadingHTTPServer.__init__", return_value=None):
            with patch.object(LocalServer, "server_port", 80, create=True):
                server = LocalServer(80, None)
                self.assertEqual(server.authority, HOST)
                self.assertEqual(server.url, f"http://{HOST}/")


class TestLocalPlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = load_roster(DEFAULT, "initial")
        cls.eng = Inference(kind="initial", device="cpu")
        cls.addClassCleanup(cls.eng.close)
        cls.env = Chiqi()
        cls.addClassCleanup(cls.env.close)
        cls.layout = cls.env.call("topology")
        cls.server = LocalServer(0, cls.eng)
        cls.addClassCleanup(cls.server.server_close)
        thread = Thread(target=cls.server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 5)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, method, path, obj=None, **extra):
        payload = obj if obj is None or isinstance(obj, bytes) else json.dumps(obj).encode()
        headers = dict(Origin=self.server.url.rstrip("/"), **{"Content-Type": "application/json"})
        headers.update(extra)
        conn = HTTPConnection(HOST, self.server.server_port, timeout=20)
        try:
            conn.request(method, path, payload, {k: v for k,v in headers.items() if v is not None})
            r = conn.getresponse()
            buf = r.read()
            self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(r.getheader("Cache-Control"), "no-store")
            if r.getheader("Content-Type").startswith("application/json"):
                obj = json.loads(buf)
                if r.status >= 400:
                    self.assertEqual(list(obj), ["error"])
                    self.assertNotIn("Traceback", str(obj))
                return r.status, obj
            return r.status, buf
        finally:
            conn.close()

    def body(self, actions=(), tier="Luna", level="fast", limit=300):
        return dict(tier=tier, level=level, sha256=self.refs[tier]["sha256"], record=record(actions,limit))

    def move(self, body):
        code, res = self.request("POST", "/api/move", body)
        self.assertEqual(code, 200, res)
        self.assertEqual(res["tier"],body["tier"])
        self.assertEqual(res["sha256"],body["sha256"])
        self.assertEqual(res["step"],self.refs[body["tier"]]["step"])
        self.assertEqual(res["simulations"],LEVELS[body["level"]])
        self.assertGreater(res["elapsedMs"],0)
        before = self.env.call("restore",record=body["record"])
        p = before
        for a in res["actions"]:
            self.assertEqual(before["toPlay"],p["toPlay"])
            self.assertEqual(before["turn"],p["turn"])
            self.assertIn(a,p["legal"])
            p = self.env.call("step", action=a)
        self.assertFalse(p["chain"])
        self.assertEqual(p["turn"],before["turn"]+1)
        self.assertNotEqual(p["toPlay"],before["toPlay"])
        return res["actions"], p

    def action(self, source, target):
        points = {p["name"]:p["id"] for p in self.layout["points"]}
        return next(a["id"] for a in self.layout["actions"]
                    if a["from"]==points[source] and a["to"]==points[target])

    def test_only_local_game_and_frozen_metadata(self):
        self.assertEqual(self.server.server_address[0],"127.0.0.1")
        self.assertEqual(self.request("GET","/",Origin=None),(200,GAME.read_bytes()))
        code, data = self.request("GET","/api/models",Origin=None)
        self.assertEqual(code,200)
        self.assertEqual(data["device"],"cpu")
        self.assertEqual(data["levels"],LEVELS)
        self.assertEqual(data["kind"],"initial")
        self.assertEqual(tuple(e["tier"] for e in data["models"]),NAMES)
        for e in data["models"]:
            self.assertEqual(e,{k:v for k,v in self.refs[e["tier"]].items() if k!="path"})
        for path in ["/../README.md", "/training-runs/M6-01/models/roster.json", "/api/models/..", "/ai/m6/server.py"]:
            self.assertEqual(self.request("GET",path)[0],404)
        self.assertEqual(self.request("GET","/api/move")[0],405)
        self.assertEqual(self.request("OPTIONS","/api/move")[0],501)

    def test_same_origin_json_only(self):
        url = "/api/move"
        for headers in [{"Host":"wrong.example"}, {"Origin":"https://wrong.example"},
                        {"Origin":"null"}, {"Origin":None}, {"Sec-Fetch-Site":"cross-site"}]:
            self.assertEqual(self.request("POST",url,self.body(),**headers)[0],403)
        for headers,code in [({"Content-Type":"text/plain"},415),({"Content-Length":str(MAX_BODY+1)},413),
                             ({"Content-Length":"-1"},411),({"Transfer-Encoding":"chunked"},400)]:
            self.assertEqual(self.request("POST",url,self.body(),**headers)[0],code)
        for raw in [b'{"tier":1,"tier":2}',b"[]",b"null",b"\xff",b"[["*1200]:
            self.assertEqual(self.request("POST",url,raw)[0],400)

    def test_invalid_history_and_weights(self):
        q=self.body()
        for item in [dict(q,tier="../Luna"),dict(q,level="unknown"),dict(q,tier={}),
                     dict(q,simulations=999),dict(q,record=dict(record(),board=[])),
                     *[self.body([v]) for v in (False,-1,"60",0.0,1281)],
                     *[self.body(limit=v) for v in (True,1,1001,3.0)],self.body([0]*243,limit=2)]:
            self.assertEqual(self.request("POST","/api/move",item)[0],400)
        self.assertEqual(self.request("POST","/api/move",dict(q,sha256="0"*64))[0],409)
        first = [60,61,53,120,self.action("I5","I7")]
        for illegal in [[60,60],[1280],[1279,1279],[1279,1279,0],
                        [60,1,61,2,0],first+[1279],first+[self.action("I7","I5")],
                        first+[1280,1279,self.action("I7","I5")]]:
            self.assertEqual(self.request("POST","/api/move",self.body(illegal))[0],422)
        self.move(q)

    def test_models_and_levels(self):
        for tier,level in zip(NAMES, reversed(LEVELS), strict=True):
            body = self.body([60],tier,level)
            actions,_ = self.move(body)
            self.assertEqual(actions,self.move(body)[0])

    def test_chained_replies_and_capture_stop(self):
        # Bias a test policy toward a known two-hop line; use the real tree and rules.
        for start, moves, captures in [([60,61,53,120],[("I5","I7"),("I7","G9")],0),
                ([1,0,4,120,5,118,18,115,31,116],[("F9","D4"),("D4","B2")],1)]:
            expected = [self.action(*pair) for pair in moves]
            def bias(tier,x):
                y = np.full((len(x),1282), -50., np.float32)
                y[:,-1] = 0.
                for i,p in enumerate(x):
                    y[i,expected[int(p[10].any())]] = 50.
                return y
            with patch.object(self.eng,"_predict",bias):
                reply,p = self.move(self.body(start))
                self.assertEqual(reply,expected)
                self.assertEqual(len(p["last"]["captured"]),captures)
                self.assertEqual(self.move(self.body(start+[expected[0]]))[0],expected[1:])
            # A real model on a partial jump must still finish exactly this turn.
            response, end = self.move(self.body(start+[expected[0]],limit=len(start)+1))
            self.assertEqual(end["terminal"],"limit")
            self.assertNotIn(1279,response)

    def test_pass_and_terminal_rules(self):
        for prefix in [[60,0,61,1,62,1279],[0,60,1,61,1279,62,2,63,1279]]:
            a,p = self.move(self.body(prefix))
            self.assertEqual(a,[1279])
            self.assertEqual(p["terminal"],"passes")
        a,_ = self.move(self.body([60,0,61,1,62,1279,63,2,1279]))
        self.assertNotIn(1279,a)

    def test_short_game_all_four_seats(self):
        a=[]
        for i in range(16):
            line,p=self.move(self.body(a,NAMES[i%4],limit=16))
            a.extend(line)
            if p["terminal"]:
                break
        self.assertTrue(p["terminal"])
        self.assertEqual(self.env.call("restore",record=record(a,16)),
                         {k:v for k,v in p.items() if k not in ("switched","reward","actor")})
        self.assertEqual(self.request("POST","/api/move",self.body(a,limit=16))[0],422)

    def test_timeout_restarts_rules(self):
        # A slow inference must not leave old actions on the next request's stream.
        wait,entered = Event(),Event()
        original = self.eng._predict
        def slow(tier,x):
            entered.set()
            wait.wait(5)
            return original(tier,x)
        self.move(self.body())
        old = list(self.eng._children())
        with patch.object(self.eng,"_predict",slow),patch.object(self.eng,"timeout",.4):
            try:
                code,_ = self.request("POST","/api/move",self.body())
                self.assertTrue(entered.is_set())
                self.assertEqual(code,504)
            finally:
                wait.set()
        self.move(self.body([60]))
        for child in old:
            self.assertIsNotNone(child.poll())
            self.assertTrue(child.stdin.closed and child.stdout.closed)

    def test_only_two_outstanding_searches_and_pages_remain_available(self):
        entered, queued, release = Event(), Event(), Event()
        predict = self.eng._predict
        submit = self.eng._worker.submit

        def hold(tier, x):
            entered.set()
            self.assertTrue(release.wait(8))
            return predict(tier, x)

        def second(*args):
            job = submit(*args)
            queued.set()
            return job

        with ThreadPoolExecutor(2) as callers, patch.object(self.eng, "_predict", hold):
            try:
                first = callers.submit(self.request, "POST", "/api/move", self.body())
                self.assertTrue(entered.wait(5))
                with patch.object(self.eng._worker, "submit", second):
                    other = callers.submit(self.request, "POST", "/api/move", self.body([60]))
                    self.assertTrue(queued.wait(5))
                    self.assertEqual(self.request("POST", "/api/move", self.body())[0], 503)
                    self.assertEqual(self.request("GET", "/api/models")[0], 200)
            finally:
                release.set()
            self.assertEqual(first.result(10)[0], 200)
            self.assertEqual(other.result(10)[0], 200)


if __name__=="__main__":
    unittest.main()
