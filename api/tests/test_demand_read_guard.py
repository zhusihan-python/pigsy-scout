"""需求运营读数防混入（A2、A6）：模拟需求库、含旧合成报价样例的库不得进入 API 侧的运营读数。

判定在核心 demand_pilot.guard_operational_read(conn)（另一会话实现），本文件只验证 api 层的接线。
全部在临时隔离目录与合成清单上运行，零外联、不动试用库与现有服务。覆盖：
- 需求中心：DemandCenter 自带连接直读 demand_* 表，不经 list_states。核心拒绝时，列表、详情与核查写入
  返回同一个契约错误，文案固定，不带线索内容、本机路径或核心异常原文，且不写库；
- 工作概览：经 list_states。核心拒绝时需求线索一栏为 unavailable，批次为空、合计为 0，商机与运行读数不变；
- 放行：普通旧库、空库照常读取，读数与接线前一致；显式回放工作台仍是 403 replay_only，不惊动核心判定；
- 不重复：每读取一次只调一次核心判定；
- 启动：模拟需求库、类别标记表异常或读不出类别的库，普通管理入口在取写锁与任何可写初始化之前拒绝启动
  （判定在核心 demand_pilot.store_class），文案固定、不带路径与库内内容，不留写锁、不起调度；没有类别表的
  库（含旧库）、空库与普通回放库照常启动。含旧版错标样例的库不在这里拦，仍由上面两处读取时拒绝。

前四类里核心判定一律用替身：不假设核心按什么规则认出模拟库，只假设它按派工约定抛 DemandPilotError
或正常返回。后两类 StartupGuardTest、JointReadGuardTest 不装替身，用工作树里真实的判定做联验，库按核心
现行规则造。
"""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

from api import demand_center
from api import workbench_overview as wbo
from api.admin import AdminError
from api.app import create_app
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_analytics import _db_fingerprint
from api.tests.test_demand_center import MANIFEST, NOTE_BODY, write_manifest
from api.verification_notes import VerificationNotes
from pigsy_scout import demand_pilot
from pigsy_scout.workbench import WorkbenchStore

DEMAND = "/api/v1/admin/demand-leads"
OVERVIEW = "/api/v1/admin/overview"
BLOCKED = (403, "demand_leads_not_operational")
BLOCKED_MESSAGE = "本工作台的需求线索是模拟数据或含旧合成报价样例，不作为运营读数：不列出、不计入，核查记录也不写入"
# 管理入口启动被拒时的契约错误：模拟库、类别标记表异常、读不出类别，三种情形同一个错
STARTUP_BLOCKED = (500, "admin_db_not_operational")
STARTUP_MESSAGE = "管理工作台是模拟需求库，或库的类别标记异常、无法确认：管理配置必须指向独立的运营工作台"
# 核心拒绝时的异常原文，按最坏情况构造：本机路径、批次、线索都带着。这些片段任何一个都不该进响应
CORE_REASON = ("模拟需求库 /private/secret/sim-wb.sqlite：批次 quote-legacy（【合成示例·非真实】）含旧合成报价样例，"
               "线索 legacy-lead，文件 /private/secret/fixtures/batch-quote-sample.json")
LEAKED = ("/private/secret", "sim-wb.sqlite", "quote-legacy", "【合成示例·非真实】", "legacy-lead",
          "batch-quote-sample", "DemandPilotError", MANIFEST["batch_id"], MANIFEST["title"],
          "case-with-publisher", "case-no-publisher", MANIFEST["leads"][0]["author"], "dmd-")
# 工作概览里需求线索一栏被拒时的全部字段：只报原因码，不给任何数字
UNAVAILABLE = {"state": "unavailable", "reason_code": "demand_leads_unavailable", "batches": [],
               "leads": 0, "evidence": 0, "matured": 0, "immatured": 0, "buyer_confirmed": 0, "validated": 0,
               "quote_rate": None, "confirmation_rate": None, "contacted_confirmation_rate": None}


