"""G2 TASK · 同一商机重复开任务（商机中心写路径，A2、A5）：平台名大小写不同的发现不能各开一份进行中的任务。

隔离可写工作台 + 合成博主候选（运营输入文件），零外联；样本与预期不对应任何真实博主。
两个运营输入源，博主与候选编号相同：甲把平台名写成 sim-platform，乙写成 Sim-Platform。D8 之后它们是同一条商机；
商机中心的开任务动作取主发现（甲）的范围键，旧工作台的运行条目页按各自发现开任务。

钉住的规则：
- 条目页已按乙的写法开了进行中的任务：经商机中心再开被拒（422），指明已有的进行中任务；整库不变。
- 经商机中心按甲的写法开了任务：条目页按乙的写法再开，得到的是同一任务；任务办结后，两边都按办结规则拒绝。
- 详情的开任务预检与提交同一判定：另一写法已有进行中的任务，详情标 task_in_progress 并指明同一条任务；
  办结后标 task_already_closed。没有任务时详情仍是允许。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from api.opportunities import OpportunityCenter
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_opportunity_platform_spelling import candidate
from pigsy_scout import config as cfg_mod, validation, webfollow

LIST = "/api/v1/admin/opportunities"
NOTE = "模拟数据：G2 TASK 同一商机重复开任务回归用合成博主候选，不对应任何真实博主。"
CREATOR = ("g2-task-cr", "@g2_task_creator")
FIRST, SECOND = "g2-task-01", "g2-task-02"
THIRD, FOURTH = "g2-task-03", "g2-task-04"  # 详情预检的两项用例各用一条，互不依赖执行顺序


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def keys(candidate_id: str) -> tuple[str, str]:
    """同一条商机的线索键：[商机中心用的统一写法, 条目页乙留下的原写法]。"""

    return (validation.scope_key("creator", "sim-platform", CREATOR[1], candidate_id),
            validation.scope_key("creator", "Sim-Platform", CREATOR[1], candidate_id))


class SameOpportunityTaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-task-dedup-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)
        (cls.tmp / "fixtures" / "m2").mkdir(parents=True)
        for name in ("simulated-procurement-base.json", "simulated-creator-base.json"):
            shutil.copyfile(Path(__file__).resolve().parents[2] / "fixtures" / "m2" / name,
                            cls.tmp / "fixtures" / "m2" / name)

        cls.runs = {}
        for source_id, platform, observed in (("in-a", "sim-platform", "2026-11-01T00:00:00Z"),
                                              ("in-b", "Sim-Platform", "2026-11-04T00:00:00Z")):
            path = cls.tmp / f"{source_id}.json"
            path.write_text(json.dumps({
                "data_class": "simulated", "currency": "USD", "note": NOTE,
                "candidates": [candidate(cid, CREATOR, platform) for cid in (FIRST, SECOND, THIRD, FOURTH)]},
                ensure_ascii=False), encoding="utf-8")
            cls.wb.create_source(
                source_id=source_id, name=f"TASK 合成运营输入 {source_id}", connector=cfg_mod.OPERATOR_CONNECTOR,
                access_mode="operator_file", description=NOTE, data_scope="合成博主候选（模拟）",
                auth_subject="合成样本（无真实授权）", allowed_purposes=["creator_scouting"],
                usage_policy="allowed", auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
            cls.runs[source_id] = seed.run_scout(
                cls.wb, name=f"TASK {source_id}", path_type="creator", source_id=source_id,
                observed_at=observed, evaluated_at="2026-11-02T00:00:00Z")
        seed.save_w3_baselines(cls.center, [run["run_id"] for run in cls.runs.values()], coarse_pass=40)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    # ---------------------------------------------------------------- 读写辅助

    @classmethod
    def ref(cls, lead_key: str) -> str:
        return OpportunityCenter.opportunity_id("simulated", lead_key)

    def detail(self, reference: str) -> dict:
        status, body = self.srv.req("GET", f"{LIST}/{reference}")
        self.assertEqual(status, 200, body)
        return body["data"]

    @staticmethod
    def open_body(version: int, key: str) -> dict:
        return {"action": "open_task", "expected_version": version, "idempotency_key": key,
                "operator": "TASK 运营", "question": "合成问题：是否确认规格与数量", "due_at": _ago(days=-30)}

    def open_from_opportunity(self, reference: str, key: str) -> tuple[int, dict]:
        version = self.detail(reference)["version"]
        return self.srv.req("POST", f"{LIST}/{reference}/actions", self.open_body(version, key))

    def open_from_item_page(self, candidate_id: str, **options) -> dict:
        """旧工作台运行条目页的开任务：经乙的发现（原写法）。"""

        return seed.open_task(self.fs, self.runs["in-b"]["run_id"], candidate_id, **options)

    def open_task_action(self, reference: str) -> dict:
        """详情里开任务动作的预检结果。"""

        return next(action for action in self.detail(reference)["actions"] if action["action"] == "open_task")

    def sql(self, query: str, *params):
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute(query, params).fetchall()

    def task_scopes(self, candidate_id: str) -> list[tuple]:
        """该候选名下全部任务的 (编号, 状态, 范围键)；范围键的最后一段是候选编号。"""

        return self.sql("SELECT task_id, status, scope_key FROM validation_tasks WHERE scope_key LIKE ?"
                        " ORDER BY task_id", f'%"{candidate_id}"]')

    def dump_sha256(self) -> str:
        """整库逻辑内容的指纹（全部表的逐行转储）。"""

        conn = sqlite3.connect(str(self.wb.db_path))
        try:
            return hashlib.sha256("\n".join(conn.iterdump()).encode("utf-8")).hexdigest()
        finally:
            conn.close()

    # ---------------------------------------------------------------- 用例

    def test_opening_from_the_opportunity_is_refused_while_the_item_page_task_is_open(self):
        current, original = keys(FIRST)
        existing = self.open_from_item_page(FIRST, opened_at=_ago(days=5), require_new=True)
        before = self.dump_sha256()
        status, body = self.open_from_opportunity(self.ref(current), "task-open-refused")
        self.assertEqual((status, body.get("error", {}).get("code")), (422, "action_not_allowed"),
                         "条目页已按乙的写法开着任务，商机中心不能经甲的写法再开一份")
        self.assertIn(f"已有进行中的验证任务 #{existing['task_id']}", body["error"]["message"])
        self.assertEqual(self.dump_sha256(), before, "被拒的提交不留痕迹")
        self.assertEqual(self.task_scopes(FIRST), [(existing["task_id"], "open", original)])

    def test_the_item_page_gets_the_opportunity_task_and_both_refuse_once_it_is_closed(self):
        current, _ = keys(SECOND)
        reference = self.ref(current)
        status, body = self.open_from_opportunity(reference, "task-open-b")
        self.assertEqual(status, 200, body)
        [(task_id, state, scope_key)] = self.task_scopes(SECOND)
        self.assertEqual((state, scope_key), ("open", current), "商机中心按主发现（甲）的写法开任务")

        with self.assertRaises(LookupError) as caught:
            self.open_from_item_page(SECOND, opened_at=_ago(days=4), require_new=True)
        self.assertIn("已有进行中的任务", str(caught.exception))
        self.assertEqual(self.task_scopes(SECOND), [(task_id, "open", current)], "条目页没有另开一份")

        seed.record_event(self.fs, self.fs.get_task(task_id), "withdraw", reason="合成淘汰")
        status, body = self.open_from_opportunity(reference, "task-open-b-closed")
        self.assertEqual((status, body.get("error", {}).get("code")), (422, "action_not_allowed"), body)
        self.assertIn(f"已有办结任务 #{task_id}", body["error"]["message"])
        with self.assertRaises(webfollow.FollowError) as caught:
            self.open_from_item_page(SECOND, opened_at=_ago(days=3))
        self.assertIn(f"已有办结任务 #{task_id}", str(caught.exception))
        self.assertEqual(self.task_scopes(SECOND), [(task_id, "closed", current)])

    # ---------------------------------------------------------------- 详情预检与提交同一判定

    def test_detail_precheck_refuses_what_the_submit_refuses_while_the_item_page_task_is_open(self):
        current, _ = keys(THIRD)
        reference = self.ref(current)
        self.assertIs(self.open_task_action(reference)["allowed"], True, "还没有任务：详情说可以开")
        existing = self.open_from_item_page(THIRD, opened_at=_ago(days=5), require_new=True)
        action = self.open_task_action(reference)
        self.assertEqual((action["allowed"], action["reason_code"]), (False, "task_in_progress"),
                         "另一写法已有进行中的任务：详情不能再说可以开")
        self.assertEqual(action["reason"], f"已有进行中的验证任务 #{existing['task_id']}")
        status, body = self.open_from_opportunity(reference, "precheck-open")
        self.assertEqual((status, body["error"]["code"], body["error"]["message"]),
                         (422, "action_not_allowed", f"已有进行中的验证任务 #{existing['task_id']}"),
                         "详情标出的与提交拒绝的是同一条任务")

    def test_detail_precheck_refuses_what_the_submit_refuses_once_the_task_is_closed(self):
        current, _ = keys(FOURTH)
        reference = self.ref(current)
        existing = self.open_from_item_page(FOURTH, opened_at=_ago(days=5), require_new=True)
        seed.record_event(self.fs, self.fs.get_task(existing["task_id"]), "withdraw", reason="合成淘汰")
        action = self.open_task_action(reference)
        self.assertEqual((action["allowed"], action["reason_code"]), (False, "task_already_closed"),
                         "另一写法已有办结的任务：详情按办结规则标出")
        self.assertEqual(action["reason"], f"该商机已有办结的验证任务 #{existing['task_id']}")
        status, body = self.open_from_opportunity(reference, "precheck-closed")
        self.assertEqual((status, body["error"]["code"]), (422, "action_not_allowed"), body)
        self.assertIn(f"已有办结任务 #{existing['task_id']}", body["error"]["message"])


if __name__ == "__main__":
    unittest.main()
