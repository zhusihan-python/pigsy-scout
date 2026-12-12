"""G3 合成台账。在临时目录模拟两条路径，不读取真实数据。"""

from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pigsy_scout import calibration as ledger, calibration_cli as cli

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        self.start = NOW.isoformat()
        self.enterContext(patch.object(ledger, "datetime", Clock))
        self.enterContext(patch.object(cli, "datetime", Clock))
        self.files = {}
        for path, prefix in (("A", "find_tender"), ("B", "youtube_public_api")):
            signal = "000001-2026" if path == "A" else "123"
            link = ledger.notice_url({"id": signal}) if path == "A" else ledger.comment_permalink("group", signal)
            row = dict(signal_id=path + ":" + signal, path=path, group="calibration", stage="tender",
                       data_nature="real", ingest_detail=dict(data_class="real" if path == "A" else "operational"),
                       group_key="group", dedup_key=prefix + "|group|" + signal,
                       source_link=link, time=dict(observed_at=self.start),
                       intent="预标答案", suggestion="预标答案", reason="预标答案",
                       human_judgement=dict.fromkeys(ledger.FIELDS), human_time=None,
                       facts=dict(title="原始证据"), video=dict(title="视频", video_id="group"), evidence_excerpt="评论原文",
                       retention=dict(youtube_derived=True, expires_at="2027-01-10T00:00:00Z"))
            self.files[path] = dict(_meta=dict(sealed=False, data_nature="real"), records=[row])
        self.write()

    def write(self):
        for key, doc in self.files.items():
            (self.root / ledger.FILES[key]).write_text(json.dumps(doc))

    def call(self, command, *, interactive=False):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors), patch.object(output, "isatty", return_value=interactive), \
             patch.object(cli.sys.stdin, "isatty", return_value=interactive), \
             patch("builtins.input", side_effect=["tester", "替代", "交付,数量", "继续", "需要实物", "80"]):
            status = cli.main([command, "--directory", str(self.root)])
        return status, output.getvalue() + errors.getvalue()

    def test_cli_and_minimization(self):
        original = {f: f.read_bytes() for f in self.root.iterdir()}
        status, out = self.call("summary")
        self.assertEqual(status, 0)
        self.assertIsNone(json.loads(out)["tender"]["total_seconds"])
        status, preview = self.call("review", interactive=True)
        self.assertEqual(status, 0)
        self.assertIn("原始证据", preview)
        self.assertNotIn("预标答案", preview)
        status, out = self.call("summary")
        self.assertEqual(status, 0)
        item = json.loads(out)["tender"]
        self.assertEqual((item["reviewed"], item["median_seconds"], item["continue_share"]), (1, 80, 1))
        review = next(self.root.glob("private-review-*.json"))
        for label in ("原始证据", "https://", "预标答案", "A:000001-2026"):
            self.assertNotIn(label, out + review.read_text())
        self.assertEqual(original, {f: f.read_bytes() for f in original})

    def test_redirect_blocked(self):
        with self.assertRaises(SystemExit):
            self.call("review")
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_bad_input(self):
        row = self.files["B"]["records"][0]
        for changes in (dict(source_link="https://example.test/"), dict(source_link=ledger.comment_permalink("group","456")), dict(group="blind"), dict(path="A"), dict(data_nature="simulated"),
                        dict(ingest_detail={"data_class": "simulated"}), dict(human_time=0),
                        dict(retention={"youtube_derived": True, "expires_at": self.start})):
            with self.subTest(changes=changes), patch.dict(row, changes):
                self.write()
                self.assertEqual(self.call("summary")[0], 1)
        self.files["A"]["_meta"]["sealed"] = True
        self.write()
        self.assertEqual(self.call("summary")[0], 1)

    def test_duplicate(self):
        self.files["A"]["records"] *= 2
        self.write()
        self.assertEqual(self.call("summary")[0], 1)

    def test_expiry(self):
        with self.assertRaises(ValueError):
            ledger.load(self.root, ledger.CUTOFF)

    def test_link(self):
        file = self.root / ledger.FILES["A"]
        file.rename(self.root / "hidden")
        file.symlink_to(self.root / "hidden")
        self.assertEqual(self.call("summary")[0], 1)

    def test_stale_and_duplicate(self):
        self.assertEqual(self.call("review", interactive=True)[0], 0)
        f = next(self.root.glob("private-review-*.json"))
        old = f.read_bytes()
        with self.assertRaises(ValueError):
            ledger.save(self.root, json.loads(old))
        self.assertEqual(old, f.read_bytes())
        self.files["A"]["records"][0]["facts"]["title"] = "changed"
        self.write()
        self.assertEqual(self.call("summary")[0], 1)

    def test_invalid_human(self):
        self.assertEqual(self.call("review", interactive=True)[0], 0)
        f = next(self.root.glob("private-review-*.json"))
        review = json.loads(f.read_bytes())
        for changes in (dict(reason=" "), dict(reviewed_by=""), dict(missing_fields=[""]),
                        dict(reviewed_at="2026-12-14"), dict(reviewed_at="2026-12-15T00:00:00Z")):
            with patch.dict(review["human_judgement"], changes):
                f.write_text(json.dumps(review))
                self.assertEqual(self.call("summary")[0], 1)
        for seconds in (0, -1, True, "10"):
            f.write_text(json.dumps(dict(review, human_seconds=seconds)))
            self.assertEqual(self.call("summary")[0], 1)

    def test_concurrent_publisher(self):
        def publish_first(src, dest):
            dest.write_bytes(b"other")
            raise FileExistsError
        with patch.object(ledger.os, "link", side_effect=publish_first):
            self.assertEqual(self.call("review", interactive=True)[0], 1)
        self.assertEqual(next(self.root.glob("private-review-*.json")).read_bytes(), b"other")
        self.assertFalse(list(self.root.glob("private-draft-*.json")))
