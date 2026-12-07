# UI 2.0 M3 · 真实数据只读接入

启动条件为 M0–M2 远端 main 与本地一致。先读 AGENTS.md、V1-ACCEPTANCE.md、UI2-MIGRATION.md、HANDOFF.md。ZCode GLM-5.4 低，项目 /Volumes/ExternalSD/projects/pigsy-scout。每个会话在本文末追加设置、基线、变更、指纹、命令、证据位置、受阻项。280k 前交接。版本敏感操作遵循 find-docs。Codex 终审。禁止提交推送本阶段。

## M3-A 数据与 API · A1/A2/A3/A6

先盘点真实工作台、调度记录与 ops-001/002 最终快照的关系，明确 ID、状态、重复及缺失映射，登记后实现。仅写 api/ 与本记录。显式本地配置只读打开指定来源，不接受请求指定路径，不初始化或迁移运营库，不启动采集、调度和外联。验证使用隔离一致性副本，前后核对原始数据。严禁输出密钥、本机路径、联系人和原始敏感内容。真实数据不可混入演示、回放或测试记录。

延续 /api/v1 错误、分页、排序和 meta 规范，保留 mode=demo 兼容。overview、opportunities 增加显式 mode=real，新增 scouts、metrics 及按 ID 查商机详情。不可用时明确原因，禁止退回样例或伪造零值。列表、汇总和下钻共用口径，保留真实业务状态，禁止将筛选通过当成买家确认。Scout 分开展示配置启用、实际最近运行状态、时间、失败摘要与下次计划，无记录为未知。指标复用 metrics.py，按批次、来源、配置版本、冻结截止时间输出分子、分母、比率和未成熟数。两项核心指标按 V1，另列已联系确认率。无成熟分母显示暂无数据，按需求去重，不平均批次率，不提前使用未来截止时间。

先发布 OpenAPI 与字段映射供 B 使用。复核真实两批与冻结报告逐项一致，覆盖重复、未成熟、零分母、跨页详情、缺库、混入样例、只读及错误脱敏。成熟正例仅以合成数据测试。执行 API 和旧版离线回归。另开回环端口，保留 8802 演示与已有服务。

## M3-B 工作台 · A1/A5/A6

仅写 frontend/ 和本记录。先做模式与页面设计及测试，待 A 发布契约后生成类型并接入。演示与真实显式区分，缓存键含模式和筛选，切换清除旧详情。概览、商机列表与详情、探测管理只读状态表、核心指标明细展示来源及截止时间。真实未配置、空、失败、未知、未成熟分开表达，禁止用模拟数据填补。保持旧版入口。

验收要求类型、构建、单测通过，真实隔离副本同源联调，验证筛选分页、跨页深链、状态下钻、指标复算、切换模式与服务中断。桌面及移动截图留本机并脱敏，记录最终 bundle 与 OpenAPI 指纹。A/B 分别标明真实、回放、模拟、跳过与失败。

## M3-A 交付记录

### M3-A · 设置与完成标准（ZCode GLM-5.4，2026-12-07）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `5c6590b`（`git log -1` 与交付单基线一致）。ZCode，模型 GLM-5.4，思考强度低（会话内无法读取核实，确信度：中）。只写 `api/` 与本记录。未提交、未推送。已有服务未动：8802（PID 93499）、8943–8946。

**完成标准**（机械判定）
1. `uv run --frozen --project api python -m api.export_openapi --check` 退出 0，sha256 登记在下文。
2. `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` 退出 0，且覆盖：成熟正例、重复、未成熟、零分母、跨页详情、缺库、混入样例、只读、错误脱敏。成熟正例只用合成数据。
3. 对隔离副本起服务，`mode=real` 的 `metrics` 两批逐项等于终版快照内保存的报告（确认率、已联系确认率、报价率三项的分子分母、`counts`、按来源与配置版本分组），核对脚本退出 0。
4. 原始数据文件（两库两快照、运营库）在核对前后的 sha256 相同，且目录内没有新增 `-wal` / `-shm` / `-journal`。
5. 旧入口离线回归 3.11 与 3.14 各退出 0。
6. 另开回环端口提供 `mode=real`，8802 进程 PID 与启动时间不变。

### M3-A · 数据源盘点与映射登记（实现前登记）

盘点方式：以 `file:…?mode=ro&immutable=1` 只读打开，只读表结构、行数和字段名，未输出记录内容。

| 来源 | 性质 | 现有内容（行数） | 与终版快照的关系 | 处理 |
|---|---|---|---|---|
| `data/workbench.sqlite` | 正式运营库（`web.py` 默认库，非 `--replay`） | sources 11；scouts、scout_versions、scout_schedules、scout_schedule_runs、runs 均为 0 | 与 ops 批次无关：ops 批次用的是各自的批库 | Scout 页显示 0 个探测、无调度与运行记录（真实空值，不是「未知」） |
| `data/ops-001/ops-001.sqlite` | 真实采购批次库 | evidence 2、process_current 2、rule_decisions 3、validation_tasks 2（均已关闭、withdrawn）、validation_events 2 | 终版快照 `snapshot-ops-001-final.json`：线索 3、任务 2、事件 2，冻结截止 `2026-12-01T04:42:56Z`（等于 `final-at.txt`）；库文件修改时刻与截止同分钟 | 指标取自快照；标题、买方、筛选决定取自库 |
| `data/ops-002/ops-002.sqlite` | 真实采购批次库 | evidence 168、process_current 164、rule_decisions 655（pass 624 / reject 31，规则版本 1.0.0，配置版本 ops-002-1）、validation_tasks 8（均已关闭、withdrawn）、validation_events 8 | 终版快照是品类终版 `snapshot-ops-002-print-cohort-v2.json`：证据 21、线索 20（ops-002-1 为 5，ops-002-1+web-replay 为 15）、任务 8、事件 8，冻结截止 `2026-12-01T05:44:45Z`（等于 `metrics-at.txt`） | 同上；另 143 个流程属全行业采集诊断，不是品类终版成员，不进列表也不进分母 |
| `snapshot-ops-001-cutoff`、`snapshot-ops-002`（v1）、`snapshot-ops-002-v2`、`10-metrics*.json` 等 | 已被取代的中间产物 | — | 报告只采用 HANDOFF 指定的两份终版 | 不登记为来源 |
| `data/workbench-replay.sqlite` | 回放演示库 | scouts 0 | — | 属于演示，不是真实来源 |
| `data/` 下其余 `workbench*.sqlite`（p0-analysis 的 live、qa-sources、web-*、forum-pilot、demand-quality 等） | 试点、隔离、回放或验收副本 | 各有 0–4 个探测 | 未在 HANDOFF 或 REPORT 中登记为运营库 | 默认不纳入；见待确认 D1 |

**ID**　商机 id 为 `{batch_id}-{sha256(lead_key) 前 12 位}`，`lead_key` 是快照里的 `[OCID, 轮次, 标段]`。同一批内线索已由 `metrics.py` 按需求去重；Dundee 的两个标段是两条独立线索（不同标段，不是重复）。跨批出现同一 OCID 时，汇总只计一次，归属首次入池最早的批次，并在响应里给出合并数。

**状态映射**（列表、汇总、下钻共用同一函数）
| API `status` | 真实条件 |
|---|---|
| `verified` | 观察期内有买家确认事件（`metrics.py` 的 `confirmed`） |
| `rejected` | 该线索轮次与标段的最新筛选决定为 `reject` |
| `passed` | 最新筛选决定为 `pass`，且未确认 |
| `pending` | 其余：决定为 `verify`，或该线索没有筛选决定（如网页补入的 15 条从未执行筛选规则） |

筛选结果另以 `screening`（`pass` / `verify` / `reject` / `null`）原样给出，验证任务的状态与结果另列。筛选通过不等于买家确认。漏斗沿用 M1 已确认的口径：`entered` 含淘汰，`passed` 含 `verified`。

**字段来源**　指标全部由 `metrics.load_snapshot` 复算（复用 `metrics.py`，不另写公式），截止时间取快照内冻结的 `cutoff`，不用当前时间。标题、买方取批库 `process_current` 最新一版公告的 `title`、`buyer_name`（公开公告字段）。Scout 取运营库的 scouts、scout_versions、scout_schedules、scout_schedule_runs。

