"""G3 本地人工复核。summary 只输出分层计数和人工统计。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from . import calibration as ledger


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["summary", "review"])
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--stage", choices=ledger.STRATA)
    args = parser.parse_args(argv)
    try:
        batch, records, reviews = ledger.load(args.directory, datetime.now(timezone.utc))
        if args.command == "summary":
            print(json.dumps(ledger.summary(records, reviews), ensure_ascii=False, indent=2))
            return 0
        if not sys.stdout.isatty() or not sys.stdin.isatty():
            parser.error("人工复核仅支持交互终端")
        for ref, record in records.items():
            if ref in reviews or (args.stage and record["stage"] != args.stage):
                continue
            print(json.dumps(record, ensure_ascii=False, indent=2))
            print("请打开原文独立判断，勿粘贴原文或个人信息。评论仅供内部核查。")
            judgement = dict(
                reviewed_by=input("复核人代号 > ").strip(),
                intent=input("意图（" + "、".join(ledger.INTENTS) + "）> ").strip(),
                missing_fields=[s.strip() for s in input("缺项（用逗号分隔，无则留空）> ").replace("，", ",").split(",") if s.strip()],
                suggestion=input("判断（" + "、".join(ledger.DECISIONS) + "）> ").strip(),
                reason=input("理由 > ").strip(),
            )
            seconds = int(input("实际耗时（秒）> "))
            judgement["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            ledger.save(args.directory, dict(batch=batch, ref=ref, human_judgement=judgement, human_seconds=seconds))
            print("已保存一条独立人工判断。")
            return 0
        print("没有待复核的样本。")
        return 0
    except (ValueError, OSError, EOFError, TypeError, AttributeError, KeyError, OverflowError, RuntimeError):
        print("复核失败，请检查两份本地校准文件、留存期限、输入版本和人工字段。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
