"""导出可重复的 OpenAPI 契约到 api/openapi.json。

    uv run --frozen --project api python -m api.export_openapi           # 写入
    uv run --frozen --project api python -m api.export_openapi --check   # 只比对，不一致时退出 1

输出按键排序、固定缩进，不含地址或时间，因此同一修订多次导出逐字节一致。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .app import create_app

OPENAPI_PATH = Path(__file__).resolve().parent / "openapi.json"


def render() -> bytes:
    return (json.dumps(create_app().openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.export_openapi")
    parser.add_argument("--check", action="store_true", help="只比对 api/openapi.json 与当前导出")
    args = parser.parse_args(argv)
    content = render()
    digest = hashlib.sha256(content).hexdigest()
    if args.check:
        current = OPENAPI_PATH.read_bytes() if OPENAPI_PATH.is_file() else b""
        if current != content:
            print(f"不一致：api/openapi.json 与当前导出不同（当前导出 sha256 {digest}）")
            return 1
        print(f"一致：api/openapi.json sha256 {digest}（{len(content)} 字节）")
        return 0
    OPENAPI_PATH.write_bytes(content)
    print(f"已导出 api/openapi.json sha256 {digest}（{len(content)} 字节）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
