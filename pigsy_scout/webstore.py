"""Web 工作台的只读数据层（W1）。

只读注册表列出的批次目录和文件：冻结快照、快照白名单内的公告原文、采集时留存的公告网页文本。
路径一律由注册表拼出，不取自请求；根目录之外不读，任何文件都不写。历史库以 mode=ro&immutable 打开，
每次取原文各开各关一个连接（线程安全），不加锁、不建日志文件、不改库。
指标复算沿用 metrics.load_snapshot，并与快照所存报告比对。证据的核对（原文 sha256 对冻结值）与
回放包的核对（文件 sha256 对清单）是两回事，分开做。
"""

import contextlib
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from . import find_tender, metrics
from .metrics import fingerprint

REPLAY_MANIFEST = "pigsy-scout-web-demo/1"
MODES = {"operational": "真实运营数据 · 只读", "replay": "回放样本 · 演示批次"}
BUNDLED_ROOT = ("fixtures", "web-demo")

# 本机真实运营批次（W1 指定可读）：批次目录、冻结成员所用的快照、另列的采集诊断快照、历史库文件名
OPERATIONAL_BATCHES = {
    "ops-001": {
        "title": "通用采购", "member": "终版", "directory": "ops-001",
        "snapshot": "snapshot-ops-001-final.json", "diagnostic": None, "database": "ops-001.sqlite",
    },
    "ops-002": {
        "title": "印刷品采购", "member": "印刷终版 v2", "directory": "ops-002",
        "snapshot": "snapshot-ops-002-print-cohort-v2.json",
        "diagnostic": "snapshot-ops-002-v2.json", "database": "ops-002.sqlite",
    },
}

# 随代码交付的演示批次：由 fixtures/fts-2026-11-30.json 经 configs/validate-procurement.json 入池冻结，
# 指标性质 simulated；不含任何真实运营批次的快照、线索、任务或事件。目录里没有历史库。
DEMO_BATCHES = {
    "web-demo": {
        "title": "演示批次", "member": "fts-2026-11-30 来源包", "directory": "web-demo",
        "snapshot": "snapshot-web-demo.json", "diagnostic": None, "database": None,
        "source_package": "fixtures/fts-2026-11-30.json",
    },
}
BATCHES_BY_MODE = {"operational": OPERATIONAL_BATCHES, "replay": DEMO_BATCHES}
OCID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LOT_ID = re.compile(r"[A-Za-z0-9*][A-Za-z0-9._*-]{0,63}")
RELEASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
ROUND_ID = re.compile(r"[^\x00-\x1f\x7f]{1,200}")
LEGACY_EVIDENCE_COLUMNS = metrics.LEGACY_EVIDENCE_COLUMNS
WEB_REPLAY_SUFFIX = "+web-replay"

# 入库途径：取自证据行入池时记录的配置版本，与当前的展示模式（真实运营 / 回放样本）无关
INGEST = {
    "api": "官方日期接口入库",
    "web-replay": "官网补查 · 回放入库",
    "package-replay": "录制来源包 · 回放入库",
    "unknown": "入库途径未标注",
}


class WebStoreError(Exception):
    """数据根目录、注册表之外的路径或内容对不上。"""


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ingest_channel(config_version: str, mode: str) -> str:
    """公告是经哪条途径入池的。真实批次按配置版本后缀区分日期接口与官网补查回放；
    演示批次整批来自录制来源包；其他版本号如实标为未标注，不猜。"""

    if not isinstance(config_version, str):
        return INGEST["unknown"]
    if mode == "replay":
        return INGEST["package-replay"]
    if config_version.endswith(WEB_REPLAY_SUFFIX):
        return INGEST["web-replay"]
    if "+" in config_version:
        return INGEST["unknown"]
    return INGEST["api"]


def has_batches(root, mode: str = "operational") -> bool:
    """根目录下是否已有该模式每个批次的冻结快照。"""

    try:
        return all((Path(root) / spec["directory"] / spec["snapshot"]).is_file()
                   for spec in BATCHES_BY_MODE[mode].values())
    except OSError:
        return False


def is_replay_root(root) -> bool:
    """目录里是否有本工具格式的回放清单；--root 指向录制样本时据此按回放标注。"""

    try:
        return read_json(Path(root) / "manifest.json").get("format") == REPLAY_MANIFEST
    except (WebStoreError, AttributeError):
        return False


