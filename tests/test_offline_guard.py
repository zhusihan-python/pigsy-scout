"""tests/offline_guard 自检：非本机地址在解析 / 连接前被拦下，本机回环不受影响。"""

from __future__ import annotations

import http.server
import socket
import threading
import unittest
import urllib.request

from tests import offline_guard
from tests.offline_guard import ExternalNetworkBlocked

HOSTS = ("www.googleapis.com", "203.0.113.7", "find-tender.service.gov.uk", "2606:4700::1111")


class OfflineGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._proxy_ports = frozenset(offline_guard._system_proxy_ports())  # 安装前读取系统代理端口
        if not offline_guard.install():
            raise AssertionError(f"离线保护未安装（检查 {offline_guard.ENV_ALLOW}）")

    def setUp(self):
        self.addCleanup(offline_guard.reset_attempts)

    def test_installing_twice_keeps_one_layer(self):
        connect = socket.socket.connect
        self.assertTrue(offline_guard.install())
        self.assertIs(socket.socket.connect, connect)

    def test_external_resolution_and_connection_are_blocked_before_any_packet(self):
        for host in HOSTS:
            with self.subTest(host=host):
                with self.assertRaises(ExternalNetworkBlocked):
                    socket.getaddrinfo(host, 443)
                family = socket.AF_INET6 if ":" in host else socket.AF_INET
                with self.assertRaises(ExternalNetworkBlocked), socket.socket(family, socket.SOCK_STREAM) as s:
                    s.connect((host, 443))
                with self.assertRaises(ExternalNetworkBlocked), socket.socket(family, socket.SOCK_STREAM) as s:
                    s.connect_ex((host, 443))
                with self.assertRaises(ExternalNetworkBlocked):
                    urllib.request.urlopen(f"https://{host}/", timeout=5)
        self.assertEqual(len(offline_guard.attempts), len(HOSTS) * 4)

    def test_blocked_error_is_not_swallowed_as_a_network_error(self):
        # 不是 OSError / URLError：产品代码的网络错误分支不会把它改写成「读取失败」
        self.assertFalse(issubclass(ExternalNetworkBlocked, OSError))
        with self.assertRaises(ExternalNetworkBlocked):
            try:
                socket.getaddrinfo("www.googleapis.com", 443)
            except OSError:
                self.fail("不应被当作普通网络错误")

    def test_system_proxy_cannot_smuggle_requests_out(self):
        # 回环代理会让「只许连本机」形同虚设：urllib 不得再使用代理，代理端口本身也不许连接
        self.assertEqual(urllib.request.getproxies(), {})
        self.assertEqual(offline_guard.proxy_ports, self._proxy_ports)
        for port in self._proxy_ports:
            with self.subTest(port=port), self.assertRaises(ExternalNetworkBlocked):
                socket.create_connection(("127.0.0.1", port), timeout=5)
        self.assertEqual(len(offline_guard.attempts), max(len(self._proxy_ports), 0))

    def test_urllib_to_external_hosts_is_blocked_even_with_a_system_proxy(self):
        # 这是 2026-12-07 误发时走过的完整路径：urllib 打开器 + 系统回环代理
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler())
        with self.assertRaises(ExternalNetworkBlocked):
            opener.open(urllib.request.Request("https://www.googleapis.com/youtube/v3/commentThreads"), timeout=5)
        self.assertEqual(offline_guard.attempts, ["resolve www.googleapis.com:443"])

    def test_loopback_servers_and_clients_still_work(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *_args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        for host in ("127.0.0.1", "localhost"):
            with urllib.request.urlopen(f"http://{host}:{port}/", timeout=5) as resp:
                self.assertEqual(resp.read(), b"ok")
        self.assertEqual(offline_guard.attempts, [])


if __name__ == "__main__":
    unittest.main()
