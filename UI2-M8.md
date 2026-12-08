# M8 数据分析交付单

基线 main d3dcc57。Codex 负责口径、进度、终审。ZCode GLM-5.4 高分组实现和验证。先读 AGENTS.md、V1-ACCEPTANCE.md。仅隔离离线样本，独立端口，不改运营库、共享 dist 和已有服务，不提交推送。各组在本文件追加实际设置、状态、变更、命令、指纹、证据、失败与遗留项。

## A 只读 API 和契约

负责 api/ 与后端测试。优先发布 OpenAPI，登记字段口径供 B、C 使用。保留 M3 /api/v1/metrics 的冻结批次、来源、配置版本及截止时间。另以 GET /api/v1/admin/analytics 读取已配置工作台，沿用现有访问边界和错误信封。不得启动探测、写业务数据、泄露路径或凭据。工作台与冻结报告独立响应，不跨库拼接。

- A2、A5、A6。冻结报告展示去重入池、买家确认、有效报价与推进的转化情况和来源质量。只展示证据支持的阶段，分开标注成熟分母、未成熟、超期、仅报价。保留来源归属规则，汇总重算，不能平均百分比。
- A1、A2。工作台按 Scout 和版本展示运行成功、失败、去重商机、验证进度及可追溯明细标识。区分运行次数与商机数，说明跨 Scout 归属和时间范围。实时状态不得替代成熟率。
- A4。项目按冻结估算与同口径最新实际记录计算净收益偏差（实际减预估）。按币种、周期、首批与补货分列，同秒按事件序号；缺失与不可比单列，未知不填零。返回可比样本数及项目定位。

## B 页面与测试

负责 frontend/src。扩展已有 /app/analytics，保留 M3 指标表和说明。提供转化与来源、Scout 效能、项目收益三块。按适用维度筛选并保留 URL，支持回到对应商机、Scout 或项目核对。展示数据来源、截止、分子分母、样本量、差额方向与不可用原因。两类数据独立加载和重试，演示、只读、未配置不串库，不静默回退。支持键盘与窄屏。先做结构，再按 A 契约生成类型、接线，运行类型检查、lint、测试，独立构建到 /tmp/pigsy-m8-dist。

## C 独立联验

负责 frontend/verification/m8 下隔离脚本及证据。先准备独立预期及两条路径样本。A6 合成例须得 5/100、5/10、2/5。覆盖未到期、零分母、重复报价、跨来源去重、超期推进、Scout 失败重跑、混币种、同秒重复登记、缺失实际和补货。等 A、B 同版后执行 HTTP、浏览器、M3 指标与 M7 回归。验证无写入、筛选刷新、明细返回、错误隔离与窄屏。核对实际服务字节、源码、契约和独立构建，区分模拟、回放、真实，分别报告通过、失败、跳过、受阻，关闭自建实例。

## Codex 终审

2026-12-08 通过。Codex 已按 main d3dcc57 的工作区差异及新增文件复核，采用 ZCode GLM-5.4 高的 A2、A3、B3、C4 和 C5 同版证据。契约 40f25af5，后端清单 652215df，前端清单 3d133f8f，独立构建 JS a23fdbca。未部署、提交或推送。

- 需求。确认 A6 样本 5/100、5/10、2/5，跨批筛选归并、截止前来源证据、单批截止、补货分期及比率舍入误报均已修复。项目按启动时间筛选，按实际完整周期取最新，收益按币种分列。同刻 Scout 归属沿用主发现运行，C4 明确了顺序样本的观测时间。
- 规范。只读查询、模式隔离和错误恢复通过。工作台 672 次浏览器 API 请求均为 GET，联合库主文件指纹和业务行数未变，WAL 无写入帧，冻结样本无变化。后续可减少分析模块对其他模块内部方法的依赖。
- 全量 API 269、前端 260。C5 分析 HTTP 75、浏览器 28、M3 22+5、M7 81，共 211 项联验通过，无失败、跳过或受阻。五实例已关闭，使用隔离回放、合成样本和冻结副本，不代表生产转化率。共享 dist 未改。
- 非阻断记录。A15 日志写死 +2270，实际断言按当轮样本动态核对。C5 的美元首批差额为 +2260，补货为 −200，已对照 A15 核对函数及 B05/B06。以后以样本和断言数值为准，建议日志同步动态打印。

---

# B 组交付记录 · 页面与测试

## M8-B1（第一段：页面结构与暂定接缝完成，等待 A 组契约发布后接线）· ZCode GLM-5.4，2026-12-08 19:05–19:28 CST

**实际设置**：路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `d3dcc57`（开工与收尾均核对一致，`git diff --cached --quiet` 退出 0，未提交、未推送）；模型 `GLM-5.4`（运行环境声明）；思考强度按派工为「高」（会话内无法机械读取，未核实）。预算远低于 250k 交接线，因 A 组契约尚未发布而按「先做结构等 A 契约接线」收尾交接。

**范围与隔离**：仅修改/新增 `frontend/src` 下 11 个文件与本交付单追加段。未修改 `api/`、`pigsy_scout/`、`data/`、共享 `frontend/dist`；未安装依赖、未启动任何实例、未发外部请求、未触碰现有服务与运营库。收尾核对工作区时观察到 `api/real.py` 出现并行修改（推测为 A 组并行工作），非本组所改。

**开工前定的完成标准与结果**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | `npm run -s typecheck`、`npm run -s lint`（0 错误、警告 ≤ 基线 10）、`npm run -s test`（既有 241 项全过 + M8 新增全过）均 exit 0 | **已验证达成**：typecheck exit 0；lint exit 0（10 警告 0 错误，新增文件 0 警告）；test exit 0（13 文件 255 项 = 既有 241 + 新增 14） |
| ② | `npx vite build --outDir /tmp/pigsy-m8-dist` exit 0，且共享 `frontend/dist` 全部文件 sha256 与基线逐项一致 | **已验证达成**：独立构建 exit 0（1.04s）；`frontend/dist` 5 文件 sha256 前后逐行相同 |
| ③ | 若收尾前 A 组已发布 `admin/analytics` 契约则完成 `gen:api` 与 `live.ts` 接线；否则保留暂定接缝并登记交接清单 | **按未发布分支达成**：开工与收尾 `api/openapi.json` sha256 均为 `8f89c0fe…`、`admin/analytics` 0 次，保留暂定接缝并登记下表 |
| ④ | 不改 `api/`、`pigsy_scout/`、`data/`，不提交不推送，追加本组记录 | **已验证达成** |

### 实际改动（仅 `frontend/src`，未提交）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/api/analytics.ts`（新增） | M8 接缝：源自 M3 `/api/v1/metrics` 的结构化冻结报告类型（`FrozenReportView`）；【暂定】工作台分析契约类型与客户端接口（`WorkbenchAnalyticsData`、`AnalyticsCenterApi`）；URL 筛选读写（`readAnalyticsFilters`、`patchAnalyticsParams`）；不平均百分比的冻结作用域投影（`selectFrozenScope`）与比率复算（`recomputeRate`）；项目净收益偏差方向（`varianceDirection`、`formatSignedVariance`、`formatAmount`，未知不填零）；回到商机 / Scout / 项目的核对链接构造；演示 / 只读 / 未配置 / 未接入说明文案。 |
| `frontend/src/api/contract.ts`、`frontend/src/api/index.ts` | `MetricsView` 追加可选 `report?: FrozenReportView`；`Api` 追加可选 `analytics?: AnalyticsCenterApi`；导出 `./analytics`。 |
| `frontend/src/api/real-view.ts` | `toMetrics` 保留全部既有 M3 字段不变，同时填充 `report` 结构化冻结投影（保留 `leads / matured / immature / contacted / confirmed / quote_confirmed / quote.buckets / by_source / by_config_version / attribution / unavailable`）。 |
| `frontend/src/data-mode.ts` | `useSwitchDataMode` 从真实切回演示时同步清除真实专用分析参数（`source / config_version / data_class / currency / scope`，已有 `batch_id / scout` 保留清除），不碰演示商机页使用的 `path_type`。 |
| `frontend/src/hooks.ts` | 新增 `useAnalyticsAccess(mode)`（独立能力门禁：区分演示、示例构建未配置、未接入、能力读取中、能力读取失败、只读/管理未开放、已开放回放/管理工作台）与 `useWorkbenchAnalytics(mode, query, enabled)`（查询键独立于 `metrics`）。 |
| `frontend/src/components/analytics-conversion.tsx`（新增） | 块 1「转化与来源」：冻结批次 / 来源 / 配置版本筛选栏（写入 URL，含孤立筛选值兜底与清除）；证据支持三阶段漏斗（去重入池 → 买家确认 → 限时有效报价与推进，展示分子分母、成熟与未成熟、超期与仅报价分桶）；来源质量对照卡片（语义列表，不增 `<table>` 以保 M3 4 表结构）；回到商机中心核对链接；「来源 × 配置版本」交叉筛选显式报不支持、不平均百分比。 |
| `frontend/src/components/analytics-workbench.tsx`（新增） | 块 2「Scout 效能」与块 3「项目收益」：工作台独立来源与实时边界横幅（区分 `回放工作台 · 隔离测试` 与 `独立管理工作台`）；适用维度筛选栏（Scout / 路径 / 数据性质 / 币种 / 首批补货，写入 URL）；Scout 效能分列运行次数（次）与去重商机数（条）、实时验证进度、追溯 ID 与回链（Scout 详情、该 Scout 商机、单条商机）；项目收益按「币种 × 收益周期 × 首批/补货」严格分列汇总，展示可比样本数、净收益偏差（实际 − 预估）及方向标签（高于预估 / 低于预估 / 与预估持平 / 无可比样本）、同秒序号；缺失实际与不可比项目单列且标「未知（不填零）」与原因，附项目与来源商机回链；两块均同时提供桌面表格（`hidden md:block`）与窄屏卡片（`md:hidden`）。 |
| `frontend/src/routes/analytics.tsx` | 扩展 `/app/analytics`：区块锚点导航（键盘可聚焦）；冻结报告与工作台分析两条完全独立的加载/错误/重试通道；保留 `MetricsViewSections`（无筛选时与 M3 完全一致，有冻结筛选时同步过滤明细表并保持 `OverviewPage` 的 `compact` 调用兼容）与口径说明（补充工作台实时状态与项目收益偏差口径）。 |
| `frontend/src/test/analytics-fixtures.ts`（新增） | 内存合成夹具：两路径 Scout 效能（成功/失败/重跑去重/受限项）、混币种（USD/CNY）与首批/补货项目收益（正/负/持平、同秒序号 #2、缺失实际、不可比）。 |
| `frontend/src/analytics.test.tsx`（新增，14 项） | 覆盖接缝纯函数（5 项）、三块完整展示与回链（1 项）、两类数据双向独立失败与重试 / 只读不发请求 / 能力失败隔离 / 演示严格隔离（5 项）、URL 筛选持久化与交叉维度诚实提示 / 切回演示清理参数 / 无可比样本不填零 / 键盘焦点与窄屏卡片同源（3 项）。 |

### 验证命令与结果（全部为 jsdom + 内存合成夹具模拟结果，未涉及真实服务、录制样本、回放库或真实浏览器）

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---:|---|
| 类型检查 | `cd frontend && npm run -s typecheck` | 0 | 通过 |
| Lint | `cd frontend && npm run -s lint` | 0 | 10 警告 0 错误（全为既有基线警告，新文件 0 警告） |
| 单元测试 | `cd frontend && npm run -s test -- --reporter=dot` | 0 | **13 文件 255 项通过**（既有 241 项零修改全过 + 新增 `analytics.test.tsx` 14 项通过；0 失败 0 跳过；7.00s） |
| 独立构建 | `cd frontend && npx vite build --outDir /tmp/pigsy-m8-dist` | 0 | 通过（1.04s；产物 5 文件输出至 `/tmp/pigsy-m8-dist`） |
| 共享 dist 保护 | `find frontend/dist -type f \| sort \| xargs shasum -a 256` | 0 | 5 文件指纹与开工基线逐项一致，未改动 |
| 契约核对 | `shasum -a 256 api/openapi.json`、`grep -c 'admin/analytics' api/openapi.json` | 0 | `8f89c0fe…`，0 次（A 组尚未发布） |

### 修订与构建指纹（SHA-256）

- 源码清单（`git ls-files -m -o --exclude-standard -- frontend/src | sort | xargs shasum -a 256 | shasum -a 256`）：`7e8e44fecd4f3f261c2e560cd2b5e9dd2974c76e78a10ace500c42b4a5be8afe`
  - `frontend/src/api/analytics.ts`：`380d3a49f5a20c72…`
  - `frontend/src/api/contract.ts`：`c9537207798b8483…`
  - `frontend/src/api/index.ts`：`f3546ee61e64224d…`
  - `frontend/src/api/real-view.ts`：`cf85074dda3471f4…`
  - `frontend/src/data-mode.ts`：`2cbf119285193e85…`
  - `frontend/src/hooks.ts`：`8872724724c04468…`
  - `frontend/src/components/analytics-conversion.tsx`：`cf9c95ad34917c2d…`
  - `frontend/src/components/analytics-workbench.tsx`：`bb08e8b89368c6d6…`
  - `frontend/src/routes/analytics.tsx`：`179f273f67945d8c…`
  - `frontend/src/test/analytics-fixtures.ts`：`94274f42f81fd9d6…`
  - `frontend/src/analytics.test.tsx`：`2463515240871419…`
- 独立构建 `/tmp/pigsy-m8-dist`：
  - `index.html`：`03b48d3d0e5fb86692ea8542e5b6eed0296b8ad09f2ac5c1c5d21b874aa8e9cc`
  - `assets/index-ck9xnEfL.js`（828.73 kB）：`aad9d06645b4a66491ee30b0b31e7a3a4b233027ec5c37e42483e91d803b8a26`
  - `assets/index-C3oragL_.css`（68.52 kB）：`d098e57e4eac4f7881770bfb64de0bebacc0b5c1cc8af6929483a2ea6266e16a`
- 共享 `frontend/dist` 未变：`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`index.html` `70d16fe7…`。

### 过程中的失误与修复

- 首跑 `analytics.test.tsx` 抓到两处产品缺陷并已修复：① `analytics-workbench.tsx` 写入 URL 时误用 `scout_id` 键而 `readAnalyticsFilters` 读 `SCOUT_PARAM`（`scout`），已统一使用 `SCOUT_PARAM`；② `formatSignedVariance` 对负数输出 `CNY -1,200` 而非 `-CNY 1,200`，已修正符号位。另修正测试内 React Query `retry: 1` 超时/重放设置与 `ModeSwitch` 文案断言（`管理工作台`）。

### 解读登记与初见审查

- **解读与确信度**：
  - 冻结报告结构化投影直接复用现有 M3 `MetricsData`（确信度：**高**；若 A 组对 `/api/v1/metrics` 增补阶段/明细字段，B2 同步投影即可）。
  - 工作台只读访问门禁暂按 `capability.write_enabled === true` 判断（沿用 M6/M7，确信度：**中**；若 A 组为只读分析开放独立能力位或允许 `write_enabled=false` 时读取 `GET /api/v1/admin/analytics`，B2 须按契约同步调整 `useAnalyticsAccess`）。
  - 工作台分析响应结构 `WorkbenchAnalyticsData` 为【暂定】（确信度：**低**，未见 A 契约，接线时以 `api/openapi.json` 生成的 `schema.d.ts` 为准）。
- **初见审查反驳与回应**：
  1. *「A 契约还没发布，目前工作台块只在合成桩上通过，且 `live.ts` 尚未绑定，真实服务打开 `/app/analytics?mode=real` 会显示工作台分析尚未接入。」* 成立。本段按派工「先做结构等 A 契约接线」交付；冻结报告（M3 + 块 1）已走真实 M3 契约，工作台块待 A 发布 `api/openapi.json` 后由 M8-B2 一次完成 `gen:api`、投影改写、运行时校验与 `live.ts` 绑定。
  2. *「`data-mode.ts` 切回演示时未删 `path_type`，若在分析页选了业务路径再切演示，地址会残留 `path_type`。」* 成立。因商机中心演示模式本身合法使用 `path_type`，全局切换未删除以避免破坏 M2/M5；演示分析页完全忽略该参数且不发请求，后续如需可按当前路由做精细清理。
  3. *「M3 报价分布区块未随上方冻结筛选同步过滤，仅 M3 四张指标明细表跟随过滤。」* 成立。已在界面注明“下方 M3 核心指标明细表已按上方冻结筛选过滤”，块 1 自身已完整按当前筛选展示报价分桶；待 B2 视 A 组对 `/api/v1/metrics` 是否扩展查询参数再统一。
  4. *「窄屏布局与键盘焦点顺序仅在 jsdom 验证，未在真实浏览器按窄视口实测。」* 成立。jsdom 不计算 CSS 媒体查询可见性，真实窄屏与键盘端到端交互留待 B2/C 在真实浏览器核对。

### 未验证 / 跳过 / 受阻与 M8-B2 交接清单

- **受阻（等待 A 组契约）**：`npm run gen:api`、`api/analytics.ts` 从【暂定】改为 `schema.d.ts` 投影与运行时形状校验、`live.ts` 绑定 `GET /api/v1/admin/analytics` 及真实 HTTP 冒烟。
- **跳过**：真实浏览器窄屏/键盘实测与 C 组联验（需 A/B 同版）。
- **M8-B2 下一条检查**：
  1. 核对 A 组在本文登记的 `api/openapi.json` sha256 与字段口径（重点确认：① `/api/v1/metrics` 是否新增查询参数或字段；② `GET /api/v1/admin/analytics` 查询参数、响应字段及 `Capability` 是否新增只读分析位）。
  2. 执行 `npm run gen:api`，重写 `frontend/src/api/analytics.ts` 投影与运行时形状校验（`ANALYTICS_CHECKS`），在 `frontend/src/api/live.ts` 真实模式绑定 `analytics`。
  3. 同步调整 `analytics-conversion.tsx` / `analytics-workbench.tsx` / `analytics.tsx` 及 `analytics-fixtures.ts` / `analytics.test.tsx`，补充 `live.test.ts` 对 `/api/v1/admin/analytics` 契约校验与错误码的测试。
  4. 重跑 `typecheck`、`lint`、`test` 与独立构建 `npx vite build --outDir /tmp/pigsy-m8-dist`（保持 `frontend/dist` 不变），在隔离离线实例做只读 HTTP 核对并追加 M8-B2 记录。

---

# C 组交付记录 · 独立联验

## M8-C · 准备段（隔离五实例、两条路径与 A6 全边界样本、A01–A26 / B01–B15 独立断言清单及 M3/M7 回归链路就绪；等待 A、B 同版后正式联验）· ZCode GLM-5.4，2026-12-08 19:02–19:40 CST

**状态一句话**：准备段完成，基线预演 0 失败。`TAG=m8cprep SNAP_SOURCE=head sh frontend/verification/m8/m8c_final_run.sh` 退出 **3**（仅未交付项受阻），随后 `close` 退出 **0**：`rebuild` 退出 0；`http-analytics` **75 项（通过 48、失败 0、跳过 0、受阻 27）** 退出 3；`browser-analytics` **27 项（通过 11、失败 0、跳过 0、受阻 16）** 退出 3；`http-m3-regression` **22 / 22 + M3 指标专项 5 / 5 通过** 退出 0；`http-m7-regression` **81 / 81 通过** 退出 0。会话期间 B 组交付了第一段（未接线），A 组仍在工作区修改（`api/openapi.json` 尚未更新、未追加契约登记），**未同版，M8 正式联验未执行**。C 未改产品代码与他人文件，未碰运营库与共享 `dist`，未提交未推送，自建五实例已全部关闭。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD=d3dcc57`（开工、收尾均核对，`staged=0`、`ahead=0`）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**，确信度：中）。写入范围仅 `frontend/verification/m8/`、`frontend/screenshots/m8/`（均被 `frontend/.gitignore` 忽略，仅留本机）、`/tmp/pigsy-m8c/` 与本记录追加段。仅访问 `127.0.0.1` 的 `8856–8860`，仅启停命令行含 `pigsy-m8c` 的进程；只读复制 `/tmp/pigsy-m5b/real`（M3 冻结运维副本）与 `/tmp/pigsy-m7-b3-dist`（M7 终验构建）。上下文控制在 250k 交接线内。

