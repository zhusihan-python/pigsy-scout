"""M6-A 资源中心（供应商）的真实 HTTP 验收：隔离可写工作台 + 录制 fixtures + 明确标注的模拟补量，零外联。

覆盖完成标准第 2 条：建档 / 详情 / 列表与稳定分页、编辑与版本冲突、改名保留曾用名与别名、
重复（同键重放、同键不同内容、同名不同键）与并发（同键并发只执行一次、同名并发只建档一家、同版本并发编辑、
并发关联同一报价）、越权（非回环 Host、跨站、缺 CSRF、非 JSON、未配置管理时读写 503、M3 与演示不透出档案）、
跨商机与跨库（商机 / 任务 / 事件不一致拒写且不留痕、非报价事件、数据类别不一致、别库的 id）、
报价关联与联系记录前后两项业务指标的输入不变、未来联系时间与非法输入、错误与日志不泄露联系方式和路径、持久化。
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import logging
import sqlite3
import threading
import unittest
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path

from api import admin as admin_mod
from api.tests import replay_seed as seed
from api.tests.support import running
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_opportunities import LIST as OPP_LIST, SeededCase, _ago
from pigsy_scout import validation

BASE = "/api/v1/admin/suppliers"
SIM_SUPPLIER = "模拟供应商"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _fingerprint(db_path: Path) -> str:
    """验证任务与验证事件两张表的逐行摘要：报价关联与联系记录都不得改动它们。"""

    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute("SELECT * FROM validation_tasks ORDER BY task_id").fetchall()
        rows += conn.execute("SELECT * FROM validation_events ORDER BY event_seq").fetchall()
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


@contextlib.contextmanager
def _captured_logs():
    """收集这段时间里服务线程写出的全部日志（含异常栈）：根 logger 与 uvicorn 的三个 logger。"""
    captured: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(self.format(record))

    handler = Capture(level=logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    loggers = [logging.getLogger(name) for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access")]
    for logger in loggers:
        logger.addHandler(handler)
    try:
        yield captured
    finally:
        for logger in loggers:
            logger.removeHandler(handler)


def _secrets() -> dict:
    """一组同时像邮箱、电话、本机路径和密钥的探针；每次调用都不同，断言不会撞上别的数据。"""
    tag = uuid.uuid4().hex[:8]
    return {"email": f"leak-{tag}@example.com", "phone": f"1{uuid.uuid4().int % 10_000_000_000:010d}",
            "path": f"/Users/leak-{tag}/secret.pdf", "key": f"sk-live-{tag}{tag}"}


class SupplierCase(SeededCase):
    """在 M5 造数之上，再经既有业务层预置四个带报价事件的验证任务。"""

    procurement = 20
    creator = 8
    prefix = "pigsy-m6-test-"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin_config = make_admin_config(cls.tmp)  # 同一文件重写一遍同样内容：供重启用例保留路径

    @classmethod
    def seed(cls) -> None:
        super().seed()
        run_ids = [run["run_id"] for run in cls.runs.values()]
        used: set = set()
        cls.fixtures: dict = {}

        def task_for(name: str, path_type: str) -> dict:
            run_id, item = seed.pick_openable(cls.fs, run_ids, path_type, used)
            used.add(item)
            cls.fixtures[name] = {"run_id": run_id, "item_key": item, "task": seed.open_task(cls.fs, run_id, item)}
            return cls.fixtures[name]["task"]

        # 路径 A：买家已确认，模拟供应商有一条字段齐全的有效报价
        task = task_for("a", "procurement")
        payer = task["payer_keys_list"][0]
        cls.fixtures["a"]["confirmation"] = seed.record_event(cls.fs, task, "buyer_confirmation", organization=payer,
                                                              spec="规格 A", quantity=120)
        cls.fixtures["a"]["event"] = seed.record_event(
            cls.fs, task, "quote", supplier=SIM_SUPPLIER, spec="规格 A", quantity=120, unit_price=9.5, currency="USD",
            delivery_terms="FOB", moq=100, valid_until=_ago(days=-30), note="含包装")
        # 路径 B：买家已确认，同一模拟供应商给的是数量区间
        task = task_for("b", "creator")
        payer = task["payer_keys_list"][0]
        cls.fixtures["b"]["confirmation"] = seed.record_event(cls.fs, task, "buyer_confirmation", organization=payer,
                                                              spec="规格 B", quantity=80)
        cls.fixtures["b"]["event"] = seed.record_event(
            cls.fs, task, "quote", supplier=SIM_SUPPLIER, spec="规格 B", quantity_low=50, quantity_high=200,
            unit_price=9.5, currency="USD")
        # legacy：报价登记在一家供应商的曾用名下，且缺价格、币种、交付与有效期（未知值保留未知）
        task = task_for("legacy", "procurement")
        cls.fixtures["legacy"]["event"] = seed.record_event(cls.fs, task, "quote", supplier="华南精密模型厂",
                                                             spec="手板模型 ×3", quantity=300)
        # unknown：报价来自没有建档的供应方；任务尚无任何联系
        task = task_for("unknown", "creator")
        cls.fixtures["unknown"]["event"] = seed.record_event(
            cls.fs, task, "quote", supplier="未建档供应方（联调）", spec="定制钥匙扣", quantity=500, unit_price=2.4,
            currency="CNY", delivery_terms="EXW")
        # sparse：另一条缺价格、币种、交付与有效期的报价（未知值保留未知），供应方另有档案
        task = task_for("sparse", "procurement")
        cls.fixtures["sparse"]["event"] = seed.record_event(cls.fs, task, "quote", supplier="义乌创想工艺品",
                                                             spec="收纳袋 ×2", quantity=1000)
        for fixture in cls.fixtures.values():
            events = {e["event_id"]: e for e in cls.fs.get_task_detail(fixture["task"]["task_id"])["events"]}
            for name in ("event", "confirmation"):
                if name in fixture:
                    fixture[name] = events[fixture[name]["event_id"]]  # 业务层只回 event_id：这里换成完整事件
            fixture["detail"] = cls.opportunity_of(fixture["run_id"], fixture["item_key"])
            fixture["opportunity_id"] = fixture["detail"]["id"]

    @classmethod
    def opportunity_of(cls, run_id: str, item_key: str) -> dict:
        """运行条目所属的商机详情。同一需求被发现多次时它不一定是商机的首次入池条目，
        所以按 W4 的枚举（商机的全部发现）找，而不是在列表的 item_key 上找。"""
        snap = cls.center._snapshot(admin_mod.read_time())
        for row in snap.rows:
            if any(d["run_id"] == run_id and d["item_key"] == item_key for d in row["discoveries"]):
                return cls.center.detail(cls.center.opportunity_id(row["data_class"], row["lead_key"]))
        raise LookupError(f"商机中心没有发现过条目 {item_key}")

    # ---------------------------------------------------------------- HTTP 辅助

    @classmethod
    def list_data(cls, **params) -> dict:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        status, body = cls.get(f"{BASE}?{query}")
        assert status == 200, body
        return body["data"]

    @classmethod
    def post(cls, path: str, body: dict) -> tuple[int, dict]:
        return cls.srv.req("POST", path, body)

    @classmethod
    def get_supplier(cls, supplier_id: str) -> tuple[int, dict]:
        return cls.get(f"{BASE}/{supplier_id}")

    def create_body(self, name="模拟供应商", key=None, **fields) -> dict:
        return {"name": name, "category": "包装", "region": "深圳", "contact_person": "王工",
                "contact_method": "li-probe@example.com", "notes": "联调用", "idempotency_key": key or _key("create"),
                "operator": "测试操作人", **fields}

    def create(self, name="模拟供应商", key=None, **fields) -> tuple[int, dict]:
        return self.post(BASE, self.create_body(name, key, **fields))

    def created(self, name="模拟供应商", **fields) -> dict:
        status, body = self.create(name, **fields)
        self.assertEqual(status, 200, body)
        return body["data"]["supplier"]

    def existing(self, name: str) -> dict:
        """之前用例已建档的供应商：取当前详情（版本以它为准）。"""
        sid = next(i["supplier_id"] for i in self.list_data(q=name, page_size=100)["items"] if i["name"] == name)
        status, body = self.get_supplier(sid)
        self.assertEqual(status, 200, body)
        return body["data"]

    def edit_body(self, supplier: dict, key=None, **fields) -> dict:
        return {"expected_version": supplier["version"], "idempotency_key": key or _key("edit"),
                "operator": "测试操作人", **{k: supplier[k] for k in ("name", "category", "region", "contact_person",
                                                                     "contact_method", "notes")}, **fields}

    def contact_body(self, version=1, key=None, **fields) -> dict:
        return {"expected_version": version, "idempotency_key": key or _key("contact"), "operator": "测试操作人",
                "method": "email", "result": "已发送询价，等待回复", "evidence_ref": "邮件 #1001",
                "at": _ago(hours=2), **fields}

    def link_body(self, fixture: dict, version=1, key=None, **override) -> dict:
        return {"expected_version": version, "idempotency_key": key or _key("link"), "operator": "测试操作人",
                "opportunity_id": fixture["opportunity_id"], "task_id": fixture["task"]["task_id"],
                "event_id": fixture["event"]["event_id"], **override}

    def writes_for(self, supplier_id: str) -> list:
        """该供应商建档之后的写入登记（建档那一行不算：它总是先于这些用例存在）。"""
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            return conn.execute("SELECT scope, idem_key, kind FROM admin_supplier_writes WHERE supplier_id = ?"
                                " AND kind != 'create'", (supplier_id,)).fetchall()


class CrudTest(SupplierCase):
    def test_create_list_detail_round_trip(self):
        supplier = self.created("Acme 包装")
        sid = supplier["supplier_id"]
        self.assertRegex(sid, r"^sup-[0-9a-f]{12}$")
        self.assertEqual((supplier["version"], supplier["contact_count"], supplier["quote_count"]), (1, 0, 0))
        self.assertEqual((supplier["contacts"], supplier["quotes"], supplier["also_known_as"]), ([], [], []))
        status, body = self.get_supplier(sid)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"], supplier)
        status, body = self.get(f"{BASE}?q=ACME")
        self.assertEqual([item["supplier_id"] for item in body["data"]["items"]], [sid])
        self.assertEqual((body["data"]["total"], body["data"]["sort"], body["data"]["order"]), (1, "name", "asc"))
        for key in ("notes", "also_known_as", "contacts", "quotes"):
            self.assertNotIn(key, body["data"]["items"][0])

    def test_blank_overlong_unknown_fields_and_wrong_shapes_rejected(self):
        for field, value in (("name", "   "), ("operator", ""), ("category", "x" * 101), ("contact_method", "m" * 201),
                             ("notes", "n" * 2001), ("password", "hunter2"), ("region", 5)):
            with self.subTest(field=field, value=value):
                status, body = self.create(**{"name": "非法输入探针", field: value})
                self.assertEqual(status, 422, body)
                self.assertEqual(body["error"]["code"], "invalid_parameter")
                self.assertNotIn("hunter2", json.dumps(body, ensure_ascii=False))
        status, body = self.post(BASE, ["not", "an", "object"])
        self.assertEqual(status, 422, body)
        status, body = self.get_supplier("sup-does-not-exist")
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        self.assertEqual(self.list_data(q="非法输入探针")["items"], [])

    def test_edit_replaces_profile_and_stale_version_conflicts(self):
        supplier = self.created("编辑探针")
        sid = supplier["supplier_id"]
        status, body = self.post(f"{BASE}/{sid}", self.edit_body(
            supplier, name="  编辑探针（新版）  ", category="  电子  ", region=None, notes="改过了"))
        self.assertEqual(status, 200, body)
        after = body["data"]["supplier"]
        self.assertEqual((after["name"], after["category"], after["region"], after["notes"]),
                         ("编辑探针（新版）", "电子", None, "改过了"))
        self.assertEqual((after["version"], after["supplier_id"]), (2, sid))
        self.assertEqual((body["data"]["write"]["kind"], body["data"]["write"]["replayed"],
                          body["data"]["write"]["target_id"]), ("edit", False, None))
        status, body = self.post(f"{BASE}/{sid}", self.edit_body(supplier, notes="过期版本"))
        self.assertEqual((status, body["error"]["code"]), (409, "version_conflict"))
        missing = self.edit_body(after, notes="缺版本")
        del missing["expected_version"]
        status, body = self.post(f"{BASE}/{sid}", missing)
        self.assertEqual(status, 422, body)
        status, body = self.post(f"{BASE}/sup-000000000000", self.edit_body(after))
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["notes"]), (2, "改过了"))

    def test_rename_keeps_former_name_and_aliases_only_grow(self):
        supplier = self.created("华南精密模型厂")
        sid = supplier["supplier_id"]
        status, body = self.post(f"{BASE}/{sid}", self.edit_body(
            supplier, name="华南精密模型（东莞）有限公司", add_also_known_as=[" 华南精密模型厂 ", "华南手板"]))
        self.assertEqual(status, 200, body)
        after = body["data"]["supplier"]
        self.assertEqual(after["name"], "华南精密模型（东莞）有限公司")
        self.assertEqual(after["also_known_as"], ["华南精密模型厂", "华南手板"])  # 曾用名自动保留，重复项不追加
        status, body = self.create("华南精密模型厂")
        self.assertEqual((status, body["error"]["code"]), (409, "duplicate_supplier"))
        self.assertIn(sid, body["error"]["message"])
        other = self.created("别家探针")
        status, body = self.post(f"{BASE}/{other['supplier_id']}", self.edit_body(other, add_also_known_as=["华南手板"]))
        self.assertEqual((status, body["error"]["code"]), (409, "name_taken"))
        status, body = self.post(f"{BASE}/{sid}", self.edit_body(after, add_also_known_as=["   "]))
        self.assertEqual(status, 422, body)
        # 改回曾用名：曾用名成为现名，后来的名字转为别名；别名一个不少
        status, body = self.post(f"{BASE}/{sid}", self.edit_body(after, name="华南精密模型厂"))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["supplier"]["also_known_as"], ["华南精密模型（东莞）有限公司", "华南手板"])
        self.assertEqual(body["data"]["supplier"]["version"], 3)

    def test_similar_suppliers_are_hinted_never_merged(self):
        first = self.created("相似探针")
        status, body = self.create("相似探针（深圳）")
        self.assertEqual(status, 200, body)
        second = body["data"]["supplier"]
        self.assertEqual([s["supplier_id"] for s in body["data"]["similar"]], [first["supplier_id"]])
        status, body = self.create("相似探针（上海）")
        self.assertEqual(status, 200, body)
        third = body["data"]["supplier"]
        self.assertEqual([s["supplier_id"] for s in body["data"]["similar"]], [first["supplier_id"], second["supplier_id"]])
        self.assertEqual(len({first["supplier_id"], second["supplier_id"], third["supplier_id"]}), 3)
        items = self.list_data(q="相似探针")["items"]
        self.assertEqual([i["name"] for i in items], ["相似探针", "相似探针（上海）", "相似探针（深圳）"])


class DuplicateAndConcurrencyTest(SupplierCase):
    def _parallel(self, calls: list) -> list:
        outcomes, start = [], threading.Barrier(len(calls))

        def run(call):
            start.wait()
            outcomes.append(call())

        threads = [threading.Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        return outcomes

    def test_same_key_replays_and_different_payload_conflicts(self):
        payload = self.create_body("重放探针", key="replay-key")
        status, first = self.post(BASE, payload)
        status2, second = self.post(BASE, payload)
        self.assertEqual((status, status2), (200, 200), (first, second))
        self.assertEqual((first["data"]["write"]["replayed"], second["data"]["write"]["replayed"]), (False, True))
        self.assertEqual(first["data"]["write"]["record_id"], second["data"]["write"]["record_id"])
        self.assertEqual(first["data"]["supplier"]["supplier_id"], second["data"]["supplier"]["supplier_id"])
        status, body = self.post(BASE, {**payload, "notes": "改了内容"})
        self.assertEqual((status, body["error"]["code"]), (409, "idempotency_payload_mismatch"))
        self.assertEqual(len(self.list_data(q="重放探针")["items"]), 1)

    def test_same_name_under_another_key_is_rejected(self):
        first = self.created("Same Name Co")
        for variant in ("same  name co", " SAME NAME CO ", "Ｓａｍｅ　Ｎａｍｅ　Ｃｏ"):  # 多余空白、大小写、全角字母
            with self.subTest(variant=variant):
                status, body = self.create(variant)
                self.assertEqual((status, body["error"]["code"]), (409, "duplicate_supplier"))
                self.assertIn(first["supplier_id"], body["error"]["message"])
        self.assertEqual(len(self.list_data(q="same name co")["items"]), 1)

    def test_concurrent_same_key_creates_once(self):
        payload = self.create_body("并发同键探针", key="concurrent-key")
        outcomes = self._parallel([lambda: self.post(BASE, payload) for _ in range(8)])
        self.assertEqual([status for status, _ in outcomes], [200] * 8, outcomes)
        self.assertEqual(len({body["data"]["supplier"]["supplier_id"] for _, body in outcomes}), 1)
        self.assertEqual(sorted(body["data"]["write"]["replayed"] for _, body in outcomes), [False] + [True] * 7)
        self.assertEqual(len(self.list_data(q="并发同键探针")["items"]), 1)

    def test_concurrent_same_name_different_keys_creates_one(self):
        def attempt(n):
            return self.create("并发同名探针", key=f"same-name-{n}")

        outcomes = self._parallel([lambda n=n: attempt(n) for n in range(8)])
        self.assertEqual(sorted(status for status, _ in outcomes), [200] + [409] * 7, outcomes)
        self.assertEqual({body["error"]["code"] for status, body in outcomes if status == 409}, {"duplicate_supplier"})
        self.assertEqual(len(self.list_data(q="并发同名探针")["items"]), 1)

    def test_concurrent_edits_on_one_version_have_single_winner(self):
        supplier = self.created("并发编辑探针")
        sid = supplier["supplier_id"]
        outcomes = self._parallel([lambda n=n: self.post(
            f"{BASE}/{sid}", self.edit_body(supplier, key=f"edit-{n}", notes=f"第 {n} 份修改")) for n in range(6)])
        self.assertEqual(sorted(status for status, _ in outcomes), [200] + [409] * 5, outcomes)
        self.assertEqual({body["error"]["code"] for status, body in outcomes if status == 409}, {"version_conflict"})
        status, body = self.get_supplier(sid)
        self.assertEqual(body["data"]["version"], 2)
        self.assertRegex(body["data"]["notes"], r"^第 \d 份修改$")

    def test_concurrent_links_of_one_quote_leave_one_link(self):
        supplier = self.created()
        sid = supplier["supplier_id"]
        fixture = self.fixtures["a"]
        outcomes = self._parallel([lambda n=n: self.post(
            f"{BASE}/{sid}/quotes", self.link_body(fixture, key=f"link-{n}")) for n in range(6)])
        self.assertEqual(sorted(status for status, _ in outcomes), [200] + [409] * 5, outcomes)
        self.assertTrue({body["error"]["code"] for status, body in outcomes if status == 409}
                        <= {"quote_already_linked", "version_conflict"})
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["quote_count"], len(body["data"]["quotes"])), (1, 1))
        self.assertEqual(body["data"]["version"], 2)

    def test_failed_writes_leave_no_trace_and_the_key_is_reusable(self):
        supplier = self.created("回滚探针")
        sid = supplier["supplier_id"]
        key = "retry-after-fix"
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(key=key, at=_ago(hours=-5)))
        self.assertEqual((status, body["error"]["code"]), (422, "future_contact_time"))
        status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(self.fixtures["unknown"], key=key))
        self.assertEqual((status, body["error"]["code"]), (422, "supplier_mismatch"))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["contact_count"], body["data"]["quote_count"]), (1, 0, 0))
        self.assertEqual(self.writes_for(sid), [])
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(key=key))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["write"]["replayed"], False)


class QuoteLinkTest(SupplierCase):
    def assert_untouched(self, opportunity_id: str, before: dict, before_fingerprint: str) -> None:
        after = self.detail(opportunity_id)
        for key in ("version", "status", "progress", "validation", "timeline", "metrics_reason", "actions"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(_fingerprint(self.wb.db_path), before_fingerprint)

    def test_link_returns_quote_view_and_leaves_metrics_inputs_untouched(self):
        supplier = self.created()
        sid = supplier["supplier_id"]
        fixture = self.fixtures["a"]
        before, fingerprint = self.detail(fixture["opportunity_id"]), _fingerprint(self.wb.db_path)
        status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(fixture))
        self.assertEqual(status, 200, body)
        write, after = body["data"]["write"], body["data"]["supplier"]
        self.assertEqual((write["kind"], write["replayed"], write["operator"]), ("quote_link", False, "测试操作人"))
        self.assertEqual((after["version"], after["quote_count"], len(after["quotes"])), (2, 1, 1))
        quote = after["quotes"][0]
        self.assertEqual(quote["link_id"], write["target_id"])
        self.assertEqual({k: quote[k] for k in (
            "opportunity_id", "task_id", "event_id", "recorded_supplier", "spec", "quantity", "quantity_low",
            "quantity_high", "unit_price", "currency", "delivery_terms", "moq", "valid_until", "evidence_ref",
            "quoted_at", "note", "linked_by")}, {
            "opportunity_id": fixture["opportunity_id"], "task_id": fixture["task"]["task_id"],
            "event_id": fixture["event"]["event_id"], "recorded_supplier": SIM_SUPPLIER, "spec": "规格 A",
            "quantity": 120.0, "quantity_low": None, "quantity_high": None, "unit_price": 9.5, "currency": "USD",
            "delivery_terms": "FOB", "moq": 100.0, "valid_until": fixture["event"]["valid_until"],
            "evidence_ref": fixture["event"]["evidence_ref"], "quoted_at": fixture["event"]["at"], "note": "含包装",
            "linked_by": "测试操作人"})
        self.assertEqual((quote["opportunity_title"], quote["path_type"]),
                         (fixture["detail"]["title"], "procurement"))
        self.assert_untouched(fixture["opportunity_id"], before, fingerprint)

    def test_unknown_values_stay_null_and_range_quote_is_flattened(self):
        sparse, supplier = self.fixtures["sparse"], self.created("义乌创想工艺品")
        status, body = self.post(f"{BASE}/{supplier['supplier_id']}/quotes", self.link_body(sparse))
        self.assertEqual(status, 200, body)
        quote = body["data"]["supplier"]["quotes"][0]
        self.assertEqual({k: quote[k] for k in ("spec", "quantity", "unit_price", "currency", "delivery_terms", "moq",
                                                "valid_until", "quantity_low", "quantity_high", "note")},
                         {"spec": "收纳袋 ×2", "quantity": 1000.0, "unit_price": None, "currency": None,
                          "delivery_terms": None, "moq": None, "valid_until": None, "quantity_low": None,
                          "quantity_high": None, "note": None})
        supplier = self.existing(SIM_SUPPLIER)
        status, body = self.post(f"{BASE}/{supplier['supplier_id']}/quotes", self.link_body(
            self.fixtures["b"], version=supplier["version"]))
        self.assertEqual(status, 200, body)
        quote = next(q for q in body["data"]["supplier"]["quotes"]
                     if q["event_id"] == self.fixtures["b"]["event"]["event_id"])
        self.assertEqual((quote["quantity"], quote["quantity_low"], quote["quantity_high"], quote["path_type"]),
                         (None, 50.0, 200.0, "creator"))

    def test_unbound_opportunity_task_and_event_are_rejected_without_trace(self):
        supplier = self.created("归属探针")
        sid = supplier["supplier_id"]
        a, b = self.fixtures["a"], self.fixtures["b"]
        for override in ({"opportunity_id": "wbop-unknown0000000"}, {"task_id": 999999}, {"event_id": "evt_unknown"},
                         {"opportunity_id": b["opportunity_id"]}, {"task_id": b["task"]["task_id"]},
                         {"event_id": b["event"]["event_id"]}):
            with self.subTest(override=override):
                status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(a, **override))
                self.assertEqual((status, body["error"]["code"]), (404, "not_found"), body)
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["quote_count"]), (1, 0))
        self.assertEqual(self.writes_for(sid), [])

    def test_non_quote_event_and_supplier_mismatch_are_rejected(self):
        supplier = self.created("错绑探针")
        sid = supplier["supplier_id"]
        a = self.fixtures["a"]
        status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(a, event_id=a["confirmation"]["event_id"]))
        self.assertEqual((status, body["error"]["code"]), (422, "event_not_quote"))
        unknown = self.fixtures["unknown"]
        status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(unknown))
        self.assertEqual((status, body["error"]["code"]), (422, "supplier_mismatch"))
        self.assertNotIn(unknown["event"]["supplier"], body["error"]["message"])  # 报价上的供应方写法不回显
        self.assertNotIn("li-probe@example.com", json.dumps(body, ensure_ascii=False))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["quote_count"]), (1, 0))
        # 曾用名或别名一致就能关联：报价上登记的写法原样保留
        legacy, renamed = self.fixtures["legacy"], self.created("华南精密模型（东莞）有限公司")
        rid = renamed["supplier_id"]
        status, body = self.post(f"{BASE}/{rid}/quotes", self.link_body(legacy))
        self.assertEqual((status, body["error"]["code"]), (422, "supplier_mismatch"))
        status, body = self.post(f"{BASE}/{rid}", self.edit_body(renamed, add_also_known_as=["华南精密模型厂"]))
        self.assertEqual(status, 200, body)
        status, body = self.post(f"{BASE}/{rid}/quotes", self.link_body(legacy, version=2))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["supplier"]["quotes"][0]["recorded_supplier"], "华南精密模型厂")

    def test_second_link_replays_then_conflicts(self):
        fixture = self.fixtures["unknown"]
        supplier = self.created("未建档供应方（联调）")
        sid = supplier["supplier_id"]
        body = self.link_body(fixture, key="link-once")
        status, first = self.post(f"{BASE}/{sid}/quotes", body)
        status2, second = self.post(f"{BASE}/{sid}/quotes", body)
        self.assertEqual((status, status2), (200, 200), (first, second))
        self.assertEqual((second["data"]["write"]["replayed"], second["data"]["write"]["target_id"]),
                         (True, first["data"]["write"]["target_id"]))
        status, third = self.post(f"{BASE}/{sid}/quotes", self.link_body(fixture, version=2, key="link-again"))
        self.assertEqual((status, third["error"]["code"]), (409, "quote_already_linked"))
        other = self.created("第二家探针")
        status, body = self.post(f"{BASE}/{other['supplier_id']}/quotes", self.link_body(fixture))
        self.assertEqual((status, body["error"]["code"]), (409, "quote_already_linked"))
        self.assertIn(sid, body["error"]["message"])
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["quote_count"], body["data"]["version"]), (1, 2))

    def test_ids_known_from_another_database_are_rejected(self):
        other = self.tmp / "other-workbench.sqlite"
        with contextlib.closing(sqlite3.connect(str(other))) as conn:
            conn.executescript(validation.TABLES_SQL)
            conn.execute(
                "INSERT INTO validation_events (event_id, task_id, type, occurred_at, recorded_at, data_class, payload)"
                " VALUES ('evt-from-other-db', 424242, 'quote', ?, ?, 'simulated', ?)",
                (_now(), _now(), json.dumps({"event_id": "evt-from-other-db", "supplier": SIM_SUPPLIER,
                                             "spec": "别库的报价"}, ensure_ascii=False)))
            conn.commit()
        supplier = self.created("跨库探针")
        sid = supplier["supplier_id"]
        for override in ({"event_id": "evt-from-other-db"}, {"task_id": 424242, "event_id": "evt-from-other-db"}):
            with self.subTest(override=override):
                status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(self.fixtures["a"], **override))
                self.assertEqual((status, body["error"]["code"]), (404, "not_found"), body)
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["quote_count"]), (1, 0))


class DataClassDefenseTest(SupplierCase):
    """单独一类：用例会往事件表里直接写一条被污染的事件，不与别的用例共用一张库。"""

    def test_data_class_mismatch_is_defended(self):
        # 绕过业务层直接写入一条数据类别与任务不一致的事件（其余字段照抄一条合法报价），模拟被污染的数据：
        # 关联必须 422 且不留痕
        a = self.fixtures["a"]
        forged = "evt-forged-class"
        payload = {**{k: v for k, v in a["event"].items() if not k.startswith("_")},
                   "event_id": forged, "data_class": "operational"}
        with contextlib.closing(sqlite3.connect(str(self.wb.db_path))) as conn:
            conn.execute(
                "INSERT INTO validation_events (event_id, task_id, type, occurred_at, recorded_at, data_class, payload)"
                " VALUES (?, ?, 'quote', ?, ?, 'operational', ?)",
                (forged, a["task"]["task_id"], _now(), _now(), json.dumps(payload, ensure_ascii=False)))
            conn.commit()
        supplier = self.created("数据类探针")
        sid = supplier["supplier_id"]
        status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(a, event_id=forged))
        self.assertEqual((status, body["error"]["code"]), (422, "data_class_mismatch"), body)
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["quote_count"]), (1, 0))
        self.assertEqual(self.writes_for(sid), [])


class ContactTest(SupplierCase):
    def test_append_contact_with_defaults_and_opportunity_link(self):
        supplier = self.created("联系探针")
        sid = supplier["supplier_id"]
        fixture = self.fixtures["a"]
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(
            method="phone", result="未接通，改约下周", at="2026-12-01T10:30:00+08:00", note="第二次拨打",
            evidence_ref=None, opportunity_id=fixture["opportunity_id"]))
        self.assertEqual(status, 200, body)
        write, after = body["data"]["write"], body["data"]["supplier"]
        contact = after["contacts"][0]
        self.assertEqual((write["kind"], write["target_id"], after["version"], after["contact_count"]),
                         ("contact", contact["contact_id"], 2, 1))
        self.assertEqual({k: contact[k] for k in (
            "at", "method", "method_label", "contact_person", "result", "evidence_ref", "opportunity_id",
            "opportunity_title", "path_type", "note", "recorded_by")}, {
            "at": "2026-12-01T02:30:00Z", "method": "phone", "method_label": "电话", "contact_person": "王工",
            "result": "未接通，改约下周", "evidence_ref": None, "opportunity_id": fixture["opportunity_id"],
            "opportunity_title": fixture["detail"]["title"], "path_type": "procurement", "note": "第二次拨打",
            "recorded_by": "测试操作人"})
        # 缺省时刻取提交时刻；记录新在前
        started = _now()
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(version=2, at=None))
        self.assertEqual(status, 200, body)
        self.assertEqual([c["at"] for c in body["data"]["supplier"]["contacts"]][1:], ["2026-12-01T02:30:00Z"])
        self.assertGreaterEqual(body["data"]["supplier"]["contacts"][0]["at"], started)
        self.assertLessEqual(body["data"]["supplier"]["contacts"][0]["at"], _now())

    def test_future_or_malformed_time_and_blank_result_are_rejected(self):
        supplier = self.created("时间探针")
        sid = supplier["supplier_id"]
        for at, code in ((_ago(hours=-1), "future_contact_time"), ("2026-12-01T10:30:00", "invalid_parameter"),
                         ("昨天下午", "invalid_parameter")):
            with self.subTest(at=at):
                status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(at=at))
                self.assertEqual((status, body["error"]["code"]), (422, code), body)
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(result="   "))
        self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(method="fax"))
        self.assertEqual(status, 422, body)
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(opportunity_id="wbop-unknown0000000"))
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["contact_count"]), (1, 0))
        self.assertEqual(self.writes_for(sid), [])
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(at=_ago(minutes=1)))
        self.assertEqual(status, 200, body)

    def test_contact_is_manual_only_and_never_counts_as_buyer_contact(self):
        # 给一条从未联系的商机登记「供应商联系」：商机的已联系、版本、时间线与指标归因都不变
        fixture = self.fixtures["unknown"]
        supplier = self.created("联系探针二部")
        before, fingerprint = self.detail(fixture["opportunity_id"]), _fingerprint(self.wb.db_path)
        self.assertFalse(before["progress"]["contacted"])
        status, body = self.post(f"{BASE}/{supplier['supplier_id']}/contacts", self.contact_body(
            opportunity_id=fixture["opportunity_id"]))
        self.assertEqual(status, 200, body)
        self.assertFalse(body["data"]["write"]["replayed"])
        after = self.detail(fixture["opportunity_id"])
        self.assertFalse(after["progress"]["contacted"])
        for key in ("version", "status", "progress", "validation", "timeline", "metrics_reason", "actions"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(_fingerprint(self.wb.db_path), fingerprint)

    def test_contact_replays_then_stale_version_conflicts(self):
        supplier = self.created("重放联系探针")
        sid = supplier["supplier_id"]
        body = self.contact_body(key="contact-once")
        status, first = self.post(f"{BASE}/{sid}/contacts", body)
        status2, second = self.post(f"{BASE}/{sid}/contacts", body)
        self.assertEqual((status, status2), (200, 200), (first, second))
        self.assertEqual((second["data"]["write"]["replayed"], second["data"]["write"]["target_id"]),
                         (True, first["data"]["write"]["target_id"]))
        status, body = self.post(f"{BASE}/{sid}/contacts", self.contact_body(key="contact-stale"))
        self.assertEqual((status, body["error"]["code"]), (409, "version_conflict"))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["contact_count"]), (2, 1))


class ListTest(SupplierCase):
    def test_stable_pagination_and_ties(self):
        names = [f"分页探针 {n:02d}" for n in range(44)] + ["分页探针 Beta", "分页探针 alpha"]
        for name in names:
            self.created(name)
        full = self.list_data(q="分页探针", page_size=100)
        self.assertEqual((full["total"], len(full["items"])), (46, 46))
        paged = [item for page in (1, 2, 3)
                 for item in self.list_data(q="分页探针", page_size=20, page=page)["items"]]
        self.assertEqual([i["supplier_id"] for i in paged], [i["supplier_id"] for i in full["items"]])
        keys = [(i["name"].casefold(), i["supplier_id"]) for i in full["items"]]
        self.assertEqual(keys, sorted(keys))  # 按规范化名称排序，不区分大小写
        # 新建一家排在最末：前面的页逐项不变，它只出现在最后一页的末尾
        def pages() -> list:
            return [[i["supplier_id"] for i in self.list_data(q="分页探针", page_size=20, page=p)["items"]]
                    for p in (1, 2, 3)]

        before = pages()
        last = self.created("分页探针 Ω999")
        self.assertEqual(pages(), before[:2] + [before[2] + [last["supplier_id"]]])
        self.assertEqual(self.list_data(q="分页探针", page_size=20, page=4)["items"], [])
        # 按更新时间降序：同一时刻并列的仍按 supplier_id 升序
        desc = self.list_data(q="分页探针", sort="updated_at", order="desc", page_size=100)["items"]
        self.assertEqual(len(desc), 47)
        runs: dict = {}
        for position, item in enumerate(desc):
            if position and desc[position - 1]["updated_at"] < item["updated_at"]:
                self.fail("updated_at 不是降序")
            runs.setdefault(item["updated_at"], []).append(item["supplier_id"])
        self.assertTrue(all(ids == sorted(ids) for ids in runs.values()), runs)

    def test_keyword_search_covers_profile_fields_but_not_contact_method(self):
        supplier = self.created("检索探针", category="检索探针-品类", region="检索探针-地区",
                                contact_person="检索探针-联系人", notes="检索探针-备注",
                                contact_method="检索探针-secret-handle")
        sid = supplier["supplier_id"]
        for needle in ("检索探针-品类", "检索探针-地区", "检索探针-联系人", "检索探针-备注"):
            with self.subTest(needle=needle):
                self.assertEqual([i["supplier_id"] for i in self.list_data(q=needle)["items"]], [sid])
        self.assertEqual(self.list_data(q="secret-handle")["items"], [])  # 联系方式不参与检索
        other = self.created("Alias Search Co")
        status, body = self.post(f"{BASE}/{other['supplier_id']}", self.edit_body(
            other, add_also_known_as=["Alias Search - Alternate"]))
        self.assertEqual(status, 200, body)
        for needle in ("ALIAS search", "alternate"):  # 不区分大小写；别名也参与检索
            self.assertEqual([i["supplier_id"] for i in self.list_data(q=needle)["items"]], [other["supplier_id"]])

    def test_bounds_and_invalid_parameters(self):
        for params in ({"page_size": 0}, {"page_size": 101}, {"page": 0}, {"sort": "bogus"}, {"order": "sideways"},
                       {"q": "x" * 201}):
            with self.subTest(params=params):
                status, body = self.get(f"{BASE}?" + urllib.parse.urlencode(params))
                self.assertEqual(status, 422, body)
                self.assertEqual(body["error"]["code"], "invalid_parameter")
        total = self.list_data()["total"]
        data = self.list_data(page=10_000)
        self.assertEqual((data["items"], data["total"], data["page"]), ([], total, 10_000))


class GuardAndLeakTest(SupplierCase):
    def test_write_guards_and_host_check(self):
        payload = {"name": "越权探针", "idempotency_key": "guard-key", "operator": "测试操作人"}
        same = f"http://127.0.0.1:{self.srv.port}"
        cases = [({"X-CSRF-Token": self.srv.token, "Origin": "http://evil.example"}, 403, "origin_not_allowed"),
                 ({"X-CSRF-Token": self.srv.token, "Origin": ""}, 403, "origin_required"),
                 ({"Origin": same}, 403, "csrf_required"),
                 ({"Origin": same, "X-CSRF-Token": "wrong"}, 403, "csrf_invalid")]
        for headers, status, code in cases:
            with self.subTest(code=code):
                got, body = self.srv.req("POST", BASE, payload, headers=headers)
                self.assertEqual((got, body["error"]["code"]), (status, code), body)
        got, body = self.srv.req("POST", BASE, payload, host="evil.example")
        self.assertEqual((got, body["error"]["code"]), (403, "host_not_allowed"))
        got, _, raw = self.srv.server.raw(BASE, "POST", headers={"Host": "evil.example"})
        self.assertEqual(got, 403)
        got, body = self.srv.req("POST", BASE, payload, media="text/plain")
        self.assertEqual((got, body["error"]["code"]), (415, "json_required"))
        self.assertEqual(self.list_data(q="越权探针")["items"], [])

    def test_contact_method_and_paths_never_reach_errors_or_logs(self):
        probe = f"leak-probe-{uuid.uuid4().hex[:8]}@example.com"
        captured: list[str] = []

        class Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured.append(self.format(record))

        handler = Capture(level=logging.DEBUG)
        handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        loggers = [logging.getLogger(name) for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access")]
        for logger in loggers:
            logger.addHandler(handler)
        try:
            base = self.create_body("泄露探针", key=_key("leak"), contact_method=probe)
            failing = [{**base, "name": "   "}, {**base, "notes": "n" * 2001},
                       {**base, "contact_method": "c" * 201, "notes": probe},
                       {**base, "password": probe}, {**base, "region": probe * 4}]
            for body in failing:
                status, got = self.post(BASE, body)
                self.assertEqual(status, 422, got)
                text = json.dumps(got, ensure_ascii=False)
                self.assertNotIn(probe, text)
                self.assertNotIn(str(self.tmp), text)
            # 成功请求的响应里有联系方式（界面要显示），日志里不能有
            status, body = self.create("泄露探针", contact_method=probe, notes=f"报价单在本机 {self.tmp / 'x.pdf'}")
            self.assertEqual(status, 200, body)
            self.assertEqual(body["data"]["supplier"]["contact_method"], probe)
            masked = body["data"]["supplier"]["notes"]
            self.assertIn("[路径]", masked)  # 响应沿用管理接口的路径脱敏
            self.assertNotIn(str(self.tmp), masked)
            self.assertEqual(self.get_supplier(body["data"]["supplier"]["supplier_id"])[0], 200)
            self.assertEqual(self.list_data(q="泄露探针")["total"], 1)
            text = "\n".join(captured)
            self.assertNotIn(probe, text)
            self.assertNotIn(str(self.tmp), text)
        finally:
            for logger in loggers:
                logger.removeHandler(handler)

    def test_read_only_server_refuses_suppliers_and_public_api_never_exposes_them(self):
        with running(self.tmp / "dist") as plain:  # 未配置管理：纯只读服务
            payload = json.dumps({"name": "只读越权探针"}).encode("utf-8")
            for method, path in (("GET", BASE), ("GET", f"{BASE}/sup-x"), ("POST", BASE),
                                 ("POST", f"{BASE}/sup-x/quotes")):
                with self.subTest(method=method, path=path):
                    conn = http.client.HTTPConnection("127.0.0.1", plain.port, timeout=10)
                    try:
                        conn.request(method, path, body=payload if method == "POST" else None,
                                     headers={"Content-Type": "application/json",
                                              "Origin": f"http://127.0.0.1:{plain.port}"})
                        response = conn.getresponse()
                        raw = response.read()
                        self.assertEqual(response.status, 503, raw[:200])
                        self.assertEqual(json.loads(raw)["error"]["code"], "admin_not_configured")
                    finally:
                        conn.close()
            status, _, raw = plain.raw("/api/v1/suppliers")
            self.assertEqual(status, 404)
            for path in ("/api/v1/opportunities?mode=demo", "/api/v1/overview?mode=demo"):
                status, _, raw = plain.raw(path)
                self.assertEqual(status, 200, path)
                for key in ("supplier_id", "contact_method", "also_known_as", "admin/suppliers"):
                    self.assertNotIn(key, raw.decode("utf-8"), key)


class ErrorHygieneTest(SupplierCase):
    """M6-A2 复审修复：异常文案与校验错误不回显请求里的自由输入（名称、别名、报价供应方、幂等键），只留错误码与
    内部 ID；服务日志同样不出现这些内容；极端时区换算溢出是 422 而不是 500。"""

    QUOTE_SUPPLIER = "报价供应方 leak-quote@example.com 13900001111"  # 写进一条报价事件，供 supplier_mismatch 用例

    @classmethod
    def seed(cls) -> None:
        super().seed()
        run_ids = [run["run_id"] for run in cls.runs.values()]
        used = {fixture["item_key"] for fixture in cls.fixtures.values()}
        run_id, item = seed.pick_openable(cls.fs, run_ids, "procurement", used)
        task = seed.open_task(cls.fs, run_id, item)
        event = seed.record_event(cls.fs, task, "quote", supplier=cls.QUOTE_SUPPLIER, spec="泄露探针规格", quantity=10)
        events = {e["event_id"]: e for e in cls.fs.get_task_detail(task["task_id"])["events"]}
        detail = cls.opportunity_of(run_id, item)
        cls.fixtures["leaky"] = {"run_id": run_id, "item_key": item, "task": task,
                                 "event": events[event["event_id"]], "detail": detail, "opportunity_id": detail["id"]}

    def assert_refused(self, outcome: tuple[int, dict], status: int, code: str, secrets: dict,
                       *internal_ids: str) -> None:
        """错误码与状态符合预期；响应里没有任何探针，但保留了给出的内部 ID。"""
        got, body = outcome
        self.assertEqual((got, body["error"]["code"]), (status, code), body)
        text = json.dumps(body, ensure_ascii=False)
        for value in secrets.values():
            self.assertNotIn(value, text)
        for internal_id in internal_ids:
            self.assertIn(internal_id, text)

    def assert_logs_clean(self, captured: list, secrets: dict) -> None:
        text = "\n".join(captured)
        for value in secrets.values():
            self.assertNotIn(value, text)
        self.assertNotIn("Exception in ASGI application", text)  # 没有未处理异常，也就没有异常栈进日志

    def test_conflict_errors_keep_code_and_internal_id_but_echo_no_free_input(self):
        secrets = _secrets()
        name = f"泄密探针 {secrets['email']} {secrets['phone']}"
        with _captured_logs() as captured:
            status, body = self.post(BASE, self.create_body(name, key=secrets["key"], contact_method=secrets["email"]))
            self.assertEqual(status, 200, body)
            holder = body["data"]["supplier"]
            sid = holder["supplier_id"]
            self.assert_refused(self.post(BASE, {**self.create_body(name, key=secrets["key"]), "notes": "换一种内容"}),
                                409, "idempotency_payload_mismatch", secrets)
            self.assert_refused(self.create(f"  {name.upper()}  ", key=_key("dup")),
                                409, "duplicate_supplier", secrets, sid)
            status, body = self.post(f"{BASE}/{sid}", self.edit_body(holder, add_also_known_as=["模拟供应商"]))
            self.assertEqual(status, 200, body)
            status, body = self.post(f"{BASE}/{sid}/quotes", self.link_body(self.fixtures["a"], version=2))
            self.assertEqual(status, 200, body)
            taker = self.created("第二家占用探针")
            edit = f"{BASE}/{taker['supplier_id']}"
            self.assert_refused(self.post(f"{edit}/quotes", self.link_body(self.fixtures["a"])),
                                409, "quote_already_linked", secrets, sid)
            self.assert_refused(self.post(edit, self.edit_body(taker, name=f"{name.upper()} ")),
                                409, "name_taken", secrets, sid)
            self.assert_refused(self.post(edit, self.edit_body(taker, add_also_known_as=["还能用的别名", name.upper()])),
                                409, "name_taken", secrets, sid)
            status, body = self.create(f"路径探针 {secrets['path']}", key=_key("path"))
            self.assertEqual(status, 200, body)
            self.assert_refused(self.post(edit, self.edit_body(taker, name=f" 路径探针 {secrets['path']}")),
                                409, "name_taken", secrets, body["data"]["supplier"]["supplier_id"])
            mismatch = self.post(f"{edit}/quotes", self.link_body(self.fixtures["leaky"]))
            self.assert_refused(mismatch, 422, "supplier_mismatch", secrets)
            for part in ("leak-quote@example.com", "13900001111"):
                self.assertNotIn(part, json.dumps(mismatch[1], ensure_ascii=False))
        self.assert_logs_clean(captured, secrets)
        self.assertNotIn("leak-quote@example.com", "\n".join(captured))
        status, body = self.get_supplier(taker["supplier_id"])
        self.assertEqual((body["data"]["version"], body["data"]["name"]), (1, "第二家占用探针"))
        self.assertEqual(self.writes_for(taker["supplier_id"]), [])  # 拒绝的写入不留痕

    def test_validation_errors_echo_neither_values_nor_unknown_field_names(self):
        secrets = _secrets()
        other = self.created("校验探针二")
        edit, contacts, quotes = (f"{BASE}/{other['supplier_id']}", f"{BASE}/{other['supplier_id']}/contacts",
                                  f"{BASE}/{other['supplier_id']}/quotes")
        good = self.create_body("校验探针")
        with _captured_logs() as captured:
            cases = [
                (self.post(BASE, {**good, secrets["email"]: "x"}), 422, "invalid_parameter"),  # 契约之外的字段名
                (self.post(BASE, {**good, "notes": secrets["email"] * 90}), 422, "invalid_parameter"),
                (self.post(BASE, {**good, "contact_method": {secrets["key"]: "x"}}), 422, "invalid_parameter"),
                (self.post(BASE, {**good, "idempotency_key": secrets["key"] * 6}), 422, "invalid_parameter"),
                (self.post(BASE, {**good, "operator": [secrets["email"]]}), 422, "invalid_parameter"),
                (self.post(edit, self.edit_body(other, expected_version=secrets["key"])), 422, "invalid_parameter"),
                (self.post(edit, self.edit_body(other, add_also_known_as=[f" x{secrets['path']}" * 8])),
                 422, "invalid_parameter"),
                (self.post(edit, self.edit_body(other, add_also_known_as=[secrets["email"]] * 21)), 422, "invalid_parameter"),
                (self.post(contacts, self.contact_body(method=secrets["key"], result=secrets["email"] * 11,
                                                       at=secrets["path"])), 422, "invalid_parameter"),
                (self.post(contacts, self.contact_body(opportunity_id=secrets["path"] * 3)), 422, "invalid_parameter"),
                (self.post(quotes, self.link_body(self.fixtures["a"], task_id=secrets["key"],
                                                  event_id=secrets["path"] * 3)), 422, "invalid_parameter"),
                (self.get(f"{BASE}/{secrets['key'] * 3}"), 422, "invalid_parameter"),  # 路径参数超长
                (self.get(f"{BASE}?q=" + "x" * 201), 422, "invalid_parameter"),
                (self.get(f"{BASE}/{urllib.parse.quote(secrets['email'])}"), 404, "not_found"),
            ]
            for index, (outcome, status, code) in enumerate(cases):
                with self.subTest(case=index):
                    self.assert_refused(outcome, status, code, secrets)
        self.assert_logs_clean(captured, secrets)
        self.assertEqual(self.list_data(q="校验探针")["total"], 1)  # 只有「校验探针二」：被拒的建档都没有落库

    def test_extreme_timezone_overflow_is_422_and_past_fractional_time_is_accepted(self):
        supplier = self.created("溢出探针")
        path = f"{BASE}/{supplier['supplier_id']}/contacts"
        with _captured_logs() as captured:
            for at in ("0001-01-01T00:00:00+01:00", "0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-12:00",
                       "0001-01-01T00:00:00.5+01:00"):
                with self.subTest(at=at):
                    status, body = self.post(path, self.contact_body(at=at))
                    self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"), body)
        self.assert_logs_clean(captured, {})
        status, body = self.get_supplier(supplier["supplier_id"])
        self.assertEqual((body["data"]["version"], body["data"]["contact_count"]), (1, 0))
        self.assertEqual(self.writes_for(supplier["supplier_id"]), [])
        # 换算后落在范围内的边界时刻、以及这一秒里已经过去的带小数时刻都照常接受
        just_past = datetime.now(timezone.utc).replace(microsecond=1).isoformat()
        for version, at, stored in ((1, "0001-01-01T01:00:00+01:00", "0001-01-01T00:00:00Z"),
                                    (2, just_past, just_past[:19] + "Z")):
            with self.subTest(at=at):
                status, body = self.post(path, self.contact_body(version, at=at))
                self.assertEqual(status, 200, body)
                self.assertEqual(body["data"]["supplier"]["contacts"][0]["at"], stored)


class PersistenceTest(SupplierCase):
    def test_data_and_idempotency_survive_restart(self):
        cls = type(self)
        key = "persist-create"
        payload = self.create_body("义乌创想工艺品", key=key)
        status, body = self.post(BASE, payload)
        self.assertEqual(status, 200, body)
        supplier = body["data"]["supplier"]
        sid, record_id = supplier["supplier_id"], body["data"]["write"]["record_id"]
        # 改名后旧名保留为别名：报价登记在旧名下，照样能关联
        self.post(f"{BASE}/{sid}", self.edit_body(supplier, name="义乌创想工艺品（改）", add_also_known_as=["创想工艺品"]))
        self.post(f"{BASE}/{sid}/contacts", self.contact_body(version=2, opportunity_id=self.fixtures["a"]["opportunity_id"]))
        self.post(f"{BASE}/{sid}/quotes", self.link_body(self.fixtures["sparse"], version=3))
        status, before = self.get_supplier(sid)
        self.assertEqual(status, 200, before)
        self.assertEqual((before["data"]["version"], before["data"]["contact_count"], before["data"]["quote_count"]), (4, 1, 1))
        listed = self.list_data(q="义乌创想")["items"]
        self.assertEqual(len(listed), 1)  # 旧名仍是别名，按旧名也检索得到

        cls.srv.stop()
        cls.srv = AdminServer(cls.tmp, cls.admin_config)  # 同一张库：重新拿写锁、重建各组件
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        status, after = self.get_supplier(sid)
        self.assertEqual((status, after["data"]), (200, before["data"]))  # meta.as_of 是读取时刻，不参与比较
        self.assertEqual(self.list_data(q="义乌创想")["items"], listed)
        status, body = self.post(BASE, payload)  # 重启后同键重放：返回原登记记录，不再建档
        self.assertEqual(status, 200, body)
        self.assertEqual((body["data"]["write"]["replayed"], body["data"]["write"]["record_id"],
                          body["data"]["write"]["supplier_id"]), (True, record_id, sid))
        self.assertEqual(body["data"]["supplier"]["version"], 4)
        self.assertEqual(self.list_data(q="义乌创想")["total"], 1)
        self.post(f"{BASE}/{sid}/contacts", self.contact_body(version=4, key="after-restart"))
        status, body = self.get_supplier(sid)
        self.assertEqual((body["data"]["version"], body["data"]["contact_count"]), (5, 2))


if __name__ == "__main__":
    unittest.main()