def resolve_root(project_dir, *, replay: bool, root=None) -> tuple[Path, str]:
    """定出数据根目录和模式。--root 给定时：带回放清单或同时给 --replay 算回放样本，否则算真实运营数据；
    不给时默认用项目 data/，--replay 或 data/ 缺失时用随代码交付的演示样本。"""

    if root is not None:
        resolved = Path(root).resolve()
        mode = "replay" if replay or is_replay_root(resolved) else "operational"
        if not has_batches(resolved, mode):
            raise WebStoreError(f"{root} 下没有{'演示样本' if mode == 'replay' else '真实批次'}的完整冻结快照")
        return resolved, mode
    project = Path(project_dir)
    live, bundled = project / "data", project.joinpath(*BUNDLED_ROOT)
    if not replay and has_batches(live):
        return live, "operational"
    if has_batches(bundled, "replay"):
        return bundled, "replay"
    raise WebStoreError(
        f"找不到批次数据：既没有 data/ops-*/ 下的冻结快照，也没有演示样本 {bundled}"
    )


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WebStoreError(f"读不了 {path}：{exc}") from None


def _text(value) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def summarise_release(raw: str, source: str) -> dict | None:
    """从公告原文（OCDS release JSON）取展示字段；解析不了返回 None，不影响看原文。

    只在原文通过冻结 sha256 核对之后调用：展示字段和原文必须出自同一份核对过的文本。
    """

    try:
        release = json.loads(raw)
        tender = release.get("tender") or {}
        buyer = release.get("buyer") or {}
        value = tender.get("value") or {}
    except (ValueError, AttributeError):
        return None
    if not isinstance(tender, dict):
        return None
    lots = [{"id": _text(lot.get("id")), "title": _text(lot.get("title"))}
            for lot in tender.get("lots") or [] if isinstance(lot, dict)]
    url = find_tender.notice_url(release) if source == find_tender.CONNECTOR and "id" in release else ""
    return {
        "title": _text(tender.get("title")), "buyer": _text(buyer.get("name")),
        "status": _text(tender.get("status")),
        "deadline": _text((tender.get("tenderPeriod") or {}).get("endDate")),
        "classification": _text((tender.get("classification") or {}).get("description")),
        "description": _text(tender.get("description")), "lots": lots, "url": url,
        "amount": value.get("amount") if isinstance(value, dict) else None,
        "currency": value.get("currency") if isinstance(value, dict) else None,
    }


def evidence_rows_for(bundle: dict, lead: dict) -> list:
    """线索冻结时绑定的证据行，口径同 metrics._pool_leads：核过标段的线索按 (OCID, 轮次, 标段) 绑定；
    整包线索（lot 为 *）取该需求全部证据；旧格式快照按当时的口径只比标段列。"""

    rows = [row for row in bundle["evidence"] if row[1] == lead["ocid"]]
    if lead["lot_id"] == "*":
        return rows
    if all(len(row) <= LEGACY_EVIDENCE_COLUMNS for row in rows):
        return [row for row in rows if row[6] == lead["lot_id"]]
    return [row for row in rows if row[6] == lead["round_id"] and lead["lot_id"] in row[8]]


def evidence_binding(bundle: dict, lead: dict) -> bool:
    """按完整 lead_key 取出的证据，条数与原文哈希指纹是否都等于快照里这条线索所记的值。"""

    rows = evidence_rows_for(bundle, lead)
    return (len(rows) == lead["evidence_count"]
            and fingerprint(sorted(r[7] for r in rows)) == lead["evidence_sha256"])


def lead_key_matches(key: list, lead: dict, ocid: str, round_id: str, lot_id: str) -> bool:
    if len(key) == 2:
        return key == [ocid, lot_id] and lot_id == "*" and round_id == "*" and lead["round_id"] == "*"
    return key == [ocid, round_id, lot_id]