**开工前定的完成标准对照（机械判定）**

| # | 完成标准 | 结果 |
|---|---|---|
| ① | `SNAP_SOURCE=head` 下 `m8c_instance.sh rebuild` 退出 0，五实例（8856–8860）`/api/v1/health` 200，服务字节与快照一致 | **已验证达成**（`m8cprep-rebuild.txt`、`m8cprep-instance-status.txt`、`m8cprep-http-analytics.txt` 第 0 节全过） |
| ② | 离线造数退出 0；冻结样本实测严格 `5/100`、`5/10`、`2/5` 且覆盖未到期/零分母/重复报价/跨来源与跨批去重/超期推进/汇总重算/不可用批；工作台样本覆盖两条路径、Scout 失败重跑与多版本/跨 Scout、混币种、同秒反转、缺失实际、不可比、补货，且分析查询零写入 | **已验证达成**（`m8cprep-seed-frozen.json`、`m8cprep-seed-workbench.json`、`m8cprep-http-analytics.txt` 第 1、2、5 节全过） |
| ③ | `TAG=m8cprep SNAP_SOURCE=head sh frontend/verification/m8/m8c_final_run.sh` 退出 3（0 失败，仅未交付的 M8-A/B 项记 `BLOCKED`），M3 指标与 M7 回归均退出 0 | **已验证达成**（`rebuild=0`、`http-analytics=3`、`browser-analytics=3`、`http-m3-regression=0`、`http-m7-regression=0`） |
| ④ | `close` 退出 0：自建 5 实例全停、8856–8860 空闲、`staged=0`、`ahead=0`、C 未改受保护路径、非自建监听无变动 | **已验证达成**（`m8cprep-isolation-after.txt`：五端口全空闲，其余 25 条监听逐行相同） |
| ⑤ | 向 `UI2-M8.md` 追加本组准备段交付记录并完成初见审查 | **已验证达成**（本段） |

### 隔离五实例与数据来源区分

| 端口 | 角色 | 启动配置 | 数据来源性质 | 用途 |
|---|---|---|---|---|
| `8856 W` | 仅工作台 | `--admin-config`（`wb/wb-replay.sqlite`，`replay_only=true`，调度关闭） | **录制样本回放 + 模拟补量 + M8 联验样本**（`simulated`） | 工作台分析 200 / 冻结指标 503（错误隔离 A）；M8 检验结束后切至独立 `m7-snap/wb` 跑 M7 回归 |
| `8857 D` | 演示模式 | 无配置 | **合成演示样例**（`demo`） | 演示与双未配置隔离（`/api/v1/metrics?mode=real` 与 `/api/v1/admin/analytics` 均 503） |
| `8858 F` | 仅冻结合成 | `--real-config`（`frozen/real.json`，4 个 M8 合成批） | **离线合成冻结样本**（`simulated` 构造，前 3 批在临时目录附白名单走通 `api/real.py` 通道，绝非真实运营数据） | 冻结报告 200（A6 `5/100·5/10·2/5` 及全边界）/ 工作台分析 503（错误隔离 B） |
| `8859 O` | 冻结运维副本 | `--real-config`（`/tmp/pigsy-m5b/real` 只读副本：`ops-001`、`ops-002`） | **真实冻结运维样本副本**（`operational`，不碰仓库 `data/`） | M3 只读回归（22 项）+ M3 既有冻结指标复算回归（5 项） |
| `8860 C` | 联合分析 | `--admin-config`（`wb-ro/wb-analytics.sqlite` 独立副本）+ `--real-config`（`frozen/real.json`） | **隔离合成冻结批 + 回放工作台副本**（互不串库） | 浏览器双面板联验、错误与边界核对、分析只读零写入指纹校验 |

### 样本与独立真值清单

1. **冻结合成指标样本**（`m8cprep-seed-frozen.json`，无真实来源）：
   - `m8-a6-synth`（A6 合成验收批）：100 条去重成熟线索，**实测 `confirmation=5/100 (0.05)`、`contacted_confirmation=5/10 (0.5)`、`quote=2/5 (0.4)`**，`buckets={success:2, late_advance:1, only_quote:1, no_quote:1}`，`immature=0, quote_immature=0`。内含重复报价（Lead 1 三条含 1 无效、Lead 3 两条有效均只计一次）、批内跨来源去重（Lead 1 同 OCID `find_tender`+`sim_eu_ted` 自动归并；Lead 2 不同键 `--merge` 显式归并，均归属更早入池的 `find_tender`）、双来源 `find_tender`（90 条，`5/90`）与 `sim_eu_ted`（10 条，`0/10`、已联系与报价均 `0/0 no_data`），汇总 `5.0%` ≠ 简单平均 `2.78%`。
   - `m8-immature`（未到期与零分母批）：3 条均未满观察期（`matured=0, immature=3`），1 条已确认但报价期未满（`quote_confirmed=1, quote_immature=1`），三项比率均为 `null` 且 `state=no_data`。
   - `m8-cross-v2`（跨批去重与多版本批）：3 条线索（含 1 条与 `m8-a6-synth` Lead 3 同 OCID 但晚入池的线索；另 2 条 `sim_eu_ted` / `m8-eu-v2`，其中 1 条反向验证跨来源归属最早的 `sim_eu_ted` 并走通确认+报价+推进）。全局 3 个可用批合计：`batches=3, cross_batch_merged=1, leads=105, matured=102, immature=3, confirmation=6/102 (0.058824), contacted=6/11 (0.545455), quote=3/6 (0.5), quote_immature=1`。
   - `m8-unavailable`（不可用批次）：保留 `data_class=simulated` 无白名单，实测进入 `unavailable`（`reason_code=snapshot_not_operational`），不阻断其余 3 批。
   - 路径 B CLI 独立对照（`validate-creator.json` 离线跑通）：`1/2 (0.5)` 确认率、`1/1 (1.0)` 报价率。
2. **工作台离线样本**（`m8cprep-seed-workbench.json`，`data_class` 全部 `simulated`，`operational_rows=0`）：
   - 全局 `scouts=7, runs=11 (succeeded=9, failed=2), handovers=8, actuals=9`。
   - Scout 失败重跑与跨 Scout 归属（两条路径）：`M8-A`（procurement，v1 失败 1 次 + v1 成功 1 次 + v2 成功 1 次 = 3 次运行但去重商机仅 3 条，且与 `a_sim` 重叠 `ocds-m5sim-0001`）；`M8-B`（creator，v1 失败 1 次 + 成功 1 次，与 `b_sim` 重叠 `m5sim-creator-001`）。
   - 项目净收益偏差（8 个样本，覆盖 A4 全边界）：
     - `GBP | 单次整批 | primary`（路径 A，2 个可比样本：`M8_A_GBP_POS +1500`、`M8_A_GBP_NEG -800`）：预估合计 `2124.0`，实际合计 `2824.0`，净偏差 `+700.0`；
     - `USD | 首批定制 | primary`（路径 B，3 个可比样本：`M8_B_USD_POS +600`、`M8_B_SAMESEC +1220`、`M8_B_RESTOCK primary +450`）：预估合计 `18330.0`，实际合计 `20600.0`，净偏差 `+2270.0`；
     - `USD | 首批定制 · 补货第1批 | restock`（路径 B，1 个可比样本：`M8_B_RESTOCK restock -200`）：预估 `3480.0`，实际 `3280.0`，净偏差 `-200.0`；
     - 同秒重复登记（`M8_B_SAMESEC`）：3 条同秒记录 `2026-12-08T08:30:00Z`（`act_859aa7cd6662`、`act_c7d6a5d614aa`、`act_17ca789f803e`），字典序最大为第 2 条，事件序号最新为第 3 条（`lex_inverted=True`），已实测基线 M7 详情按事件序号取第 3 条；
     - 缺失实际（2 个：`M8_A_MISSING_IMPL` 实施中、`M8_B_MISSING_DELIV` 已交付，0 条实际、`comparison=null`）；不可比（1 个：`M8_A_INCOMPARABLE`，基准指纹异常 `baseline.integrity_ok=false`）。

### 脚本与指纹（`frontend/verification/m8/`，SHA-256）

- `m8c_instance.sh`：`ea1284a77343b75e8900a3a9a1f9d4655a44fe799ede0ff022993e21bb00bfb3`
- `m8c_seed_frozen.py`：`94c3dcb7f18df407b8eeb6a742fcc5ea2c250eff138a8e007204f316773cc87c`
- `m8c_seed_workbench.py`：`891deec7dff6db8fc7aa98e6c9c36e4cc2c9df3807027426292c49c90183590a`
- `m8c_http_verify.py`：`376b9f53f17a337004a0bfc1826a26002d0680ebc78418a2be950fc15ff6f98d`（含独立断言 **A01–A26**，`A_CONTRACT_SHA=None`、`RUNNERS={}`）
- `m8c_browser_analytics.mjs`：`98510032ef9093491140320e89ed3ec18dc1d55a0d6c7dc2ad1d135d5ef79ee2`（含独立断言 **B01–B15**，`RUNNERS={}`）
- `m8c_final_run.sh`：`b4c38b31a2105c493538f6b3e2efd63f3f4d88754b7ff31a367ce7e8b10e4329`
- 快照基线指纹（`m8cprep-snapshot-fingerprints.txt`，`SNAP_SOURCE=head`）：后端清单 `13431035ad3d0fa5…`；契约 `api/openapi.json` `8f89c0feda6491d7…`（管理路径 26 条，`analytics` 0 条）；基线前端构建 `/tmp/pigsy-m7-b3-dist`：`index.html` `80262d67…`、`index-Ck0p0q3I.js`（781,475B）`84fbf004…`、`index-CrYc5axC.css`（67,225B）`110b47e5…`；五个实例实际服务的 `/openapi.json`（`5dca9915…`）与 `/app/`（`80262d67…`）均逐字节一致。

### 验证命令与结果（证据前缀 `m8cprep-`）

| 命令 / 步骤 | 退出码 | 结果（通过 / 失败 / 跳过 / 受阻） | 数据来源 |
|---|---:|---|---|
| `TAG=m8cprep SNAP_SOURCE=head sh frontend/verification/m8/m8c_final_run.sh` | **3** | 总编排 0 失败，仅未交付项受阻 | 隔离快照 `HEAD=d3dcc57` |
| ├ `rebuild`（snapshot + seed + start 5 实例） | 0 | 全部就绪（8856–8860 健康 200） | 离线合成 + 回放 + 运维副本 |
| ├ `http-analytics`（`m8c_http_verify.py`） | 3 | **75 项：通过 48，失败 0，跳过 0，受阻 27**（受阻 = 契约 1 + A01–A26） | 隔离合成冻结批 + 回放工作台（非真实） |
| ├ `browser-analytics`（`ego-browser nodejs`） | 3 | **27 项：通过 11，失败 0，跳过 0，受阻 16**（受阻 = B 探测 1 + B01–B15；1440/1024/390 无横向溢出、0 非 GET 请求） | 隔离联合实例 C + 演示 D |
| ├ `http-m3-regression`（实例 O 8859） | 0 | **M3 只读 22 / 22 + M3 指标专项 5 / 5 通过，失败 0** | 冻结运维样本副本（`ops-001` / `ops-002`） |
| └ `http-m7-regression`（独立 M7 重造库于 8856） | 0 | **81 / 81 通过，失败 0，跳过 0，受阻 0** | 隔离回放 + M7 样本（`simulated`） |
| `TAG=m8cprep SNAP_SOURCE=head sh frontend/verification/m8/m8c_final_run.sh close` | **0** | 5 实例全部 `SIGTERM` 退出，8856–8860 空闲，`staged=0 ahead=0` | 本机环境核对 |

### 过程中的脚本问题与修正（均非产品缺陷）

1. `m8c_seed_frozen.py`：① `build_cross_v2` 用 `sim_eu_ted` 调 CLI `validation open` 被拒（CLI 只认 `find_tender`），改为先 `sim_eu_ted` 早入池再 `find_tender` 晚入池，兼测反向跨来源归属；② `build_path_b_cli_check` 角色误写为 `creator`（应为 `buyer`）；③ 本脚本自检字典漏写 `immature: 0`。
2. `m8c_browser_analytics.mjs`：初稿误用 `browser.newPage()`，已改为本机 `ego-browser nodejs` 的 `taskSpace()` + CDP `Emulation.setDeviceMetricsOverride`。
3. `m8c_final_run.sh` / `m8c_instance.sh`：① 修正两处 `$var` 紧跟全角字符导致的 `unbound variable`；② `start_one` 去掉子 shell 并补 `< /dev/null` 解决 `subprocess.run(capture_output=True)` 在 M7 R13 的管道超时；③ `$T/regress/` 补复制 `m7c_seed_samples.py` 供 `m7c_seed_r13.py` 导入。
4. `m8c_http_verify.py` `5-I01`：初版拿造数前哈希去比启服后的 `wb-analytics.sqlite`（启服初始化会建幂等表）且把 WAL 读连接产生的 `-shm` 与 0 字节 `-wal` 误判为写入；已改为在启服后取基线哈希与 6 张业务表行数，要求请求后主库 sha256 不变、`-wal` 严格 0 字节、无 `-journal`、业务表行数不变（冻结目录 `5-I02` 仍保持严格 0 sidecar）。

### 初见审查

1. *「合成冻结批在临时目录标成 `operational` 才能进 `api/real.py`，会不会混淆模拟与真实？」* 不会冒充：`api/real.py` 拒收 `simulated` 本身已由第 4 批 `m8-unavailable` 实测覆盖；前 3 批沿用仓库 `api/tests/synthetic.py` 做法且仅存于 `/tmp/pigsy-m8c/frozen/`，清单与本记录一律标为「离线合成模拟样本」，与 `8859 O` 的冻结运维副本（`ops-001/ops-002`）物理分实例隔离。确信度：高。
2. *「`5-I01` 允许 `-shm` 和 0 字节 `-wal` 是否放宽了零写入标准？」* 未放宽：`wb-analytics.sqlite` 处 WAL 模式，只读连接也会生成 `-shm` 和 0 字节 `-wal`；实测主库 sha256 逐位不变（`2ea9a64f…`）、`-wal` 0 字节（0 写入帧）、6 张业务表行数不变。同时如实注明：服务启动阶段会初始化幂等表，本检查证明的是「分析请求期间零写入」。确信度：高。
3. *「工作区同时有 A、B 的未提交改动，如何证明准备段证据没混入半成品？」* 本轮以 `SNAP_SOURCE=head`（`git archive HEAD`）+ `/tmp/pigsy-m7-b3-dist` 运行；`m8cprep-snapshot-fingerprints.txt` 明确记录了工作区 `api/admin.py`、`api/real.py`、`api/analytics.py` 未进入快照，五个实例服务字节与 `HEAD` 及 M7 终验构建逐字节一致。确信度：高。
4. *「`m8cprep-isolation-before.txt` 里还留着上一轮调试未停的 8856–8860？」* 如实记录：第 2 轮脚本调试退出后未先 `stop` 即重跑第 3 轮；对比 `before` 与 `after`，除 `8856–8860` 由运行变为空闲外，其余 25 条本机监听（含 `8802/8804/8807/8810/8811/8943–8946`）逐行相同。正式联验轮将在五端口空闲时采集干净的 `before`。确信度：高。
5. *「通过的 48 + 11 + 27 + 81 项能说明 M8 功能可用吗？」* **不能**。它们只证明隔离基建、A6 及全边界样本真值、只读零写入校验、M3 指标回归与 M7 项目回归全部就绪；A01–A26 与 B01–B15 全部保持 `BLOCKED`，等待 A、B 同版后绑定实跑。确信度：高。

### 证据位置与下一条检查

- **证据**（`frontend/verification/m8/`，本机未跟踪）：`m8cprep-isolation-before.txt`、`m8cprep-isolation-after.txt`、`m8cprep-snapshot-fingerprints.txt`、`m8cprep-base-manifest.txt`、`m8cprep-front-src-manifest.txt`、`m8cprep-seed-frozen.log`、`m8cprep-seed-frozen.json`、`m8cprep-seed-workbench.log`、`m8cprep-seed-workbench.json`、`m8cprep-rebuild.txt`、`m8cprep-http-analytics.txt`、`m8cprep-browser-analytics.txt`、`m8cprep-http-m3-regression.txt`、`m8cprep-http-m7-regression.txt`、`m8cprep-instance-status.txt`；截图 `frontend/screenshots/m8/m8cprep-analytics/` 3 张（`c-1440x900.png`、`c-1024x768.png`、`c-390x844.png`）。
- **下一条检查（新会话在 A、B 同版后从本段恢复）**：
  1. 确认 A 组在本文登记的 `api/openapi.json` sha256 与字段口径，以及 B2 基于该契约完成接线并独立构建到 `/tmp/pigsy-m8-dist`。
  2. 将 A 登记的契约 sha256 填入 `m8c_http_verify.py` 的 `A_CONTRACT_SHA`，按 A 契约绑定 **A01–A26** 的 `RUNNERS`；按 B2 最终页面结构与文案绑定 `m8c_browser_analytics.mjs` 的 **B01–B15** `RUNNERS`。
  3. 在 8856–8860 全空闲状态下执行正式同版联验：`TAG=m8c1 sh frontend/verification/m8/m8c_final_run.sh`（默认 `SNAP_SOURCE=worktree`、`DIST_SRC=/tmp/pigsy-m8-dist`），随后 `TAG=m8c1 sh frontend/verification/m8/m8c_final_run.sh close`。要求失败 0、受阻 0、跳过 0，并核对实际服务字节、源码、契约与独立构建同版一致；任一缺陷按组登记后待修复重跑。

未提交、未推送。本轮按约定在 250k 前交接，后续请在新对话从本记录恢复。

---

# A 组交付记录 · 冻结报告修复（M8-A2）

## M8-A2（冻结报告 4 项口径修复与离线单测）· ZCode GLM-5.4，2026-12-08

**实际设置**：路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `d3dcc57`；模型 `GLM-5.4`（运行环境声明）；思考强度按派工为「高」（会话内无法机械读取，未核实）。仅修改 `api/real.py`、新增 `api/tests/test_m8_frozen.py` 并追加本交付单；未改接口结构与其他 API 文件，未动既有服务、共享 `dist` 和运营库，未提交、未推送。

**实际改动**
- `api/real.py`：
  1. `filter_options["sources"]` 与 `filter_options["config_versions"]` 改为遍历所有可用批次的 `batch.leads`，覆盖后批重复需求独有的来源和配置版本。
  2. `RealData` 增加 `merged_by_key`，`metrics_report` 中 `cross_batch_merged`（同时用于 `total` 与 `conversion`）在 `batch_id is None` 时按 `scoped_pairs` 命中归属需求的归并数求和（单批为 0，空筛选结果为 0）。
  3. `_lead_sources` 移除基于 `aliases` 映射别名的来源推断，仅统计 `batch.bundle["evidence"]` 中 `observed_at <= batch.cutoff` 的截止前实际证据来源。
  4. `metrics_report` 在 `batch_id is not None` 且该批可用时，`as_of` 返回该单批的 `cutoff`（全局视图仍取最大 `cutoff`）。
  5. 拆出 `_dedupe_details()`，保留 `_dedupe()` 2 元组返回签名以兼容既有 `api/tests/test_real.py:434`。