**不输出的内容**　公告原文 `raw_json`、任务负责人 `owner`、`payer_keys`、`question`、事件 payload、任何文件路径、密钥。错误响应只给错误码和固定文案，不带异常原文。

**本地配置**　启动参数 `--real-config <文件>`（或环境变量 `PIGSY_UI2_REAL_CONFIG`）指定一个 JSON：运营库路径与批次清单（批次 id、快照、批库）。相对路径按配置文件所在目录解析。请求不能指定路径。未提供配置时 `mode=real` 返回 503 `real_not_configured`。配置文件为 `api/real.local.json`，只含仓库内相对路径。

**打开方式**　一律 `mode=ro&immutable=1`，不调用 `store.connect`，不建表、不迁移、不启动采集或调度。请求不产生任何写入。

### M3-A · 待确认项（已按推荐值实现，可退回）

- **D1「真实工作台」指哪个库**。推荐并已采用：`data/workbench.sqlite`（代码默认的正式库，探测与调度均为 0 行）。另一种解读是把 `data/p0-analysis/final/state/live/workbench.sqlite`（2 个探测、11 次运行）当作真实工作台。两者产出不同：后者会让 Scout 页出现 2 个探测和真实运行记录。
- **D2 状态映射**见上表。另一种做法是把验证任务的存在视为 `passed`。已采用「按筛选决定」，因为任务可以由运营在筛选前手工建立。
- **D3 `new_today` 的时间基准**。真实模式没有可用的「现在」口径，已采用各批冻结截止所在北京自然日；两批均为 0。

## M3-B 交付记录

### M3-B · 设置与完成标准（ZCode GLM-5.4，2026-12-07）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `5c6590b`。ZCode，模型 GLM-5.4，思考强度低。只写 `frontend/` 与本记录；未提交、未推送，未写运营库，未外联。

**完成标准**（机械判定）

1. 模式隔离与页面：`frontend/` 下 `npm run typecheck`、`npm test`、`npm run build` 均 exit 0，模式隔离、探测表、指标明细用例通过。
2. 集成验收：`npm run gen:api` 后 `schema.d.ts` 与 A 发布的 `api/openapi.json` 指纹一致；类型、构建、单测 exit 0；隔离副本同源联调的 HTTP 与浏览器检查逐项标明通过、失败、跳过、受阻。

**已确认的设计选择**　模式放地址：`?mode=real` 为真实数据，缺省为演示（用户已选）。缓存键以数据模式开头；切换模式时关闭详情并移除另一模式的详情缓存。`/scouts`、`/analytics` 由「未开放」改为只读页面；`/projects`、`/resources`、`/settings` 仍为未开放并保留旧工作台入口。

### M3-B · 第一段：模式隔离、页面与测试（历史记录，接口形状已被第二段取代）

**基线**　开工时 `api/openapi.json` 指纹 `b042a56e6e95…49c9`（仅 health、overview、opportunities，无 real）。基线复跑：typecheck exit 0，28 项单测通过。

**实际改动**（均在 `frontend/src`）

- 模式：`data-mode.ts`（读取、写入、切换、`withMode`）；`api/index.ts` 改为 `apiFor(dataMode)`，live 传输每种模式一个客户端并显式带 `mode`；`api/unconfigured.ts` 为示例构建的真实模式，一律 `real_unconfigured`。
- 隔离：`hooks.ts` 查询键为 `['overview'|'opportunities'|'opportunity-detail'|'scouts'|'metrics', mode, …]`；列表占位数据只在同一模式内沿用；`live.ts` 校验回显 `meta.mode` 与请求一致，否则 `contract_mismatch`；`app-shell.tsx` 切换时移除另一模式的详情缓存并去掉 `selected`，页头来源标识按模式重建。
- 页面：`app-shell.tsx` 加模式切换与来源标识（演示琥珀虚线，真实绿实线，示例构建的真实标「未配置」）；`routes/scouts.tsx`、`routes/analytics.tsx` 新增；`components/scout-table.tsx`、`components/metrics-table.tsx`、`components/data-notice.tsx` 新增；概览、商机列表、详情抽屉、未开放页的链接带上模式。
- 展示口径：无记录显示「未知」，不用空白或推算值；比率由界面用分子 ÷ 分母重算，分母为 0 显示「暂无数据」；未成熟数单列。未配置、不提供、空、未知、未成熟、暂无数据用不同标签，失败走错误卡。演示模式不出现示例指标数字。

**此时尚未接入真实接口**　`getScouts`、`getMetrics`、真实商机详情未实现，等待契约。`ScoutView`、`MetricView` 是界面展示模型，对应 A 契约的适配在第二段完成。

**验证**（契约发布前，模拟与回放，不含真实数据）

| 命令 | 结果 |
|---|---|
| `npm run typecheck` | exit 0 |
| `npx vitest run` | 4 个文件 49 项通过（原 28 项 + 新增 21 项；`live.test.ts` 11、`mock.test.ts` 10、`app.test.tsx` 12、`mode.test.tsx` 16） |
| `npm run build` | exit 0，`index-KCJr2YBs.js` 566.52 kB（gzip 184.64 kB），sha256 `836ff01c27ba…44a1` |
| `npx oxlint` | 0 错误，10 条警告（均为既有规则类别，未新增） |

新增用例覆盖：缺省演示；切到真实后地址为 `?mode=real` 且示例构建只报未配置、不出样例；真实读取挂起时不显示演示行；深链 `mode=real` 不回退样例；切换关闭详情并清缓存、切回不弹回；页内链接与导航保持模式；服务回显演示数据按契约不符处理；真实不可用保留服务原因；探测表区分配置启用、最近运行、失败摘要、下次计划与未知；指标明细重算比率、零分母与未成熟。跳过：live 传输下页头「读取失败」文案无自动化用例（测试环境固定为示例构建）。未做：浏览器截图与同源联调，留到第二段。

**已知情况**　详情抽屉是模态的，打开时页头的模式切换不可点击；带详情的地址被外部改写时详情会按新模式重新读取。未改抽屉行为，交 Codex 判断是否需要调整。

**发现的问题与建议**（未实现）　构建产物单个 JS 为 566 kB，超过 500 kB 提示线，UI2-MIGRATION 已记为 M3 跟进项。

### M3-B · 第二段：按 A 发布的契约接入（ZCode GLM-5.4，低，2026-12-07）

**契约基准**　`api/openapi.json` sha256 `11132d82f17a…86b1`（A 于 12:47:51 发布），`npm run gen:api` 生成 `schema.d.ts` sha256 `6a165e92934a…e810`。会话期间契约变动三次（`b042a56e` → `6adb6d04` → `77220c2a` → `11132d82`），本段全部检查在 `11132d82` 上执行。A 再改契约后，下列检查需重跑。

**实际改动**（`frontend/src`）

- `api/schema.d.ts` 重新生成。`api/real-view.ts` 新增：把 `ScoutsData`、`MetricsData` 映射为展示模型，附运行状态、报价分布、报价与验证结果的中文标签；词汇表外的值原样显示。
- `api/live.ts`：真实客户端增加 `GET /scouts`、`GET /metrics`、`GET /opportunities/{id}`，均显式 `mode=real`；列表支持 `batch_id`。`api/contract.ts` 增加五个真实响应的运行时校验，列表状态与路径不在枚举内即 `contract_mismatch`。示例构建的真实客户端对详情、探测、指标一律 `real_unconfigured`。
- 页面：`routes/scouts.tsx` 只读状态表与启用合计；`routes/analytics.tsx` 按批次、来源、配置版本、跨批合计四段列指标，另有口径参数、报价分布与不可用批次；概览的指标卡片只列批次与合计，真实概览增加来源类别与批次状态；`routes/opportunities.tsx` 真实行显示批次与来源，多批次时提供批次筛选；`routes/opportunity-drawer.tsx` 真实详情按 ID 读取，列出进度、筛选与决定、验证任务、证据与指标口径，空记录显示未知。
- 指标展示：比率由界面用分子 ÷ 分母复算，与服务 `rate` 不一致或 `state` 与分母不符时标「与服务比率不一致」。来源类别（运营数据或模拟数据）与冻结截止时间随指标和页头显示。

