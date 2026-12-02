"""W2.3 论坛试点：V1-ACCEPTANCE A1–A3 的论坛部分。

不访问网络。用 fixtures/forum-synthetic 的纯合成样本代替 /questions 响应，
时钟和休眠也换成替身（并发测试用真实线程和真实时钟）。用途检查、缓存、在途合用、
限频、退避、额度、身份去重和当批冻结都是真实代码路径，只有 HTTP 传输是模拟的。
真实站点的预览另行记录在 WEB-PLAN.md。

在仓库根目录运行：python3 -m unittest tests.test_forum
"""

from copy import deepcopy
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
import zlib
from contextlib import redirect_stdout

from pigsy_scout import forum

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "forum-synthetic"
NOW = 1_700_000_400.0  # 2023-11-14T22:20:00Z，合成样本发布于同日 22:13–22:16
SOURCE = {
    "name": "合成论坛",
    "mode": "stackexchange-api",
    "site": "synthetic",
    "url": "https://example.invalid",
    "purpose": "allowed",
    "purpose_note": "合成样本，仅测试",
    "keywords": ["custom", "manufacturer"],
    "window_days": 30,
    "min_interval_seconds": 2,
    "max_pages": 3,
    "pagesize": 2,
}
EMPTY = json.dumps({"items": [], "has_more": False, "quota_remaining": 9}).encode()
PAGE_ONE_ITEMS = json.loads((FIXTURES / "page-1.json").read_text())["items"]


def page(items, **extra):
    return json.dumps({"items": items, "has_more": False, "quota_remaining": 9, **extra}).encode()


class Clock:
    def __init__(self, start=NOW):
        self.now = start
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class Pages:
    """按 URL 的 page 参数返回合成样本。queue 里每次调用弹一个 {page: 响应} 作为该次的覆盖。"""

    def __init__(self, overrides=None, queue=None):
        self.overrides = overrides or {}
        self.queue = list(queue or [])
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        page_number = int(re.search(r"[?&]page=(\d+)", url).group(1))
        mapping = dict(self.overrides)
        if page_number == 1 and self.queue:
            mapping.update(self.queue.pop(0))
        if page_number in mapping:
            value = mapping[page_number]
            if isinstance(value, Exception):
                raise value
            return value
        return (FIXTURES / f"page-{page_number}.json").read_bytes()


def statuses(state):
    return [r["status"] for r in reversed(state.requests(1000))]


class ForumCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def connector(self, source=None, pages=None, clock=None, name="synthetic.sqlite"):
        self.clock = clock or Clock()
        self.pages = pages or Pages()
        state = forum.ForumState(self.root / name)
        self.addCleanup(state.close)
        return forum.StackExchange(source or SOURCE, state, fetch=self.pages,
                                   clock=self.clock, sleep=self.clock.sleep)


# ---------------------------------------------------------------- 配置与阻断


class ConfigTests(ForumCase):
    def test_unsupported_mode_is_reported_honestly_without_creating_state(self):
        with self.assertRaises(forum.UnsupportedSource) as caught:
            forum.connect({**SOURCE, "mode": "rss"}, self.root / "x.sqlite")
        self.assertIn("rss", str(caught.exception))
        self.assertIn("尚未适配", str(caught.exception))
        self.assertFalse((self.root / "x.sqlite").exists())

    def test_invalid_config_is_rejected(self):
        for bad in ({"site": "Board Games!"}, {"keywords": []}, {"purpose": "maybe"},
                    {"pagesize": 101}, {"cache_seconds": 59}):
            with self.subTest(bad=bad), self.assertRaises(forum.ForumError):
                forum.load_source({**SOURCE, **bad})

    def test_cache_floor_is_one_minute(self):
        self.assertEqual(forum.load_source(SOURCE)["cache_seconds"], 60)
        self.assertEqual(forum.load_source({**SOURCE, "cache_seconds": 300})["cache_seconds"], 300)

    def test_keywords_are_casefolded_and_deduplicated_in_order(self):
        source = forum.load_source({**SOURCE, "keywords": ["Custom", "custom", "manufacturer"]})
        self.assertEqual(source["keywords"], ["custom", "manufacturer"])

    def test_blocked_purpose_makes_no_request(self):
        for purpose in ("forbidden", "unknown"):
            with self.subTest(purpose=purpose):
                connector = self.connector({**SOURCE, "purpose": purpose,
                                            "purpose_note": "站点未许可"}, name=f"{purpose}.sqlite")
                with self.assertRaises(forum.SourceBlocked) as caught:
                    connector.fetch_window("manual")
                self.assertIn("站点未许可", str(caught.exception))
                self.assertEqual(self.pages.urls, [])
                self.assertEqual(connector.state.requests(), [])
                self.assertEqual(connector.state.identity_counts()["total"], 0)