- `api/tests/test_m8_frozen.py`（新增，4 项隔离离线单测）：分别覆盖单批筛选项覆盖后批重复需求独有来源/版本、筛选后跨批归并数按命中归属需求计算（含空结果 0）、多来源仅计截止前实际证据（排除仅映射别名与截止后证据）、单批 `as_of` 使用单批截止时间。

**验证命令与结果（离线合成单元测试，未触碰真实服务或运营库）**
- `api/.venv/bin/python -W ignore::DeprecationWarning -m unittest api/tests/test_real.py api/tests/test_m8_frozen.py api/tests/test_openapi.py`
  - 退出码：`0`
  - 结果：`Ran 40 tests in 7.546s — OK`（`test_real.py` 29 项 + `test_m8_frozen.py` 4 项 + `test_openapi.py` 7 项，0 失败 0 错误 0 跳过）。

**文件指纹（SHA-256）**
- `api/real.py`：`04bb20e83885b1617ee5d96636344c4f22878bd7a565eb0bfcb275d533a790e2`
- `api/tests/test_m8_frozen.py`：`d310b210b34ed09c66e3f06989cf513f6993b45c2a1fdbb72a78cbba0b3a2deb`
- `api/openapi.json`（未改动，只读核对）：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`

**初见审查与遗留项**
- *反驳*：若 `batch_id` 指定的批次在配置中存在但加载失败（`unavailable`），`batches` 为空列表，`as_of` 会回退到 `data.as_of`（全局最大截止时间）。
- *回应*：保持 `as_of: str` 契约结构不变且不崩溃，无额外接口改动；其余 API 与契约发布仍由 A 组负责。确信度：高。

---

# A 组交付记录 · 只读 API、契约发布与后端测试（M8-A1）

## M8-A1（契约发布、工作台只读分析实现、专项测试与全量回归）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（`api/real.py` 后续口径修复与 `api/tests/test_m8_frozen.py` 按 Codex 复核交由 A2 单独完成，本组收尾时已同版核对契约一致并联合验证全部 10 个 API 测试模块 + W5 回归通过）。

**实际设置**：路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `d3dcc57`（开工与收尾核对一致，`git diff --cached --quiet` 退出 0，`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。全程隔离离线临时目录与空闲端口，未动 `pigsy_scout/`、`frontend/`、`data/`、共享 `frontend/dist`、运营库与现有服务；结束后无残留进程（`pgrep -f pigsy-m8-` 无结果）。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | `uv run --frozen --project api python -m api.export_openapi --check` 退出 0，契约含 `GET /api/v1/admin/analytics`（仅 GET，含 200/403/422/503） | **已验证达成**：退出 0，sha256 `40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（458,584 字节） |
| ② | 新增 `api/tests/test_analytics.py` 退出 0（覆盖 Scout 失败重跑、跨 Scout 去重、时间范围、项目偏差含首批/补货/混币种/同秒/缺失/不可比、只读不写、503、脱敏） | **已验证达成**：`Ran 8 tests in 10.741s — OK`，退出 0 |
| ③ | 回归 `api.tests` 全套模块 + `tests.test_webfollow_w5` 退出 0 | **已验证达成**：8 模块同进程 235/235 OK + `test_real` 29/29 OK + A2 `test_m8_frozen` 4/4 OK（合计 **268/268**）；`tests.test_webfollow_w5` **10/10** OK |
| ④ | 未暂存未推送、不碰运营库与现有服务 | **已验证达成**：`git diff --cached --quiet` 退出 0、`main...origin/main` 0 超前、无残留进程 |
| ⑤ | 追加本组交付记录与字段口径到 `UI2-M8.md` | **已验证达成**（本段） |

### 实际改动（仅 `api/`，未提交）

- `api/analytics.py`（新增）：`AnalyticsCenter` 与严格类型契约模型（全部 `ConfigDict(extra="forbid")`，无宽松 `dict`）。只读读取已配置管理工作台，绝不写表、绝不触发探测、输出整体经 `admin.sanitize_config_output` 脱敏。
- `api/admin.py`：在 `Admin.__init__` 组合根挂接只读 `self.analytics = AnalyticsCenter(self.wb, self.opportunities, self.projects, self.schedule.store)`。
- `api/app.py`：① 在 `MetricsData` 上保留全部 M3 既有字段不变，新增 5 个追加式严格模型字段（`applied_filters / filter_options / attribution_rule / conversion / source_quality`）；② 新增 `AdminAnalyticsEnvelope` 与只读路由 `GET /api/v1/admin/analytics`（沿用 `ADMIN_RESPONSES` 与回环 `Host` 中间件，仅 GET）。
- `api/openapi.json`：重新导出（管理路径 26→27，写操作仍 15）。
- `api/tests/test_openapi.py`：管理路径数 26→27，登记 `("/api/v1/admin/analytics", "get")`，新增 `test_m8_analytics_contract` 钉住工作台分析全模型 `additionalProperties: false` 与冻结指标追加字段。
- `api/tests/test_admin.py`：`test_contract_export_is_reproducible_and_contains_admin` 管理路径数 26→27（写操作数仍 15）。
- `api/tests/test_analytics.py`（新增，8 项）：覆盖守卫/隔离/独立性（3 项）、Scout 效能（4 项）、项目净收益偏差（1 项全场景）。
- *说明*：`api/real.py` 初版追加扩展由本组落盘后，按 Codex 复核指令交由 A2 单独完成 4 项筛选与多来源口径修复及 `api/tests/test_m8_frozen.py`，本组未再改动这两个文件。

### 契约与字段口径登记（供 B2、C 正式联验）

- **契约指纹**：`api/openapi.json` sha256 `40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（458,584 字节）；管理路由 `27` 条、写操作 `15` 个、`GET /api/v1/admin/analytics` 仅 `GET`。
- **回应 B1 交接清单两项确认**：
  1. `/api/v1/metrics` 查询参数未变（仍为 `mode=real` 必填、`batch_id / source / config_version` 选填）；响应在保留全部 M3 原字段基础上追加 5 个只读字段，见下表。
  2. `Capability` 未新增字段；`GET /api/v1/admin/analytics` 与既有 `/api/v1/admin/*` 只读端点同边界：必须通过 `--admin-config` 配置工作台（未配置一律 `503 admin_not_configured`，`capability.write_enabled == true` 时可读，GET 无需 CSRF，仍校验回环 `Host` 否则 `403 host_not_allowed`）。

#### 1. `GET /api/v1/metrics?mode=real`（冻结报告，M3 保留 + M8 追加式字段）

- **保留不变**：`data_origin`、`as_of`（单批可用时为该批 `cutoff`，否则全局最大 `cutoff`）、`batches[]`、`total`、`by_source[]`、`by_config_version[]`、`unavailable[]`。
- **追加字段**（全部基于去重后线索重算，绝不平均各批/各来源百分比）：
  - `applied_filters`: `{batch_id, source, config_version}`。
  - `filter_options`: `{batches: [{batch_id, label, cutoff}], sources: string[], config_versions: string[]}`（跨所有已加载可用批次计算，筛选激活时仍保留完整可选项）。
  - `attribution_rule`: 同批跨来源归属（最早观察来源）与跨批去重归属（公告 + 轮次 + 标段，首次入池最早批次）及汇总重算说明。
  - `conversion`: 仅展示证据支持的四阶段（`stages[]`：`pooled` 去重入池 → `buyer_confirmed` 买家确认 → `valid_quote` 限时有效报价 → `timely_advance` 有效报价且按时推进）；分开给出 `leads / matured / immature / contacted / contacted_confirmed / confirmed / quote_confirmed / quote_matured / quote_immature / valid_quote (= success + late_advance + only_quote) / timely_advance (= success) / late_advance / only_quote / no_quote / multi_source_leads / cross_batch_merged / valid_quote_rate`；附 `opportunity_ids`（最多 50 条规范 M3 id）、`opportunity_ids_total`、`opportunity_ids_truncated` 与 `evidence_basis`。零分母时 `rate: null, state: "no_data"`。
  - `source_quality[]`: 按来源归属重算的每来源明细（含 `MetricBlock` 全部字段 + `quote_matured / valid_quote / timely_advance / late_advance / only_quote / no_quote / multi_source_leads / valid_quote_rate / batch_ids / config_versions / opportunity_ids`（最多 20 条）` / opportunity_ids_total / opportunity_ids_truncated`）。

#### 2. `GET /api/v1/admin/analytics`（工作台只读分析，与冻结报告完全独立）

- **查询参数**（全选填）：
  - `data_class`: `"operational" | "simulated"`
  - `scout_id`: Scout id（不存在 `422 scout_unknown`）
  - `version_id`: 版本 id（不存在 `422 version_unknown`）
  - `path_type`: `"procurement" | "creator"`
  - `currency`: 项目币种筛选（仅作用于 `projects`，大小写不敏感）
  - `scope`: `"primary" | "restock"`（仅作用于 `projects`）
  - `window_from` / `window_to`: 带明确时区的 ISO-8601 UTC 时间（含边界；缺时区/非法/`window_from > window_to` 返回 `422 invalid_parameter`）
- **错误信封**：`{error: {code, message, request_id}}`；`403 host_not_allowed`、`405 method_not_allowed`（POST/PUT/DELETE）、`422 scout_unknown | version_unknown | invalid_parameter`、`503 admin_not_configured`。
- **响应 `data`（`meta: {mode: "admin", as_of}`）**：
  - 顶层：`source_kind: "workbench"`、`replay_only: bool`、`realtime_notice`（明确实时状态不替代冻结成熟率）、`applied_filters`、`filter_options`（筛选前完整可选项）、`time_range`（`mode: "all" | "window"`、`window_from/to`、`as_of`、`observed_run_from/to`、`observed_opportunity_from/to`、`rule`）。
  - `scouts`（A1、A2）：
    - `summary`: `total_scouts / scouts_with_runs / runs / schedule_runs / deduplicated_opportunities / cross_scout_shared_opportunities / validation / attribution_rule / realtime_notice`。
    - `items[]`（每 Scout）及嵌套 `versions[]`（每版本）：
      - 采集运行 `runs`（`total / succeeded / failed / blocked / in_progress / retried / success_rate / latest_run_id / latest_run_status / latest_run_at / recent_run_ids`）与定时增量运行 `schedule_runs`（`total / succeeded / failed / partial / blocked / in_progress / retried / recent_run_ids`）分列，且与商机数严格区分。
      - 去重商机与跨 Scout 归属：`attributed_opportunities`（首次入池归属，各 Scout 合计 == 全局 `deduplicated_opportunities`）、`touched_opportunities`（触达的去重商机，重跑不重复计）、`shared_with_other_scouts`（跨 Scout 共有数）。
      - 实时验证进度 `validation`（基于 `attributed_opportunities`，九态互斥完备：`no_task` + `in_progress` [`unconfirmed + confirmed_awaiting_quote + confirmed_no_valid_quote + quoted_only`] + `closed` [`advanced + rejected + expired + withdrawn`] == `total_opportunities`，另列 `buyer_confirmed_live`）。
      - 回跳标识：`scout_id / version_id / recent_run_ids / opportunity_ids`（最多 20 条 + `total/truncated`）` / shared_opportunity_ids`（最多 20 条）。
  - `projects`（A4）：
    - `summary`: 仅计数（`total_projects / total_entries / comparable_samples / missing_actual_count / incomparable_count / group_count / currencies / mixed_currencies / variance_rule`），**绝不跨币种、跨周期、跨口径或跨数据性质相加金额**。
    - `groups[]`: 严格按 `(data_class, currency, period, scope)` 分列；`state: "ok" | "no_data"`；`comparable_samples == 0` 时所有金额合计、均值与 `direction` 严格为 `null`（不填 0）。
    - `comparable[]` / `missing_actual[]` / `incomparable[]`: 每项对应一个 `(project_id, scope)`，含完整项目定位（`project_id / opportunity_id / title / path_type / data_class / stage / stage_label / scout_id / scout_name / version_id / version_tag / owner / assessment_id / model_id / started_at / delivered_at / updated_at`）、`scope / scope_label / status / reason_code / reason / currency / period / baseline_integrity_ok / reconciliation_ok`、最新实际溯源（`actual_id / actual_recorded_at / actual_event_seq / actuals_count`，同秒按 `webfollow_handover_events.event_seq` 定序）、净收益偏差 `net_variance = actual_net - estimated_net` 与方向 `direction: "above_estimate" | "below_estimate" | "on_estimate" | null`、收入/成本/工时/峰值资金占用/ROI 对照；缺失实际与不可比项以及未知字段（如 `peak_cash: null`）严格为 `null`，不填零。
    - `reason_code` 枚举：`not_delivered_yet`、`actual_not_recorded`（缺失实际）；`baseline_integrity_failed`、`baseline_scope_missing`、`baseline_unit_missing`、`unknown_estimate`、`currency_mismatch`、`period_mismatch`、`comparison_failed`、`reconciliation_failed`、`unknown_amount`（不可比）。

### 验证命令与结果（全部隔离离线合成与录制回放样本，无真实运营数据源）

| 命令 | 退出码 | 结果 | 数据来源 |
|---|---:|---|---|
| `uv run --frozen --project api python -m api.export_openapi --check` | 0 | `一致：api/openapi.json sha256 40f25af5…（458584 字节）` | 静态契约导出 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest -v api.tests.test_analytics` | 0 | `Ran 8 tests in 10.741s — OK` | 离线回放 + 合成样本（`simulated`）+ 合成冻结对照 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_admin api.tests.test_analytics api.tests.test_app api.tests.test_demo api.tests.test_openapi api.tests.test_opportunities api.tests.test_projects api.tests.test_suppliers` | 0 | `Ran 235 tests in 118.092s — OK` | 离线回放 + 合成模拟 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_real` | 0 | `Ran 29 tests in 5.132s — OK`（联合 A2 `api/real.py`） | 离线合成冻结样本 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_m8_frozen` | 0 | `Ran 4 tests in 0.001s — OK`（A2 新增单测只读核验） | 离线合成冻结样本 |
| `python3 -W error::ResourceWarning -m unittest tests.test_webfollow_w5` | 0 | `Ran 10 tests in 2.282s — OK` | 离线 W5 单元测试 |

### 文件指纹（SHA-256，当前同版工作区）

- `api/analytics.py`：`4e89599e96b25e4b9634eb11f96b4de9679e21742e32e6db8dd68a25717b52ea`
- `api/admin.py`：`341f3a9f0629a47209a9609acbc42800603efc377e1637b0ab0cc47d20d302e9`
- `api/app.py`：`2f68d545cf26ae88a34c3ec71eea27bf4eb8bda301f376f560dd58f22f4af9db`
- `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`
- `api/tests/test_analytics.py`：`504c17a131b33aff3420fcae6128aa3b2e80dd5749d3097c81d934bfad83f5b2`
- `api/tests/test_openapi.py`：`b6cac34cf534f9bc4836f70e8ceeaab1c9290608060729690420ca3c7fe902f4`
- `api/tests/test_admin.py`：`de1069c3b2f8de8e710b11a96ccee3c5b277bbdfb91afee6b531c2770e453ded`
- （A2 负责，同版核对）`api/real.py`：`04bb20e83885b1617ee5d96636344c4f22878bd7a565eb0bfcb275d533a790e2`；`api/tests/test_m8_frozen.py`：`d310b210b34ed09c66e3f06989cf513f6993b45c2a1fdbb72a78cbba0b3a2deb`

### 初见审查（多疑资深工程师反驳与回应）与遗留项

1. *反驳：「`GET /api/v1/admin/analytics` 内部调用了 `OpportunityCenter._snapshot` 和 `HandoverStore.list_handovers` / `compare_actual_vs_estimate`，它们底层连接不是全带 `?mode=ro`，你怎么保证接口绝不写库？」*
   - **回应**：`Admin.__init__` 建表仅发生在服务启动阶段；`query()` 本身对 `scout_schedule_runs` 与 `webfollow_handover_events` 直接走 `?mode=ro` 只读连接，复用的三个存储层读方法均只执行 `SELECT`。已在 `test_analytics.py` 对 `ScoutEfficacyTest` 与 `ProjectProfitVarianceTest` 实测请求前后 SQLite `PRAGMA data_version`、全部表行数与运行 ID 列表逐项一致。确信度：高。
2. *反驳：「若工作台有某条历史交接项目，其源商机已不在商机中心，或者某 Scout 有旧版本运行但版本已被删，接口会不会 500？」*
   - **回应**：`_build_project_entries` 在 `brief is None` 时回退 `opportunity_id=None, title=""` 并按 `model_id` 推断 `path_type`；`_build_scouts_block` 把运行记录中出现的 `version_id` 与版本表取并集，缺失版本标签时降级显示 `version_id` 或 `"未记录版本"`，不会抛 KeyError。该退化分支已读代码核实，但未在 `test_analytics.py` 单建孤儿交接/删版本夹具实跑（列为未测边界）。确信度：中。
3. *反驳：「工作台时间范围筛选对运行用 `started_at/created_at`、对商机用 `first_pooled_at`、对项目用 `started_at`，若项目在窗内录了实际收支但启动于窗前，按时间窗筛选项目时会看不到它。」*
   - **回应**：已在 `time_range.rule` 明确声明三类对象的筛选时间字段，保证同一窗口内「新启动项目」与「新入池商机」口径一致且确定可复现；默认不传时间范围时统计工作台全部记录。确信度：高。
4. *遗留项*：前端接线（M8-B2）与同版 HTTP/浏览器联验（M8-C）待 B2、C 组基于已发布的 `api/openapi.json`（`40f25af5…`）继续执行；本组未做任何提交或推送。

---

## M8-C2（HTTP 脚本按工作区 OpenAPI 绑定 A01–A26，独立执行 HTTP 与 M3/M7 回归并 close；检出补货周期产品缺陷交 A3 修复）· ZCode GLM-5.4，2026-12-08 19:50–20:08 CST

**状态一句话**：`frontend/verification/m8/m8c_http_verify.py` 已按工作区现有 OpenAPI（`40f25af5…`）完成 `A_CONTRACT_SHA` 与 **A01–A26** 全部绑定并执行独立联验（不改产品代码与浏览器脚本，浏览器联验按派工跳过，正式同版另组执行）。结果：`rebuild` 退出 **0**；`http-analytics` **75 项（通过 69、失败 6、跳过 0、受阻 0）** 退出 **1** —— **6 项失败（A13/A15/A16/A18/A19/A20）均由同一产品缺陷触发**（`api/analytics.py` 补货周期误判，已报 A3 修复，断言按正确口径保留）；`http-m3-regression` **22/22 + M3 指标专项 5/5 通过** 退出 **0**；`http-m7-regression` **81/81 通过** 退出 **0**；`close` 退出 **0**，五端口（`8856–8860`）已全空闲。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD=d3dcc57`（开工与收尾核对一致，`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅修改 `frontend/verification/m8/m8c_http_verify.py` 与追加本记录，未改产品代码、`m8c_browser_analytics.mjs`、共享 `frontend/dist`、既有服务与运营库；独占 `127.0.0.1:8856–8860`，证据前缀 `m8c2-`。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 仅修改 `m8c_http_verify.py`（填入 `A_CONTRACT_SHA` 并绑定 A01–A26），不动产品代码与浏览器脚本 | **已验证达成**：`m8c_http_verify.py` sha256 `a93d6dc78c422ec2…`；`m8c_browser_analytics.mjs` 保持 `98510032ef909349…` 未变；`frontend/dist` 5 文件 sha256 与基线逐项一致 |
| ② | 隔离快照 `rebuild` 退出 0，`m8c_http_verify.py` 契约与 A01–A26 全部解阻执行（`BLOCKED=0`、`SKIP=0`），按正确口径如实报告通过/失败 | **已验证达成**：`rebuild` exit 0；`http-analytics` exit 1（75 项：通过 69、失败 6、跳过 0、受阻 0；A01–A12、A14、A17、A21–A26 与第 0/1/2/3/5 节全过，6 项失败全部定位至 `api/analytics.py` 补货周期产品缺陷） |
| ③ | M3 只读与指标回归、M7 HTTP 回归均退出 0（浏览器联验按派工跳过） | **已验证达成**：`http-m3-regression` exit 0（22/22 + 5/5）；`http-m7-regression` exit 0（81/81）；`browser-analytics` 跳过（正式同版另组执行） |
| ④ | `close` 退出 0（5 实例全停、8856–8860 空闲、其余监听不变、`staged=0`、`ahead=0`）并追加本交付单 | **已验证达成**：`close` exit 0，`m8c2-isolation-before.txt` 与 `m8c2-isolation-after.txt` 除自建实例外 25 条监听逐行相同 |