class Batch:
    """一个冻结批次：快照、复算报告，以及按完整 lead_key 取出的证据、任务、事件和运营输入。"""

    def __init__(self, store, batch_id: str, spec: dict, path: Path, snapshot: dict, report: dict, difference):
        self.store, self.id, self.spec = store, batch_id, spec
        self.path = path
        self.snapshot = snapshot
        self.bundle = snapshot["bundle"]
        self.report = report
        self.frozen_report = snapshot["report"]
        self.difference = difference
        self.sha256 = file_sha256(path)

    @property
    def display_path(self) -> str:
        return f"{self.store.root.name}/{self.path.relative_to(self.store.root).as_posix()}"

    @property
    def meta(self) -> dict:
        return self.frozen_report["batch"]

    def leads(self) -> list:
        return self.frozen_report["leads"]

    def lead(self, ocid: str, round_id: str, lot_id: str) -> dict:
        """按冻结时的完整 lead_key 找成员；对不上就不存在。

        核过标段的线索键是 [OCID, 轮次, 标段]；整包线索的键是两元素 [OCID, "*"]，轮次记为 "*"。
        """

        for lead in self.leads():
            if lead_key_matches(json.loads(lead["lead_key"]), lead, ocid, round_id, lot_id):
                return lead
        raise WebStoreError("该线索不在这个批次的冻结成员内")

    def evidence_for(self, lead: dict) -> list:
        return evidence_rows_for(self.bundle, lead)

    def tasks_for(self, lead: dict) -> list:
        return [t for t in self.bundle["tasks"] if t["task_id"] in lead["task_ids"]]

    def events_for(self, task_ids) -> list:
        wanted = set(task_ids)
        return [{"task_id": t, "seq": s, "recorded_at": at, "event": event}
                for t, s, at, event in self.bundle["events"] if t in wanted]

    def candidates_for(self, lead: dict) -> list:
        return [c for c in self.bundle["inputs"]["candidates"] if c["candidate_id"] in lead["candidate_ids"]]

    def notice_rows(self, release_id: str) -> list:
        return [row for row in self.bundle["evidence"] if row[2] == release_id]

    def ingest_counts(self) -> dict:
        """本批证据按入库途径的条数。"""

        counts = {}
        for row in self.bundle["evidence"]:
            channel = ingest_channel(row[5], self.store.mode)
            counts[channel] = counts.get(channel, 0) + 1
        return counts

    def original(self, row) -> dict | None:
        """一条证据的原文：{"raw", "sha256", "verified"}；原文取不到返回 None。

        证据核对在这里做一次：sha256 对不上冻结值时 verified 为 False，调用方不得把它当原文展示。
        """

        try:
            raw = self.store.raw_text(self, row)
        except WebStoreError:
            return None
        digest = text_sha256(raw)
        return {"raw": raw, "sha256": digest, "verified": digest == row[7]}

    def notice(self, release_id: str) -> dict:
        """一条公告：冻结清单里的证据行 + 可选原文（核对过才带展示字段）+ 可选留存网页文本。"""

        if not RELEASE_ID.fullmatch(release_id):
            raise WebStoreError("公告编号格式不对")
        rows = self.notice_rows(release_id)
        if not rows:
            raise WebStoreError("该公告不在这个批次的冻结成员内")
        row = rows[0]
        original = self.original(row)
        verified = bool(original and original["verified"])
        return {
            "source": row[0], "ocid": row[1], "release_id": release_id, "release_date": row[3],
            "observed_at": row[4], "config_version": row[5], "round_id": row[6],
            "lots": row[8] if len(row) > 8 else [], "frozen_sha256": row[7],
            "ingest": ingest_channel(row[5], self.store.mode),
            "original": original, "verified": verified,
            "release": summarise_release(original["raw"], row[0]) if verified else None,
            "web": self.store.web_text(self, release_id),
        }

    def summaries(self) -> dict:
        """冻结成员涉及的每条公告的展示字段，键为 release_id。取不到或没通过核对的原文不给展示字段（None）。"""

        out = {}
        for row in self.bundle["evidence"]:
            if row[2] in out:
                continue
            original = self.original(row)
            out[row[2]] = (summarise_release(original["raw"], row[0])
                           if original and original["verified"] else None)
        return out


