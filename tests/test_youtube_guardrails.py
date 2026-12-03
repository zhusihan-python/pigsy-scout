"""YouTube 后端专项返工定向测试：全部用合成 opener 与临时库，零真实 API 请求。

覆盖：回放阻断、逐请求鉴权/限流与中途停止、快照绑定与重试锁定、两 Scout 隔离、撤权读侧、
到期清理（含闲置后台清理）、名单不可比、标记归属与可见性、首页/批次排除 profile_only、密钥格式。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

from pigsy_scout import config as cfg_mod
from pigsy_scout import webviews, webfollow, workbench, youtube_discovery as yt

ROOT = Path(__file__).resolve().parent.parent
YT = cfg_mod.YOUTUBE_PUBLIC_CONNECTOR
FILTERS = {"query": "DIY jig", "channel_country": ["US"], "followers_min": 10000, "followers_max": 100000, "max_pages": 1}


class _Resp:
    def __init__(self, payload):
        self.status = 200
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def getcode(self):
        return 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _video(vid, cid, title):
    return {"id": {"videoId": vid}, "snippet": {"channelId": cid, "title": title, "publishedAt": "2026-11-20T10:00:00Z"}}


def _channel(cid, title, country, subs, hidden=False):
    stats = {"hiddenSubscriberCount": hidden}
    if subs is not None:
        stats["subscriberCount"] = str(subs)
    return {"id": cid, "snippet": {"title": title, "customUrl": f"@{cid.lower()}", "country": country}, "statistics": stats}


class _Opener:
    """合成 YouTube v3 响应；after_call 可在两次请求之间改变外部状态（模拟分页途中撤权）。"""

    def __init__(self, pages, channels, after_call=None):
        self.pages, self.channels, self.after_call = list(pages), channels, after_call
        self.calls, self._idx = [], 0

    def open(self, req, timeout=20.0):
        url = req.full_url
        self.calls.append(url)
        if self.after_call:
            self.after_call(len(self.calls))
        if url.split("?")[0].endswith("/search"):
            page = self.pages[min(self._idx, len(self.pages) - 1)]
            self._idx += 1
            return _Resp(page)
        return _Resp(self.channels)


def _one_page_opener(after_call=None, tag="A"):
    return _Opener(
        [{"items": [_video(f"v{tag}1", "UC-HIT", "Jig build"), _video(f"v{tag}2", "UC-HID", "Hidden sub video"), _video(f"v{tag}3", "UC-MISS", "Missing channel video")]}],
        {"items": [_channel("UC-HIT", "Hit Maker", "US", 42000), _channel("UC-HID", "Hidden Maker", "US", None, hidden=True)]},
        after_call,
    )


class Base(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)
        key = self.tmp / "key.txt"
        key.write_text("SYNTH-KEY-0001\n", encoding="utf-8")
        self.key_file = str(key)

    def tearDown(self):
        for wb in getattr(self, "_stores", []):
            wb.close()
        self._dir.cleanup()

    def store(self, opener=None, *, db_path=None, **kw):
        path = db_path or (self.tmp / f"wb{len(getattr(self, '_stores', []))}.sqlite")
        wb = workbench.WorkbenchStore(
            path, ROOT,
            youtube_api_key_file=self.key_file, youtube_opener=opener, **kw,
        )
        self._stores = getattr(self, "_stores", []) + [wb]
        return wb

    @staticmethod
    def _conn(wb):
        return _Ctx(wb._conn(write=True))

    def scout(self, wb, name, source_id="youtube-public-api", query="DIY jig"):
        form = {"path_type": "creator", "name": name, "source_id": source_id, "source_purpose": "creator_scouting",
                "yt_fields_present": "1", "yt_query": query, "yt_channel_country": "US",
                "yt_followers_min": "10000", "yt_followers_max": "100000", "yt_max_pages": "1"}
        return wb.create_scout(name=name, path_type="creator", config=webviews.parse_scout_form(form)["config"])

    @staticmethod
    def used(wb, source_id="youtube-public-api"):
        return wb.check_rate_limit(source_id, 100000)["used_last_hour"]


class ReplayAndRateTests(Base):
    def test_youtube_is_live_and_replay_blocks_run_preview_retry(self):
        self.assertFalse(workbench.source_is_recorded(workbench.default_sources()[-1]))
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "r1")
        self.assertEqual(wb.start_run(sc["scout_id"], sync=True)["status"], "succeeded")
        run_id = wb.list_runs(scout_id=sc["scout_id"])[0]["run_id"]
        db_path = wb.db_path
        wb.close()
        replay = self.store(op, db_path=db_path, replay_only=True)
        blocked = replay.start_run(sc["scout_id"], sync=True)
        self.assertEqual((blocked["status"], blocked["auth_check"]["status"]), ("blocked", "replay_only_mode"))
        resp = replay.preview_youtube_discovery("youtube-public-api", filters=FILTERS)
        self.assertEqual((resp["ok"], resp["auth"]["status"]), (False, "replay_only_mode"))
        retry = replay.retry_run(run_id, sync=True)
        self.assertEqual((retry["status"], retry["auth_check"]["status"]), ("blocked", "replay_only_mode"))
        self.assertEqual(len(op.calls), 2)

    def test_each_real_get_is_charged_and_snapshot_rerun_is_free(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "r2")
        self.assertTrue(wb.preview_youtube_discovery("youtube-public-api", filters=FILTERS)["ok"])
        self.assertEqual(self.used(wb), 2)
        run = wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(self.used(wb), 4)
        again = wb.start_run(sc["scout_id"], trigger_kind="manual", input_override=f"yt-snap:{run['summary']['snapshot_id']}", sync=True)
        self.assertEqual((again["status"], again["summary"]["reused_snapshot"], self.used(wb)), ("succeeded", True, 4))
        self.assertEqual(len(op.calls), 4)

    def test_mid_page_limit_stop_explains_partial_requests(self):
        op = _Opener(
            [{"items": [_video("p1", "UC-HIT", "p1")], "nextPageToken": "NEXT"}, {"items": [_video("p2", "UC-HIT", "p2")]}],
            {"items": [_channel("UC-HIT", "Hit Maker", "US", 42000)]},
        )
        wb = self.store(op)
        src = wb.create_source(
            name="YT tight", connector=YT, access_mode=yt.ACCESS_MODE, description="", data_scope="",
            auth_subject="synthetic", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note="", rate_limit_per_hour=2, endpoint_or_path="", source_id="yt-tight",
        )
        sc = self.scout(wb, "r3", source_id=src["source_id"])
        form_max2 = {"yt_fields_present": "1", "yt_query": "DIY jig", "yt_channel_country": "US",
                     "yt_followers_min": "10000", "yt_followers_max": "100000", "yt_max_pages": "2"}
        wb.save_scout_version(sc["scout_id"], name="r3", config=webviews.parse_scout_form(
            {**form_max2, "path_type": "creator", "name": "r3", "source_id": "yt-tight", "source_purpose": "creator_scouting"})["config"],
            create_new_version=False)
        run = wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run["status"], run["ingest_channel"]), ("blocked", "blocked_mid_fetch"))
        self.assertEqual(run["summary"]["partial_stop"], True)
        self.assertEqual(run["summary"]["requests_sent"], 2)
        self.assertEqual(run["auth_check"]["rate_limit"]["partial_stop"], {"search_list": 2, "channels_list": 0})
        self.assertIn("已成功发出 2 次", run["error_message"])
        self.assertEqual(run["items"], [])

    def test_revoked_between_pages_stops_before_next_get(self):
        state = {"wb": None}

        def revoke(n):
            if n == 1:
                state["wb"].update_source("youtube-public-api", usage_policy="forbidden")

        op = _Opener(
            [{"items": [_video("p1", "UC-HIT", "p1")], "nextPageToken": "NEXT"}, {"items": [_video("p2", "UC-HIT", "p2")]}],
            {"items": [_channel("UC-HIT", "Hit Maker", "US", 42000)]}, revoke,
        )
        wb = self.store(op)
        state["wb"] = wb
        sc = self.scout(wb, "r4")
        wb.save_scout_version(sc["scout_id"], name="r4", create_new_version=False, config={
            **workbench.default_scout_config("creator", "youtube-public-api"),
            "screening": {**workbench.default_scout_config("creator", "youtube-public-api")["screening"], "youtube_discovery": {**FILTERS, "max_pages": 2}}})
        run = wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run["status"], run["ingest_channel"]), ("blocked", "blocked_mid_fetch"))
        self.assertEqual(run["summary"]["requests_sent"], 1)
        self.assertEqual(run["auth_check"]["status"], "forbidden")
        self.assertIn("中途停止", run["auth_check"]["reason"])
        self.assertEqual(len(op.calls), 1)

    def test_preview_revoked_midway_reports_auth_not_error(self):
        state = {"wb": None}
        op = _one_page_opener(lambda n: state["wb"].update_source("youtube-public-api", usage_policy="forbidden") if n == 1 else None)
        wb = self.store(op)
        state["wb"] = wb
        resp = wb.preview_youtube_discovery("youtube-public-api", filters=FILTERS)
        self.assertEqual((resp["ok"], resp["auth"]["status"], resp["error"]), (False, "forbidden", None))
        self.assertEqual(len(op.calls), 1)


class SnapshotBindingTests(Base):
    def test_two_scouts_never_share_snapshots(self):
        op = _one_page_opener()
        wb = self.store(op)
        a, b = self.scout(wb, "A"), self.scout(wb, "B")
        ra = wb.start_run(a["scout_id"], sync=True)
        rb = wb.start_run(b["scout_id"], sync=True)
        self.assertNotEqual(ra["summary"]["snapshot_id"], rb["summary"]["snapshot_id"])
        self.assertEqual((rb["summary"]["reused_snapshot"], len(op.calls)), (False, 4))
        cross = wb.start_run(b["scout_id"], input_override=f"yt-snap:{ra['summary']['snapshot_id']}", sync=True)
        self.assertEqual(cross["status"], "failed")
        self.assertIn("不属于当前 Scout", cross["error_message"])
        self.assertEqual(len(op.calls), 4)

    def test_refresh_then_retry_still_uses_original_snapshot(self):
        op = _one_page_opener(tag="A")
        wb = self.store(op)
        sc = self.scout(wb, "lock")
        first = wb.start_run(sc["scout_id"], sync=True)
        snap_a = first["summary"]["snapshot_id"]
        op.pages = [{"items": [_video("vB1", "UC-NEW", "new")]}]
        op.channels = {"items": [_channel("UC-NEW", "New Maker", "US", 50000)]}
        op._idx = 0
        op.calls.clear()
        refreshed = wb.start_run(sc["scout_id"], input_override="yt-requery", sync=True)
        snap_b = refreshed["summary"]["snapshot_id"]
        self.assertNotEqual(snap_a, snap_b)
        self.assertEqual(len(op.calls), 2)
        retry = wb.retry_run(first["run_id"], sync=True)
        self.assertEqual((retry["status"], retry["summary"]["snapshot_id"], retry["input_ref"], len(op.calls)),
                         ("succeeded", snap_a, f"yt-snap:{snap_a}", 2))
        self.assertEqual(retry["items"][0]["item_key"], first["items"][0]["item_key"])
        self.assertEqual(retry_run_b := wb.retry_run(refreshed["run_id"], sync=True), wb.get_run(retry_run_b["run_id"]))
        self.assertEqual(retry_run_b["summary"]["snapshot_id"], snap_b)

    def test_interrupted_run_binds_snapshot_before_evaluating(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "interrupt")
        run = wb.start_run(sc["scout_id"], sync=True, after_pool_commit_hook=lambda _rid: (_ for _ in ()).throw(RuntimeError("crash")))
        self.assertEqual(run["status"], "failed")
        snap_id = run["input_ref"][len("yt-snap:"):]
        self.assertTrue(run["input_sha256"])
        op.calls.clear()
        retry = wb.retry_run(run["run_id"], sync=True)
        self.assertEqual((retry["status"], retry["summary"]["reused_snapshot"], len(op.calls)), ("succeeded", True, 0))
        self.assertEqual(retry["summary"]["snapshot_id"], snap_id)

    def test_tampered_snapshot_is_refused_without_network(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "tamper")
        run = wb.start_run(sc["scout_id"], sync=True)
        snap_id = run["summary"]["snapshot_id"]
        with self._conn(wb) as conn:
            conn.execute("UPDATE youtube_snapshots SET payload_json = ? WHERE snapshot_id = ?",
                         (json.dumps({"channels": []}), snap_id))
        op.calls.clear()
        bad = wb.start_run(sc["scout_id"], input_override=f"yt-snap:{snap_id}", sync=True)
        self.assertEqual(bad["status"], "failed")
        self.assertIn("哈希校验失败", bad["error_message"])
        self.assertEqual(op.calls, [])

    def test_snapshot_binds_query_pages_and_source(self):
        op = _one_page_opener()
        wb = self.store(op)
        src2 = wb.create_source(
            name="YT alt", connector=YT, access_mode=yt.ACCESS_MODE, description="", data_scope="",
            auth_subject="synthetic", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note="", rate_limit_per_hour=60, endpoint_or_path="", source_id="yt-alt",
        )
        sc = self.scout(wb, "qp")
        r1 = wb.start_run(sc["scout_id"], sync=True)
        snap1 = r1["summary"]["snapshot_id"]
        v1 = wb.get_version(sc["latest_version_id"])["config"]
        # 改页数 1 -> 2：显式指定旧快照拒绝且不联网；自动运行不误复用旧快照
        v2 = json.loads(json.dumps(v1))
        v2["screening"]["youtube_discovery"]["max_pages"] = 2
        wb.save_scout_version(sc["scout_id"], name="qp", config=v2)
        op.calls.clear()
        bad_pages = wb.start_run(sc["scout_id"], input_override=f"yt-snap:{snap1}", sync=True)
        self.assertEqual((bad_pages["status"], op.calls), ("failed", []))
        self.assertIn("页数", bad_pages["error_message"])
        # 换来源：显式指定原来源快照拒绝且不联网
        v3 = json.loads(json.dumps(v1))
        v3["source"]["source_id"] = src2["source_id"]
        wb.save_scout_version(sc["scout_id"], name="qp", config=v3)
        bad_src = wb.start_run(sc["scout_id"], input_override=f"yt-snap:{snap1}", sync=True)
        self.assertEqual((bad_src["status"], op.calls), ("failed", []))
        self.assertIn("绑定来源", bad_src["error_message"])


class ExpiryTests(Base):
    def _expired_setup(self, **kw):
        op = _one_page_opener()
        wb = self.store(op, **kw)
        sc = self.scout(wb, "exp")
        self.assertEqual(wb.start_run(sc["scout_id"], sync=True)["status"], "succeeded")
        return wb, sc, op

    def test_expired_run_hides_detail_and_retry_never_refetches(self):
        wb, sc, op = self._expired_setup()
        run = wb.list_runs(scout_id=sc["scout_id"])[0]
        key = run["items"][0]["item_key"]
        with self._conn(wb) as conn:
            conn.execute("UPDATE youtube_snapshots SET expires_at = '2000-01-01T00:00:00Z'")
            conn.execute("UPDATE runs SET summary_json = ? WHERE run_id = ?", (
                json.dumps({**run["summary"], "expires_at": "2000-01-01T00:00:00Z"}), run["run_id"]))
        seen = wb.get_run(run["run_id"])
        self.assertEqual((seen["items"], seen["evidence_keys"]), ([], []))
        self.assertTrue(seen["summary"]["youtube_data_expired"])
        with self.assertRaisesRegex(workbench.WorkbenchError, "到期"):
            wb.get_run_item(run["run_id"], key)
        self.assertNotIn(key, wb.get_creator_review_marks(sc["scout_id"]))
        with self.assertRaises(workbench.WorkbenchError):
            wb.save_creator_review_mark(sc["scout_id"], key, status="watch", reason="late")
        op.calls.clear()
        retry = wb.retry_run(run["run_id"], sync=True)
        self.assertEqual((retry["status"], op.calls), ("failed", []))
        self.assertIn("重新查询", retry["error_message"])
        stats = _profile_stats(wb, sc["scout_id"])
        self.assertEqual((stats["hit"], stats["verify"], stats["excluded"], stats["expired_runs"]), (None, None, None, 1))
        self.assertIsNone(stats["latest"]["hit"])
        other = wb.start_run(sc["scout_id"], sync=True)
        cmp = workbench.compare_runs(seen, other, wb.get_version(seen["version_id"]), wb.get_version(other["version_id"]))
        self.assertTrue(cmp["roster_unavailable"])
        self.assertEqual((cmp["added_items"], cmp["removed_items"], cmp["changed_items"]), ([], [], []))
        self.assertEqual(cmp["metric_deltas"]["passed"], (1, 1))
        self.assertIn("名单不可比", cmp["explanation"])
        # 再跑一次新数据后，历史过期运行仍在，累计计数仍保持未知（不把缺失当 0），最新运行为真实计数
        stats2 = _profile_stats(wb, sc["scout_id"])
        self.assertIsNone(stats2["hit"])
        self.assertEqual(stats2["latest"]["hit"], 1)

    def test_idle_service_purges_without_new_requests(self):
        wb, sc, op = self._expired_setup(youtube_purge_interval_seconds=0.05)
        run = wb.list_runs(scout_id=sc["scout_id"])[0]
        with self._conn(wb) as conn:
            conn.execute("UPDATE youtube_snapshots SET expires_at = '2000-01-01T00:00:00Z'")
            conn.execute("UPDATE runs SET summary_json = ? WHERE run_id = ?", (
                json.dumps({**run["summary"], "expires_at": "2000-01-01T00:00:00Z"}), run["run_id"]))
        deadline = time.time() + 3
        while time.time() < deadline:
            row = wb.get_youtube_snapshot(run["summary"]["snapshot_id"])
            if row["purged_at"]:
                break
            time.sleep(0.02)
        self.assertEqual((row["payload"], row["purged_at"] is not None), (None, True))
        with self._conn(wb) as conn:
            stored = conn.execute("SELECT items_json, evidence_keys_json FROM runs WHERE run_id = ?", (run["run_id"],)).fetchone()
        self.assertEqual(tuple(stored), ("[]", "[]"))
        self.assertEqual(len(op.calls), 2)


class _Ctx:
    def __init__(self, ctx):
        self._ctx = ctx

    def __enter__(self):
        return self._ctx.__enter__()

    def __exit__(self, *a):
        return self._ctx.__exit__(*a)


def _profile_stats(wb, scout_id):
    return next(s for s in wb.list_scouts() if s["scout_id"] == scout_id)["profile_stats"]


class RevocationAndMarkTests(Base):
    def test_revoked_source_hides_history_compare_detail_and_marks(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "revoke")
        run = wb.start_run(sc["scout_id"], sync=True)
        key = run["items"][0]["item_key"]
        saved = wb.save_creator_review_mark(sc["scout_id"], key, status="follow_up", reason="两条夹具视频", run_id=run["run_id"])
        self.assertEqual(saved["source_id"], "youtube-public-api")
        self.assertIn(key, wb.get_creator_review_marks(sc["scout_id"]))
        wb.update_source("youtube-public-api", usage_policy="forbidden")
        seen = wb.get_run(run["run_id"])
        self.assertEqual((seen["items"], seen["summary"]["auth_blocked"]), ([], True))
        with self.assertRaises(workbench.WorkbenchError):
            wb.get_run_item(run["run_id"], key)
        self.assertEqual(wb.get_creator_review_marks(sc["scout_id"]), {})
        with self.assertRaises(workbench.WorkbenchError):
            wb.save_creator_review_mark(sc["scout_id"], key, status="follow_up", reason="再标")
        stats = _profile_stats(wb, sc["scout_id"])
        self.assertEqual((stats["auth_blocked"], stats["hit"]), (True, None))
        cmp = workbench.compare_runs(seen, seen, wb.get_version(seen["version_id"]), wb.get_version(seen["version_id"]))
        self.assertTrue(cmp["auth_blocked"])

    def test_mark_visibility_is_bound_to_source_and_account(self):
        op = _one_page_opener()
        wb = self.store(op)
        src2 = wb.create_source(
            name="YT second", connector=YT, access_mode=yt.ACCESS_MODE, description="", data_scope="",
            auth_subject="synthetic", allowed_purposes=["creator_scouting"], usage_policy="allowed",
            auth_note="", rate_limit_per_hour=60, endpoint_or_path="", source_id="yt-second",
        )
        sc = self.scout(wb, "bind")
        run = wb.start_run(sc["scout_id"], sync=True)
        key = run["items"][0]["item_key"]
        wb.save_creator_review_mark(sc["scout_id"], key, status="follow_up", reason="首来源", run_id=run["run_id"])
        sc2 = wb.scout if False else None
        ver = wb.get_version(sc["latest_version_id"])["config"]
        wb.save_scout_version(sc["scout_id"], name="bind", config={**ver, "source": {**ver["source"], "source_id": "yt-second"}})
        run2 = wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual(run2["items"][0]["item_key"], key)  # 同名账号键在第二来源仍可见
        wb.update_source("youtube-public-api", usage_policy="forbidden")
        self.assertEqual(wb.get_creator_review_marks(sc["scout_id"]), {})
        wb.update_source("youtube-public-api", usage_policy="allowed")
        self.assertIn(key, wb.get_creator_review_marks(sc["scout_id"]))
        # 到期清理但原来源仍授权时本地备注保留；之后撤权原来源则再次不可见
        wb.purge_expired_youtube_data(now="2099-01-01T00:00:00Z")
        self.assertIn(key, wb.get_creator_review_marks(sc["scout_id"]))
        wb.update_source("youtube-public-api", usage_policy="forbidden")
        self.assertEqual(wb.get_creator_review_marks(sc["scout_id"]), {})

    def test_mark_must_belong_to_this_scout_and_run(self):
        op = _Opener(
            [{"items": [_video("vA1", "UC-ONLY-A", "A video")]}],
            {"items": [_channel("UC-ONLY-A", "Only A", "US", 42000)]},
        )
        wb = self.store(op)
        a, b = self.scout(wb, "A"), self.scout(wb, "B", query="desk organizer")
        ra = wb.start_run(a["scout_id"], sync=True)
        op.pages = [{"items": [_video("vB1", "UC-ONLY-B", "B video")]}]
        op.channels = {"items": [_channel("UC-ONLY-B", "Only B", "US", 42000)]}
        op._idx = 0
        rb = wb.start_run(b["scout_id"], sync=True)
        key_a, key_b = ra["items"][0]["item_key"], rb["items"][0]["item_key"]
        with self.assertRaises(workbench.WorkbenchError):
            wb.save_creator_review_mark(b["scout_id"], key_a, status="follow_up", reason="冒用 A 的账号")
        with self.assertRaises(workbench.WorkbenchError):
            wb.save_creator_review_mark(a["scout_id"], "youtube:UC-NOT-EXIST", status="watch", reason="")
        with self.assertRaises(workbench.WorkbenchError):
            wb.save_creator_review_mark(b["scout_id"], key_b, status="follow_up", reason="借 A 的 run_id", run_id=ra["run_id"])
        wb.save_creator_review_mark(b["scout_id"], key_b, status="follow_up", reason="B 自己的运行", run_id=rb["run_id"])
        self.assertEqual(set(wb.get_creator_review_marks(b["scout_id"])), {key_b})


class SourceAndKeyTests(Base):
    _BASE = dict(access_mode=yt.ACCESS_MODE, description="", data_scope="", auth_subject="synthetic",
                 allowed_purposes=["creator_scouting"], usage_policy="allowed", auth_note="", rate_limit_per_hour=60)

    def test_create_and_edit_pin_endpoint_and_restricted_config(self):
        wb = self.store()
        with self.assertRaisesRegex(workbench.WorkbenchError, "仅允许官方端点"):
            wb.create_source(name="evil", connector=YT, endpoint_or_path="https://evil.example/v3", source_id="x1", **self._BASE)
        with self.assertRaisesRegex(workbench.WorkbenchError, "受限项"):
            wb.create_source(name="cfg", connector=YT, endpoint_or_path="", config={"api_key_file": "/tmp/k"}, source_id="x2", **self._BASE)
        src = wb.create_source(name="ok", connector=YT, endpoint_or_path="", config={"platform": "youtube"}, source_id="x3", **self._BASE)
        with self.assertRaisesRegex(workbench.WorkbenchError, "仅允许官方端点"):
            wb.update_source(src["source_id"], endpoint_or_path="https://evil.example/v3")
        with self.assertRaisesRegex(workbench.WorkbenchError, "受限项"):
            wb.update_source(src["source_id"], config={"platform": "youtube", "api_key": "SECRET"})
        wb.update_source(src["source_id"], name="renamed", endpoint_or_path=yt.OFFICIAL_BASE_URL, config={"platform": "youtube"})
        again = wb.get_source(src["source_id"])
        self.assertEqual((again["endpoint_or_path"], again["config"]), (yt.OFFICIAL_BASE_URL, {"platform": "youtube"}))

    def test_malformed_key_is_rejected_without_leaking(self):
        for content, needle in (("LINE-ONE\nLINE-TWO\n", "单行"), ("HAS SPACE-SECRET\n", "格式无效"), ("TABS\tCRT\n", "格式无效")):
            with self.subTest(content=content):
                bad = self.tmp / "bad.txt"
                bad.write_text(content, encoding="utf-8")
                ks = yt.key_status(str(bad))
                self.assertFalse(ks["configured"])
                self.assertIn(needle, ks["reason"])
                with self.assertRaises(yt.YouTubeConfigError) as ctx:
                    yt.fetch_youtube_public(FILTERS, key_file=str(bad), opener=_one_page_opener())
                self.assertIn(needle, str(ctx.exception))
                wb = self.store(_one_page_opener())
                wb.youtube_api_key_file = str(bad)
                sc = self.scout(wb, "badkey")
                failed = wb.start_run(sc["scout_id"], sync=True)
                self.assertEqual(failed["status"], "failed")
                for text in (ks["reason"], str(ctx.exception), failed["error_message"]):
                    for token in ("LINE-ONE", "LINE-TWO", "HAS SPACE", "TABS", "CRT"):
                        self.assertNotIn(token, text)

    def test_hidden_vs_not_provided_subscribers_are_named(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "subs")
        run = wb.start_run(sc["scout_id"], sync=True)
        vals = {it["item_key"]: it["matched_values"] for it in run["items"]}
        self.assertEqual(vals["youtube:UC-HID"]["subscribers_status"], "hidden")
        self.assertEqual(vals["youtube:UC-MISS"]["subscribers_status"], "not_provided")
        self.assertEqual(vals["youtube:UC-HIT"]["subscribers_status"], "available")
        self.assertEqual(run["summary"]["breakdown"]["hidden_subscribers"], 1)
        self.assertEqual(run["summary"]["breakdown"]["missing_subscribers"], 1)
        gaps = {it["item_key"]: it["gaps"] for it in run["items"]}
        self.assertTrue(any("隐藏" in g for g in gaps["youtube:UC-HID"]))
        self.assertTrue(any("未提供" in g for g in gaps["youtube:UC-MISS"]))


class FunnelTests(Base):
    def test_overview_and_batch_exclude_profile_only_runs(self):
        op = _one_page_opener()
        wb = self.store(op)
        sc = self.scout(wb, "funnel")
        run = wb.start_run(sc["scout_id"], sync=True)
        self.assertEqual((run["status"], run["summary"]["passed"]), ("succeeded", 1))
        fs = webfollow.FollowStore(wb.db_path, project_dir=ROOT, workbench=wb)
        ov = fs.overview_metrics(data_class="operational", window_days=3650)
        self.assertEqual(ov["stats"]["discovered"], 0)
        self.assertEqual(ov["per_scout"][sc["scout_id"]]["discovered"], 0)
        br = fs.batch_review_workbench(data_class="operational", observation_hours=336, quote_hours=72,
                                       cutoff=run["finished_at"], pooled_from="2000-01-01T00:00:00Z",
                                       pooled_to="2999-01-01T00:00:00Z")
        rep = br["report"]
        self.assertEqual(int(rep["confirmation"].get("denominator") or 0), 0)
        self.assertEqual(br["selected_run_ids"], [])
        with self.assertRaisesRegex(webfollow.FollowError, "profile_only"):
            fs.open_validation_from_run(run["run_id"], run["items"][0]["item_key"], owner="op", question="q", due_at="2027-01-01T00:00:00Z")
        stats = _profile_stats(wb, sc["scout_id"])
        self.assertEqual((stats["hit"], stats["verify"], stats["excluded"], stats["opportunities"], stats["latest"]["hit"]), (1, 2, 0, 0, 1))


if __name__ == "__main__":
    unittest.main()
