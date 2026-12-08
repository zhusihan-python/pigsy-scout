"""W1 本机回环只读 Web 工作台回归。

只用随代码交付的文件：演示样本 fixtures/web-demo（由 fixtures/fts-2026-11-30.json 生成，指标性质 simulated）
和 configs/validate-procurement.json。不读 data/，不联网；真实批次的 3 / 20 / 164 条只在本机单独核对，不进测试。
历史库、数据根目录都建在临时目录里。
"""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import io
import http.client
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from pigsy_scout import cli, web, webreplay, webstore
from pigsy_scout.webstore import WebStoreError

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "fixtures" / "web-demo"
BOAR_SHA256 = "dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7"  # design/pigsy-scout-boar.png


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


def text_of(body: bytes) -> str:
    import re
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body.decode("utf-8")))


class DemoBase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.base = Path(self._dir.name)
        self.root = self.base / "web-demo"
        shutil.copytree(DEMO, self.root)
        self.store = webstore.Store(self.root, "replay")
        self.app = web.App(self.store)

    def tearDown(self):
        self._dir.cleanup()

    def get(self, path, host="127.0.0.1:8765"):
        return self.app.get(path, host)

    def html(self, path):
        status, _, body = self.get(path)
        self.assertEqual(status, 200, path)
        return body.decode("utf-8")

    def notice_id(self, index=0):
        return self.store.batch("web-demo").bundle["evidence"][index][2]

    def startup(self, root=None):
        return webstore.Store(root or self.root, "replay").startup()