class Store:
    def __init__(self, root, mode: str):
        if mode not in MODES:
            raise WebStoreError(f"未知数据模式 {mode}")
        self.root = Path(root).resolve()
        self.mode = mode
        self.batches = BATCHES_BY_MODE[mode]
        self.startup_report = {"fatal": [], "optional": []}

    @property
    def mode_label(self) -> str:
        return MODES[self.mode]

    def _inside(self, relative: str) -> Path:
        """把根目录内的相对路径解析成绝对路径；解析后落在根目录之外（含清单里写的 ../）一律拒绝。"""

        try:
            path = (self.root / relative).resolve()
            path.relative_to(self.root)
        except (OSError, ValueError):
            raise WebStoreError(f"路径超出数据根目录：{relative}") from None
        return path

    def file(self, *parts, must_exist: bool = True) -> Path:
        path = self._inside(Path(*parts).as_posix())
        if must_exist and not path.is_file():
            raise WebStoreError(f"找不到文件 {self.root.name}/{Path(*parts).as_posix()}")
        return path

    def _read_manifest(self) -> dict:
        path = self.file("manifest.json")
        manifest = read_json(path)
        if not isinstance(manifest, dict) or manifest.get("format") != REPLAY_MANIFEST:
            raise WebStoreError(f"{path} 不是本工具的回放清单（format 应为 {REPLAY_MANIFEST}）")
        return manifest

    def _file_problem(self, relative: str) -> str:
        try:
            path = self._inside(relative)
        except WebStoreError as exc:
            return str(exc)
        if not path.is_file():
            return f"{relative} 缺失"
        return ""

    def _sha_problem(self, relative: str, expected) -> str:
        path = self._inside(relative)
        digest = file_sha256(path)
        return "" if digest == expected else f"{relative} sha256 不一致"

    def startup(self) -> dict:
        """启动核对，分两级。

        必需（fatal，有一项就不启动）：回放清单本身，以及每个批次的冻结快照（含另列的诊断快照）——
        它们决定冻结成员和两项比率，缺了页面就没有依据。可选（optional，只提示）：公告原文——
        缺了或与清单不符时，对应公告页只显示冻结清单，批次成员、线索和比率照常可看。
        真实运营模式下快照在读不到时按请求报错，这里没有清单可核。
        """

        report = {"fatal": [], "optional": []}
        self.startup_report = report
        if self.mode != "replay":
            for batch_id, spec in self.batches.items():
                for name in (spec["snapshot"], spec["diagnostic"]):
                    if name is None:
                        continue
                    relative = f"{spec['directory']}/{name}"
                    problem = self._file_problem(relative)
                    if problem:
                        report["fatal"].append(f"{batch_id} 的冻结快照 {problem}")
            return report
        try:
            manifest = self._read_manifest()
            listed = {}
            for entry in manifest["files"]:
                if entry["path"] in listed:
                    report["fatal"].append(f"回放清单：{entry['path']} 列了两次")
                listed[entry["path"]] = entry
        except (WebStoreError, KeyError, TypeError) as exc:
            report["fatal"].append(f"回放清单：{exc}")
            return report
        required = set()
        for batch_id, spec in self.batches.items():
            for name in (spec["snapshot"], spec["diagnostic"]):
                if name is not None:
                    required.add(f"{spec['directory']}/{name}")
        for relative in sorted(required):
            entry = listed.get(relative)
            if entry is None:
                report["fatal"].append(f"{relative} 未列入回放清单")
                continue
            problem = self._file_problem(relative) or self._sha_problem(relative, entry.get("sha256"))
            if problem:
                report["fatal"].append(problem)
        for relative, entry in sorted(listed.items()):
            if relative in required:
                continue
            problem = self._file_problem(relative) or self._sha_problem(relative, entry.get("sha256"))
            if problem:
                report["optional"].append(problem)
        return report

    def _load(self, spec: dict, name: str):
        path = self.file(spec["directory"], name)
        try:
            report, difference = metrics.load_snapshot(str(path))
        except metrics.MetricsError as exc:
            raise WebStoreError(str(exc)) from None
        return path, read_json(path), report, difference

    def all_batches(self) -> list:
        return [self.batch(batch_id) for batch_id in self.batches]

    def batch(self, batch_id: str) -> Batch:
        spec = self.batches.get(batch_id)
        if spec is None:
            raise WebStoreError("没有这个批次")
        path, snapshot, report, difference = self._load(spec, spec["snapshot"])
        return Batch(self, batch_id, spec, path, snapshot, report, difference)

    def diagnostic(self, batch: Batch) -> dict | None:
        """另列的采集诊断快照；只列线索，不进批次成员，也不开详情。"""

        name = batch.spec["diagnostic"]
        if name is None:
            return None
        path, snapshot, report, difference = self._load(batch.spec, name)
        return {"path": path, "display_path": f"{self.root.name}/{path.relative_to(self.root).as_posix()}",
                "sha256": file_sha256(path), "report": report, "difference": difference,
                "data_class": snapshot["bundle"]["data_class"], "evidence": snapshot["bundle"]["evidence"]}

    def raw_text(self, batch: Batch, row) -> str:
        if self.mode == "replay":
            return self.file(batch.spec["directory"], "notices", f"{row[2]}.json").read_text(encoding="utf-8")
        return self._database_raw(batch, row)

    def _database_raw(self, batch: Batch, row) -> str:
        """历史库只读且 immutable；每次各开各关一个连接，不跨线程共用。"""

        path = self.file(batch.spec["directory"], batch.spec["database"])
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as conn:
            found = conn.execute(
                "select raw_json from evidence where source=? and ocid=? and release_id=?",
                (row[0], row[1], row[2]),
            ).fetchall()
        if len(found) != 1 or found[0][0] is None:
            raise WebStoreError(f"历史库里找不到公告 {row[2]} 的原文")
        return found[0][0]

    def web_text(self, batch: Batch, release_id: str) -> dict | None:
        """采集时留存的官方公告网页文本；没有就返回 None。"""

        path = self.file(batch.spec["directory"], "web", f"{release_id}.txt", must_exist=False)
        if not path.is_file():
            return None
        lines = path.read_text(encoding="utf-8").split("\n")
        head = {}
        while lines and ": " in lines[0] and len(head) < 3:
            key, _, value = lines[0].partition(": ")
            head[key] = value
            lines = lines[1:]
        return {"url": head.get("URL", ""), "title": head.get("TITLE", ""),
                "fetched_at": head.get("FETCHED_AT", ""), "text": "\n".join(lines).strip()}