# ---------------------------------------------------------------- ① 当批冻结与隔离


class BatchIsolationTests(ForumCase):
    def freeze(self, run_id, keywords, **source):
        connector = self.connector({**SOURCE, **source})
        return connector.collect("manual", now=NOW, run_id=run_id, keywords=keywords)

    def shared(self):
        state = forum.ForumState(self.root / "synthetic.sqlite")
        self.addCleanup(state.close)
        return state

    def test_two_scouts_sharing_a_connection_keep_their_own_hits(self):
        first = self.freeze("run-a", ["custom"])
        second = self.freeze("run-b", ["rules"])
        state = self.shared()
        self.assertEqual((first["members"], first["matched"]), (4, 2))
        self.assertEqual((second["members"], second["matched"]), (4, 1))
        self.assertEqual([m["post_id"] for m in forum.batch_members(state, "run-a", matched_only=True)],
                         [7004, 7001])
        self.assertEqual([m["post_id"] for m in forum.batch_members(state, "run-b", matched_only=True)],
                         [7002])
        # 共享连接的预览换一组关键词，不改动任何一个 Scout 的当批
        self.freeze("run-preview", ["zzz-nothing"])
        self.assertEqual(forum.batch_counts(state, "run-a"),
                         {"members": 4, "matched": 2, "batch_sha256": first["batch_sha256"],
                          "matched_sha256": first["matched_sha256"], "intact": 4})
        self.assertEqual(forum.batch_counts(state, "run-b"),
                         {"members": 4, "matched": 1, "batch_sha256": second["batch_sha256"],
                          "matched_sha256": second["matched_sha256"], "intact": 4})
        self.assertEqual([m for m in forum.batch_members(state, "run-preview") if m["matched"]], [])
        # 身份是共享的：同一条帖子在三个批次里对应同一个身份，不新增
        self.assertEqual(state.identity_counts(), {"total": 4, "max_sightings": 6})

    def test_empty_window_returns_zero_members_and_old_batch_still_agrees(self):
        state = self.shared()
        connector = self.connector(pages=Pages(queue=[{}, {1: EMPTY, 2: EMPTY}]))
        earlier = connector.collect("manual", now=NOW, run_id="run-earlier")
        self.clock.now = NOW + 61  # 缓存过期后重新请求，本窗没有任何帖子
        later = connector.collect("scheduled", run_id="run-later")
        self.assertEqual((later["fetched"], later["members"], later["matched"]), (0, 0, 0))
        self.assertEqual(later["cache_hits"], 0)
        # 旧批复查：重新从库里读，数量和哈希与当时记录的一致
        self.assertEqual(forum.batch_counts(state, "run-earlier"),
                         {"members": 4, "matched": 2, "batch_sha256": earlier["batch_sha256"],
                          "matched_sha256": earlier["matched_sha256"], "intact": 4})
        self.assertEqual(forum.batch_counts(state, "run-later")["batch_sha256"], forum.batch_hash([]))

    def test_same_posts_without_hits_do_not_inherit_earlier_hits(self):
        state = self.shared()
        quiet = page([PAGE_ONE_ITEMS[1]])
        connector = self.connector(pages=Pages(queue=[{}, {1: quiet, 2: quiet}]))
        connector.collect("manual", now=NOW, run_id="run-earlier")
        self.clock.now = NOW + 61
        later = connector.collect("manual", run_id="run-later")
        self.assertEqual((later["members"], later["matched"]), (1, 0))
        self.assertEqual(forum.batch_counts(state, "run-earlier")["matched"], 2)

    def test_refreezing_same_run_is_idempotent_and_tracks_body_version(self):
        state = self.shared()
        connector = self.connector()
        connector.collect("manual", now=NOW, run_id="run-1")
        before = forum.batch_counts(state, "run-1")
        posts, _ = connector.fetch_window("manual", now=NOW + 1)
        forum.freeze_batch(state, "run-1", posts, scout_id="s", version_id="v", trigger="manual",
                           observed_at="x")
        self.assertEqual(forum.batch_counts(state, "run-1"), before)
        self.assertTrue(all(m["intact"] and m["hits_reproduced"] for m in forum.batch_members(state, "run-1")))
        edited = deepcopy(posts[0])
        edited["body"] = "<p>edited</p>"
        edited["body_sha256"] = "new"
        forum.freeze_batch(state, "run-2", [edited], scout_id="s", version_id="v", trigger="manual",
                           observed_at="x")
        self.assertNotEqual(forum.batch_counts(state, "run-2")["batch_sha256"], before["batch_sha256"])
        self.assertEqual(forum.batch_counts(state, "run-1"), before)
        # 工作台读取口径：evidence 里能按 source / ocid / release_id 找到当时的正文
        row = state.conn.execute(
            "SELECT raw_json, title FROM evidence WHERE ocid = ? ORDER BY release_id",
            (f"synthetic:{edited['post_id']}",),
        ).fetchone()
        self.assertEqual((row[0], row[1]), ("<p>edited</p>", edited["title"]))  # 本次版本的原标题入口

    def test_match_basis_is_deterministic_and_keeps_unmatched_posts(self):
        connector = self.connector()
        summary = connector.collect("preview", now=NOW, run_id="p")
        members = {m["post_id"]: m for m in forum.batch_members(connector.state, "p")}
        self.assertEqual((summary["fetched"], summary["members"]), (5, 4))
        self.assertEqual(sorted(members), [7001, 7002, 7003, 7004])
        post = members[7001]
        self.assertEqual((post["site"], post["author_name"], post["content_license"]),
                         ("synthetic", "Synthetic Maker", "CC BY-SA 4.0"))
        self.assertEqual(post["link"], "https://example.invalid/questions/7001/synthetic-one")
        self.assertEqual([h["keyword"] for h in post["hits"]], ["custom", "manufacturer"])
        self.assertTrue(all(h["excerpt"] for h in post["hits"]))
        self.assertEqual((members[7002]["matched"], members[7002]["hits"]), (0, []))
        self.assertEqual(members[7002]["author_name"], "Synthetic Anonymous")
        self.assertIsNone(members[7002]["author_link"])
        title_hit = next(h for h in members[7004]["hits"] if h["keyword"] == "custom")
        self.assertEqual((title_hit["in_title"], title_hit["in_body"]), (1, 1))
        self.assertEqual(forum.find_hits({"title": "Customary", "body": ""}, ["custom"]), [])

    def test_identity_dedup_and_max_pages(self):
        connector = self.connector()
        first = connector.collect("manual", now=NOW, run_id="a")
        self.assertEqual((first["fetched"], first["members"], first["new_identity"]), (5, 4, 4))
        self.assertEqual(first["max_sightings"], 2)
        again = connector.collect("manual", now=NOW + 1, run_id="b")
        self.assertEqual((again["new_identity"], again["max_sightings"], again["identity_total"]),
                         (0, 4, 4))
        bounded = self.connector({**SOURCE, "max_pages": 1})
        summary = bounded.collect("manual", now=NOW, run_id="c")
        self.assertEqual((summary["requests"], summary["members"]), (1, 3))


