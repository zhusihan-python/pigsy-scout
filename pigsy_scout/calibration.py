"""独立人工复核。只接受两条路径的校准样本，不使用自动判断或业务库。"""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from .find_tender import notice_url
from .pathb_comments import comment_permalink

FILES = {"A": "ledger-a.json", "B": "private-ledger-b.json"}
STRATA = ("tender", "planning", "comment")
INTENTS = ("明确求购", "缺货", "替代", "DIY学习", "一般兴趣", "无法判断", "采购预告")
DECISIONS = ("继续", "待核实", "放弃")
FIELDS = {"reviewed_by", "reviewed_at", "intent", "missing_fields", "reason", "suggestion"}
# 本轮 G3 台账文件副本的清理期限比部分评论的授权到期时间早。
CUTOFF = datetime.fromisoformat("2027-01-08T00:00:00+08:00")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def instant(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "时间缺少时区")
    return dt


def text(value):
    return isinstance(value, str) and bool(value.strip())


def digest(value):
    return sha256(value.encode()).hexdigest()


def read_local(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1, "文件缺失或存在链接")
    return path.read_bytes()


def load(directory, now):
    """按整批文件指纹绑定每份判断，不接受新批次套用旧复核。"""
    directory = Path(directory).absolute()
    require(directory.resolve() == directory and directory.is_dir(), "台账目录不合法")
    inputs, records, keys = {}, {}, set()
    for path, name in FILES.items():
        raw = read_local(directory / name)
        inputs[path] = sha256(raw).hexdigest()
        doc = json.loads(raw)
        meta = doc["_meta"]
        require(meta["sealed"] is False and meta["data_nature"] == "real", "只允许真实校准台账")
        require(isinstance(doc["records"], list) and doc["records"], "缺少校准样本")
        for r in doc["records"]:
            require(r["group"] == "calibration" and r["path"] == path and r["data_nature"] == "real"
                    and r["ingest_detail"]["data_class"] == ("real" if path == "A" else "operational"),
                    "样本分组、路径或数据类别不符")
            require(r["human_time"] is None and r["human_judgement"] == dict.fromkeys(FIELDS),
                    "输入不是未复核的原始台账")
            stage = r["stage"] if path == "A" else "comment"
            require(stage in (STRATA[:2] if path == "A" else STRATA[2:]), "未知分层")
            if path == "B":
                require(r["retention"]["youtube_derived"] is True and
                        now < min(CUTOFF, instant(r["retention"]["expires_at"])), "评论已过留存期")
            key, signal = r["dedup_key"], r["signal_id"]
            expected = ("find_tender" if path == "A" else "youtube_public_api")
            require(text(r["group_key"]) and signal.startswith(path + ":") and text(signal[2:])
                    and key == "|".join([expected, r["group_key"], signal[2:]]), "样本来源键不符")
            ref = digest(signal)
            require(key not in keys and ref not in records, "重复信号")
            keys.add(key)
            require(instant(r["time"]["observed_at"]) <= now, "尚未观察到该样本")
            if path == "A":
                require(re.fullmatch(r"[0-9]{6}-[0-9]{4}", signal[2:]), "公告编号格式错误")
                link = notice_url({"id": signal[2:]})
            else:
                require(r["video"]["video_id"] == r["group_key"], "视频分组错误")
                link = comment_permalink(r["group_key"], signal[2:])
            require(r["source_link"] == link, "证据链接与来源不符")
            # 仅向人工交互入口提供核查所需的字段。
            records[ref] = dict(stage=stage, observed=r["time"]["observed_at"], source=r["source_link"],
                                title=r["facts"]["title"] if path == "A" else r["video"]["title"],
                                excerpt=r["evidence_excerpt"] if path == "B" else None)
    batch = digest(inputs["A"] + inputs["B"])
    reviews = {}
    for file in directory.glob("private-review-*.json"):
        review = json.loads(read_local(file))
        ref = review["ref"]
        require(ref in records and file.name == filename(ref) and ref not in reviews, "错配或重复复核")
        validate(review, batch, records[ref], now)
        reviews[ref] = review
    return batch, records, reviews


def filename(ref):
    return f"private-review-{ref}.json"


def validate(review, batch, record, now):
    require(set(review) == {"ref", "batch", "human_judgement", "human_seconds"}
            and review["batch"] == batch, "复核与输入版本不符")
    j = review["human_judgement"]
    require(set(j) == FIELDS and j["intent"] in INTENTS and j["suggestion"] in DECISIONS
            and text(j["reason"]) and text(j["reviewed_by"]), "人工判断不完整")
    require(isinstance(j["missing_fields"], list) and all(map(text, j["missing_fields"])), "缺项格式不符")
    require(instant(record["observed"]) <= instant(j["reviewed_at"]) <= now, "复核时间不合法")
    require(type(review["human_seconds"]) is int and review["human_seconds"] > 0, "请输入实际耗时秒数")


def save(directory, review):
    """每条独立发布。复查等待期间的输入变化与过期，不覆盖并发复核。"""
    now = datetime.now(timezone.utc)
    batch, records, reviews = load(directory, now)
    ref = review["ref"]
    require(ref in records and ref not in reviews, "无对应待审样本")
    validate(review, batch, records[ref], now)
    with NamedTemporaryFile(dir=directory, prefix='private-draft-', suffix='.json', mode="w", encoding="utf-8") as f:
        json.dump(review, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, Path(directory) / filename(ref))


def summary(records, reviews):
    result = {}
    for stage in STRATA:
        refs = [ref for ref, item in records.items() if item["stage"] == stage]
        done = [reviews[ref] for ref in refs if ref in reviews]
        seconds = [r["human_seconds"] for r in done]
        counts = Counter(r["human_judgement"]["suggestion"] for r in done)
        result[stage] = dict(total=len(refs), reviewed=len(done), pending=len(refs) - len(done),
                             decisions={k: counts[k] for k in DECISIONS},
                             total_seconds=sum(seconds) if done else None,
                             median_seconds=median(seconds) if done else None,
                             continue_share=counts["继续"] / len(done) if done else None)
    return result
