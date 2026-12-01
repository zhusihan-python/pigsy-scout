"""M1.1 离线回放验收：V1-ACCEPTANCE A2 与 M1.md 的回放表。

在仓库根目录运行：python3 -m unittest discover -s tests -v
所有数据库建在临时目录，不动 data/ 下的库。
"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from pigsy_scout import cli, find_tender, ocds, store

ROOT = Path(__file__).resolve().parent.parent
REAL_CONFIG = "configs/replay-real.json"
SYNTHETIC_CONFIG = "configs/replay-synthetic.json"
REAL_SAMPLE = ROOT / "fixtures/fts-2026-11-30.json"
BATCH_1 = ROOT / "fixtures/replay/batch-1.json"
BATCH_2 = ROOT / "fixtures/replay/batch-2.json"
FOURTH = "ocds-h6vhtk-07c5d0"
FOURTH_NOTICE = "112624-2026"
SYNTHETIC_NOTICE = "synthetic-112624-2026-r1"
CRASH_EXIT = 70
NOTICE_BASE = "https://www.find-tender.service.gov.uk/Notice/"

# 同一毫秒内只差 1 微秒。较旧公告的 release ID 字典序较大，较新流程的 OCID 字典序较大。
# 时间函数只看小数秒的前三位，会把它们当成同一时刻而排错。
BOUNDARY_PACKAGE = {
    "version": "1.1",
    "releases": [
        {"ocid": "ocds-aa-y", "id": "y-1", "date": "2026-11-27T13:50:06.000001Z",
         "tender": {"title": "Y", "value": {"amount": 3, "currency": "GBP"}}},
        {"ocid": "ocds-zz-x", "id": "zz-older", "date": "2026-11-27T13:50:06.000001Z",
         "tender": {"title": "X older", "value": {"amount": 1, "currency": "GBP"}}},
        {"ocid": "ocds-zz-x", "id": "aa-newer", "date": "2026-11-27T13:50:06.000002Z",
         "tender": {"title": "X newer", "value": {"amount": 2, "currency": "GBP"}}},
    ],
}

# 修订 f10fcc88 及更早版本写入库里的视图定义
OLD_VIEW_SQL = """CREATE VIEW IF NOT EXISTS process_current AS
SELECT e.*,
       (SELECT MIN(observed_at) FROM evidence x
        WHERE x.source = e.source AND x.ocid = e.ocid) AS first_seen_at,
       (SELECT COUNT(*) FROM evidence x
        WHERE x.source = e.source AND x.ocid = e.ocid) AS evidence_count