### 实际改动（仅 HTTP 联验脚本与本交付记录）

- `frontend/verification/m8/m8c_http_verify.py`（sha256 `a93d6dc78c422ec25a1a170fc52940b18fa3db6e8b102068813256adc8920670`）：
  - 填入 `A_CONTRACT_SHA = "40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12"`。
  - 按 OpenAPI 契约与 `V1-ACCEPTANCE.md` / `UI2-M8.md`（含 M8-A2 冻结筛选口径：单批 `as_of`、全量 `filter_options`、筛选后 `cross_batch_merged`、仅截止前实际证据 `multi_source_leads`）绑定全部 **A01–A26** 独立断言函数；所有动态 ID 与同秒样本真值均从当次 `seed-frozen.json` / `seed-workbench.json` 读取，无硬编码 UUID。
  - 保留 `A23` 带合法 `Origin` + `X-CSRF-Token` + `application/json` 验证路由层严格返回 `405`（而非仅停在 CSRF 403），保留 `A24` 零写入与 `A25` 全部 64 份响应/错误信封脱敏扫描。

### 检出的产品缺陷（交 M8-A3 修复，C 组保留正确口径断言）

- **缺陷 P1（阻塞 A13/A15/A16/A18/A19/A20）：`api/analytics.py` 对 `scope="restock"` 补货收益周期的校验与归组违背 `pigsy_scout/webfollow_w5.py` 口径**
  1. **误判为不可比（`api/analytics.py:1169`）**：当前代码一律执行 `if act_period != ref_period:`，将合法补货实际记录（如 `M8_B_RESTOCK` 的 `restock` 记录 `period="首批定制（补货另列独立情景） · 补货第1批"`）误判为 `status="incomparable"`、`reason_code="period_mismatch"`、`net_variance=null`。而产品核心域 `pigsy_scout/webfollow_w5.py:983-991` 明确规定：`scope == "primary"` 要求 `per == ref["period"]`，`scope == "restock"` 要求 `per.startswith(ref["period"])`（且 `compare_actual_vs_estimate` 正常返回 `baseline_integrity_ok=True, reconciliation_ok=True, net_delta=-200.0`）。
  2. **补货周期字段未采用实际/对比周期（`api/analytics.py:1107, 1216`）**：`row["period"]` 初始化为 `ref_period` 且可比分支（line 1216）未以 `comp["period"]` / `act_period` 覆盖。修复 line 1169 后需同步在 `scope == "restock"`（或存在合法 `act_period` 时）将 `row["period"]` 设为实际/对比周期（`首批定制（补货另列独立情景） · 补货第1批`），否则补货分批记录会失去独立周期名并无法与 `compare_actual_vs_estimate` 对齐。
  3. **连带影响核实**：逐条核对本次 6 项失败（`4-A13` `filter:scope=restock; filter:window`、`4-A15` `missing_group USD|restock`、`4-A16` `restock=None`、`4-A18` `comparable_samples=5!=6`、`4-A19` `incomparable=2!=1`、`4-A20` `bucket_ids[USD|restock]`）确认全部由 P1 单一根因导致；另外对冻结 `batch_id=m8-unavailable`、`batch_id=m8-cross-v2`、工作台 `currency=EUR`、仅 `version_id`、不匹配 `scout_id+version_id` 与宽/空时间窗做了额外只读探测，**未发现其他产品缺陷**。

### 验证命令与结果（证据前缀 `m8c2-`，后端快照与 M8-A1 + M8-A2 同版）

| 步骤 / 命令 | 退出码 | 结果（通过 / 失败 / 跳过 / 受阻） | 数据来源 |
|---|---:|---|---|
| `python3 -m py_compile frontend/verification/m8/m8c_http_verify.py` | 0 | 语法校验通过 | 本地脚本 |
| `TAG=m8c2 SNAP_SOURCE=worktree sh frontend/verification/m8/m8c_instance.sh rebuild` | 0 | 5 实例（8856–8860）就绪，全部健康 200 | 离线合成冻结批 + 回放工作台 + 运维副本 |
| `python3 frontend/verification/m8/m8c_http_verify.py /tmp/pigsy-m8c` | **1** | **75 项：通过 69，失败 6，跳过 0，受阻 0**（A01–A12、A14、A17、A21–A26 及第 0/1/2/3/5 节全过；A13/A15/A16/A18/A19/A20 失败均因缺陷 P1） | 离线合成冻结样本 + 回放工作台（`simulated`，非真实） |
| `browser-analytics`（`m8c_browser_analytics.mjs`） | — | **跳过**（按 M8-C2 派工不改不跑浏览器，待 A3 + B2 正式同版由另组执行） | — |
| M3 只读与指标回归（8859 O，`m7c_m3_readonly.py` + M3 指标专项） | 0 | **只读 22/22 + 指标专项 5/5 通过，失败 0** | 冻结运维样本副本（`/tmp/pigsy-m5b/real`：`ops-001` / `ops-002`） |
| M7 项目管理 HTTP 回归（独立 M7 重造库于 8856 W） | 0 | **81/81 通过，失败 0，跳过 0，受阻 0** | 隔离回放 + M7 样本（`simulated`） |
| `TAG=m8c2 SNAP_SOURCE=worktree sh frontend/verification/m8/m8c_final_run.sh close` | 0 | 5 实例全部 `SIGTERM` 退出，8856–8860 全空闲，`staged=0 ahead=0` | 本机环境核对 |

### 快照与文件指纹（SHA-256，见 `m8c2-snapshot-fingerprints.txt`）

- 本轮快照后端清单 `base-manifest`：`90c09816ea1cd4ccdd27857937cfa7ae647df1f605f0ffca922b652b7e6b93fd`（与工作区 `api/*.py`、`api/openapi.json` 全部 `same`）：
  - `api/analytics.py`：`4e89599e96b25e4b…`（与 M8-A1 一致，A3 修复前版本）
  - `api/real.py`：`04bb20e83885b161…`（与 M8-A2 一致）
  - `api/app.py`：`2f68d545cf26ae88…`、`api/admin.py`：`341f3a9f0629a472…`
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（5 实例服务规范化指纹 `251b07f71405a70e…` 逐字节一致）
- 联验脚本：`frontend/verification/m8/m8c_http_verify.py`：`a93d6dc78c422ec25a1a170fc52940b18fa3db6e8b102068813256adc8920670`；`m8c_browser_analytics.mjs` 未动（`98510032ef909349…`）。
- 构建产物：本轮快照自 `/tmp/pigsy-m8-dist`（B1 19:28 构建，`index.html` `03b48d3d…`，`index-ck9xnEfL.js` `aad9d066…`；快照时 `frontend/src` 已有 B2 进行中改动故 `构建不早于源码=否`，但本轮仅验后端 HTTP 且跳过浏览器，不构成前端同版证据）；共享 `frontend/dist` 5 文件零变动（`index.html` `70d16fe7…`）。
- 证据文件（`frontend/verification/m8/`，本机未跟踪）：`m8c2-isolation-before.txt`、`m8c2-isolation-after.txt`、`m8c2-snapshot-fingerprints.txt`、`m8c2-base-manifest.txt`、`m8c2-front-src-manifest.txt`、`m8c2-seed-frozen.log`、`m8c2-seed-frozen.json`、`m8c2-seed-workbench.log`、`m8c2-seed-workbench.json`、`m8c2-rebuild.txt`、`m8c2-http-analytics.txt`、`m8c2-http-m3-regression.txt`、`m8c2-http-m7-regression.txt`、`m8c2-instance-status.txt`。

### 初见审查（多疑资深工程师反驳与回应）与交接下一条检查

1. *反驳：「6 项失败都归因于补货周期误判，是否可能掩盖了 `window` 筛选或 `incomparable` 里的第二个缺陷？」*
   - **回应**：已逐条拆解核对：`window` 宽/空窗实测 `mode=window`、`runs=11/0`、`total_projects=8/0`，仅因 `comparable_samples=5!=6` 失败；`incomparable` 列表中 `M8_A_INCOMPARABLE` 本身正确标为 `baseline_integrity_failed` 且 `net_variance=null`，仅因多混入了被误判的 `M8_B_RESTOCK`（`period_mismatch`）导致计数为 2。A3 修完 P1（含 `1169` 前缀判断与 `1107/1216` 补货周期字段赋值）后，6 项预期同步转绿。确信度：高。
2. *反驳：「`m8c2-snapshot-fingerprints.txt` 显示前端构建早于工作区 `frontend/src`，本轮结果能否当作 M8 正式同版证据？」*
   - **回应**：**不能**，且已如实标明。本轮仅验证后端 HTTP（M8-A1 + M8-A2 同版）与 M3/M7 回归，浏览器联验明确记为跳过；正式同版联验须在 A3 修复 P1、B2 完成接线并重建 `/tmp/pigsy-m8-dist`、浏览器脚本绑定 B01–B15 后，由后续组按 `TAG=m8c1` 全套重跑并达成 0 失败 0 受阻 0 跳过。确信度：高。
3. **交接下一条检查（正式同版联验组）**：
   - 核对 M8-A3 在 `api/analytics.py` 修复 P1（`scope="restock"` 周期前缀放行 + 可比补货行 `period` 使用实际/对比周期）并确认 `api/openapi.json` 是否仍为 `40f25af5…`（若有变动则更新 `m8c_http_verify.py` 的 `A_CONTRACT_SHA`）。
   - 核对 M8-B2 基于同版 OpenAPI 完成前端接线与 `/tmp/pigsy-m8-dist` 重建，绑定 `m8c_browser_analytics.mjs` B01–B15 后执行 `TAG=m8c1 sh frontend/verification/m8/m8c_final_run.sh` 及 `close`，要求 HTTP 75/75、浏览器、M3 与 M7 全部 0 失败 0 受阻 0 跳过。

---

# B 组交付记录 · 契约接线、单测、独立构建与隔离 HTTP 冒烟（M8-B2）

## M8-B2（接手 B1：按 A 真实契约生成类型、完成前端接线、多周期补货兼容、单测、独立构建与隔离 HTTP 只读冒烟）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（类型生成、前端接线、多周期补货 React key/提示/校验与单测、`typecheck`、`lint`、全部 259 项单测、独立构建 `/tmp/pigsy-m8-dist` 及隔离离线 HTTP 只读冒烟全部通过；共享 `frontend/dist` 与受保护路径零改动；真实浏览器联验留待 C 组同版执行）。

**实际设置**：路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与交付核对一致，`git diff --cached --quiet` 退出 0，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动 `frontend/src/` 下文件及追加本交付单，未改动 `api/`、`pigsy_scout/`、`data/`、共享 `frontend/dist` 及既有服务；隔离冒烟仅使用 `127.0.0.1:18876–18877` 与临时目录 `/tmp/pigsy-m8-b2-smoke-*`，结束后已终止进程、清理临时目录并确认端口空闲。

**开工前定的完成标准对照（机械判定）**

| # | 完成标准（机械判定） | 结果 |
|---|---|---|
| ① | 以 `api/openapi.json`（`40f25af5…`）执行 `npm run gen:api` 生成 `schema.d.ts`，将前端接口、运行时校验与页面组件对齐真实契约（并兼容 A3 多周期补货） | **已验证达成**：`gen:api` exit 0；全部【暂定】类型替换为 `schema.d.ts` 投影；`live.ts` 绑定 `GET /api/v1/admin/analytics` 及 `/api/v1/metrics` 查询参数；全部项目行/卡片 React `key` 含 `period` |
| ② | `npm run -s typecheck`、`npm run -s lint`（0 错误、警告 ≤ 基线 10）、`npm run -s test`（既有全过 + M8 新增全过）均 exit 0 | **已验证达成**：typecheck exit 0；lint exit 0（10 警告 0 错误，M8 文件 0 警告）；test exit 0（**13 文件 259 项通过**，0 失败 0 跳过） |
| ③ | `npx vite build --outDir /tmp/pigsy-m8-dist` exit 0，共享 `frontend/dist` 5 文件 SHA-256 逐项不变 | **已验证达成**：独立构建 exit 0（210ms，产物 5 文件）；`frontend/dist` 5 文件指纹与基线逐行一致 |
| ④ | 隔离离线实例完成只读 HTTP 冒烟（含前端 TS 运行时校验器实测真实响应、零写入、只读 503 隔离），关闭自建实例并核对 A 最新指纹，不提交推送 | **已验证达成**：18876（联合）+ 18877（只读）冒烟全过；4 份实测响应全部通过 `CHECKS.metrics` + `toMetrics` + `ANALYTICS_CHECKS.workbench`；工作台库 sha256 不变且 WAL 0B；端口已清空；A 指纹已核对 |

### 实际改动（仅 `frontend/src` 与本单追加段，未提交）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/api/schema.d.ts` | 由 `npm run gen:api` 从 `api/openapi.json`（`40f25af5…`）重新生成，包含 `AdminAnalyticsData` 及 `MetricsData` 新增 5 字段。 |
| `frontend/src/api/analytics.ts` | 移除全部【暂定】类型，改为 `schema.d.ts` 严格投影；新增运行时契约校验 `ANALYTICS_CHECKS.workbench`（兼容同项目多周期补货）；URL 参数扩展 `version_id`、`window_from`、`window_to` 并纳入 `ANALYTICS_REAL_ONLY_PARAMS`；复用 `manage.ts` 的 `SCOUT_STATUS_LABEL`；新增 `isoToBeijingInput`、`frozenScopeLabel`。 |
| `frontend/src/api/contract.ts` | `Api.getMetrics` 支持可选第二参数 `query?: FrozenFilters`（保持对既有 M3 调用方零破坏兼容）；`CHECKS.metrics` 补全 `applied_filters / filter_options / attribution_rule / conversion / source_quality` 校验。 |
| `frontend/src/api/real-view.ts` | `toMetrics` 完整投影 `applied_filters / filter_options / attribution_rule / conversion / source_quality`（并同步 `total`/`by_source` 比率字段以零改动兼容既有 M3 `mode.test.tsx`）。 |
| `frontend/src/api/live.ts` | 绑定 `analyticsApi()`（`GET /api/v1/admin/analytics`，带全 8 项查询参数与 `ANALYTICS_CHECKS.workbench` 校验，仅真实模式提供、演示模式不暴露）；`getMetrics` 透传 `batch_id / source / config_version`。 |
| `frontend/src/hooks.ts` | `useMetrics(mode, query?)` 支持冻结筛选查询键（无筛选时与概览共享 `['metrics', mode]`）。 |
| `frontend/src/components/analytics-conversion.tsx` | 对齐真实 `/api/v1/metrics` 契约：从 `filter_options` 渲染筛选项，全组合筛选（含 `来源 × 配置版本`）交由服务端去重重算；展示证据支持的**四阶段**转化（去重入池 → 买家确认 → 限时有效报价 → 有效报价且按时推进）、跨来源共同印证、跨批合并、来源质量卡片及规范商机回链；保持 0 `<table>` 不破坏 M3 四表结构。 |
| `frontend/src/components/analytics-workbench.tsx` | 对齐真实 `AdminAnalyticsData` 契约：工作台筛选补齐 `Scout 版本`（切换 Scout 自动清理不归属版本）与 `起始/截止时间（北京时间）`；Scout 效能分列采集运行（含成功率、重试、阻塞）、定时增量运行、归属/触达/跨 Scout 共有去重商机、实时验证进度、嵌套各版本子行与窄屏版本子列表及回链；项目收益严格按 `(data_class, currency, period, scope)` 分列汇总，多币种标明分列，缺失实际（`missing_actual`）与不可比单列未知不填零；**全部项目汇总、可比表、可比卡片、缺失实际与不可比项 React `key` 均含 `period`（及 `actual_id`）以兼容 A3 补货多周期**。 |
| `frontend/src/routes/analytics.tsx` | `useMetrics` 接入 `filters.frozen`；两类数据源带筛选报错时提供一键清除筛选恢复；`MetricsViewSections` 安全处理空 `cutoff` 并按服务端筛选语义展示 M3 明细；口径说明补充按项目+口径+完整周期分别取最新与补货多周期。 |
| `frontend/src/test/real-fixtures.ts`、`frontend/src/test/analytics-fixtures.ts` | 夹具严格对齐 `schema.d.ts` 真实契约；`analytics-fixtures.ts` 含同项目双补货周期（`首批定制 · 补货第1批` + `首批定制 · 补货第2批`）、多版本、跨 Scout 共有、混币种、同秒事件序号、缺失实际与不可比。 |
| `frontend/src/analytics.test.tsx`、`frontend/src/api/live.test.ts` | `analytics.test.tsx`（14 项）更新对齐真实契约并新增同项目双补货周期零 React duplicate-key 警告断言、组合冻结筛选透传与 Scout/版本联动；`live.test.ts` 新增 4 项验证 `/metrics` 透传与契约拒收、`/admin/analytics` 透传/多周期校验/422/503/契约拒收与演示隔离。 |

### 验证命令与结果

| 检查 | 命令 | 退出码 | 结果 | 数据来源 |
|---|---|---:|---|---|
| 契约类型生成 | `cd frontend && npm run gen:api` | 0 | `../api/openapi.json → src/api/schema.d.ts [114.8ms]` | 静态 OpenAPI 契约 |
| 类型检查 | `cd frontend && npm run -s typecheck` | 0 | 通过（0 错误） | 静态检查 |
| Lint | `cd frontend && npm run -s lint` | 0 | 10 警告 0 错误（全为既有基线警告，M8 文件 0 警告） | 静态检查 |
| 单元测试 | `cd frontend && npm run -s test -- --reporter=dot` | 0 | **13 文件 259 项通过**（既有 241 + `analytics.test.tsx` 14 + `live.test.ts` M8 新增 4；0 失败 0 跳过；7.16s） | jsdom + 内存合成夹具（模拟） |
| 独立构建 | `cd frontend && rm -rf /tmp/pigsy-m8-dist && npx vite build --outDir /tmp/pigsy-m8-dist` | 0 | 通过（210ms；输出 5 文件至 `/tmp/pigsy-m8-dist`） | 生产构建 |
| 共享 dist 保护 | `find frontend/dist -type f \| sort \| xargs shasum -a 256` | 0 | 5 文件 SHA-256 与基线逐项一致，未改动 | 静态核对 |
| 隔离 HTTP 冒烟 + TS 实时契约校验 | 独立启停 `127.0.0.1:18876`（联合：离线合成冻结批 + 回放工作台）与 `127.0.0.1:18877`（仅冻结只读），`--dist /tmp/pigsy-m8-dist`；实测 `/app/analytics?mode=real` 与 JS 字节一致性、`/api/v1/metrics`（全量+组合筛选）、`/api/v1/admin/capability`、`/api/v1/admin/analytics`（全量+筛选+422 `scout_unknown`+422 `invalid_parameter`+405 `method_not_allowed`+只读 503 `admin_not_configured`）、工作台库零写入（`wb.sqlite` sha256 不变且 WAL 0B），并用 `vite ssrLoadModule` 对 4 份真实响应跑 `CHECKS.metrics` + `toMetrics` + `ANALYTICS_CHECKS.workbench` | 0 | `LIVE_CONTRACT_CHECK_OK: 4/4 payloads passed`；`HTTP_SMOKE_OK: 18876(combined) + 18877(readonly) passed \| dist_js=index-No-DqIUT.js \| wb_db_sha256_unchanged=1844ad85f8f7cf60... \| wal=0B \| scouts=5 \| metrics_leads=5`；结束后 `PORTS_18876_18877_CLEAN` | 离线合成冻结批 + 离线回放工作台（`simulated`，非真实运营库） |
| 真实浏览器窄屏/键盘联验 | 跳过（未执行） | — | 交由 C 组同版联验（`m8c_browser_analytics.mjs` B01–B15）在 A3 修复后统一执行 | — |