**验证**（全部为模拟：`test/real-fixtures.ts` 合成夹具 + jsdom，未连接任何服务，不含真实、演示或回放数据）

| 命令 | 结果 |
|---|---|
| `npm run gen:api` | exit 0 |
| `npm run typecheck` | exit 0 |
| `npx vitest run` | 4 个文件 62 项通过（`live.test.ts` 18、`mock.test.ts` 10、`app.test.tsx` 12、`mode.test.tsx` 22） |
| `npm run build` | exit 0，`index-BS5DWgVD.js` 582.02 kB，sha256 `83d25d896b…f91c`；`index-C89y8Bo0.css` 63.81 kB |
| `npx oxlint` | 0 错误，10 条警告（与第一段相同） |

新增用例覆盖：真实探测映射与未知；指标四段映射、零分母、未成熟、比率不一致标记；详情按 ID 读取与编码；真实列表 `batch_id` 传参与契约外状态被拒；跨页深链读取详情、空记录显示未知、详情失败给出原因与重试；真实指标与列表未配置或失败时不填零、不出样例。

**受阻与跳过**　以下均未执行，不属于通过：

- 真实隔离副本同源联调、HTTP 逐项核对、桌面与移动截图：A 尚未交付供 B 使用的回环端口与隔离副本入口，本会话未启动任何服务、未读取运营库或快照。
- live 传输下页头「读取失败」与来源类别文案：测试环境固定为示例构建，无自动化用例。
- 批次筛选的交互（jsdom 不展开下拉），只验证了深链与传参。

**交给 A 与 Codex 的问题**

1. `LastRun.failure` 在契约中不可为 null，但 `Scout` 的说明写「没有记录时为 null」。B 的校验按可空处理，夹具按说明构造。请 A 统一。
2. `MetricsData` 没有汇总截止字段。B 取各批冻结截止的最晚值显示为「汇总截止」，没有批次时为空。是否需要契约补字段，请 Codex 定。
3. `BatchMetrics`、`TotalMetrics` 的 `quote` 没有 `state`，分组有。B 按分母是否为 0 判定。
4. `RealOpportunitiesData` 的 `data_origin` 为必填，B 只校验未展示；页头的来源类别来自概览与指标。
5. A 的待确认项 D1（真实工作台取哪个库）未定。D1 的结果不影响前端代码，但决定联调时探测页有无数据。

**下一条检查**（新会话从这里开始）

1. 先比对 `api/openapi.json` 指纹是否仍为 `11132d82…`；变了就重跑 `gen:api`、typecheck、test、build。
2. 向 A 取得隔离副本的回环端口与启动方式，用 `frontend/dist` 同源打开，逐项验证筛选分页、跨页深链、状态下钻、指标复算、切换模式与服务中断，截图脱敏后留在本机 `frontend/screenshots/`，并在本记录登记端口、指纹与逐项结果。
3. 核对 A 对上面 5 个问题的答复，必要时调整适配后重跑受影响检查。

### M3-A · 契约发布（供 M3-B 生成类型）· 2026-12-07

契约文件 `api/openapi.json`：65241 字节，sha256 `11132d82f17a01ee10c64769593d2c0179777e805efdb3c4a5afcefd744e86b1`，OpenAPI 3.1.0，6 个路径，全部只有 GET。`export_openapi --check` 退出 0；8804 实例返回的 `/openapi.json` 规范化后指纹相同。后续若我改了契约会重新导出并在本记录登记新指纹；指纹不变就不必重新生成类型。

| 接口 | mode | 说明 |
|---|---|---|
| `GET /api/v1/health` | 无 | 不变 |
| `GET /api/v1/overview` | `demo` 或 `real`，必填 | 响应是 `Overview`（demo）或 `RealOverview`（real）二选一，按 `meta.mode` 区分 |
| `GET /api/v1/opportunities` | 同上 | 原有筛选不变，新增 `batch_id`；real 响应 `RealOpportunities`，`data.items[]` 在原 6 个字段外增加 `batch_id`、`batch_label`、`source`、`config_version`、`buyer`、`screening`、`validation`、`progress`、`evidence_count`；`data.batches[]` 列出每个批次的可用状态；`data.data_origin` |
| `GET /api/v1/opportunities/{id}` | 同上 | demo 返回 `Detail`（与列表项同形）；real 返回 `RealDetail`，在 real 列表项外增加 `cutoff`、`evidence[]`、`tasks[]`、`decisions[]`、`quote`、`metrics_reason`。不存在 404 `not_found` |
| `GET /api/v1/scouts` | 只接受 `real` | `data = {state, reason_code, total, enabled, items[]}`；每项把 `config_enabled`、`next_run_at`、`frequency`、`schedule_state`、`last_run`、`last_run_status` 分列 |
| `GET /api/v1/metrics` | 只接受 `real` | 可选 `batch_id`、`source`、`config_version`；`data.batches[]` 每批一块、`data.total` 去重后的合计、`data.by_source[]`、`data.by_config_version[]`、`data.unavailable[]` |

**B 需要知道的口径**
- 每个指标块（批次、合计、分组通用）：`leads`、`matured`、`immature`、`contacted`、`contacted_confirmed`、`confirmed`、`quote_confirmed`、`quote_immature`，以及三个指标 `confirmation`（买家需求确认率）、`contacted_confirmation`（已联系确认率）、`quote`（限时有效报价率，另带 `buckets` 与 `immature`）。每个指标是 `{numerator, denominator, rate, state}`；分母为 0 时 `rate` 为 `null`、`state` 为 `no_data`，界面应显示「暂无数据」，不要显示 0%。
- 合计是把线索逐条相加后相除，不是各批比率的平均。
- `status` 取值与 demo 相同（`pending` / `passed` / `rejected` / `verified`）。真实数据里 `verified` 只来自买家确认事件；`passed` 只表示筛选规则通过。请勿把 `passed` 文案写成「已确认」。
- `screening.outcome` 为 `null` 表示没有筛选记录，不是通过。
- `meta.as_of`：概览、列表、详情、指标是各批中最晚的冻结截止时间（真实两批为 `2026-12-01T05:44:45Z`），数据不会随当前时间变化；探测页是读取运营库的时刻。
- `data_origin` 为 `operational` 或 `simulated`。真实配置下恒为 `operational`。
- 不可用：未配置 503 `real_not_configured`；配置了但一个批次都读不出 503 `real_unavailable`；运营库读不出时概览里 `active_scouts`、`total_scouts` 为 `null` 且 `scouts_state = unavailable`（不是 0）；单个批次读不出时该批在 `data.batches[]` 里是 `unavailable` 并带 `reason_code`，其余批次照常。未知 `batch_id` 是 422 `batch_unknown`。
- 演示与真实的响应模型都禁止多余字段，联合类型按内容唯一匹配。

### M3-A · 登记更正（实现与核对中发现，以本节为准）

1. **跨批重复需求**。ops-001 里有 1 个需求（同一公告、同一标段）也在 ops-002 品类终版里。两批快照合计 23 条线索，去重后是 22 项需求，该需求归入池更早的 ops-001（04:35:01Z，ops-002 为 05:08:19Z）。去重键是「公告 + 轮次 + 标段」，同一公告的不同标段仍是不同需求。全局列表里 ops-001 为 3 条、ops-002 为 19 条。实现中途我曾只按公告去重，会把 Dundee 的两个标段并成一条，真实副本核对时发现并改正，已加回归测试。
2. **筛选记录**。去重后的 22 条线索全部有筛选决定：通过 17、淘汰 5，没有待核实，也没有买家确认。上一节登记里「网页补入的 15 条从未执行筛选规则」是推测，不成立。真实数据里 `pending` 为 0、`verified` 为 0。
3. **验证任务**。10 项任务分属 10 条需求，全部已由运营关闭（`withdrawn`）；另 12 条需求没有任务。
4. **`new_today`（更正 D3）**。各批冻结截止都在北京时间 12 月 1 日，22 条需求也都在 12 月 1 日入池，所以真实值是 22，不是我在登记里写的 0。它的含义是「冻结截止所在北京自然日内入池的条数」，界面上需要写明截止时间，否则会被误读为今天的数字。
5. **按批次筛选的两种结果**。指标接口按批次筛选时，合计等于该批自己的冻结报告（ops-002 为 20 条，批内不归并）；列表按批次筛选时，结果是全局去重列表的子集（ops-002 为 19 条）。两者相差的就是第 1 条里的重复需求。
6. **指标冻结、其余为现状**。三项指标和线索清单来自冻结快照；标题、买方和筛选决定取自批次库的当前内容。两批自冻结后没有改动，所以目前一致；以后若对这两批重新执行筛选，状态会变而指标不变。

