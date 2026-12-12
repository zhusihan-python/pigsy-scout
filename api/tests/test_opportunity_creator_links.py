"""G2 D2 · 合成视频与运营输入，仅在隔离库运行。"""
import json
import unittest

from api.opportunities import OpportunityCenter
from api.tests import replay_seed
from api.tests.test_opportunity_platform_spelling import candidate
from pigsy_scout import config, pathb_demand, validation, webfollow
from tests import test_pathb_demand


class CreatorLinksTest(unittest.TestCase):
    def setUp(self):
        self.base = test_pathb_demand.PathBDemandTests()
        self.base.setUp()
        self.addCleanup(self.base.tearDown)
        self.svc = self.base.svc
        self.wb = self.base.wb
        self.wb.extra_roots = (*self.wb.extra_roots, self.base.tmp)
        self.center = OpportunityCenter(self.wb)
        self.video = "vid-hit-1"
        self.dc = "simulated"

    def demand(self, title="T 夹具"):
        return self.svc.create(self.base.form(title=title, simulated="1"))[0]

    def forward(self, d):
        self.svc.assess(d["demand_id"], self.base.model_form())
        return self.svc.forward(d["demand_id"], owner="ops", question="是否付费")

    def operator(self, channel="UC-HIT-01", platform="YouTube"):
        path = self.base.tmp / "input.json"
        path.write_text(json.dumps({
            "data_class": self.dc, "currency": "USD", "note": "模拟数据：G2 合成候选",
            "candidates": [candidate(self.video, (channel, "@different"), platform)]}), encoding="utf-8")
        self.wb.create_source(
            source_id="g2-op", name="G2 运营", connector=config.OPERATOR_CONNECTOR,
            access_mode="operator_file", description="合成样例", data_scope="合成博主",
            auth_subject="合成授权", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note="模拟", rate_limit_per_hour=120, endpoint_or_path=str(path))
        run = replay_seed.run_scout(self.wb, name="运营", path_type="creator", source_id="g2-op",
                                    observed_at="2026-11-01T00:00:00Z", evaluated_at="2026-11-02T00:00:00Z")
        replay_seed.save_w3_baselines(self.center, [run["run_id"]], coarse_pass=1)
        return run["run_id"]

    def snapshot(self):
        return self.center._snapshot(webfollow.utc_now())

    def test_existing_operator_task_and_notes_keep_their_original_keys(self):
        run_id = self.operator()
        task = replay_seed.open_task(self.center.fs, run_id, self.video)
        old = self.center.opportunity_id(self.dc, task["scope_key"])
        normalized = self.center.opportunity_id(self.dc, self.snapshot().rows[0]["lead_key"])
        self.assertNotEqual(old, normalized)
        notes = {old: [{"recorded_at": webfollow.utc_now(), "entity_id": old}]}
        self.center.notes_view = lambda ref: notes.get(ref, [])
        d, created = self.forward(self.demand())
        self.assertFalse(created)
        self.assertEqual(d["task_id"], task["task_id"])
        self.assertEqual(self.center.fs.get_task(task["task_id"])["scope_key"], task["scope_key"])
        snap = self.snapshot()
        row, = snap.rows
        self.assertEqual(row["primary_run_id"], run_id)
        self.assertEqual(row["discovery_count"], 2)
        self.assertEqual(len(row["sources"]), 2)
        self.assertEqual(row["task_ids"], [task["task_id"]])
        with self.center._connect() as conn:
            self.assertEqual(self.center._bound_now(conn, row, snap), row["task_ids"])
        for ref in (old, normalized):
            detail = self.center.detail(ref)
            self.assertEqual(detail["id"], snap.aliases[ref])
            self.assertEqual(detail["notes"][0]["entity_id"], old)
            self.assertEqual(detail["evidence_count"], len(detail["evidence"]["items"]))
            self.assertEqual(detail["evidence_count"], 1)
        self.assertFalse(row["effective"])
        second = self.demand("同一视频的第二条需求")
        self.assertEqual(len(self.snapshot().rows), 1)
        other, fresh = self.forward(second)
        self.assertTrue(fresh)
        self.assertNotEqual(task["task_id"], other["task_id"])
        rows = self.snapshot().rows
        self.assertEqual(len(rows), 2)
        self.assertCountEqual([r["task_ids"] for r in rows], [[task["task_id"]], [other["task_id"]]])
        self.assertEqual(self.center.detail(old)["notes"][0]["entity_id"], old)

    def test_forwarded_first_then_second_pending_demand_breaks_video_match(self):
        d, _ = self.forward(self.demand())
        run_id = self.operator()
        task = replay_seed.open_task(self.center.fs, run_id, self.video)
        self.assertEqual(task["task_id"], d["task_id"])
        self.assertEqual(len(self.snapshot().rows), 1)
        self.demand("独立的另一条需求")
        self.assertEqual(len(self.snapshot().rows), 2)
        self.assertEqual(self.snapshot().aliases.get(self.center.opportunity_id(
            self.dc, validation.scope_key("creator", "youtube", "@different", self.video))), None)

    def test_closed_operator_task_cannot_be_reopened_by_forward(self):
        run_id = self.operator()
        task = replay_seed.open_task(self.center.fs, run_id, self.video)
        now = webfollow.utc_now()
        with self.center._connect() as conn:
            validation.record_event(conn, task_id=task["task_id"], recorded_at=now, event={
                "type": "withdraw", "data_class": self.dc, "at": now, "event_id": "withdraw-1",
                "reason": "运营淘汰",
            })
        d = self.demand()
        with self.assertRaisesRegex(pathb_demand.DemandError, f'已有办结任务 #{task["task_id"]}'):
            self.forward(d)
        self.assertIsNone(self.svc.demands.get(d["demand_id"])["task_id"])
        self.assertEqual(self.base.task_count(), 1)

    def test_revoked_youtube_task_is_not_exposed_to_operator(self):
        self.forward(self.demand())
        run_id = self.operator()
        self.wb.update_source("youtube-public-api", usage_policy="forbidden")
        row, = self.snapshot().rows
        self.assertEqual(row["task_ids"], [])
        detail = self.center.detail(self.center.opportunity_id(self.dc, row["lead_key"]))
        action = next(a for a in detail["actions"] if a["action"] == "open_task")
        self.assertFalse(action["allowed"])
        self.assertNotIn("#", action["reason"])
        with self.assertRaisesRegex(webfollow.FollowError, "授权") as cm:
            replay_seed.open_task(self.center.fs, run_id, self.video)
        self.assertNotIn("#", str(cm.exception))
        self.assertEqual(self.base.task_count(), 1)

    def test_revoked_operator_task_is_not_exposed_to_youtube(self):
        run_id = self.operator()
        replay_seed.open_task(self.center.fs, run_id, self.video)
        self.wb.update_source("g2-op", usage_policy="forbidden")
        with self.assertRaisesRegex(webfollow.FollowError, "授权"):
            replay_seed.open_task(self.center.fs, run_id, self.video)
        d = self.demand()
        with self.assertRaisesRegex(pathb_demand.DemandError, "授权") as cm:
            self.forward(d)
        self.assertNotIn("#", str(cm.exception))
        self.assertIsNone(self.svc.demands.get(d["demand_id"])["task_id"])
        self.assertEqual(self.base.task_count(), 1)

    def test_channel_mismatch(self):
        self.forward(self.demand())
        self.operator(channel="UC-OTHER")
        self.assertEqual(len(self.snapshot().rows), 2)

    def test_platform_mismatch(self):
        self.forward(self.demand())
        self.operator(platform="tiktok")
        self.assertEqual(len(self.snapshot().rows), 2)

    def test_class_mismatch(self):
        self.forward(self.demand())
        self.operator()
        with self.center._connect() as conn:
            conn.execute("UPDATE pathb_demands SET data_class='operational'")
        self.assertEqual(sorted(r["data_class"] for r in self.snapshot().rows), ["operational", "simulated"])