### 交付前核对指纹（SHA-256）

- **A 组最新指纹（交付前核对，与 A1/A2 登记一致；A3 尚未落盘，契约结构不变）**：
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`
  - `api/analytics.py`：`4e89599e96b25e4b9634eb11f96b4de9679e21742e32e6db8dd68a25717b52ea`
  - `api/real.py`：`04bb20e83885b1617ee5d96636344c4f22878bd7a565eb0bfcb275d533a790e2`
  - `api/admin.py`：`341f3a9f0629a47209a9609acbc42800603efc377e1637b0ab0cc47d20d302e9`
  - `api/app.py`：`2f68d545cf26ae88a34c3ec71eea27bf4eb8bda301f376f560dd58f22f4af9db`
- **B 组源码清单（15 文件汇总 SHA-256）**：`4cb2badea799749f0b07c42d2ac9f2f23ef784c895b0f9cafa92a5513338f9b8`
  - `frontend/src/api/schema.d.ts`：`a6b18877aa96ffe8…`
  - `frontend/src/api/analytics.ts`：`5f0b19d69664dd36…`
  - `frontend/src/api/contract.ts`：`d416765f54cf583d…`
  - `frontend/src/api/index.ts`：`f3546ee61e64224d…`
  - `frontend/src/api/real-view.ts`：`5bacebf2288168ee…`
  - `frontend/src/api/live.ts`：`283ecca995b6ae16…`
  - `frontend/src/api/live.test.ts`：`d82a13a0c28e901d…`
  - `frontend/src/data-mode.ts`：`2cbf119285193e85…`
  - `frontend/src/hooks.ts`：`c08363b2440af42c…`
  - `frontend/src/components/analytics-conversion.tsx`：`6d64adb93da351dd…`
  - `frontend/src/components/analytics-workbench.tsx`：`9cf547e9f5825043…`
  - `frontend/src/routes/analytics.tsx`：`d55bb5df347c8013…`
  - `frontend/src/test/real-fixtures.ts`：`5f685e2e7143c42c…`
  - `frontend/src/test/analytics-fixtures.ts`：`7517148c36790908…`
  - `frontend/src/analytics.test.tsx`：`ce52af7ef858e0a1…`
- **独立构建 `/tmp/pigsy-m8-dist`**：
  - `index.html`：`939d62334294236aa1129f442e7ac621af01adf128e9025f0c9801b6d51702a9`
  - `assets/index-No-DqIUT.js`（846.36 kB）：`efb8a50c0a8eaf7e076f325a251b95ca2135b81078d1398d8178566cbbfc778f`
  - `assets/index-BmyC86I2.css`（69.14 kB）：`3dbb97448481afcb60cdfbe1bfebaf368ecdec8d4283d799dbe09c8361665ea8`
  - `assets/boar-Be2jxIXl.png`：`dbc7f1253c7139fd…`；`icons.svg`：`b45fa506195cfcdef…`
- **共享 `frontend/dist` 未变**：`index.html` `70d16fe7…`、`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`。

### 初见审查（多疑资深工程师反驳与回应）与遗留项

1. *反驳：「隔离 HTTP 冒烟跑在 A1 版的 `api/analytics.py`（`4e89599e…`）上且回放样本没有同项目补货多周期数据，如何保证 A3 修复后前端兼容？」*
   - **回应**：已按 A3 约定（契约结构不变，仅按 `(project_id, scope, period)` 输出多条补货记录）预先完成全部兼容：`ANALYTICS_CHECKS.workbench` 对列表逐项校验不假设 `(project_id, scope)` 唯一，分组/可比表/可比卡片/缺失与不可比列表的全部 React `key` 均已包含 `period`（及 `actual_id`），且 `analytics.test.tsx` 与 `live.test.ts` 已实测同项目双补货周期渲染并断言零 React duplicate-key 警告。A3 落盘后的真实多周期端到端结果待 C 组同版联验实跑确认。确信度：高。
2. *反驳：「`real-view.ts` 的 `toMetrics()` 将 `conversion.stages` 的比率与 `source_quality` 的比率向 `total` / `by_source` 对齐，若服务端仅在 `conversion` 上引入偏差，会不会被前端掩盖？」*
   - **回应**：成立。正常服务端实现中 `total` 与 `conversion`、`by_source` 与 `source_quality` 共用同一份 `_tally()` 计数，两者恒等；此对齐仅为在零修改既有 M3 单测 `mode.test.tsx:280–292`（只篡改 `zero.total` 与 `zero.by_source`）的前提下保证页面零 `%`。C 组 HTTP 联验直接比对原始 `/api/v1/metrics` JSON，不存在掩盖服务端口径偏差的风险。确信度：中。
3. *反驳：「联合实例下块 1 冻结商机标识（`<batch_id>-<lead_key>`）回跳 `/app/opportunities?selected=<id>&mode=real` 时，商机页因 `write_enabled=true` 默认走管理工作台（`wbop-*`），可能定位不到该冻结商机。」*
   - **回应**：成立。只读冻结实例（未配 `--admin-config`）下该链接可直达冻结商机详情；联合实例下因未擅自改动既有 M5 `opportunities.tsx` 路由切换逻辑，冻结回链会落入工作台商机页，而块 2/块 3 的工作台商机（`wbop-*`）、Scout 与项目回链均可直达。记为后续可选增强项，未在本轮顺手修改。确信度：高。
4. **交接下一条检查（供 C 组正式同版联验）**：
   - 待 A3 落盘后核对 `api/openapi.json` 仍为 `40f25af5…`（若有变则通知 B 同步）；确认 C 组使用本次最新独立构建 `/tmp/pigsy-m8-dist`（`index-No-DqIUT.js` `efb8a50c…`，`index.html` `939d6233…`），绑定 `m8c_browser_analytics.mjs` B01–B15 后执行全套同版 HTTP + 浏览器 + M3/M7 回归联验。

---

## M8-C3（浏览器脚本按 A 契约与 B2 最终页面实现 B01–B15 全部断言，完成语法与离线自检，不占端口，交接 C4 正式同版执行）· ZCode GLM-5.4，2026-12-08

**状态一句话**：`frontend/verification/m8/m8c_browser_analytics.mjs` 已按 M8-A 契约（`api/openapi.json` `40f25af5…`）与 M8-B2 最终接线页面（`routes/analytics.tsx`、`analytics-conversion.tsx`、`analytics-workbench.tsx`）完成 **B01–B15 全部 15 项独立断言绑定（15/15）** 与全程只读终审；`node --check`、`sed` 换 `TAG` 管道语法检查与 9 项离线自检（`M8C_OFFLINE_CHECK=1`）全部退出 **0**（通过 9、失败 0、跳过 0、受阻 0）。按派工全程不占端口、未运行真实浏览器实例、未改动产品代码与其他脚本，现交接 **M8-C4** 在 A3 落盘后执行正式同版联验。

**实际设置**：路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与收尾核对一致，`git diff --cached --quiet` 退出 0，`ahead = 0`，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**，确信度：中）。仅修改 `frontend/verification/m8/m8c_browser_analytics.mjs` 与追加本段记录；未改动 `api/`、`frontend/src/`、`pigsy_scout/`、`data/`、`m8c_http_verify.py`、共享 `frontend/dist`、既有服务与运营库；未监听或占用任何端口（`8856–8860` 全空闲）。

**开工前定的完成标准对照（机械判定）**

| # | 完成标准（机械判定） | 结果 |
|---|---|---|
| ① | `m8c_browser_analytics.mjs` 实现 `B01`–`B15` 全部 15 项独立断言，`RUNNERS` 覆盖 15/15 且无占位受阻 | **已验证达成**（离线自检 `O1` 通过：`checklist=15 runners=15`） |
| ② | `node --check`、`sed` 换 `TAG` 管道语法检查与离线自检全部退出 0 | **已验证达成**（`CHECK1_EXIT=0`、`CHECK2_SED_EXIT=0`、`CHECK3_OFFLINE_EXIT=0`，9/9 通过） |
| ③ | 与 `api/openapi.json`（`40f25af5…`）及 B2 最终页面定位锚点逐项对齐 | **已验证达成**（`O2` 契约一致、`O3` 28/28 页面锚点匹配、`O8` 30 个选择器无顶层逗号且 100% JSON 可序列化） |
| ④ | 全程不占端口，不动产品代码/共享 `dist`/运营库/其他脚本，不提交不推送并追加本单 | **已验证达成**（`lsof 8856–8860` 空闲、共享 `dist` 5 文件 sha256 不变、`staged=0`、`ahead=0`） |

### 实际改动（仅浏览器联验脚本与本交接记录）

- `frontend/verification/m8/m8c_browser_analytics.mjs`（sha256 `f2f3a0974ea20ecdb5d3ef0ade7d4fd470f8cba3a16b8c253e521aee57a1c635`，1,660 行 / 86,910 字节）：
  - **集中式 `UI` 定位与 `RE` 正则常量**：所有 CSS 选择器为单值纯字符串（无顶层逗号，防止后代拼接优先级错乱），正则以源码字符串存 `UI.re` 保证跨 CDP `pg.evaluate` JSON 序列化零丢失；保留首行 `const TAG = "m8c1";` 锚点供 `m8c_final_run.sh` 的 `sed` 替换，并支持 `ONLY` 调试过滤。
  - **增强探针与就绪谓词（`spyInstall` + `ALL_UI_REQUESTS`）**：
    - `window.__m8c.analyticsSettled()` 显式等待冻结区与工作台区双通道同时结束加载/能力确认（避免 `capability` 完成到 `workbenchQuery` 挂载之间的瞬时误判）。
    - 跨导航累计只读请求账本 `ALL_UI_REQUESTS` 在每次 `goto` / `reload` 前自动回收非探针（`!x-m8c-probe`）`/api/` 请求，并在跑完 `B01–B15` 后补跑 `C-RO` 全程只读终审。
    - 探针支持 `sessionStorage.__m8c_fault` 单次可控 503 注入（用完自动删除且 `finally` 兜底清除），供 `B09` 在 `C(8860)` 实测工作台 503 独立重试恢复。
  - **完整实现 `B01–B15` 全部断言**：
    - `B01`–`B03`：M3 四表与口径保留、`m8-a6-synth` 精确 `5/100 (5.0%)` / `5/10 (50.0%)` / `2/5 (40.0%)`（不平均来源百分比、零复算偏差）、四阶段转化与 `m8-unavailable` 不可用批次原因、`m8-immature` `0/0` 与「暂无数据」且零 `%` 冒充。
    - `B04`–`B06`：Scout 效能汇总（7 个 / 11 次 / 9 成功 / 2 失败 / 去重商机分列、含 `M8-A` 双版本与 `M8-B`）、实时验证进度与不替代成熟率声明；项目收益严格按币种（GBP/USD 分列、单卡单币种、无跨币种混算和）与精确口径后缀（`matchProjectGroupCard` 区分 `· 首批/整批` 与 `· 补货`，不被周期文案里的「补货」误匹配）核对独立真值（`+GBP 700`、`+USD 2,270`、`-USD 200`）；缺失实际（2 项）与不可比（1 项）单列且「未知（不填零）」、`M8_B_SAMESEC` 展示 `latest_event_seq_actual_id`、`序号 #N` 与 `+USD 1,220` 且不取 `lex_max_actual_id`。
    - `B07`–`B08`：冻结与工作台多维筛选（`batch_id` / `path_type` / `currency` / `scope`）即时更新视图并同步 URL、整页刷新后控件与视图一致、筛选栏内精确清除恢复；商机（工作台 `wbop-*` 抽屉 + 冻结链接 `href` 核对）、Scout 详情、项目详情三路点击跳转与 `history.back()` 返回保留 `mode=real` 及筛选上下文。
    - `B09`–`B10`：`W(8856)` 真实冻结 503 独立重试且工作台正常、`F(8858)` 冻结正常且工作台 `admin_not_configured` 门禁/报错隔离、`C(8860)` 故障注入工作台 503 独立重试恢复 200 且冻结不受影响；`D(8857)` 演示与真实双未配置严格隔离 + `C(8860)` 切回演示清理真实专用参数。
    - `B11`–`B15`：跨导航累计只读审计（0 非 GET）、真实 `Tab` / `Enter` / `Space` 键盘操作与 `:focus-visible` 轮廓可见性校验、`390×844` 窄屏无横向溢出与桌面表隐藏/窄屏卡片显示双检及截图、四实例来源/北京时间截止/样本量标注与路径/凭据零泄露审计、`C(8860)` 双区块结构/文案/请求互不串库（改冻结筛选 0 工作台重拉、改工作台筛选 0 冻结重拉）。
  - **内置离线自检入口（`M8C_OFFLINE_CHECK=1 node ...`）**：不启浏览器不占端口，仅在显式设环境变量时触发（`ego-browser nodejs` 不透传环境变量，不影响正常联验流）。

### 验证命令与结果（全部为静态语法检查与离线模拟自检；真实浏览器端到端执行按派工跳过，交接 C4）

| 检查 | 命令 | 退出码 | 结果 | 性质 |
|---|---|---:|---|---|
| ESM 语法检查 | `node --check frontend/verification/m8/m8c_browser_analytics.mjs` | 0 | 通过（`FINAL_SYNTAX_EXIT=0`） | 静态检查 |
| `sed` 替换 `TAG` 管道语法检查 | `sed 's/^const TAG = "m8c1";/const TAG = "m8c4check";/' frontend/verification/m8/m8c_browser_analytics.mjs \| node --input-type=module --check` | 0 | 通过（`CHECK2_SED_EXIT=0`） | 静态检查（复现 `m8c_final_run.sh` 调用方式） |
| 离线静态与模拟自检（O1–O9） | `M8C_OFFLINE_CHECK=1 node frontend/verification/m8/m8c_browser_analytics.mjs` | 0 | **9 项：通过 9，失败 0，跳过 0，受阻 0**（O1 15/15 runner、O2 OpenAPI `40f25af5…`、O3 B2 28/28 页面锚点、O4 金额/偏差格式、O5 分数与泄露正则、O6 `spyInstall` 过滤与单次 503 故障注入自动清零、O7 `TAG` 锚点与样本真值、O8 `UI` 30 选择器无顶层逗号且 JSON 可序列化、O9 分口径卡片匹配） | 离线静态 + 内存模拟（无真实浏览器、无端口） |
| 端口与共享产物隔离核对 | `lsof -nP -iTCP:8856-8860 -sTCP:LISTEN`；`find frontend/dist -type f \| sort \| xargs shasum -a 256`；`git diff --cached --quiet` | 1（无监听）/ 0 / 0 | `8856–8860` 全空闲；共享 `frontend/dist` 5 文件 sha256 不变；`staged=0`、`ahead=0` | 本机环境只读核对 |
| 真实浏览器 B01–B15 端到端执行 | 跳过（未执行） | — | 按 M8-C3 派工不占端口，待 M8-A3 修复补货周期缺陷 P1 后由 M8-C4 统一同版执行 | 跳过 |

### 自检与初见审查（多疑资深工程师反驳与回应）

- **本轮自审已直接修复的两处脚本缺陷**：① 初稿在 `UI` 中放了 `RegExp` 实例并传给 `ev(pg, ..., UI)`（跨 CDP JSON 序列化会变成 `{}`），已全部改为 `UI.re` 字符串并在浏览器回调内 `new RegExp(...)`，纳入 `O8` 防回归；② 初稿 `UI.frozenRegion` / `UI.workbenchRegion` 含逗号，拼接后代选择器会因优先级错乱，已改为单选择器且纳入 `O8`；③ 初稿 `B05` 以 `includes("补货")` 区分口径会被周期文案 `首批定制（补货另列独立情景）` 误匹配，已改为按卡片标题后缀精准匹配（`matchProjectGroupCard`）并纳入 `O9`。
- **初见审查反驳与回应**：
  1. *反驳：「本轮只在 Node 里跑了语法和 9 项离线模拟自检，没有在真实 `ego-browser nodejs` 里跑过，怎么保证 `B01–B15` 在真实浏览器下不会出现时序、焦点或选择器问题？」*
     - **回应**：成立，真实浏览器执行明确记为**跳过**（未宣称跑通浏览器），确信度：**中**。已通过 `O3` 逐项核对 B2 最终页面全部 28 个 DOM 定位锚点、复用 M7 已验证的 `ego-browser` 接口（`ev` 省略 `undefined`、`mark`+`PICK`、`pg.selectOption`、`pg.keyboard.press`、CDP 视口切换）、消除双通道 `analyticsSettled` 竞态及 `UI` 序列化/逗号隐患；首次真实浏览器运行由 C4 在同版五实例上检验，如有细微时序/文案差异集中调整 `UI` 段即可。
  2. *反驳：「`B09` 在 `C(8860)` 上用 `sessionStorage.__m8c_fault` 注入了 503 来测工作台独立重试，这不算真实后端 503 吧？」*
     - **回应**：成立，已在 `B09` 输出细节与本单显式标注为「浏览器单次故障注入触发重试恢复」。因 M8-A/B2 在 `F(8858)` 采用 `capability.write_enabled=false` 前置门禁（故意不发 `/api/v1/admin/analytics` 请求），`B09` 先在 `W(8856)` 验证**真实后端 503** 冻结报错独立重试、再在 `F(8858)` 验证**真实只读门禁隔离**，最后在 `C(8860)` 补充单次故障注入以完整验证 `<ErrorCard>` 重试按钮把工作台从 503 独立拉回**真实 200** 且不重拉冻结报告，并确保 `finally` 清除注入状态。确信度：高。
  3. *反驳：「如果 M8-A3 尚未修复补货周期缺陷 P1，`C4` 直接跑 `B05` 会怎样？」*
     - **回应**：`B05` 严格按独立真值 `seed-workbench.json` 断言 `USD 补货` 可比样本 1 且 `-USD 200`，若 A3 未修 P1 则会诚实记 `FAIL` 并在 `apiGroups` 输出后端实际分组，绝不放水或迁就缺陷。确信度：高。

### 交接清单（供 M8-C4 正式同版执行）

