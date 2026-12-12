"""可信业务资料关联（I4 复验）：装载幂等、读取缺失态与两条线嵌入的后端测试。

全部在临时隔离目录上运行，零外联、不动试用库与现有服务。覆盖：
- 存储：清单装载新增 / 同内容重载跳过 / 内容变化整行替换；get 按业务键返回；manifest 只给文件名；
- 校验：多余字段与坏 JSON 的清单 422，不写任何库；
- 嵌入：需求线索与工作台商机的列表 / 详情按业务键带 material，未关联的保持 null；
  记录原字段（title、next_step、version、统计口径）不变；
- 隔离：装载业务资料前后，业务表行数与商机 version 不变；响应不含本机绝对路径。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from api import business_materials as bm
from api.admin import AdminError
from api.tests import replay_seed as seed
from api.tests.test_admin import AdminServer, make_admin_config
from api.tests.test_demand_center import MANIFEST as DEMAND_MANIFEST
from pigsy_scout import demand_pilot, webfollow


def material_body(*, scope: str, subject: str, **patch) -> dict:
    body = {
        "scope": scope,
        "subject": subject,
        "title": "隔离测试业务标题 · 标段 4 供货",
        "source": {"platform": "公告平台（测试）", "publisher": "某住房管理局"},
        "primary_link": {"label": "查看采购方公告", "url": "https://公告.example.test/Notice/1"},
        "judgment": "公告已发布，供货能力待核实。",
        "facts": [{"text": "标段估计金额为 £43,000（未税）。", "url": None}],
        "question": {"text": "采购方要求供应哪些规格、各多少？",
                     "links": [{"label": "打开采购门户", "url": "https://门户.example.test"}]},
        "basis": "隔离测试核查记录（本文件，临时目录内合成）",
    }
    body.update(patch)
    return body


def write_materials(root: Path, materials: list[dict]) -> Path:
    manifest = {"recorded_at": "2026-12-09", "operator": "I4 测试运营", "materials": materials}
    path = root / "i4-materials.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


class BusinessMaterialsStoreTest(unittest.TestCase):
    """纯存储：临时 SQLite 上直接调用，不经服务。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pigsy-materials-store-")
        self.db = str(Path(self._tmp.name) / "wb.sqlite")

    def tearDown(self):
        self._tmp.cleanup()

    def _load(self, materials: list[dict]) -> tuple[bm.BusinessMaterials, dict]:
        store = bm.BusinessMaterials(self.db)
        manifest, digest = bm.load_manifest_file(write_materials(Path(self._tmp.name), materials))
        counts = store.load_manifest(manifest, manifest_file=str(write_materials(Path(self._tmp.name), materials)),
                                     manifest_sha256=digest)
        return store, counts

    def test_missing_table_returns_none_and_load_adds(self):
        store = bm.BusinessMaterials(self.db)
        self.assertIsNone(store.get("demand_lead", "b/l"))
        _, counts = self._load([material_body(scope="demand_lead", subject="b/l")])
        self.assertEqual(counts, {"added": 1, "updated": 0, "unchanged": 0})
        view = store.get("demand_lead", "b/l")
        self.assertIsNotNone(view)
        self.assertEqual((view["title"], view["source"]["publisher"]),
                         ("隔离测试业务标题 · 标段 4 供货", "某住房管理局"))
        self.assertEqual(view["question"]["text"], "采购方要求供应哪些规格、各多少？")

    def test_reload_same_manifest_is_noop_changed_payload_replaces(self):
        self._load([material_body(scope="demand_lead", subject="b/l")])
        _, counts2 = self._load([material_body(scope="demand_lead", subject="b/l")])
        self.assertEqual(counts2, {"added": 0, "updated": 0, "unchanged": 1})
        store, counts3 = self._load([material_body(scope="demand_lead", subject="b/l", title="新标题")])
        self.assertEqual(counts3["updated"], 1)
        self.assertEqual(store.get("demand_lead", "b/l")["title"], "新标题")

    def test_manifest_validation_rejects_extra_fields_and_bad_json(self):
        root = Path(self._tmp.name)
        bad = root / "bad-materials.json"
        body = material_body(scope="demand_lead", subject="b/l")
        body["unexpected"] = "x"
        bad.write_text(json.dumps({"recorded_at": "2026-12-09", "operator": "op", "materials": [body]}, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(AdminError) as ctx:
            bm.load_manifest_file(bad)
        self.assertEqual(ctx.exception.status_code, 422)
        worse = root / "worse.json"
        worse.write_text("{not json", encoding="utf-8")
        with self.assertRaises(AdminError) as ctx2:
            bm.load_manifest_file(worse)
        self.assertEqual(ctx2.exception.status_code, 422)
        # 校验失败不写任何库
        store = bm.BusinessMaterials(self.db)
        self.assertIsNone(store.get("demand_lead", "b/l"))

    def test_manifest_file_stored_as_basename(self):
        store, _ = self._load([material_body(scope="demand_lead", subject="b/l")])
        view = store.get("demand_lead", "b/l")
        self.assertEqual(view["manifest_file"], "i4-materials.json")
        self.assertNotIn(str(self._tmp.name), json.dumps(view, ensure_ascii=False))

    def test_links_must_be_usable_http_urls(self):
        """链接口径沿用 opportunities._safe_url（http/https 且带主机）：坏链接装载 422，不写库。"""
        root = Path(self._tmp.name)
        bad_links = [
            ("primary_link", {"label": "原文", "url": "ftp://公告.example.test/a"}),
            ("primary_link", {"label": "原文", "url": "javascript:alert(1)"}),
            ("primary_link", {"label": "原文", "url": "/Notice/109342-2026"}),
            ("primary_link", {"label": "原文", "url": "not a url"}),
            ("facts", [{"text": "事实", "url": "javascript:void(0)"}]),
            ("question", {"text": "问题", "links": [{"label": "门户", "url": "//公告.example.test"}]}),
        ]
        for field, value in bad_links:
            path = root / f"bad-{abs(hash(json.dumps(value, default=str)))}.json"
            body = material_body(scope="demand_lead", subject="b/l")
            body[field] = value
            path.write_text(json.dumps({"recorded_at": "2026-12-09", "operator": "op", "materials": [body]}, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(AdminError) as ctx:
                bm.load_manifest_file(path)
            self.assertEqual(ctx.exception.status_code, 422, field)
        # http 与 https 都可用；事实链接可省略
        good = root / "good.json"
        body = material_body(scope="demand_lead", subject="b/l")
        body["primary_link"] = {"label": "原文", "url": "http://公告.example.test/Notice/1"}
        good.write_text(json.dumps({"recorded_at": "2026-12-09", "operator": "op", "materials": [body]}, ensure_ascii=False), encoding="utf-8")
        manifest, _ = bm.load_manifest_file(good)
        self.assertEqual(manifest.materials[0].primary_link.url, "http://公告.example.test/Notice/1")
        # 校验失败不写任何库
        self.assertIsNone(bm.BusinessMaterials(self.db).get("demand_lead", "b/l"))


class BusinessMaterialsEmbeddingTest(unittest.TestCase):
    """服务工作台：需求线索与工作台商机的列表 / 详情嵌入 material。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="pigsy-materials-embed-")
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.db = cls.tmp / "wb.sqlite"
        cls.srv = AdminServer(cls.tmp, make_admin_config(cls.tmp, extra={"replay_only": False}))
        cls.srv.token = cls.srv.req("GET", "/api/v1/admin/capability")[1]["data"]["csrf_token"]
        manifest = cls.tmp / "i4-leads.json"
        manifest.write_text(json.dumps(DEMAND_MANIFEST, ensure_ascii=False, indent=1), encoding="utf-8")
        demand_pilot.import_batch(cls.db, manifest)
        wb = cls.srv.app.state.admin.wb
        wb.extra_roots = (*wb.extra_roots, cls.tmp)
        paths = seed.write_simulated_inputs(cls.tmp / "sim", procurement=0, creator=1)
        seed.register_simulated_sources(wb, paths)
        cls.creator_run = seed.run_scout(wb, name="I4 博主模拟", path_type="creator", source_id=seed.SIM_CREATOR_SOURCE)
        # 装载两条业务资料：一条需求线索（批次 / 线索 id 业务键）、一条工作台商机（canonical 业务键）
        run = wb.get_run(cls.creator_run["run_id"])
        canon = webfollow.canonical_opportunity(run, run["items"][0])
        cls.opp_subject = f'{canon["data_class"]}/{canon["lead_key"]}'
        store = bm.BusinessMaterials(cls.db)
        materials = [
            material_body(scope="demand_lead", subject="i4test-a/case-with-publisher"),
            material_body(scope="workbench_opportunity", subject=cls.opp_subject,
                          title="隔离测试博主商机 · 观众追问制作方法",
                          source={"platform": "视频平台（测试）", "publisher": "@测试博主"},
                          primary_link={"label": "查看视频及代表性追问", "url": "https://视频.example.test/watch?v=t1"},
                          judgment="已观察到学习需求，购买意愿未知。",
                          facts=[{"text": "5 位观众追问夹具的制作或调节（测试值）。", "url": None}],
                          question={"text": "同款夹具的制作和调节问题是否已经得到解答？", "links": []}),
        ]
        cls.materials_path = write_materials(cls.tmp, materials)
        manifest_obj, digest = bm.load_manifest_file(cls.materials_path)
        store.load_manifest(manifest_obj, manifest_file=str(cls.materials_path), manifest_sha256=digest)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls._tmp.cleanup()

    def test_demand_list_and_detail_embed_material(self):
        status, body = self.srv.req("GET", "/api/v1/admin/demand-leads")
        self.assertEqual(status, 200)
        first = next(item for item in body["data"]["items"] if item["lead_id"] == "case-with-publisher")
        self.assertEqual(first["material"]["title"], "隔离测试业务标题 · 标段 4 供货")
        self.assertEqual(first["material"]["subject"], "i4test-a/case-with-publisher")
        # 未关联的线索保持缺失状态
        second = next(item for item in body["data"]["items"] if item["lead_id"] == "case-no-publisher")
        self.assertIsNone(second["material"])
        # 记录原字段不变：标题与记录下一步保持清单原文，问题在 material 里
        self.assertEqual(first["title"], "隔离测试线索甲 · 带发布者")
        self.assertEqual(first["next_step"], "打开定价表，核对逐项规格和预计数量。")
        status, detail = self.srv.req("GET", f"/api/v1/admin/demand-leads/{first['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["data"]["material"]["judgment"], "公告已发布，供货能力待核实。")
        self.assertEqual(detail["data"]["material"]["facts"][0]["text"], "标段估计金额为 £43,000（未税）。")
        self.assertNotIn(str(self.tmp), json.dumps(detail, ensure_ascii=False))

    def test_opportunity_list_and_detail_embed_material_and_version_unchanged(self):
        status, body = self.srv.req("GET", "/api/v1/admin/opportunities")
        self.assertEqual(status, 200)
        item = body["data"]["items"][0]
        self.assertTrue(item["id"].startswith("wbop-"))
        self.assertEqual(item["material"]["title"], "隔离测试博主商机 · 观众追问制作方法")
        # 记录标题原样保留；业务标题在 material 里
        self.assertNotEqual(item["title"], item["material"]["title"])
        status, detail = self.srv.req("GET", f"/api/v1/admin/opportunities/{item['id']}")
        self.assertEqual(status, 200)
        data = detail["data"]
        self.assertEqual(data["material"]["question"]["text"], "同款夹具的制作和调节问题是否已经得到解答？")
        self.assertEqual((data["version"], data["validation"]["tasks"], data["evidence_count"]),
                         (0, 0, item["evidence_count"]))
        self.assertNotIn(str(self.tmp), json.dumps(detail, ensure_ascii=False))

    def test_materials_do_not_touch_business_tables(self):
        from api.tests.test_analytics import _db_fingerprint
        before = _db_fingerprint(self.db)
        manifest_obj, digest = bm.load_manifest_file(self.materials_path)
        counts = bm.BusinessMaterials(self.db).load_manifest(manifest_obj, manifest_file=str(self.materials_path),
                                                             manifest_sha256=digest)
        self.assertEqual(counts["unchanged"], 2)
        after = _db_fingerprint(self.db)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