class ReplayVerification(DemoBase):
    """回放核对：清单里的文件 sha256，分必需与可选两级。"""

    def test_shipped_manifest_verifies(self):
        self.assertEqual(self.startup(DEMO), {"fatal": [], "optional": []})

    def test_changed_and_missing_originals_are_optional_not_fatal(self):
        first, second = self.notice_id(), self.notice_id(1)
        notice = self.root / "web-demo" / "notices" / f"{first}.json"
        notice.write_text(notice.read_text(encoding="utf-8") + " ", encoding="utf-8")
        (self.root / "web-demo" / "notices" / f"{second}.json").unlink()
        report = self.startup()
        self.assertEqual(report["fatal"], [])
        self.assertEqual(len(report["optional"]), 2, report)
        self.assertTrue(any(p.endswith("sha256 不一致") for p in report["optional"]), report)
        self.assertTrue(any(p.endswith("缺失") for p in report["optional"]), report)

    def test_missing_or_changed_snapshot_is_fatal(self):
        snapshot = self.root / "web-demo" / "snapshot-web-demo.json"
        snapshot.unlink()
        report = self.startup()
        self.assertEqual(len(report["fatal"]), 1, report)
        self.assertIn("snapshot-web-demo.json 缺失", report["fatal"][0])
        shutil.copy(DEMO / "web-demo" / "snapshot-web-demo.json", snapshot)
        snapshot.write_text(snapshot.read_text(encoding="utf-8") + " ", encoding="utf-8")
        report = self.startup()
        self.assertTrue(report["fatal"][0].endswith("sha256 不一致"), report)

    def test_manifest_absent_or_wrong_format_is_fatal(self):
        self.assertTrue(self.startup(self.base)["fatal"])
        (self.root / "manifest.json").write_text('{"format": "other"}', encoding="utf-8")
        self.assertTrue(self.startup()["fatal"])

    def test_manifest_entry_cannot_escape_the_root(self):
        manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        outside = self.base / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        manifest["files"].append({"path": "../outside.txt", "sha256": webstore.file_sha256(outside), "bytes": 1})
        (self.root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        report = self.startup()
        self.assertEqual(report["fatal"], [])
        self.assertEqual(len(report["optional"]), 1, report)
        self.assertIn("路径超出数据根目录", report["optional"][0])
        manifest["files"][-1]["path"] = "web-demo/../README.md"
        manifest["files"][-1]["sha256"] = webstore.file_sha256(self.root / "README.md")
        (self.root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.startup()["optional"], [])  # 解析后仍在根目录内：按清单正常核对

    def test_operational_mode_requires_snapshots_only(self):
        data = self.base / "data"
        spec = webstore.OPERATIONAL_BATCHES["ops-001"]
        (data / "ops-001").mkdir(parents=True)
        report = webstore.Store(data, "operational").startup()
        self.assertEqual(len(report["fatal"]), 3, report)  # ops-001 一份，ops-002 成员快照与诊断快照各一份
        shutil.copy(DEMO / "web-demo" / "snapshot-web-demo.json", data / "ops-001" / spec["snapshot"])
        self.assertEqual(len(webstore.Store(data, "operational").startup()["fatal"]), 2)
        self.assertEqual(report["optional"], [])  # 真实模式没有清单，历史库缺失不算在启动核对里

    def test_rebuild_is_byte_identical(self):
        target = self.base / "rebuilt"
        webreplay.build(ROOT, target)
        self.assertEqual(tree(target), tree(DEMO))
        with self.assertRaises(WebStoreError):
            webreplay.build(ROOT, target)  # 已有样本不覆盖
        webreplay.build(ROOT, target, force=True)
        self.assertEqual(tree(target), tree(DEMO))

    def test_demo_is_simulated_and_carries_no_operational_batch(self):
        manifest = json.loads((DEMO / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["batch"], {"id": "web-demo", "data_class": "simulated", "leads": 10, "notices": 10})
        self.assertEqual(manifest["source_package"], "fixtures/fts-2026-11-30.json")
        self.assertEqual(manifest["source_sha256"], webstore.file_sha256(ROOT / "fixtures" / "fts-2026-11-30.json"))
        snapshot = json.loads((DEMO / "web-demo" / "snapshot-web-demo.json").read_text(encoding="utf-8"))
        bundle = snapshot["bundle"]
        self.assertEqual((bundle["tasks"], bundle["events"]), ([], []))
        self.assertEqual(bundle["data_class"], "simulated")
        for path in DEMO.rglob("*"):
            if path.is_file():
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"ops-00[12]|Dundee|Abri|withdraw|ZCode", path)


class EvidenceVerification(DemoBase):
    """证据核对：原文 sha256 对快照里的冻结值，与回放清单核对分开。"""

    def test_every_original_matches_frozen_sha256(self):
        batch = self.store.batch("web-demo")
        for row in batch.bundle["evidence"]:
            original = batch.original(row)
            self.assertTrue(original["verified"], row[2])
            self.assertEqual(original["sha256"], row[7])
        self.assertEqual(len(batch.summaries()), 10)
        self.assertTrue(all(batch.summaries().values()))

    def test_summary_and_raw_come_from_the_same_verified_text(self):
        rid = self.notice_id()
        notice = self.store.batch("web-demo").notice(rid)
        raw = notice["original"]["raw"]
        self.assertEqual(notice["release"]["title"], json.loads(raw)["tender"]["title"])
        self.assertIn(webstore.text_sha256(raw), notice["frozen_sha256"])

    def test_changed_original_is_not_shown_and_summary_is_withheld(self):
        rid = self.notice_id()
        path = self.root / "web-demo" / "notices" / f"{rid}.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["tender"]["title"] = "篡改后的标题"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        batch = self.store.batch("web-demo")
        notice = batch.notice(rid)
        self.assertFalse(notice["verified"])
        self.assertIsNone(notice["release"])
        self.assertIsNone(batch.summaries()[rid])
        page = self.html(f"/batches/web-demo/notices/{rid}")
        self.assertIn("原文 sha256 与冻结快照不一致", page)
        self.assertNotIn("篡改后的标题", page)
        self.assertNotIn("raw-ocds", page)
        # 回放清单核对是另一回事：这里报的是「文件对清单」，且只算可选提示
        self.assertTrue(any(rid in p for p in self.startup()["optional"]))

    def test_manifest_failure_does_not_replace_evidence_check(self):
        (self.root / "manifest.json").unlink()
        self.assertTrue(self.startup()["fatal"])
        batch = self.store.batch("web-demo")
        self.assertTrue(batch.original(batch.bundle["evidence"][0])["verified"])

    def test_missing_original_keeps_frozen_pages(self):
        rid = self.notice_id()
        (self.root / "web-demo" / "notices" / f"{rid}.json").unlink()
        batch = self.store.batch("web-demo")
        self.assertIsNone(batch.original(batch.bundle["evidence"][0]))
        self.assertIsNone(batch.summaries()[rid])
        page = self.html(f"/batches/web-demo/notices/{rid}")
        self.assertIn("原文不可用", page)
        self.assertIn(f"公告 {rid}", page)
        self.assertNotIn("raw-ocds", page)
        listing = self.html("/batches/web-demo")
        self.assertEqual(listing.count("data-lead-row="), 10)

    def test_batch_and_diagnostic_reports_match_frozen(self):
        batch = self.store.batch("web-demo")
        self.assertIsNone(batch.difference)
        self.assertEqual(batch.report, batch.frozen_report)
        self.assertIsNone(self.store.diagnostic(batch))


class TableShape(DemoBase):
    def test_every_table_row_has_as_many_cells_as_the_header(self):
        """浏览器会把缺 <td> 的内容挪到表格外，造成整行错位；这里按源码逐表核对格数。"""

        import re
        for path in ("/batches", "/batches/web-demo", "/batches/web-demo/notices/" + self.notice_id()):
            html = self.html(path)
            for index, table in enumerate(re.findall(r"<table>(.*?)</table>", html, re.S)):
                head = len(re.findall(r"<th[ >]", table))
                rows = {len(re.findall(r"<td[ >]", row)) for row in re.findall(r"<tr[^>]*data-.*?</tr>", table, re.S)}
                self.assertEqual(rows, {head}, (path, index, head, rows))

class LeadKeyBinding(unittest.TestCase):
    """证据按完整 lead_key [OCID, 轮次, 标段] 绑定，口径同 metrics._pool_leads。"""

    def row(self, ocid, release, round_id, lots, sha):
        return ["find_tender", ocid, release, "2026-11-01T00:00:00Z", "2026-11-01T00:00:00Z", "v-1", round_id, sha, lots]

    def bundle(self):
        return {"evidence": [
            self.row("ocds-a", "1-2026", "R1", ["1", "2"], "s1"),
            self.row("ocds-a", "2-2026", "R2", ["1"], "s2"),
            self.row("ocds-b", "3-2026", "R1", [], "s3"),
        ]}

    def test_verified_lot_binds_round_and_lot(self):
        bundle = self.bundle()
        lead = {"ocid": "ocds-a", "round_id": "R1", "lot_id": "2"}
        self.assertEqual([r[2] for r in webstore.evidence_rows_for(bundle, lead)], ["1-2026"])
        lead = {"ocid": "ocds-a", "round_id": "R2", "lot_id": "1"}
        self.assertEqual([r[2] for r in webstore.evidence_rows_for(bundle, lead)], ["2-2026"])

    def test_whole_tender_lead_takes_every_row_of_the_demand(self):
        lead = {"ocid": "ocds-a", "round_id": "*", "lot_id": "*"}
        self.assertEqual([r[2] for r in webstore.evidence_rows_for(self.bundle(), lead)], ["1-2026", "2-2026"])

    def test_legacy_rows_match_by_lot_column(self):
        rows = [self.row("ocds-a", "1-2026", "9", ["1"], "s1")[:8]]
        self.assertEqual(len(webstore.evidence_rows_for({"evidence": rows},
                                                         {"ocid": "ocds-a", "round_id": "R1", "lot_id": "9"})), 1)
        self.assertEqual(webstore.evidence_rows_for({"evidence": rows},
                                                    {"ocid": "ocds-a", "round_id": "R1", "lot_id": "1"}), [])

    def test_binding_fingerprint_must_equal_frozen_value(self):
        from pigsy_scout.metrics import fingerprint
        bundle = self.bundle()
        lead = {"ocid": "ocds-a", "round_id": "R1", "lot_id": "2", "evidence_count": 1,
                "evidence_sha256": fingerprint(["s1"])}
        self.assertTrue(webstore.evidence_binding(bundle, lead))
        lead["evidence_sha256"] = fingerprint(["s2"])
        self.assertFalse(webstore.evidence_binding(bundle, lead))

    def test_lead_lookup_needs_the_whole_key(self):
        batch = webstore.Store(DEMO, "replay").batch("web-demo")
        lead = batch.leads()[0]
        self.assertEqual(json.loads(lead["lead_key"]), [lead["ocid"], "*"])  # 整包线索：两元素键
        found = batch.lead(lead["ocid"], lead["round_id"], lead["lot_id"])
        self.assertEqual(found["lead_key"], lead["lead_key"])
        for wrong in (("别的轮次", "*"), ("*", "1"), ("ocds-other", "*")):
            with self.assertRaises(WebStoreError):
                batch.lead(lead["ocid"], wrong[0], wrong[1])
        key = ["ocds-x", "P/ABRI 0976/2024", "1"]
        three = {"round_id": "P/ABRI 0976/2024"}
        self.assertTrue(webstore.lead_key_matches(key, three, "ocds-x", "P/ABRI 0976/2024", "1"))
        self.assertFalse(webstore.lead_key_matches(key, three, "ocds-x", "P/ABRI 0977/2024", "1"))


class IngestChannel(unittest.TestCase):
    def test_channels_are_labelled_independently_of_display_mode(self):
        self.assertEqual(webstore.ingest_channel("ops-002-1", "operational"), webstore.INGEST["api"])
        self.assertEqual(webstore.ingest_channel("ops-002-1+web-replay", "operational"), webstore.INGEST["web-replay"])
        self.assertEqual(webstore.ingest_channel("ops-001-1", "operational"), webstore.INGEST["api"])
        self.assertEqual(webstore.ingest_channel("anything-else", "replay"), webstore.INGEST["package-replay"])
        self.assertEqual(webstore.ingest_channel("x+manual", "operational"), webstore.INGEST["unknown"])
        self.assertEqual(webstore.ingest_channel(None, "operational"), webstore.INGEST["unknown"])

    def test_batch_counts_by_channel(self):
        batch = webstore.Store(DEMO, "replay").batch("web-demo")
        self.assertEqual(batch.ingest_counts(), {webstore.INGEST["package-replay"]: 10})


class RootResolution(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.project = Path(self._dir.name) / "project"
        (self.project / "fixtures").mkdir(parents=True)
        shutil.copytree(DEMO, self.project / "fixtures" / "web-demo")

    def tearDown(self):
        self._dir.cleanup()

    def make_data(self):
        data = self.project / "data"
        for batch_id, spec in webstore.OPERATIONAL_BATCHES.items():
            folder = data / spec["directory"]
            folder.mkdir(parents=True)
            shutil.copy(DEMO / "web-demo" / "snapshot-web-demo.json", folder / spec["snapshot"])
            if spec["diagnostic"]:
                shutil.copy(DEMO / "web-demo" / "snapshot-web-demo.json", folder / spec["diagnostic"])

    def test_without_data_uses_replay_and_with_data_uses_operational(self):
        self.assertEqual(webstore.resolve_root(self.project, replay=False)[1], "replay")
        self.assertEqual(webstore.resolve_root(self.project, replay=True)[1], "replay")
        self.make_data()
        self.assertEqual(webstore.resolve_root(self.project, replay=False)[1], "operational")
        self.assertEqual(webstore.resolve_root(self.project, replay=True)[1], "replay")

    def test_explicit_root_to_a_recorded_sample_is_labelled_replay(self):
        resolved, mode = webstore.resolve_root(self.project, replay=False, root=self.project / "fixtures" / "web-demo")
        self.assertEqual((resolved, mode), ((self.project / "fixtures" / "web-demo").resolve(), "replay"))
        self.make_data()
        resolved, mode = webstore.resolve_root(self.project, replay=False, root=self.project / "data")
        self.assertEqual(mode, "operational")
        with self.assertRaises(WebStoreError):
            webstore.resolve_root(self.project, replay=True, root=self.project / "data")
        with self.assertRaises(WebStoreError):
            webstore.resolve_root(self.project, replay=False, root=self.project / "nowhere")

    def test_modes_expose_only_their_own_batches(self):
        self.assertEqual(list(webstore.Store(DEMO, "replay").batches), ["web-demo"])
        self.assertEqual(list(webstore.Store(DEMO, "operational").batches), ["ops-001", "ops-002"])


class HttpServer(unittest.TestCase):
    """真实套接字上的回环服务：演示样本一份、带历史库的真实模式一份。"""

    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.TemporaryDirectory()
        base = Path(cls._dir.name)
        cls.replay_root = base / "web-demo"
        shutil.copytree(DEMO, cls.replay_root)

        cls.live_root = base / "data"
        folder = cls.live_root / "ops-001"
        folder.mkdir(parents=True)
        shutil.copy(DEMO / "web-demo" / "snapshot-web-demo.json", folder / webstore.OPERATIONAL_BATCHES["ops-001"]["snapshot"])
        database = folder / webstore.OPERATIONAL_BATCHES["ops-001"]["database"]
        previous = os.getcwd()
        try:
            os.chdir(ROOT)
            config = str(ROOT / webreplay.DEMO_CONFIG)
            argv = ["run", "--config", config, "--db", str(database), "--observed-at", webreplay.OBSERVED_AT]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(argv)
        finally:
            os.chdir(previous)
        assert code == 0, code
        cls.live_tree = tree(cls.live_root)
        cls.servers = {}
        for name, root, mode in (("replay", cls.replay_root, "replay"), ("live", cls.live_root, "operational")):
            server = web.Server(0, web.App(webstore.Store(root, mode)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cls.servers[name] = (server, thread)

    @classmethod
    def tearDownClass(cls):
        for server, thread in cls.servers.values():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        cls._dir.cleanup()

    def request(self, name, method, path, host=None, body=None):
        server = self.servers[name][0]
        host = host or f"127.0.0.1:{server.server_address[1]}"
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        conn.request(method, path, body=body, headers={"Host": host})
        response = conn.getresponse()
        data = response.read()
        headers = dict(response.getheaders())
        conn.close()
        return response.status, headers, data

    def test_binds_loopback_only(self):
        for server, _ in self.servers.values():
            self.assertEqual(server.server_address[0], "127.0.0.1")

    def test_root_redirect_has_no_body_and_length_zero(self):
        for name in self.servers:
            status, headers, data = self.request(name, "GET", "/")
            self.assertEqual((status, headers["Location"]), (303, "/batches"), name)
            self.assertEqual(headers["Content-Length"], "0", name)
            self.assertEqual(data, b"", name)

    def test_static_urls_return_css_and_boar(self):
        for name in self.servers:
            status, headers, data = self.request(name, "GET", "/static/app.css")
            self.assertEqual((status, headers["Content-Type"]), (200, "text/css; charset=utf-8"), name)
            self.assertTrue(data.startswith(b":root"), name)
            status, headers, data = self.request(name, "GET", "/static/boar.png")
            self.assertEqual((status, headers["Content-Type"]), (200, "image/png"), name)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), name)
            self.assertEqual(hashlib.sha256(data).hexdigest(), BOAR_SHA256, name)
            self.assertEqual(headers["Content-Length"], str(len(data)), name)

    def test_body_length_matches_header_on_every_page(self):
        paths = ["/batches", "/batches/web-demo"]
        batch = webstore.Store(self.replay_root, "replay").batch("web-demo")
        lead = batch.leads()[0]
        paths.append(f"/batches/web-demo/leads/{lead['ocid']}/*/*")
        paths.append(f"/batches/web-demo/notices/{batch.bundle['evidence'][0][2]}")
        for path in paths:
            status, headers, data = self.request("replay", "GET", path)
            self.assertEqual(status, 200, path)
            self.assertEqual(int(headers["Content-Length"]), len(data), path)
            self.assertEqual(headers["Cache-Control"], "no-store")

    def test_demo_pages(self):
        status, _, data = self.request("replay", "GET", "/batches/web-demo")
        page = data.decode("utf-8")
        self.assertEqual((status, page.count("data-lead-row=")), (200, 10))
        self.assertIn("回放样本 · 演示批次", page)
        self.assertIn("0/0，暂无数据", page.split('id="rate-confirmation"')[1].split("</div>")[0])
        self.assertIn("0/0，暂无数据", page.split('id="rate-quote"')[1].split("</div>")[0])
        self.assertIn("simulated", page)
        self.assertNotIn("data-task-row", page)

    def test_live_pages_read_originals_from_the_database(self):
        server = self.servers["live"][0]
        store = webstore.Store(self.live_root, "operational")
        batch = store.batch("ops-001")
        self.assertEqual(batch.ingest_counts(), {webstore.INGEST["api"]: 10})
        rid = batch.bundle["evidence"][0][2]
        status, _, data = self.request("live", "GET", f"/batches/ops-001/notices/{rid}")
        self.assertEqual(status, 200)
        self.assertIn("原文 sha256 与冻结快照一致", data.decode("utf-8"))
        self.assertIn("真实运营数据 · 只读", data.decode("utf-8"))

    def test_sequential_and_parallel_requests_then_clean_shutdown(self):
        store = webstore.Store(self.live_root, "operational")
        leads = store.batch("ops-001").leads()[:3]
        paths = [f"/batches/ops-001/leads/{lead['ocid']}/*/*" for lead in leads]
        paths += [f"/batches/ops-001/notices/{r[2]}" for r in store.batch("ops-001").bundle["evidence"][:5]]
        paths.append("/batches/ops-001")
        for path in paths * 3:
            self.assertEqual(self.request("live", "GET", path)[0], 200, path)
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda p: self.request("live", "GET", p)[0], paths * 4))
        self.assertEqual(set(results), {200})
        self.assertEqual(tree(self.live_root), self.live_tree)  # 没有日志文件，库没动

    def test_server_can_be_stopped_and_restarted(self):
        server, thread = self.servers.pop("replay")
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        again = web.Server(0, web.App(webstore.Store(self.replay_root, "replay")))
        thread = threading.Thread(target=again.serve_forever, daemon=True)
        thread.start()
        self.servers["replay"] = (again, thread)
        self.assertEqual(self.request("replay", "GET", "/static/boar.png")[0], 200)

    def test_scope_refusals(self):
        cases = [("GET", "/static/../web.py"), ("GET", "/static/app.css/../boar.png"),
                 ("GET", "/batches/web-demo/notices/../../manifest.json"), ("GET", "/batches/web-demo/notices/..%2f..%2fmanifest.json"),
                 ("GET", "/batches/ops-001"), ("GET", "/batches/web-demo?x=1"), ("GET", "/batches/web-demo/leads/bad/x/y"),
                 ("GET", "/batches/web-demo/notices/nope-2026"), ("GET", "/nope"), ("POST", "/batches"),
                 ("PUT", "/batches"), ("DELETE", "/batches"), ("HEAD", "/batches")]
        for method, path in cases:
            with self.subTest(method=method, path=path):
                self.assertIn(self.request("replay", method, path)[0], (404, 405))
        self.assertEqual(self.request("replay", "POST", "/batches")[1]["Allow"], "GET")
        self.assertEqual(self.request("replay", "GET", "/batches", host="evil.example:80")[0], 403)
        with socket.create_connection(self.servers["replay"][0].server_address, timeout=10) as raw:
            raw.sendall(b"GET /batches HTTP/1.1\r\n\r\n")  # 没有 Host 头
            self.assertEqual(raw.recv(64).split(b" ")[1], b"403")
        self.assertEqual(self.request("replay", "GET", "/batches", host="localhost")[0], 200)