### M3-A · 实际改动（未提交、未推送）

只写 `api/` 与本记录。`frontend/` 我没有改动；工作区里 `frontend/` 的修改属于并行的 M3-B。

| 文件 | 改动 |
|---|---|
| `api/real.py`（新增，568 行） | 真实来源的加载与口径：本地配置、快照复算、商机列表与详情、Scout、指标。所有数据库以 `mode=ro&immutable=1` 打开，不调用 `store.connect` |
| `api/app.py` | `mode` 放开为 `demo` / `real`；真实模式的响应模型；新增详情、`scouts`、`metrics` 三个接口；503 与 `RealError` 处理。`demo` 接口的路径和字段没有变 |
| `api/__main__.py` | 启动参数 `--real-config`（环境变量 `PIGSY_UI2_REAL_CONFIG`）；配置不可用时只打印原因码并退出 2 |
| `api/real.local.json`（新增） | 默认配置，只含仓库内相对路径：运营库和两个批次的快照与批库 |
| `api/openapi.json` | 重新导出 |
| `api/tests/synthetic.py`（新增） | 合成数据夹具：用产品自己的 CLI 建模拟批次（入池、开任务、记事件、冻结快照）和模拟运营库 |
| `api/tests/test_real.py`（新增，23 项） | 真实模式的测试，全部读合成数据 |
| `api/tests/test_openapi.py` | 契约断言更新为 6 个接口和 `mode` 的两个取值 |

没有改动的文件：`api/uv.lock`、`api/pyproject.toml`、`api/demo.py`、`api/export_openapi.py`、`api/tests/support.py`、`test_app.py`、`test_demo.py`。`api/` 19 个文件的逐文件 sha256 在 `data/ui2-m3/fingerprint-api.txt`，清单总指纹 `2f380b955e5803de7c06ba32000f96b7860867ff57520b16fd9d74403e9d58eb`。

### M3-A · 本机联调地址

- **8804（真实数据，隔离副本）**：`uv run --frozen --project api python -m api --port 8804 --legacy-url http://127.0.0.1:8945 --real-config data/ui2-m3/isolated/real.json`，PID 12741，12:51:48 CST 启动，只监听 127.0.0.1，日志 `data/ui2-m3/server-8804.log`。它读的是 `data/ui2-m3/isolated/` 下五个文件的副本，每次请求现读，不缓存。
- **8802（演示）**：未重启，仍是 PID 93499、12:13:48 CST 启动的 M2 进程，跑的是旧代码，不含真实模式。要让它支持真实模式需带 `--real-config` 重启，我没有动。
- 8943–8946 四个旧入口实例未访问、未重启。

### M3-A · 验证（除特别注明外均在最终修订上执行）

| 检查 | 命令 | 结果 |
|---|---|---|
| API 测试（离线保护） | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | `Ran 75 tests`，OK，退出 0（原 52 项加新增 23 项）；日志里没有离线保护拦截或未安装的提示；日志 `data/ui2-m3/api-tests.log` |
| 契约可重复且与服务一致 | `… python -m api.export_openapi --check` | `一致`，退出 0，sha256 `11132d82…86b1` |
| 真实副本核对 | `… python data/ui2-m3/real-verify.py http://127.0.0.1:8804` | `合计 65/65 项通过`，退出 0；输出 `data/ui2-m3/real-verify.txt` |
| 原始数据前后一致 | `cmp data/ui2-m3/originals-before.txt data/ui2-m3/originals-after.txt` | 退出 0；两库、两快照、运营库五个文件的 sha256、修改时间与大小前后相同 |
| 无写入痕迹 | `ls data/ops-001 data/ops-002 data \| grep -cE '…(-wal\|-shm\|-journal)$'` | 0，目录内没有新增这些文件 |

**真实副本核对覆盖的内容**（数据源：真实运营数据的隔离副本；不是录制回放，也不是模拟）
- 数据源与批次：两批可用，批次 id、冻结截止、线索数（3 与 20）与登记一致；`as_of` 等于最晚的冻结截止。
- 与冻结报告逐项一致：每批三项指标的分子、分母、比率等于快照里保存的报告；`leads` / `matured` / `immature` 等于快照；按来源、按配置版本的每个分组等于 `metrics.evaluate` 带同样筛选的输出。
- 独立路径：用 CLI `metrics --from-snapshot` 从同一份副本快照复算，退出 0，三项指标等于快照报告。
- 零分母与未成熟：两批 23 条线索全部未成熟，三项指标都是 0/0、`rate` 为空、`state = no_data`；合计 22 条同样如此。
- 去重：23 条线索去重为 22 项，跨批合并数为 1；同一公告的两个标段仍是两条。
- 列表、汇总、下钻：22 条下钻与列表逐字段一致；漏斗五个数等于按列表状态计数；按状态下钻的 `total` 等于漏斗；跨页详情可打开。
- 只读：核对前后副本与原始文件的指纹不变。
- 不混样例：真实响应里没有样例 id 和「模拟」字样；演示响应里没有真实 id。
- 脱敏：真实响应不含负责人、付款方键、公告原文、任何本机路径。
- 兼容：`mode=demo` 的概览 200，缺 `mode` 422；`scouts`、`metrics` 不接受 `demo`。