# ---------------------------------------------------------------- ② 并发、缓存与额度


class SharedLimitTests(ForumCase):
    def test_preview_manual_and_scheduled_share_the_cache(self):
        connector = self.connector()
        connector.collect("preview", now=NOW, run_id="a")
        self.clock.now += 56  # 采集本身已走 2 秒；距第一页 58 秒，不足一分钟
        manual = connector.collect("manual", run_id="b")
        scheduled = connector.collect("scheduled", run_id="c")
        self.assertEqual(len(self.pages.urls), 2)
        self.assertEqual((manual["cache_hits"], scheduled["cache_hits"]), (2, 2))
        self.assertEqual({r["trigger"] for r in connector.state.requests()},
                         {"preview", "manual", "scheduled"})
        self.clock.now += 61
        connector.collect("manual", run_id="d")
        self.assertEqual(len(self.pages.urls), 4)

    def test_min_interval_between_requests(self):
        connector = self.connector()
        connector.collect("manual", now=NOW, run_id="a")
        self.assertEqual(self.clock.sleeps, [2.0])
        self.assertEqual(json.loads(connector.state.throttle()["last_request_at"]), NOW + 2.0)

    def test_backoff_is_obeyed_before_the_same_method(self):
        second_page = json.loads((FIXTURES / "page-2.json").read_text())
        second_page["backoff"] = 90
        connector = self.connector(pages=Pages({2: json.dumps(second_page).encode()}))
        connector.collect("manual", now=NOW, run_id="a")
        # 第一页在 NOW 请求，等了间隔 2 秒；第二页在 NOW+2 请求并带回 backoff 90
        self.assertEqual(connector.state.throttle()["backoff_until"], repr(NOW + 92.0))
        self.clock.now = NOW + 61  # 缓存已过期，但 backoff 还没到
        connector.collect("scheduled", run_id="b")
        # 先等 backoff 剩下的 31 秒，再按间隔等 2 秒请求第二页
        self.assertEqual(self.clock.sleeps, [2.0, 31.0, 2.0])
        self.assertEqual(self.clock.now, NOW + 94.0)

    def test_throttle_is_shared_across_connector_instances(self):
        first = self.connector()
        first.collect("manual", now=NOW, run_id="a")
        second = self.connector(clock=self.clock, name="synthetic.sqlite")
        # 第二个实例仍在 backoff（NOW+5）之内，必须等待
        self.assertEqual(second.state.reserve_request(NOW + 4.0, 2), 1.0)
        self.assertEqual(second.state.reserve_request(NOW + 5.0, 2), 0.0)

    def test_concurrent_same_url_shares_one_request(self):
        calls = []
        lock = threading.Lock()
        pages = Pages()

        def slow_fetch(url):
            with lock:
                calls.append(url)
            time.sleep(0.4)  # 让两个线程都撞上同一个在途请求
            return pages(url)

        results = {}

        def worker(name):
            state = forum.ForumState(self.root / "shared.sqlite")
            try:
                connector = forum.StackExchange(SOURCE, state, fetch=slow_fetch)
                results[name] = connector.collect("manual", now=NOW, run_id=f"run-{name}")
            except Exception as exc:  # 带回主线程断言
                results[name] = exc
            finally:
                state.close()

        threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertEqual(len(calls), 2, "两页各只应发出一个请求")
        for name in ("a", "b"):
            self.assertNotIsInstance(results[name], Exception), results[name]
            self.assertEqual((results[name]["members"], results[name]["requests"]), (4, 2))
        # 谁先占住谁发请求，另一个合用；合计至少一次来自共用
        self.assertGreaterEqual(results["a"]["cache_hits"] + results["b"]["cache_hits"], 1)
        state = forum.ForumState(self.root / "shared.sqlite")
        self.addCleanup(state.close)
        self.assertEqual(sorted(statuses(state)), ["cache_hit", "cache_hit", "ok", "ok"])
        self.assertFalse(any(state.inflight(hashlib.sha256(u.encode()).hexdigest()) for u in pages.urls))

    def test_quota_zero_stops_further_requests(self):
        # 第一页就报告额度用尽，且还有下一页：不得再发第二个请求
        drained = json.dumps({"items": [], "has_more": True, "quota_remaining": 0}).encode()
        connector = self.connector(pages=Pages({1: drained}))
        with self.assertRaises(forum.ForumError) as caught:
            connector.collect("manual", now=NOW, run_id="a")
        self.assertIn("quota_remaining=0", str(caught.exception))
        self.assertEqual(len(self.pages.urls), 1)
        self.assertEqual(statuses(connector.state), ["ok", "quota_exhausted"])
        self.clock.now = NOW + 120  # 下一次触发同样不请求
        with self.assertRaises(forum.ForumError):
            connector.collect("manual", run_id="b")
        self.assertEqual(len(self.pages.urls), 1)

    def test_identity_first_write_takes_the_write_lock_before_reading(self):
        """确定性：另一个连接持有写锁时，see_post 必须等锁，而不是先无锁地 SELECT。"""

        path = self.root / "identity.sqlite"
        first = forum.ForumState(path)
        self.addCleanup(first.close)
        blocker = forum.ForumState(path)
        self.addCleanup(blocker.close)
        blocker.conn.execute("BEGIN IMMEDIATE")  # 取得写锁并一直持有，不走会自动提交的 with
        done = threading.Event()
        outcome = {}

        def worker():
            state = forum.ForumState(path)
            try:
                outcome["first_time"] = state.see_post("s", 1, "u", observed_at="t", trigger="manual")
            except Exception as exc:
                outcome["error"] = exc
            finally:
                state.close()
                done.set()

        threading.Thread(target=worker, daemon=True).start()
        self.assertFalse(done.wait(0.5), "持有写锁期间不应完成：说明先取锁再查")
        self.assertTrue(blocker.conn.in_transaction, "阻断连接此刻仍持有写锁")
        blocker.conn.execute(
            "INSERT INTO forum_identity (site, post_id, link, first_seen_at, last_seen_at,"
            " first_trigger, sightings) VALUES ('s', 1, 'other', 't0', 't0', 'manual', 1)")
        blocker.conn.commit()  # 现在才放锁
        self.assertTrue(done.wait(10))
        self.assertNotIn("error", outcome)
        self.assertFalse(outcome["first_time"])  # 锁释放后读到对方已写入，判为「已见过」
        self.assertEqual(first.identity_counts(), {"total": 1, "max_sightings": 2})

    def test_many_connections_first_write_the_same_posts(self):
        """强并发：8 个连接同时首次写入同一批帖子，不重试、不报错，计数恰好等于写入次数。"""

        path = self.root / "many.sqlite"
        posts = [("a", 1), ("a", 2), ("b", 1)]
        for _round in range(5):
            cleaner = forum.ForumState(path)
            try:
                with cleaner.conn:
                    cleaner.conn.execute("DELETE FROM forum_identity")
            finally:
                cleaner.close()
            barrier = threading.Barrier(8)
            errors = []
            firsts = []

            def worker():
                state = forum.ForumState(path)
                try:
                    barrier.wait(10)
                    for key in posts:
                        if state.see_post(key[0], key[1], "u", observed_at="t", trigger="manual"):
                            firsts.append(key)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    state.close()

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            state = forum.ForumState(path)
            rows = state.conn.execute(
                "SELECT site, post_id, sightings FROM forum_identity ORDER BY site, post_id").fetchall()
            state.close()
            self.assertEqual(errors, [])
            self.assertEqual([tuple(r) for r in rows], [(s, p, 8) for s, p in posts])
            self.assertEqual(sorted(firsts), sorted(posts))  # 每条帖子恰好一次「首次见到」

    def test_same_site_inputs_do_not_share_cache_identity_or_quota(self):
        drained = json.dumps({"items": [], "has_more": False, "quota_remaining": 0}).encode()
        healthy = json.dumps({"items": [], "has_more": False, "quota_remaining": 7}).encode()
        # 同一站点名的两份输入：一份录制报额度耗尽，另一份不受影响，缓存也各管各的
        a_pages, b_pages = Pages({1: drained}), Pages({1: healthy})
        a = self.connector(pages=a_pages, name="a.sqlite")
        a.collect("manual", now=NOW, run_id="a")
        b = self.connector(pages=b_pages, name="b.sqlite")
        b.collect("manual", now=NOW, run_id="b")
        self.assertEqual((len(a_pages.urls), len(b_pages.urls)), (1, 1))
        self.assertEqual(b.state.quota_remaining(), 7)
        key = hashlib.sha256(b_pages.urls[0].encode()).hexdigest()
        self.assertNotEqual(a.state.cached(key, NOW, 60), healthy)
        self.assertEqual(b.state.cached(key, NOW, 60), healthy)

    def test_live_connections_share_backoff_and_quota_by_ip(self):
        api = forum.ForumState(self.root / "api.sqlite")
        self.addCleanup(api.close)
        second_page = json.loads((FIXTURES / "page-2.json").read_text())
        second_page.update(backoff=300, quota_remaining=0)
        first = self.connector(pages=Pages({2: json.dumps(second_page).encode()}), name="one.sqlite")
        first.api = api
        first.collect("manual", now=NOW, run_id="a")
        # 另一个站点、另一个缓存库，但同一个来源 IP：受同一 backoff 与额度约束
        other = self.connector({**SOURCE, "site": "othersite"}, name="two.sqlite")
        other.api = api
        self.clock.now = NOW + 61
        with self.assertRaises(forum.ForumError) as caught:
            other.collect("scheduled", run_id="b")
        self.assertIn("quota_remaining=0", str(caught.exception))
        self.assertEqual(self.pages.urls, [])
        self.assertEqual(statuses(other.state), ["quota_exhausted"])

    def test_quota_exhaustion_recovers_after_retry_interval(self):
        drained = json.dumps({"items": [], "has_more": False, "quota_remaining": 0}).encode()
        refreshed = json.dumps({"items": [], "has_more": False, "quota_remaining": 5}).encode()
        connector = self.connector(pages=Pages(queue=[{1: drained}, {1: refreshed}]))
        connector.collect("manual", now=NOW, run_id="a")  # 这次响应把额度记为 0
        self.clock.now = NOW + 899
        with self.assertRaises(forum.ForumError):
            connector.collect("manual", run_id="b")
        self.assertEqual(len(self.pages.urls), 1)
        self.clock.now = NOW + 901  # 到恢复时点，放行一次探测
        summary = connector.collect("scheduled", run_id="c")
        self.assertEqual(len(self.pages.urls), 2)
        self.assertEqual(summary["throttle"]["quota_remaining"], "5")
        self.clock.now = NOW + 905  # 额度回来后不再等待
        connector.collect("manual", run_id="d")
        self.assertEqual(len(self.pages.urls), 2)  # 同一天同一地址，命中缓存

    def test_posts_after_upper_bound_are_excluded_and_url_is_stable_within_a_day(self):
        late = json.loads((FIXTURES / "page-1.json").read_text())
        late["items"][0]["creation_date"] = int(NOW) + 3600
        connector = self.connector(pages=Pages({1: json.dumps(late).encode(), 2: EMPTY}))
        posts, stats = connector.fetch_window("manual", now=NOW, todate=int(NOW))
        self.assertNotIn(7001, [p["post_id"] for p in posts])
        self.assertEqual(stats["excluded_outside_window"], 1)
        self.assertEqual((stats["window_fromdate"], stats["window_todate"]), (forum._window_start(NOW, 30), int(NOW)))
        self.clock.now = NOW + 30
        again, _ = connector.fetch_window("scheduled", todate=int(NOW))
        self.assertEqual(len(self.pages.urls), 2)  # 上界按日分桶，同一天命中缓存
        self.assertEqual([p["post_id"] for p in again], [p["post_id"] for p in posts])

    def test_posts_before_lower_bound_are_excluded_like_network_responses(self):
        old = json.loads((FIXTURES / "page-1.json").read_text())
        old["items"][1]["creation_date"] = int(NOW) - 40 * 86_400  # 早于 30 天窗口的旧帖
        connector = self.connector(pages=Pages({1: json.dumps(old).encode(), 2: EMPTY}))
        posts, stats = connector.fetch_window("manual", now=NOW)
        self.assertNotIn(7002, [p["post_id"] for p in posts])
        self.assertEqual((stats["excluded_before_window"], stats["excluded_after_window"]), (1, 0))
        # 显式冻结的界同样两头都查
        posts, stats = connector.fetch_window("manual", now=NOW, fromdate=int(NOW) - 300, todate=int(NOW))
        self.assertEqual(stats["excluded_before_window"], 2)  # 22:15 之前发布的全在界外

    def test_title_only_change_is_a_separate_evidence_row(self):
        state = forum.ForumState(self.root / "synthetic.sqlite")
        self.addCleanup(state.close)
        posts, _ = self.connector().fetch_window("manual", now=NOW)
        renamed = deepcopy(posts)
        for post in renamed:
            if post["post_id"] == 7001:
                post["title"] = "Renamed, same body"
                post["version_sha256"] = forum.version_sha256(post)
        forum.freeze_batch(state, "run-1", posts, scout_id="s", version_id="v1", trigger="manual", observed_at="t")
        forum.freeze_batch(state, "run-2", renamed, scout_id="s", version_id="v2", trigger="manual", observed_at="t")
        rows = {r[0]: r for r in state.conn.execute(
            "SELECT release_id, title, raw_json FROM evidence WHERE ocid = 'synthetic:7001'")}
        self.assertEqual(len(rows), 2)
        original = next(p["title"] for p in posts if p["post_id"] == 7001)
        self.assertEqual(sorted(r[1] for r in rows.values()), sorted(["Renamed, same body", original]))
        self.assertEqual(len({r[2] for r in rows.values()}), 1)  # 正文没变

    def test_same_run_keeps_first_version_and_records_revision(self):
        state = forum.ForumState(self.root / "synthetic.sqlite")
        self.addCleanup(state.close)
        connector = self.connector()
        posts, _ = connector.fetch_window("manual", now=NOW)
        before = forum.freeze_batch(state, "run-1", posts, scout_id="s", version_id="v", trigger="manual", observed_at="t")
        edited = deepcopy(posts)
        edited[0]["title"] = "A later revision"
        edited[0]["body"] = "<p>changed</p>"
        edited[0]["body_sha256"] = "changed"
        after = forum.freeze_batch(state, "run-1", edited, scout_id="s", version_id="v", trigger="manual", observed_at="t2")
        self.assertEqual(after, before)
        self.assertEqual(len(forum.revisions(state, "run-1")), 1)
        self.assertEqual(forum.revisions(state, "run-1")[0]["seen_body_sha256"], "changed")
        self.assertEqual(forum.batch_members(state, "run-1")[0]["title"] != "A later revision", True)

    def test_quota_follows_actual_response(self):
        connector = self.connector()
        summary = connector.collect("manual", now=NOW, run_id="a")
        self.assertEqual(summary["throttle"]["quota_remaining"], "9997")
        self.assertEqual(summary["throttle"]["quota_max"], "10000")


