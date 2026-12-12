# G2 商机数量与报价时限复核

Codex 复核通过。已检查商机级时限与任务级状态分离、两种时限对照、旧验收差异及最终补验范围。

2026-12-13，基于 main 的 3dc76bb，由 Codex worker 按用户授权实施。A2、A6。只用合成记录、离线回放和临时库，不操作试用库。

## 复核结论

- S1-w2、S1-w4 无显式归并或轮次标段不同，维持两条商机。S1-w3、S1-w5 通过旧链接读取已归并商机的核查与操作。物理引用不改写。参考 api/tests/test_opportunity_merge.py。
- S3-w2 应按采集次数区分第二、三次运行。S4-w3 不能在更正公告发布前计入新证据。原复算脚本、时间点与断言不变。
- API 的商机列表与分析按商机聚合两份确认。运营候选和 YouTube 唯一需求按旧键绑定至现行键，保留首条来源，复用受权任务。参考 api/tests/test_analytics_live_visibility.py 与 api/tests/test_opportunity_creator_links.py。
- 另行发现实时概览和商机核查详情把后续任务的按时推进误算为商机按时推进，详情还可能显示较晚的确认。冻结批次和商机中心逐条复算原本已使用同需求首次确认，未改写既有报表。

## 修正与复验

在 pigsy_scout/webfollow.py 共享逐商机的确认、推进汇总逻辑。选择最早可见确认，加首个任务的冻结报价时限。每个任务仍只认自己确认、报价、推进的链条，任务原期限与状态保持不变。商机验证通过仍按事实展示，超期推进单列。

tests/test_webfollow_merge_deadline.py 初测 2 失败、1 通过，复现超期 1 秒仍算按时、详情确认时间错选。修复后 3 项通过，再将两任务时限分别设为 72 和 96 小时，首建任务晚一天确认，截止边界、晚 1 秒与单任务对照均通过。初轮临时快照专项测试在沙箱因禁止绑定回环受阻，获准后 51 项通过。

## 联合验证

本机证据在 `data/governance-20261212/G2/count-audit-evidence/`。用项目 api/.venv/bin/python、3dc76bb 临时归档（排除 data 和 frontend）叠加所列变动文件。源码和测试的 SHA-256 见 source.sha256 和 final/source.sha256。离线测试第一次在沙箱绑定回环受阻，经允许后在独立副本重跑。日志内既有 FastAPI 弃用提醒和预期异常测试的堆栈。

- `tests/offline_guard.py` 核心专项 166/166 通过，无跳过，日志 core-local.txt。按 tests 模块名依次覆盖 test_webfollow_merge_deadline、test_webfollow、test_webfollow_w5、test_webfollow_whole_notice、test_webfollow_platform_spelling、test_webfollow_same_opportunity_task、test_demand_pilot、test_demand_pilot_counts、test_demand_reposts、test_demand_evidence、test_demand_outbound 和 test_web_demand_simulation_boundary。
- 快照间仅测试 test_demand_outbound 新增 CLI 用例、api/workbench_overview.py 异常返回明确补两个空值和 api/tests/test_demand_read_guard.py 对应断言更新。补跑 test_demand_outbound 5/5 通过（outbound-local.txt），工作概览及需求读取保护两组 39/39 通过（final/recheck.txt）。与前轮有重叠。OpenAPI 同步检查通过，Git 差异格式检查通过。
- 前后两快照分别运行 G2/recompute.py。最终 38 项与 d2-creator-evidence/joint/report.json 逐一比较，判定和差异字段未变化，26 一致、12 差异、0 异常、0 跳过。S3-p4 每次新临时库产生的需求 ID 不同，预期 ID 与实际 ID 同步变化，均只入池一条。证据见 final/report/report.json 与 final/compare.txt。保留原复算规则。
- API 全量 `tests/offline_guard.py discover -s api/tests -t .` 首轮 431 项，428 通过，3 项失败、0 跳过。失败项均位于 test_demand_read_guard，分别是 BlockedOverviewTest 的 1 项及 JointReadGuardTest 的 2 项，原因均为概览不可用时新增的两项确认率空值。见 api-local.txt。以上三项均在最终的 39 项复验中通过。API 分轮覆盖 431 项，不重复累加；未在最后快照重跑无关 API 用例。最后一次比对，15 项相关实现、契约和测试的文件清单及 SHA-256 与最终快照一致。