FROM evidence e
WHERE e.release_id = (
    SELECT x.release_id FROM evidence x
    WHERE x.source = e.source AND x.ocid = e.ocid
    ORDER BY julianday(x.release_date) DESC, x.release_id DESC
    LIMIT 1
)"""

# 对比两个库时不取随挂钟变化的采集观察时间
EVIDENCE_COLUMNS = (
    "source, ocid, release_id, release_date, config_version, package_uri, license,"
    " buyer_id, buyer_name, tender_id, title, tender_status, amount, currency,"
    " tender_period_end, notice_url, raw_json"
)
STATE_COLUMNS = (
    "source, ocid, release_id, release_date, buyer_name, title, amount, currency,"
    " tender_period_end, tender_status, notice_url, evidence_count"
)


def cli_output(*argv):
    """进程内执行命令行，返回（退出码, 标准输出, 标准错误）。"""

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def query(database, columns, table, order):
    conn = sqlite3.connect(database)
    try:
        return conn.execute(f"SELECT {columns} FROM {table} ORDER BY {order}").fetchall()
    finally:
        conn.close()


def counts(database):
    """返回（流程数, 证据数）。"""

    conn = sqlite3.connect(database)
    try:
        return conn.execute(
            "SELECT (SELECT COUNT(*) FROM process_current), (SELECT COUNT(*) FROM evidence)"
        ).fetchone()
    finally:
        conn.close()


def current_amount(database, ocid):
    conn = sqlite3.connect(database)
    try:
        return conn.execute(
            "SELECT amount FROM process_current WHERE ocid = ?", (ocid,)
        ).fetchone()[0]
    finally:
        conn.close()


def schema_version(database):
    """库结构每变一次加一，用来判断重新打开时有没有改库。"""

    conn = sqlite3.connect(database)
    try:
        return conn.execute("PRAGMA schema_version").fetchone()[0]
    finally:
        conn.close()


class ReplayAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.origin = os.getcwd()
        os.chdir(ROOT)  # 配置里的路径相对当前工作目录

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.origin)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_ok(self, *argv):
        code, out, err = cli_output(*argv)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def test_full_real_sample_gives_10_processes_and_10_evidence(self):
        db = self.tmp / "real.sqlite"
        base = ("--config", REAL_CONFIG, "--db", str(db))

        out = self.run_ok("run", *base)
        self.assertIn("解析 10 条公告：新增 10 条，已存在 0 条", out)
        self.assertIn("当前 10 条流程 / 10 条证据", out)

        # 相同输入再触发一次：不新增流程，也不新增证据
        out = self.run_ok("run", *base)
        self.assertIn("解析 10 条公告：新增 0 条，已存在 10 条", out)
        self.assertIn("当前 10 条流程 / 10 条证据", out)
        self.assertEqual(counts(db), (10, 10))

    def test_every_real_release_maps_field_by_field(self):
        db = self.tmp / "real.sqlite"
        self.run_ok("run", "--config", REAL_CONFIG, "--db", str(db))
        package = json.loads(REAL_SAMPLE.read_text(encoding="utf-8"))
        conn = sqlite3.connect(db)
        try:
            cursor = conn.execute("SELECT * FROM evidence ORDER BY release_date DESC")
            rows = cursor.fetchall()
            names = [column[0] for column in cursor.description]
        finally:
            conn.close()

        self.assertEqual(len(rows), 10)
        by_ocid = {release["ocid"]: release for release in package["releases"]}
        for row in rows:
            stored = dict(zip(names, row))
            release = by_ocid[stored["ocid"]]
            tender = release["tender"]
            value = tender.get("value", {})
            with self.subTest(ocid=stored["ocid"]):
                expected = {
                    "source": "find_tender",
                    "ocid": release["ocid"],
                    "release_id": release["id"],
                    "release_date": release["date"],
                    "package_uri": package["uri"],
                    "license": package["license"],
                    "buyer_id": release["buyer"]["id"],
                    "buyer_name": release["buyer"]["name"],
                    "tender_id": tender["id"],
                    "title": tender["title"],
                    "tender_status": tender["status"],
                    "amount": float(value["amount"]) if "amount" in value else None,
                    "currency": value.get("currency"),
                    "tender_period_end": tender["tenderPeriod"]["endDate"],
                    "notice_url": NOTICE_BASE + release["id"],
                    "config_version": "m1.1-replay-1",
                    "raw_json": json.dumps(release, ensure_ascii=False),
                }
                for key, want in expected.items():
                    self.assertEqual(stored[key], want, key)
                self.assertRegex(stored["observed_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_fourth_record_detail_shows_the_sample_values(self):
        db = self.tmp / "real.sqlite"
        self.run_ok("run", "--config", REAL_CONFIG, "--db", str(db))

        out = self.run_ok("show", "--config", REAL_CONFIG, "--db", str(db), FOURTH)
        for text in (
            "East Dunbartonshire Council（GB-FTS-98）",
            "14T Road Marking & Lining Vehicle",
            "EDC/2026/4493",
            FOURTH,
            FOURTH_NOTICE,
            NOTICE_BASE + FOURTH_NOTICE,
            "2026-11-27T13:50:06Z",
            "2027-01-13T12:00:00Z",
            "GBP 180,000",
            "m1.1-replay-1",
            "证据 1 条",
        ):
            self.assertIn(text, out)

    def test_list_prints_one_row_per_process_newest_first(self):
        db = self.tmp / "real.sqlite"
        base = ("--config", REAL_CONFIG, "--db", str(db))
        self.run_ok("run", *base)
        out = self.run_ok("list", *base)
        lines = out.splitlines()

        self.assertEqual(lines[0], "共 10 条流程 / 10 条证据")
        dates = [line.split()[2] for line in lines[2:]]
        self.assertEqual(len(dates), 10)
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertIn("GBP 180,000", lines[5])  # 第 4 条：2026-11-27T13:50:06Z
        self.assertIn("2026-12-11", out)  # 第 8 条只有日期的截止时间原样保留

    def test_batch_fixtures_are_the_specified_slices_of_the_real_sample(self):
        package = json.loads(REAL_SAMPLE.read_text(encoding="utf-8"))
        real = package["releases"]
        batch_1 = json.loads(BATCH_1.read_text(encoding="utf-8"))
        batch_2 = json.loads(BATCH_2.read_text(encoding="utf-8"))

        for batch in (batch_1, batch_2):
            for key in ("uri", "version", "publishedDate", "publisher", "license"):
                self.assertEqual(batch[key], package[key], key)

        self.assertEqual(batch_1["releases"], real[:9])
        self.assertEqual(batch_2["releases"][:3], real[:3])
        self.assertEqual(batch_2["releases"][4:], real[4:10])

        synthetic = batch_2["releases"][3]
        revised = dict(real[3], id=SYNTHETIC_NOTICE, date="2026-11-28T09:00:00Z")
        revised["tender"] = dict(real[3]["tender"], value={"amount": 181000, "currency": "GBP"})
        self.assertEqual(synthetic, revised)  # 只改了 release ID、日期和金额
        self.assertGreater(synthetic["date"], real[3]["date"])
        self.assertIn("synthetic", synthetic["id"])  # 明确标记为合成
        self.assertEqual(batch_2["replayBatch"]["syntheticReleases"][0]["id"], SYNTHETIC_NOTICE)

    def test_replay_table_steps_1_to_3(self):
        db = self.tmp / "synthetic.sqlite"
        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))

        out = self.run_ok("run", *base)  # 1：前 9 条真实记录
        self.assertIn("当前 9 条流程 / 9 条证据", out)

        out = self.run_ok("run", *base, "--input", str(BATCH_2))  # 2：加合成修订与第 10 条
        self.assertIn("解析 10 条公告：新增 2 条，已存在 8 条", out)
        self.assertIn("当前 10 条流程 / 11 条证据", out)
        self.assertEqual(current_amount(db, FOURTH), 181000.0)
        out = self.run_ok("show", *base, FOURTH)
        self.assertIn("[当前] 公告 " + SYNTHETIC_NOTICE, out)
        self.assertIn("[历史] 公告 " + FOURTH_NOTICE, out)
        self.assertIn("GBP 181,000", out)
        self.assertIn("GBP 180,000", out)
        self.assertIn("证据 2 条", out)
        self.assertEqual(counts(db), (10, 11))

        self.run_ok("run", *base, "--input", str(BATCH_2))  # 3：重跑第 2 批
        out = self.run_ok("run", *base, "--input", str(BATCH_1))  # 3：再跑旧的第 1 批
        self.assertIn("解析 9 条公告：新增 0 条，已存在 9 条", out)
        self.assertIn("当前 10 条流程 / 11 条证据", out)
        self.assertEqual(counts(db), (10, 11))
        self.assertEqual(current_amount(db, FOURTH), 181000.0)  # 旧页不盖掉较新的状态

    def test_replay_table_step_4_interrupted_batch_recovers_on_retry(self):
        crashed = self.tmp / "crashed.sqlite"
        clean = self.tmp / "clean.sqlite"
        crashed_args = ("--config", SYNTHETIC_CONFIG, "--db", str(crashed))
        clean_args = ("--config", SYNTHETIC_CONFIG, "--db", str(clean))

        self.run_ok("run", *crashed_args)  # 新库从第 1 批开始
        crash = subprocess.run(
            [sys.executable, "-m", "tests.crash_on_commit", "run", *crashed_args,
             "--input", str(BATCH_2)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(crash.returncode, CRASH_EXIT, crash.stderr)
        self.assertNotIn("当前", crash.stdout)  # 没走到汇总输出
        self.assertEqual(counts(crashed), (9, 9))  # 第 2 批一行都没留下

        out = self.run_ok("run", *crashed_args, "--input", str(BATCH_2))  # 重启并重试
        self.assertIn("解析 10 条公告：新增 2 条，已存在 8 条", out)
        self.assertIn("当前 10 条流程 / 11 条证据", out)

        # 无中断对照：新库依次跑第 1、2 批
        self.run_ok("run", *clean_args)
        self.run_ok("run", *clean_args, "--input", str(BATCH_2))
        self.assertEqual(counts(clean), (10, 11))
        self.assertEqual(
            query(crashed, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
            query(clean, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
        )
        self.assertEqual(
            query(crashed, STATE_COLUMNS, "process_current", "source, ocid"),
            query(clean, STATE_COLUMNS, "process_current", "source, ocid"),
        )

    def test_current_state_orders_by_time_not_by_text(self):
        db = self.tmp / "fraction.sqlite"
        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))
        original = json.loads(BATCH_1.read_text(encoding="utf-8"))["releases"][3]
        # 只晚半秒的修订：按文本比较会排在前面，按时间比较才在后
        later = json.loads(json.dumps(original))
        later["id"] = "later-112624-2026"
        later["date"] = "2026-11-27T13:50:06.500Z"
        path = self.tmp / "fraction.json"
        path.write_text(
            json.dumps({"version": "1.1", "releases": [later, original]}), encoding="utf-8"
        )
        self.run_ok("run", *base, "--input", str(path))

        state = query(db, "release_id, release_date", "process_current", "ocid")[0]
        self.assertEqual(state, ("later-112624-2026", "2026-11-27T13:50:06.500000Z"))

        # 反向重放较早的整秒公告：当前状态不变，历史仍按时间倒序
        path.write_text(
            json.dumps({"version": "1.1", "releases": [original]}), encoding="utf-8"
        )
        self.run_ok("run", *base, "--input", str(path))
        state = query(db, "release_id, release_date", "process_current", "ocid")[0]
        self.assertEqual(state, ("later-112624-2026", "2026-11-27T13:50:06.500000Z"))
        out = self.run_ok("show", *base, FOURTH)
        self.assertLess(
            out.index("[当前] 公告 later-112624-2026"),
            out.index("[历史] 公告 " + FOURTH_NOTICE),
        )

    def test_ordering_is_exact_to_the_microsecond(self):
        db = self.tmp / "boundary.sqlite"
        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))
        path = self.tmp / "boundary.json"
        path.write_text(json.dumps(BOUNDARY_PACKAGE), encoding="utf-8")
        self.run_ok("run", *base, "--input", str(path))

        state = dict(query(db, "ocid, release_id", "process_current", "ocid"))
        self.assertEqual(state, {"ocds-zz-x": "aa-newer", "ocds-aa-y": "y-1"})  # 当前
        out = self.run_ok("show", *base, "ocds-zz-x")
        self.assertLess(
            out.index("[当前] 公告 aa-newer"), out.index("[历史] 公告 zz-older")
        )  # 历史
        rows = self.run_ok("list", *base).splitlines()[2:]
        self.assertEqual([row.split()[1] for row in rows], ["ocds-zz-x", "ocds-aa-y"])  # 列表

    def test_old_view_is_replaced_when_the_database_is_reopened(self):
        db = self.tmp / "old.sqlite"
        records = ocds.parse_package(
            BOUNDARY_PACKAGE, source="find_tender", notice_url=find_tender.notice_url
        )
        old = sqlite3.connect(db)
        try:
            # 按修订 f10fcc88 的方式建库：旧视图定义，直接写入，不经 store.connect
            old.executescript(store.TABLE_SQL + "\n" + OLD_VIEW_SQL)
            store.ingest(old, records, observed_at="2026-11-30T00:00:00Z", config_version="test")
            current = old.execute(
                "SELECT release_id FROM process_current WHERE ocid = 'ocds-zz-x'"
            ).fetchone()[0]
            self.assertEqual(current, "zz-older")  # 旧规则在同一毫秒内按 release ID 倒序，取错
        finally:
            old.close()

        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))
        out = self.run_ok("show", *base, "ocds-zz-x")
        self.assertIn("[当前] 公告 aa-newer", out)
        rows = self.run_ok("list", *base).splitlines()[2:]
        self.assertEqual([row.split()[1] for row in rows], ["ocds-zz-x", "ocds-aa-y"])

        conn = sqlite3.connect(db)
        try:
            sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'process_current'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(" ".join(sql.split()), " ".join(store.VIEW_SQL.split()))

        version = schema_version(db)
        store.connect(db).close()  # 定义已是现行规则：再打开不改库
        self.assertEqual(schema_version(db), version)

    def test_reopening_a_current_database_does_not_write(self):
        db = self.tmp / "fresh.sqlite"
        store.connect(db).close()
        version = schema_version(db)
        store.connect(db).close()
        store.connect(db, create=False).close()
        self.assertEqual(schema_version(db), version)

    def test_sparse_releases_pool_without_optional_fields(self):
        db = self.tmp / "sparse.sqlite"
        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))
        full = json.loads(BATCH_1.read_text(encoding="utf-8"))["releases"][0]
        mixed = [
            full,
            {"ocid": "sparse-1", "id": "sparse-1-r1", "date": "2026-11-27T10:00:00Z",
             "tender": {"title": "No buyer", "status": "planning"}},
            {"ocid": "sparse-2", "id": "sparse-2-r1", "date": "2026-11-27T10:01:00Z",
             "buyer": {"name": "Buyer without id"}},
            {"ocid": "sparse-3", "id": "sparse-3-r1", "date": "2026-11-27T10:02:00Z",
             "buyer": {"id": 98, "name": "Integer buyer id"},
             "tender": {"id": 4493, "title": "Integer tender id"}},
        ]
        path = self.tmp / "mixed.json"
        path.write_text(json.dumps({"version": "1.1", "releases": mixed}), encoding="utf-8")

        out = self.run_ok("run", *base, "--input", str(path))
        self.assertIn("解析 4 条公告：新增 4 条，已存在 0 条", out)
        self.assertEqual(counts(db), (4, 4))
        stored = {
            row[0]: row[1:]
            for row in query(
                db,
                "ocid, buyer_id, buyer_name, tender_id, title, amount, tender_period_end",
                "evidence",
                "ocid",
            )
        }
        self.assertEqual(stored["sparse-1"], (None, None, None, "No buyer", None, None))
        self.assertEqual(stored["sparse-2"], (None, "Buyer without id", None, None, None, None))
        self.assertEqual(
            stored["sparse-3"], ("98", "Integer buyer id", "4493", "Integer tender id", None, None)
        )
        out = self.run_ok("show", *base, "sparse-1")
        self.assertRegex(out, r"(?m)^  买家\s+未知$")

    def test_ingest_counts_only_this_connection_s_inserts(self):
        db = self.tmp / "race.sqlite"
        package = json.loads(BATCH_2.read_text(encoding="utf-8"))
        records = ocds.parse_package(
            package, source="find_tender", notice_url=find_tender.notice_url
        )
        first = store.connect(db)
        other = store.connect(db)

        class OtherConnectionWritesFirst:
            """A 连接批量插入之前，先让 B 连接入池同一批的前 3 条并提交。"""

            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def executemany(self, sql, rows):
                store.ingest(
                    other, records[:3],
                    observed_at="2026-11-30T00:00:00Z", config_version="test",
                )
                return self._conn.executemany(sql, rows)

        try:
            inserted, existing = store.ingest(
                OtherConnectionWritesFirst(first), records,
                observed_at="2026-11-30T00:00:01Z", config_version="test",
            )
        finally:
            first.close()
            other.close()
        self.assertEqual((inserted, existing), (7, 3))
        self.assertEqual(counts(db), (10, 10))

    def test_bad_config_exits_2_without_creating_a_database(self):
        good = {
            "version": "v1",
            "source": {"connector": "find_tender", "replay_file": "fixtures/replay/batch-1.json"},
            "database": "unused.sqlite",
        }
        cases = {
            "missing database": {key: value for key, value in good.items() if key != "database"},
            "unknown field": {**good, "frequency": "daily"},
            "unknown source field": {**good, "source": {**good["source"], "stages": "tender"}},
            "unsupported connector": {**good, "source": {**good["source"], "connector": "other"}},
            "blank version": {**good, "version": " "},
            "not an object": ["version"],
        }
        for index, (name, content) in enumerate(cases.items()):
            with self.subTest(name):
                path = self.tmp / f"config-{index}.json"
                path.write_text(json.dumps(content), encoding="utf-8")
                db = self.tmp / f"db-{index}.sqlite"
                code, out, err = cli_output("run", "--config", str(path), "--db", str(db))
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("错误："), err)
                self.assertFalse(db.exists())

        for name, text in (("not json", "{"), ("missing file", None)):
            with self.subTest(name):
                path = self.tmp / f"{name.replace(' ', '-')}.json"
                if text is not None:
                    path.write_text(text, encoding="utf-8")
                code, _, err = cli_output("list", "--config", str(path))
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("错误："), err)

    def test_read_commands_do_not_create_a_database(self):
        db = self.tmp / "missing.sqlite"
        for command, extra in (("list", ()), ("show", (FOURTH,))):
            with self.subTest(command):
                code, out, err = cli_output(command, "--config", REAL_CONFIG, "--db", str(db), *extra)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("库文件不存在", err)
                self.assertFalse(db.exists())

    def test_malformed_release_rejects_the_whole_batch(self):
        db = self.tmp / "strict.sqlite"
        base = ("--config", SYNTHETIC_CONFIG, "--db", str(db))
        self.run_ok("run", *base)
        batch = json.loads(BATCH_2.read_text(encoding="utf-8"))
        cases = {
            "missing ocid": (lambda r: r["releases"][0].pop("ocid"), "第 1 条 release ocid 缺失"),
            "date without timezone": (
                lambda r: r["releases"][2].update(date="2026-11-27T14:21:29"),
                "第 3 条 release date 缺少时区",
            ),
            "amount is text": (
                lambda r: r["releases"][0]["tender"].update(value={"amount": "high"}),
                "第 1 条 release tender.value.amount 应为数字",
            ),
        }
        for name, (break_package, message) in cases.items():
            with self.subTest(name):
                broken = json.loads(json.dumps(batch))
                break_package(broken)
                path = self.tmp / "broken.json"
                path.write_text(json.dumps(broken), encoding="utf-8")
                code, out, err = cli_output("run", *base, "--input", str(path))
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)
                self.assertEqual(counts(db), (9, 9))  # 整批不入池，库保持原样

    def test_empty_package_ingests_nothing(self):
        db = self.tmp / "empty.sqlite"
        path = self.tmp / "empty.json"
        package = json.loads(BATCH_1.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**package, "releases": []}), encoding="utf-8")
        out = self.run_ok("run", "--config", SYNTHETIC_CONFIG, "--db", str(db), "--input", str(path))
        self.assertIn("解析 0 条公告：新增 0 条，已存在 0 条", out)
        self.assertIn("当前 0 条流程 / 0 条证据", out)

    def test_show_unknown_process_exits_1(self):
        db = self.tmp / "real.sqlite"
        self.run_ok("run", "--config", REAL_CONFIG, "--db", str(db))
        code, out, err = cli_output("show", "--config", REAL_CONFIG, "--db", str(db), "ocds-none")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("未找到流程", err)


if __name__ == "__main__":
    unittest.main()
