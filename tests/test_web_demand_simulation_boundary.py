"""SIMWEB 需求模拟服务边界（G2/SIMWEB.md，验收 A2、A6）。

模拟服务（demand_pilot simulate：web.open_server 起整套工作台后置 app.demand_simulation=True）只放行
需求演示路由与三个静态资源；误配了模拟库的普通服务共用同一份白名单；普通库上的普通服务不受影响；
没有任何请求参数能开关模拟；受限服务启动不产生运营记录、运行线程与外联。

全部数据是合成样例（fixtures/demand-quote-synthetic）与演示样本（fixtures/web-demo，只读）；
工作台库都在仓库外的一次性临时目录，历史批次只读演示样本，不碰 data/ 下的任何库。"""

import contextlib
import http.client
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from pigsy_scout import demand_pilot, web, webstore, workbench
from tests.test_demand_pilot_counts import _lead, _manifest, _receipt

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "fixtures" / "web-demo"
FIX = ROOT / "fixtures" / "demand-quote-synthetic"
HOST = "127.0.0.1"

# 白名单之外的入口样本：历史批次、根路径、工作台页面、各扩展模块的页面。
# 带资源 id 的路径只是样本——受限服务在路由之前就拒绝，id 是否存在无关。
OPERATIONAL_PAGES = (
    "/", "/batches", "/batches/ops-001", "/batches/ops-001/diagnostic",
    "/scouts", "/scouts/new", "/scouts/edit", "/sources", "/sources/new", "/sources/find-tender-replay",
    "/runs", "/runs/compare", "/runs/run-x", "/runs/run-x/items/y",
    "/creator-discovery", "/demands", "/demands/new", "/demands/dem-0123456789ab",
    "/pathb/aggregate", "/pathb/supply", "/schedules", "/product-sources?model=LM358DR",
    "/analysis", "/analysis/batches", "/analysis/forum", "/assessments/asm_x", "/product-quantities",
    "/opportunities", "/demands/dem-0123456789ab/edit",
)
# 写请求样本：保存配置、改状态、运行、重试、预览、定时、各扩展模块的动作。
OPERATIONAL_ACTIONS = (
    "/scouts", "/scouts", "/scouts/edit/versions", "/scouts/edit/status", "/scouts/edit/run",
    "/scouts/edit/toggle", "/runs/run-x/retry", "/sources", "/sources/find-tender-replay/edit",
    "/sources/find-tender-replay/preview", "/scouts/edit/preview-youtube", "/scouts/preview-creator",
    "/schedules/save", "/schedules/tick", "/schedules/pause", "/demands", "/demands/dem-0123456789ab/note",
    "/pathb/supply/decide", "/pathb/aggregate/split", "/analysis/forum/rescreen", "/product-quantities/import",
    "/batches", "/",
)
SCOUT_FORM = {"name": "边界样例", "path_type": "procurement", "source_id": "find-tender-replay",
              "screening_title_keywords": "STM32"}
SWITCH_PARAMS = ("demand_simulation=1", "simulation=1", "simulate=true", "simulated=1", "simulation=true",
                 "demand_simulation=true&simulation=simulated")
SWITCH_HEADERS = ({"X-Demand-Simulation": "1", "X-Simulation": "simulated"},
                  {"Cookie": "demand_simulation=1; simulation=simulated; simulate=true"},
                  {"X-Demand-Simulation": "true"})


def _operational(base: Path, name: str = "operational.sqlite") -> Path:
    """普通库：没有类别标记表，与旧库同形。"""

    db = base / name
    workbench.WorkbenchStore(db, ROOT).close()
    return db


def _simulated(base: Path, name: str = "simulated.sqlite") -> Path:
    """模拟库：经模拟入口新建并标为 simulated，尚未初始化成工作台库，留给 open_server 初始化。"""

    return demand_pilot.create_simulated_db(base / name)


