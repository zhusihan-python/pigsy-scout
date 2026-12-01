"""M1.2 在线采集验收：V1-ACCEPTANCE A2 与 M1.md 的 M1.2 行。

不访问网络。把 M1.1 录制样本按窗口切成页响应，形状照 2026-11-30 的实测结果拼出，
用 tests/online_faults.OfflinePages 代替发请求的环节。窗口与进度的计算、分页链接的
校验、失败后重启、事务边界都是真实代码路径，只有 HTTP 传输是模拟的。
真实来源的实测另行记录在 M1.md。

在仓库根目录运行：python3 -m unittest discover -s tests -v
所有数据库建在临时目录，不动 data/ 下的库。
"""

import base64
from copy import deepcopy
from datetime import datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from pigsy_scout import find_tender, harvest, store
import online_faults
from test_replay import EVIDENCE_COLUMNS, REAL_CONFIG, ROOT, cli_output, counts, query, schema_version

SAMPLE = json.loads((ROOT / "fixtures/fts-2026-11-30.json").read_text(encoding="utf-8"))
SAMPLE_KEYS = sorted((release["ocid"], release["id"]) for release in SAMPLE["releases"])
LONDON = ZoneInfo("Europe/London")
API = {
    "stages": "tender",
    "page_size": 4,
    "initial_from": "2026-11-27T08:00:00",
    "max_window_minutes": 480,
}
WHOLE_DAY = ("2026-11-27T08:00:00", "2026-11-27T16:00:00")  # 恰好装下样本的 10 条
MORNING = ("2026-11-27T08:00:00", "2026-11-27T12:00:00")  # 3 条
AFTERNOON = ("2026-11-27T12:00:00", "2026-11-27T16:00:00")  # 7 条
# 对比在线与回放入池结果时不取随运行变化的列
MAPPED_COLUMNS = (
    "source, ocid, release_id, release_date, license, buyer_id, buyer_name, tender_id,"
    " title, tender_status, amount, currency, tender_period_end, notice_url, raw_json"
)


def london_wall_clock(date_text: str) -> datetime:
    """release 的 date 是带时区的 ISO 时间，换成无时区的伦敦墙钟时间，与接口的筛选口径比较。"""

    return datetime.fromisoformat(date_text).astimezone(LONDON).replace(tzinfo=None)


def cursor_for(updated_from, updated_to, index):
    """按实测到的形状拼一个 cursor：base64(updatedFrom=…|updatedTo=…|nextCursor=…)。"""

    text = f"updatedFrom={updated_from}|updatedTo={updated_to}|nextCursor={764532 + index}"
    token = base64.b64encode(text.encode()).decode()
    assert re.fullmatch(r"[A-Za-z0-9=]{1,300}", token), token
    return token


