# G2 需求批次指标复核

基线 3dc76bb。A2、A6。按本轮授权，由 Codex worker 使用离线合成样例、临时库和组件测试执行。检查 D6 跨站归并后同号事件、错误引用与时限，工作概览按需求批次展示两种确认率。实时状态和冻结报告各自独立，旧服务缺数不推算。

## 结果

Codex 专项复核通过。核对了事件唯一约束、推进引用、撤销后的回算、概览的空值兼容、合计和前端显示。联合结果见 G2-METRIC-REVIEW.md。

- 未复现跨站事件编号碰撞。demand_lead_events.event_id 在全库唯一，推进引用的报价须属于本条线索。合成双批次测试中，转载试图复制原帖报价编号及直接引用原帖报价推进均被拒绝。转载用自身报价成功推进后，按组内最早确认计算已超期，归并后为 0/1、超期 1，确认 1/1，撤销后恢复 1 个限时有效推进。本项只增加测试，未改动报价算法。
- GET /api/v1/admin/overview 的需求批次及合计新增可选 confirmation_rate 与 contacted_confirmation_rate。各项取核心同时点的成熟读数，合计累加分子分母，按核心函数求比例。合成分批次结果汇总为 5/100 和 5/10。任一批缺失对应数据，该项合计不推算。零分母为 0/0、暂无数据。实时确认数不作分子。
- 工作概览在管理工作台有配置、无冻结报告时展示需求线索三种比率，与工作台商机分开。旧响应缺字段继续可读，显示未提供。演示和冻结报告逻辑未改。

## 复验

- api/.venv/bin/python -m unittest tests.test_demand_reposts.RepostTests.test_link_does_not_let_advance_borrow_quote_or_reset_deadline api.tests.test_workbench_overview api.tests.test_openapi 通过 29 项。首次沙箱不允许绑定回环端口，经批准复跑，临时库和随机端口，未连试用库。FastAPI 有既有 on_event 弃用提示。
- api/.venv/bin/python -m api.export_openapi --check 通过，SHA-256 为 fd8e91f3818b3707b073133c5624e84d85136c7c0ac884057f2cae5b48d84e25。已同步 frontend 的生成类型。
- frontend 的 npm test -- src/workbench-overview.test.tsx 通过 13 项。npm run typecheck、npm run build、相关文件 lint、git diff --check 退出码均为 0。Vite 提示主脚本 990.81 kB，gzip 291.28 kB。既有 overview.tsx 第 201 行渲染时读取 Date 的 purity 警告保留。未做真人浏览器验收。
- 联合回归发现读取受阻的严格响应断言缺两项确认率。异常路径显式返回两项 null，直接读模型和 HTTP 的 UNAVAILABLE 整体相等断言保持严格，明细仍拒绝。修正后 api/.venv/bin/python -m unittest api.tests.test_demand_read_guard api.tests.test_workbench_overview 共 39 项通过，含与前述回归重复的用例。
