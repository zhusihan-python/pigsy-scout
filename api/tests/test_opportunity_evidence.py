"""G2 D10 商机的证据数（A2）：从同一商机的全部发现记录汇集独立证据。

隔离可写工作台 + 合成回放包，零外联；样本与预期不对应任何真实买家。三个回放源共用同一个采购连接器。

钉住的规则：
- 采购线的证据单位是一条公告记录（OCID 下的一个 release）：取该商机全部发现记录冻结的证据，按
  (ocid, release_id) 去重，先发现的在前。同一公告被另一个来源登记、同一输入重跑，是同一份证据；
  更正公告是新 release，才是新证据。
- 列表的 evidence_count 与详情 evidence.items 的条数相同；读取时点之后才结束的运行不计入。
- 读取不写库；证据条目的字段不增不减。
- 运营输入线数的是输入文件里的信号数，不按公告记录计，保持原样。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api.opportunities import OpportunityCenter, _primary
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from pigsy_scout import find_tender, webfollow

LIST = "/api/v1/admin/opportunities"
ROUND = "round-d10"
NOTE = "模拟数据：G2 D10 证据计数回归用合成公告，不对应任何真实买家。"
EVIDENCE_FIELDS = {
    "source", "release_id", "role", "release_date", "observed_at", "title", "buyer_name", "notice_url", "lot_ids",
    "verified", "verify_status", "raw_sha256", "ocid", "candidate_id", "evidence_ref", "authorization_sha256",
    "candidate_sha256",
}


def _ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def release(ocid: str, release_id: str, date: str = "2026-10-30T09:00:00Z") -> dict:
    """一条合成的采购公告记录（OCDS 结构）：tender.id 是轮次，固定一个标段。"""

    return {
        "ocid": ocid, "id": release_id, "date": date, "tag": ["tender"],
        "buyer": {"id": "B-D10", "name": "合成买方 D10"},
        "tender": {
            "id": ROUND, "title": f"【合成】D10 需求 {ocid} {release_id}", "status": "active",
            "mainProcurementCategory": "goods",
            "classification": {"scheme": "CPV", "id": "30000000", "description": "合成分类"},
            "tenderPeriod": {"endDate": "2027-06-30T12:00:00Z"},
            "value": {"amount": 50000, "currency": "GBP"},
            "lots": [{"id": "LOT-1", "title": "标段 LOT-1"}],
            "items": [{"id": "item-0", "relatedLot": "LOT-1"}],
        },
    }


class OpportunityEvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-d10-evidence-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        cls.admin = cls.srv.app.state.admin
        cls.wb, cls.center, cls.fs = cls.admin.wb, cls.admin.opportunities, cls.admin.opportunities.fs
        cls.wb.extra_roots = (*cls.wb.extra_roots, cls.tmp)

        # 第一次运行：三条公告各一条记录，外加归并组用的一条
        # 各次运行的观察时刻依次错开：首次入池的那次发现才是确定的
        first = cls.run_source("d10-p1", [
            release("ocds-d10-same", "rel-d10-same-1"), release("ocds-d10-fix", "rel-d10-fix-1"),
            release("ocds-d10-inc", "rel-d10-inc-1"), release("ocds-d10-m-a", "rel-d10-m-a")], days=9)
        # 第二个来源登记了同一条公告（内容相同），另有归并组用的另一条
        cls.run_source("d10-p2", [
            release("ocds-d10-same", "rel-d10-same-1"), release("ocds-d10-m-b", "rel-d10-m-b")], days=8)
        # 同一个 Scout 把同一份输入再跑一次
        again = cls.wb.start_run(first["scout_id"], sync=True, observed_at=_ago(days=7))
        assert again["status"] == "succeeded", again.get("error_message")

        cls.before = {ocid: cls.detail(cls.one(ocid)["id"]) for ocid in ("ocds-d10-fix", "ocds-d10-inc")}
        cls.read_at = webfollow.utc_now()  # 新证据到来之前的读取时点
        time.sleep(1.1)  # 运行按结束时刻计入读取时点：留出一秒，保证下一次运行晚于 read_at

        # 新证据：一条更正公告，以及增量运行只带来新记录的公告
        cls.run_source("d10-p3", [
            release("ocds-d10-fix", "rel-d10-fix-1"),
            release("ocds-d10-fix", "rel-d10-fix-2", "2026-11-05T09:00:00Z"),
            release("ocds-d10-inc", "rel-d10-inc-2", "2026-11-05T09:00:00Z")], days=6)
        cls.fs.add_merge_group(
            [f"{find_tender.CONNECTOR}:ocds-d10-m-a", f"{find_tender.CONNECTOR}:ocds-d10-m-b"], note="D10 合成归并")

        # 运营输入线：同一份输入被两个 Scout 各采一次
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=1, creator=3)
        seed.register_simulated_sources(cls.wb, paths)
        for n in (1, 2):
            seed.run_scout(cls.wb, name=f"D10 博主 {n}", path_type="creator", source_id=seed.SIM_CREATOR_SOURCE)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    @classmethod
    def run_source(cls, source_id: str, releases: list[dict], *, days: int) -> dict:
        path = cls.tmp / "d10" / f"{source_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "uri": f"pigsy-scout://d10-simulated/{source_id}", "version": "1.1",
            "publishedDate": "2026-10-30T09:00:00Z", "publisher": {"name": "Pigsy Scout D10 合成样本（非真实来源）"},
            "releases": releases,
        }, ensure_ascii=False), encoding="utf-8")
        cls.wb.create_source(
            source_id=source_id, name=f"D10 合成回放源 {source_id}", connector=find_tender.CONNECTOR,
            access_mode="replay_file", description=NOTE, data_scope="合成 OCDS 公告（模拟）",
            auth_subject="合成样本（无真实授权）", allowed_purposes=["procurement_scouting"], usage_policy="allowed",
            auth_note=NOTE, rate_limit_per_hour=120, endpoint_or_path=str(path))
        return seed.run_scout(cls.wb, name=f"D10 {source_id}", path_type="procurement", source_id=source_id,
                              observed_at=_ago(days=days), evaluated_at=webfollow.utc_now())

    # ---------------------------------------------------------------- 读取辅助

    @classmethod
    def items(cls) -> list[dict]:
        status, body = cls.srv.req("GET", f"{LIST}?{urllib.parse.urlencode({'page_size': 100})}")
        assert status == 200, body
        return body["data"]["items"]

    @classmethod
    def by_ocid(cls, ocid: str) -> list[dict]:
        return [item for item in cls.items() if (item["item_key"] or "").startswith(f"{ocid}|")]

    @classmethod
    def one(cls, ocid: str) -> dict:
        """公告编号对应的那一条商机；列表的排序不作假设，也不接受多于一条。"""

        found = cls.by_ocid(ocid)
        assert len(found) == 1, f"{ocid} 应恰有一条商机，实得 {len(found)}"
        return found[0]

    @classmethod
    def detail(cls, opportunity_id: str) -> dict:
        status, body = cls.srv.req("GET", f"{LIST}/{opportunity_id}")
        assert status == 200, body
        return body["data"]

    def releases(self, detail: dict) -> list[str]:
        return [ev["release_id"] for ev in detail["evidence"]["items"]]

    def frozen_state(self) -> str:
        """运行记录（含冻结的条目与证据键）和池里的证据原文；读取前后应逐字相同。"""

        parts = []
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            parts += [repr(row) for row in conn.execute(
                "SELECT run_id, status, items_json, evidence_keys_json FROM runs ORDER BY run_id")]
        pools = {self.wb.get_run(item["batch_id"])["pool_db_path"] for item in self.items()}
        for pool in sorted(pool for pool in pools if Path(pool).is_file()):
            with contextlib.closing(sqlite3.connect(f"{Path(pool).as_uri()}?mode=ro", uri=True)) as conn:
                parts += [repr(row) for row in conn.execute(
                    "SELECT source, ocid, release_id, raw_json FROM evidence ORDER BY 1, 2, 3")]
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()

    # ---------------------------------------------------------------- 用例

    def test_same_release_from_second_source_and_rerun_counts_once(self):
        """同一公告被另一个来源登记、同一个 Scout 重跑：发现次数累加，证据仍是一条。"""

        item = self.one("ocds-d10-same")
        detail = self.detail(item["id"])
        self.assertEqual((item["discovery_count"], item["evidence_count"]), (3, 1))
        self.assertEqual(self.releases(detail), ["rel-d10-same-1"])
        self.assertEqual({d["source_id"] for d in detail["discoveries"]}, {"d10-p1", "d10-p2"})

    def test_new_release_in_later_run_is_new_evidence(self):
        """更正公告、增量运行只带来的新记录：证据数加一，商机 id 不变，详情列出两条。"""

        for ocid in ("ocds-d10-fix", "ocds-d10-inc"):
            with self.subTest(ocid=ocid):
                before = self.before[ocid]
                self.assertEqual((before["evidence_count"], len(before["evidence"]["items"])), (1, 1))
                item = self.one(ocid)
                detail = self.detail(item["id"])
                self.assertEqual(item["id"], before["id"])
                self.assertEqual(item["evidence_count"], 2)
                self.assertTrue(item["summary"].startswith("证据 2 条"), item["summary"])
                self.assertEqual(self.releases(detail), [f"rel-{ocid[5:]}-1", f"rel-{ocid[5:]}-2"])
                self.assertEqual({ev["ocid"] for ev in detail["evidence"]["items"]}, {ocid})
                self.assertTrue(all(ev["verified"] and ev["raw_sha256"] for ev in detail["evidence"]["items"]))
                self.assertEqual(len({d["batch_id"] for d in detail["discoveries"]}), item["discovery_count"])

    def test_read_point_excludes_later_run(self):
        """在新证据到来之前的时点读取，看不到之后那次运行带来的证据。"""

        oid = self.before["ocds-d10-fix"]["id"]
        earlier = self.center.detail(oid, as_of=self.read_at)
        now = self.center.detail(oid, as_of=webfollow.utc_now())
        self.assertEqual((earlier["evidence_count"], self.releases(earlier)), (1, ["rel-d10-fix-1"]))
        self.assertEqual((now["evidence_count"], self.releases(now)), (2, ["rel-d10-fix-1", "rel-d10-fix-2"]))

    def test_merged_portals_count_each_notice(self):
        """归并组把两个门户的公告合成一条商机：两份公告各是一条证据。

        两个门户的公告是否算互相转载，现行数据里没有标记，这里钉的是「按公告记录计」的口径，待产品裁定。"""

        self.assertEqual(self.by_ocid("ocds-d10-m-b"), [])
        item = self.one("ocds-d10-m-a")
        detail = self.detail(item["id"])
        self.assertEqual(item["discovery_count"], 3)
        self.assertEqual((item["evidence_count"], len(detail["evidence"]["items"])), (2, 2))
        self.assertEqual({ev["ocid"] for ev in detail["evidence"]["items"]}, {"ocds-d10-m-a", "ocds-d10-m-b"})

    def test_list_count_matches_detail_for_procurement(self):
        for item in self.items():
            if item["path_type"] == "procurement":
                with self.subTest(item_key=item["item_key"]):
                    detail = self.detail(item["id"])
                    self.assertEqual(item["evidence_count"], len(detail["evidence"]["items"]))

    def test_evidence_items_keep_contract_fields(self):
        for item in self.items():
            if item["path_type"] == "procurement":
                for ev in self.detail(item["id"])["evidence"]["items"]:
                    self.assertEqual(set(ev), EVIDENCE_FIELDS)

    def test_reading_does_not_write(self):
        before = self.frozen_state()
        for item in self.items():
            self.detail(item["id"])
        self.assertEqual(self.frozen_state(), before)

    def test_list_identity_is_the_frozen_evidence_the_domain_reader_returns(self):
        """列表计数只读运行记录里冻结的证据键，不读池库；筛出的须与领域层 get_run_evidence 读出的是同一批。"""

        snap = self.center._snapshot(webfollow.utc_now())
        checked = 0
        for row in snap.rows:
            if self.center._path_type(_primary(row)) != "procurement":
                continue
            for discovery in row["discoveries"]:
                run = self.center._run(snap, discovery["run_id"])
                expected = {(ev["ocid"], ev["release_id"]) for ev in self.wb.get_run_evidence(
                    discovery["run_id"], item_key=discovery["item_key"])}
                self.assertEqual(set(OpportunityCenter._frozen_keys(run, discovery)), expected)
                checked += 1
        self.assertGreaterEqual(checked, 8)

    def test_creator_line_keeps_signal_count(self):
        """运营输入线：证据数是首次入池那次运行的信号数，证据块是那一次发现的授权原件；重复采集不叠加。"""

        items = [item for item in self.items() if item["path_type"] == "creator"]
        self.assertEqual(len(items), 3)
        for item in items:
            with self.subTest(item_key=item["item_key"]):
                run_item = next(it for it in self.wb.get_run(item["batch_id"])["items"]
                                if it["item_key"] == item["item_key"])
                self.assertEqual(item["discovery_count"], 2)
                self.assertEqual(item["evidence_count"], run_item["evidence_count"])
                detail = self.detail(item["id"])
                self.assertEqual([ev["candidate_id"] for ev in detail["evidence"]["items"]], [item["item_key"]])


if __name__ == "__main__":
    unittest.main()
