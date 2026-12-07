"""测试辅助：在随机回环端口上起真实的 uvicorn 进程内服务，用标准库 http.client 发原始请求。"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

import http.client
import socket
import threading
import time
from pathlib import Path

import uvicorn

from api.app import create_app


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Server:
    """独立线程里的真实服务；`dist` 与旧入口地址均可指定。"""

    def __init__(self, *, dist: Path, legacy_url: str = "http://127.0.0.1:8800", app=None) -> None:
        self.port = free_port()
        self.dist = dist
        self.legacy_url = legacy_url
        self.app = app
        self._server = None
        self._thread = None

    def start(self) -> "Server":
        config = uvicorn.Config(self.app or create_app(legacy_url=self.legacy_url, dist_dir=self.dist), host="127.0.0.1",
                                port=self.port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("服务未在 10 秒内启动")
            time.sleep(0.02)
        return self

    def bound_addresses(self) -> list:
        return [sock.getsockname() for wrapped in self._server.servers for sock in (wrapped.sockets or [])]

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)
        if self._thread.is_alive():
            raise RuntimeError("服务未在 10 秒内退出")
        self._thread = None
        self._server = None

    def raw(self, path: str, method: str = "GET", headers: dict | None = None) -> tuple[int, dict, bytes]:
        """path 原样写入请求行，不做归一化，便于核对路径穿越。"""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            conn.close()


@contextlib.contextmanager
def running(dist: Path, *, app=None, legacy_url="http://127.0.0.1:8800") -> Iterator[Server]:
    """启动并在退出时关闭一个真实服务。"""
    server = Server(dist=dist, app=app, legacy_url=legacy_url).start()
    try:
        yield server
    finally:
        server.stop()
