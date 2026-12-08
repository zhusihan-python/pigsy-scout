"""测试离线保护：测试进程只允许连接本机回环地址，任何非本机的解析或连接都在发包前被拦下。

用法（与 `python -m unittest …` 的参数相同，退出码口径相同；出现外联尝试时整次运行判为失败）：
    python -W error::ResourceWarning tests/offline_guard.py discover -s tests
    python -W error::ResourceWarning tests/offline_guard.py tests.test_youtube_shared_rate_limit

- `install()` 给 `socket.getaddrinfo` 与 `socket.socket.connect / connect_ex` 加检查：非回环地址抛
  `ExternalNetworkBlocked`（不是 OSError / URLError，不会被产品代码的网络错误分支吞掉），并记入 `attempts`。
- 本机若配置了系统代理（macOS 上 urllib 自动使用 127.0.0.1:10808 这类回环代理），"只许连本机"会被代理绕过：
  因此安装时让 `urllib.request.getproxies` 返回空（流量直连，再由地址检查拦截），并禁止连接这些代理端口。
- 拦截不一定让单个用例失败（少数入口有宽泛的异常处理），所以运行器在结束时统一核对 `attempts`。
- 确需联网的检查由环境变量 `PIGSY_TESTS_ALLOW_EXTERNAL_NETWORK=1` 显式放行，并在启动时打印提示。
"""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
import os
import socket
import sys
import threading
import urllib.request
from urllib.parse import urlsplit

ENV_ALLOW = "PIGSY_TESTS_ALLOW_EXTERNAL_NETWORK"
_BYPASS_KEYS = frozenset({"no", "no_proxy"})
attempts: list[str] = []
_lock = threading.Lock()
_installed = False
_originals: dict[str, object] = {}
proxy_ports: frozenset[int] = frozenset()


def _extract_proxy_ports(proxies: Mapping[str, str]) -> frozenset[int]:
    ports: set[int] = set()
    for scheme, address in proxies.items():
        if str(scheme).strip().lower() in _BYPASS_KEYS:
            continue
        if not isinstance(address, str):
            continue
        text = address.strip()
        if not text:
            continue
        try:
            port = urlsplit(text if "://" in text else "http://" + text).port
        except ValueError:
            continue
        if port:
            ports.add(port)
    return frozenset(ports)


def _system_proxy_ports() -> frozenset[int]:
    ports: set[int] = set()
    getproxies = _originals.get("getproxies", urllib.request.getproxies)
    sources = [getproxies]
    # 环境变量含 no_proxy 时 urllib.request.getproxies() 会短路跳过平台系统代理；
    # 同时显式读取环境代理与平台系统代理，避免绕行列表或入口提前替换 getproxies 掩盖真实代理端口。
    for name in ("getproxies_environment", "getproxies_macosx_sysconf", "getproxies_registry"):
        getter = getattr(urllib.request, name, None)
        if getter is not None and getter is not getproxies:
            sources.append(getter)
    for getter in sources:
        try:
            proxies = getter()
        except Exception:  # noqa: BLE001 - 读不到系统代理配置时按没有处理
            continue
        if isinstance(proxies, Mapping):
            ports.update(_extract_proxy_ports(proxies))
    return frozenset(ports)


class ExternalNetworkBlocked(AssertionError):
    """测试试图访问非本机地址，已在解析 / 连接之前拦下。"""


def _is_local(host) -> bool:
    if host is None or host == "":
        return True  # 监听方或未指定地址
    text = str(host)
    if text in ("localhost", "0.0.0.0", "::") or text.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(text.strip("[]"))
    except ValueError:
        return False  # 非回环主机名：不做解析
    return address.is_loopback or address.is_unspecified


def _record(stage: str, target) -> None:
    with _lock:
        attempts.append(f"{stage} {target}")


def _reject(stage: str, target) -> None:
    _record(stage, target)
    raise ExternalNetworkBlocked(f"测试禁止访问非本机地址：{stage} {target}")


def install() -> bool:
    """安装保护；重复调用无副作用。放行环境变量存在时不安装并返回 False。"""
    global _installed
    if _installed:
        return True
    if os.environ.get(ENV_ALLOW) == "1":
        print(f"[offline_guard] {ENV_ALLOW}=1：未安装离线保护，本次运行允许外联", file=sys.stderr)
        return False
    global proxy_ports
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    _originals["getproxies"] = urllib.request.getproxies
    proxy_ports = _system_proxy_ports()

    def getproxies():  # 空代理表：urllib 直连，目的地才能被下面的地址检查看到
        return {}

    def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family in (socket.AF_INET, socket.AF_INET6, 0, socket.AF_UNSPEC) and not _is_local(host):
            _reject("resolve", f"{host}:{port}")
        return real_getaddrinfo(host, port, family, type, proto, flags)

    def _target(address):
        try:
            return f"{address[0]}:{address[1]}"
        except (TypeError, IndexError, KeyError):
            return str(address)

    def _blocked(self, address) -> bool:
        if self.family not in (socket.AF_INET, socket.AF_INET6):
            return False
        if not _is_local(address[0]):
            return True
        return len(address) > 1 and address[1] in proxy_ports  # 回环上的系统代理端口：连上它等于外联

    def connect(self, address):
        if _blocked(self, address):
            _reject("connect", _target(address))
        return real_connect(self, address)

    def connect_ex(self, address):
        if _blocked(self, address):
            _reject("connect", _target(address))
        return real_connect_ex(self, address)

    urllib.request.getproxies = getproxies
    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    _originals.update(getaddrinfo=real_getaddrinfo, connect=real_connect, connect_ex=real_connect_ex)
    _installed = True
    return True


def reset_attempts() -> list[str]:
    with _lock:
        taken, attempts[:] = list(attempts), []
    return taken


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    guarded = install()
    import unittest

    program = unittest.main(module=None, argv=["unittest", *args], exit=False)
    ok = program.result is not None and program.result.wasSuccessful()
    if guarded and attempts:
        ok = False
        print("\noffline_guard: 拦截到非本机网络访问，整次运行判为失败：", file=sys.stderr)
        for line in attempts:
            print(f"  - {line}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    # 以脚本方式启动时 tests/ 在 sys.path 上而项目根目录不在：与 `python -m unittest` 保持同一导入根
    sys.path[0] = os.getcwd()
    sys.exit(main())
