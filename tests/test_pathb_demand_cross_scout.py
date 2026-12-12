"""路径 B 跨 Scout 重复需求：同一数据类别、博主、视频、规范化需求名称只留首条（G2 · D7 / S3-p3）。

全部为合成数据：YouTube 响应来自产品测试自带的假打开器，工作台库是仓库外的临时库。
「旧库」用存储层直接写入的行模拟，不读取任何真实库。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_demand, pathb_demand_ui, web, webstore, workbench
from tests.test_youtube_discovery import _sample_opener, _write_key

PROJECT_DIR = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1:8933"
HEADERS = {"Origin": f"http://{HOST}", "Content-Type": "application/x-www-form-urlencoded"}
ITEM_KEY = "youtube:UC-HIT-01"
VIDEO_ID = "vid-hit-1"
# 到期清理会删除的接口原文键：来源追溯条目里不得出现
API_TEXT_KEYS = {"query", "queried_at", "expires_at", "video_published_at"}
# 决定日志里的动作名。写字面量而不引用产品常量：本文件要能在旧代码上做反向验证
DUPLICATE_ACTION = "duplicate_source"
# 追加来源只允许改动这两列：决定日志多一条，版本号递增以防旧页面覆盖
TRACE_TOUCHED_COLUMNS = {"decision_log_json", "version"}
MODEL_FORM = {
    "m_creator_quantity": "300", "m_supplier_moq": "100", "m_creator_price_per_unit": "25",
    "m_verify_hours": "6", "m_supply_fit": "strong", "m_collection_days": "30", "reason": "x",
    "commercial_use": "allowed", "commercial_evidence": "模拟：与博主的邮件记录 sim-mail-01",
}


def _one(raw, default=""):
    if isinstance(raw, (list, tuple)):
        return raw[0] if raw else default
    return default if raw is None else str(raw)


class CrossScoutDemandDedupeTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.wb = workbench.WorkbenchStore(
            self.tmp / "wb.sqlite", PROJECT_DIR,
            youtube_api_key_file=_write_key(self.tmp), youtube_opener=_sample_opener(),
        )
        store = webstore.Store(PROJECT_DIR / "fixtures" / "web-demo", "replay")
        store.startup()
        self.app = web.App(store, workbench=self.wb)
        self.svc = pathb_demand_ui._service(self.app)

    def tearDown(self):
        self.wb.close()
        self._td.cleanup()

    # ------------------------------------------------------------ 夹具

    def scout(self, name: str) -> dict:
        """新建一个 Scout 并跑完一次合成运行（命中同一频道、同一视频）；返回 scout_id 与 run_id。"""

        raw = urllib.parse.urlencode({
            "path_type": "creator", "name": name, "source_id": "youtube-public-api",
            "purpose": "creator_scouting", "yt_fields_present": "1", "yt_query": "DIY jig",
            "yt_channel_country": "US", "yt_followers_min": "10000", "yt_followers_max": "100000",
            "yt_max_pages": "1",
        }).encode("utf-8")
        status, _, _ = self.app.post("/scouts", HOST, raw, HEADERS)
        self.assertEqual(status, 303)
        scout = next(s for s in self.wb.list_scouts() if s["name"] == name)
        run = self.wb.start_run(scout["scout_id"], trigger_kind="manual", sync=True)
        self.assertEqual(run["status"], "succeeded")
        return {"scout_id": scout["scout_id"], "run_id": run["run_id"]}

    def form(self, source: dict, title="跨 Scout 夹具", video_id=VIDEO_ID, **extra) -> dict:
        data = {
            "run_id": source["run_id"], "item_key": ITEM_KEY, "video_id": video_id, "title": title,
            "need_text": "受众留言求购量产版夹具", "existing_supply": "自制", "our_value": "批量加工",
            "payer": "@synthetic_hit_maker", "deliverable": "夹具 300 套", "signal_type": "purchase_request",
            "signal_count": "3", "signal_observed_at": "2026-11-20", "reason": "合成：视频 2:10 处受众留言求购",
        }
        data.update(extra)
        return data

    def legacy_row(self, source: dict, *, title: str, demand_id: str, dedupe_key: str, created_at: str,
                   item_key: str = ITEM_KEY) -> dict:
        """按旧版本的写法直接写一行（模拟旧库里的既有需求），不经过 create。"""

        run, item, video = self.svc.resolve_source(source["run_id"], ITEM_KEY, VIDEO_ID)
        return {
            "demand_id": demand_id, "dedupe_key": dedupe_key, "scout_id": source["scout_id"],
            "run_id": source["run_id"], "item_key": item_key, "video_id": VIDEO_ID,
            "video_url": video.get("url") or f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "creator_key": item_key, "creator_handle": "Synthetic", "video_title": "Synthetic video 1",
            "title": title, "need_text": "合成：旧库里的需求", "existing_supply": "自制", "our_value": "批量加工",
            "payer": "@synthetic_hit_maker", "deliverable": "夹具 300 套", "signal_type": "purchase_request",
            "signal_count": 3, "signal_observed_at": "2026-11-20", "data_class": "operational", "status": "verify",
            "reason": "合成：旧库记录",
            "source_json": json.dumps(pathb_demand.source_ref(run, item, video), ensure_ascii=False),
            "decision_log_json": "[]", "created_at": created_at, "updated_at": created_at, "created_by": "operator",
        }

    def rows(self) -> list[dict]:
        """pathb_demands 的逐列快照（不经服务层解码），用于比对「除决定日志与版本号外逐列未改」。"""

        with contextlib.closing(sqlite3.connect(self.svc.demands.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute("SELECT * FROM pathb_demands ORDER BY demand_id")]

    @staticmethod
    def traces(demand: dict) -> list[dict]:
        return [e for e in demand["decision_log"] if e["action"] == DUPLICATE_ACTION]

    def assert_only_trace_columns_changed(self, before: dict, after: dict) -> None:
        self.assertEqual({k for k in before if before[k] != after[k]}, TRACE_TOUCHED_COLUMNS)
        self.assertEqual(after["version"], before["version"] + 1)

    def task_count(self) -> int:
        return len(self.app.follow_router.follow_store.list_tasks(status="all"))

    # ------------------------------------------------------------ 首条归属与来源追溯

    def test_second_scout_gets_first_record_and_later_source_is_logged(self):
        a, b = self.scout("首条甲"), self.scout("重复乙")
        first, created = self.svc.create(self.form(a))
        self.assertTrue(created)
        self.assertEqual(first["decision_log"][0]["action"], "create")
        before = self.rows()[0]

        again, created2 = self.svc.create(self.form(b))
        self.assertFalse(created2)
        self.assertEqual(again["demand_id"], first["demand_id"])
        after = self.rows()
        self.assertEqual(len(after), 1)  # S3-p3：同一需求只留 1 条
        self.assert_only_trace_columns_changed(before, after[0])
        # 首条原始归属不动：需求 ID 与去重键仍是首条的（公式不变），Scout、运行、快照、建立信息都是首条的
        self.assertEqual(after[0]["demand_id"], "dem-" + pathb_demand.dedupe_key(
            a["scout_id"], ITEM_KEY, VIDEO_ID, "跨 Scout 夹具", "operational")[:12])
        self.assertEqual(after[0]["scout_id"], a["scout_id"])
        self.assertEqual(after[0]["run_id"], a["run_id"])
        self.assertEqual(after[0]["created_at"], before["created_at"])
        self.assertEqual(after[0]["updated_at"], before["updated_at"])  # 队列排序不变
        self.assertEqual(after[0]["status"], "verify")  # 商业状态不变
        self.assertEqual(again["source"], first["source"])
        self.assertEqual(again["source"]["snapshot_id"], self.wb.get_run(a["run_id"])["summary"]["snapshot_id"])

        trace, = self.traces(again)
        self.assertEqual([e["action"] for e in again["decision_log"]], ["create", DUPLICATE_ACTION])
        self.assertEqual((trace["from"], trace["to"]), ("verify", "verify"))
        self.assertEqual(trace["by"], "operator")
        self.assertIn(DUPLICATE_ACTION, pathb_demand.DECISION_LABELS)  # 详情页能显示动作名
        self.assertEqual(pathb_demand.DECISION_DUPLICATE, DUPLICATE_ACTION)
        # 后续来源可追溯：记的是乙的 Scout、运行与快照标识
        run_b = self.wb.get_run(b["run_id"])
        self.assertEqual(trace["source"], {
            "scout_id": b["scout_id"], "run_id": b["run_id"], "version_id": run_b["version_id"],
            "snapshot_id": run_b["summary"]["snapshot_id"],
            "snapshot_sha256": run_b["summary"]["snapshot_sha256"],
        })
        # 只记标识，不存接口返回的原文（到期清理不经过这条日志）
        self.assertFalse(API_TEXT_KEYS & set(trace))
        self.assertFalse(API_TEXT_KEYS & set(trace["source"]))

    def test_same_batch_retry_is_idempotent(self):
        a, b = self.scout("重试甲"), self.scout("重试乙")
        self.svc.create(self.form(a))
        traced = self.svc.create(self.form(b))[0]
        before = self.rows()
        for _ in range(3):
            again, created = self.svc.create(self.form(b))
            self.assertFalse(created)
            self.assertEqual(again["demand_id"], traced["demand_id"])
        self.assertEqual(self.rows(), before)  # 同一运行只记一次：不新增日志条目，版本号也不再变
        self.assertEqual(len(self.traces(traced)), 1)

    def test_same_scout_resubmit_stays_silent(self):
        a = self.scout("同源甲")
        first, _ = self.svc.create(self.form(a))
        before = self.rows()
        again, created = self.svc.create(self.form(a))
        self.assertFalse(created)
        self.assertEqual(again["demand_id"], first["demand_id"])
        self.assertEqual(self.rows(), before)  # 原有幂等行为不变：不记来源，版本号不变
        self.assertEqual(self.traces(again), [])

    # ------------------------------------------------------------ 不混合不同需求或数据类别

    def test_identity_is_creator_video_and_normalized_title(self):
        a, b = self.scout("判据甲"), self.scout("判据乙")
        first, _ = self.svc.create(self.form(a, title="T  夹具"))
        # 大小写与空白差异是同一规范化需求名称
        same, created = self.svc.create(self.form(b, title=" t 夹具 "))
        self.assertFalse(created)
        self.assertEqual(same["demand_id"], first["demand_id"])
        self.assertEqual(same["title"], "T  夹具")  # 保留首条的名称写法
        # 同博主同视频、不同需求名称：各建一条，不混合
        other, created = self.svc.create(self.form(b, title="T 夹具 v2"))
        self.assertTrue(created)
        self.assertNotEqual(other["demand_id"], first["demand_id"])
        self.assertEqual(self.traces(other), [])
        # 同博主同名称、不同视频：各建一条
        other_video, created = self.svc.create(self.form(b, title="T 夹具", video_id="vid-hit-2"))
        self.assertTrue(created)
        self.assertNotEqual(other_video["demand_id"], first["demand_id"])
        self.assertEqual(len(self.rows()), 3)

    def test_other_creator_is_not_merged(self):
        b = self.scout("异博主乙")
        other_creator = "youtube:UC-OTHER-09"
        self.svc.demands.insert(self.legacy_row(
            {"scout_id": "scout-old", "run_id": b["run_id"]}, title="跨 Scout 夹具",
            demand_id="dem-other0000001", dedupe_key="dk-other-1", created_at="2026-12-01T00:00:00Z",
            item_key=other_creator,
        ))
        demand, created = self.svc.create(self.form(b))
        self.assertTrue(created)  # 同名同视频，但博主不同：不是同一需求
        self.assertEqual(demand["creator_key"], ITEM_KEY)
        self.assertEqual(self.traces(demand), [])
        self.assertEqual(len(self.rows()), 2)

    def test_data_classes_are_never_mixed(self):
        a, b = self.scout("性质甲"), self.scout("性质乙")
        real, _ = self.svc.create(self.form(a))
        sim, created = self.svc.create(self.form(b, simulated="1"))
        self.assertTrue(created)  # 真实与模拟是两条需求，哪怕跨 Scout
        self.assertNotEqual(sim["demand_id"], real["demand_id"])
        self.assertEqual((real["data_class"], sim["data_class"]), ("operational", "simulated"))
        # 各自只在同一数据类别内跨 Scout 去重
        again, created = self.svc.create(self.form(a, simulated="1"))
        self.assertFalse(created)
        self.assertEqual(again["demand_id"], sim["demand_id"])
        self.assertEqual([t["source"]["scout_id"] for t in self.traces(again)], [a["scout_id"]])
        self.assertEqual(self.traces(real), [])
        self.assertEqual(len(self.rows()), 2)

    # ------------------------------------------------------------ 旧编辑、商业状态

    def test_stale_edit_cannot_overwrite_later_source(self):
        a, b = self.scout("页面甲"), self.scout("页面乙")
        first, _ = self.svc.create(self.form(a))
        page_version = first["version"]  # 运营在乙重复命中之前打开的页面
        self.svc.create(self.form(b))
        for action in (
            lambda: self.svc.note(first["demand_id"], "过期页面的备注", expected_version=page_version),
            lambda: self.svc.archive(first["demand_id"], "过期页面的归档", expected_version=page_version),
            lambda: self.svc.reopen(first["demand_id"], "过期页面的恢复", expected_version=page_version),
            lambda: self.svc.edit(first["demand_id"], self.form(a, reason="过期页面的编辑", version=str(page_version))),
        ):
            with self.assertRaises(pathb_demand.DemandStale):
                action()
        current = self.svc.demands.get(first["demand_id"])
        self.assertEqual(len(self.traces(current)), 1)  # 来源条目没有被旧页面的写入冲掉
        self.assertEqual(current["reason"], first["reason"])
        self.assertEqual(current["status"], "verify")
        # 拿到新版本号的写入照常生效，来源条目仍在
        noted = self.svc.note(first["demand_id"], "刷新后的备注", expected_version=current["version"])
        self.assertEqual(noted["reason"], "刷新后的备注")
        self.assertEqual(len(self.traces(noted)), 1)
        self.assertEqual([e["action"] for e in noted["decision_log"]], ["create", DUPLICATE_ACTION, "note"])

    def test_forwarded_demand_is_neither_duplicated_nor_reopened(self):
        a, b = self.scout("转入甲"), self.scout("转入乙")
        follow = self.app.follow_router.follow_store
        first, _ = self.svc.create(self.form(a, simulated="1"))
        self.svc.assess(first["demand_id"], MODEL_FORM)
        forwarded, _ = self.svc.forward(first["demand_id"], owner="ops", question="受众是否愿意付费？")
        before = self.rows()[0]
        stats = follow.overview_metrics(data_class="simulated")["stats"]
        assessments = len(self.app.assess_router.store.list_assessments())

        again, created = self.svc.create(self.form(b, simulated="1"))
        self.assertFalse(created)
        self.assertEqual(again["demand_id"], forwarded["demand_id"])
        after = self.rows()
        self.assertEqual(len(after), 1)
        self.assert_only_trace_columns_changed(before, after[0])
        self.assertEqual(again["status"], "forwarded")
        self.assertEqual(again["task_id"], forwarded["task_id"])
        self.assertEqual(self.task_count(), 1)  # A2：不重复建验证任务
        self.assertEqual(len(self.app.assess_router.store.list_assessments()), assessments)
        self.assertEqual(follow.overview_metrics(data_class="simulated")["stats"], stats)  # A2 / A6：不重复计商机
        trace, = self.traces(again)
        self.assertEqual((trace["from"], trace["to"]), ("forwarded", "forwarded"))

    # ------------------------------------------------------------ 旧库与历史 ID

    def test_legacy_row_keeps_its_id_and_takes_the_later_source(self):
        a, b = self.scout("旧库甲"), self.scout("旧库乙")
        self.svc.demands.insert(self.legacy_row(
            a, title="旧库单条需求", demand_id="dem-legacy000001", dedupe_key="dk-legacy-1",
            created_at="2026-12-01T00:00:00Z",
        ))
        before = self.rows()
        demand, created = self.svc.create(self.form(b, title="旧库单条需求"))
        self.assertFalse(created)
        self.assertEqual(demand["demand_id"], "dem-legacy000001")  # 旧 ID 不改写；查重不依赖键的写法
        after = self.rows()
        self.assertEqual(len(after), 1)
        self.assert_only_trace_columns_changed(before[0], after[0])
        self.assertEqual([e["action"] for e in demand["decision_log"]], [DUPLICATE_ACTION])

    def test_legacy_duplicates_are_reported_with_conflict_ids_and_left_alone(self):
        a, b, c = self.scout("历史甲"), self.scout("历史乙"), self.scout("历史丙")
        title = "旧库重复需求"
        ids = {}
        for source, created_at in ((a, "2026-12-01T00:00:00Z"), (b, "2026-12-02T00:00:00Z")):
            # 旧版本（跨 Scout 不查重）给同一需求写下的两行：键与 ID 按现行公式
            key = pathb_demand.dedupe_key(source["scout_id"], ITEM_KEY, VIDEO_ID, title, "operational")
            ids[source["scout_id"]] = f"dem-{key[:12]}"
            self.svc.demands.insert(self.legacy_row(
                source, title=title, demand_id=ids[source["scout_id"]], dedupe_key=key, created_at=created_at,
            ))
        before = self.rows()
        self.assertEqual(len(before), 2)

        with self.assertRaisesRegex(pathb_demand.DemandError, "2 条历史重复记录") as caught:
            self.svc.create(self.form(c, title=title))
        message = str(caught.exception)
        self.assertIn(ids[a["scout_id"]] + "、" + ids[b["scout_id"]], message)  # 明确报告冲突 ID，按建立先后
        self.assertIn("未重复建立", message)
        self.assertEqual(self.rows(), before)  # 保留原始记录，不新增，也不改写

        # 两条历史记录各自的原有幂等行为不变
        for source in (a, b):
            again, created = self.svc.create(self.form(source, title=title))
            self.assertFalse(created)
            self.assertEqual(again["demand_id"], ids[source["scout_id"]])
        self.assertEqual(self.rows(), before)

    # ------------------------------------------------------------ 并发重放与中断重试

    def _race(self, sources: list[dict], title: str) -> list[tuple[str, bool]]:
        """各线程在同一栅栏后同时提交，返回 (需求 ID, 是否新建)。"""

        barrier = threading.Barrier(len(sources))
        outcomes: list[tuple[str, bool]] = []
        errors: list[Exception] = []

        def attempt(source):
            barrier.wait()
            try:
                demand, created = self.svc.create(self.form(source, title=title))
                outcomes.append((demand["demand_id"], created))
            except Exception as exc:  # noqa: BLE001 - 失败交给主线程断言
                errors.append(exc)

        threads = [threading.Thread(target=attempt, args=(source,)) for source in sources]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        return outcomes

    def test_concurrent_replays_from_two_scouts_leave_one_record(self):
        a, b = self.scout("并发甲"), self.scout("并发乙")
        before = len(self.rows())
        for round_no in range(4):
            with self.subTest(round=round_no):
                title = f"并发跨 Scout 需求 {round_no}"
                outcomes = self._race([a if i % 2 else b for i in range(16)], title)
                self.assertEqual(len(outcomes), 16)
                self.assertEqual(len({demand_id for demand_id, _ in outcomes}), 1)
                self.assertEqual(sum(created for _, created in outcomes), 1)  # 只有一个提交新建
                matching = [r for r in self.rows() if r["title"] == title]
                self.assertEqual(len(matching), 1)
                demand = self.svc.demands.get(matching[0]["demand_id"])
                self.assertEqual(demand["version"], 2)
                self.assertEqual(len(demand["decision_log"]), 2)  # create + 一条来源
                winner, loser = (a, b) if demand["scout_id"] == a["scout_id"] else (b, a)
                self.assertEqual(demand["run_id"], winner["run_id"])
                trace, = self.traces(demand)
                self.assertEqual((trace["source"]["scout_id"], trace["source"]["run_id"]),
                                 (loser["scout_id"], loser["run_id"]))
                # 负方的重复提交重放：不再新增条目
                again, created = self.svc.create(self.form(loser, title=title))
                self.assertFalse(created)
                self.assertEqual(len(self.traces(again)), 1)
                self.assertEqual(again["version"], 2)
        self.assertEqual(len(self.rows()), before + 4)

    def test_concurrent_same_batch_replay_creates_one_record_without_trace(self):
        a = self.scout("并发同源甲")
        outcomes = self._race([a] * 12, "并发同批重放需求")
        self.assertEqual(len({demand_id for demand_id, _ in outcomes}), 1)
        self.assertEqual(sum(created for _, created in outcomes), 1)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["version"], 1)
        demand = self.svc.demands.get(rows[0]["demand_id"])
        self.assertEqual([e["action"] for e in demand["decision_log"]], ["create"])

    def test_concurrent_replay_after_both_scouts_seen_it_changes_nothing(self):
        a, b = self.scout("重放甲"), self.scout("重放乙")
        self.svc.create(self.form(a))
        self.svc.create(self.form(b))
        before = self.rows()
        self.assertEqual(len(before), 1)  # 两个 Scout 都采到过，仍只有首条一条
        self.assertEqual(len(self.traces(self.svc.demands.get(before[0]["demand_id"]))), 1)
        outcomes = self._race([a if i % 2 else b for i in range(12)], "跨 Scout 夹具")
        self.assertFalse(any(created for _, created in outcomes))
        self.assertEqual(self.rows(), before)  # 同批重试幂等：并发重放也不多记、不升版本号

    def test_interrupted_create_leaves_nothing_and_retry_succeeds(self):
        a, b = self.scout("中断甲"), self.scout("中断乙")
        real_conn = self.svc.demands._conn

        @contextlib.contextmanager
        def crash_before_commit():
            with real_conn() as conn:
                yield conn
                raise RuntimeError("合成：写入后、提交前中断")

        # 新建路径：提交前中断，库里不留半成品；重试只建一条
        self.svc.demands._conn = crash_before_commit
        with self.assertRaisesRegex(RuntimeError, "提交前中断"):
            self.svc.create(self.form(a))
        self.svc.demands._conn = real_conn
        self.assertEqual(self.rows(), [])
        first, created = self.svc.create(self.form(a))
        self.assertTrue(created)
        self.assertEqual([e["action"] for e in first["decision_log"]], ["create"])

        # 追加来源路径：提交前中断，首条记录逐列未变；重试只记一条来源
        before = self.rows()
        self.svc.demands._conn = crash_before_commit
        with self.assertRaisesRegex(RuntimeError, "提交前中断"):
            self.svc.create(self.form(b))
        self.svc.demands._conn = real_conn
        self.assertEqual(self.rows(), before)
        again, created = self.svc.create(self.form(b))
        self.assertFalse(created)
        self.assertEqual(len(self.traces(again)), 1)
        self.assertEqual(len(self.rows()), 1)

    # ------------------------------------------------------------ 正常入口

    def test_http_submit_from_other_scout_opens_first_record_with_log_entry(self):
        a, b = self.scout("入口甲"), self.scout("入口乙")
        first, _ = self.svc.create(self.form(a))
        raw = urllib.parse.urlencode(self.form(b)).encode("utf-8")
        status, _, location = self.app.post("/demands", HOST, raw, HEADERS)
        self.assertEqual(status, 303)
        self.assertIn(f"/demands/{first['demand_id']}?", _one(location))
        self.assertIn("相同需求已存在", urllib.parse.unquote(_one(location)))

        status, _, body = self.app.get(f"/demands/{first['demand_id']}", HOST)
        self.assertEqual(status, 200)
        detail = body.decode("utf-8")
        self.assertIn("跨 Scout 重复命中", detail)  # 未改 UI 即可见
        self.assertIn(f"运行 {b['run_id']}", detail)
        self.assertIn(f"/runs/{a['run_id']}", detail)
        self.assertNotIn(f"/runs/{b['run_id']}", detail)  # 页首仍是首条运行；后续来源只在决定日志里


if __name__ == "__main__":
    unittest.main()
