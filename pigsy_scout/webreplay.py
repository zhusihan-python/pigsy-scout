"""生成 Web 演示样本 fixtures/web-demo：用已随代码交付的录制来源包走一遍 CLI，冻结成可重复的演示批次。

python3 -m pigsy_scout.webreplay  （可选 --to 指定输出目录，--force 覆盖已有样本）

来源只有两样已交付的文件：fixtures/fts-2026-11-30.json（10 条真实公告的录制包）和 configs/validate-procurement.json。
入池与冻结在临时目录里完成，时点写死，所以每次生成的样本逐字节相同。指标性质是 simulated：
它不是运营批次，不含 data/ops-* 的任何快照、线索、任务或事件。本命令不读 data/，不联网。
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from . import cli, webstore
from .webstore import WebStoreError, file_sha256

DEMO_CONFIG = "configs/validate-procurement.json"
OBSERVED_AT = "2026-11-30T03:00:00Z"
CUTOFF = "2026-12-01T00:00:00Z"
POOLED_FROM, POOLED_TO = "2026-11-30T00:00:00Z", "2026-11-30T23:59:59Z"
README = """# Pigsy Scout Web 演示样本

由 `python3 -m pigsy_scout.webreplay` 生成，可在没有 `data/` 的干净仓库里演示 W1 页面：

```bash
python3 -m pigsy_scout web --replay        # 或 data/ 不存在时直接 python3 -m pigsy_scout web
```

- 来源：已随代码交付的录制来源包 `fixtures/fts-2026-11-30.json`（10 条 Find a Tender 公告），经 `configs/validate-procurement.json` 入池并冻结。入池观察时点与截止时点写死，重新生成逐字节相同。
- 性质：**演示用模拟批次**（`data_class=simulated`）。公告是录制的真实公开公告；线索、候选与指标只是演示，没有任务、事件或运营记录，不对应任何真实跟进。
- 不含 `data/ops-*` 的任何内容。真实批次的 3 / 20 / 164 条线索只能在本机 `data/` 上查看。
- `manifest.json` 记录每个文件的 sha256；服务以回放模式启动时逐个核对，不一致即拒绝启动。`web-demo/notices/` 里是入池时存的公告原文，页面展示前再与快照里的冻结 sha256 核对。
"""


def _quiet(argv: list) -> int:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(argv)
    if code != 0:
        raise WebStoreError(f"{' '.join(argv[:2])} 退出码 {code}：{stderr.getvalue().strip()[:300]}")
    return code


def build(project_dir, destination, *, force: bool = False) -> Path:
    project, destination = Path(project_dir).resolve(), Path(destination)
    if (destination / "manifest.json").exists() and not force:
        raise WebStoreError(f"{destination} 已有演示样本；要重新生成请加 --force")
    config, package = project / DEMO_CONFIG, project / "fixtures" / "fts-2026-11-30.json"
    for path in (config, package):
        if not path.is_file():
            raise WebStoreError(f"缺少已交付的文件 {path}")
    previous = os.getcwd()
    files = []

    def write(data: bytes, relative: str) -> None:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files.append({"path": relative, "sha256": file_sha256(target), "bytes": len(data)})

    try:
        os.chdir(project)  # 配置里的相对路径按当前目录解析
        with tempfile.TemporaryDirectory(prefix="pigsy-web-demo-") as tmp:
            database, snapshot_path = Path(tmp) / "demo.sqlite", Path(tmp) / "snapshot.json"
            _quiet(["run", "--config", DEMO_CONFIG, "--db", str(database), "--observed-at", OBSERVED_AT])
            _quiet(["metrics", "--config", DEMO_CONFIG, "--db", str(database), "--at", CUTOFF,
                    "--observation-hours", "336", "--quote-deadline-hours", "72",
                    "--pooled-from", POOLED_FROM, "--pooled-to", POOLED_TO,
                    "--data-class", "simulated", "--save", str(snapshot_path)])
            snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
            spec = webstore.DEMO_BATCHES["web-demo"]
            write(snapshot_path.read_bytes(), f"{spec['directory']}/{spec['snapshot']}")
            uri = f"{database.as_uri()}?mode=ro&immutable=1"
            with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
                for row in snapshot["bundle"]["evidence"]:
                    found = conn.execute(
                        "select raw_json from evidence where source=? and ocid=? and release_id=?",
                        (row[0], row[1], row[2]),
                    ).fetchall()
                    raw = found[0][0] if len(found) == 1 else ""
                    if hashlib.sha256(raw.encode("utf-8")).hexdigest() != row[7]:
                        raise WebStoreError(f"公告 {row[2]} 的原文与冻结 sha256 不一致，样本作废")
                    write(raw.encode("utf-8"), f"{spec['directory']}/notices/{row[2]}.json")
    finally:
        os.chdir(previous)

    (destination / "README.md").write_text(README, encoding="utf-8")
    manifest = {
        "format": webstore.REPLAY_MANIFEST,
        "source_package": "fixtures/fts-2026-11-30.json", "source_sha256": file_sha256(package),
        "config": DEMO_CONFIG, "config_sha256": file_sha256(config),
        "observed_at": OBSERVED_AT, "cutoff": CUTOFF, "pooled_from": POOLED_FROM, "pooled_to": POOLED_TO,
        "batch": {"id": "web-demo", "data_class": snapshot["bundle"]["data_class"],
                  "leads": len(snapshot["report"]["leads"]), "notices": len(snapshot["bundle"]["evidence"])},
        "files": files,
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def main(argv=None) -> int:
    project = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(prog="pigsy-scout-webreplay", description="生成 Web 演示样本（不读 data/，不联网）")
    parser.add_argument("--to", default=str(project.joinpath(*webstore.BUNDLED_ROOT)), help="输出目录")
    parser.add_argument("--force", action="store_true", help="覆盖已有演示样本")
    args = parser.parse_args(argv)
    try:
        target = build(project, args.to, force=args.force)
    except (WebStoreError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(f"演示样本已生成：{target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