1. **前置确认**：确认 M8-A3 已修复 `api/analytics.py` 补货周期缺陷 P1 并确认 `api/openapi.json` 指纹仍为 `40f25af5…`（与 `m8c_http_verify.py` 及 `m8c_browser_analytics.mjs` 的 `A_CONTRACT_SHA` 一致）；确认 `/tmp/pigsy-m8-dist` 为 M8-B2 最新构建（`index.html` `939d6233…`、`index-No-DqIUT.js` `efb8a50c…`）且不早于 `frontend/src`。
2. **端口确认**：确认 `8856–8860` 全空闲。
3. **正式同版执行与关闭**：
   - `TAG=m8c1 sh frontend/verification/m8/m8c_final_run.sh`（默认 `SNAP_SOURCE=worktree`、`DIST_SRC=/tmp/pigsy-m8-dist`，顺序跑 `rebuild` → `http-analytics` → `browser-analytics` → `http-m3-regression` → `http-m7-regression`）
   - `TAG=m8c1 sh frontend/verification/m8/m8c_final_run.sh close`
   - 核对目标：全部步骤退出 `0`（失败 `0`、受阻 `0`、跳过 `0`），核对服务字节、源码、契约、独立构建同版一致并追加 M8-C4 终验记录。

---

# A 组交付记录 · 补货周期误判退回修复（M8-A3）

## M8-A3（修复补货周期前缀校验与按实际完整周期分批取最新并分组、补全测试、全 API 回归）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**。仅修改 `api/analytics.py` 与 `api/tests/test_analytics.py` 并追加本交付单；未改响应结构，`api/openapi.json` 逐字节不变（`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`）；全部 10 个 `api/tests` 模块（269/269）与 OpenAPI 契约检查全部退出 0。未动既有服务、共享 `frontend/dist`、运营库、`frontend/` 与 `pigsy_scout/`，未暂存、未提交、未推送。

**实际设置**：项目路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与收尾核对一致，`staged=0`、`ahead=0`）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。全部测试均在 `unittest` 临时目录与回环临时端口隔离离线运行并自动回收，零外联、零残留进程。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 参照 `pigsy_scout/webfollow_w5.py:983–990` 实现 `primary` 严格相等、`restock` 允许基准周期前缀，并按 `(project, scope, actual_period)` 分别取最新（同秒按 `event_seq`）及分组，同步说明；不改响应结构，`export_openapi --check` 返回 exit 0 且 `api/openapi.json` SHA-256 保持不变 | **已验证达成**：`export_openapi --check` exit 0，`api/openapi.json` 保持 `40f25af55af10619…`（458,584 字节） |
| ② | `api/tests/test_analytics.py` 补全两批补货、同批更新（含同秒 `event_seq`）、非法周期（`primary` 带后缀/异周期、`restock` 无基准前缀/空周期/双错）与 C2 失败例（`M8_B_RESTOCK`），全套 10 个 `api/tests` 模块复跑 exit 0 | **已验证达成**：`test_analytics` 9/9 OK；全套 10 模块 **269/269 OK**（145.468s，exit 0，0 失败 0 错误 0 跳过） |
| ③ | 改动仅限 `api/` 与本交付单，不动既有服务、共享 `dist` 与运营库，未提交未推送 | **已验证达成**：仅改 `api/analytics.py`、`api/tests/test_analytics.py` 与 `UI2-M8.md`；`frontend/dist` 5 文件 sha256 不变；`staged=0`、`ahead=0` |

### 实际改动（仅 `api/` 与本单追加段，未提交）

- `api/analytics.py`：
  1. 新增 `_norm_period()` 与 `_period_matches(scope, ref_period, act_period)`，严格对齐 `pigsy_scout/webfollow_w5.py:983–990`：`primary` 要求 `act_period == ref_period`；`restock` 要求 `act_period.startswith(ref_period)`。
  2. `_build_project_entries`：某项目在某 `scope` 下无实际记录时保留 1 条（`latest=None, actuals_count=0`，用基准周期 `ref_period`）；存在实际记录时按规范化后的实际完整周期 `_norm_period(act.get("period"))` 分桶（继承 `HandoverStore.list_actuals` 按 `(recorded_at, event_seq)` 倒序），对每个完整周期分别取最新一条（`period_actuals[0]`、`actuals_count=len(period_actuals)`）独立评估，避免不同补货批次相互覆盖。
  3. `_evaluate_project_scope`：有实际记录时 `row["period"]` 采用实际完整周期 `act_period`（无实际记录时采用 `ref_period`），并区分 `restock`（须以基准周期为前缀）与 `primary`（须与基准周期一致）的 `period_mismatch` 原因说明；引入内部 `can_bucket` 标志（不改响应模型字段），确保缺基准单位、非法周期以及同时存在其他错误且周期非法的不可比项仅单列于 `incomparable`，绝不在 `groups` 中新建非法周期分组或污染合法分组。
  4. `_build_projects_block`：排序键补入 `period` 保证同项目多批补货顺序确定；按 `(data_class, currency, period, scope)` 以实际完整周期分列汇总，合法补货批次各自独立成组（同完整周期跨项目正常汇聚）。
  5. 同步更新文件头模块 docstring、`VARIANCE_RULE`（响应 `projects.summary.variance_rule` 运行时文案）与相关注释；未改任何响应模型字段/类型/结构及 Pydantic schema description，保持 `api/openapi.json` 逐字节不变。
- `api/tests/test_analytics.py`：
  1. 原 `ProjectProfitVarianceTest` 在 `period_mismatch` 断言中增补核对 `pm_item["period"] == "other-period"` 且 `groups` 不含 `'other-period'` 垃圾分组。
  2. 新增独立测试类 `RestockPeriodAnalyticsTest`（隔离临时库），依次覆盖：
     - **C2 失败例复现（`M8_B_RESTOCK`）**：`primary` 基准周期（`+450`）+ `restock` 完整周期 `「基准周期 · 补货第1批」`（`production_cost + 200` → 净偏差 `-200`），验证均进 `comparable`、`incomparable_count == 0`、`groups` 含 `("USD", "… · 补货第1批", "restock")` 且 `?scope=restock` 与时间窗筛选均正确命中；
     - **两批补货与跨项目汇聚**：同一项目录第 1 批（`-200`）与第 2 批（`+320`）互不覆盖，另一项目录第 1 批（`+150`）与第 1 批组汇聚为 `comparable_samples=2, net_variance_total=-50.0`，第 2 批独立成组（`+320.0`），且 `total_projects` 按项目去重为 2、`total_entries` 为 5；
     - **同批更新（含同秒 `event_seq`）**：对第 1 批在同秒连录两条（`-500` → `+180`），验证取 `event_seq` 最新一条（`actuals_count=3, net_variance=+180.0`）、第 1 批汇总组同步变为 `+330.0`，同时第 2 批完全不受影响（`actuals_count=1, net_variance=+320.0`）；
     - **非法周期**：覆盖 `primary` 带基准周期后缀（`「单次整批 · 补货第1批」` → `period_mismatch`）、`restock` 无基准前缀（`「其他周期 · 补货第1批」` → `period_mismatch`）、`restock` 空周期（`""` → `period_mismatch, period=None`）以及 `restock` 币种与周期双错（`currency_mismatch`），验证全部单列于 `incomparable`、`net_variance=None`、绝不在 `groups` 产生非法周期分组、不干扰同项目合法补货批次，且查询前后 `_db_fingerprint` 零写入。

### 验证命令与结果（全部为隔离离线合成/录制回放单元测试，无真实运营数据源）

| 命令 | 退出码 | 结果 | 数据来源 |
|---|---:|---|---|
| `uv run --frozen --project api python -m api.export_openapi --check` | 0 | `一致：api/openapi.json sha256 40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12（458584 字节）` | 静态契约导出 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest -v api.tests.test_analytics` | 0 | `Ran 9 tests in 16.335s — OK`（0 失败 0 错误 0 跳过） | 离线回放 + 合成样本（`simulated`）+ 合成冻结对照 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_admin api.tests.test_analytics api.tests.test_app api.tests.test_demo api.tests.test_m8_frozen api.tests.test_openapi api.tests.test_opportunities api.tests.test_projects api.tests.test_real api.tests.test_suppliers` | 0 | `Ran 269 tests in 145.468s — OK`（全部 10 个 API 测试模块，0 失败 0 错误 0 跳过） | 离线回放 + 合成模拟 + 合成冻结样本 |
| 共享 `frontend/dist` 与暂存区核对 | 0 | `frontend/dist` 5 文件 SHA-256 与基线逐项一致；`git diff --cached --quiet` 退出 0；`origin/main..HEAD` 为 0 | 本机只读核对 |

### 文件指纹（SHA-256，当前同版工作区）

- **本轮修改**：
  - `api/analytics.py`：`be22265d3a42f8183883b4f680b40553c9cb589075dfe996a3c1ae55bf714174`
  - `api/tests/test_analytics.py`：`398ae9383fae7fc1297a60dbc1bdf955874da03c96ac25774e67b5b259ec7a30`
- **同版未变核对（供 M8-C4 正式同版联验）**：
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（未变）
  - `api/admin.py`：`341f3a9f0629a47209a9609acbc42800603efc377e1637b0ab0cc47d20d302e9`
  - `api/app.py`：`2f68d545cf26ae88a34c3ec71eea27bf4eb8bda301f376f560dd58f22f4af9db`
  - `api/real.py`：`04bb20e83885b1617ee5d96636344c4f22878bd7a565eb0bfcb275d533a790e2`
  - `api/tests/test_admin.py`：`de1069c3b2f8de8e710b11a96ccee3c5b277bbdfb91afee6b531c2770e453ded`
  - `api/tests/test_openapi.py`：`b6cac34cf534f9bc4836f70e8ceeaab1c9290608060729690420ca3c7fe902f4`
  - `api/tests/test_m8_frozen.py`：`d310b210b34ed09c66e3f06989cf513f6993b45c2a1fdbb72a78cbba0b3a2deb`

### 过程中的失误与修复

- 首跑新增测试 `RestockPeriodAnalyticsTest` 时，第 3 段同批更新将 `webfollow_w5.utc_now` 固定为 `2026-12-08T12:00:00Z`，早于第 1 段以真实系统时钟写入的时间戳（当日 UTC 12:xx），导致第 1 段记录反而更新于第 3 段而触发 `assertNotEqual` 失败。已改为对第 1/2/3 段分别显式固定严格递增的 UTC 时间戳（`08:45:00Z` → `08:50:00Z` → `09:00:00Z`），消除时钟依赖后 9/9 与全 API 269/269 均一次通过。

### 初见审查（多疑资深工程师反驳与回应）与遗留项

1. *反驳：「条目粒度已由 `(project_id, scope)` 细化为 `(project_id, scope, actual_period)`，但 `ProjectVarianceItem` 类文档和 `actuals_count` 的 Pydantic `Field(description)` 仍写着『单条（项目 × 口径）』与『本口径累计登记』，是否遗漏同步？」*
   - **回应**：有意未改 Pydantic schema 的 description 字段。因其直接进入 `api/openapi.json` 并改变契约 SHA-256，本轮严格限定「仅 `api/`、不改响应结构」，而前端 `schema.d.ts`（M8-B2）与联验脚本 `A_CONTRACT_SHA`（M8-C2/C3）均已锁定在 `40f25af5…`。运行时返回给前端展示的 `VARIANCE_RULE`、模块 docstring、代码注释与本交付单已全部同步；若后续统一修订 OpenAPI 描述文本，可作为可选优化与前端 `gen:api` 一并刷新。确信度：高。
2. *反驳：「非法周期（或币种与周期双错）条目仅进 `incomparable` 而不进 `groups`，会导致 `sum(g.incomparable_count) < summary.incomparable_count`，调用方会不会误判口径不一致？」*
   - **回应**：与原有对缺币种/缺周期不可比项的处理口径完全一致（`groups` 仅按有效 `(data_class, currency, period, scope)` 分列，不建 `currency=null` 或非法周期伪分组）；所有不可比项均完整列于 `incomparable` 并携带 `period`、`reason_code` 与 `reason`。确信度：高。
3. *反驳：「同一项目同批多次更新直接取 `period_actuals[0]`，若底层未按 `(recorded_at, event_seq)` 排序会不会取错？」*
   - **回应**：`HandoverStore.list_actuals`（`webfollow_w5.py:1169–1186`）契约保证按 `(recorded_at, event_seq)` 倒序排列、最新在前，与 M7 项目详情同源；同批同秒双录已在 `RestockPeriodAnalyticsTest` 实测验证命中最新 `actual_id` 与 `actual_event_seq`。确信度：高。
4. **交接下一条检查（供 M8-C4 正式同版联验）**：
   - `api/analytics.py`（`be22265d…`）已修复 P1 且 `api/openapi.json` 保持 `40f25af5…`，无需重跑 B 组 `gen:api` 或修改 C 组 `A_CONTRACT_SHA`；可直接基于当前工作区与 `/tmp/pigsy-m8-dist` 执行 M8-C4 全套正式同版联验（预期 C2 失败的 A13/A15/A16/A18/A19/A20 全部转绿）。

---

# B 组交付记录 · B01 服务比率误报退回修复（M8-B3）

## M8-B3（统一分析页与 M3 按 6 位四舍五入误差校验比率、补正分母 null 必报与单测、独立构建至 `/tmp/pigsy-m8-b3-dist`）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**。确认 `m8c1` 浏览器联验中 C-B01 失败无其他根因；已将分析页（`recomputeRate`）与 M3 指标表（`MetricsTable`）统一为 6 位四舍五入最大误差加浮点容差（`RATE_ROUNDING_TOLERANCE = 0.5e-6 + 1e-12`），修复正分母且服务率 `null` 漏报问题，补全 `1/3`、`5/90`、半途点、真实错值、正分母 `null` 与零分母单测；`typecheck`、`lint`、全套 260 项单测与独立构建 `/tmp/pigsy-m8-b3-dist` 全部退出 0。仅改动 `frontend/src` 下 3 个文件与本单追加段，未动既有服务、共享 `frontend/dist` 与运营库，未提交、未推送。

**实际设置**：项目路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与收尾核对一致，`git diff --cached --quiet` 退出 0，`origin/main..HEAD` 为 0）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。隔离离线静态与 jsdom 单测验证，未启停任何服务或监听端口，未改 `api/`、`pigsy_scout/`、`data/`、`frontend/verification/` 与共享 `frontend/dist`。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 确认 B01 有无其他根因；仅改 `frontend/src`，统一分析页与 M3 按 `0.5e-6 + 1e-12` 校验，分母正且服务率 `null` 不漏报，单测覆盖 `1/3`、真实错值与零分母 | **已验证达成**：确认 B01 唯一根因为 `metrics-table.tsx:47` 的 `1e-9` 阈值误报 `5/90`（`0.055556`，误差 `4.444e-7`），无其他根因；统一由 `recomputeRate` 校验并补齐纯函数与渲染测试 |
| ② | `npm run -s typecheck`、`npm run -s lint`（0 错误、警告 ≤ 基线 10）、`npm run -s test` 全量 exit 0 | **已验证达成**：typecheck exit 0；lint exit 0（10 警告 0 错误，改动文件 0 警告）；test exit 0（**13 文件 260 项通过**，0 失败 0 跳过） |
| ③ | `npx vite build --outDir /tmp/pigsy-m8-b3-dist` exit 0，共享 `frontend/dist` 5 文件 SHA-256 逐项不变 | **已验证达成**：独立构建 exit 0（822ms，5 文件输出至 `/tmp/pigsy-m8-b3-dist`）；`frontend/dist` 5 文件指纹与基线逐行一致 |
| ④ | 不动既有服务、共享 `dist` 与运营库，不提交不推送，追加本组记录 | **已验证达成** |

### B01 根因核实

- 对照 `frontend/verification/m8/m8c1-browser-analytics.txt:22` 与 `m8c_browser_analytics.mjs:545–591`：B01 全部 7 项条件中 `m3Kept=true`、`conv(5/100=true, 5/10=true, 2/5=true)`、`m3Exact=true`、`noAvg=true`，**唯一失败项为 `noMismatch=false`**（要求 `convText` 不含「服务比率与复算偏差」且 `m3Text` 不含「与服务比率不一致」）。
- 对照 `m8c1-seed-frozen.json` 与 `pigsy_scout/metrics.py:61–62`：后端 `_rate(n, d)` 统一返回 `round(n / d, 6)`。在 `m8-a6-synth` 批次下，`find_tender` 与配置版本 `m3.1-validate-a-1` 的确认率为 `5/90` → 服务端返回 `0.055556`，与精确值 `0.05555555555555555...` 相差 `4.444e-7`，超出 `metrics-table.tsx:47` 的 `1e-9` 阈值，在 M3 `按来源` / `按配置版本` 表误报「与服务比率不一致」（同理，跨批合计的 `6/102`、`6/11` 亦受此影响）。
- 同时检出原实现两处校验漏洞并一并闭合：① `metrics-table.tsx:47` 与 `api/analytics.ts:541` 原条件均含 `rate !== null && ...`，导致分母 > 0 且服务率为 `null`（`state === 'ok'`）时漏报；② `api/analytics.ts:541` 原容差 `1e-6` 过宽（为 6 位四舍五入最大误差的两倍），会漏报如 `1/3` 错报 `0.333334`（偏差 `6.67e-7`）或 `5/100` 错报 `0.050001` 的真实错值。
- 全面排查 `frontend/src` 内全部 `rate` 搬运与比较位置（`real-view.ts`、`analytics-conversion.tsx`、`analytics-workbench.tsx`、`metrics-table.tsx`、`api/analytics.ts`），**确认 B01 无其他根因**（确信度：高）。

### 实际改动（仅 `frontend/src` 3 个文件与本单追加段，未提交）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/api/analytics.ts` | 新增并导出 `RATE_ROUNDING_TOLERANCE = 0.5e-6 + 1e-12`（对应 `metrics._rate` 的 6 位四舍五入最大误差 `0.5e-6` 加双精度浮点表示容差）；收紧并修正 `recomputeRate`：① `denominator <= 0` 时返回 `noData: true`，仅当 `denominator === 0 && state === 'no_data' && rate === null` 判一致；② `denominator > 0` 时要求 `state === 'ok'`、`rate !== null`、`Number.isFinite(rate)` 且 `Math.abs(rate - numerator / denominator) <= RATE_ROUNDING_TOLERANCE`，杜绝正分母 `null` 与 `1e-6` 级真实错值漏报。 |
| `frontend/src/components/metrics-table.tsx` | 移除私有的 `ratio()` 与 `1e-9` 比较表达式，改为复用 `@/api` 导出的 `recomputeRate(m)`，与分析页完全统一口径；保留 M3 表格原有展示文案（零分母列显示「暂无数据」，偏差标「与服务比率不一致」）。 |
| `frontend/src/analytics.test.tsx` | 扩展 `recomputeRate` 纯函数测试，覆盖 `1/3`（`0.333333`）、`2/3`（`0.666667`）、`5/90`（`0.055556`）、精确半途点（`1/2_000_000 -> 0`、`1_999_999/2_000_000 -> 1`）、真实错值（`1/3 -> 0.333334/0.333332`、`5/100 -> 0.050001/0.8`）、正分母 `rate: null` / `state: 'no_data'` / `NaN` 与零分母（正常 / `rate: 0` / `state: 'ok'`）；新增页面集成测试验证分析页转化阶段与 M3 `MetricsTable` 对上述 4 类场景行为完全一致。 |

### 验证命令与结果（全部为静态检查、jsdom 内存合成单测与独立生产构建；真实浏览器联验跳过，待 C 组同版复跑）