**合成数据测试覆盖的内容**（`api/tests/test_real.py`，全部为模拟数据，`data_class = simulated`）
- 成熟正例：确认率 3/5、已联系确认率 3/4、限时有效报价率 2/3，逐项等于 `metrics.py` 的报告。
- 重复：一条需求收到两份相同报价，仍只计 1 条成功、1 个需求。
- 未成熟与零分母：`rate` 为空、`state = no_data`。
- 合计：等于逐条相加，3/5，不是两批比率的平均。
- 跨批去重：同一份快照登记成两个批次，合计仍是 5 条、合并数 5；同一公告的两个标段不合并。
- 跨页详情、筛选排序分页、越界页、未知批次 422。
- 缺库：未配置 503；全部批次不可用 503 且响应里没有 `data`；缺失的数据库文件不会被创建；单个批次损坏时其余照常并在 `batches` 里标出；被改过的快照判为 `snapshot_mismatch`。
- 只读：一整组请求之后，五个来源文件的 sha256 不变，没有生成 `-wal` / `-shm` / `-journal`。
- 错误脱敏：配置错误和运营库不可用时，响应与异常文案里没有临时目录名；失败摘要不含步骤消息原文。
- Scout：配置启用、最近运行、下次计划分列；没有记录的是 `null` 或 `unknown`；空运营库是真实的 0。
| 旧入口回归 3.11.15 | `api/.venv/bin/python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | `Ran 999 tests in 634.151s`，OK，退出 0；04:49:50Z–05:00:24Z；`data/ui2-m3/legacy/legacy-3.11.log` |
| 旧入口回归 3.14.4 | 同上，解释器为 `python3.14` | `Ran 999 tests in 591.833s`，OK，退出 0；05:00:24Z–05:10:16Z；`legacy-3.14.log` |
| 回归后原始数据 | 再次与 `originals-before.txt` 比对 | 退出 0，五个文件指纹不变 |

两份回归日志里都没有离线保护的拦截提示。说明：`python3.11` 不在本机 PATH 上，3.11 用的是 `api/.venv` 自带的解释器；本机 `python3.14` 实际是 3.14.4（M2 记录写的是 3.14.7）。旧套件不导入 `api/`，且回归期间我只改了本记录，没有改代码。

**完成标准对照**

| 标准 | 结果 |
|---|---|
| 1 契约 `--check` 退出 0 并登记指纹 | 达成 |
| 2 API 测试退出 0 且覆盖所列九类情形 | 达成（75 项） |
| 3 真实两批与冻结报告逐项一致，核对脚本退出 0 | 达成（65/65） |
| 4 原始数据前后 sha256 相同、无 `-wal` / `-shm` / `-journal` | 达成 |
| 5 旧入口离线回归 3.11 与 3.14 各退出 0 | 达成（各 999 项） |
| 6 另开回环端口提供 `mode=real`，8802 进程不变 | 达成（8804，PID 12741；8802 仍是 PID 93499） |

### M3-A · 初见审查

以第一次读这段代码的人的角度，一个多疑的资深工程师可能提出的反驳：

1. *「每批的数字是你们自己算的吧？」* 不是。每批的三个指标直接取 `metrics.load_snapshot` 返回的报告；只有跨批合计和分组用 `metrics._tally` 逐条计数，并且测试把分组结果与 `metrics.evaluate` 带同样筛选的输出逐项比对。确信度高。
2. *「去重键为什么带标段？」* 真实数据里 Dundee 一个公告有两个标段，是两项需求。只按公告去重会把它们并成一条——我第一版就是这样错的，真实副本核对时发现并改正。现在同公告同标段在两批出现时只计一次，真实数据里恰好有 1 项。确信度高。
3. *「`status = passed` 会不会被当成买家确认？」* 不会。`verified` 只来自 `metrics.py` 判定的 `confirmed`；`passed` 只来自筛选决定。测试里筛选通过且未确认的线索是 `passed`，`progress.confirmed` 为假。界面文案由 B 负责，契约说明里已写明。确信度高。
4. *「真实模式会不会悄悄返回模拟数据？」* 分两层。默认配置只指向两批 `operational` 快照。但如果有人把 `simulated` 快照登记进真实配置，接口会照常返回并标 `data_origin = simulated`，不会拒绝。这是我做的一个取舍（待确认 D4）。确信度中。
5. *「`mode=real` 的响应会不会被当成 demo 模型序列化而丢字段？」* 不会。demo 与 real 的模型都禁止多余字段，联合类型按内容唯一匹配；列表项逐字段与下钻比对通过。确信度高。
6. *「读快照读了两次，会不会读到不一致的内容？」* `_load_batch` 先整份读入 JSON，再交给 `load_snapshot` 读一次。快照是只新增不覆盖的冻结文件，两批自 12 月 1 日起未变。若有人在两次读取之间替换文件，展示的标题与任务可能来自另一份文件，但指标仍会与所存报告比对，不一致即判为不可用。确信度中，未加锁。
7. *「每请求重算一遍指标，数据量大了一起会慢吗？」* 会。现在每请求重新读取快照、复算并打开数据库。真实两批共 23 条线索，耗时可以忽略；没有做缓存，因为冻结数据以外的运营库是现状数据。确信度高，属于已知限制。
8. *「标题和筛选决定不是冻结的，凭什么与指标同屏？」* 它们来自批次库的现状。目前两批自冻结后没有改动，所以一致；契约里 `cutoff` 只约束指标与线索清单。已在登记更正第 6 条写明。确信度高。
9. *「错误响应真的不带路径吗？」* `RealError` 的文案全部是固定字符串；未预料的异常走统一的 500 文案。测试用含 `secret-place` 的临时目录核对过。服务端日志（本机文件）仍会有 uvicorn 的异常堆栈，那不在响应里。确信度高。

### M3-A · 待确认与遗留

**待确认**（已按推荐值实现，可退回）
- **D1** 「真实工作台」取 `data/workbench.sqlite`（探测与调度均为 0 行）。若应取 `data/p0-analysis/final/state/live/workbench.sqlite`（2 个探测、11 次运行），改配置里的 `workbench_db` 一行即可，代码不用动。
- **D2** `status` 按筛选决定映射，见上表。
- **D3** `new_today` 是冻结截止所在北京自然日的入池数，真实值为 22。
- **D4** 真实模式不拒绝 `simulated` 快照，只标 `data_origin`。若应拒绝，改动是在 `_load_batch` 里加一个原因码，测试夹具需另行构造。
- **D5** `api/real.local.json` 作为默认配置放在 `api/` 下并会进入提交。它只含仓库内相对路径，不含密钥；但它把运营数据的文件名写进了版本库。若不希望入库，应改为不跟踪并在 `.gitignore` 加一行。

**跳过与限制**
- Scout 接口「有探测、有运行记录」的路径只在合成运营库上验证。真实运营库是空的，只验证了空库路径。
- 成熟正例只在合成数据上验证；真实两批全部未成熟，三项指标都是暂无数据。
- 指向原始数据的 `api/real.local.json` 没有实际启动过服务，只用隔离副本的配置启动过；两者只差路径。
- 8802 仍是 M2 的旧进程，不支持真实模式。
- 浏览器内的联调、截图由 M3-B 负责，本轮没有做。
- 本轮没有运行 `http-verify` 类的静态产物脚本；`app.py` 的静态路由代码未改，但未重跑确认。

**过程说明**
- 真实副本核对第一次运行时发现去重键错误（见审查第 2 条），另有三处是核对脚本自身的预期写错（`new_today`、批次顺序、单批合计口径），都改正后重跑；记录里只采用最终一轮的 65/65。
- 初见审查清理时我误删了一个仍在使用的小方法，测试立即报 5 处失败，已恢复并重跑通过。
- 过程中几次调试输出过长，其中一次打印了一份合成批次的完整报告（模拟数据，无真实内容）。

**建议（未实现）**
- 前端把 `passed` 显示为「筛选通过」，不要简写为「通过」或「已确认」；`new_today` 旁标明截止时间。
- 真实两批在 12 月 15 日成熟后，用新的截止时间另存快照并登记为新批次或替换配置，不要改写现有快照。
- 若以后批次变多，可按文件的修改时间缓存复算结果。

未提交、未推送。`git status` 中 `api/` 下为 4 个修改、4 个新增，加本记录。

### M3-A 退回处理（ZCode GLM-5.4，2026-12-07 13:36 CST）· 待 Codex 复核

**契约变更，B 需重新生成类型**：`api/openapi.json` 65017 字节，sha256 `dd310c5403ce149af5ad208bdd3473bd7460bcc0a51377828b718473b1e69462`，`--check` 退出 0，8804 返回的契约指纹相同。与上一版的差别只有两处：`data_origin` 的取值收窄为 `operational`；新增两个批次不可用原因码 `snapshot_not_operational`、`snapshot_db_mismatch`。路径和其余字段不变。

**D4 真实模式只认经核对的运营数据**
- `_load_batch` 依次拒绝：结构不明或读不出（`snapshot_unreadable`）；`data_class` 不是 `operational` 或没有证据白名单，即模拟或回放（`snapshot_not_operational`）；复算与所存报告不一致（`snapshot_mismatch`）；快照与库对不上（`snapshot_db_mismatch`）。
- 混合配置：被拒的批次只出现在 `batches[]` 的不可用说明里，可用批次的指标、列表与单独配置时完全相同。回归 `test_mixed_config_leaves_the_operational_batch_untouched` 逐字节比对两种配置的指标响应。
- 回归共 6 项，在 `api/tests/test_real.py` 的 `GuardTest` 与 `ScoutsTest`：模拟快照被拒、混合配置不污染、去掉白名单或结构不明的快照被拒、截止后记录的决定不混入、冻结后库被改动则批次不可用、没有调度表的旧库按未知处理。

**截止后的决定不混入（缺陷已修）**：此前读取筛选决定不看记录时间，冻结后补筛的结果会改写列表状态。现在只取 `recorded_at` 与 `evaluated_at` 都不晚于冻结截止的决定。回归用一条截止后记录的 `pass` 覆盖在截止前的 `reject` 之上，结果仍是 `reject`。

**快照与库匹配（缺陷已修）**：此前不校验。现在要求快照里每条证据在库中原文哈希相同，且截止前开设的运营任务集合相同，否则批次不可用。

**真实数据的核实结果**（只读，隔离副本）：ops-001 证据 2/2、ops-002 证据 21/21 哈希一致；任务集合 2 与 8 相同；两批公告范围内筛选决定 3 条与 69 条，截止后记录或评估的均为 0。即真实数据没有被这两个缺陷影响，修的是潜在问题。

**D5 配置必须显式给出**：已删除 `api/real.local.json`，`api/.gitignore` 加一行忽略同名本地文件；新增示例 `api/real.example.json`（只有仓库内相对路径）。不传 `--real-config` 且没有环境变量时，`mode=real` 返回 503 `real_not_configured`，没有任何默认来源。

**D1 正式库与试点库**
- 正式库保留 `data/workbench.sqlite`，探测 0 个，是真实空值。
- 核实 `data/p0-analysis/final/state/live/workbench.sqlite` 的来源：按 P0-SCOUT.md，它是从 `data/path-b-review/live-copy/workbench.sqlite` 一致性备份后用于分析的**工作副本**，写操作都落在 `data/p0-analysis/` 下的副本里，不是正式运营库。
- 补验（`data/ui2-m3/scout-verify.py`，输出 `scout-verify.txt`，退出 0）：读它的隔离副本 `isolated-pilot/`，探测 2 个，均为 `creator`；该库没有调度、运行、步骤表，所以 `config_enabled` 为空、`last_run_status` 为 `unknown`、没有下次计划。这证明的是读取路径，不代表运营现状。补验中我的代码曾把这个缺表的库判成不可读，已改为只要求探测表存在。
- 有调度和运行记录的路径没有真实样本：本机所有库里 `scout_schedule_runs` 有行的只有端到端测试产物，未采用。该路径仍只在合成运营库上验证。

**D2、D3** 按原实现不变。

**复跑结果（均在最终修订上）**

| 检查 | 结果 |
|---|---|
| API 测试（离线保护，同前命令） | `Ran 81 tests`，OK，退出 0；日志 `data/ui2-m3/api-tests.log` |
| 契约 `--check` | 一致，退出 0，指纹见上 |
| 真实副本核对 `real-verify.py` | `合计 65/65 项通过`，退出 0 |
| 试点库补验 `scout-verify.py` | 退出 0 |
| 原始数据 | 两库两快照与运营库五个文件与会话开始时的指纹相同；试点库原件前后相同；目录内无 `-wal` / `-shm` / `-journal` |
| 8804 | 已重启，PID 27492，13:36:25 CST，配置仍指向正式库与两批的隔离副本；8802 仍是 PID 93499 |
| `api/` 指纹 | 19 个文件，清单 `data/ui2-m3/fingerprint-api.txt`，总指纹 `00e2902ccd35a3faa15d72341a286933c45d672880b45a88d718e93ef948dfde` |

**跳过**：本轮没有重跑旧入口离线回归。理由：改动只在 `api/` 与 `api/.gitignore`，旧套件不导入 `api/`；上一轮两版各 999 项的日志保留在 `data/ui2-m3/legacy/`，对已跟踪的非 `api/` 文件仍然有效。

**测试夹具的说明**：真实模式现在拒绝模拟数据，所以走 HTTP 的测试夹具是**模拟内容、在临时目录内标为 `operational` 并附证据白名单**的合成批次，只为通过入口校验，不写入任何证据目录。另一个 `simulated` 夹具专门用于核对拒绝。请 Codex 判断这种标法是否可接受。

**遗留**：真实模式是否应拒绝，以及上一轮的其余遗留项不变。未提交、未推送。

### M3-B · 第三段：同源联调与验收（ZCode GLM-5.4，低，2026-12-07 13:20–13:55 CST）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `5c6590b`。ZCode，模型 GLM-5.4，思考强度低（会话内无法读取核实，确信度：中）。只写 `frontend/` 与本记录；未提交、未推送，未写运营库，未外联业务。会话用量无法可靠读取，按输出规模估计远低于 280k。

**完成标准与结果**（机械判定）

| 标准 | 结果 |
|---|
| 1 `typecheck`、`test`、`build` 均 exit 0 | 达成 |
| 2 对 8804 的 HTTP 逐项核对脚本 exit 0 | 达成，62/62 |
| 3 浏览器联调逐项标明通过、失败、跳过、受阻 | 达成，见下表；发现 6 处问题均已修并复测 |
| 4 桌面与移动截图脱敏后留本机 | 达成，`frontend/screenshots/m3/` 16 张缩图 |
| 5 原始数据与隔离副本前后指纹不变 | 达成 |
| 6 最终 bundle 与契约指纹登记 | 达成，见下 |

**基线与契约变更**　开工时契约仍为 `11132d82…86b1`。13:36 A 重启 8804（PID 12741 → 27492）并发布 `dd310c54…9462`，差别为 `data_origin` 收窄为 `operational`、新增两个不可用原因码。B 已 `npm run gen:api`，`schema.d.ts` 由 `6a165e92…` 变为 `896f1d0a…`；运行时校验同步收紧，真实响应若标 `simulated` 即 `contract_mismatch`（新增用例）。`frontend/src/api/contract.ts` 原先要求 `MetricsData.data.cutoff`，但契约（新旧两版）都没有这个字段，已删掉该要求并同步夹具。

**联调中发现并修复的问题**（单测全过但真实服务下才暴露）

| # | 现象 | 原因 | 修复 |
|---|---|---|---|
| 1 | 概览 tile 写「今日新增 22 · 2026-12-07 入池」，待办标题写「今日优先处理」，列表勾选项写「仅今日新增」 | 前端用打开页面的日期，真实接口的 `new_today` 是冻结截止所在北京自然日 | 真实模式改用 `meta.as_of` 作时间基准；文案改为「冻结截止日新增 · 2026-12-01 入池 · 按冻结截止，不是今天」「截至冻结截止的待办」「仅冻结截止日新增」；待办时限改按北京自然日比较 |
| 2 | `passed` 显示「验证中」，漏斗下钻写「验证中 17」 | 文案沿用演示口径；真实数据 17 条全是筛选通过、任务均已关闭、无买家确认 | 真实模式下 `passed` 显示「筛选通过」，下钻写「未获买家确认 17」并前置「筛选通过不等于买家确认」；演示模式文案不变 |
| 3 | 核心指标卡片报 `/metrics.data.cutoff 缺失` | 见上，校验要求了契约外字段 | 删除该要求 |
| 4 | 页头来源标识一直停在「API 读取中」 | `MetaProvider` 只包住 `<Outlet />`，页头在外，读到的是上下文默认值 | 提供者上提到包住整个外壳（仍以模式为 key） |
| 5 | 详情抽屉报 `.id 缺失` | 详情校验直接作用在响应根上，没有取 `data`；原用例把夹具写成了无信封形状 | 校验改为 `{ data, meta }`，传输层返回 `data`，用例改回服务的真实形状 |
| 6 | 详情「报价」显示原始词 `not_confirmed` | 词汇表缺项 | 补「未获买家确认，未进入报价」 |

另修 3 处只在真实数据下出现的渲染问题：概览两栏的子项最小宽度不为 0，窄栏的指标表把页面撑宽到 1477px（已加 `grid-cols-1`，文档宽度回到 1440）；指标表 9 列被压成表头一字一行（表格给最小宽度并在卡片内横向滚动）；商机列表摘要列被裁掉（摘要可换行、容器可横向滚动）。待办表的「确认需求」「已完成」两列不再折行。

**验证**（除注明外均在最终修订上执行）

| 命令 | 结果 |
|---|---|
| `npm run gen:api` | exit 0 |
| `npm run typecheck` | exit 0 |
| `npx vitest run` | 4 个文件 65 项通过（`live.test.ts` 19、`mock.test.ts` 10、`app.test.tsx` 12、`mode.test.tsx` 24），全部为合成夹具与 jsdom，不含真实、演示或回放数据 |
| `npm run build` | exit 0，`index-DsImqLV9.js` 582.83 kB（gzip 189.09 kB），`index-DbPZZ8rG.css` |
| `npx oxlint` | 0 错误，10 条警告（与第二段相同，未新增） |
| `python3 frontend/verification/m3/http_verify.py http://127.0.0.1:8804 frontend/dist` | `合计 62/62 项通过`，退出 0；输出 `frontend/verification/m3/http-verify.txt` |
| `cmp originals-before.txt originals-after.txt`（`frontend/verification/m3/`） | 退出 0；两库、两快照、运营库及隔离副本的 sha256、修改时间与大小前后相同 |