def _with_operational_batch(db: Path, base: Path, label: str, *, mislabeled: bool = False) -> Path:
    """库里放一批运营类别的合成测试线索（不含保留标记），仍然没有类别表。

    mislabeled：复现 cfc98ee 之前的旧库——合成报价样例曾标成 operational 入库，批次标题带保留标记。
    这里只给标题补上标记，其余都走产品的导入入口。"""

    manifest = _manifest(f"{label}-quote", "2026-10-30", [_lead(f"{label}-lead", "910001", [_receipt(f"rc-{label}")])])
    path = base / f"{label}-manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    demand_pilot.import_batch(db, path)
    if mislabeled:
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("UPDATE demand_batches SET title = title || ?", (f" {demand_pilot.SYNTHETIC_MARKERS[0]}",))
            conn.commit()
    return db


def _dump(db: Path) -> str:
    """库的逻辑转储：表结构与全部行。"""

    with contextlib.closing(sqlite3.connect(db)) as conn:
        return "\n".join(conn.iterdump())


def _filled_tables(db: Path) -> dict:
    """有行的表及其行数。"""

    with contextlib.closing(sqlite3.connect(db)) as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {name: count for name in names
                for count in (conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0],) if count}


def _run_threads() -> list:
    return sorted(t.name for t in threading.enumerate() if t.name.startswith("pigsy-run-"))


def _without_clock(body: bytes) -> bytes:
    """抹掉页面里的时刻（`22:36:05Z`、带毫秒的写法）。页面嵌着当前时间，两次请求跨过整秒就会差一个时刻。"""

    return re.sub(rb"\d{2}:\d{2}:\d{2}(?:\.\d+)?", b"--:--:--", body)


