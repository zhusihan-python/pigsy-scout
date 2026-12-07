"""路径 B · P1 任务 2「跨视频需求聚合」离线测试（全部使用合成候选，不含真实评论）。"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import pathb_aggregate as agg, pathb_analysis, web, webstore
from tests.test_pathb_comments import _setup_workbench
from tests.test_webviews import assert_balanced_html

SOURCE_ID = "src-yt-test"
ITEM = "yt:UCcreator123456"
NOW = "2026-12-06T12:00:00Z"


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.wb, _key, self.run1, self.item, _vid = _setup_workbench(self.tmp)
        self.svc = agg.PathBAggregateService(self.wb)
        self._add_run("run-yt-002")
        self._lexicon({"夹具": ["jig"]}, {"收纳": ["storage"]})

    def tearDown(self):
        self._td.cleanup()

    def _add_run(self, run_id):
        db = self.wb.db_path
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
            row = dict(zip(cols, tuple(conn.execute("SELECT * FROM runs WHERE run_id = ?", (self.run1,)).fetchone())))
            row.update(run_id=run_id, created_at="2026-12-04T10:00:00Z")
            keys = [c for c in cols if c != "rowid"]
            conn.execute(
                f"INSERT INTO runs ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
                tuple(row[k] for k in keys),
            )

    def _add(self, video, comment, text, *, run=None, author="Bob", cid="", data_class="operational",
             decision="review", expires="2099-01-01T00:00:00Z", status="candidate"):
        run = run or self.run1
        aid = "ana-" + hashlib.sha256(f"{run}|{video}|{comment}".encode()).hexdigest()[:40]
        signal = {"published_at": "2026-11-20T10:00:00Z", "comment_url": f"https://y.example/c/{comment}",
                  "video_url": f"https://y.example/watch?v={video}"}
        db = self.wb.db_path
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO pathb_analyses (analysis_id, source_kind, video_id, comment_id, run_id, item_key, "
                "evidence_url, video_url, author_display, text, signal_json, intent_json, screen_json, supplements_json, "
                "decision, status, data_class, expires_at, analyzed_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '{}', '[]', ?, ?, ?, ?, ?, ?)",
                (aid, pathb_analysis.KIND_YOUTUBE, video, comment, run, ITEM, signal["comment_url"], signal["video_url"],
                 author, text, json.dumps(signal), decision, status, data_class, expires, "2026-12-03T10:00:00Z",
                 "2026-12-03T10:00:00Z"),
            )
            conn.execute(
                "INSERT OR REPLACE INTO pathb_comment_items (run_id, item_key, video_id, comment_id, author_display, "
                "author_channel_id, text_original, fetched_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run, ITEM, video, comment, author, cid, text, "2026-12-03T10:00:00Z", expires),
            )
        return aid

    def _lexicon(self, product, use):
        self.svc.store.save_lexicon("scout-b1", product, use, by="test", at=NOW)

    def _group_by(self, view, product, use):
        return next(g for g in view["groups"] if (g["product"], g["use"]) == (product, use))

    def _group(self, view, product):
        return next((g for g in view["groups"] if g["product"] == product), None)

    def test_same_person_across_videos_counts_once_and_two_people_aggregate(self):
        self._add("v1", "c1", "Would buy a storage jig for my bench", cid="UC-A")
        self._add("v2", "c2", "I need this jig, take my money", cid="UC-A")
        self._add("v3", "c3", "storage jig please, 3 of these", cid="UC-B")
        self._add("v4", "c4", "jig storage idea is great", cid="UC-C")
        view = self.svc.aggregate("scout-b1", now=NOW)
        # 四条都落在「夹具」产品下；其中三条同时写明收纳用途，归为同一组
        self.assertEqual(sorted(g["use"] for g in view["groups"]), ["收纳", "未识别"])
        g = self._group_by(view, "夹具", "收纳")
        self.assertEqual((g["expressers"], g["evidence_count"], g["video_count"]), (3, 3, 3))
        self.assertEqual(view["totals"]["expressers"], 3)
        self.assertEqual(g["members"][0]["evidence_url"], "https://y.example/c/c1")

    def test_rerun_and_same_video_in_other_run_does_not_inflate(self):
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        self._add("v1", "c1", "storage jig please", cid="UC-A", run="run-yt-002")
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        view = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(view["totals"]["evidence"], 1)
        self.assertEqual(view["totals"]["expressers"], 1)
        self.assertEqual(view["duplicate_count"] if "duplicate_count" in view else len(view["duplicates"]), 1)
        self.assertEqual(sorted(view["groups"][0]["members"][0]["run_ids"]), ["run-yt-001", "run-yt-002"])
        again = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(again["totals"], view["totals"])

    def test_identity_name_only_and_unknown_are_listed_separately(self):
        self._add("v1", "c1", "storage jig please", cid="UC-A")
        self._add("v2", "c2", "storage jig please", author="DIY Dan")
        self._add("v3", "c3", "storage jig please", author="匿名用户")
        view = self.svc.aggregate("scout-b1", now=NOW)
        t = view["totals"]
        self.assertEqual((t["expressers"], t["name_only"], t["unknown_identity"]), (1, 1, 1))
        self.assertEqual(view["groups"][0]["name_only"], ["DIY Dan"])
        self.assertEqual(self.svc.store.author_channel_id("v2", "c2"), "")

    def test_spec_conflict_kept_apart(self):
        self._add("v1", "c1", "storage jig, 3 of these", cid="UC-A")
        self._add("v2", "c2", "storage jig, 1 of these", cid="UC-B")
        self._add("v3", "c3", "storage jig would help", cid="UC-C")
        g = self._group(self.svc.aggregate("scout-b1", now=NOW), "夹具")
        self.assertTrue(g["spec_conflict"])
        self.assertEqual([s["spec"] for s in g["spec_subgroups"]], ["qty 1", "qty 3", "规格未提及"])
        self.assertEqual([s["evidence_count"] for s in g["spec_subgroups"]], [1, 1, 1])
        self.assertEqual(g["expressers"], 3)
        self.assertEqual(agg.extract_specs("need 1/2 inch and 12mm"), ["1/2 inch", "12 mm"])

    def test_unmatched_text_stays_unlabeled(self):
        self._add("v1", "c1", "nice video", cid="UC-A")
        view = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual((view["groups"][0]["product"], view["groups"][0]["use"]), (agg.UNLABELED, agg.UNLABELED))

    def test_data_class_and_decision_are_isolated(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v2", "c2", "storage jig", data_class="simulated")
        self._add("v3", "c3", "storage jig", decision="exclude")
        live = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(live["totals"]["evidence"], 1)
        self.assertEqual(live["excluded"]["by_decision"], 1)
        self.assertEqual(live["excluded"]["other_data_class"], 1)
        sim = self.svc.aggregate("scout-b1", data_class="simulated", now=NOW)
        self.assertEqual(sim["totals"]["evidence"], 1)
        self.assertEqual(sim["data_class"], "simulated")
        excluded = self.svc.aggregate("scout-b1", decision="exclude", now=NOW)
        self.assertEqual(excluded["totals"]["evidence"], 1)

    def test_revoked_authorization_and_expiry_recompute(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v2", "c2", "storage jig", cid="UC-B", expires="2026-12-05T00:00:00Z")
        view = self.svc.aggregate("scout-b1", now="2026-12-06T12:00:00Z")
        self.assertEqual(view["totals"]["evidence"], 1)
        self.assertEqual(sum(view["excluded"]["access"].values()), 1)
        self.wb.update_source(SOURCE_ID, usage_policy="forbidden")
        blocked = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(blocked["totals"]["evidence"], 0)
        self.assertEqual(blocked["groups"], [])
        self.assertTrue(any("授权" in k for k in blocked["excluded"]["access"]))
        self.wb.update_source(SOURCE_ID, usage_policy="allowed")
        self.assertEqual(self.svc.aggregate("scout-b1", now=NOW)["totals"]["evidence"], 1)

    def test_replay_only_hides_operational(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self.wb.replay_only = True
        view = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(view["totals"]["evidence"], 0)
        self.assertIn(agg.REPLAY_REASON, view["excluded"]["access"])

    def test_aggregation_leaves_demands_untouched(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn:
            before = conn.execute("SELECT * FROM pathb_demands ORDER BY demand_id").fetchall()
        view = self.svc.aggregate("scout-b1", now=NOW)
        self.svc.split("scout-b1", view["groups"][0]["members"][0]["evidence_key"], group_label="手动组", reason="归错", by="op")
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn:
            after = conn.execute("SELECT * FROM pathb_demands ORDER BY demand_id").fetchall()
            analyses = conn.execute("SELECT COUNT(*) FROM pathb_analyses").fetchone()[0]
        self.assertEqual(before, after)
        self.assertEqual(len(after), 2)
        self.assertEqual(analyses, 1)
        self.assertTrue(view["funnel_untouched"])

    def test_split_and_restore_with_audit(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v2", "c2", "storage jig for shelves", cid="UC-B")
        view = self.svc.aggregate("scout-b1", now=NOW)
        key = view["groups"][0]["members"][0]["evidence_key"]
        for bad in ({"group_label": "", "reason": "r", "by": "op"}, {"group_label": "x", "reason": "", "by": "op"},
                    {"group_label": "x", "reason": "r", "by": ""}):
            with self.subTest(bad=bad), self.assertRaises(agg.AggregateError):
                self.svc.split("scout-b1", key, **bad)
        with self.assertRaises(agg.AggregateError):
            self.svc.split("scout-b1", "0" * 24, group_label="x", reason="r", by="op")
        moved = self.svc.split("scout-b1", key, group_label="置物架", reason="说的是架子不是夹具", by="op", now=NOW)
        self.assertEqual(sorted(g["product"] for g in moved["groups"]), ["夹具", "置物架"])
        self.assertEqual(moved["override_applied"], 1)
        member = self._group(moved, "置物架")["members"][0]
        self.assertEqual(member["override"]["auto_label"], "夹具")
        self.assertEqual(member["override"]["reason"], "说的是架子不是夹具")
        self.assertEqual(member["override"]["by"], "op")
        # 重跑/重复读取不会放大或丢失人工结论
        self.assertEqual(self._group(self.svc.aggregate("scout-b1", now=NOW), "置物架")["evidence_count"], 1)
        restored = self.svc.restore("scout-b1", key, now=NOW)
        self.assertEqual([g["product"] for g in restored["groups"]], ["夹具"])
        self.assertEqual(restored["totals"]["evidence"], 2)
        self.assertEqual(restored["override_count"], 0)

    def test_split_and_restore_work_for_non_default_decision_views(self):
        # 回归：可见性曾只按默认视图「优先复核」判断，「待补证」「排除」视图里的证据在页面上无法拆分、撤销
        self._add("v1", "c1", "storage jig", cid="UC-A", decision="hold")
        self._add("v2", "c2", "storage jig for shelves", cid="UC-B", decision="exclude")
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8931"
        headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
        for decision, video, comment, label in (("hold", "v1", "c1", "置物架"), ("exclude", "v2", "c2", "架子")):
            with self.subTest(decision=decision):
                html = app.get(f"/pathb/aggregate?scout_id=scout-b1&decision={decision}", host)[2].decode("utf-8")
                key = agg.evidence_key(video, comment)
                form = html[html.index(f'name="evidence_key" value="{key}"'):]
                back = re.search(r'name="back" value="([^"]+)"', form).group(1).replace("&amp;", "&")
                self.assertIn(f"decision={decision}", back)  # 操作后回到当前结论视图
                payload = {"scout_id": "scout-b1", "data_class": "operational", "evidence_key": key, "back": back,
                           "group_label": label, "reason": "归错组", "by": "op"}
                status, _, loc = app.post("/pathb/aggregate/split", host, urllib.parse.urlencode(payload).encode(), headers)
                self.assertEqual((status, "msg=" in loc.decode()), (303, True))
                html = app.get(back, host)[2].decode("utf-8")
                self.assertIn("人工改组", html)
                self.assertIn("归错组", html)
                payload.pop("group_label"); payload.pop("reason")
                status, _, loc = app.post("/pathb/aggregate/restore", host, urllib.parse.urlencode(payload).encode(), headers)
                self.assertEqual((status, "msg=" in loc.decode()), (303, True))
                self.assertNotIn("人工改组", app.get(back, host)[2].decode("utf-8"))
        self.assertEqual(self.svc.store.get_lexicon("scout-b1") and 1, 1)

    def test_lexicon_version_and_validation(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        first = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(first["lexicon_version"], 1)
        saved = self.svc.save_lexicon("scout-b1", "夹具: jig, 夹具\n台锯: saw", "收纳: storage", by="op", now=NOW)
        self.assertEqual(saved["version"], 2)
        self.assertEqual(self.svc.aggregate("scout-b1", now=NOW)["lexicon_version"], 2)
        for text in ("没有冒号的行", ""):
            with self.subTest(text=text), self.assertRaises(agg.AggregateError):
                self.svc.save_lexicon("scout-b1", text, "", by="op")
        self.assertEqual(agg.parse_lexicon_text("A: x, X\nA: y"), {"A": ["x", "y"]})
        with self.assertRaises(agg.AggregateError):
            self.svc.aggregate("scout-b1", decision="bogus", now=NOW)
        with self.assertRaises(agg.AggregateError):
            self.svc.aggregate("scout-missing", now=NOW)

    def test_web_page_split_lexicon_and_entry_points(self):
        self._add("v1", "c1", "storage jig, 3 of these", cid="UC-A")
        self._add("v2", "c2", "storage jig, 5 of these", cid="UC-B")
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8931"
        headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}

        def post(path, data):
            return app.post(path, host, urllib.parse.urlencode(data).encode("utf-8"), headers)

        status, _, body = app.get("/pathb/aggregate?scout_id=scout-b1", host)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        assert_balanced_html(self, html)
        self.assertIn('id="aggregate-totals"', html)
        self.assertIn("独立表达者 <strong>2</strong> 人", html)
        self.assertIn("规格冲突", html)
        self.assertIn('href="/pathb/aggregate"', html)
        self.assertIn("https://y.example/c/c1", html)
        key = agg.evidence_key("v1", "c1")
        back = "/pathb/aggregate?scout_id=scout-b1"
        status, _, loc = post("/pathb/aggregate/split", {
            "scout_id": "scout-b1", "data_class": "operational", "evidence_key": key, "back": back,
            "group_label": "批量装", "reason": "数量明显不同", "by": "op",
        })
        self.assertEqual(status, 303)
        self.assertIn("msg=", loc.decode())
        html = app.get(back, host)[2].decode("utf-8")
        self.assertIn("<h3 style=\"margin-top:0\">批量装", html)
        self.assertIn("数量明显不同", html)
        assert_balanced_html(self, html)
        status, _, loc = post("/pathb/aggregate/split", {
            "scout_id": "scout-b1", "evidence_key": key, "back": back, "group_label": "x", "reason": "", "by": "op",
        })
        self.assertIn("err=", loc.decode())
        status, _, _ = post("/pathb/aggregate/restore", {"scout_id": "scout-b1", "evidence_key": key, "back": back})
        self.assertEqual(status, 303)
        status, _, loc = post("/pathb/aggregate/lexicon", {
            "scout_id": "scout-b1", "back": back, "product_text": "夹具: jig", "use_text": "收纳: storage", "by": "op",
        })
        self.assertIn("v2", loc.decode())
        status, _, body = app.get("/pathb/aggregate?scout_id=scout-b1&data_class=simulated", host)
        self.assertIn("模拟数据", body.decode("utf-8"))
        run_html = app.get(f"/runs/{self.run1}", host)[2].decode("utf-8")
        self.assertIn('href="/pathb/aggregate?scout_id=scout-b1"', run_html)


    def _add_second_scout(self):
        """同一库里再建一个 Scout 和它的运行：同一评论可以同时出现在两个 Scout 下。"""

        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO scouts (scout_id, name, path_type, status, active_version_id, latest_version_id, "
                "created_at, updated_at) VALUES ('scout-b2', 'Scout B2', 'creator', 'active', 'v1', 'v1', ?, ?)",
                (NOW, NOW),
            )
            conn.execute(
                "INSERT INTO scout_versions (version_id, scout_id, version_num, version_tag, parent_version_id, "
                "change_note, config_json, created_at) VALUES ('v2', 'scout-b2', 1, 'v2', NULL, 'init', '{}', ?)",
                (NOW,),
            )
            cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (self.run1,)).fetchone()
            row = dict(zip(cols, tuple(row)))
            row.update(run_id="run-b2-001", scout_id="scout-b2", version_id="v2", version_tag="v2")
            keys = [c for c in cols if c != "rowid"]
            conn.execute(
                f"INSERT INTO runs ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
                tuple(row[k] for k in keys),
            )
        self.svc.store.save_lexicon("scout-b2", {"夹具": ["jig"]}, {"收纳": ["storage"]}, by="test", at=NOW)

    def test_overrides_are_isolated_by_scout_data_class_and_evidence(self):
        self._add_second_scout()
        long_text = "storage jig " + "please make this " * 8
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v1", "c1", "storage jig", cid="UC-A", run="run-b2-001")
        self._add("v9", "c9", long_text, cid="UC-Z", data_class="simulated")
        key = agg.evidence_key("v1", "c1")
        self.svc.split("scout-b1", key, group_label="甲组", reason="r", by="op", now=NOW)
        b2 = self.svc.aggregate("scout-b2", now=NOW)
        self.assertEqual([g["product"] for g in b2["groups"]], ["夹具"])
        self.svc.split("scout-b2", key, group_label="乙组", reason="r", by="op", now=NOW)
        self.assertEqual([g["product"] for g in self.svc.aggregate("scout-b1", now=NOW)["groups"]], ["甲组"])
        with contextlib.closing(self.svc.store._connect()) as conn:  # 用完即关，不留到解释器退出
            rows = conn.execute(
                "SELECT scout_id, data_class, group_label FROM pathb_demand_group_overrides ORDER BY scout_id"
            ).fetchall()
        self.assertEqual([tuple(r) for r in rows], [("scout-b1", "operational", "甲组"), ("scout-b2", "operational", "乙组")])
        # 恢复只删本 Scout、本数据类别的记录
        self.svc.restore("scout-b1", key, now=NOW)
        self.assertEqual([g["product"] for g in self.svc.aggregate("scout-b2", now=NOW)["groups"]], ["乙组"])
        self.assertEqual([g["product"] for g in self.svc.aggregate("scout-b1", now=NOW)["groups"]], ["夹具"])
        # 数据类别隔离：模拟证据的改组不影响真实视图，反之亦然
        sim_key = agg.evidence_key("v9", "c9")
        with self.assertRaises(agg.AggregateError):
            self.svc.split("scout-b1", sim_key, group_label="x", reason="r", by="op", now=NOW)
        self.svc.split("scout-b1", sim_key, group_label="模拟组", reason="r", by="op", data_class="simulated", now=NOW)
        self.assertEqual(self.svc.aggregate("scout-b1", now=NOW)["override_count"], 0)
        self.assertEqual(self.svc.aggregate("scout-b1", data_class="simulated", now=NOW)["override_count"], 1)
        with self.assertRaises(agg.AggregateError):
            self.svc.restore("scout-b1", sim_key, now=NOW)
        self.svc.restore("scout-b1", sim_key, data_class="simulated", now=NOW)
        with self.assertRaises(agg.AggregateError):
            self.svc.restore("scout-b1", "0" * 24, now=NOW)
        with self.assertRaises(agg.AggregateError):
            self.svc.split("scout-b1", key, group_label="x", reason="r", by="op", data_class="bogus", now=NOW)

    def test_replay_mode_cannot_split_or_restore_operational(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        key = agg.evidence_key("v1", "c1")
        self.svc.split("scout-b1", key, group_label="甲组", reason="r", by="op", now=NOW)
        self.wb.replay_only = True
        for call in (lambda: self.svc.split("scout-b1", key, group_label="乙组", reason="r", by="op", now=NOW),
                     lambda: self.svc.restore("scout-b1", key, now=NOW)):
            with self.assertRaises(agg.AggregateError):
                call()
        self.wb.replay_only = False
        self.assertEqual([g["product"] for g in self.svc.aggregate("scout-b1", now=NOW)["groups"]], ["甲组"])
        # 沿用 P0 口径：纯回放模式下任何数据类别的评论候选都不展示，因此也都不能改组
        self._add("v9", "c9", "storage jig", cid="UC-Z", data_class="simulated")
        self.wb.replay_only = True
        with self.assertRaises(agg.AggregateError):
            self.svc.split("scout-b1", agg.evidence_key("v9", "c9"), group_label="模拟组", reason="r", by="op",
                           data_class="simulated", now=NOW)
        self.assertEqual(self.svc.aggregate("scout-b1", data_class="simulated", now=NOW)["override_count"], 0)

    def test_copied_long_text_from_different_accounts_counts_once(self):
        copied = "I would buy a storage jig like this " + "for my small workshop bench " * 3
        self._add("v1", "c1", copied, cid="UC-A")
        self._add("v2", "c2", copied.upper(), cid="UC-B")          # 另一账号、另一视频、同样长文
        self._add("v3", "c3", "Great video! " + copied, cid="UC-C")  # 长文被整段嵌入
        self._add("v4", "c4", "storage jig please", cid="UC-D")    # 短句相同不算转载
        view = self.svc.aggregate("scout-b1", now=NOW)
        g = self._group_by(view, "夹具", "收纳")
        self.assertEqual(g["evidence_count"], 4)
        self.assertEqual(g["expressers"], 2)
        self.assertEqual(g["copies"], 2)
        self.assertEqual(view["totals"]["copies"], 2)
        copies = [m for m in g["members"] if m["is_copy"]]
        self.assertEqual(sorted(m["video_id"] for m in copies), ["v2", "v3"])
        self.assertTrue(all(m["copy_of"] == agg.evidence_key("v1", "c1") for m in copies))
        self.assertNotIn("text", g["members"][0])

    def test_archived_candidates_are_excluded(self):
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v2", "c2", "storage jig", cid="UC-B", status="archived_cited")
        self._add("v3", "c3", "storage jig", cid="UC-C", status="linked")
        view = self.svc.aggregate("scout-b1", now=NOW)
        self.assertEqual(view["totals"]["evidence"], 2)
        self.assertEqual(view["excluded"]["archived"], 1)
        key = agg.evidence_key("v2", "c2")
        with self.assertRaises(agg.AggregateError):
            self.svc.split("scout-b1", key, group_label="x", reason="r", by="op", now=NOW)

    def test_web_split_passes_data_class_and_scoped_restore(self):
        self._add_second_scout()
        self._add("v1", "c1", "storage jig", cid="UC-A")
        self._add("v1", "c1", "storage jig", cid="UC-A", run="run-b2-001")
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8932"
        headers = {"Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded"}
        key = agg.evidence_key("v1", "c1")

        def post(path, scout, data_class, **extra):
            return app.post(path, host, urllib.parse.urlencode(
                {"scout_id": scout, "data_class": data_class, "evidence_key": key, **extra}).encode(), headers)

        self.assertEqual(post("/pathb/aggregate/split", "scout-b1", "operational", group_label="甲", reason="r", by="op")[0], 303)
        self.assertEqual(post("/pathb/aggregate/split", "scout-b2", "operational", group_label="乙", reason="r", by="op")[0], 303)
        self.assertEqual(post("/pathb/aggregate/restore", "scout-b2", "simulated")[0], 303)
        html = app.get("/pathb/aggregate?scout_id=scout-b2", host)[2].decode()
        self.assertIn("乙", html)
        app2_html = app.get("/pathb/aggregate?scout_id=scout-b1", host)[2].decode()
        self.assertIn("甲", app2_html)
        assert_balanced_html(self, html)
        self.wb.replay_only = True
        status, _, loc = post("/pathb/aggregate/split", "scout-b1", "operational", group_label="丙", reason="r", by="op")
        self.assertEqual(status, 303)
        self.assertIn("err=", loc.decode())


if __name__ == "__main__":
    unittest.main()

class IntentReadingTests(unittest.TestCase):
    """意图判读、需求对象选择与视频上下文（全部为合成的类比样例，不含真实评论原文）。"""

    NOW = "2026-12-07T12:00:00Z"
    VID = "vidINT000001"
    TITLE = "Building a Dado Jig for the Router"

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.wb, _key, self.run1, self.item, _vid = _setup_workbench(self.tmp)
        self.svc = agg.PathBAggregateService(self.wb)
        self._lexicon = AggregateTests._lexicon.__get__(self)
        self._lexicon(
            {"细条夹具": ["thin strip jig"], "数据槽夹具": ["dado jig"], "木工夹具": ["jig", "fixture"], "台锯": ["table saw"]},
            {"开槽": ["dado"], "直切": ["straight"]},
        )

    def tearDown(self):
        self._td.cleanup()

    def _add(self, comment, text, *, video=VID, published="2026-11-20T10:00:00Z", cid="UCfan9"):
        aid = "ana-" + hashlib.sha256(f"intent|{video}|{comment}".encode()).hexdigest()[:40]
        signal = {"published_at": published, "comment_url": f"https://y.example/c/{comment}",
                  "video_url": f"https://y.example/watch?v={video}"}
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO pathb_analyses (analysis_id, source_kind, video_id, comment_id, run_id, item_key, "
                "evidence_url, video_url, author_display, text, signal_json, intent_json, screen_json, supplements_json, "
                "decision, status, data_class, expires_at, analyzed_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pat', ?, ?, '{}', '{}', '[]', 'hold', 'candidate', 'operational', "
                "'2099-01-01T00:00:00Z', '2026-12-03T10:00:00Z', '2026-12-03T10:00:00Z')",
                (aid, pathb_analysis.KIND_YOUTUBE, video, comment, self.run1, ITEM, signal["comment_url"],
                 signal["video_url"], text, json.dumps(signal)),
            )
            conn.execute(
                "INSERT OR REPLACE INTO pathb_comment_items (run_id, item_key, video_id, comment_id, author_display, "
                "author_channel_id, text_original, fetched_at, expires_at) VALUES (?, ?, ?, ?, 'Pat', ?, ?, "
                "'2026-12-03T10:00:00Z', '2099-01-01T00:00:00Z')",
                (self.run1, ITEM, video, comment, cid, text),
            )

    def _snapshot(self, *, expires="2099-01-01T00:00:00Z", purged=None, scout_id="scout-b1", title=TITLE):
        payload = json.dumps({"channels": [{"matched_videos": [{"video_id": self.VID, "title": title}]}]})
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO youtube_snapshots (snapshot_id, scout_id, source_id, query_params_json, queried_at, "
                "expires_at, videos_total, unique_channels, payload_json, payload_sha256, purged_at) VALUES "
                "('snap-001', ?, 'src-yt-test', '{}', '2026-12-01T00:00:00Z', ?, 1, 1, ?, 'sha', ?)",
                (scout_id, expires, payload, purged),
            )

    def _members(self, text, **kwargs):
        self._add("c1", text, **kwargs)
        view = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        self.assertEqual(len(view["groups"]), 1)
        return view["groups"][0]["members"][0]

    def test_keyword_matches_whole_word_only_and_longest_label_wins(self):
        self.assertEqual(agg.match_facet("my jigsaw slipped", {"木工夹具": ["jig"]}), (agg.UNLABELED, []))
        self.assertEqual(agg.match_facet("two jigs & a fixture", {"木工夹具": ["jig", "fixture"]}), ("木工夹具", ["jig", "fixture"]))
        self.assertEqual(agg.match_facet("买了夹具", {"夹具": ["夹具"]}), ("夹具", ["夹具"]))
        self.assertEqual(agg.match_facet("a Thin  Strip Jig", {"木工夹具": ["jig"], "细条夹具": ["thin strip jig"]}),
                         ("木工夹具", ["jig", "thin strip jig"]), msg="match_facet 仍返回全部命中；选标签用 best_facet")
        self.assertEqual(agg.best_facet("a thin strip jig", {"木工夹具": ["jig"], "细条夹具": ["thin strip jig"]}),
                         ("细条夹具", ["thin strip jig"]))

    def test_generic_words_and_creator_actions_are_not_demand(self):
        for text in ("Thanks for your time and effort to make these videos",
                     "I need to watch this again later",
                     "Making a few slots would help Matchfit users",
                     "I made three of these last year",
                     "That can help my order"):
            with self.subTest(text=text):
                self.assertEqual(agg.read_intent(text)["intent"], agg.INTENT_UNKNOWN)
                self.assertEqual(agg.read_intent(text)["signals"], [])

    def test_first_person_make_is_diy_including_curly_apostrophes(self):
        for text in ("I’m gonna build one of these tonight",
                     "I\u2019ll be making a pair for the shop",
                     "On my 'to make' list.",
                     "Been meaning to make a few and this pushed me to start",
                     "Now I should stop being lazy and go make one",
                     "I need to catch up with making one first, then I'll make this too"):
            with self.subTest(text=text):
                self.assertEqual(agg.read_intent(text)["intent"], agg.INTENT_DIY)
        self.assertTrue(all(s["rule"] == agg.INTENT_DIY for s in agg.read_intent("I'm going to build this")["signals"]))

    def test_purchase_patterns_and_existing_product_mentions(self):
        for text in ("Can I pay you to build me one?",
                     "Do you take commissions? I'd be interested in buying one.",
                     "Where can I buy this? I need two.",
                     "Are these for sale as a finished unit?",
                     "Do you sell these? How much are they?"):
            with self.subTest(text=text):
                self.assertEqual(agg.read_intent(text)["intent"], agg.INTENT_PURCHASE)
        for text in ("It's even easier to buy the undersized bits made for plywood",
                     "This brand makes a handy guide block. That was my impulse buy last year.",
                     "I've just got this table saw and love it",
                     "The track saw is great; highly recommended for anyone who can justify it",
                     "I bought one of these two years ago",
                     "You should just buy the commercial version instead of building it"):
            with self.subTest(text=text):
                reading = agg.read_intent(text)
                self.assertNotEqual(reading["intent"], agg.INTENT_PURCHASE)
                self.assertTrue(reading["existing_product"])
                self.assertIn("existing_product", [s["rule"] for s in reading["signals"]])

    def test_to_make_list_is_not_treated_as_existing_product(self):
        reading = agg.read_intent("On my 'to make' list for the dovetail jig")
        self.assertEqual(reading["intent"], agg.INTENT_DIY)
        self.assertFalse(reading["existing_product"])
        self._snapshot()
        m = self._members("On my to make list for the thin strip jig")
        self.assertEqual((m["product"], m["product_alternates"]), ("细条夹具", []))

    def test_digital_requests_and_creator_requests_are_not_purchase(self):
        self.assertEqual(agg.read_intent("It would be good to have a cut list for this")["intent"], agg.INTENT_DIGITAL)
        self.assertEqual(agg.read_intent("Can you share the dimensions as a PDF?")["intent"], agg.INTENT_DIGITAL)
        self.assertEqual(agg.read_intent("Any chance you have a link for the template? I'm building one now")["intent"],
                         agg.INTENT_DIY, msg="既自制又求资料时主意图取自制")
        self.assertEqual(agg.read_intent("Please make a pastel one next")["intent"], agg.INTENT_OTHER)
        self.assertIn("请博主制作", agg.read_intent("Please make a pastel one next")["signals"][0]["label"])

    def test_purchase_uncertainties_joking_tone_and_old_comment(self):
        reading = agg.read_intent("Can I pay you to make me one lol", published_at="2026-11-20T10:00:00Z", now=self.NOW)
        self.assertEqual(reading["uncertainties"], ["带调侃语气，未必是认真的购买请求"])
        reading = agg.read_intent("Do you do commissions? I would be interested in buying one.",
                                  published_at="2019-10-22T10:00:00Z", now=self.NOW)
        self.assertTrue(any(u.startswith("评论发布已超过 180 天") for u in reading["uncertainties"]), reading["uncertainties"])
        self.assertIn("购买对象用「one / this」指代，具体产品需结合视频核实", reading["uncertainties"])
        self.assertEqual(agg.read_intent("I'd like to buy two of these, shipping to Ireland",
                                         published_at="2026-12-01T10:00:00Z", now=self.NOW)["uncertainties"], [])

    def test_object_named_in_comment_beats_video_context(self):
        self._snapshot()
        m = self._members("Thanks for the thin strip jig. I'm going to make this as soon as I use my table saw again!")
        self.assertEqual((m["intent"], m["product"], m["product_basis"]), (agg.INTENT_DIY, "细条夹具", agg.BASIS_COMMENT))
        # 评论没写用途：按视频标题推断并标注来源
        self.assertEqual((m["use"], m["use_basis"]), ("开槽", agg.BASIS_CONTEXT))
        self.assertIn("table saw", [w for a in m["product_alternates"] for w in a["words"]])
        self.assertEqual(m["product_alternates"][0]["note"], agg.ALTERNATE_EXISTING)

    def test_demonstrative_object_uses_video_title_and_is_marked_as_inferred(self):
        self._snapshot()
        m = self._members("I must build this!")
        self.assertEqual((m["intent"], m["product"], m["product_basis"]), (agg.INTENT_DIY, "数据槽夹具", agg.BASIS_CONTEXT))
        self.assertEqual(m["use"], "开槽")
        self.assertEqual(m["video_title"], self.TITLE)
        self.assertFalse(m["context_unavailable"])

    def test_video_context_needs_a_demand_expression(self):
        self._snapshot()
        m = self._members("Beautiful filming, always a pleasure to watch")
        self.assertEqual((m["intent"], m["product"], m["product_basis"]), (agg.INTENT_UNKNOWN, agg.UNLABELED, agg.BASIS_NONE))
        self.assertEqual(m["video_title"], "")
        # 没有需求表达时，提及的在售品照常标注为产品，但意图不是购买
        m = self._members("This brand makes a handy guide block")
        self.assertEqual((m["intent"], m["product_basis"]), (agg.INTENT_OTHER, agg.BASIS_NONE))

    def test_expired_purged_or_foreign_snapshot_is_not_used(self):
        for kwargs in ({"expires": "2026-12-06T00:00:00Z"}, {"purged": "2026-12-05T00:00:00Z"}, {"scout_id": "scout-other"}):
            with self.subTest(**kwargs):
                self._snapshot(**kwargs)
                self._add("c-" + str(len(kwargs)) + kwargs.get("expires", "")[:6] + (kwargs.get("scout_id") or ""), "I'll be building one of these")
                m = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)["groups"][0]["members"][-1]
                self.assertEqual((m["product"], m["product_basis"]), (agg.UNLABELED, agg.BASIS_NONE))
                self.assertTrue(m["context_unavailable"])
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute("DELETE FROM youtube_snapshots")
            conn.execute("DELETE FROM pathb_analyses WHERE comment_id LIKE 'c-%'")
        view = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        self.assertEqual(view["context_unavailable"], 0)

    def test_object_after_verb_named_in_comment_wins_over_context(self):
        self._snapshot()
        m = self._members("Great video. I'll be building this jig this weekend")
        self.assertEqual((m["product"], m["product_basis"], m["context_product"]),
                         ("木工夹具", agg.BASIS_COMMENT, "数据槽夹具"))

    def test_intent_filter_and_distribution(self):
        self._add("c1", "I'd like to buy one of these")
        self._add("c2", "I'm going to make one", cid="UCfan8")
        self._add("c3", "Lovely video as always", cid="UCfan7")
        view = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        self.assertEqual(view["by_intent"], {"purchase": 1, "diy": 1, "digital": 0, "other": 0, "unknown": 1})
        self.assertEqual(view["totals"]["evidence"], 3)
        only = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW, intent=agg.INTENT_PURCHASE)
        self.assertEqual(only["totals"]["evidence"], 1)
        self.assertEqual(only["evidence_before_filter"], 3)
        self.assertEqual(only["by_intent"]["unknown"], 1, msg="分布按筛选前的全部可见证据统计")
        self.assertEqual(only["intent_filter"], "purchase")
        self.assertEqual(only["groups"][0]["purchase_count"], 1)
        with self.assertRaises(agg.AggregateError):
            self.svc.aggregate("scout-b1", decision="hold", now=self.NOW, intent="anything")

    def test_manual_override_still_applies_and_is_shown(self):
        self._add("c1", "I'd like to buy one of these, shipping to Ireland")
        view = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        key = view["groups"][0]["members"][0]["evidence_key"]
        split = self.svc.split("scout-b1", key, group_label="手动组", reason="运营核实为另一产品", by="op",
                               data_class="operational", now=self.NOW)
        m = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)["groups"][0]["members"][0]
        self.assertEqual((m["product"], m["auto_product"], m["intent"]), ("手动组", agg.UNLABELED, agg.INTENT_PURCHASE))
        self.assertTrue(m["override"])
        self.svc.restore("scout-b1", key, data_class="operational", now=self.NOW)
        restored = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        self.assertEqual(restored["override_count"], 0)
        self.assertEqual(restored["by_intent"]["purchase"], 1)
        self.assertEqual(restored["groups"][0]["members"][0]["override"], None)

    def test_revoked_evidence_is_excluded_from_intent_counts(self):
        self._add("c1", "I'd like to buy one of these")
        with contextlib.closing(sqlite3.connect(self.wb.db_path)) as conn, conn:
            conn.execute("UPDATE runs SET summary_json = json_set(summary_json, '$.auth_blocked', true) WHERE run_id = ?",
                         (self.run1,))
        view = self.svc.aggregate("scout-b1", decision="hold", now=self.NOW)
        self.assertEqual(view["by_intent"]["purchase"], 0)
        self.assertEqual(view["totals"]["evidence"], 0)
        self.assertTrue(view["excluded"]["access"])

    def test_web_page_shows_intent_basis_filter_and_keeps_split_form(self):
        self._snapshot()
        self._add("c1", "Can I pay you to make me one lol")
        self._add("c2", "On my 'to make' list.", cid="UCfan8")
        self._add("c3", "Nice video", cid="UCfan7")
        store = webstore.Store(Path(__file__).resolve().parent.parent / "fixtures" / "web-demo", "replay")
        store.startup()
        app = web.App(store, workbench=self.wb)
        host = "127.0.0.1:8932"
        status, _, body = app.get("/pathb/aggregate?scout_id=scout-b1&decision=hold", host)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        assert_balanced_html(self, html)
        self.assertIn('id="aggregate-intents"', html)
        self.assertIn("实体购买意图 1", html)
        self.assertIn('data-intent="purchase"', html)
        self.assertIn("「Can I pay you to make me one lol」", html)
        self.assertIn("带调侃语气，未必是认真的购买请求", html)
        self.assertIn("视频上下文推断（视频标题", html)
        self.assertIn('<th>意图与依据</th>', html)
        self.assertIn('id="aggregate-intent-select"', html)
        self.assertIn("评论里没有可识别的购买、自制或资料请求表达，未归类", html)
        self.assertIn('action="/pathb/aggregate/split"', html)
        status, _, body = app.get(f"/pathb/aggregate?scout_id=scout-b1&decision=hold&intent=purchase", host)
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        assert_balanced_html(self, html)
        self.assertIn('id="aggregate-intent-filter"', html)
        self.assertIn("共 1 条", html)
        self.assertNotIn('data-intent="diy"', html)
        self.assertIn("实体购买意图 1，自制意向 1", html)
        status, _, body = app.get("/pathb/aggregate?scout_id=scout-b1&decision=hold&intent=bogus", host)
        self.assertEqual(status, 200)
        self.assertIn("意图筛选取值无效", body.decode("utf-8"))

