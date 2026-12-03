"""路径 B · 字段权限与脱敏回归（与 test_creator_discovery 同一套夹具）。"""

import unittest

from pigsy_scout import creator_discovery as d
from tests.test_creator_discovery import ALL_GRANTED, AT, DIY, by_key, load_doc, run_filters


class FieldPermissionTests(unittest.TestCase):
    def test_unauthorized_values_never_used_shown_or_persisted(self):
        perms = dict(d.DEFAULT_SOURCE_CONFIG["field_permissions"])
        redacted = d.redact(load_doc(), perms)
        res = d.evaluate_accounts(redacted, d.normalize_filters(DIY), AT)
        self.assertIsNone(redacted["accounts"][0]["creator_nationality"])
        self.assertIsNone(redacted["accounts"][0]["creator_gender"])
        self.assertIsNone(res["accounts"][0]["audience_gender"])
        self.assertNotIn('"creator_nationality":"us"', d.redacted_text(redacted)[0])
        self.assertNotIn('"creator_gender":"female"', d.redacted_text(redacted)[0])
        self.assertEqual(res["field_access"][d.GENDER]["status"], d.NOT_GRANTED)

    def test_granted_self_disclosed_field_filters_and_redacts_when_inferred(self):
        res = run_filters({**DIY, "creator_gender": "female"}, ALL_GRANTED)
        self.assertTrue(all(d.GENDER in a["values"] for a in res["accounts"]))
        other = run_filters({**DIY, "creator_gender": "male"}, ALL_GRANTED)
        self.assertTrue(all(a["outcome"] == d.EXCLUDED for a in other["accounts"]))
        doc = load_doc()
        doc["fields"]["creator_gender"]["basis"] = "inferred"  # 非本人披露
        inferred = d.evaluate_accounts(d.redact(doc, ALL_GRANTED), d.normalize_filters({**DIY, "creator_gender": "female"}), AT)
        self.assertEqual(inferred["field_access"][d.GENDER]["status"], d.NOT_SELF_DISCLOSED)
        self.assertFalse(any(a["outcome"] == d.HIT for a in inferred["accounts"]))  # 无一命中
        gender_checks = [c for a in inferred["accounts"] for c in a["checks"] if c["field"] == d.GENDER]
        self.assertTrue(all(c["status"] == "unknown" for c in gender_checks))

    def test_audience_gender_unknown_without_value_or_permission(self):
        default = dict(d.DEFAULT_SOURCE_CONFIG["field_permissions"])
        self.assertEqual(d.audience_gender_text(by_key(run_filters(DIY, default))["UC-hit-01"]["audience_gender"]), "未知")
        granted = {**default, d.AUDIENCE_GENDER: d.GRANTED}
        res = run_filters(DIY, granted)
        self.assertEqual(d.audience_gender_text(by_key(res)["UC-hit-01"]["audience_gender"]), "女 62% / 男 35% / 其他 / 未说明 3%")
        self.assertEqual(d.audience_gender_text(by_key(res)["UC-gaming"]["audience_gender"]), "未知")  # 无值

    def test_audience_gender_is_display_only_and_independent_of_creator_gender(self):
        granted = {**dict(d.DEFAULT_SOURCE_CONFIG["field_permissions"]), d.AUDIENCE_GENDER: d.GRANTED}
        res = run_filters(DIY, granted)
        self.assertIsNone(by_key(res)["UC-hit-01"]["values"].get(d.AUDIENCE_GENDER))  # 不作筛选条件
        self.assertNotIn(d.AUDIENCE_GENDER, [c["field"] for a in res["accounts"] for c in a["checks"]])
        self.assertEqual(res["field_access"][d.GENDER]["status"], d.NOT_GRANTED)  # 不带出博主性别

    def test_reapply_permissions_hides_display_field_after_revocation(self):
        frozen = d.redact(load_doc(), ALL_GRANTED)
        self.assertIsNotNone(frozen["accounts"][0]["audience_gender"])
        revoked = d.reapply_permissions(frozen, {**ALL_GRANTED, d.AUDIENCE_GENDER: d.NOT_GRANTED})
        self.assertIsNone(revoked["accounts"][0]["audience_gender"])
        self.assertEqual(revoked["field_access"][d.AUDIENCE_GENDER]["label"], "授权已撤回，不再显示")

    def test_reapply_permissions_keeps_intersection_not_union(self):
        frozen = d.redact(load_doc(), ALL_GRANTED)
        self.assertTrue(d.reapply_permissions(frozen, ALL_GRANTED)["field_access"][d.AUDIENCE_GENDER]["usable"])
        never = d.redact(load_doc(), dict(d.DEFAULT_SOURCE_CONFIG["field_permissions"]))
        self.assertFalse(d.reapply_permissions(never, ALL_GRANTED)["field_access"][d.AUDIENCE_GENDER]["usable"])

    def test_filter_permission_reads_source_registration_only(self):
        source = {"name": "S", "config": dict(d.DEFAULT_SOURCE_CONFIG), "allowed_purposes": ["creator_scouting"]}
        self.assertIsNone(d.filter_permission(source, d.normalize_filters(DIY)))
        blocked = d.filter_permission(source, d.normalize_filters({**DIY, "creator_gender": "female"}))
        self.assertEqual(blocked["status"], "field_permission_missing")
        self.assertNotIn("female", blocked["reason"])
        mismatch = d.filter_permission(source, d.normalize_filters({**DIY, "platform": "tiktok"}))
        self.assertEqual(mismatch["status"], "platform_mismatch")
        unregistered = d.filter_permission({"name": "S", "config": {}, "allowed_purposes": []}, d.normalize_filters(DIY))
        self.assertEqual(unregistered["status"], "field_permission_missing")


if __name__ == "__main__":
    unittest.main()