class StartupEntry(unittest.TestCase):
    """经真实启动入口（python3 -m pigsy_scout web 子进程）核对：必需项缺了不启动，可选项缺了提示并启动。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.base = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def copy_root(self, name="web-demo"):
        root = self.base / name
        shutil.copytree(DEMO, root)
        return root

    def isolated_wb(self, name="wb.sqlite"):
        """本用例自己的工作台库路径。W1 子进程只核对历史批次的启动行为；不传的话会解析到仓库的
        data/workbench*.sqlite，两个解释器并行跑时会争用同一个库而被独占写锁拒绝。"""

        return ["--workbench-db", str(self.base / name)]

    def launch(self, argv, cwd=ROOT):
        """起子进程，等到它打出地址行（或退出）。返回 (proc, 首行)；其余输出留在 self.lines。"""

        argv = list(argv)
        proc = subprocess.Popen([sys.executable, "-m", "pigsy_scout", "web", "--port", "0", *argv], cwd=cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        lines = queue.Queue()

        def pump(stream, tag):
            for line in stream:
                lines.put(f"{tag}{line.rstrip()}")

        for stream, tag in ((proc.stdout, "out"), (proc.stderr, "err")):
            threading.Thread(target=pump, args=(stream, tag), daemon=True).start()
        deadline, first = time.monotonic() + 20, None
        while time.monotonic() < deadline:
            try:
                first = lines.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and lines.empty():
                    break
                continue
            if first.startswith("outPigsy Scout Web") or first.startswith("err"):
                break
        self.lines, self.proc = lines, proc
        return proc, first

    def finish(self, proc):
        """等到进程退出并关掉管道；返回退出码。"""

        code = proc.wait(timeout=10)
        for stream in (proc.stdout, proc.stderr):
            stream.close()
        return code

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.lines.get(timeout=0.2))
            except queue.Empty:
                return out

    def stop(self, proc):
        """Ctrl-C（SIGINT）结束前台服务，正常应退出 0。"""

        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        return self.finish(proc)

    def fetch(self, first, path):
        port = int(first.rsplit(":", 1)[1].split("/")[0])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", path)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, data.decode("utf-8")

    def test_missing_optional_original_starts_with_a_hint(self):
        root = self.copy_root()
        batch = webstore.Store(root, "replay").batch("web-demo")
        rid = batch.bundle["evidence"][0][2]
        (root / "web-demo" / "notices" / f"{rid}.json").unlink()
        proc, first = self.launch(["--root", str(root), *self.isolated_wb("missing.sqlite")])
        try:
            self.assertTrue(first.startswith("outPigsy Scout Web · http://127.0.0.1:"), first)
            self.assertTrue(any("提示：1 份公告原文" in line for line in self.drain()))
            status, page = self.fetch(first, "/batches/web-demo")
            self.assertEqual((status, page.count("data-lead-row=")), (200, 10))
            self.assertIn("1 份公告原文缺失或与回放清单不符", page)
            self.assertIn("0/0，暂无数据", page.split('id="rate-confirmation"')[1].split("</div>")[0])
            status, page = self.fetch(first, f"/batches/web-demo/notices/{rid}")
            self.assertEqual(status, 200)
            self.assertIn("原文不可用", page)
        finally:
            self.assertEqual(self.stop(proc), 0)

    def test_changed_optional_original_starts_and_withholds_text(self):
        root = self.copy_root()
        batch = webstore.Store(root, "replay").batch("web-demo")
        rid = batch.bundle["evidence"][3][2]
        path = root / "web-demo" / "notices" / f"{rid}.json"
        original = path.read_text(encoding="utf-8")
        path.write_text(original + " ", encoding="utf-8")  # 只多一个空格：sha256 变了，内容看不出差别
        proc, first = self.launch(["--root", str(root), *self.isolated_wb("changed.sqlite")])
        try:
            self.assertTrue(first.startswith("outPigsy Scout Web"), first)
            self.assertTrue(any("提示：1 份公告原文" in line for line in self.drain()))
            status, page = self.fetch(first, f"/batches/web-demo/notices/{rid}")
            self.assertEqual(status, 200)
            self.assertIn("原文 sha256 与冻结快照不一致", page)
            self.assertNotIn("raw-ocds", page)
        finally:
            self.assertEqual(self.stop(proc), 0)

    def test_clean_checkout_without_data_falls_back_to_replay(self):
        project = self.base / "project"
        shutil.copytree(ROOT / "pigsy_scout", project / "pigsy_scout", ignore=shutil.ignore_patterns("__pycache__"))
        (project / "fixtures").mkdir()
        shutil.copytree(DEMO, project / "fixtures" / "web-demo")
        self.assertFalse((project / "data").exists())
        # 工作台库放在项目外的本用例临时目录：项目内仍没有 data/，保留「无 data/ 时回退」的真实断言
        proc, first = self.launch([*self.isolated_wb("fallback.sqlite")], cwd=project)
        try:
            self.assertTrue(first.startswith("outPigsy Scout Web"), first)
            output = self.drain()
            self.assertTrue(any("回放样本 · 演示批次" in line for line in output), output)
            self.assertFalse(any("提示：" in line for line in output), output)
            self.assertEqual(self.fetch(first, "/batches/web-demo")[0], 200)
            self.assertEqual(self.fetch(first, "/batches/ops-001")[0], 404)
        finally:
            self.assertEqual(self.stop(proc), 0)

    def test_explicit_root_to_recorded_sample_is_labelled_replay(self):
        proc, first = self.launch(["--root", str(DEMO), *self.isolated_wb("labelled.sqlite")])
        try:
            self.assertTrue(first.startswith("outPigsy Scout Web"), first)
            self.assertTrue(any("数据：回放样本 · 演示批次" in line for line in self.drain()))
            self.assertIn("回放样本 · 演示批次", self.fetch(first, "/batches/web-demo")[1])
        finally:
            self.assertEqual(self.stop(proc), 0)

    def test_required_items_refuse_to_start_with_exit_2(self):
        root = self.copy_root()
        (root / "web-demo" / "snapshot-web-demo.json").unlink()
        cases = {"快照缺失": (["--root", str(root)], ROOT)}
        root = self.copy_root("no-manifest")
        (root / "manifest.json").unlink()
        cases["清单缺失"] = (["--root", str(root)], ROOT)
        bare = self.base / "bare"  # 只有代码包：既没有 data/，也没有 fixtures/web-demo
        shutil.copytree(ROOT / "pigsy_scout", bare / "pigsy_scout", ignore=shutil.ignore_patterns("__pycache__"))
        cases["既无 data 也无样本"] = ([], bare)
        for label, (argv, cwd) in cases.items():
            with self.subTest(label):
                proc, first = self.launch(argv, cwd=cwd)
                output = self.drain()
                self.assertEqual(self.finish(proc), 2, (first, output))
                self.assertTrue((first or "").startswith("err错误："), (first, output))

    def test_busy_port_is_reported_not_crashed(self):
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen(1)
            # 只测端口占用的报错路径；加 --read-only 不碰任何工作台库
            proc, first = self.launch(["--root", str(DEMO), "--port", str(held.getsockname()[1]), "--read-only"])
            self.assertEqual(self.finish(proc), 2)
            self.assertTrue((first or "").startswith("err错误："), first)

    def test_open_server_reports_before_listening(self):
        root = self.copy_root()
        (root / "web-demo" / "snapshot-web-demo.json").unlink()
        wb = self.base / "open-server.sqlite"
        with self.assertRaises(WebStoreError):
            web.open_server(0, ROOT, root=root, workbench_db=wb)
        server, store = web.open_server(0, ROOT, root=DEMO, workbench_db=wb)
        try:
            self.assertEqual(store.startup_report, {"fatal": [], "optional": []})
            self.assertEqual(server.server_address[0], "127.0.0.1")
        finally:
            server.server_close()


if __name__ == "__main__":
    unittest.main()