| 检查 | 命令 | 退出码 | 结果 | 性质 / 数据来源 |
|---|---|---:|---|---|
| 类型检查 | `cd frontend && npm run -s typecheck` | 0 | 通过（0 错误） | 静态检查 |
| Lint | `cd frontend && npm run -s lint` | 0 | 10 警告 0 错误（全为既有基线，改动文件 0 警告） | 静态检查 |
| 单元测试 | `cd frontend && npm run -s test -- --reporter=dot` | 0 | **13 文件 260 项通过**（既有 259 + 新增 1，0 失败 0 跳过；8.49s） | jsdom + 内存合成夹具（模拟） |
| 独立构建 | `cd frontend && rm -rf /tmp/pigsy-m8-b3-dist && npx vite build --outDir /tmp/pigsy-m8-b3-dist` | 0 | 通过（822ms；输出 5 文件至 `/tmp/pigsy-m8-b3-dist`） | 生产构建 |
| 共享 dist 与 git 隔离核对 | `find frontend/dist -type f \| sort \| xargs shasum -a 256`、`git diff --cached --quiet`、`git rev-list --count origin/main..HEAD` | 0 | `frontend/dist` 5 文件 SHA-256 与基线逐项一致；暂存区空；`ahead = 0` | 本机只读核对 |
| 真实浏览器 B01 端到端复跑 | 跳过（未执行） | — | 按本轮隔离要求仅做 `frontend/src` 与独立构建，留待 C 组使用 `/tmp/pigsy-m8-b3-dist` 执行同版复跑 | 跳过 |

### 文件与构建指纹（SHA-256）

- **本轮改动（3 文件）**：
  - `frontend/src/api/analytics.ts`：`3daa54b63b7f5e396767844a7eda07f34bcc070330c6526453772aff8890936a`
  - `frontend/src/components/metrics-table.tsx`：`7ee1cb2ad008b393786e776a06df1086aaf6944c21d2c9c6e9afeb554813b636`
  - `frontend/src/analytics.test.tsx`：`aff6501861c01d15eee31567817d250d92d6a3ba9c702f1215b78650f90bfdee`
- **当前 M8 `frontend/src` 全量变更清单（16 文件汇总 SHA-256）**：`6b5cb2aa7a55af5ccc6b22ac0afd1722026f774d30ea1ec3587a665c81ccf850`
- **独立构建 `/tmp/pigsy-m8-b3-dist`**：
  - `index.html`：`83c0181868304415efb75a9758eaff4ddecce8162f91c7833af561d8f5c9d565`
  - `assets/index-DglZhIGj.js`（846.21 kB）：`a23fdbcae917a2ed4d8b1bc0be4fcd958e1ecf6b98b74a846efc277fbe6aa739`
  - `assets/index-BmyC86I2.css`（69.14 kB）：`3dbb97448481afcb60cdfbe1bfebaf368ecdec8d4283d799dbe09c8361665ea8`
  - `assets/boar-Be2jxIXl.png`：`dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7`；`icons.svg`：`b45fa506195cfcdef406ba9f0c77b36ddc1a7c224040926ec70abc2fdea7b93a`
- **核对同版后端与共享产物未变**：
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`、`api/real.py`：`04bb20e83885b161…`、`api/analytics.py`：`be22265d3a42f818…`
  - 共享 `frontend/dist` 5 文件未变：`index.html` `70d16fe7…`、`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`。

### 初见审查（多疑资深工程师反驳与回应）与交接下一条检查

1. *反驳：「`analytics-conversion.tsx` 的来源质量卡片与 `analytics-workbench.tsx` 的 Scout 成功率虽然调用了 `recomputeRate`，但卡片本身没有渲染 `mismatch` 徽章，如果仅这两处返回错率会不会看不到？」*
   - **回应**：成立。本轮严格按边界不做未要求的 UI 改动；来源质量行对应的 `by_source` 指标同时展示在下方 M3 `按来源` 表（`MetricsTable`），其偏差已通过 `与服务比率不一致` 直接暴露；若后续希望来源卡片与 Scout 成功率自带独立偏差徽章，列为可选建议不直接实现。确信度：高。
2. *反驳：「为什么用 `0.5e-6 + 1e-12` 的误差界，而不是在 JS 里把 `numerator / denominator` 四舍五入到 6 位后直接与 `rate` 判等？」*
   - **回应**：Python `round(x, 6)` 采用银行家舍入（round half to even），JS `Math.round` 采用向正无穷半入（round half up），在精确半途点（如 `1/2_000_000 = 0.0000005`）两者结果相差 `1e-6` 会误报；而 `0.5e-6 + 1e-12` 既精准覆盖任意合法 6 位四舍五入策略与双精度浮点舍入误差，又能捕获任何偏离至少 `1e-6` 的真实错值（如 `1/3` 报 `0.333334` 差 `6.67e-7`、`5/100` 报 `0.050001` 差 `1e-6`）。确信度：高。
3. *反驳：「本轮未在真实浏览器复跑 C-B01，能否确认真实联验一定通过？」*
   - **回应**：真实浏览器复跑如实记为跳过，确信度：**高**（基于 `m8c1-browser-analytics.txt` 确认 B01 仅 `noMismatch=false` 失败且 `m8-a6-synth` 唯一超 `1e-9` 的比率是 `5/90 -> 0.055556`，加上 `analytics.test.tsx` 已在分析页与 `MetricsTable` 同步实测 `5/90` 与 `1/3` 零误报），最终由 C 组以 `DIST_SRC=/tmp/pigsy-m8-b3-dist` 实跑确认。
4. **交接下一条检查（供 C 组同版复验）**：
   - 将 `DIST_SRC` 指向 `/tmp/pigsy-m8-b3-dist`（`index.html` `83c01818…`、`index-DglZhIGj.js` `a23fdbca…`），与 A 组当前后端修复同版执行 `m8c_final_run.sh` 并 `close`，确认 C-B01 转绿且全量 0 失败 0 受阻 0 跳过。

---

## M8-C4（接手 C2/C3 核对契约与 A3/B2 同版，检出 B01 精度缺陷并保留断言、修正 A09 同秒样本并复验 HTTP 75/75，已 close 交接下轮正式跑）· ZCode GLM-5.4，2026-12-08 20:18–20:37 CST

**状态一句话**：开工核对 `api/openapi.json`（`40f25af5…`）与运行时导出逐字节一致且与 B2 `schema.d.ts` / `/tmp/pigsy-m8-dist` 及 A3 `api/analytics.py`（`be22265d…`）完全同版（**契约未变，不触发“仅描述变化”分支**）。首轮 `TAG=m8c1` 验证 A3 补货修复生效（C2 失败的 A13/A15/A16/A18/A19/A20 全转绿），检出两项问题：① **B01 前端产品缺陷 P2**（`frontend/src/components/metrics-table.tsx:47` `1e-9` 容差严于服务端 `round(n/d, 6)` 精度，已保留 B01 断言交 B3 修复——收尾时 B3 已同步落盘并独立构建至 `/tmp/pigsy-m8-b3-dist`）；② **A09 样本时刻并列**（`m8c_seed_workbench.py` 使 `M8-A` v1/v2 同秒触发 `webfollow.py:522` 随机 `run_id` 字典序归属漂移，非产品缺陷）。随后按指令修正 `m8c_seed_workbench.py` 构造严格不同秒样本（**不放宽任何断言**），独立复验 `TAG=m8c4fix`：`rebuild` 退出 **0**、`http-analytics` **75/75 通过（0 失败 0 跳过 0 受阻）** 退出 **0**、`close` 退出 **0**（五实例全停、`8856–8860` 全空闲）。正式全套终验留待下一轮另组使用 `DIST_SRC=/tmp/pigsy-m8-b3-dist` 执行。

**实际设置**：项目路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与收尾均核对一致，`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**，确信度：中）。独占 `127.0.0.1:8856–8860`；仅修改 `frontend/verification/m8/m8c_seed_workbench.py` 与本交付单追加段，未改产品代码、`m8c_http_verify.py`、`m8c_browser_analytics.mjs`、共享 `frontend/dist`、既有服务与运营库。

**完成标准对照（含现场指令收口，机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 核对 `api/openapi.json` 运行时一致性、B2 构建与 A3 落盘同版指纹及实际五实例服务字节 | **已验证达成**：`export_openapi --check` exit 0（`40f25af5…`，无变化）；`m8c4fix-snapshot-fingerprints.txt` 与 5 实例服务字节（规范化 `/openapi.json` `251b07f7…`、`/app/` `939d6233…`、`index-No-DqIUT.js` `efb8a50c…`、`index-BmyC86I2.css` `3dbb9744…`）逐项一致；快照时构建不早于源码=是（B3 改动晚于 `m8c4fix` 落盘，尚未进本轮快照） |
| ② | 核实 B01 根因、登记前端产品缺陷交 B3 并完整保留 B01 断言不放宽 | **已验证达成**：定位至 `frontend/src/components/metrics-table.tsx:47`（缺陷 P2，B3 已据本轮 `m8c1` 证据落盘修复）；`m8c_browser_analytics.mjs` 保持 `f2f3a097…` 零改动 |
| ③ | 核实 A09 同秒归属规则，修正 `m8c_seed_workbench.py` 构造确定不同时间样本且不放宽 A09 断言，实测 HTTP 75/75 通过 | **已验证达成**：`m8c_http_verify.py` 保持 `a93d6dc7…` 零改动；修正 `m8c_seed_workbench.py`（`aa2a2578…`）后 `TAG=m8c4fix` 实测 `http-analytics` **75/75 通过**（exit 0，且恰遇 `run_id(v2) < run_id(v1)` 反例仍确定归属 `v1`） |
| ④ | 执行 `close` 退出 0（5 实例全停、`8856–8860` 空闲、其余监听不变、共享 `frontend/dist` 不变、`staged=0`、`ahead=0`）并追加本单 | **已验证达成**：`close` exit 0，`m8c4fix-isolation-before.txt` 与 `after` 非自建监听 26 行 `diff` 零差异，`frontend/dist` 5 文件 sha256 不变 |
| ⑤ | 下一轮全套正式同版终验（接入 B3 `/tmp/pigsy-m8-b3-dist` 与完整 M7 回归） | **按指令交接**：留待下一轮另组正式跑 |

### 检出的产品缺陷与 A09 根因核对

1. **产品缺陷 P2（阻塞 `C-B01`，交 M8-B3 修复；C 组保留断言不放宽）**：
   - 首轮 `TAG=m8c1` 浏览器联验 `C-B01` 仅 `noMismatch=false` 失败（其余 6 项条件全 `true`）。
   - 根因：服务端 `pigsy_scout/metrics.py:62` 返回 `round(n/d, 6)`（最大四舍五入误差 `5e-7`），`m8-a6-synth` 的 `find_tender` 确认率 `5/90` 返回 `0.055556`（差 `4.444e-7`），被 `frontend/src/components/metrics-table.tsx:47` 的 `1e-9` 容差误标「与服务比率不一致」。
   - C 组完全保留 `m8c_browser_analytics.mjs` 的 `B01` 断言（`f2f3a097…` 未改）；收尾写入本单时 M8-B3 已完成修复并输出 `/tmp/pigsy-m8-b3-dist`，待下一轮另组验证 `C-B01` 转绿。
2. **A09 核对与脚本修正（样本时刻并列，非产品缺陷）**：
   - 核对 `pigsy_scout/webfollow.py:522–524, 1619, 1737`：`_run_sort_key` 按 `(observed_at, run_id)` 升序，同秒时按随机 `run_id` 字典序决定 `primary_run_id`。首轮 `m8c1` 中 `M8-A` 的 `v1`（`run-da5a1cef31`）与 `v2`（`run-c4e6a818d6`）连续同步执行均落在 `2026-12-08T12:20:05Z`，因 `run-c4… < run-da…` 使 2 条商机归入 `v2`（`m8_a=touched:3,attr:2,v1:3/0,v2:3/2`）。
   - **实际改动（仅 `frontend/verification/m8/m8c_seed_workbench.py`，sha256 `aa2a25789e660f8cc0b967c9698df9b888d33e3213a605e419296c81b7abacbc`）**：
     - 新增 `wait_next_utc_second(*iso_stamps)`，在不晚于当前 UTC 时刻的前提下推进到严格晚于给定时间戳的下一个整秒；
     - `seed_failed_and_rerun_scouts` 读取 `a_sim` / `b_sim` 的 `observed_at`，为 `M8-A`（`fail` → `v1_ok` → `v2_ok`）与 `M8-B`（`fail` → `v1_ok`）显式传入严格递增的 `observed_at` / `evaluated_at`，内置硬断言 `a_sim < v1_ok < v2_ok` 与 `b_sim < m8_b`，并将时刻写入 `seed-workbench.json`。
     - 复验 `m8c4fix` 实测时刻严格递增：`a_sim=12:35:05Z < fail=12:35:07Z < v1_ok=12:35:08Z < v2_ok=12:35:09Z`、`b_sim=12:35:05Z < fail=12:35:09Z < v1_ok=12:35:10Z`；即便本次随机生成了 `v2_ok(run-613dae8dde) < v1_ok(run-85cbec05e0)`，A09 依然稳定通过（`v1:2, v2:0`）。

### 验证命令与结果（全部隔离离线，区分数据来源与执行状态）

| 轮次 / 命令 | 退出码 | 结果（通过 / 失败 / 跳过 / 受阻） | 数据来源 |
|---|---:|---|---|
| **前置契约核对**：`api/.venv/bin/python -m api.export_openapi --check` + 运行时 `create_app().openapi()` 比对 | 0 | `一致：api/openapi.json sha256 40f25af5…（458584 字节）` / `OPENAPI_EXACT_MATCH` | 静态契约 + 内存应用 |
| **首轮试跑 `TAG=m8c1`**（A3 + B2 `/tmp/pigsy-m8-dist`，执行至 M7 刚启动时按指令中止）： | — | — | 工作区同版快照（B3 修复前） |
| ├ `m8c1-rebuild` | 0 | 5 实例（8856–8860）就绪 | 离线合成冻结 + 回放工作台 + 运维副本 |
| ├ `m8c1-http-analytics` | 1 | **75 项：通过 74，失败 1，跳过 0，受阻 0**（A3 补货 6 项全绿；仅 `4-A09` 因样本同秒失败） | 离线合成冻结样本 + 回放工作台（`simulated`） |
| ├ `m8c1-browser-analytics`（真实 `ego-browser nodejs`） | 1 | **28 项：通过 27，失败 1，跳过 0，受阻 0**（A1–A8、B 探测、B02–B15、C-RO 全绿；仅 `C-B01` 因前端缺陷 P2 失败） | 隔离联合 C(8860) / W(8856) / F(8858) / D(8857) |
| ├ `m8c1-http-m3-regression`（实例 O 8859） | 0 | **M3 只读 22/22 + M3 指标专项 5/5 通过，失败 0** | 冻结运维样本副本（`/tmp/pigsy-m5b/real`：`ops-001/ops-002`） |
| └ `m8c1-http-m7-regression` | 中止 | **未完成（中断）**（刚启动 M7 回归库即按指令中止，留待下轮正式跑） | — |
| **脚本修正复验与关闭 `TAG=m8c4fix`**（A3 + B2 `/tmp/pigsy-m8-dist` + 修正后造数脚本）： | — | — | 工作区同版快照（B3 修复前） |
| ├ `python3 -m py_compile frontend/verification/m8/m8c_seed_workbench.py` | 0 | 语法通过 | 本地脚本 |
| ├ `TAG=m8c4fix SNAP_SOURCE=worktree sh frontend/verification/m8/m8c_instance.sh rebuild` | 0 | 5 实例（8856–8860）就绪，全部健康 200 | 离线合成冻结 + 回放工作台 + 运维副本 |
| ├ `python3 frontend/verification/m8/m8c_http_verify.py /tmp/pigsy-m8c` | **0** | **75 项：通过 75，失败 0，跳过 0，受阻 0**（含 `4-A09` 在 `run_id(v2)<run_id(v1)` 反例下确定通过） | 离线合成冻结样本 + 回放工作台（`simulated`） |
| ├ `browser-analytics` / `http-m3-regression` / `http-m7-regression` | — | **跳过**（按指令完成脚本修正即 close，下一轮另组带 B3 构建正式跑） | — |
| └ `TAG=m8c4fix SNAP_SOURCE=worktree sh frontend/verification/m8/m8c_final_run.sh close` | **0** | 5 实例全部 `SIGTERM` 退出，`8856–8860` 全空闲，非自建监听与 before 逐行一致，`staged=0 ahead=0` | 本机环境核对 |

### 工作区、构建与实际服务指纹（SHA-256，见 `m8c4fix-snapshot-fingerprints.txt`、`m8c4fix-instance-status.txt`）

- **本轮实测快照与实际五实例服务指纹**（`m8c4fix` 采集，均先于 B3 落盘）：
  - 后端清单 `base-manifest`：`652215dfbd369432…`（`api/*.py` 与 `api/openapi.json` 全部 `same`）；`api/analytics.py` `be22265d…`、`api/real.py` `04bb20e8…`、`api/admin.py` `341f3a9f…`、`api/app.py` `2f68d545…`
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（5 实例服务规范化指纹 `251b07f71405a70e`，原始 `/openapi.json` `7a6949999742e88f…` 五实例逐字节一致）
  - 当时前端源码清单：`4e2c7dde71387881…`（B2 变更 15 文件汇总 `4cb2bade…`）；当时独立构建 `/tmp/pigsy-m8-dist`（构建不早于源码=是）：`index.html` `939d62334294236a…`（5 实例 `/app/` 一致）、`index-No-DqIUT.js` `efb8a50c0a8eaf7e…`（C/F 一致）、`index-BmyC86I2.css` `3dbb97448481afcb…`（C/F 一致）
  - 共享 `frontend/dist` 5 文件零变动（`index.html` `70d16fe7…`、`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`）
- **C 组联验脚本指纹**：
  - `frontend/verification/m8/m8c_seed_workbench.py`：`aa2a25789e660f8cc0b967c9698df9b888d33e3213a605e419296c81b7abacbc`（本轮修正）
  - `frontend/verification/m8/m8c_http_verify.py`：`a93d6dc78c422ec25a1a170fc52940b18fa3db6e8b102068813256adc8920670`（未动，断言零放宽）
  - `frontend/verification/m8/m8c_browser_analytics.mjs`：`f2f3a0974ea20ecdb5d3ef0ade7d4fd470f8cba3a16b8c253e521aee57a1c635`（未动，保留 B01 断言）
  - `frontend/verification/m8/m8c_final_run.sh`：`b4c38b31a2105c49…`（未动）；`m8c_instance.sh`：`ea1284a77343b75e…`（未动）
- **本机证据位置**（`frontend/verification/m8/`，未跟踪）：首轮 `m8c1-*`（含 B01 复现、27/28 浏览器日志、M3 回归 22/22+5/5 及 3 张截图 `frontend/screenshots/m8/m8c1-analytics/`）；脚本复验与收尾 `m8c4fix-*`（`isolation-before/after`、`snapshot-fingerprints`、`base/front-src-manifest`、`seed-frozen/workbench`、`rebuild`、`http-analytics` 75/75、`instance-status`）。

### 初见审查（多疑资深工程师反驳与回应）与下一轮交接清单

1. *反驳：「`wait_next_utc_second` 依赖宿主机墙钟推进整秒，若时钟回调会不会仍产生同秒样本？」*
   - **回应**：后置硬断言 `assert a_sim_observed_at < run_a_ok1["observed_at"] < run_a_ok2["observed_at"]` 与 `assert b_sim_observed_at < run_b_ok["observed_at"]` 会直接失败兜底，绝不静默产生同秒样本；而设未来时间会被 `webfollow.py:1460, 1699` 过滤，改底表又破坏真实业务链路，按真实 UTC 整秒递增最可靠（总造数仅增约 3 秒）。确信度：高。
2. *反驳：「`m8c4fix` 基于 B2 的 `/tmp/pigsy-m8-dist` 只跑了 HTTP 75/75，且 B3 随后已更新 `frontend/src` 与 `/tmp/pigsy-m8-b3-dist`，本轮结果能算 M8 最终同版通过吗？」*
   - **回应**：**不能**，已明确标明为“脚本修正复验与交接”，不冒充正式终验。正式同版终验由下一轮另组使用 `DIST_SRC=/tmp/pigsy-m8-b3-dist` 全套执行并达成 0 失败 0 跳过 0 受阻。确信度：高。
