# Pigsy Scout 项目交接 · 2026-12-01

第一版内部 CLI 已通过 A1–A6 验收。两个真实采购批次已冻结，均无实际外联、买家确认或有效报价。接手后的第一个运营节点是 **12 月 15 日按原批次复算**。本文中的日程使用北京时间，命令中的时间使用 UTC。

## 从哪里接手

| 项目 | 接手时的状态 |
|---|---|
| 仓库 | `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`。本地 HEAD 为 `22798df`，本地记录的 `origin/main` 为 `e7c5fa8`，标段修复待推送。 |
| 已交付能力 | 配置驱动的采集、证据入池、硬规则筛选、分类 ROI 排序、询价或 Demo 验证、按批次复算指标。开放需求认领和供应商自助维护留待后续阶段。见[产品验收标准](V1-ACCEPTANCE.md)和[运行说明](README.md)。 |
| 最近修复 | `22798df` 从采购公告的 `tender.lots[].id` 读取标段，按采购流程、轮次、标段绑定验证任务。Dundee 的两个独立标段现在分别计数。旧格式快照沿用冻结时的算法。该修订全量 197 项测试通过。[测试记录](data/ops-001/09-unittest-full.log) |
| 运营资料 | 两批的 SQLite 库、公告原文、白名单、输入和快照都在本机 `data/ops-001/` 和 `data/ops-002/`，Git 未跟踪。换机接手需要连同这两个目录移交，单独克隆远程仓库只能恢复已推送的代码和样例。 |
| 执行分工 | Codex 把握方向、拆分任务和验收。编码、运行 CLI 和验证由 ZCode 调用 GLM-5.4。已用低档思考，最高 xhigh。按 1M 上下文计，目标低于 60%，接近时写交接并换会话，上限 70%。[项目约定](AGENTS.md) |

开发验收样例的 5/100 买家确认率、5/10 已联系确认率和 2/5 限时报价率均来自合成数据。真实运营结果见下表。实现历史按[采集](M1.md)、[筛选与排序](M2.md)、[验证与指标](M3.md)查阅。

## 两批运营结果

| 批次 | 冻结成员 | 业务处理结果 | 首次可复盘时间 |
|---|---|---|---|
| ops-001 · 通用采购 | 2 份英国 Find a Tender 公告，3 条线索。采用终态快照 `snapshot-ops-001-final.json`。 | Dundee 两标段处于现场餐饮资格预审，运营关闭两项任务；Abri 拟直授既有邮政供应商，保留在入池分母。 [报告](data/ops-001/REPORT.md) | 12 月 15 日 12:35:01，3 条全部满 336 小时。 |
| ops-002 · 印刷品 | 固定 11 月窗口。品类终版 v2 含 21 条公告记录、20 个采购流程、20 条线索。另有 164 条全行业线索用于采集诊断。 | 5 项涉及印刷或印刷管理的项目已过截止。8 个内部分派任务均由运营关闭。符合国内印厂直接报价条件的线索与正式内部询价单均为 0。[终版报告](data/ops-002/REPORT.md) · [逐条缺项清单](data/ops-002/03-triage.md) | 12 月 15 日 13:07:41 首条成熟，13:41:38 全部成熟。 |

两个批次在各自冻结时点的**买家需求确认率和限时有效报价率均为 0/0，暂无数据**。确认率以全部观察期已满的入池线索为分母，含未联系、已淘汰的线索。报价率以首次合格确认后已满 72 小时的需求为分母，只有有效报价和买家对该报价的推进都按时才计入分子。开任务和运营关闭任务都不构成买家反馈。

## 印刷品跟进要点

- **Caerphilly 市政账单**涵盖文件合并、印刷和英国本地邮寄，投标截止为 12 月 18 日 12:00（伦敦）。公开材料缺印量、账单格式、纸张和单独分包条件。取得 Proactis 招标文件后，可据此判断是否存在独立印刷委托。[逐项记录 B1](data/ops-002/03-triage.md)
- **BBC Countryfile 日历**的提问截止为 12 月 8 日 14:00，投标截止为 12 月 22 日 14:00（伦敦）。承包方自筹生产和销售费用，£1,500 万是预计销售额。已作为潜在承销商的分包线索归档；重新评估需要实际委托方、印量、规格及交付要求。[逐项记录 C1](data/ops-002/03-triage.md)
- **North York Moors 杂志**有 80,000 册、纸张、尺寸、装订及交货条件，投标和样张均已于 11 月 30 日截止。可保留作下一周期提前探测的样例。[逐项记录 A1](data/ops-002/03-triage.md)

本轮日期接口返回 152 条公告记录。官方搜索补入 16 条，其中 CPV 79810000 分类带出了关键词漏掉的日历和停车票。下一批建议继续在采集前固定窗口，联合使用采购分类、关键词及采购方公告页，并优先检查截止日期和交付范围。日期接口按更新时间筛选，网页搜索按发布日期筛选，两端总数不能直接换算为漏检率。[采集范围与覆盖限制](data/ops-002/REPORT.md)

## 如何复核和续算

在项目根目录运行以下命令。复核 12 月 1 日的历史结果只需要快照；12 月 15 日复盘还需要同批数据库、原始运营输入及白名单。第二批采用带 `print-cohort-v2` 的品类文件。整段运行 ops-002 的 `reproduce.sh` 会从在线采集开始，单看历史数字使用下面的入口。

**复核两份终版快照**（Bash，离线）：

```bash
cd /Volumes/ExternalSD/projects/pigsy-scout
for batch in ops-001 ops-002; do
  dir="data/$batch"
  case "$batch" in
    ops-001) snapshot="$dir/snapshot-ops-001-final.json"; cutoff_file="$dir/final-at.txt" ;;
    ops-002) snapshot="$dir/snapshot-ops-002-print-cohort-v2.json"; cutoff_file="$dir/metrics-at.txt" ;;
  esac
  python3 -m pigsy_scout metrics --config "$dir/$batch.json" \
    --from-snapshot "$snapshot" --at "$(cat "$cutoff_file")" \
    --observation-hours 336 --quote-deadline-hours 72 --data-class operational \
    --pooled-from 2026-12-01T00:00:00Z --pooled-to 2026-12-01T23:59:59Z || break
done
```

**复盘两个完整批次**。在北京时间 12 月 15 日 13:41:38 或之后执行，以实际 UTC 截止时间读取现有运营记录。逐批记录分子、分母、成熟条数、外联数及对应证据；用新的截止时间命名复盘结果，保留首日快照。

```bash
cd /Volumes/ExternalSD/projects/pigsy-scout
cutoff=$(date -u +%Y-%m-%dT%H:%M:%SZ)
for batch in ops-001 ops-002; do
  dir="data/$batch"
  case "$batch" in
    ops-001) evidence="$dir/evidence-list-operational.json" ;;
    ops-002) evidence="$dir/evidence-list-print-cohort-v2.json" ;;
  esac
  python3 -m pigsy_scout metrics --config "$dir/$batch.json" --db "$dir/$batch.sqlite" \
    --inputs "$dir/inputs-operational.json" --evidence-list "$evidence" --at "$cutoff" \
    --observation-hours 336 --quote-deadline-hours 72 --data-class operational \
    --pooled-from 2026-12-01T00:00:00Z --pooled-to 2026-12-01T23:59:59Z || break
done
```
