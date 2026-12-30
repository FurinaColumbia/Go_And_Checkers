"""Loopback-only human play. No external network, training or file API."""
import argparse
from contextlib import closing
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sys
from threading import BoundedSemaphore
import webbrowser

from .registry import ACTIVE, KINDS
from .serving import Inference, InvalidRequest

HOST = "127.0.0.1"
PORT = 8731
GAME = Path(__file__).resolve().parents[2] / "吃棋.html"
MAX_BODY = 1_000_000


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("重复字段")
    return data


class Request(BaseHTTPRequestHandler):
    server_version = "Chiqi"
    sys_version = ""
    timeout = 5

    def log_message(self, *_):
        # Do not store user histories or browser headers in access logs.
        pass

    def _send(self, status, content, mime="application/json; charset=utf-8"):
        self.close_connection = True
        if not isinstance(content, bytes):
            content = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_error(self, code, message=None, explain=None):
        self._send(code, {"error": "不支持的请求。"})

    def _body(self):
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding"):
            raise InvalidRequest(400, "不支持编码后的请求。")
        if (len(self.headers.get_all("Content-Type", [])) != 1 or
                self.headers.get_content_type() != "application/json"):
            raise InvalidRequest(415, "请使用 JSON 格式。")
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit():
            raise InvalidRequest(411, "需要提供请求长度。")
        if len(sizes[0]) > 8 or int(sizes[0]) > MAX_BODY:
            raise InvalidRequest(413, "棋谱超过大小限制。")
        n = int(sizes[0])
        try:
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError()
            return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        except (ValueError, RecursionError) as err:
            raise InvalidRequest(400, "请求内容无法解析。") from err
        except TimeoutError as err:
            raise InvalidRequest(408, "接收请求超时。") from err

    def _dispatch(self):
        is_post = self.command == "POST"
        host = self.server.authority
        origins = self.headers.get_all("Origin", [])
        if (self.headers.get_all("Host", []) != [host]
                or (is_post or origins) and origins != ["http://" + host]
                or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")):
            raise InvalidRequest(403, "请在本机打开启动窗口给出的地址。")
        path = self.path.partition("?")[0]
        if is_post and path == "/api/move":
            return self._send(200, self.server.inference.move(self._body()))
        if not is_post:
            if path == "/":
                return self._send(200, self.server.page, "text/html; charset=utf-8")
            if path == "/api/models":
                return self._send(200, self.server.inference.info())
            if path == "/favicon.ico":
                return self._send(204, b"")
        if path in ("/", "/api/move", "/api/models"):
            raise InvalidRequest(405, "此接口不接受该请求方式。")
        raise InvalidRequest(404, "没有该页面或接口。")

    def do_GET(self):
        try:
            self._dispatch()
        except InvalidRequest as err:
            self._send(err.status, {"error": str(err)})

    do_HEAD = do_POST = do_GET

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            # A tab can be closed, or a request cancelled during thinking.
            pass


class LocalServer(ThreadingHTTPServer):
    """Allow a small number of browser connections without unlimited worker threads."""
    allow_reuse_address = False
    request_queue_size = 12

    def __init__(self, port, inference):
        self.inference = inference
        self.page = GAME.read_bytes()
        self._slots = BoundedSemaphore(12)
        super().__init__((HOST, port), Request)
        self.authority = HOST if self.server_port == 80 else f"{HOST}:{self.server_port}"
        self.url = "http://" + self.authority + "/"

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._slots.release()


def main(argv=None):
    parser = argparse.ArgumentParser(description="本机吃棋人机对战", prog="吃棋人机.cmd")
    parser.add_argument("--label", default=ACTIVE, help=f"模型组，默认 {ACTIVE}")
    parser.add_argument("--kind", choices=KINDS, default="champions", help="选择常用、候选或初始版本")
    parser.add_argument("--port", type=int, default=PORT, help=f"默认 {PORT}，0 表示自动选择空闲端口")
    parser.add_argument("--device", choices=("cpu", "cuda", "auto"), default="auto", help="默认自动选择设备")
    parser.add_argument("--no-browser", action="store_true", help="只显示网址，由你自行打开")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("端口应在 0 至 65535 之间")
    try:
        print("正在校验并预热本机四档模型…", flush=True)
        with closing(Inference(args.label, args.kind, args.device)) as engine:
            with LocalServer(args.port, engine) as server:
                print(server.url, flush=True)
                group = {"champions":"常用模型", "candidates":"候选模型", "initial":"初始模型"}[args.kind]
                print(f"吃棋　{args.label}　{group}　{engine.device.upper()}　固定本次启动时的模型版本。")
                print("　".join(f"{e['tier']} {e['step']} 步" for e in engine.roster.values()))
                print("请保留此窗口。按 Ctrl+C 停止服务。", flush=True)
                if not args.no_browser:
                    try:
                        opened = webbrowser.open_new_tab(server.url)
                    except (webbrowser.Error, OSError):
                        opened = False
                    if not opened:
                        print("请用浏览器打开上方地址。")
                if os.environ.get("CHIQI_CONSOLE_CHILD")=="1":
                    from threading import Thread
                    def close_with_console():
                        sys.stdin.read()
                        server.shutdown()
                    Thread(target=close_with_console,daemon=True).start()
                server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        print("人机服务已停止。")
    except OSError as err:
        if err.errno == errno.EADDRINUSE or getattr(err, "winerror", None) in (10013, 10048):
            print(f"端口 {args.port} 不可用。请先在之前的对战窗口按 Ctrl+C，"
                  "或在启动命令后加 --port 0 自动选择空闲端口。", file=sys.stderr)
        else:
            print(f"无法启动本地对战。请检查 Node 和模型文件是否可用。\n{err}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, KeyError, EOFError) as err:
        print(f"本地模型初始化失败。{err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
