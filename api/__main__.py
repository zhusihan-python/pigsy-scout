"""UI 2.0 只读 API 的独立本地入口：仅监听 127.0.0.1。

    uv run --frozen --project api python -m api [--port 8802] [--legacy-url http://127.0.0.1:8800]

旧入口 `python -m pigsy_scout web` 不受影响；本进程不打开任何数据库。
"""

from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

from .app import DEFAULT_LEGACY_URL, FRONTEND_DIST, create_app

DEFAULT_PORT = 8802
LEGACY_URL_ENV = "PIGSY_UI2_LEGACY_URL"


def _loopback_legacy_url(value: str) -> str:
    """旧入口必须是 `http(s)://<回环 IP 字面量>:<端口>`，避免把旧版链接指到其他机器。"""
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise argparse.ArgumentTypeError(f"旧入口地址无法解析：{value!r}（应形如 {DEFAULT_LEGACY_URL}）") from None
    try:
        loopback = ipaddress.ip_address(parts.hostname or "").is_loopback
    except ValueError:
        loopback = False
    valid = (parts.scheme in ("http", "https") and loopback and port is not None and 1 <= port <= 65535
             and parts.path in ("", "/") and not parts.query and not parts.fragment
             and parts.username is None and parts.password is None)
    if not valid:
        raise argparse.ArgumentTypeError(f"旧入口地址必须是带端口的本机回环 IP 地址，如 {DEFAULT_LEGACY_URL}")
    return value.rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api", description="UI 2.0 只读 API（仅合成样例，仅监听回环）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口（只绑 127.0.0.1，默认 {DEFAULT_PORT}）")
    parser.add_argument("--legacy-url", dest="legacy_url", type=_loopback_legacy_url,
                        default=os.environ.get(LEGACY_URL_ENV) or DEFAULT_LEGACY_URL,
                        help=f"旧版工作台的本机地址（默认 {DEFAULT_LEGACY_URL}，环境变量 {LEGACY_URL_ENV} 可覆盖）")
    parser.add_argument("--dist", type=Path, default=FRONTEND_DIST, help="前端构建产物目录（默认 frontend/dist）")
    args = parser.parse_args(argv)

    import uvicorn

    app = create_app(legacy_url=args.legacy_url, dist_dir=args.dist)
    print(f"UI 2.0 只读 API（合成样例）: http://127.0.0.1:{args.port}/app · 旧入口 {args.legacy_url}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