新增 3 个单测：真实概览的新增数不写成今天、筛选通过不写成验证中或已确认；真实列表的 `passed` 与冻结日筛选项文案；真实接口标成 `simulated` 按契约不符处理。

**HTTP 核对覆盖**（数据源：真实运营数据的隔离副本，`operational`；不是录制回放或模拟）
- 同源静态：`/app/` 等于 `dist/index.html`，服务提供的 JS 等于本地构建产物，API 404 不回退 HTML，路径穿越不返回源码。
- 筛选与分页：全局 22 条；通过 17、淘汰 5、待核实 0、已确认 0，且筛选通过的行全部是 `pass` 且无买家确认；仅活跃 17；冻结日新增 22，入池日均为 12-01，打开页面的日子不是 12-01；每页 10 条为 10 + 10 + 2，互不重复；越界页；标题与入池时间四种排序；分页排序稳定。
- 下钻与跨页：全部 22 条详情与列表项逐字段一致；第 3 页的商机按 ID 可读；不存在 404 `not_found`；未知批次 422。
- 指标复算：合计由 22 条详情逐条数出，成熟、已联系、已确认均为 0；三项指标分母 0、比率空、`no_data`；合计等于两批逐条相加再去重（23 − 1 = 22）；按来源、按配置版本分组之和等于该批；按批次筛选的合计等于该批冻结报告。
- 隔离：真实响应不含样例 id 与「模拟」字样；演示响应 30 条全部是样例 id，不含真实或批次 id；`scouts`、`metrics` 不接受 `demo`；缺 `mode` 与未知 `mode` 均 422。
- 脱敏：真实响应不含本机路径、文件名、负责人、付款方键、公告原文；错误文案不含路径。