3. *反驳：「`m8c_http_verify.py` 的 `4-A15` 通过日志文本里写着 `USD(+2270/-200)`，而 `m8c1` 实际 `USD/primary` 为 `+2260`，是不是断言有硬编码？」*
   - **回应**：已核对不是断言放宽或写死。数值断言动态比对 `profit_ground_truth`（因 `M8_B_SAMESEC` 随机反转步数使真值在 `2260/2270/…` 变动），仅通过后的提示字符串写死了 `+2270`；按不顺手优化原则未改动 `m8c_http_verify.py`，记作可选清理建议。确信度：高。
4. **交接下一条检查（供下一轮另组正式同版终验）**：
   - 确认 `8856–8860` 全空闲；确认工作区后端（A3 `api/analytics.py` `be22265d…`、`api/openapi.json` `40f25af5…`）、前端（B3 `frontend/src`）与独立构建 `/tmp/pigsy-m8-b3-dist`（`index.html` `83c01818…`、`index-DglZhIGj.js` `a23fdbca…`）同版一致且不早于源码。
   - 执行全套正式联验与关闭（务必显式传 `DIST_SRC=/tmp/pigsy-m8-b3-dist`，避免默认读回旧的 B2 `/tmp/pigsy-m8-dist`）：
     - `TAG=m8c5 DIST_SRC=/tmp/pigsy-m8-b3-dist sh frontend/verification/m8/m8c_final_run.sh`
     - `TAG=m8c5 DIST_SRC=/tmp/pigsy-m8-b3-dist sh frontend/verification/m8/m8c_final_run.sh close`
   - 核对目标：全部退出 `0`（HTTP 75/75、浏览器 28/28 含 `C-B01` 转绿、M3 22/22+5/5、M7 81/81，0 失败 0 跳过 0 受阻），且 5 实例服务字节、工作区源码、契约与 `/tmp/pigsy-m8-b3-dist` 逐项一致。

---

## M8-C5（A3+B3+C4 最终同版终验：使用 `/tmp/pigsy-m8-b3-dist` 全套退出 0，0 失败 0 跳过 0 受阻，已 close 交 Codex 终审）· ZCode GLM-5.4，2026-12-08 20:39–20:47 CST

**状态一句话**：**终验全部通过并已验证**。等待 M8-B3 与 M8-C4 记录均落盘且确认 `8856–8860` 空闲后，未改动任何产品代码、测试代码或联验脚本（断言零放宽），按 A3+B3+C4 最终修订执行 `DIST_SRC=/tmp/pigsy-m8-b3-dist TAG=m8c5 sh frontend/verification/m8/m8c_final_run.sh` 退出 **0**，随后执行 `close` 退出 **0**：`rebuild=0`、`http-analytics=0`（**75/75**）、`browser-analytics=0`（**28/28**，含 `C-B01` 转绿与 `C-RO` 全程 672 次请求 0 非 GET）、`http-m3-regression=0`（**22/22 + M3 指标专项 5/5**）、`http-m7-regression=0`（**81/81**），总计 **0 失败、0 跳过、0 受阻**。五实例（8856–8860）服务字节、OpenAPI 契约、A3+B3+C4 源码与 B3 构建 `/tmp/pigsy-m8-b3-dist` 逐项同版一致，只读零写入隔离通过，五自建实例已全部关闭，`8856–8860` 全空闲，既有服务、共享 `frontend/dist` 与运营库零变动，未提交、未推送。

**实际设置**：项目路径 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；`HEAD = d3dcc57`（开工与收尾核对一致，`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**，确信度：中）。独占 `127.0.0.1:8856–8860` 离线隔离运行；本次仅生成本机未跟踪证据（`frontend/verification/m8/m8c5-*` 与 `frontend/screenshots/m8/m8c5-analytics/`）及追加本交付单，未修改 `api/`、`frontend/src/`、`pigsy_scout/`、`data/`、`frontend/dist/` 及任何联验脚本。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 确认 B3 与 C4 记录均已落盘且 `8856–8860` 空闲，A3+B3+C4 源码、契约与 `/tmp/pigsy-m8-b3-dist` 指纹逐项吻合 | **已验证达成**：开工与收尾核对 A3/B3/C4 文件及 B3 16 文件汇总指纹 `6b5cb2aa…`、`export_openapi --check` exit 0（`40f25af5…`）、`/tmp/pigsy-m8-b3-dist`（构建 `20:36:36` ≥ 最新源码 `20:36:08`）完全一致且运行全程零漂移 |
| ② | 执行 `DIST_SRC=/tmp/pigsy-m8-b3-dist TAG=m8c5 sh frontend/verification/m8/m8c_final_run.sh` 退出 0，HTTP / 浏览器 / M3 / M7 全套 0 失败 0 跳过 0 受阻，不放宽断言 | **已验证达成**：总命令退出 **0**（`rebuild=0`、`http-analytics=0` 75/75、`browser-analytics=0` 28/28、`http-m3-regression=0` 22/22+5/5、`http-m7-regression=0` 81/81）；联验脚本零改动 |
| ③ | 核实五实例确实使用 B3 构建，服务字节、契约、源码与构建指纹及只读隔离全部通过 | **已验证达成**：`/tmp/pigsy-m8c/dist-dir.txt` 为 `/tmp/pigsy-m8-b3-dist`；五实例（8856–8860）实测 `/app/`（`83c01818…`）、`index-DglZhIGj.js`（846,214B，`a23fdbca…`）、`index-BmyC86I2.css`（69,143B，`3dbb9744…`）与规范化 `/openapi.json`（`2ec95375…`）全部逐字节一致；`8860 C` 联合库全套后 sha256 不变（`0d1d2580…`）、无 WAL 写入帧、冻结目录 0 sidecar |
| ④ | 执行 `close` 退出 0（5 实例全停、`8856–8860` 空闲、既有监听与共享 `frontend/dist` 不变、`staged=0`、`ahead=0`）并追加本交付单 | **已验证达成**：`close` 退出 **0**，`8856–8860` 全空闲、`pgrep` 0 残留、`before/after` 非自建 25 条监听 `diff` 零差异，共享 `frontend/dist` 5 文件 sha256 不变，`staged=0 ahead=0` |

### 验证命令与结果（全部隔离离线，严格区分数据来源）

| 步骤 / 命令 | 退出码 | 结果（通过 / 失败 / 跳过 / 受阻） | 数据来源与性质 |
|---|---:|---|---|
| 前置契约与同版核对：`api/.venv/bin/python -m api.export_openapi --check` + A3/B3/C4 文件与构建指纹比对 | **0** | `api/openapi.json` `40f25af5…`（458,584B）一致；B3 16 文件清单 `6b5cb2aa…` 一致；B3 构建不早于源码（`20:36:36 ≥ 20:36:08`）；`8856–8860` 全空闲 | 静态契约与本机文件核对 |
| `DIST_SRC=/tmp/pigsy-m8-b3-dist TAG=m8c5 sh frontend/verification/m8/m8c_final_run.sh` | **0** | **总编排全部通过（0 失败、0 跳过、0 受阻）** | 工作区 A3+B3+C4 同版隔离快照 |
| ├ `m8c5-rebuild`（`snapshot` + `seed` + `start` 5 实例） | **0** | 5 实例（8856–8860）就绪并健康 200；冻结批 + 工作台样本（`M8-A` 时刻 `12:42:31Z < 12:42:33Z < 12:42:34Z < 12:42:35Z`、`M8-B` `12:42:31Z < 12:42:35Z < 12:42:36Z`、同秒反转 `lex_inverted=True`）造数通过 | 离线合成冻结批（`simulated`）+ 录制回放/模拟工作台（`simulated`）+ 冻结运维副本 |
| ├ `m8c5-http-analytics`（`m8c_http_verify.py`，含第 0–5 节与 **A01–A26**） | **0** | **75 项：通过 75，失败 0，跳过 0，受阻 0**（A6 `5/100·5/10·2/5`、`4-A09` `M8-A runs=3/ok=2 vs touched=3/attr=2(v1:2,v2:0)`、A3 补货 `A13/A15/A16/A18/A19/A20`、`4-A17` 同秒 `act_0285c10254cf seq=13 var=+1210`、`4-A23` 16 次写方法全 405、`4-A24/5-I01/5-I02` 零写入、`4-A25` 64 份响应零泄露、`4-A26` 全 `simulated` 无 `operational` 混入） | 离线合成冻结样本（`simulated`，独立目录）+ 回放工作台（`simulated`，非真实） |
| ├ `m8c5-browser-analytics`（真实 `ego-browser nodejs`，含 A1–A8、B 探测、**B01–B15**、C-RO） | **0** | **28 项：通过 28，失败 0，跳过 0，受阻 0**（`C-B01` 转绿 `noMismatch=true`、A6 `5/100·5/10·2/5`；`C-B03` 未到期 `0/0` 暂无数据 0 伪 `%`；`C-B05` `GBP/primary:2:+700`、`USD/primary:3:+2260`、`USD/restock:1:-200` 分列；`C-B06` 缺失 2/不可比 1 不填零、同秒 `+USD 1,210 seq=13`；`C-B07/B08` 筛选刷新与三路返回；`C-B09` W 真实 503 重试 + F 只读门禁隔离 + C 浏览器单次故障注入重试恢复 200；`C-B10` D 演示隔离；`C-B12` 键盘可达；`C-B13` 1440/1024/390 无横向溢出；`C-RO` 累计 672 次 UI API 请求 0 非 GET） | 隔离联合 C(8860) / W(8856) / F(8858) / D(8857)（`simulated` + `demo`；C-B09 C(8860) 含单次浏览器故障注入） |
| ├ `m8c5-http-m3-regression`（实例 O 8859：`m7c_m3_readonly.py` + M3 指标专项） | **0** | **M3 只读 22/22 + M3 指标专项 5/5 通过，失败 0**（`data_origin=operational`，`ops-001` 3 条 + `ops-002` 20 条，跨批去重 22 条 `merged=1`，不可用批 0） | **真实冻结运维样本副本**（`/tmp/pigsy-m5b/real`，不动仓库 `data/`） |
| └ `m8c5-http-m7-regression`（独立 M7 重造库于 8856 W，含 R13 重启持久化） | **0** | **81 项：通过 81，失败 0，跳过 0，受阻 0**（日志 0 路径/CSRF 泄露） | 隔离回放 + M7 样本（`simulated`） |
| `close` 前五实例独立在线字节与零写入复核（`8856–8860` 逐端口抓包比对） | **0** | `ALL_5_INSTANCES_BYTE_EXACT=True UNIQUE_RAW_OA=1`；全套跑完后 `wb-analytics.sqlite` `db_same=True`（`0d1d2580…`）、无 WAL 写入、0 冻结 sidecar | 五隔离运行实例直连只读校验 |
| `DIST_SRC=/tmp/pigsy-m8-b3-dist TAG=m8c5 sh frontend/verification/m8/m8c_final_run.sh close` | **0** | `instance-status` exit 0；5 实例（`8856 PID 76349`、`8857 PID 75097`、`8858 PID 75112`、`8859 PID 75127`、`8860 PID 75143`）全部 `SIGTERM` 退出，`8856–8860` 全空闲，`pgrep` 0 残留，非自建 25 条监听 `diff` 零差异，`staged=0 ahead=0` | 本机隔离与收尾核对 |

### A3+B3+C4 最终同版指纹、构建与五实例服务字节（SHA-256）

- **快照后端源码与契约**（`m8c5-snapshot-fingerprints.txt`，工作区与快照全部 `same`，开工与收尾零漂移）：
  - 后端全部 `.py` 清单 `base-manifest`：`652215dfbd369432179069f88d3100c9bb9376891ddc47a46bd3df2bab241948`
  - `api/analytics.py`：`be22265d3a42f8183883b4f680b40553c9cb589075dfe996a3c1ae55bf714174`（A3）
  - `api/real.py`：`04bb20e83885b1617ee5d96636344c4f22878bd7a565eb0bfcb275d533a790e2`（A2）
  - `api/admin.py`：`341f3a9f0629a47209a9609acbc42800603efc377e1637b0ab0cc47d20d302e9`（A1）
  - `api/app.py`：`2f68d545cf26ae88a34c3ec71eea27bf4eb8bda301f376f560dd58f22f4af9db`（A1）
  - `api/openapi.json`：`40f25af55af10619f1dd90d800a891cf8f602ce7267af7d29e5c539e5829dd12`（458,584B，27 条管理路径，`/api/v1/admin/analytics ['get']` 与 `/api/v1/metrics ['get']`）
- **前端源码与 B3 独立构建 `/tmp/pigsy-m8-b3-dist`**（`构建产物来源：/tmp/pigsy-m8-b3-dist`，`构建不早于源码=是`）：
  - 全量 `frontend/src` 清单 `front-src-manifest`：`3d133f8f0f1fb8a446d11130aef04885c87f87c5218181f8388334bde27f8608`
  - B3 变更 16 文件汇总：`6b5cb2aa7a55af5ccc6b22ac0afd1722026f774d30ea1ec3587a665c81ccf850`（`api/analytics.ts` `3daa54b6…`、`metrics-table.tsx` `7ee1cb2a…`、`analytics.test.tsx` `aff65018…`）
  - `/tmp/pigsy-m8-b3-dist/index.html`：`83c0181868304415efb75a9758eaff4ddecce8162f91c7833af561d8f5c9d565`
  - `/tmp/pigsy-m8-b3-dist/assets/index-DglZhIGj.js`（846,214B）：`a23fdbcae917a2ed4d8b1bc0be4fcd958e1ecf6b98b74a846efc277fbe6aa739`
  - `/tmp/pigsy-m8-b3-dist/assets/index-BmyC86I2.css`（69,143B）：`3dbb97448481afcb60cdfbe1bfebaf368ecdec8d4283d799dbe09c8361665ea8`
- **五实例（8856 W / 8857 D / 8858 F / 8859 O / 8860 C）实际服务字节一致核对**：
  - 全部 5 端口 `/app/` == `83c0181868304415…`（B3 `index.html`）、`/app/assets/index-DglZhIGj.js` == `a23fdbcae917a2ed…`（846,214B）、`/app/assets/index-BmyC86I2.css` == `3dbb97448481afcb…`（69,143B）
  - 全部 5 端口原始 `/openapi.json` == `7a6949999742e88fb8c5ff755882d1976689d58d9a0a6feb09f33f0066151c60`（`m8c_http_verify` 规范化指纹 `251b07f71405a70e`，独立紧凑 JSON 规范化 `2ec95375288bfa5e` 与工作区 `api/openapi.json` 一致）
- **C4 联验脚本与共享产物未变核对**：
  - `m8c_seed_workbench.py` `aa2a2578…`、`m8c_http_verify.py` `a93d6dc7…`、`m8c_browser_analytics.mjs` `f2f3a097…`、`m8c_instance.sh` `ea1284a7…`、`m8c_final_run.sh` `b4c38b31…`、`m8c_seed_frozen.py` `94c3dcb7…`（全部零改动）
  - 共享 `frontend/dist` 5 文件零变动：`index.html` `70d16fe7…`、`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`
- **本机证据位置**（未跟踪）：`frontend/verification/m8/m8c5-{isolation-before,isolation-after,snapshot-fingerprints,base-manifest,front-src-manifest,seed-frozen.log,seed-frozen.json,seed-workbench.log,seed-workbench.json,rebuild,http-analytics,browser-analytics,http-m3-regression,http-m7-regression,instance-status}.txt/.log/.json`（共 15 个）及 5 张浏览器截图 `frontend/screenshots/m8/m8c5-analytics/{c-1440x900,c-1024x768,c-390x844,b13-narrow-390x844-top,b13-narrow-390x844-workbench}.png`。

### 初见审查（多疑资深工程师反驳与回应）与遗留项

1. *反驳：「`m8c_final_run.sh` 调用 `m8c_instance.sh rebuild` 时未在命令行显式重传 `DIST_SRC`，怎么证明五个实例确实跑的是 B3 构建而非静默回退到旧的 `/tmp/pigsy-m8-dist`（B2）？」*
   - **回应**：四层实证闭合：① 环境变量 `DIST_SRC=/tmp/pigsy-m8-b3-dist` 继承进入子进程，`/tmp/pigsy-m8c/dist-dir.txt` 实录 `/tmp/pigsy-m8-b3-dist` 且 `m8c5-snapshot-fingerprints.txt` 显式记载 `构建产物来源：/tmp/pigsy-m8-b3-dist（独立构建）`；② `m8c5-http-analytics.txt` 第 0 节与 `m8c5-browser-analytics.txt` A1/A2 核对到 B3 独有资产 `index-DglZhIGj.js`（`a23fdbca…`，区别于 B2 `index-No-DqIUT.js` `efb8a50c…` 与共享 `frontend/dist` `index-BfL1tfqH.js` `7a3c0c66…`）；③ `close` 前对 8856–8860 全部 5 端口独立抓包比对 `/app/`、JS、CSS 均与 `/tmp/pigsy-m8-b3-dist` 逐字节一致；④ `m8c5-instance-status.txt` 停服前五端口 `/app/` 均为 `83c01818…`。确信度：高。
2. *反驳：「`m8c5-http-analytics.txt` 里 `4-A15` 通过文案写着 `USD(+2270/-200)`，而浏览器 `C-B05` 实测 `USD/primary:3:2260`，是否存在断言放水或数值不一致？」*
   - **回应**：不存在放水或不一致。本轮 `M8_B_SAMESEC` 同秒反转随机生成 2 条记录（最新 `act_0285c10254cf` `seq=13` 偏差 `+1210`），故本轮独立真值 `USD/primary` 为 `600 + 1210 + 450 = 2260.0`（见 `m8c5-seed-workbench.json`、`4-A17` 与 `C-B05/C-B06`）。如 C4 已核实，`4-A15` 数值断言动态比对 `profit_ground_truth`，仅通过提示文案固定写着 `+2270`；本轮未修改任何脚本，建议后续可选清理。确信度：高。
3. *反驳：「`m8c5-instance-status.txt` 中 8856 PID 为 `76349`，不同于 `m8c5-rebuild` 时的 `75081`，是否说明测试中途换了版本或污染了只读库？」*
   - **回应**：正常预期，未换版本也未污染只读库。`http-m7-regression` 按编排调用 `reseed-m7` 与 M7 R13 重启持久化测试，仅在独立 M7 库 `m7-snap/wb/wb-replay.sqlite` 上重启 8856 W，快照目录 `$T/base` 与 `$T/dist` 全程不变（停服前实测 8856 仍服务 B3 字节与同版 OpenAPI），且 8857–8860 PID 全程未变、8860 C 联合库 `wb-ro/wb-analytics.sqlite` 在全套结束后 sha256 仍严格等于 `post-start.sha256`（`0d1d2580…`）。确信度：高。
4. **遗留项与交接（交 Codex 终审）**：
   - **无阻断项**：A3+B3+C4 同版终验（HTTP 75/75、浏览器 28/28、M3 22/22+5/5、M7 81/81）全绿且 0 失败 0 跳过 0 受阻，已按要求 `close` 清空 8856–8860，未修改共享 `frontend/dist` 与运营库，未提交、未推送。
   - **可选建议（未顺手实现）**：`m8c_http_verify.py` `4-A15` 通过日志文案改为动态打印 `USD/primary` 真值（避免随机同秒步数下的文案歧义）；Codex 终审通过后再统一决定共享 `frontend/dist` 重建与代码提交。