def packages_for(windows, *, stages="tender", page_size=API["page_size"]):
    """把录制样本按窗口切成页响应，按页序返回 [{"url": 该页请求地址, "package": …}]。

    形状照实测：页内新的在前；package.uri 是该窗口第 1 页的地址，不含 cursor；
    links.next 带同一组窗口参数再加一个 cursor；末页没有 links。
    """

    pages = []
    for updated_from, updated_to in windows:
        start, end = find_tender.parse_time(updated_from), find_tender.parse_time(updated_to)
        releases = [
            release
            for release in SAMPLE["releases"]
            if start <= london_wall_clock(release["date"]) <= end
        ]
        count = max(1, -(-len(releases) // page_size))
        urls = [
            find_tender.page_url(
                stages=stages,
                updated_from=updated_from,
                updated_to=updated_to,
                limit=page_size,
                cursor=None if index == 0 else cursor_for(updated_from, updated_to, index),
            )
            for index in range(count)
        ]
        for index in range(count):
            chunk = releases[index * page_size : (index + 1) * page_size]
            package = {
                "uri": urls[0],
                "version": SAMPLE["version"],
                "publishedDate": chunk[0]["date"] if chunk else SAMPLE["publishedDate"],
                "publisher": SAMPLE["publisher"],
                "license": SAMPLE["license"],
                "publicationPolicy": SAMPLE["publicationPolicy"],
                "releases": chunk,
            }
            if index + 1 < count:
                package["links"] = {"next": urls[index + 1]}
            pages.append({"url": urls[index], "package": package})
    return pages


def evidence_keys(database):
    return sorted(query(database, "ocid, release_id", "evidence", "ocid, release_id"))


def fetched_keys(pages):
    """离线页响应里全部 release 的 (ocid, release_id)。"""
    return sorted(
        (release["ocid"], release["id"]) for page in pages for release in page["package"]["releases"]
    )


def progress(database):
    """返回进度表各行的（来源, 接口, 阶段, 已完成上界, 配置版本）；还没有这张表时返回 None。"""

    conn = sqlite3.connect(database)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'harvest_progress'"
        ).fetchone()
        if exists is None:
            return None
        return conn.execute(
            "SELECT connector, api, stages, updated_to, config_version FROM harvest_progress"
            " ORDER BY 1, 2, 3"
        ).fetchall()
    finally:
        conn.close()


class OnlineAcceptance(unittest.TestCase):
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
        real_get = harvest.http_get
        self.addCleanup(setattr, harvest, "http_get", real_get)

    def config(self, name="online.json", *, api=None, version="m1.2-online-test") -> str:
        content = {
            "version": version,
            "source": {"connector": "find_tender", "api": {**API, **(api or {})}},
            "database": "unused.sqlite",
        }
        path = self.tmp / name
        path.write_text(json.dumps(content), encoding="utf-8")
        return str(path)

    def served(self, pages, *argv, fail_on=None):
        """用离线页响应代替网络执行命令行，返回（退出码, 标准输出, 标准错误）。"""

        self.fake = online_faults.OfflinePages(pages, fail_on=fail_on)
        harvest.http_get = self.fake.get
        return cli_output(*argv)

    def run_ok(self, pages, *argv):
        code, out, err = self.served(pages, *argv)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def args(self, config, database, *extra):
        return ("--config", config, "--db", str(database), *extra)

    @staticmethod
    def manual(window):
        updated_from, updated_to = window
        return ("--from", updated_from, "--to", updated_to)

    def test_manual_window_walks_every_page_and_rerun_adds_nothing(self):
        database = self.tmp / "online.sqlite"
        config = self.config()
        pages = packages_for([WHOLE_DAY])
        base = self.args(config, database, *self.manual(WHOLE_DAY))

        out = self.run_ok(pages, "run", *base)
        self.assertIn(
            "请求 GET /api/1.0/ocdsReleasePackages?limit=4&stages=tender"
            "&updatedFrom=2026-11-27T08:00:00&updatedTo=2026-11-27T16:00:00",
            out,
        )
        self.assertIn("第 1 页　4 条　首 112723-2026　末 112624-2026　cursor -", out)
        self.assertIn("第 2 页　4 条　首 112584-2026　末 112512-2026　cursor ", out)
        self.assertIn("第 3 页　2 条　首 112445-2026　末 112379-2026　cursor ", out)
        self.assertIn("解析 10 条公告：新增 10 条，已存在 0 条", out)
        self.assertIn("当前 10 条流程 / 10 条证据", out)
        self.assertEqual(evidence_keys(database), SAMPLE_KEYS)
        self.assertIsNone(progress(database))  # 手动窗口不改动进度
        self.assertEqual(len(self.fake.requests), 3)

        out = self.run_ok(pages, "run", *base)  # 相同窗口再跑一次
        self.assertIn("解析 10 条公告：新增 0 条，已存在 10 条", out)
        self.assertIn("当前 10 条流程 / 10 条证据", out)
        self.assertEqual(evidence_keys(database), SAMPLE_KEYS)

        # 与回放同一批样本入池的结果逐字段相同；只有来源包链接、观察时间、配置版本不同
        replay = self.tmp / "replay.sqlite"
        self.run_ok([], "run", "--config", REAL_CONFIG, "--db", str(replay))
        self.assertEqual(
            query(database, MAPPED_COLUMNS, "evidence", "source, ocid, release_id"),
            query(replay, MAPPED_COLUMNS, "evidence", "source, ocid, release_id"),
        )

    def test_incremental_round_is_bounded_and_advances_only_after_the_last_page(self):
        database = self.tmp / "online.sqlite"
        config = self.config(api={"max_window_minutes": 240})
        base = self.args(config, database)
        pages = packages_for([MORNING, AFTERNOON, ("2026-11-27T16:00:00", "2026-11-27T20:00:00")])

        out = self.run_ok(pages, "run", *base)  # 第 1 轮：起点到 4 小时后，不跳到当前时间
        self.assertIn("窗口 2026-11-27T08:00:00 – 2026-11-27T12:00:00", out)
        self.assertIn("解析 3 条公告：新增 3 条，已存在 0 条", out)
        self.assertIn("进度　已完成时间上界 2026-11-27T12:00:00", out)
        self.assertEqual(
            progress(database), [("find_tender", find_tender.API_URL, "tender", "2026-11-27T12:00:00", "m1.2-online-test")]
        )

        self.run_ok(pages, "run", *base)  # 第 2 轮：从上界起，采 7 条、两页
        self.assertIn("updatedFrom=2026-11-27T12:00:00", self.fake.requests[0])
        self.assertEqual(len(self.fake.requests), 2)
        self.assertEqual(counts(database), (10, 10))

        out = self.run_ok(pages, "run", *base)  # 第 3 轮：空窗口走到末页，上界照样推进
        self.assertIn("第 1 页　0 条　首 -　末 -", out)
        self.assertIn("解析 0 条公告：新增 0 条，已存在 0 条", out)
        self.assertIn("进度　已完成时间上界 2026-11-27T20:00:00", out)
        self.assertEqual(counts(database), (10, 10))

    def test_second_page_failure_keeps_progress_and_restart_matches_an_uninterrupted_run(self):
        failed, clean = self.tmp / "failed.sqlite", self.tmp / "clean.sqlite"
        failed_args = self.args(self.config("failed.json"), failed)
        clean_args = self.args(self.config("clean.json"), clean)
        pages = packages_for([WHOLE_DAY])
        store.connect(failed).close()
        version = schema_version(failed)

        code, out, err = self.served(pages, "run", *failed_args, fail_on=2)  # 第 2 页请求失败
        self.assertEqual((code, out), (2, ""))
        self.assertIn("第 2 页请求失败：模拟第 2 个请求失败：HTTP 503", err)
        self.assertIn("进度未推进：该范围尚无已完成的时间上界", err)
        self.assertEqual(len(self.fake.requests), 2)  # 第 3 页没有请求
        self.assertEqual(counts(failed), (0, 0))  # 第 1 页已拿到，但一行都没留下
        self.assertIsNone(progress(failed))
        self.assertEqual(schema_version(failed), version)  # 失败的轮次没有写库

        out = self.run_ok(pages, "run", *failed_args)  # 重启：从同一起点重新采整个窗口
        self.assertIn("窗口 2026-11-27T08:00:00 – 2026-11-27T16:00:00", out)
        self.assertIn("解析 10 条公告：新增 10 条，已存在 0 条", out)
        self.assertEqual(len(self.fake.requests), 3)

        self.run_ok(pages, "run", *clean_args)  # 无失败对照        self.assertEqual(counts(failed), counts(clean))
        self.assertEqual(evidence_keys(failed), SAMPLE_KEYS)
        self.assertEqual(
            query(failed, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
            query(clean, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
        )
        self.assertEqual(progress(failed), progress(clean))

    def test_later_round_failure_keeps_the_previous_watermark_and_catches_up(self):
        failed, clean = self.tmp / "failed.sqlite", self.tmp / "clean.sqlite"
        failed_args = self.args(
            self.config("failed.json", api={"max_window_minutes": 240, "page_size": 2}), failed
        )
        clean_args = self.args(
            self.config("clean.json", api={"max_window_minutes": 240, "page_size": 2}), clean
        )
        pages = packages_for([MORNING, AFTERNOON], page_size=2)  # 2 页 + 4 页

        self.run_ok(pages, "run", *failed_args)  # 第 1 轮成功：3 条，上界 12:00
        version = schema_version(failed)
        code, out, err = self.served(pages, "run", *failed_args, fail_on=2)  # 第 2 轮第 2 页失败
        self.assertEqual((code, out), (2, ""))
        self.assertIn("第 2 页请求失败", err)
        self.assertIn("进度未推进：已完成时间上界 2026-11-27T12:00:00", err)
        self.assertEqual(len(self.fake.requests), 2)  # 第 2 轮的第 3 页没有请求
        self.assertEqual(counts(failed), (3, 3))  # 第 1 轮的证据原样保留，第 2 轮一行都没留下
        self.assertEqual(evidence_keys(failed), fetched_keys(pages[:2]))
        self.assertEqual(progress(failed)[0][3], "2026-11-27T12:00:00")
        self.assertEqual(schema_version(failed), version)

        out = self.run_ok(pages, "run", *failed_args)  # 重启：从 12:00 重新采第 2 轮，4 页
        self.assertIn("窗口 2026-11-27T12:00:00 – 2026-11-27T16:00:00", out)
        self.assertIn("解析 7 条公告：新增 7 条，已存在 0 条", out)
        self.assertEqual(len(self.fake.requests), 4)
        self.assertEqual(counts(failed), (10, 10))
        self.assertEqual(progress(failed)[0][3], "2026-11-27T16:00:00")

        self.run_ok(pages, "run", *clean_args)  # 无失败对照：两轮依次完成
        self.run_ok(pages, "run", *clean_args)
        self.assertEqual(
            query(failed, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
            query(clean, EVIDENCE_COLUMNS, "evidence", "source, ocid, release_id"),
        )
        self.assertEqual(progress(failed), progress(clean))
        self.assertEqual(fetched_keys(pages), SAMPLE_KEYS)

    def crash_on_commit(self, pages_file, config, database):
        """子进程里用离线页照常采集，到提交时进程直接退出（退出码 70）。"""

        return subprocess.run(
            [sys.executable, "-m", "tests.online_faults", "--pages", str(pages_file),
             "--crash-on-commit", "run", "--config", config, "--db", str(database)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def test_commit_crash_rolls_back_evidence_and_progress_together(self):
        database = self.tmp / "crash.sqlite"
        config = self.config(api={"max_window_minutes": 240, "page_size": 2})
        base = ("--config", config, "--db", str(database))
        pages = packages_for([MORNING, AFTERNOON], page_size=2)
        pages_file = self.tmp / "pages.json"
        pages_file.write_text(json.dumps(pages), encoding="utf-8")

        fresh = self.tmp / "fresh.sqlite"  # 新库的第一轮就在提交前中断：证据与进度表都不留下
        crash = self.crash_on_commit(pages_file, config, fresh)
        self.assertEqual(crash.returncode, 70, crash.stderr)
        self.assertEqual(counts(fresh), (0, 0))
        self.assertIsNone(progress(fresh))

        self.run_ok(pages, "run", *base)  # 第 1 个窗口正常完成
        self.assertEqual(counts(database), (3, 3))
        self.assertEqual(progress(database)[0][3], "2026-11-27T12:00:00")

        crash = self.crash_on_commit(pages_file, config, database)  # 第 2 个窗口 4 页都拿到，提交前退出
        self.assertEqual(crash.returncode, 70, crash.stderr)
        self.assertNotIn("当前", crash.stdout)  # 没走到汇总输出
        self.assertEqual(counts(database), (3, 3))  # 第 2 个窗口的证据没留下
        self.assertEqual(progress(database)[0][3], "2026-11-27T12:00:00")  # 上界也没推进

        self.run_ok(pages, "run", *base)  # 重试
        self.assertEqual(counts(database), (10, 10))
        self.assertEqual(evidence_keys(database), SAMPLE_KEYS)
        self.assertEqual(progress(database)[0][3], "2026-11-27T16:00:00")

    def test_records_on_the_shared_boundary_are_fetched_twice_and_counted_once(self):
        database = self.tmp / "overlap.sqlite"
        base = self.args(self.config(), database)
        boundary = "2026-11-27T12:58:27"  # 公告 112584-2026 的更新时间
        pages = packages_for([("2026-11-27T08:00:00", boundary), (boundary, "2026-11-27T16:00:00")])

        out = self.run_ok(pages, "run", *base, *self.manual(("2026-11-27T08:00:00", boundary)))
        self.assertIn("解析 6 条公告：新增 6 条，已存在 0 条", out)
        out = self.run_ok(pages, "run", *base, *self.manual((boundary, "2026-11-27T16:00:00")))
        self.assertIn("解析 5 条公告：新增 4 条，已存在 1 条", out)  # 边界上的 112584-2026 再次到达
        self.assertEqual(counts(database), (10, 10))
        self.assertEqual(evidence_keys(database), SAMPLE_KEYS)

    def test_next_link_must_be_the_same_query_on_the_official_https_origin(self):
        database = self.tmp / "links.sqlite"
        good = packages_for([WHOLE_DAY])
        real = good[1]["url"]
        cases = {
            "http": real.replace("https://", "http://"),
            "look-alike host": real.replace("gov.uk/", "gov.uk.evil.example/"),
            "other host": real.replace("www.find-tender.service.gov.uk", "find-tender.service.gov.uk"),
            "userinfo trick": real.replace(
                "https://www.find-tender.service.gov.uk/",
                "https://www.find-tender.service.gov.uk@evil.example/",
            ),
            "other port": real.replace("service.gov.uk/", "service.gov.uk:8443/"),
            "other path": real.replace("/ocdsReleasePackages", "/ocdsRecordPackages"),
            "relative": real[real.index("/api") :],
            "wider window": real.replace("updatedTo=2026-11-27T16:00:00", "updatedTo=2026-11-28T00:00:00"),
            "other stage": real.replace("stages=tender", "stages=award"),
            "no cursor": real[: real.index("&cursor=")],
            "extra parameter": real + "&foo=1",
            "duplicate parameter": real + "&updatedFrom=2026-11-27T08:00:00",
            "fragment": real + "#x",
            "not a string": 42,
            "empty": "",
        }
        for name, link in cases.items():
            with self.subTest(name):
                pages = deepcopy(good)
                pages[0]["package"]["links"]["next"] = link
                code, out, err = self.served(pages, "run", *self.args(self.config(), database))
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn("第 1 页的 next 链接不可用", err)
                self.assertEqual(len(self.fake.requests), 1)  # 不可用的链接没有被请求
        self.assertEqual(counts(database), (0, 0))
        self.assertIsNone(progress(database))

    def test_next_link_back_to_a_requested_page_is_an_error(self):
        database = self.tmp / "loop.sqlite"
        pages = packages_for([WHOLE_DAY])
        pages[1]["package"]["links"]["next"] = pages[1]["url"]

        code, out, err = self.served(pages, "run", *self.args(self.config(), database))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("第 3 页的 next 链接回到已请求过的地址", err)
        self.assertEqual(len(self.fake.requests), 2)
        self.assertEqual(counts(database), (0, 0))

    def test_failed_or_malformed_pages_fail_the_whole_round(self):
        database = self.tmp / "bad.sqlite"
        base = self.args(self.config(), database)
        pages = packages_for([WHOLE_DAY])
        broken = deepcopy(pages)
        broken[1]["package"] = b"<html>Service Unavailable</html>"
        wrong_version = deepcopy(pages)
        wrong_version[1]["package"]["version"] = "1.2"
        bad_release = deepcopy(pages)
        bad_release[1]["package"]["releases"][0]["date"] = "2026-11-27T12:58:27"  # 缺时区
        for name, pages, message in (
            ("HTTP error", pages, "第 2 页请求失败"),
            ("not JSON", broken, "第 2 页的响应不是合法 JSON"),
            ("not an object", [{"url": pages[0]["url"], "package": b"[]"}], "第 1 页的响应不是一个 JSON 对象"),
            ("wrong OCDS version", wrong_version, "OCDS 版本为 '1.2'"),
            ("bad release", bad_release, "第 1 条 release date 缺少时区"),
        ):
            with self.subTest(name):
                code, out, err = self.served(
                    pages, "run", *base, fail_on=2 if name == "HTTP error" else None
                )
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn(message, err)
                self.assertIn("进度未推进", err)
                self.assertEqual(counts(database), (0, 0))
                self.assertIsNone(progress(database))

    def test_http_failures_become_harvest_errors(self):
        url = find_tender.page_url(
            stages="tender", updated_from=WHOLE_DAY[0], updated_to=WHOLE_DAY[1], limit=4
        )
        real_open = harvest.open_url
        self.addCleanup(setattr, harvest, "open_url", real_open)

        def raising(exc):
            def open_(request, timeout):
                raise exc
            return open_

        for exc, text in (
            (urllib.error.HTTPError(url, 503, "Service Unavailable", {"Retry-After": "11"}, None),
             "HTTP 503（Retry-After 11）"),
            (urllib.error.HTTPError(url, 400, "Bad Request", {}, None), "HTTP 400"),
            (urllib.error.URLError(ConnectionResetError("Connection reset by peer")), "URLError"),
            (http.client.RemoteDisconnected("Remote end closed connection"), "RemoteDisconnected"),
            (TimeoutError("timed out"), "TimeoutError"),
        ):
            with self.subTest(text):
                harvest.open_url = raising(exc)
                with self.assertRaises(harvest.HarvestError) as caught:
                    harvest.http_get(url)
                self.assertIn(text, str(caught.exception))
                self.assertIn(url, str(caught.exception))
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()  # HTTPError 持有一个临时文件，不关会在回收时报 ResourceWarning

        requested = []
        harvest.open_url = lambda request, timeout: requested.append(request.full_url)
        for bad in (
            "http://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages",
            "https://evil.example/api/1.0/ocdsReleasePackages",
            "https://www.find-tender.service.gov.uk:8443/api/1.0/ocdsReleasePackages",
            "https://user@www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages",
            "http://127.0.0.1:8000/x",
        ):
            with self.subTest(bad):
                with self.assertRaises(harvest.HarvestError):
                    harvest.http_get(bad)
        self.assertEqual(requested, [])  # 非官方来源的地址根本不发出去

        request = urllib.request.Request(find_tender.API_URL)
        redirect = harvest.OfficialRedirect()
        kept = redirect.redirect_request(request, None, 302, "Found", {}, find_tender.API_URL)
        self.assertIsInstance(kept, urllib.request.Request)  # 留在官方来源的重定向可以跟随
        with self.assertRaises(harvest.HarvestError):
            redirect.redirect_request(request, None, 302, "Found", {}, "https://evil.example/")

    def test_progress_is_isolated_per_filter_scope_and_left_alone_by_replay(self):
        database = self.tmp / "scopes.sqlite"
        tender = self.args(self.config("tender.json", api={"max_window_minutes": 240}), database)
        award = self.args(self.config("award.json", api={"stages": "award", "max_window_minutes": 240}), database)
        pages = packages_for([MORNING, AFTERNOON]) + packages_for([MORNING, AFTERNOON], stages="award")
        tender_row = ("find_tender", find_tender.API_URL, "tender", "2026-11-27T12:00:00", "m1.2-online-test")
        award_row = ("find_tender", find_tender.API_URL, "award", "2026-11-27T12:00:00", "m1.2-online-test")
        version = "m1.2-online-test"

        self.run_ok(pages, "run", *tender)
        self.assertEqual(progress(database), [tender_row])
        self.run_ok(pages, "run", *award)  # 另一个筛选范围：从它自己的起点采，各记各的上界
        self.assertIn("stages=award", self.fake.requests[0])
        self.assertIn("updatedFrom=2026-11-27T08:00:00", self.fake.requests[0])
        self.assertEqual(progress(database), [award_row, tender_row])
        self.run_ok(pages, "run", *award)  # award 的第 2 轮从 12:00 起，tender 的上界不动
        self.assertIn("stages=award", self.fake.requests[0])
        self.assertIn("updatedFrom=2026-11-27T12:00:00", self.fake.requests[0])
        award_row = award_row[:3] + ("2026-11-27T16:00:00", version)
        self.assertEqual(progress(database), [award_row, tender_row])

        out = self.run_ok([], "run", "--config", REAL_CONFIG, "--db", str(database))  # 回放不碰进度
        self.assertIn("新增 0 条，已存在 10 条", out)
        self.assertEqual(progress(database), [award_row, tender_row])
        self.assertEqual(counts(database), (10, 10))

    def test_progress_follows_the_filter_scope_not_the_version_label(self):
        database = self.tmp / "version.sqlite"
        first = self.args(self.config("v1.json", api={"max_window_minutes": 240}), database)
        second = self.args(self.config("v2.json", api={"max_window_minutes": 240}, version="m1.2-online-test-2"), database)
        pages = packages_for([MORNING, AFTERNOON])

        self.run_ok(pages, "run", *first)
        self.run_ok(pages, "run", *second)  # 同一筛选范围换了版本号：接着已完成的下一段采
        self.assertIn("updatedFrom=2026-11-27T12:00:00", self.fake.requests[0])
        self.assertEqual(
            [(row[3], row[4]) for row in progress(database)], [("2026-11-27T16:00:00", "m1.2-online-test-2")]
        )

    def test_online_config_and_window_arguments_are_validated_before_touching_the_database(self):
        good = {
            "version": "v",
            "source": {"connector": "find_tender", "api": dict(API)},
            "database": "unused.sqlite",
        }

        def api(**changes):
            return {**good, "source": {**good["source"], "api": {**API, **changes}}}

        cases = {
            "both modes": {**good, "source": {**good["source"], "replay_file": "fixtures/replay/batch-1.json"}},
            "neither mode": {**good, "source": {"connector": "find_tender"}},
            "unknown api field": api(overlap_minutes=5),
            "missing api field": {**good, "source": {**good["source"], "api": {k: v for k, v in API.items() if k != "page_size"}}},
            "stages list": api(stages=["tender"]),
            "stages comma list": api(stages="planning,tender"),
            "unknown stage": api(stages="bogus"),
            "page_size zero": api(page_size=0),
            "page_size over 100": api(page_size=101),
            "page_size text": api(page_size="4"),
            "page_size bool": api(page_size=True),
            "initial_from with zone": api(initial_from="2026-11-27T08:00:00Z"),
            "initial_from not a date": api(initial_from="2026-13-40T08:00:00"),
            "initial_from not zero-padded": api(initial_from="2026-11-27T8:00:00"),
            "max_window zero": api(max_window_minutes=0),
            "max_window float": api(max_window_minutes=1.5),
        }
        for index, (name, content) in enumerate(cases.items()):
            with self.subTest(name):
                path = self.tmp / f"config-{index}.json"
                path.write_text(json.dumps(content), encoding="utf-8")
                database = self.tmp / f"db-{index}.sqlite"
                code, out, err = cli_output("run", "--config", str(path), "--db", str(database))
                self.assertEqual((code, out), (2, ""), err)
                self.assertTrue(err.startswith("错误："), err)
                self.assertFalse(database.exists())

        config = self.config()
        for index, extra in enumerate((
            ("--from", WHOLE_DAY[0]),
            ("--to", WHOLE_DAY[1]),
            ("--from", "2026-11-27T08:00", "--to", WHOLE_DAY[1]),
            ("--from", WHOLE_DAY[1], "--to", WHOLE_DAY[1]),
            ("--from", WHOLE_DAY[1], "--to", WHOLE_DAY[0]),
            ("--from", WHOLE_DAY[0], "--to", "2026-11-28T08:00:00"),  # 宽于 max_window_minutes=480
            ("--input", "fixtures/replay/batch-1.json"),
        )):
            with self.subTest(extra):
                database = self.tmp / f"arg-db-{index}.sqlite"
                code, out, err = self.served([], "run", *self.args(config, database), *extra)
                self.assertEqual((code, out), (2, ""), err)
                self.assertTrue(err.startswith("错误："), err)
                self.assertFalse(database.exists())
                self.assertEqual(self.fake.requests, [])

        database = self.tmp / "replay-with-window.sqlite"
        code, out, err = cli_output("run", "--config", REAL_CONFIG, "--db", str(database), *self.manual(WHOLE_DAY))
        self.assertEqual((code, out), (2, ""))  # --from / --to 只用于在线配置
        self.assertIn("只用于在线采集配置", err)
        self.assertFalse(database.exists())

    def test_next_window_and_empty_rounds(self):
        start = find_tender.parse_time(API["initial_from"])
        late = lambda hours: start + timedelta(hours=hours)
        self.assertEqual(
            harvest.next_window(None, initial_from=API["initial_from"], max_window_minutes=480, now=late(9 * 24)),
            ("2026-11-27T08:00:00", "2026-11-27T16:00:00"),  # 落后很多：一轮只采 max_window
        )
        self.assertEqual(
            harvest.next_window("2026-11-27T16:00:00", initial_from=API["initial_from"], max_window_minutes=480, now=late(17)),
            ("2026-11-27T16:00:00", "2026-11-28T00:00:00"),  # 已完成的上界优先于 initial_from
        )
        self.assertEqual(
            harvest.next_window(None, initial_from=API["initial_from"], max_window_minutes=480, now=late(1)),
            ("2026-11-27T08:00:00", "2026-11-27T09:00:00"),  # 快追上：到当前时间
        )
        for now in (start, start - timedelta(seconds=1)):
            self.assertIsNone(
                harvest.next_window(None, initial_from=API["initial_from"], max_window_minutes=480, now=now)
            )

        database = self.tmp / "empty.sqlite"
        out = self.run_ok([], "run", *self.args(self.config(api={"initial_from": "2999-01-01T00:00:00"}), database))
        self.assertIn("窗口为空：起点不早于当前时间", out)
        self.assertIn("本轮未发请求", out)
        self.assertIn("进度　该范围尚无已完成的时间上界", out)
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(counts(database), (0, 0))

        # 接口时间按伦敦墙钟：同一时刻在夏令时与 UTC 相差一小时
        self.assertEqual(
            datetime(2026, 7, 15, 15, 43, 25, tzinfo=ZoneInfo("UTC")).astimezone(LONDON).replace(tzinfo=None),
            datetime(2026, 7, 15, 16, 43, 25),
        )
        clock = datetime.now(LONDON).replace(tzinfo=None, microsecond=0)
        self.assertLessEqual(abs(harvest.source_now() - clock), timedelta(seconds=2))

    def test_progress_table_appears_only_when_an_online_round_commits(self):
        database = self.tmp / "old.sqlite"
        config = self.config()
        self.run_ok([], "run", "--config", REAL_CONFIG, "--db", str(database))  # M1.1 的回放入口建库
        version = schema_version(database)
        self.assertIsNone(progress(database))
        self.run_ok([], "list", "--config", REAL_CONFIG, "--db", str(database))
        self.assertEqual(schema_version(database), version)  # 读命令不建进度表
        code, out, err = self.served(packages_for([WHOLE_DAY]), "run", *self.args(config, database), fail_on=1)
        self.assertEqual((code, out), (2, ""))  # 失败的在线轮次不写库，也不建进度表
        self.assertEqual(schema_version(database), version)
        self.run_ok(packages_for([WHOLE_DAY]), "run", *self.args(config, database))
        self.assertEqual(progress(database)[0][3], "2026-11-27T16:00:00")
        self.assertEqual(counts(database), (10, 10))  # 与回放的是同一批 10 条


    def test_malformed_links_field_fails_the_whole_window_and_a_legal_last_page_completes(self):
        """Codex 复核 1：links 错型（空数组、空字符串、false、0）必须整窗失败，
        证据与进度一行不留；合法末页（没有 links）照常完成。"""
        database = self.tmp / "links-type.sqlite"
        base = self.args(self.config(), database)
        good = packages_for([WHOLE_DAY])  # 3 页；末页没有 links
        for name, links in (
            ("empty list", []),
            ("empty string", ""),
            ("false", False),
            ("zero", 0),
        ):
            with self.subTest(name):
                broken = deepcopy(good)
                broken[0]["package"]["links"] = links
                code, out, err = self.served(broken, "run", *base)
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn("第 1 页的 links 不是对象", err)
                self.assertIn("进度未推进", err)
                self.assertEqual(len(self.fake.requests), 1)  # 后面的页没有请求
                self.assertEqual(counts(database), (0, 0))
                self.assertIsNone(progress(database))

        out = self.run_ok(good, "run", *base)  # 合法末页：同样的窗口正常走完
        self.assertIn("解析 10 条公告：新增 10 条，已存在 0 条", out)
        self.assertEqual(evidence_keys(database), SAMPLE_KEYS)

    def test_concurrent_rounds_keep_the_farther_watermark_and_the_summary_reports_it(self):
        """Codex 复核 2：两个独立连接，长窗先提交、短窗后提交，进度与元数据
        保留较远的成功记录；运行摘要反映实际持久化的水位。"""
        database = self.tmp / "concurrent.sqlite"
        base = self.args(self.config("short.json", api={"max_window_minutes": 240}), database)
        pages = packages_for([MORNING])  # 短窗只装得下上午 3 条

        real_collect = harvest.collect
        self.addCleanup(setattr, harvest, "collect", real_collect)

        def collect_then_long_window_commits(*call_args, **call_kwargs):
            """采集返回后、短窗入池提交前，另一个独立连接先提交更远的上界。"""
            result = real_collect(*call_args, **call_kwargs)
            other = store.connect(str(database))
            try:
                other.execute("BEGIN")
                store.complete_window(
                    other, "find_tender", find_tender.API_URL, "tender",
                    updated_to="2026-11-27T16:00:00",
                    config_version="m1.2-far-window",
                    completed_at="2026-11-27T16:00:01Z",
                )
                other.commit()
            finally:
                other.close()
            return result

        harvest.collect = collect_then_long_window_commits
        out = self.run_ok(pages, "run", *base)  # 短窗 [08:00, 12:00] 后提交
        harvest.collect = real_collect

        self.assertIn("解析 3 条公告：新增 3 条，已存在 0 条", out)
        self.assertIn("进度　已完成时间上界 2026-11-27T16:00:00", out)  # 摘要输出持久化水位
        self.assertEqual(
            progress(database),
            [("find_tender", find_tender.API_URL, "tender", "2026-11-27T16:00:00", "m1.2-far-window")],
        )  # 较远的上界与其元数据保留，没有被短窗覆盖

        # 存储层双向：只前进、不回退
        forward = self.tmp / "forward.sqlite"
        first, second = store.connect(str(forward)), store.connect(str(forward))
        try:
            store.complete_window(
                first, "find_tender", find_tender.API_URL, "tender",
                updated_to="2026-11-27T10:00:00", config_version="v1", completed_at="T1",
            )
            first.commit()
            store.complete_window(
                second, "find_tender", find_tender.API_URL, "tender",
                updated_to="2026-11-27T12:00:00", config_version="v2", completed_at="T2",
            )
            second.commit()
            self.assertEqual(progress(forward)[0][3:], ("2026-11-27T12:00:00", "v2"))
            store.complete_window(
                second, "find_tender", find_tender.API_URL, "tender",
                updated_to="2026-11-27T09:00:00", config_version="v3", completed_at="T3",
            )
            second.commit()
            self.assertEqual(progress(forward)[0][3:], ("2026-11-27T12:00:00", "v2"))
        finally:
            first.close()
            second.close()

        # 下一轮从保留的远上界继续，不回采短窗以外的区间
        out = self.run_ok(packages_for([("2026-11-27T16:00:00", "2026-11-27T20:00:00")]), "run", *base)
        self.assertIn("updatedFrom=2026-11-27T16:00:00", self.fake.requests[0])


if __name__ == "__main__":
    unittest.main()
