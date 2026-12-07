"""UI 2.0 API 的独立本地入口：仅监听 127.0.0.1。

M3 起可用 --real-config 指定真实来源（冻结快照、批次库、运营库），只读打开。
M4 起可用 --admin-config 指定本机管理配置（独立可写工作台），提供 /api/v1/admin/* 管理与调度；
管理库必须与只读数据源互不相同，且要求独占写锁，拿不到即拒绝启动。调度启动与停止方法：
进程内循环随服务启动（tick_interval_seconds>0 时），停止服务（Ctrl-C / SIGTERM）即停止调度，
进行中的定时运行由下一次 tick 的 recover() 标为中断。

    uv run --frozen --project api python -m api [--port 8802] [--legacy-url http://127.0.0.1:8800] \
        [--real-config api/real.local.json] [--admin-config api/admin.local.json]

旧入口 `python -m pigsy_scout web` 不受影响；不带 --real-config / --admin-config 时本进程不打开任何数据库。
"""

from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

from .app import DEFAULT_LEGACY_URL, FRONTEND_DIST, create_app
from .real import RealError

DEFAULT_PORT = 8802
LEGACY_URL_ENV = "PIGSY_UI2_LEGACY_URL"
REAL_CONFIG_ENV = "PIGSY_UI2_REAL_CONFIG"
ADMIN_CONFIG_ENV = "PIGSY_UI2_ADMIN_CONFIG"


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
    parser = argparse.ArgumentParser(prog="python -m api", description="UI 2.0 只读 API（仅监听回环；真实数据只读）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口（只绑 127.0.0.1，默认 {DEFAULT_PORT}）")
    parser.add_argument("--legacy-url", dest="legacy_url", type=_loopback_legacy_url,
                        default=os.environ.get(LEGACY_URL_ENV) or DEFAULT_LEGACY_URL,
                        help=f"旧版工作台的本机地址（默认 {DEFAULT_LEGACY_URL}，环境变量 {LEGACY_URL_ENV} 可覆盖）")
    parser.add_argument("--dist", type=Path, default=FRONTEND_DIST, help="前端构建产物目录（默认 frontend/dist）")
    parser.add_argument("--real-config", dest="real_config", type=Path,
                        default=os.environ.get(REAL_CONFIG_ENV) or None,
                        help=f"真实数据来源配置（冻结快照、批次库、运营库的相对路径）；环境变量 {REAL_CONFIG_ENV} 可覆盖。"
                             "不传则 mode=real 返回 503")
    parser.add_argument("--admin-config", dest="admin_config", type=Path,
                        default=os.environ.get(ADMIN_CONFIG_ENV) or None,
                        help=f"本机管理配置（独立可写工作台与调度循环）；环境变量 {ADMIN_CONFIG_ENV} 可覆盖。"
                             "不传则本服务只读，管理写入端点返回 503")
    args = parser.parse_args(argv)

    import uvicorn

    try:
        app = create_app(legacy_url=args.legacy_url, dist_dir=args.dist, real_config=args.real_config,
                         admin_config=args.admin_config)
    except RealError as exc:
        # 只打印原因码：异常原文可能含本机路径
        print(f"真实数据配置不可用：{exc.code}（{exc}）", flush=True)
        return 2
    except Exception as exc:
        code = getattr(exc, "code", "")
        print(f"管理配置不可用：{code or type(exc).__name__}（{exc}）", flush=True)
        return 2
    real_note = f" · 真实数据来自 {args.real_config.name}（只读）" if args.real_config else " · 未配置真实数据"
    admin_note = f" · 管理工作台已启用（来自 {args.admin_config.name}，写入需 CSRF）" if args.admin_config \
        else " · 只读（管理未配置）"
    print(f"UI 2.0 API: http://127.0.0.1:{args.port}/app · 旧入口 {args.legacy_url}{real_note}{admin_note}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