# ---------------------------------------------------------------- ③ 失败响应不进缓存


class FailureTests(ForumCase):
    counter = 0

    def assert_never_cached(self, body, text, status):
        FailureTests.counter += 1
        pages = Pages({1: body})
        connector = self.connector(pages=pages, name=f"failure-{FailureTests.counter}.sqlite")
        for _ in range(2):
            with self.assertRaises(forum.ForumError) as caught:
                connector.collect("manual", now=NOW, run_id="a")
            self.assertIn(text, str(caught.exception))
            self.assertEqual(forum.batch_counts(connector.state, "a")["batch_sha256"], forum.batch_hash([]))
            self.clock.now += 120  # 即使过了缓存期也不能被当成命中缓存
        self.assertEqual(len(pages.urls), 2, "两次都应真的请求并失败")
        self.assertEqual(connector.state.cache_rows(), 0)
        self.assertFalse(connector.state.inflight(hashlib.sha256(pages.urls[0].encode()).hexdigest()))
        self.assertEqual(statuses(connector.state), [status] * 2)

    def test_api_error_is_not_cached(self):
        self.assert_never_cached(
            page([], error_id=502, error_name="throttle_violation", error_message="too many requests"),
            "502", "bad_response")

    def test_bad_json_is_not_cached(self):
        self.assert_never_cached(b"<html>not json</html>", "不是 JSON", "bad_response")

    def test_missing_or_invalid_items_is_not_cached(self):
        self.assert_never_cached(json.dumps({"quota_remaining": 5, "has_more": False}).encode(),
                                 "items", "bad_response")
        self.assert_never_cached(json.dumps({"items": {"a": 1}}).encode(), "items", "bad_response")
        self.assert_never_cached(json.dumps([1, 2]).encode(), "不是对象", "bad_response")

    def test_item_without_id_is_not_cached(self):
        self.assert_never_cached(json.dumps({"items": [{"title": "x"}]}).encode(),
                                 "question_id", "bad_response")

    def test_fetch_error_is_not_cached(self):
        self.assert_never_cached(forum.ForumError("HTTP 503"), "503", "fetch_error")

    def test_gzip_and_deflate_bodies(self):
        payload = json.dumps({"items": []}).encode()
        self.assertEqual(forum._decode(gzip.compress(payload)), payload)
        engine = zlib.compressobj(wbits=-15)
        self.assertEqual(forum._decode(engine.compress(payload) + engine.flush()), payload)
        self.assertEqual(forum._decode(zlib.compress(payload)), payload)
        self.assertEqual(forum._decode(payload), payload)  # 未压缩的原样返回
        broken = b"\x78\x9c" + b"broken"
        self.assertEqual(forum._decode(broken), broken)

    def test_http_get_refuses_non_api_addresses(self):
        with self.assertRaises(forum.ForumError):
            forum.http_get("https://example.invalid/2.3/questions")

    def test_request_url_shape(self):
        connector = self.connector()
        connector.collect("preview", now=NOW, run_id="a")
        self.assertTrue(self.pages.urls[0].startswith("https://api.stackexchange.com/2.3/questions?"))
        query = dict(part.split("=", 1) for part in self.pages.urls[0].split("?", 1)[1].split("&"))
        self.assertEqual(query["site"], "synthetic")
        self.assertEqual(query["sort"], "creation")
        self.assertEqual(query["filter"], "withbody")
        self.assertEqual(query["pagesize"], "2")
        # NOW 是 22:20 UTC；请求里的下界落到 30 天前那天的零点，上界取当日最后一秒
        self.assertEqual(int(query["fromdate"]), int(datetime(2023, 10, 15, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(int(query["todate"]), int(datetime(2023, 11, 15, tzinfo=timezone.utc).timestamp()) - 1)


# ---------------------------------------------------------------- 命令行


class CommandLineTests(ForumCase):
    def run_main(self, source, *extra):
        path = self.root / f"{source.get('mode')}-{source.get('purpose')}.json"
        path.write_text(json.dumps(source), encoding="utf-8")
        output = io.StringIO()
        argv = ["--source", str(path), "--state", str(self.root / "main.sqlite"), *extra]
        original = forum.http_get
        forum.http_get = Pages()
        try:
            with redirect_stdout(output):
                code = forum.main(argv)
        finally:
            forum.http_get = original
        return code, output.getvalue()

    def test_main_prints_counts_not_content_and_records(self):
        record = self.root / "records" / "runs.jsonl"
        # 固定窗口：按合成样本的演示日期冻结上下界
        code, text = self.run_main(SOURCE, "--trigger", "preview", "--record", str(record),
                                   "--window-from", "2023-10-15T00:00:00Z", "--window-to", "2023-11-14T23:00:00Z")
        self.assertEqual(code, 0)
        summary = json.loads(text)
        self.assertEqual((summary["status"], summary["members"], summary["matched"]), ("ok", 4, 2))
        self.assertEqual(summary["window_to"], "2023-11-14T23:00:00+00:00")
        self.assertNotIn("Synthetic Maker", text)
        self.assertNotIn("custom card", text)
        self.assertEqual(len(record.read_text(encoding="utf-8").splitlines()), 1)

    def test_main_exit_codes_for_blocked_and_unsupported(self):
        blocked, text = self.run_main({**SOURCE, "purpose": "forbidden"}, "--trigger", "manual")
        self.assertEqual((blocked, json.loads(text)["status"]), (4, "blocked"))
        unsupported, text = self.run_main({**SOURCE, "mode": "rss"}, "--trigger", "manual")
        self.assertEqual((unsupported, json.loads(text)["status"]), (3, "unsupported"))


if __name__ == "__main__":
    unittest.main()