def guard(effect: BaseException | None = None):
    """核心判定的替身：给了 effect 就每次抛它，否则放行。核心未进工作树时也装得上（create）。"""

    return unittest.mock.patch.object(
        demand_pilot, "guard_operational_read", unittest.mock.Mock(return_value=None, side_effect=effect), create=True)


def refusing():
    return guard(demand_pilot.DemandPilotError(CORE_REASON))


def seeded_server(prefix: str) -> tuple[tempfile.TemporaryDirectory, Path, Path, AdminServer]:
    """非回放的隔离工作台，经产品导入入口入池一份合成清单（库里有线索：不拦就会读出来）。"""

    holder = tempfile.TemporaryDirectory(prefix=prefix)
    tmp = Path(holder.name).resolve()
    db = tmp / "wb.sqlite"
    srv = AdminServer(tmp, make_admin_config(tmp, extra={"replay_only": False}))
    srv.token = srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
    demand_pilot.import_batch(db, write_manifest(tmp))
    return holder, tmp, db, srv


def assert_no_leak(test: unittest.TestCase, payload, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    for piece in LEAKED:
        test.assertNotIn(piece, text, f"{label} 泄露 {piece}")


def real_guard_spy():
    """包住真实的判定：照常执行，只数调用次数。核心已就绪时用。"""

    return unittest.mock.patch.object(demand_pilot, "guard_operational_read",
                                      unittest.mock.Mock(wraps=demand_pilot.guard_operational_read))


def write_second_manifest(root: Path) -> Path:
    """第二个正常批次：批次号、线索号与原帖域名都不同，不撞原帖键。"""

    second = {**MANIFEST, "batch_id": "i4test-b", "title": "I4 隔离测试 · 第二批次",
              "leads": [{**lead, "lead_id": f"b-{lead['lead_id']}",
                         "post_url": lead["post_url"].replace(".example.test", ".b.example.test")}
                        for lead in MANIFEST["leads"]]}
    path = root / "i4-leads-b.json"
    path.write_text(json.dumps(second, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def check_blocked(test: unittest.TestCase, responses, label: str) -> None:
    """每个响应都是同一个契约错误，且不带线索内容、本机路径、核心异常原文（核心文案里有 simulated 字样）。"""

    for name, (status, body) in responses:
        test.assertEqual((status, body["error"]["code"], body["error"]["message"]),
                         (*BLOCKED, BLOCKED_MESSAGE), f"{label}·{name}")
    assert_no_leak(test, [body for _, body in responses], label)
    test.assertNotIn("simulated", json.dumps([body for _, body in responses], ensure_ascii=False))


def simulated_store_with_leads(tmp: Path) -> Path:
    """核心入口新建并标 simulated 的隔离模拟库（项目目录之外），里面有 2 条合成线索。

    普通管理入口不再打开模拟库，所以工作台表直接用工作台存储初始化（与 simulate 命令打开它是同一份结构），
    再经模拟入口导入。
    """

    sim = demand_pilot.create_simulated_db(tmp / "sim" / "wb.sqlite")
    WorkbenchStore(sim, tmp).close()
    manifest = tmp / "simulated-leads.json"
    manifest.write_text(
        json.dumps({**MANIFEST, "data_class": demand_pilot.SIMULATED}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    demand_pilot.import_batch(sim, manifest, simulation=True)
    return sim


def startup_error(tmp: Path, db, *, replay_only: bool = False) -> AdminError | None:
    """经产品入口 create_app 启动管理服务（不起 HTTP，调度间隔 30 秒）。

    启动前检查拒绝时返回那个错误；服务起得来返回 None。调用方记得比对启动前后的库指纹与后台线程。
    """

    cfg = make_admin_config(tmp, workbench_db=str(db),
                            extra={"replay_only": replay_only, "tick_interval_seconds": 30})
    try:
        create_app(dist_dir=tmp / "dist", admin_config=cfg)
    except AdminError as exc:
        return exc
    return None


def background_threads() -> list[str]:
    """管理服务会起的后台线程：调度循环，以及工作台存储的到期清理循环。"""

    return sorted(thread.name for thread in threading.enumerate()
                  if thread.name == "pigsy-ui2-admin-tick" or thread.name.startswith("pigsy-yt-purge-"))


def assert_fixed_startup_error(test: unittest.TestCase, exc: AdminError | None, tmp: Path) -> None:
    """启动被拒，且是固定的那一个错：状态码、原因码、文案逐字相同；不带临时目录，也不带库里的内容。"""

    test.assertIsNotNone(exc, "管理入口把这个库当运营工作台打开了")
    test.assertEqual((exc.status_code, exc.code, exc.message), (*STARTUP_BLOCKED, STARTUP_MESSAGE))
    text = f"{exc.code} {exc.message}"
    test.assertNotIn(str(tmp), text)
    for piece in LEAKED:
        test.assertNotIn(piece, text, f"启动错误泄露 {piece}")


def assert_lock_released(test: unittest.TestCase, db, project_dir) -> None:
    """拒绝后同一路径的工作台存储仍拿得到写锁。存储一构造就建表，所以放在「库没有被写」的断言之后调。"""

    holder = WorkbenchStore(db, project_dir)
    try:
        test.assertTrue(holder.is_writer_owner, "拒绝后写锁没有放开")
    finally:
        holder.close()


def refused(call) -> tuple[int, dict]:
    """直接调一次下层取数，应当抛契约错误；包成 check_blocked 认的 (状态码, 响应体) 形状。"""

    try:
        call()
    except AdminError as exc:
        return exc.status_code, {"error": {"code": exc.code, "message": exc.message}}
    raise AssertionError("下层读取没有被拒")


class BlockedDemandCenterTest(unittest.TestCase):
    """核心拒绝的库（模拟需求库，或含旧合成报价样例）：需求中心三个入口统一拦下。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp, cls.tmp, cls.db, cls.srv = seeded_server("pigsy-read-blocked-")
        cls.entity = demand_center.entity_id(MANIFEST["batch_id"], "case-with-publisher")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_list_detail_and_note_are_blocked(self):
        with refusing() as core:
            listing = self.srv.req("GET", DEMAND)
            detail = self.srv.req("GET", f"{DEMAND}/{self.entity}")
            missing = self.srv.req("GET", f"{DEMAND}/dmd-doesnotexist")
            note = self.srv.req("POST", f"{DEMAND}/{self.entity}/notes", {**NOTE_BODY})
        for label, (status, body) in (("列表", listing), ("详情", detail), ("未知线索", missing), ("核查写入", note)):
            self.assertEqual((status, body["error"]["code"], body["error"]["message"]),
                             (*BLOCKED, BLOCKED_MESSAGE), label)
            self.assertEqual(set(body), {"error"}, label)
            self.assertEqual(set(body["error"]), {"code", "message", "request_id"}, label)
        # 每次读取只判一次，判定拿到的是本次读取用的连接；未知线索与已知线索同一个错，不透出存在性
        self.assertEqual(core.call_count, 4)
        self.assertTrue(all(isinstance(call.args[0], sqlite3.Connection) for call in core.call_args_list))

    def test_blocked_responses_leak_nothing(self):
        with refusing():
            responses = [self.srv.req("GET", DEMAND), self.srv.req("GET", f"{DEMAND}/{self.entity}"),
                         self.srv.req("POST", f"{DEMAND}/{self.entity}/notes", {**NOTE_BODY})]
        assert_no_leak(self, responses, "被拒响应")
        self.assertNotIn(self.tmp.name, json.dumps(responses, ensure_ascii=False))

    def test_blocked_note_writes_nothing(self):
        before = _db_fingerprint(self.db)
        with refusing():
            status, body = self.srv.req("POST", f"{DEMAND}/{self.entity}/notes", {**NOTE_BODY})
        self.assertEqual((status, body["error"]["code"]), BLOCKED)
        self.assertEqual(_db_fingerprint(self.db), before)


class PassingDemandCenterTest(unittest.TestCase):
    """普通旧库与空库：核心放行，读数与接线前一致。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp, cls.tmp, cls.db, cls.srv = seeded_server("pigsy-read-passing-")
        cls.entity = demand_center.entity_id(MANIFEST["batch_id"], "case-with-publisher")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_fixture_is_an_old_shaped_library(self):
        with contextlib.closing(sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"demand_batches", "demand_leads", "demand_evidence", "demand_receipts"} <= tables)
        self.assertNotIn("demand_lead_events", tables)  # 只经清单导入建的库：报价率工作之前的结构

    def test_normal_old_library_reads_as_before(self):
        with guard() as core:
            status, body = self.srv.req("GET", DEMAND)
            detail_status, detail = self.srv.req("GET", f"{DEMAND}/{self.entity}")
            note_status, saved = self.srv.req("POST", f"{DEMAND}/{self.entity}/notes", {**NOTE_BODY})
        lead = MANIFEST["leads"][0]
        listing = body["data"]
        self.assertEqual((status, listing["total"], [item["lead_id"] for item in listing["items"]]),
                         (200, 2, ["case-with-publisher", "case-no-publisher"]))
        first = listing["items"][0]
        self.assertEqual((first["id"], first["publisher"], first["evidence_count"], first["buyer_confirmed"],
                          first["validated"]),
                         (self.entity, lead["author"], 1, False, False))
        self.assertEqual((detail_status, detail["data"]["summary"], detail["data"]["trace"]["batch_id"]),
                         (200, lead["post_summary"], MANIFEST["batch_id"]))
        self.assertEqual((note_status, saved["data"]["replayed"], saved["data"]["note"]["entity_id"]),
                         (200, False, self.entity))
        # 列表 1、详情 1；核查写入是存在性检查 1 加刷新详情 1（既有读法，未改）
        self.assertEqual(core.call_count, 4)

    def test_empty_library_reads_as_before(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-read-empty-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, make_admin_config(tmp, extra={"replay_only": False}))
            try:
                with guard() as core:
                    status, body = srv.req("GET", DEMAND)
                    unknown = srv.req("GET", f"{DEMAND}/dmd-doesnotexist")
                self.assertEqual((status, body["data"]), (200, {"items": [], "total": 0}))
                self.assertEqual((unknown[0], unknown[1]["error"]["code"]), (404, "not_found"))
                # 没有需求表也先过判定：放不放行由核心定，api 层不自行短路
                self.assertEqual(core.call_count, 2)
            finally:
                srv.stop()


class ReplayIsolationTest(unittest.TestCase):
    """显式回放工作台：原有的演示隔离不变，仍是 403 replay_only，且不惊动核心判定。"""

    def test_replay_workbench_keeps_replay_only(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-read-replay-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, make_admin_config(tmp))  # 默认 replay_only=true
            try:
                srv.token = srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                with refusing() as core:
                    listing = srv.req("GET", DEMAND)
                    note = srv.req("POST", f"{DEMAND}/dmd-x/notes", {**NOTE_BODY})
                self.assertEqual([(status, body["error"]["code"]) for status, body in (listing, note)],
                                 [(403, "replay_only")] * 2)
                self.assertEqual(core.call_count, 0)
            finally:
                srv.stop()


class BlockedOverviewTest(unittest.TestCase):
    """工作概览经 list_states 取需求线索（核心同事已接判定）：核心拒绝时一栏报不可读，不给任何数字。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-read-overview-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        # 一条工作台商机与一次运行：证明拒绝只影响需求线索一栏
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=1, creator=0)
        seed.register_simulated_sources(wb, paths)
        seed.run_scout(wb, name="读数保护概览模拟", path_type="procurement", source_id=seed.SIM_PROCUREMENT_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_rejected_library_reports_unavailable_and_mixes_nothing(self):
        # 核心放行时的批次读数用合成值（字段与 list_states 同形），不依赖核心对这份库的判定
        state = {"batch_id": "synthetic-batch", "title": "合成需求批次（概览替身）", "leads": 6, "evidence": 12,
                 "matured": 6, "immatured": 0, "buyer_confirmed": 6, "validated": 3,
                 "observation_end_utc": "2026-12-26T16:00:00Z",
                 "quote_rate": {"numerator": 2, "denominator": 5, "immature": 1, "late": 1, "rate": 0.4}}
        with unittest.mock.patch.object(wbo.demand_pilot, "list_states", return_value=[state]):
            status, before = self.srv.req("GET", OVERVIEW)
        with unittest.mock.patch.object(wbo.demand_pilot, "list_states",
                                        side_effect=demand_pilot.DemandPilotError(CORE_REASON)):
            after_status, after = self.srv.req("GET", OVERVIEW)
        self.assertEqual((status, after_status), (200, 200))
        self.assertEqual((before["data"]["demand_leads"]["state"], before["data"]["demand_leads"]["leads"]), ("ok", 6))
        self.assertGreater(before["data"]["opportunities"]["total"], 0)
        self.assertEqual(after["data"]["demand_leads"], UNAVAILABLE)
        for key in ("scouts", "opportunities", "runs"):
            self.assertEqual(after["data"][key], before["data"][key], key)
        assert_no_leak(self, after, "工作概览")
        text = json.dumps(after, ensure_ascii=False)
        for piece in (state["batch_id"], state["title"]):
            self.assertNotIn(piece, text, piece)


class StartupGuardTest(unittest.TestCase):
    """启动前检查（联验，不装替身）：模拟需求库、类别标记表异常、读不出类别的库，普通管理入口拒绝启动。

    库按核心现行规则造（create_simulated_db、类别表 demand_store_class）；核心规则或入口若改，这一类要跟着改。
    只有「预检之后被改」一条用替身排在核心判定前面，见该用例说明。
    """

    def test_simulated_store_is_refused_before_the_lock(self):
        """核心入口新建并标 simulated 的库：取写锁之前就拒绝（连锁文件都没建），库内容没有变，两种回放设置都一样。"""

        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-sim-") as raw:
            for replay_only in (False, True):
                with self.subTest(replay_only=replay_only):
                    tmp = Path(raw).resolve() / f"replay-{int(replay_only)}"
                    tmp.mkdir()
                    sim = demand_pilot.create_simulated_db(tmp / "sim" / "wb.sqlite")
                    before, threads = _db_fingerprint(sim), background_threads()
                    assert_fixed_startup_error(self, startup_error(tmp, sim, replay_only=replay_only), tmp)
                    self.assertEqual(_db_fingerprint(sim), before)
                    self.assertEqual(background_threads(), threads)
                    self.assertFalse((sim.parent / f"{sim.name}.writer.lock").exists())
                    assert_lock_released(self, sim, tmp)

    def test_abnormal_class_table_is_refused(self):
        """类别标记表在、但不是「恰好一行 simulated」：空表、别的值、缺列，都拒绝，与模拟库同一个错。"""

        shapes = {
            "空表": ("DELETE FROM demand_store_class",),
            "别的值": ("DROP TABLE demand_store_class",
                     "CREATE TABLE demand_store_class (singleton INTEGER PRIMARY KEY, data_class TEXT)",
                     "INSERT INTO demand_store_class VALUES (1, 'operational')"),
            "缺列": ("DROP TABLE demand_store_class",
                   "CREATE TABLE demand_store_class (singleton INTEGER PRIMARY KEY)",
                   "INSERT INTO demand_store_class VALUES (1)"),
        }
        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-abnormal-") as raw:
            for number, (label, statements) in enumerate(shapes.items()):
                with self.subTest(label):
                    tmp = Path(raw).resolve() / f"case-{number}"
                    tmp.mkdir()
                    sim = demand_pilot.create_simulated_db(tmp / "sim" / "wb.sqlite")
                    with contextlib.closing(sqlite3.connect(sim, timeout=30.0)) as conn:
                        for statement in statements:
                            conn.execute(statement)
                        conn.commit()
                    before, threads = _db_fingerprint(sim), background_threads()
                    assert_fixed_startup_error(self, startup_error(tmp, sim), tmp)
                    self.assertEqual(_db_fingerprint(sim), before)
                    self.assertEqual(background_threads(), threads)
                    assert_lock_released(self, sim, tmp)

    def test_unreadable_store_is_refused(self):
        """现有文件读不出类别（不是 SQLite 文件）：不默认放行，同一个固定错误。"""

        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-unreadable-") as raw:
            tmp = Path(raw).resolve()
            junk = tmp / "junk" / "wb.sqlite"
            junk.parent.mkdir()
            junk.write_bytes(b"not a sqlite file at all" * 16)
            assert_fixed_startup_error(self, startup_error(tmp, junk), tmp)

    def test_store_flipped_after_the_precheck_is_refused_and_the_lock_released(self):
        """预检放行之后、拿到写锁之前，库被别的进程标成模拟库：锁后复核拦下，写锁放开，不起调度。

        用替身排在核心判定前面：第一次（预检）报「没有类别表」，第二次起交给真实判定。这一段窗口里工作台
        存储已经做过它自己的建表初始化（取锁与建表在构造里合一），所以这里只断言管理端自己的表一张没建。
        """

        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-flip-") as raw:
            tmp = Path(raw).resolve()
            sim = demand_pilot.create_simulated_db(tmp / "sim" / "wb.sqlite")
            real, seen = demand_pilot.store_class, []

            def precheck_misses(conn):
                seen.append(conn)
                return None if len(seen) == 1 else real(conn)

            threads = background_threads()
            with unittest.mock.patch.object(demand_pilot, "store_class", side_effect=precheck_misses) as core:
                exc = startup_error(tmp, sim)
            assert_fixed_startup_error(self, exc, tmp)
            self.assertEqual(core.call_count, 2)
            self.assertEqual([name for name in _db_fingerprint(sim)[1] if name.startswith("admin_")], [])
            assert_lock_released(self, sim, tmp)
            self.assertEqual(background_threads(), threads)

    def test_cli_reports_the_fixed_reason_without_the_path(self):
        """命令行入口（python -m api --admin-config）打印原因码与固定文案后以 2 退出：不监听端口，不带路径与库内内容。"""

        from api import __main__ as entry

        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-cli-") as raw:
            tmp = Path(raw).resolve()
            sim = simulated_store_with_leads(tmp)
            cfg = make_admin_config(tmp, workbench_db=str(sim), extra={"replay_only": False})
            out = io.StringIO()
            with unittest.mock.patch("uvicorn.run") as run, contextlib.redirect_stdout(out):
                code = entry.main(["--admin-config", str(cfg)])
            self.assertEqual(code, 2)
            run.assert_not_called()
            text = out.getvalue()
            self.assertIn(f"管理配置不可用：admin_db_not_operational（{STARTUP_MESSAGE}）", text)
            for piece in (str(tmp), *LEAKED):
                self.assertNotIn(piece, text, f"启动输出泄露 {piece}")

    def test_unmarked_stores_still_start(self):
        """没有类别表的库照常启动：新库、空文件、只经清单导入的旧库、普通回放库。旧库的需求线索照常读。"""

        with tempfile.TemporaryDirectory(prefix="pigsy-read-startup-pass-") as raw:
            tmp = Path(raw).resolve()
            legacy = tmp / "legacy" / "wb.sqlite"
            WorkbenchStore(legacy, tmp).close()
            demand_pilot.import_batch(legacy, write_manifest(tmp))
            (tmp / "empty").mkdir()
            (tmp / "empty" / "wb.sqlite").write_bytes(b"")
            cases = {"新库": (tmp / "fresh" / "wb.sqlite", False), "空文件": (tmp / "empty" / "wb.sqlite", False),
                     "旧库": (legacy, False), "回放": (tmp / "replay" / "wb.sqlite", True)}
            for label, (db, replay_only) in cases.items():
                with self.subTest(label):
                    srv = AdminServer(tmp, make_admin_config(tmp, workbench_db=str(db),
                                                             extra={"replay_only": replay_only}))
                    try:
                        status, body = srv.req("GET", "/api/v1/admin/capability")
                        self.assertEqual((status, body["data"]["write_enabled"], body["data"]["replay_only"]),
                                         (200, True, replay_only))
                        if label == "旧库":
                            with real_guard_spy() as core:
                                status, body = srv.req("GET", DEMAND)
                            self.assertEqual((status, body["data"]["total"], core.call_count), (200, 2, 1))
                    finally:
                        srv.stop()


class JointReadGuardTest(unittest.TestCase):
    """联验：不装替身，用真实的 guard_operational_read。库按核心现行规则造（demand_store_class 标记、
    SYNTHETIC_MARKERS、模拟入口的 simulation=True）；核心规则或入口若改，这一类要跟着改。

    模拟库那一普通管理入口已经起不了服务（见 StartupGuardTest），所以它的下层读保护不经 HTTP，
    直接调需求中心与工作概览的取数函数。
    """

    def test_simulated_store_is_refused_by_the_normal_admin_entry(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-read-joint-sim-") as raw:
            tmp = Path(raw).resolve()
            sim = simulated_store_with_leads(tmp)
            # 更早的拒绝：普通管理入口在取写锁之前就拦下，服务起不来，库内容没有变
            before, threads = _db_fingerprint(sim), background_threads()
            assert_fixed_startup_error(self, startup_error(tmp, sim), tmp)
            self.assertEqual(_db_fingerprint(sim), before)
            self.assertEqual(background_threads(), threads)
            # 下层读保护不变：库里真有这条线索，但列表、详情、核查写入与概览的需求线索一栏照旧不给
            entity = demand_center.entity_id(MANIFEST["batch_id"], "case-with-publisher")
            center = demand_center.DemandCenter(sim, VerificationNotes(sim))
            with real_guard_spy() as core:
                responses = [("列表", refused(center.list)), ("详情", refused(lambda: center.detail(entity))),
                             ("核查写入", refused(lambda: center.save_note(
                                 entity, {**NOTE_BODY}, digest="0" * 64, recorded_at="2026-12-12T00:00:00Z")))]
                overview = wbo.demand_leads(sim)
            check_blocked(self, responses, "模拟库")
            self.assertEqual(overview, UNAVAILABLE)
            self.assertEqual(core.call_count, 4)  # 需求中心三次，加概览经 list_states 一次
            self.assertEqual(_db_fingerprint(sim), before)
            assert_lock_released(self, sim, tmp)

    def test_store_holding_a_mislabelled_sample_is_refused_as_a_whole(self):
        holder, tmp, db, srv = seeded_server("pigsy-read-joint-old-")
        try:
            demand_pilot.import_batch(db, write_second_manifest(tmp))
            status, body = srv.req("GET", DEMAND)
            self.assertEqual((status, body["data"]["total"]), (200, 4))  # 两个正常批次：真实判定放行
            clean = demand_center.entity_id("i4test-b", "b-case-with-publisher")
            # 旧版运营入口收过带标记的合成清单，现在的入口不收了：按「复现旧库的样子」直接改库内标题
            with contextlib.closing(sqlite3.connect(db, timeout=30.0)) as conn:
                conn.execute("UPDATE demand_batches SET title = ? || title WHERE batch_id = ?",
                             (demand_pilot.SYNTHETIC_MARKERS[0], MANIFEST["batch_id"]))
                conn.commit()
            before = _db_fingerprint(db)
            with real_guard_spy() as core:
                responses = [("列表", srv.req("GET", DEMAND)),
                             ("干净批次的线索", srv.req("GET", f"{DEMAND}/{clean}")),
                             ("核查写入", srv.req("POST", f"{DEMAND}/{clean}/notes", {**NOTE_BODY}))]
                overview_status, overview = srv.req("GET", OVERVIEW)
            check_blocked(self, responses, "含旧合成样例的库")
            # 整库拒绝：干净批次不单独列出，核查记录也不写
            self.assertEqual((overview_status, overview["data"]["demand_leads"]), (200, UNAVAILABLE))
            self.assertEqual(core.call_count, 4)
            self.assertEqual(_db_fingerprint(db), before)
        finally:
            srv.stop()
            holder.cleanup()

    def test_mislabelled_sample_already_in_the_store_still_starts_and_is_refused_as_a_whole(self):
        """历史错标：错标样例在启动之前就在库里。这类库没有类别表，也不是模拟库，启动不拦；读取照旧整库拒绝。"""

        with tempfile.TemporaryDirectory(prefix="pigsy-read-joint-history-") as raw:
            tmp = Path(raw).resolve()
            db = tmp / "wb.sqlite"
            WorkbenchStore(db, tmp).close()
            demand_pilot.import_batch(db, write_manifest(tmp))
            demand_pilot.import_batch(db, write_second_manifest(tmp))
            with contextlib.closing(sqlite3.connect(db, timeout=30.0)) as conn:
                conn.execute("UPDATE demand_batches SET title = ? || title WHERE batch_id = ?",
                             (demand_pilot.SYNTHETIC_MARKERS[0], MANIFEST["batch_id"]))
                conn.commit()
            srv = AdminServer(tmp, make_admin_config(tmp, workbench_db=str(db), extra={"replay_only": False}))
            try:
                status, body = srv.req("GET", "/api/v1/admin/capability")
                self.assertEqual((status, body["data"]["write_enabled"]), (200, True))
                srv.token = body["data"]["csrf_token"]  # 核查写入要带令牌，才轮得到读取保护来拒
                clean = demand_center.entity_id("i4test-b", "b-case-with-publisher")
                before = _db_fingerprint(db)
                with real_guard_spy() as core:
                    responses = [("列表", srv.req("GET", DEMAND)),
                                 ("干净批次的线索", srv.req("GET", f"{DEMAND}/{clean}")),
                                 ("核查写入", srv.req("POST", f"{DEMAND}/{clean}/notes", {**NOTE_BODY}))]
                    overview_status, overview = srv.req("GET", OVERVIEW)
                check_blocked(self, responses, "含历史错标样例的库")
                self.assertEqual((overview_status, overview["data"]["demand_leads"]), (200, UNAVAILABLE))
                self.assertEqual(core.call_count, 4)
                self.assertEqual(_db_fingerprint(db), before)
            finally:
                srv.stop()

    def test_normal_old_store_and_empty_store_pass_the_real_guard(self):
        holder, tmp, db, srv = seeded_server("pigsy-read-joint-pass-")
        try:
            with real_guard_spy() as core:
                status, body = srv.req("GET", DEMAND)
                overview_status, overview = srv.req("GET", OVERVIEW)
            demand = overview["data"]["demand_leads"]
            self.assertEqual((status, body["data"]["total"]), (200, 2))
            self.assertEqual((overview_status, demand["state"], demand["leads"], len(demand["batches"])),
                             (200, "ok", 2, 1))
            self.assertEqual(core.call_count, 2)
        finally:
            srv.stop()
            holder.cleanup()
        with tempfile.TemporaryDirectory(prefix="pigsy-read-joint-empty-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, make_admin_config(tmp, extra={"replay_only": False}))
            try:
                with real_guard_spy() as core:
                    status, body = srv.req("GET", DEMAND)
                    overview_status, overview = srv.req("GET", OVERVIEW)
                self.assertEqual((status, body["data"]), (200, {"items": [], "total": 0}))
                self.assertEqual((overview_status, overview["data"]["demand_leads"]["state"]), (200, "none"))
                self.assertEqual(core.call_count, 2)
            finally:
                srv.stop()

    def test_replay_workbench_does_not_reach_the_real_guard(self):
        with tempfile.TemporaryDirectory(prefix="pigsy-read-joint-replay-") as raw:
            tmp = Path(raw)
            srv = AdminServer(tmp, make_admin_config(tmp))  # 默认 replay_only=true
            try:
                srv.token = srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
                with real_guard_spy() as core:
                    status, body = srv.req("GET", DEMAND)
                self.assertEqual((status, body["error"]["code"]), (403, "replay_only"))
                self.assertEqual(core.call_count, 0)
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