**浏览器联调**（ZCode 内置浏览器，同源 `http://127.0.0.1:8804/app/`，桌面 1440×900、手机 390×844）

| 项 | 结果 | 数据 | 截图 |
|---|---|---|---|
| 真实概览：冻结日新增、筛选通过下钻、待办基准日 | 通过 | 真实 | 01、02、10、11 |
| 漏斗「未获买家确认 17」→ 列表 17 条，徽标全部「筛选通过」，页内无「验证中」 | 通过 | 真实 | 03 |
| 每页 10 条翻页，第 2 页 10 条、「第 2 / 3 页」 | 通过 | 真实 | 05 |
| 跨页深链：第 1 页打开第 2 页的商机，详情按 ID 读出，买家确认「否」、观察期「未满」 | 通过 | 真实 | 04、13 |
| 数据分析：四段 36 行，36 处「暂无数据」，没有任何百分比，未成熟提示与冻结截止 | 通过 | 真实 | 06 |
| 探测管理：配置启用 0 / 共 0，「没有探测配置」 | 通过 | 真实 | 07、14 |
| 切换到演示：详情关闭、地址去掉 `mode=real`、页面无真实 id、徽标回到「验证中」 | 通过 | 演示 | 08、09 |
| 真实未配置：错误卡给出 `real_not_configured` 与服务原因，无表格、无样例 | 通过 | 真实服务，无来源 | 15 |
| 服务中断：点「重试」与切换到演示均显示 `code=network`，不回退样例 | 通过 | 真实中断 | 16 |
| 页头来源标识显示「真实数据 · 运营数据 · API mode=real · 截至 …」 | 通过（修复后） | 真实 | 各图 |
| 手机宽度无横向溢出，详情全宽可滚动 | 通过 | 真实 | 10–14 |
| 批次下拉的交互选择 | 跳过：只验证了深链传参（HTTP 2.10），未在浏览器里点选 | — | — |
| Safari | 跳过：本机只用 ZCode 内置浏览器（Chromium） | — | — |

**未配置与中断的做法**　8804 是 A 的服务，我没有停它。为验证这两项，临时在回环 8806 起了同一个入口且不带 `--real-config` 的实例（PID 33281，13:49 起到 13:50 止，日志 `frontend/verification/m3/server-8806.log`），验证后已停止并确认 8806 无监听。该实例不读任何真实来源。8802（PID 93499）、8804（PID 27492）与 8943–8946 全程未动。

**指纹**（最终修订）
- bundle `frontend/dist/assets/index-DsImqLV9.js` sha256 `1c214c73bc3481ba9d2c22d24caa234ce65d4a7fce67eec18ba55042c0872661`；`index-DbPZZ8rG.css` sha256 `5a4a87bf900b017e8b37dda097ea80382fb767b1cc11c0e0f52e420a179530c9`。
- 契约 `api/openapi.json` 文件 sha256 `dd310c5403ce149af5ad208bdd3473bd7460bcc0a51377828b718473b1e69462`；规范化（键排序、紧凑）后 `ef10facba60f2ac6a39d2d12ed0d0c663af57824bc4c6babe0fc057c48e8daaf`，8804 返回的契约规范化后相同。服务输出是紧凑格式，与文件字节不同，比对文件指纹时要用文件值。
- 生成类型 `frontend/src/api/schema.d.ts` sha256 `896f1d0addbed56dd0ddaddeec80a4530c463deffbe9d42473ed622b62b15be0`。

**截图**　`frontend/screenshots/m3/`，16 张 JPEG 缩图（桌面缩到宽 1000，手机保持 390），共约 1 MB，未纳入提交。真实公告标题、买方、摘要与证据行在截图前于页面内模糊化，布局不变；批次 id、规则 id、时间与计数保留。第二段遗留的 M2 截图仍在 `frontend/screenshots/` 根目录，未改动。

**原始数据**　`data/ops-001`、`data/ops-002`、`data`、`data/ui2-m3/isolated` 下与两批及运营库相关的文件没有 `-wal` / `-shm` / `-journal`。目录里另有 `data/workbench-replay.sqlite-shm`（12-06）与 `-wal`（12-03），属于 8802/8945 的回放演示库，早于本会话，与本段无关。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「62/62 是不是把预期改成服务给什么就写什么？」* 有 5 项第一轮失败是我的预期写错（批次子集取了前 20 条、合计忘了去重、演示 id 前缀、契约按字节比对、一项空断言），逐个查响应后改正，没有改服务。改完后 2.6、2.7、3.3、4.3、4.4 仍是独立于服务的断言：它们用详情和列表逐条数出来，再与汇总比。确信度高。
2. *「截图是脱敏了，但你能不能证明模糊到位？」* 不能完全证明。我是按选择器给标题、买方、摘要、证据行加模糊，没有逐张放大核对；缩图后残留的公告编号、批次 id、规则 id 是有意保留的。确信度中。请 Codex 抽看 04 与 13。
3. *「修的 6 处里有没有顺手改的？」* 第 1、2 处是本轮指令点名的口径；第 3–6 处是真实服务下页面直接报错或露出原始词，不修则验收项无法通过。3 处渲染修复处在真实数据下才出现，演示模式不受影响（09 可对照）。没有改任何未报错的逻辑。确信度高。
4. *「页头修复为什么没有自动化用例？」* 传输方式在模块加载时由环境变量固定，测试环境恒为示例构建，走不到 live 分支。该项只在浏览器里验证（真实服务）。确信度中，属已知缺口。
5. *「临时起 8806 算不算违反『不启动服务』？」* 它是同一入口的只读实例，不带真实配置，只监听回环，用完即停。我认为这是验证「服务中断」的唯一办法，因为 8804 不归我停；若不认可，15 与 16 两行应改标「跳过」。确信度中，交 Codex 判断。
6. *「A 再改契约怎么办？」* 本段全部检查在 `dd310c54…` 上执行；指纹变了需重跑 `gen:api`、typecheck、test、build 与 HTTP 核对的 1.3、1.4 两项。确信度高。

**交给 A 与 Codex 的问题**
1. 第二段 5 个问题里，第 2 个（汇总截止）以「契约不加字段、B 取各批最晚冻结截止」收尾；第 4 个（列表的 `data_origin`）B 仍只校验未展示。其余 3 个（`LastRun.failure` 可空、批次与合计的报价块无 `state`、D1）在 A 的退回处理里没有看到答复，D1 现为「正式库为空，试点库另做了读取路径补验」。
2. 8804 的契约是紧凑输出，与 `api/openapi.json` 文件字节不同。建议 A 在记录里写明用哪种指纹比对，避免下一段再踩。
3. 中断后侧栏仍显示「API ok · v1」，来自 30 秒内缓存的健康检查。页头与页面已是失败态，不影响结论；是否要让健康状态随失败一起标红，请 Codex 定。

