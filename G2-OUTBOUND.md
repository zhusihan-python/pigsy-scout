# S4-d3 外发补录与成熟确认率复核

基线 3dc76bb，2026-12-13。Codex 分派至独立 Codex worker，未调用 GLM。按 V1 A2、A5、A6 实施。Codex 专项复核通过。已核对独立文件、事务、时点、跨模式拒绝和确认率。读取受阻的响应已显式给出两项空值，相关复验见 G2-QUOTE-AUDIT.md。

## 结论

- 直接修改冻结清单或通过新批次重导同帖仍被拒绝。旧检查包含这两项，不能据此推断回执可否追加。真实缺口在于此前没有独立补录外发的入口，可能低估已联系覆盖。
- 已通过 [import-evidence](DEMAND-PILOT.md) 提供独立外发文件。服务记录补录时点，不允许填写确认、推进或伪造录入时刻。整份事务回滚，重复提交幂等，原指纹不变。兼容旧库，首次补录时添加独立时间表。受影响入口包括 CLI、需求试点 HTTP 与 HTML、工作台需求详情和概览。该功能只登记外发证据。
- 新增问题为旧 HTML 用实时买家确认数除以成熟需求总数，观察期后确认会抬高确认率。现在实时确认与通过验证数照常显示。成熟率和已联系确认率按截至读取时刻已录入、在观察期截止当刻或之前发生的确认计入，按独立需求去重，未满批次不计分子分母。已联系包含窗口内外发和买家来向确认或推进。联系人可能是转述人。报价时限仍按实际首次确认开始。
- 旧清单外发没有单笔补录时间，按发出时刻判断可见。新补录在发出和录入均可见后才参与转载去重、详情和统计。未对历史数据回填、改写或代发。

## 证据

临时合成库和离线样本，未访问试用服务。沙箱初次禁止临时回环绑定，经审批复验。专项 122 项通过，17.356 秒。出现既有资源释放及 FastAPI 旧事件钩子警告。首次加入 api.tests.test_demand_read_guard 的检查出现 3 项概览不可用响应断言差异，已交概览 worker 复核并单独记录。

```sh
api/.venv/bin/python -m unittest tests.test_demand_outbound tests.test_demand_pilot_counts tests.test_demand_pilot tests.test_demand_reposts tests.test_demand_evidence tests.test_web_demand_simulation_boundary api.tests.test_demand_center api.tests.test_demand_links
```

- 运营与模拟两个临时回环服务均以真实 CLI 提交并回读。同类补录新增 1，重复新增 0，跨类别均拒绝。原清单复导后外发仍为 1，买家确认和报价分母均为 0。
- 3 条成熟线索中一条在截止当刻确认，另一条晚 1 秒，均在之后补录。读取补录前分子为 0，补录后为 1/3，实时确认仍为 2，报价分母仍为 2。
- 多批次在不同成熟时点的确认率为 1/4、2/6，已联系确认率为 1/3、2/4。报价分母均为 2。

专项代码 SHA-256 前缀为 demand_pilot 144ec730、demand_outbound 6a8c194a、demand_evidence bc0c51da、demand_reposts d5256e18、demand_center 89e7bcfa、test_demand_outbound fe6d8f57、test_demand_pilot e379c3b2、test_demand_pilot_counts f1e5be51。