class Service:
    """一次性的真实回环服务，起法与 demand_pilot.simulate 相同：web.open_server 起整套工作台。"""

    def __init__(self, case, db: Path, *, simulated_entry: bool):
        self.db = db
        self.server, self.store = web.open_server(0, ROOT, root=DEMO, workbench_db=db)
        if simulated_entry:
            self.server.app.demand_simulation = True  # simulate 命令在 open_server 返回后置的标记
        self.app = self.server.app
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        case.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method: str, path: str, body: bytes = b"", headers: dict | None = None):
        conn = http.client.HTTPConnection(HOST, self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        data = response.read()
        status, location = response.status, response.getheader("Location")
        conn.close()
        return status, location, data

    def post(self, path: str, form: dict | None = None, headers: dict | None = None):
        return self.request("POST", path, urlencode(form or SCOUT_FORM).encode("utf-8"), headers)


class AllowListTests(unittest.TestCase):
    """白名单本身：与需求模块实际挂载的路由逐条对应，只覆盖页面壳引用的静态资源，不比需求路由宽。"""

    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-allow-")
        cls.addClassCleanup(cls._dir.cleanup)
        store = webstore.Store(DEMO, "replay")
        assert store.startup()["fatal"] == []
        wb = workbench.WorkbenchStore(_operational(Path(cls._dir.name)), ROOT)
        cls.addClassCleanup(wb.close)
        cls.app = web.App(store, workbench=wb)

    def _gate(self, method, path):
        """模拟服务下的判定结果。白名单外的路径到这里已是 403，不碰库。"""

        plain = lambda status, message: (status, "text/plain", message.encode("utf-8"))  # noqa: E731
        with mock.patch.object(self.app, "_error", side_effect=plain), \
                mock.patch.object(self.app, "demand_simulation", True):
            return self.app._demand_demo_gate(method, path)

    def test_allow_list_is_exactly_what_the_demand_module_mounts(self):
        mounted = {(method, pattern.pattern.replace("\\", "")) for method, pattern, handler in self.app.extra_routes
                   if getattr(handler, "__module__", "") == "pigsy_scout.demand_pilot"}
        allowed = {(method, pattern.pattern) for method, pattern in web.DEMAND_DEMO_ROUTES}
        self.assertEqual(len(mounted), 6)
        self.assertEqual(allowed, mounted)
        self.assertEqual(web.DEMAND_STORE_CLASS_TABLE, demand_pilot.CLASS_TABLE)

    def test_static_allow_list_is_what_the_page_shell_references(self):
        from pigsy_scout import webviews

        referenced = set(re.findall(r"/static/[A-Za-z0-9._-]+", webviews.render_page("标题", "")))
        self.assertEqual(set(web.DEMAND_DEMO_STATIC), referenced)
        self.assertTrue(set(web.DEMAND_DEMO_STATIC) <= set(web.STATIC))

    def test_allow_list_admits_only_the_demand_demo_paths(self):
        admitted = [("GET", path) for path in (
            "/demand-pilot", "/demand-pilot?format=json", "/demand-pilot/quote-sample",
            "/demand-pilot/quote-sample/ontime-sample", "/demand-pilot/a-b-9", "/static/app.css",
            "/static/app.js", "/static/boar.png")]
        admitted += [("POST", "/demand-pilot/repost"), ("POST", "/demand-pilot/import"), ("POST", "/demand-pilot/import-evidence?x=1")]
        for method, path in admitted:
            with self.subTest(method=method, path=path):
                self.assertIsNone(self._gate(method, path))
        # /demand-pilot/import/x 与 /demand-pilot/a/b 一样是两段式的线索详情路径，属于需求路由，不列在这里
        refused = [(method, path) for path in (
            "/demand-pilot/", "/demand-pilot/a/b/c", "/demand-pilotx",
            "/demand-pilot/../scouts", "//demand-pilot", "/demand-pilot/A", "/demand-pilot/a/B",
            "/demand-pilot/a/b/c/d", "/DEMAND-PILOT", "/scouts?next=/demand-pilot", "/sources#/demand-pilot",
            "/static/../web.py", "/static/app.css/", "/static/webassess.css", "/static/unknown.css",
            "/batches", "/", "/scouts", "/sources")
            for method in ("GET", "POST")]
        refused += [("POST", "/demand-pilot"), ("POST", "/demand-pilot/quote-sample"), ("PUT", "/demand-pilot"),
                    ("POST", "/static/app.css")]
        for method, path in refused:
            with self.subTest(method=method, path=path):
                result = self._gate(method, path)
                self.assertEqual(result[0], 403)
                self.assertIn("需求模拟服务只开放需求演示", result[2].decode("utf-8"))


class StoreClassTests(unittest.TestCase):
    """按库的持久类别识别模拟库。只有「没有类别表」才算普通库；确认不了一律按模拟库处理。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-class-")
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)

    def _abnormal(self, label: str, statements) -> Path:
        """类别表不像任何一种库：按需求模块的口径「既不当运营库读，也不当模拟库用」。"""

        db = _simulated(self.base, f"abnormal-{label.replace(' ', '-')}.sqlite")
        with contextlib.closing(sqlite3.connect(db, isolation_level=None)) as conn:
            for statement in statements:
                conn.execute(statement)
        return db

    ABNORMAL = (
        ("emptied", ("DELETE FROM demand_store_class",)),
        ("other value", ("DROP TABLE demand_store_class",
                         "CREATE TABLE demand_store_class (singleton INTEGER PRIMARY KEY, data_class TEXT)",
                         "INSERT INTO demand_store_class VALUES (1, 'operational')")),
        ("foreign shape", ("DROP TABLE demand_store_class",
                           "CREATE TABLE demand_store_class (data_class TEXT)",
                           "INSERT INTO demand_store_class VALUES ('simulated')")),
        ("rebuilt empty", ("DROP TABLE demand_store_class",
                           "CREATE TABLE demand_store_class (singleton INTEGER PRIMARY KEY, data_class TEXT)")),
    )

    def test_normal_and_legacy_stores_are_not_simulated(self):
        """普通库、带运营批次的老库、含旧版错标样例的老库：都没有类别表，不被当成模拟库。"""

        plain = _operational(self.base, "plain.sqlite")
        self.assertFalse(web._store_is_simulated(plain))
        with_batch = _with_operational_batch(_operational(self.base, "batch.sqlite"), self.base, "ops")
        self.assertFalse(web._store_is_simulated(with_batch))
        mislabeled = _with_operational_batch(_operational(self.base, "mislabeled.sqlite"), self.base, "legacy",
                                             mislabeled=True)
        with contextlib.closing(sqlite3.connect(mislabeled)) as conn:
            self.assertRaises(demand_pilot.DemandPilotError, demand_pilot.guard_operational_read, conn)  # 旧库的样子
        self.assertFalse(web._store_is_simulated(mislabeled))

    def test_simulated_store_is_recognized_and_reading_it_writes_nothing(self):
        db = _simulated(self.base)
        workbench.WorkbenchStore(db, ROOT).close()  # 初始化成工作台库（WAL 模式）之后再读
        before, stores = db.read_bytes(), self._store_files()
        self.assertTrue(web._store_is_simulated(db))
        # 只读：库文件一个字节不变，也不多出别的库文件。WAL 库的 -wal/-shm 旁路文件由 SQLite 自管，不计。
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(self._store_files(), stores)
        os.symlink(db, self.base / "link.sqlite")
        self.assertTrue(web._store_is_simulated(self.base / "link.sqlite"))

    def _store_files(self) -> list:
        return sorted(p.name for p in self.base.iterdir() if not p.name.endswith(("-wal", "-shm")))

    def test_abnormal_class_table_and_unreadable_store_fail_closed(self):
        for label, statements in self.ABNORMAL:
            with self.subTest(store=label):
                db = self._abnormal(label, statements)
                self.assertTrue(web._store_is_simulated(db))
        self.assertTrue(web._store_is_simulated(self.base / "missing.sqlite"))  # 读不出来：不默认放行
        self.assertTrue(web._store_is_simulated(self.base))  # 给的是目录

    def test_opening_is_read_only_so_a_wrong_path_never_creates_a_store(self):
        missing = self.base / "missing.sqlite"
        self.assertTrue(web._store_is_simulated(missing))
        self.assertFalse(missing.exists())
        nested = self.base / "nowhere" / "workbench.sqlite"
        self.assertTrue(web._store_is_simulated(nested))
        self.assertFalse(nested.parent.exists())
        empty = self.base / "empty.sqlite"
        empty.write_bytes(b"")
        self.assertFalse(web._store_is_simulated(empty))  # 没有类别表的空文件：旧库同形
        self.assertEqual(empty.read_bytes(), b"")
        self.assertEqual([p.name for p in self.base.iterdir()], ["empty.sqlite"])

    def test_unusable_demand_module_falls_back_to_the_class_table(self):
        """需求模块导入不了，或没有持久类别：不因此放行，直接看类别表在不在。"""

        operational = _operational(self.base, "operational.sqlite")
        simulated = _simulated(self.base, "simulated.sqlite")
        abnormal = self._abnormal("other value", self.ABNORMAL[1][1])
        for label, unavailable in (
            ("no store_class", mock.patch.object(demand_pilot, "store_class", None)),
            ("no SIMULATED", mock.patch.object(demand_pilot, "SIMULATED", None)),
            ("import fails", mock.patch.dict(sys.modules, {"pigsy_scout.demand_pilot": None})),
        ):
            with self.subTest(unavailable=label), unavailable:
                self.assertFalse(web._store_is_simulated(operational))
                self.assertTrue(web._store_is_simulated(simulated))
                self.assertTrue(web._store_is_simulated(abnormal))
                self.assertTrue(web._store_is_simulated(self.base / "missing.sqlite"))

    def test_detection_is_read_once_per_service(self):
        wb = workbench.WorkbenchStore(_simulated(self.base), ROOT)
        self.addCleanup(wb.close)
        app = web.App(webstore.Store(DEMO, "replay"), workbench=wb)
        self.assertIsNone(app._simulated_store)
        with mock.patch.object(web, "_store_is_simulated", wraps=web._store_is_simulated) as probe:
            for _ in range(3):
                self.assertTrue(app._opens_simulated_store())
        self.assertEqual(probe.call_count, 1)


class SimulatedEntryTests(unittest.TestCase):
    """模拟服务：需求演示照常可用，白名单之外一律 403，库不被这些请求改动。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-entry-")
        self.addCleanup(self._dir.cleanup)
        self.svc = Service(self, _simulated(Path(self._dir.name)), simulated_entry=True)

    def test_demand_demo_works_end_to_end(self):
        evidence = ("ontime-sample", "ontime-trial", "quote-only", "late-advance-1-confirm-quote", "no-quote",
                    "late-advance-2-advance")
        status, _location, body = self.svc.post("/demand-pilot/import", {"data_file": str(FIX / "batch-quote-sample.json")})
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertEqual((payload["batch_id"], payload["data_class"]), ("quote-sample", "simulated"))
        self.assertEqual((payload["actions"]["batch_created"], payload["actions"]["leads_added"]), (1, 5))
        for name in evidence:
            with self.subTest(evidence=name):
                status, _location, body = self.svc.post(
                    "/demand-pilot/import-evidence", {"evidence_file": str(FIX / "evidence" / f"{name}.json")})
                self.assertEqual(status, 200, body)
                self.assertIs(json.loads(body).get("ok", True), True)
        status, _location, body = self.svc.request("GET", "/demand-pilot?format=json")
        self.assertEqual(status, 200)
        report = json.loads(body)
        self.assertEqual(report["data_class"], "simulated")
        self.assertEqual([b["buyer_confirmed"] for b in report["batches"]], [5])
        rate = report["batches"][0]["quote_rate"]
        self.assertEqual((rate["numerator"], rate["denominator"], rate["late"]), (2, 5, 1))  # 正常演示 2/5

        for path in ("/demand-pilot", "/demand-pilot/quote-sample", "/demand-pilot/quote-sample/ontime-sample"):
            with self.subTest(page=path):
                status, _location, body = self.svc.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn("模拟数据", body.decode("utf-8"))
                self.assertIn("simulated", body.decode("utf-8"))
        status, _location, body = self.svc.request("GET", "/demand-pilot/quote-sample")
        self.assertIn("限时有效报价率 2/5（40.0%）", body.decode("utf-8"))

    def test_every_asset_the_demo_pages_reference_is_served(self):
        status, _location, body = self.svc.request("GET", "/demand-pilot")
        self.assertEqual(status, 200)
        assets = sorted(set(re.findall(r'(?:href|src)="(/static/[^"]+)"', body.decode("utf-8"))))
        self.assertEqual(assets, sorted(web.DEMAND_DEMO_STATIC))
        for asset in assets:
            with self.subTest(asset=asset):
                status, _location, data = self.svc.request("GET", asset)
                self.assertEqual((status, bool(data)), (200, True))

    def test_operational_pages_and_actions_are_refused_and_change_nothing(self):
        before = _dump(self.svc.db)
        for path in OPERATIONAL_PAGES:
            with self.subTest(page=path):
                status, _location, body = self.svc.request("GET", path)
                self.assertEqual(status, 403, body[:200])
                self.assertIn("需求模拟服务只开放需求演示", body.decode("utf-8"))
        for path in OPERATIONAL_ACTIONS:
            with self.subTest(action=path):
                status, _location, body = self.svc.post(path)
                self.assertEqual(status, 403, body[:200])
                self.assertIn("需求模拟服务只开放需求演示", body.decode("utf-8"))
        for path in ("/batches", "/scouts", "/sources"):
            with self.subTest(readonly_post=path):
                self.assertEqual(self.svc.request("POST", path)[0], 403)
        for headers in SWITCH_HEADERS:
            with self.subTest(headers=headers):
                self.assertEqual(self.svc.request("GET", "/scouts", headers=headers)[0], 403)
                self.assertEqual(self.svc.post("/scouts", headers=headers)[0], 403)
        self.assertEqual(_dump(self.svc.db), before)
        self.assertEqual(_run_threads(), [])
        self.assertEqual(dict(self.svc.app.workbench._active_threads), {})

    def test_methods_other_than_get_and_post_stay_refused(self):
        for method in ("HEAD", "PUT", "DELETE", "PATCH", "OPTIONS"):
            with self.subTest(method=method):
                self.assertEqual(self.svc.request(method, "/scouts")[0], 405)
                self.assertEqual(self.svc.request(method, "/demand-pilot")[0], 405)

    def test_request_parameters_cannot_lift_the_boundary(self):
        before = _dump(self.svc.db)
        for suffix in ("demand_simulation=0", "simulation=0&simulated=false", "simulate=off&demand_simulation=false"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.svc.request("GET", f"/scouts?{suffix}")[0], 403)
                self.assertEqual(self.svc.request("GET", f"/batches?{suffix}")[0], 403)
                self.assertEqual(self.svc.post("/scouts", {**SCOUT_FORM, "demand_simulation": "false"})[0], 403)
        for headers in SWITCH_HEADERS:
            with self.subTest(headers=headers):
                extra = {**headers, "Cookie": "demand_simulation=0; simulation=0"}
                self.assertEqual(self.svc.request("GET", "/runs", headers=extra)[0], 403)
        self.assertIs(self.svc.app.demand_simulation, True)
        self.assertEqual(_dump(self.svc.db), before)


class MisconfiguredNormalServiceTests(unittest.TestCase):
    """普通服务误配了模拟库（web --workbench-db 指向模拟库，没有模拟标记）：白名单之外一律 403。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-mis-")
        self.addCleanup(self._dir.cleanup)
        self.svc = Service(self, _simulated(Path(self._dir.name)), simulated_entry=False)

    def test_operational_pages_and_actions_are_refused_and_change_nothing(self):
        before = _dump(self.svc.db)
        for path in OPERATIONAL_PAGES:
            with self.subTest(page=path):
                status, _location, body = self.svc.request("GET", path)
                self.assertEqual((status, "需求模拟库" in body.decode("utf-8")), (403, True))
        for path in OPERATIONAL_ACTIONS:
            with self.subTest(action=path):
                status, _location, body = self.svc.post(path)
                self.assertEqual((status, "需求模拟库" in body.decode("utf-8")), (403, True))
        self.assertEqual(_dump(self.svc.db), before)
        self.assertEqual(_run_threads(), [])

    def test_static_resources_still_served(self):
        for asset in web.DEMAND_DEMO_STATIC:
            with self.subTest(asset=asset):
                status, _location, data = self.svc.request("GET", asset)
                self.assertEqual((status, bool(data)), (200, True))

    def test_demand_pages_and_writes_keep_the_demand_module_refusal(self):
        """需求路由放行到需求模块，由它按「入口与库类别不一致」拒绝：仍是 409，不变成 403。"""

        before = _dump(self.svc.db)
        status, _location, body = self.svc.request("GET", "/demand-pilot?format=json")
        self.assertEqual(status, 409)
        self.assertEqual((json.loads(body)["ok"], "模拟库" in json.loads(body)["error"]), (False, True))
        for path in ("/demand-pilot", "/demand-pilot/quote-sample"):
            with self.subTest(page=path):
                status, _location, body = self.svc.request("GET", path)
                self.assertEqual((status, "不提供运营读数" in body.decode("utf-8")), (409, True))
        for route, field, value in (("/demand-pilot/import", "data_file", str(FIX / "batch-quote-sample.json")),
                                    ("/demand-pilot/import-evidence", "evidence_file",
                                     str(FIX / "evidence" / "ontime-sample.json"))):
            with self.subTest(route=route):
                status, _location, body = self.svc.post(route, {field: value})
                self.assertEqual(status, 409)
                self.assertIs(json.loads(body)["ok"], False)
        self.assertEqual(_dump(self.svc.db), before)

    def test_request_parameters_cannot_lift_the_boundary(self):
        for suffix in SWITCH_PARAMS:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.svc.request("GET", f"/scouts?{suffix}")[0], 403)
                self.assertEqual(self.svc.request("GET", f"/batches?{suffix}")[0], 403)
                self.assertEqual(self.svc.post("/scouts", {**SCOUT_FORM, "demand_simulation": "1"})[0], 403)
        for headers in SWITCH_HEADERS:
            with self.subTest(headers=headers):
                self.assertEqual(self.svc.request("GET", "/scouts", headers=headers)[0], 403)
                self.assertEqual(self.svc.post("/scouts", headers=headers)[0], 403)
        self.assertIs(self.svc.app.demand_simulation, False)
        self.assertEqual(_run_threads(), [])


class NormalServiceTests(unittest.TestCase):
    """普通库上的普通服务不受影响；请求参数、请求头、Cookie 都开不了模拟。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-normal-")
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.svc = Service(self, _operational(self.base), simulated_entry=False)

    def test_operational_workbench_is_unchanged(self):
        for path in ("/scouts", "/sources", "/runs", "/batches", "/demand-pilot", "/demand-pilot?format=json"):
            with self.subTest(page=path):
                status, _location, body = self.svc.request("GET", path)
                self.assertEqual(status, 200, body[:200])
        self.assertIn("真实运营记录", self.svc.request("GET", "/demand-pilot")[2].decode("utf-8"))
        status, location, _body = self.svc.post("/scouts")
        self.assertEqual(status, 303)
        self.assertTrue(location.startswith("/scouts/"), location)  # 保存草稿不触发采集
        status, _location, body = self.svc.request("GET", location)
        self.assertEqual((status, "边界样例" in body.decode("utf-8")), (200, True))
        self.assertEqual(_run_threads(), [])

    def test_legacy_stores_keep_serving_the_normal_workbench(self):
        """旧库都没有类别表：空的、带运营需求批次的、含旧版错标样例的，普通服务照常工作。"""

        empty = self.base / "legacy-empty.sqlite"
        empty.write_bytes(b"")
        with_batch = _with_operational_batch(_operational(self.base, "legacy-batch.sqlite"), self.base, "ops")
        mislabeled = _with_operational_batch(_operational(self.base, "legacy-mislabeled.sqlite"), self.base,
                                             "legacy", mislabeled=True)
        for label, db in (("empty", empty), ("operational batches", with_batch),
                          ("old mislabeled samples", mislabeled)):
            with self.subTest(store=label):
                svc = Service(self, db, simulated_entry=False)
                self.assertEqual(svc.request("GET", "/scouts")[0], 200)
                self.assertEqual(svc.request("GET", "/batches")[0], 200)
                status, location, _body = svc.post("/scouts")
                self.assertEqual(status, 303)
                self.assertTrue(location.startswith("/scouts/"), location)
                status, _location, body = svc.request("GET", "/demand-pilot?format=json")
                if label == "old mislabeled samples":
                    self.assertEqual(status, 409)  # 需求模块自己的拒绝，照旧；不是这里的 403
                    self.assertIn("旧版错标", json.loads(body)["error"])
                else:
                    self.assertEqual(status, 200)
                    self.assertNotIn("data_class", json.loads(body))  # 运营读数，不是模拟读数

    def test_request_parameters_cannot_turn_a_normal_service_into_simulation(self):
        plain = {path: self.svc.request("GET", path)[2] for path in ("/scouts", "/sources", "/runs", "/demand-pilot")}
        for suffix in SWITCH_PARAMS:
            with self.subTest(suffix=suffix):
                for path in ("/scouts", "/sources", "/runs", "/demand-pilot"):
                    status, _location, body = self.svc.request("GET", f"{path}?{suffix}")
                    self.assertEqual((status, _without_clock(body)), (200, _without_clock(plain[path])))  # 与不带参数时相同
                for query in ("format=json", f"format=json&{suffix}"):
                    status, _location, body = self.svc.request("GET", f"/demand-pilot?{query}")
                    self.assertEqual(status, 200)
                    self.assertNotIn("data_class", json.loads(body))  # 仍是运营读数，不是模拟读数
                # 历史批次页本来就拒绝一切查询串：带开关参数与带中性参数的结果相同
                for path in ("/batches", "/"):
                    self.assertEqual(self.svc.request("GET", f"{path}?{suffix}")[0],
                                     self.svc.request("GET", f"{path}?pad=1&pad=2")[0])
        for headers in SWITCH_HEADERS:
            with self.subTest(headers=headers):
                for path in ("/scouts", "/batches", "/demand-pilot"):
                    self.assertEqual(self.svc.request("GET", path, headers=headers)[0], 200)
        status, _location, _body = self.svc.post(
            "/demand-pilot/import", {"data_file": str(FIX / "batch-quote-sample.json"),
                                     "demand_simulation": "1", "simulation": "true"})
        self.assertEqual(status, 409)  # 合成样例仍进不了普通库：参数没有把它变成模拟服务
        self.assertIs(self.svc.app.demand_simulation, False)

    def test_flag_without_a_simulated_store_opens_nothing(self):
        """标记落在普通库上（产品代码里只有 simulate 会置它，这里手动模拟）：运营照样拒绝，
        需求模块也拒绝按模拟读取，库不被当成模拟库。"""

        before = _dump(self.svc.db)
        self.svc.app.demand_simulation = True
        self.assertEqual(self.svc.request("GET", "/scouts")[0], 403)
        self.assertEqual(self.svc.post("/scouts")[0], 403)
        status, _location, body = self.svc.request("GET", "/demand-pilot?format=json")
        self.assertEqual(status, 409)
        self.assertIs(json.loads(body)["ok"], False)
        self.assertEqual(self.svc.request("GET", "/static/app.css")[0], 200)
        self.assertEqual(_dump(self.svc.db), before)


class InitializationTests(unittest.TestCase):
    """受限服务的启动：不外联、不起运行线程、库里只有类别标记与内置配置。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-init-")
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)

    def _open_without_network(self, db):
        def refuse(*_args, **_kwargs):
            raise AssertionError("启动期间尝试了网络连接")

        with mock.patch.object(socket.socket, "connect", refuse), \
                mock.patch.object(socket.socket, "connect_ex", refuse), \
                mock.patch.object(socket, "create_connection", refuse):
            server, _store = web.open_server(0, ROOT, root=DEMO, workbench_db=db)
            port = server.server_address[1]
            with self.assertRaises(AssertionError):  # 证明拦截是生效的：此时连本服务自己也被拦下
                socket.create_connection((HOST, port), timeout=1)
        return server

    def test_starting_on_a_simulated_store_leaves_only_builtin_configuration(self):
        for entry in ("simulate", "misconfigured-normal"):
            with self.subTest(entry=entry):
                folder = self.base / entry
                folder.mkdir()
                db = _simulated(folder)
                threads = {t.name for t in threading.enumerate()}
                server = self._open_without_network(db)
                try:
                    if entry == "simulate":
                        server.app.demand_simulation = True
                    started = {t.name for t in threading.enumerate()} - threads
                    self.assertEqual([name for name in started if not name.startswith("pigsy-yt-purge-")], [])
                    self.assertEqual(_run_threads(), [])
                    self.assertEqual(dict(server.workbench._active_threads), {})
                    self.assertEqual(set(_filled_tables(db)), {"demand_store_class", "sources"})
                finally:
                    server.server_close()


class SimulateCommandTests(unittest.TestCase):
    """真实子进程的 simulate 命令（唯一置模拟标记的入口）：演示可用，其余 403。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="pigsy-simweb-cli-")
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.db = self.base / "simulated.sqlite"
        with contextlib.closing(socket.socket()) as probe:
            probe.bind((HOST, 0))
            self.port = probe.getsockname()[1]

    def _request(self, method, path, form=None):
        body = urlencode(form or SCOUT_FORM).encode("utf-8") if method == "POST" else None
        conn = http.client.HTTPConnection(HOST, self.port, timeout=10)
        conn.request(method, path, body=body)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, response.getheader("Location"), data

    def _stop(self, proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def _start(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.Popen([sys.executable, "-m", "pigsy_scout.demand_pilot", "simulate",
                                 "--workbench-db", str(self.db), "--port", str(self.port)],
                                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self._stop, proc)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            self.assertIsNone(proc.poll(), "simulate 提前退出")
            try:
                if self._request("GET", "/static/boar.png")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        self.fail("simulate 没有在限时内开始服务")

    def test_real_simulate_service_serves_the_demo_and_refuses_the_rest(self):
        self._start()
        self.assertEqual(self.db.exists(), True)
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(demand_pilot.store_class(conn), "simulated")
        status, _location, body = self._request("GET", "/demand-pilot?format=json")
        self.assertEqual((status, json.loads(body)["data_class"]), (200, "simulated"))
        status, _location, body = self._request("POST", "/demand-pilot/import",
                                                {"data_file": str(FIX / "batch-quote-sample.json")})
        self.assertEqual(status, 200)
        for path in ("/demand-pilot", "/demand-pilot/quote-sample"):
            with self.subTest(page=path):
                self.assertEqual(self._request("GET", path)[0], 200)
        for asset in web.DEMAND_DEMO_STATIC:
            with self.subTest(asset=asset):
                self.assertEqual(self._request("GET", asset)[0], 200)
        for path in ("/", "/batches", "/scouts", "/sources", "/runs", "/schedules", "/demands",
                     "/product-sources?model=X"):
            with self.subTest(page=path):
                self.assertEqual(self._request("GET", path)[0], 403)
        for path in ("/scouts", "/schedules/tick", "/sources", "/runs/run-x/retry"):
            with self.subTest(action=path):
                self.assertEqual(self._request("POST", path)[0], 403)
        # 演示只写了需求模块自己的表；工作台的运营表仍是空的
        filled = _filled_tables(self.db)
        self.assertEqual({name for name in filled if not name.startswith("demand_")} - {"sources"}, set())
        self.assertEqual({"scouts", "scout_versions", "runs"} & set(filled), set())


if __name__ == "__main__":
    unittest.main()