**跳过与遗留**
- 批次下拉的交互选择、Safari：跳过，见上表。
- 页头在 live 传输下的三种文案（读取中、读取失败、带来源与截止）没有自动化用例，只在浏览器验证。
- 真实两批全部未成熟，比率有值的展示路径只在合成夹具上验证。
- 探测页「有探测、有运行记录」在真实来源下没有样本，8804 的正式库是 0 个。
- 概览右栏较窄，指标表需要在卡片内横向滚动才能看到比率与未成熟列。建议（未实现）：真实模式下把核心指标卡片放到与漏斗同宽的位置。
- 商机列表在 1440 宽下表格仍略宽于容器（约 1403 对 1182），需横向滚动才能看全摘要。建议（未实现）：真实行隐藏「路径」列或限制标题列宽度。
- 构建产物单个 JS 仍为 582 kB，超过 500 kB 提示线（UI2-MIGRATION 既有跟进项）。

**下一条检查**
1. 比对 `api/openapi.json` 是否仍为 `dd310c54…`；变了就重跑 `gen:api` 与四项检查。
2. Codex 抽看 `04`、`13` 两张截图的脱敏，并对第 5 条反驳给出判断。
3. 8802 仍是 M2 旧进程，不支持真实模式；是否带 `--real-config` 重启由 Codex 定。

未提交、未推送。`git status` 中 `frontend/` 下为 17 个修改、10 个新增源文件，加 `screenshots/m3/` 与 `verification/m3/`，加本记录；`api/` 下的改动属于 A。

### M3-B · 第四段：Codex 补验（ZCode GLM-5.4，低，2026-12-07 13:53–13:58 CST）

**设置**　同第三段。契约仍为 `dd310c54…9462`，8804 仍为 PID 27492，类型未重新生成。只写 `frontend/` 与本记录；未提交、未推送、未写运营库、未外联。

**完成标准与结果**

| 标准 | 结果 |
|---|---|
| 1 浏览器点选两个批次及全部：22 / 3 / 19，点选后页码回 1，刷新后保留 | 达成 |
| 2 真实切演示清除 `batch_id` | 达成，浏览器与单测各一 |
| 3 网络失败时侧栏不显示当前 API ok | 达成，浏览器与单测各一 |
| 4 typecheck、test、build exit 0，HTTP 核对 exit 0 | 达成（67 项、62/62） |
| 5 截图与本机日志加入 `frontend/.gitignore` | 达成，`git status` 已不出现这两个目录 |

**实际改动**
- `src/data-mode.ts`：切换模式时除 `selected` 外，切到演示一并清掉 `batch_id`。
- `src/hooks.ts`：新增 `apiStatusText` 与 `useNetworkFailure`。任一页面请求以 `network` 失败后标记失联并让健康检查重新探测；有请求成功即恢复。侧栏文字由「当前状态」改为「连接失败 · 上次检测 ok · v1」。
- `src/components/app-shell.tsx`：侧栏改用上述文字。
- `src/mode.test.tsx`：新增 2 项（带批次切到演示后地址与请求都不再带批次、切回真实也不恢复；侧栏状态文字的五种情形）。
- `.gitignore`：加 `screenshots/`、`verification/`。两个目录都只留本机；M2 的根目录截图一并被忽略。

**浏览器验证**（同源 8804，桌面 1440×900，真实隔离副本）

| 操作 | 结果 |
|---|---|
| 全部批次第 3 页 → 点选「通用采购」 | 共 3 条，第 1 / 1 页，地址 `batch_id=ops-001`，页码已清 |
| 点选「印刷品」 | 共 19 条，第 1 / 2 页 |
| 「印刷品」翻到第 2 页 → 点选「全部批次」 | 共 22 条，第 1 / 3 页，地址无 `batch_id` 与 `page` |
| 「印刷品」第 2 页刷新 | 保留：19 条、第 2 / 2 页、下拉仍为印刷品 |
| 浏览器后退与前进 | 逐页还原，批次筛选不变 |
| 带 `batch_id=ops-002&page=2` 切到演示 | 地址为 `?page_size=10&page=2`，无批次下拉，共 30 条，无真实 id |

网络失败：在临时 8806（PID 36230，13:56 起到 13:57 止，不带真实配置）加载后停止服务，点「重试」与切换到演示，侧栏均为「API 连接失败 · 上次检测 ok · v1」，此前是「API ok · v1」。截图 17（批次点选）、18（失联侧栏）。

**复跑**（最终修订）：`npm run typecheck` exit 0；`npx vitest run` 4 个文件 67 项通过（`live` 19、`mock` 10、`app` 12、`mode` 26）；`npm run build` exit 0；`npx oxlint` 0 错误 10 条警告；HTTP 核对 `合计 62/62 项通过`、exit 0；原始数据与隔离副本 `cmp` exit 0；8806 无监听；8802（93499）、8804（27492）未动。第三段的其余浏览器项未重跑：本段只改了切换逻辑、侧栏文字与忽略规则，不涉及那些页面；其中切换模式一项已在本段重跑。

**终版指纹**
- bundle `frontend/dist/assets/index-Ck89Xpix.js` sha256 `d7d29cfca4451ec002a33a1bafb28b841c268e9d4fc30ff633ef9179a96e6990`（583.30 kB，gzip 189.27 kB）；`index-DbPZZ8rG.css` sha256 `5a4a87bf900b017e8b37dda097ea80382fb767b1cc11c0e0f52e420a179530c9`。HTTP 核对的 1.2 已确认 8804 提供的 JS 等于该文件。
- 契约 `api/openapi.json` sha256 `dd310c5403ce149af5ad208bdd3473bd7460bcc0a51377828b718473b1e69462`；生成类型 `schema.d.ts` sha256 `896f1d0addbed56dd0ddaddeec80a4530c463deffbe9d42473ed622b62b15be0`。
- 证据：`frontend/verification/m3/`（`http_verify.py`、`http-verify.txt`、`originals-before.txt`、`originals-after.txt`、`server-8806.log`），截图 `frontend/screenshots/m3/` 18 张。两者均被忽略，换机后需重跑才能重建。

**确信度**　批次点选与切换清除：高（浏览器实测加单测）。侧栏失联：高（浏览器实测）；文字函数有单测，订阅逻辑只在浏览器验证。脱敏截图：中，同第三段。

**遗留**
- 失联后侧栏的「旧工作台」链接仍来自缓存的健康检查，可点但目标同样不可达。未改，请 Codex 定是否一并标为未获取。
- 侧栏失联只在有请求失败后才出现；页面闲置时不会主动探测。
- 第三段的其余跳过与建议不变。

未提交、未推送。`git status` 中 `frontend/` 下为 18 个修改、10 个新增源文件，加本记录。

## Codex 终审 · 2026-12-07 · M3 只读接入通过

采用 A 退回后 00e2902c、B 第四段 Ck89Xpix / DbPZZ8rG、契约 dd310c54 与类型 896f1d0a。复核数据加载、截止过滤、跨批归属、指标分母、模式缓存与切换、接口解包、终版报告及 04/13 抽屉缩图。拒绝非运营快照，本地配置、截图与日志不入库。临时隔离实例用于断网试验可接受。测试目录中模拟运营结构的夹具只计合成验证。

API 81、前端 67、真实副本 65、同源 HTTP 62 项通过。旧入口未受修正影响，沿用两版各 999 项。23 条入池记录按公告、轮次和标段去重为 22 项，17 项筛选通过、5 项淘汰，未成熟比率显示暂无数据。冻结日新增不可理解为今天新增。保留正式工作台空状态，试点副本不混入。真实运行历史与成熟正例仍缺样本，未验 Safari。保留 8802 和 8804 分离。断网后的旧入口仅为上次地址，不保证可达。后续跟进表格宽度、包体和 lint 警告。未提交推送。
