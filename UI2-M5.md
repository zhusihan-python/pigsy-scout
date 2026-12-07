# UI 2.0 M5 商机中心

Codex 制定范围与终审。ZCode GLM-5.4 高在 /Volumes/ExternalSD/projects/pigsy-scout 编码并执行。先读 AGENTS.md、V1-ACCEPTANCE.md、UI2-M4.md 终审。各会话只追加本文，填写实际模型、强度、基线、改动、验证命令和结果、证据位置、遗留项。可见上下文达 55% 前交接。版本敏感事项按 find-docs 核实。禁止提交推送 M5。

## A 后端与契约（A2–A6）

负责 api/、必要的业务层及后端测试。先梳理已有状态和可用操作，向 B 公布字段映射、OpenAPI 和隔离联调地址。保留 /api/v1/opportunities 及详情的 M3 只读语义和概览深链。管理数据使用 /api/v1/admin/opportunities，取自 M4 同一工作台。列表、分组计数、详情使用相同的数据范围与去重规则。沿用 q、path_type、status、分页、稳定排序和现有批次条件，支持按 Scout 定位管理商机。分组数量覆盖全部命中项，各组可独立翻页。详情提供来源、配置版本、证据、规则决定、收益假设及验证时间线，缺失明确标注。

仅在显式管理模式提供已有业务支持的阶段操作和反馈记录，详情返回可执行动作。动作提交带当前版本和幂等标识，原子校验、写入并记录理由与时间，冲突 409。复用 M4 写锁、回环、同源、CSRF、JSON 和脱敏保护。禁止绕过硬规则、直接改验证结论或把供应商报价算作买家确认。验证重复、并发、越权、缺字段、禁止项、反馈前后指标和只读隔离。

## B 前端及联验（A1–A6 相关界面）

负责 frontend/，先做现有商机入口和只读视图，A 发布契约后生成类型对接管理操作。列表与看板共用 URL 筛选、排序、数据模式，切换及返回保留条件。保留概览跳转，增加探测管理到对应商机入口。列表紧凑展示，有安全可用缩略图时显示。看板分组、总数、加载更多与列表一致。独立卡片视图延期。

详情展示 A 的溯源和决策字段。只读清楚标识，管理模式通过允许的动作推进，拖动和键盘菜单走相同确认流程。反馈区分买家、供应商、拒绝和超时。失败恢复原位置，冲突重新加载并提示，成功刷新列表、计数和详情。覆盖加载、空、错误、窄屏、键盘和刷新直达。

## 联合验收

仅用独立临时库、离线回放和模拟反馈，不触碰运营库、现有服务、凭据或外部平台。A 提供两条路径回放和跨页数据，B 用真实 HTTP 与浏览器核对筛选、计数、证据、动作成功与失败、刷新持久化、只读拒写和 M3/M4 回归。记录后端回归、契约一致性、前端测试及构建、桌面和移动截图位置。分别标明真实只读、录制、模拟及通过、失败、跳过、受阻。按同一最终修订记录源码、契约和构建指纹，修复后重跑受影响检查。Codex 终审待定。

## M5-A 交付记录

### M5-A · 设置与完成标准（ZCode GLM-5.4，2026-12-07）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（`git rev-parse` 核对，与 `origin/main` 一致，推送由用户核实）。ZCode，模型 GLM-5.4（运行环境给出的模型标识），思考强度高（会话内无法读取核实，按用户指令记录，确信度：中）。只写 `api/`、必要的 `pigsy_scout/` 业务层、`api/tests/`、`.gitignore` 的隔离目录一行与本记录；未提交、未推送。开工时已有服务未动：8802（93499）、8804（27492）、8807（88148，M4 回放实例）、8943–8946（55202–55205），登记于 `data/ui2-m5/listeners-before.txt`；运营五文件指纹与 M4 终审一致（`shasum -c data/ui2-m5/ops-fingerprints.txt` 全 OK），`data/ops-001`、`data/ops-002` 无 `-wal` / `-shm` / `-journal`。

**完成标准**（机械判定，均在最终修订上执行）
1. `uv run --frozen --project api python -m api.export_openapi --check` 退出 0；M5 契约 sha256 登记在下文；相对 `2dc2568` 程序化比对为路径零删除、M3 六个操作与 M4 既有操作零改动、既有组件零删除零改动。
2. `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` 退出 0；新增用例覆盖：列表 / 分组计数 / 详情同口径、稳定排序与越界页、重复提交、并发版本冲突 409、越权（硬规则与授权阻断、未过粗排、跨站、缺 CSRF、非 JSON）、缺字段、禁止项、反馈前后指标、只读隔离（未配置管理时读写均 503、M3 路由响应不变）。
3. 本轮若改动 `pigsy_scout/`：旧入口离线回归 3.11 与 3.14 各退出 0；若未改动，登记理由并沿用 M4 终审两版日志加一轮 3.11 抽查。
4. 隔离联调实例：回环地址、启动与停止命令、预置数据规模（两条路径、跨页）登记在下文；实例只打开 `data/ui2-m5/` 下的新建隔离库，`replay_only=true`，不自动调度。
5. 运营数据与现有服务不变：`shasum -c data/ui2-m5/ops-fingerprints.txt` 全 OK，`data/ops-001`、`data/ops-002` 无新增旁文件；8802 / 8804 / 8807 / 8943–8946 的 PID 与监听前后一致。
6. `git status --short` 中本轮改动仅 `api/`、必要的 `pigsy_scout/`、`.gitignore` 与本记录；`data/ui2-m5/` 被忽略；未提交、未推送。

### M5-A · 已确认的解读与默认决定（实现前登记）

实现前有四处存在两种以上解读且会改变契约形状，已向用户列候选并确认，均按推荐项执行：

| 编号 | 问题 | 确认结果 |
|---|---|---|
| Q1 | 工作台里「现有批次条件」对应什么 | **运行即批次**：`batch_id` 取 Scout 的采集运行 id，响应带 `batches[]` 且与 M3 real 列表同形；另提供 `scout_id`、`data_class`、`source`、`config_version` 筛选 |
| Q2 | 筛选通过但验证已关闭、且从未获买家确认的商机归哪一列 | **归 `rejected`**：买家拒绝 / 超时 / 运营淘汰都离开活跃列；`validation.outcome` 原样给出以区分原因；获过买家确认的恒为 `verified` |
| Q3 | 「已有业务支持的阶段操作」开放到哪一步 | **W4 验证闭环**：开询价 / Demo 任务 + 8 类验证事件（含 Demo 文本留存与查看）。W5 验证后交接不纳入，列为遗留 |
| Q4 | 跨页联调数据来源 | **录制 + 模拟补量**：保留录制样本（A 10 条、B 6 条），在隔离目录生成标注「模拟」的合成数据补到两条路径共 100 条以上；全部 simulated，只在隔离库 |

以下为契约细节，按推荐值实现，可退回：

- **D1 分组**：`group_by` 取 `status` / `path_type` / `scout_id` / `data_class`，单键；`groups[].total` 对全部命中项计算（不受 `group` 与分页影响，合计等于 `total`）；`status`、`path_type` 固定列出全部枚举值（含 0），`scout_id`、`data_class` 只列命中的键。组内翻页用 `group=<键>` 加 `page`。
- **D2 版本**：详情 `version` 是整数，等于该商机累计的验证任务数、验证事件数与动作登记数之和；动作提交带 `expected_version`，在写事务内核对，不一致返回 409 `version_conflict`。
- **D3 幂等**：`idempotency_key` 放在请求体（1–128 字符），与 `expected_version` 并列；键绑定请求摘要，同键同载荷重放返回原动作记录，同键异载荷 409。占位、业务写入、动作登记在同一个 `BEGIN IMMEDIATE` 事务内，没有中间态。
- **D4 理由**：动作登记的 `reason` 取请求体的 `reason`；未给时 `open_task` 取 `question`，`record_feedback` 取事件的 `evidence_ref`（买家拒绝、运营淘汰的事件本身必须带 `reason`）。
- **D5 进度口径**：列表与详情的 `progress`（观察期是否已满、是否联系、是否确认、报价分档）由 `metrics._evaluate_lead` 复算，属当前参考而非冻结批次：观察期 336 小时、报价时限取该商机第一条验证任务保存的时限（无任务为 72）、截止为读取时刻，与 W4.2 批次复盘表单默认值相同。
- **D6 不开放的能力**：W3 收益评估的新建与试算、W5 交接、来源管理、核实任务（`verification_tasks`）的处理均不提供写接口；详情只读展示，缺失时给出原因码。

## M5-B 交付记录

### M5-B · 第一段：现有商机入口与只读视图（契约发布前）· ZCode GLM-5.4，2026-12-07 18:25–19:15 CST

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（`git rev-parse` 核对，与 `origin/main` 一致）。ZCode，模型 GLM-5.4（`ListModels` 显示该模型为 `[current]`），思考强度高（用户指定；会话内无法读取核实。`ListModels` 列出该模型级别为 low / high / max、默认 max，请用户确认本会话确实设为「高」，确信度：中）。只写 `frontend/` 与本记录；未提交、未推送、未外联（浏览器与脚本只访问本机回环的临时实例）。未读写运营库：临时实例从 `git archive HEAD` 的干净导出运行，真实模式指向 `/tmp/pigsy-m5b/real/` 下由 `data/ui2-m3/isolated/` 再复制的冻结样本副本；已有服务 8802 / 8804 / 8807 / 8943–8946 未动。

**开工澄清**（四种解读会改变交付物，已向用户列候选并确认，均按推荐项）：看板按状态四组；详情沿用抽屉（`?selected=` 深链与概览下钻不变）；列表默认紧凑、保留「紧凑/标准」切换与本地记忆；缩略图只接受同站路径与内嵌位图，不向任何远程地址发请求。

**完成标准对照**（机械判定，均在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 `npm run typecheck`、`npm run build` exit 0；`npx vitest run` exit 0 且既有 104 项不回退；`npx oxlint` 0 错误、警告不超过基线 10 | 达成：typecheck 0；7 个文件 **135 项**通过（既有 104 + 新增 31）；oxlint 0 错误、10 警告（= 基线）；build 0，`dist/assets/index-CISxtbIN.js` 656.79 kB（gzip 207.48 kB） |
| 2 临时回环实例上用真实 HTTP 与浏览器核对视图切换、分组总数、概览下钻、刷新直达、窄屏与键盘 | 达成：`python3 frontend/verification/m5/http_verify.py` **22/22** exit 0；`ego-browser nodejs < frontend/verification/m5/browser_verify.mjs` **56/56** exit 0 |
| 3 `git status` 仅 `frontend/` 与本记录有变化；不提交不推送；现有服务 PID 与运营文件前后一致 | 达成：`frontend/` 下 10 个修改、6 个新增源文件（见指纹）；工作区里 `api/`、`pigsy_scout/` 的改动属于并行的 M5-A，更早的未跟踪文件不属于本段；运营五文件 size+mtime、`data/` 旁文件清单、7 个现有服务 PID 前后逐项一致 |
| 4 依赖契约的项标为受阻并写明原因 | 见「受阻与跳过」，均不计入通过 |

**基线**　开工时 typecheck 0、104 项通过、oxlint 10 警告；`api/openapi.json` 为 M4 终版 `20df4751…645ca`，`api/` 工作区干净。

**实际改动**（`frontend/src`，未提交）

| 文件 | 改动 |
|---|---|
| `api/opportunity-center.ts`（新增） | M5 接缝，契约发布前为临时形状：视图 `readView`；看板分组 `BOARD_GROUPS` / `boardGroups`；各组已加载页 `parseLoaded` / `formatLoaded` / `pagesOf`；缩略图安全口径 `safeThumbnailSrc` / `thumbnailOf` / `THUMBNAIL_FIELD`；按探测定位 `SCOUT_PARAM` 与 `OpportunityCenterApi`；只读标识文案 |
| `api/contract.ts`、`api/index.ts` | `OpportunityQuery.scout_id?`、`Api.opportunityCenter?`；导出接缝 |
| `hooks.ts` | `useOpportunities` 增加开关（看板视图不重复发列表请求）；`boardPages` / `useOpportunityBoard` / `boardColumns`（看板数据与列视图模型） |
| `routes/opportunities.tsx` | 页面持有共用地址状态，渲染 `OpportunityList`（原表格、手机卡片、分页）或看板；视图切换；看板内排序与每组加载条数；探测范围提示与拦截；批次选项改从查询缓存取；列表默认紧凑；缩略图 |
| `routes/opportunity-board.tsx`（新增） | 按状态分列、卡片、逐列加载 / 空 / 错误 / 重试、每组加载更多 |
| `components/opportunity-thumbnail.tsx`（新增） | 安全缩略图：尺寸由类名固定，加载失败收起 |
| `components/scout-opportunity-link.tsx`（新增） | 探测管理 → 商机入口，接口支持按探测定位时才渲染，保留链接语义 |
| `components/scout-manage-list.tsx`、`routes/scout-detail.tsx` | 管理列表行内与详情页加入口 |
| `routes/opportunity-drawer.tsx` | 只读标识 |
| `data-mode.ts` | 切到演示时清掉探测范围（与批次筛选同一先例） |
| `meta-context.tsx`、`components/app-shell.tsx` | 页头新增「本页未读取」，不把没发出的请求写成读取中 |
| `opportunity-center.test.tsx`（新增 28 项）、`meta-badge.test.tsx`（新增 3 项） | 见下 |

**设计要点**
- 地址：`view=list|board`、`loaded=<状态>-<页数>…`、`scout=<id>` 与原有 `q` / `path_type` / `status` / `today_only` / `active_only` / `batch_id` / `page` / `page_size` / `sort` / `order` 共用。改筛选、排序或每页条数回到第 1 页并收回看板多加载的页；视图、选中项、页码与已加载页自身的变化保留它们。
- 看板：按状态四组（待核实 → 验证中 → 已确认，已淘汰是分支）；状态筛选只留对应一组，仅活跃不列已淘汰；每组第 1..N 页各一个查询，查询键与列表同构，总数取该组首屏响应，所以总数、顺序与「加载更多」天然与列表一致。
- 按探测定位：接口不支持时不发请求（只读实例会忽略该参数，已实测），支持时请求带参数且响应必须回显同一范围，否则不展示；入口由同一能力位门控。
- 缩略图：只接受 `/api/` 下的同站路径（逐段 URL 保留字符，拒绝反斜杠、路径跳跃、查询串）与 `data:image/(png|jpeg|webp|avif|gif);base64`，长度上限 100000；`http(s)://`、协议相对、SVG、`javascript:` 一律不渲染。

**版本敏感点核实**（一手材料，本地已安装包）　`@tanstack/query-core` 5.108.6 的类型定义写明 `useQueries` 的 `placeholderData` 函数拿不到 `previousData` / `previousQuery`（`QueriesPlaceholderDataFunction`），与 `useQuery` 不同。因此看板各列不沿用上一批数据占位，筛选变化时直接回到加载态。

**测试覆盖**（`opportunity-center.test.tsx` 28 项，全部为浏览器内样例与本文件合成桩，不含真实、演示服务或回放数据）　视图切换 2（条件与页码保留、看板不发无状态列表查询；真实模式保持 `mode=real` 且 passed 写作筛选通过）；看板一致性 8（无筛选与叠加筛选两例下四组总数和首屏卡片顺序逐条等于列表查询、状态与仅活跃的分组、真实看板改筛选时批次选择器保持同一节点、加载更多、刷新直达、改排序收回已加载页、打开详情不收回）；列状态 3（单列失败与重试、筛选无结果、完全没有数据）；键盘 1（Enter 加载更多、Enter 开详情、Esc 关闭后焦点回到卡片、空格切回列表）；密度 2；缩略图 3（安全口径矩阵、列表与看板只渲染安全地址、加载失败收起）；详情与概览 2（只读标识、概览下钻后切看板）；探测入口 2 与按探测定位 5（不支持时不发请求、支持时带参数且回显后才展示、看板每组的回显、未回显不展示、切换模式清范围）。`meta-badge.test.tsx` 3 项钉住页头三种读取状态。

**验证命令与结果**（除注明外均在最终修订上执行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型 | `npm run typecheck` | exit 0 |
| 单测 | `npx vitest run` | 7 个文件 135 项通过，exit 0 |
| lint | `npx oxlint` | 0 错误、10 警告（= 基线），exit 0 |
| 构建 | `npm run build` | exit 0；`index-CISxtbIN.js` sha256 `eb7c6db2…0b7e`，`index-DuEbQWPp.css` `fb9293ec…2518` |
| 真实 HTTP 对账 | `python3 frontend/verification/m5/http_verify.py http://127.0.0.1:8818 /tmp/pigsy-m5b/openapi-head.json` | 22/22，exit 0：同源静态深链、API 404 为 JSON、服务端契约与 `HEAD:api/openapi.json` 规范化指纹一致、服务的 JS 与本地构建逐字节一致；演示与真实两种数据下各状态总数之和等于总数、仅活跃等于总数减已淘汰、分页稳定、改排序只改顺序；只读实例能力为不可写且 `POST /api/v1/admin/scouts` 被拒（503 `admin_not_configured`）；只读列表忽略未知 `scout_id` 且不回显 |
| 浏览器终版复核 | `ego-browser nodejs < frontend/verification/m5/browser_verify.mjs` | 56/56，exit 0，14 张截图；桌面 1440×900、手机 390×844、平板 1024×768；各页页面异常与控制台告警为 0 |

**浏览器验证摘录**（终版构建 `index-CISxtbIN.js`；真实点击、键盘输入与注入）
- 列表：默认紧凑（首行 45px，标准 57px），密度选择写入本地记忆且刷新后保持；总数 30 与服务一致。
- 视图切换：带业务类型、标题升序、第 2 页、每页 10 条切到看板，地址逐项保留，切回仍在第 2 页；概览「待核实」下钻到达默认列表视图并带 `status=pending`，再切看板只剩一组、总数与卡片都是 16。
- 看板：四组总数等于 HTTP 对应状态的总数；演示样例的待核实 16 条加载后 16 张卡片顺序与服务端逐条一致，写回 `loaded=pending-2`，其他三列不变；真实只读下筛选通过 17 条同样成立；看板内改排序收回已加载页；单列失败时只显示该列的错误码与 `request_id`、总数位为省略号，重试恢复。
- 键盘与直达：Enter 触发加载更多与打开详情，Esc 关闭后焦点回到原卡片，空格切回列表；直达地址还原单组两页、排序与打开的详情。
- 窄屏：列表、看板（分组纵向堆叠）、单组看板在 390px 下无整页横向溢出；抽屉过渡结束后全宽（left 0 / right 390）；平板两列一行。
- 缩略图：注入样例字段后，320×200 的内嵌图在列表被固定为 32×32、行高仍 45px；同站路径（实例无该端点，404）收起不留破图；远程地址不渲染且没有发出请求。
- 按探测定位：地址带 `scout` 时给出说明、不展示列表或看板、商机列表请求数为 0，页头写「本页未读取」；切到演示后地址清掉范围；只读实例的探测管理页没有商机入口。

**证据位置**（均在 `frontend/.gitignore` 忽略目录内，只留本机）　`frontend/verification/m5/`：`http_verify.py`、`http-verify.txt`、`browser_verify.mjs`、`browser-verify.txt`、`isolation-before.txt`、`isolation-after.txt`、`fingerprints.txt`。`frontend/screenshots/m5/`：`01-desktop-list-compact`、`02-desktop-board-filtered`、`03-desktop-board-load-more`、`04-desktop-drawer-from-board`、`05-desktop-board-deeplink`、`06-desktop-board-real`、`07-desktop-drawer-real`、`08-desktop-scout-unsupported`、`09-desktop-column-error`、`10-mobile-list`、`11-mobile-board`、`12-mobile-drawer`、`13-mobile-board-single`、`14-desktop-list-thumbnail`。截图未做页面内模糊：数据为演示样例与冻结样本的标题、编号、批次名和来源名，不含买家、联系人或凭据。

**临时实例**（已关闭）　启动：在 `/tmp/pigsy-m5b/base`（`git archive HEAD api pigsy_scout configs fixtures` 的解包目录）执行 `api/.venv/bin/python3 -m api --port 8818 --legacy-url http://127.0.0.1:8945 --dist <仓库>/frontend/dist --real-config /tmp/pigsy-m5b/real/real.json`；只监听 127.0.0.1，管理未配置；停止用 SIGTERM，uvicorn 正常退出，8818 无监听（`isolation-after.txt`）。从干净导出运行的原因：验证期间 A 正在修改 `pigsy_scout/validation.py`、`webfollow.py` 与 `api/`，直接用工作区会把进行中的改动带进证据。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「缩略图只有 `width/height` 属性，大图会不会撑开行？」* 会——Tailwind preflight 的 `height:auto` 覆盖属性。终版复核时注入 320×200 的图暴露了这一点，已改为由类名固定尺寸；列表用 32px（行高仍 45px），看板卡片用 40px。确信度高。
2. *「真实模式看板改筛选时批次选择器会闪没？」* 会——看板没有占位数据，只看当前响应会在重新请求期间卸载选择器。已改为从查询缓存取该模式任意一份列表响应的批次，并有单测与浏览器核对节点不变。确信度高。
3. *「列头总数的 `aria-label` 和骨架块的 `aria-label` 挂在无角色元素上，读屏认吗？」* 不可靠，已去掉：总数改为普通文本并由列尾「共 N 条」给出，骨架只留读屏文本，`aria-busy` 放在列上。确信度高。
4. *「看板每组各发一次请求，四个组就是四次；A 有分组计数端点。」* 是。契约发布前只能用只读列表接口；`useOpportunityBoard` 是唯一接缝，换成 `group_by=status` 的计数只改这一处。确信度高。
5. *「`scoutQuery` / `scoutScopeOf` 的回显是你自定的，A 未必提供。」* 是临时约定。它要解决的是实测到的问题：只读接口忽略 `scout_id` 且不回显，直接信任请求参数会把全部商机显示成某个探测的结果。契约发布后按 A 的真实形状改写；若 A 不回显范围，改为「带范围的读取只走 M5 管理端点」来证明支持。确信度中。
6. *「探测入口在只读实例上完全看不到，像功能缺失。」* 有意为之：不留点开后无法过滤的空入口。绑定契约后出现。确信度高。
7. *「切到演示再切回，探测范围丢了。」* 与既有批次筛选同一处理（真实专有的筛选在演示下无意义）。确信度高。
8. *「看板筛选变化时闪一下骨架，列表是保留旧数据变暗。」* 是 `useQueries` 的限制（见版本敏感点），不影响结果；若要一致需自行缓存上一批，本轮不做。确信度高。
9. *「看板卡片用 `aria-label` 只读出标题，摘要读不到。」* 与列表行链接同一命名习惯；打开详情可读全文。是否改为由内容命名，请 Codex 定。确信度中。
10. *「空状态下有两个「清除筛选」。」* 工具栏与空状态卡各一个，与列表既有空状态同形，未改。确信度高。

**与 A 已登记口径的对照**（只读核对本记录上文，未对接、未生成类型）　`scout_id` 参数名与接缝一致；D1 的 `group_by=status`、`status` 固定列出全部枚举值（含 0）与看板四组及空列「暂无」一致；Q2 把「筛选通过但验证已关闭且从未确认」归入 `rejected`，归属由服务端决定，前端分组逻辑不用改。

**受阻与跳过**（均不计入通过）
- **受阻**：`npm run gen:api`、`/api/v1/admin/opportunities` 的类型与绑定、分组计数端点接入、缩略图字段名核对、按探测过滤的线上绑定。原因：A 尚未在本记录登记契约指纹；19:10 时 `api/openapi.json` 的 sha256 为 `b2819aeb…`，仍在变动，不作为对接依据。
- **受阻**：回放工作台数据（两条路径、跨页 100 条以上）的联验，等 A 的隔离联调实例。
- **跳过**（属第二段）：管理动作、拖动与键盘菜单、确认流程、反馈区分、失败恢复位置、冲突重载与成功后的刷新。
- **跳过**：同站路径缩略图成功加载的真实图片未在浏览器验证（实例没有该端点），只有 jsdom 对 `src` 的断言与内嵌位图的真实渲染；真机与 Safari 未验证，仅 Chromium 模拟三种视口。
- **说明**：首个构建 `index-Cq7Pk4ta` 上做过四批探索；审查修正三处后在终版构建上整体重跑，登记的结果全部来自终版。

**遗留与建议（未实现）**
- 构建产物 656.79 kB，继续超过 500 kB 提示线（UI2-MIGRATION 既有跟进项，M4 为 640.21 kB）。
- 看板筛选变化时显示骨架而非保留旧数据（审查 8）。
- 页头新增「本页未读取」状态；卡片可访问名称（审查 9）。
- 缩略图字段名是占位（`thumbnail`），同站路径不接受查询串；契约若带签名参数需放宽并重新评估。

**下一条检查**（建议新对话从本记录恢复）
1. 等 A 在本记录登记契约指纹后：核对 `api/openapi.json` → `npm run gen:api` → typecheck / test / build → 按契约改写 `api/opportunity-center.ts`（按探测定位、分组计数、缩略图字段）并在 `api/live.ts` 绑定 → 重跑受影响检查。
2. 向 A 取隔离联调实例与回放工作台，进入第二段：详情的溯源与决策字段、允许的动作、拖动与键盘菜单共用确认流程、反馈区分、冲突与失败处理、成功后刷新。
3. 请 Codex 裁定三个设计选择：看板内排序控件只出现在看板（列表仍用表头）；探测入口落在列表默认视图；卡片链接的可访问名称。

未提交、未推送。本段结束时对话已较长，第二段请按 AGENTS.md 在新对话继续。

### M5-A · 契约发布（供 M5-B 生成类型）· ZCode GLM-5.4，2026-12-07 19:20 CST

**契约文件**　`api/openapi.json`：276440 字节，sha256 `b880bf634739f34dc8e33b317b3bfaba51159c60ffbbd958f3e34a99531043c5`，OpenAPI 3.1.0，25 个路径（M3 原 6 个 + M4 原 15 个 + M5 新增 4 个）、122 个组件（基线 81 个 + 新增 41 个）。`export_openapi --check` 退出 0。相对 `2dc2568` 程序化比对（`data/ui2-m5/contract-diff.py`，输出 `contract-diff-v1.txt`，退出 0）：路径零删除，基线每个操作的对象逐字段相同，组件零删除零改动。已用前端自带的 openapi-typescript 7.13.0 对该文件试生成到临时目录：成功，无 `__1` 式重名后缀（试生成不写 `frontend/`）。**B 可执行 `npm run gen:api`**；后续若改契约会重新导出、在本记录登记新指纹并注明是否需要重新生成。

**接口**

| 接口 | 方法 | 说明 |
|---|---|---|
| `/api/v1/admin/opportunities` | GET | 管理商机列表 + 分组计数 + 批次列表。信封 `{data: ManageOpportunitiesData, meta}` |
| `/api/v1/admin/opportunities/{opportunity_id}` | GET | 详情：列表项全部字段 + 版本、溯源（来源 / 配置版本 / 证据 / 规则决定 / 收益假设）、验证任务与时间线、可执行动作。`ManageOpportunityDetail` |
| `/api/v1/admin/opportunities/{opportunity_id}/actions` | POST | 提交动作。请求体是按 `action` 区分的 9 个具名模型之一：`OpenTaskAction`、`BuyerConfirmationAction`、`QuoteAction`、`AdvanceAction`、`ReplyAction`、`RejectAction`、`ExpireAction`、`WithdrawAction`、`DemoAction`。返回 `{action: ManageActionRecord, opportunity: ManageOpportunityDetail}`，`opportunity` 是刷新后的详情（含新 `version`） |
| `/api/v1/admin/opportunities/{opportunity_id}/demos/{event_id}` | GET | 查看 Demo 文本。`openable=false` 时 `content` 为 null、`problem` 说明原因。内容按纯文本展示，不要当 HTML |

**B 需要知道的口径**

- 信封与错误沿用 M4：`meta.mode` 恒为 `admin`；错误 `{error:{code,message,request_id}}`。读接口查 Host；写接口另查同源、`X-CSRF-Token`（先 `GET /admin/capability`）与 `Content-Type: application/json`。**管理未配置的只读实例：这些读接口与写接口都返回 503 `admin_not_configured`**，不会回退到 M3 或演示数据。
- **管理商机的 id 与 M3 real 的 id 不是一套**：M3 real 读冻结快照，管理商机读工作台。管理 id 是前缀 `wbop-` 加 20 位十六进制，稳定（由数据性质与去重键决定）。管理详情请走管理接口；概览已有的 `?selected=<M3 id>` 深链仍由 `/api/v1/opportunities/{id}` 提供，未改动。
- **M3 只读语义未变**：`/api/v1/opportunities` 与详情、`/overview`、`/metrics`、`/scouts` 的模型与实现零改动（上面的增量比对即证据）。

**字段映射（M3 列表项 / 真实列表项 → 管理商机 `ManageOpportunity`）**

| M3 字段 | 管理商机 | 说明 |
|---|---|---|
| `id` `title` `created_at` `summary` | 同名 | `created_at` 是首次入池时刻；`summary` 形如「证据 N 条 · 筛选 通过 · 验证 1 项进行中 · 观察期未满」 |
| `path_type` | 同名 | 由来源得出：博主运营输入与路径 B 单条需求为 `creator`，其余为 `procurement` |
| `status` | 同名，四值不变 | 得出规则见下 |
| `batch_id` `batch_label` | 同名 | **批次就是一次采集运行**：`batch_id` 是首次入池所在运行的 id，可用 `?run=<batch_id>` 进入 M4 的探测详情 |
| `source` `config_version` `evidence_count` | 同名 | 首次入池所用连接器与配置版本标签 |
| `buyer` | 同名，可为 null | 无买方名称时为 null（M3 real 亦为 null） |
| `screening` | `ManageScreening` | 在 M3 四个字段外多 `reason_code`、`reason` |
| `validation` | `ManageValidation` | 在 M3 三个字段外多 `state`、`state_label`（既有 W4 状态，如 `quoted_only`「仅报价（买家未推进）」、`advanced`、`no_task`） |
| `progress` | `ManageProgress` | 六个字段与 M3 相同；口径是当前参考而非冻结批次（观察期 336h、报价时限取首条任务保存的时限、截止为读取时刻） |
| — | `data_class` | `operational` / `simulated`（工作台四态归并，与 W4 一致） |
| — | `scout_id` `scout_name` `item_key` | 首次入池所属 Scout 与运行条目，用于「探测管理 → 对应商机」互跳 |
| — | `discovery_count` | 命中过该需求的运行条目数；大于 1 表示跨 Scout 去重 |

`status` 的得出规则（已确认 Q2）：有买家确认事件 → `verified`；硬规则淘汰（含授权门禁阻断 `blocked`），或**验证已关闭且从未获买家确认**（买家拒绝 / 超时 / 运营淘汰）→ `rejected`；筛选通过（含路径 B 已转入验证）→ `passed`；其余（待核实、无筛选记录）→ `pending`。`active_only=true` 排除 `rejected`。

**列表参数**　沿用 M3 的 `q`（标题、摘要、买方）、`path_type`、`status`、`today_only`、`active_only`、`batch_id`、`page`、`page_size`（1–100，默认 20）、`sort`（`created_at` / `title`）、`order`；另加 `scout_id`、`data_class`（`operational` / `simulated`）、`source`、`config_version`、`group_by`（`status` / `path_type` / `scout_id` / `data_class`）、`group`。排序与分页调用 M3 同一个函数（先按 id 升序再稳定排序，越界页返回空 `items`、`total` 不变）。`batch_id` 指向不存在的运行返回 422 `batch_unknown`；`group` 没有配 `group_by` 返回 422 `invalid_parameter`。

**分组计数**（D1 细化）　`groups` 仅在给了 `group_by` 时非 null，每项 `{key, label, total}`；`total` 对**全部命中项**计算，不受 `group` 与分页影响。`status` 与 `path_type` 固定列出全部取值（含 0 条）；`data_class` 按键、`scout_id` 按 Scout 名称排序，只列命中的键。每条商机在 `status` / `path_type` / `data_class` 下只属一组，三组合计等于 `total`；`scout_id` 按「发现过该商机的 Scout」计，跨 Scout 去重的商机会计入每个 Scout，合计可大于 `total`。组内翻页：`group_by=status&group=passed&page=2`。

**数据范围**　与 W4 首页指标同一条规则：工作台里成功、来源授权仍有效、非仅画像命中的运行条目，按去重键跨 Scout 归并；路径 B 已转入验证的单条需求各计一次。所属 Scout 不是采购或博主路径的发现（如论坛）不纳入，数量记在 `excluded_other_path_type`。`batches[]` 是当前筛选范围内出现过的运行（不含 `batch_id` 自身筛选），`leads` 是其中由该运行发现的商机数。`data_origin`：全部运营数据 `operational`、全部演示或模拟 `simulated`、都有 `mixed`。

**详情**（`ManageOpportunityDetail`，在列表项之外）

| 字段 | 内容 | 缺失时 |
|---|---|---|
| `version` | 整数＝验证任务数 + 验证事件数 + 动作登记数；从未操作为 0 | — |
| `metrics_reason` | 两项核心指标的逐条归因文本 | — |
| `scouts[]` `discoveries[]` | 发现过该需求的 Scout 与逐次运行条目（含版本、观察时刻、最终筛选结论） | — |
| `evidence` | `{status: ok\|missing, reason, items[]}`；采购条目带 `release_id`、`release_date`、`observed_at`、`role`、`lot_ids`、`verified`、`notice_url`；博主条目带授权与候选原件的 sha256 与 `verified` | `missing` + 原因码（`no_run_item` / `evidence_unavailable`） |
| `decisions` | `{status, reason, items[]}` 最新在前；采购取池库决定记录，博主取运行条目的授权门禁结论（`source` 标明来源） | `no_decision_record` |
| `assessment` | `{status, reason, baseline, scenarios[]}`；每个评估含 `gate`、`metrics`（净收益区间、峰值资金、ROI、人工小时、可信度）、`missing_items[]`、`inputs[]`（逐项假设，`basis` 区分实报 / 历史 / 暂定） | `no_assessment` |
| `tasks[]` | 验证任务：分支、状态、由事件推导的 `state`、期限、报价时限、负责人、疑问、`payers[]`（可充当确认方的付款方 / 博主身份写法，填表时直接用） | `missing` 里有 `{field: tasks, reason: no_task}` |
| `timeline[]` | 按时间排序：`task_opened` 建任务、`event` 验证事件（`event_type`、`role`、`summary`，报价标注有效或无效及原因）、`action` 经管理接口登记的动作（含 `reason` 与操作人） | — |
| `actions[]` | 可执行动作，见下 | — |
| `missing[]` | 汇总缺失项 `{field, reason}` | — |

**动作**　`actions[]` 把全部动作列出，`allowed=false` 时 `reason_code` 与 `reason` 说明原因（界面据此禁用并解释）；提交不允许的动作返回 422 `action_not_allowed`。

| `action` | 含义 | `allowed` 的主要条件 |
|---|---|---|
| `open_task` | 开验证任务。`task_kind` 告知业务将采用的分支（采购 `inquiry`；博主按阶段 `demo` 或 `inquiry`） | 有粗排通过的 W3 评估、门禁通过、有可核对付款方、同分支没有进行中或已办结的任务 |
| `buyer_confirmation` | 买家确认（须买家方角色，`organization` 须是 `payers` 之一） | 任务进行中且尚无确认 |
| `quote` | 供应商报价（`supplier` 或 `operator` 角色） | 任务进行中 |
| `advance` | 买家推进，`quote_event_id` 须引用本任务内一条有效报价 | 任务进行中且已有确认 |
| `reply` | 回复（不计确认 / 推进）；`operator` 角色带 `recipient` 是运营外联 | 始终允许（关闭后只能补记它） |
| `reject` `withdraw` `expire` | 买家拒绝 / 运营淘汰 / 超时，都关闭任务 | 任务进行中；`expire` 还须已过期限 |
| `demo` | 留存 Demo 文本（`operator` 角色），带 `title` 与 `content`（纯文本，≤ 20 万字符） | 任务进行中 |

公共字段：`expected_version`（详情的 `version`，从未操作为 0）、`idempotency_key`（1–128 字符）、`operator`、`reason`（选填，登记用；`reject` 与 `withdraw` 必填）。反馈动作另有 `task_id`、`role`、`evidence_ref`（必填）、`at`（选填，缺省为提交时刻）、`by`（选填，缺省同 `operator`）、`note`。请求体多余字段一律 422。

**错误与幂等**　409 `version_conflict`（商机已是新版本，请重新读取详情）、409 `idempotency_payload_mismatch`（同键不同内容）；422 `invalid_parameter`（字段缺失或取值不合法，文案指出字段）、422 `action_not_allowed`（业务规则拒绝，文案来自既有业务层，如「粉丝兴趣请记为 reply」「报价不是有效报价：不能据此推进」）；404 `not_found`（商机、任务或 Demo 不存在，或任务不属于该商机）。同一 `idempotency_key` 且内容相同的重放返回原动作记录并标 `replayed: true`，不会再次执行。

**实现状态（发布时）**　实现已写完（`api/opportunities.py`，路由与信封在 `api/app.py`），在隔离库上经真实 HTTP 冒烟通过两条路径的「开任务 → 买家确认 → 供应商报价 → 推进」、同键重放、旧版本 409、关闭后动作禁用；自动化测试与联调实例在下文补记。契约若因测试发现的问题需要调整，会按上面的约定重新发布。

### M5-A · 契约更新 v2（替代 b880bf63…，请以本版生成类型）· ZCode GLM-5.4，2026-12-07 19:35 CST

**契约文件**　`api/openapi.json`：278206 字节，sha256 `d4fe5afb79ff761e22d75a0f5f1cd372a65b88d296163e15e71f69d5e793393c`，`export_openapi --check` 退出 0；相对 `2dc2568` 仍为只增不改（`data/ui2-m5/contract-diff-v2.txt`，退出 0，25 路径 / 122 组件不变，只多了下述字段）。openapi-typescript 7.13.0 试生成通过，无重名后缀。

**相对 v1（`b880bf63…`）的变化**——来自 B 第一段记录里提给契约的两处（按探测定位的回显、缩略图字段名），B 尚未生成类型，因此直接替代而非并存：

1. **按 Scout 定位回显范围**：`ManageOpportunitiesData` 新增 `scout_id`、`scout_name`（均为 `string | null`）。请求带 `scout_id` 时响应回显同一 `scout_id` 与该 Scout 的名称，未按 Scout 筛选时为 null——界面可据此判定「接口确实按该范围读取了」。Scout 不存在返回 422 `scout_unknown`（与 `batch_unknown` 同形），不再静默返回空列表。M3 只读接口忽略该参数的行为未改动（它不属于管理商机）。
2. **缩略图字段**：`ManageOpportunity` 新增 `thumbnail: string | null`——安全可用的缩略图，同站路径（以 `/api/` 开头）或 `data:image` 位图，没有为 null。**工作台目前没有商机的图片来源，本轮恒为 null**；字段保留是为了让界面绑定与契约一致，B 的 `thumbnailOf` 可直接对接，远程 `http(s)://` 地址服务端不会给出。

其余接口、字段、错误码与上文「契约发布」一节相同。

### M5-A · 隔离联调实例就绪（8810）· ZCode GLM-5.4，2026-12-07 20:05 CST

**地址**　`http://127.0.0.1:8810`，管理商机接口 `/api/v1/admin/opportunities`（同源页面 `/app/` 按请求从磁盘提供 `frontend/dist`，B 重新构建后无需重启；用 vite 代理时把 `/api` 指到 8810 即可）。契约仍是发布给 B 的 v2：`api/openapi.json` sha256 `d4fe5afb79ff761e22d75a0f5f1cd372a65b88d296163e15e71f69d5e793393c`，实例 `/openapi.json` 与文件逐字段相同，**无需重新生成类型**。

**能力**　`GET /api/v1/admin/capability`：可写（`write_enabled: true`），仅回放（`replay_only: true`），调度关闭（`scheduler.automatic: false`，没有后台运行；手动运行仍可用）。写入要求沿用 M4：同源 `Origin` + `X-CSRF-Token` + `Content-Type: application/json`。

**数据（全部 `data_class: simulated`，共 126 条，与运营库、8802 / 8804 / 8807 / 8943–8946 无交集）**

| 来源 | 条数 | 说明 |
|---|---|---|
| A 录制回放 · 路径采购 | 10 | 随库录制样本，**20 天前入池，观察期已满**（`progress.matured: true`） |
| B 录制回放 · 路径博主 | 6 | 随库录制样本，10 天前入池 |
| A 模拟补量 · 路径采购 | 70 | 脚本生成的合成公告，标题带「【模拟】」、买方为「模拟买方 NNN」；`min_amount 50000`，得到 通过 33 / 待核实 10 / 淘汰 27 |
| B 模拟补量 · 路径博主 | 40 | 脚本生成的合成博主候选（`@m5sim_creator_NNN`）；含授权门禁阻断与依据待核实 |

- 同一 Scout 重跑一次，另有一个「A 录制回放（副本）」用同一来源命中同一批需求：路径 A 录制的 10 条 `discovery_count: 3`、`scouts` 两个，归属首次入池的 Scout 与运行。按 Scout 分组合计 136（大于 total 126）。
- 分组计数（核对脚本跑过一次之后）：pending 15 · passed 89 · rejected 18 · verified 4。其中 1 条 verified/advanced 由核对脚本经接口写入（操作人「核对脚本」）。
- `status=passed` 的 89 条里 44 条 `open_task` 可执行；其余在详情里给出 `not_openable` 与原因（未过粗排或门禁未过），可用来验收禁用态与说明文案。

**预置的验证状态**（经既有业务层写入，先建任务后发生事件）

| 状态 | 路径 | 买方 / 标题 | status / outcome | 看点 |
|---|---|---|---|---|
| x1 | 采购 | River Clyde Homes · Water Quality Testing & Monitoring Services | verified / advanced | 已联系、观察期内确认、时限内报价与推进（`quote_bucket: success`），证据 1 条、规则决定 2 条、时间线 6 条 |
| x2 | 博主 | @sim_creator_a | verified / pending（`quoted_only`） | 已确认、仅有效报价，买家未推进 |
| x3 | 采购 | Durham County Council · Design Assistance to prepare specifications | passed / pending（任务进行中） | 无事件，可从「买家确认」开始走闭环 |
| x4 | 采购 | Cardiff and Vale UHB · Pre Vocational and Vocational Training | rejected / rejected | 买家拒绝 |
| x5 | 采购 | London Borough of Haringey · High Road West, Phase 1A | rejected / expired | 超时（期限已过） |
| x6 | 博主 | @sim_creator_b | rejected / withdrawn | 运营淘汰 |
| x7 | 采购 | East Ayrshire Council · PS-26-185 AIP Phase 2 | verified / rejected | 确认后又被买家拒绝：仍是 verified |
| x8 | 博主 | @sim_creator_e | passed / pending（任务进行中） | 留有一条 Demo，可在时间线打开查看 |

**启停与重建（都只动 `data/ui2-m5/` 下的隔离库）**

- 启动：`uv run --frozen --project api python -m api --port 8810 --legacy-url http://127.0.0.1:8945 --admin-config data/ui2-m5/admin-replay.json`（`--legacy-url` 只是 health 里的展示字符串，服务不会访问它）
- 停止：`kill $(lsof -ti tcp:8810)`
- 清空重建（会删掉实例里的全部写入，包括 B 的联调数据）：停止后 `rm -rf data/ui2-m5/isolated`，再 `uv run --frozen --project api python -m api.tests.replay_seed data/ui2-m5/isolated/wb-replay.sqlite --inputs-dir data/ui2-m5/isolated/sim`，然后启动。
- 当前进程：监听 PID 59927（启动器 PID 存于 `data/ui2-m5/server-8810.pid`），日志 `data/ui2-m5/server-8810.log`，工作台 `data/ui2-m5/isolated/wb-replay.sqlite`。

**核对**　`api/.venv/bin/python data/ui2-m5/verify-8810.py`：**44/44 通过，退出 0**（输出 `data/ui2-m5/verify-8810.txt`）。覆盖 health、契约一致与指纹、能力、126 条与三组分组口径、批次、按 Scout 定位回显、422、8 个预置状态、列表项与详情一致、跨 Scout 去重、溯源、Demo、M3 只读不受影响、4 项写保护、经接口的开任务 → 确认 → 报价 → 推进闭环、幂等重放、同键不同内容 409、旧版本 409、办结后关闭被拒、多余字段被拒。脚本每跑一次会经接口多写入 1 条 verified/advanced。

**此时点的其他状态**　后端测试 `api/tests/test_opportunities.py` 25 项、`test_openapi.py` 6 项全部通过（退出 0）。全量回归（API 全量、旧入口 3.11 / 3.14、契约增量比对、运营指纹与现有服务）与交付记录在下文补记。

### M5-A · 交接（8810 已发布；实现停止于此）· ZCode GLM-5.4，2026-12-07 20:15 CST

**状态一句话**　M5-A 的实现、契约（v2）与联调实例 8810 已就绪；API 全量与实例核对在当前修订上通过。**开工登记的 6 条完成标准里第 3 条（旧入口 3.11 / 3.14 回归）未完成**：回归已启动，按用户指令（20:15 CST）停止并交接，没有结果，不作为证据。此后本会话不再修改实现，修复审查问题与全量验证由后续会话执行。

**设置与修订标识**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`，全部改动未提交、未推送。ZCode，模型 GLM-5.4，思考强度高（会话内无法读取核实，按用户指令记录，确信度：中）。交接时各文件 sha256 前 16 位：

| 文件 | sha256 前 16 位 |
|---|---|
| `api/opportunities.py`（新） | `70c78ea4be579794` |
| `api/app.py` | `35568b88aaacc2b2` |
| `api/admin.py` | `95ee555a96a89182` |
| `api/openapi.json` | `d4fe5afb79ff761e`（完整值见「契约更新 v2」一节，278206 字节） |
| `api/tests/replay_seed.py`（新） | `4e02bedb8f96f885` |
| `api/tests/test_opportunities.py`（新） | `ed9e72532e48e83a` |
| `api/tests/test_openapi.py` | `e8718d54c3d72995` |
| `api/tests/test_admin.py` | `675ab8f6d98f99f9` |
| `pigsy_scout/validation.py` | `5a29790f244ee226` |
| `pigsy_scout/webfollow.py` | `f10ea7156eb91315` |

下表的验证证据都属于这一修订；任一文件指纹变化后须重跑受影响的检查。

**实际改动**（都在分工范围内，`frontend/` 未动）

| 文件 | 改动 |
|---|---|
| `api/opportunities.py`（新，1464 行） | 契约模型（列表项、详情、9 个动作请求、结果）与 `OpportunityCenter`：读模型、列表与分组计数、详情投影、动作提交 |
| `api/app.py`（+122） | 4 个路由（`api/app.py:1213` 起）与信封；列表的排序分页调用 M3 同一个 `_paginate` |
| `api/admin.py`（+4） | 构造 `OpportunityCenter`：与调度共用同一工作台、同一把写锁 |
| `api/openapi.json` | 重新导出；自 v2 发布后未再变化 |
| `pigsy_scout/validation.py`（14 行） | `record_event` 在调用方已开启事务时加入其中，否则自管事务；既有调用方进入时都没有开事务，走原路径 |
| `pigsy_scout/webfollow.py`（+147 / −54） | `open_validation_from_run` 拆成只读准备 `prepare_validation_from_run` 与参数推导 `_validation_open_args`（签名与分支规则不变）；事件准备抽为 `_prepare_validation_event`；新增 `record_validation_event_in_tx`；两个事务内助手自行补行工厂 |
| `api/tests/test_opportunities.py`（新，25 项） | 真实 HTTP 验收：隔离库 + 录制样本 + 标注的模拟补量，离线保护下运行 |
| `api/tests/replay_seed.py`（新） | 测试与联调共用的离线造数；`python -m api.tests.replay_seed` 只对不存在的空库造数 |
| `api/tests/test_openapi.py`、`api/tests/test_admin.py` | 管理路径 15 → 19、写操作 9 → 10；新增 M5 契约用例 |
| `.gitignore` | `/data/ui2-m5/` |

**复用与不另立口径**

- 数据范围、去重与任务绑定取自 W4 `overview_metrics`，同一份枚举供列表、分组、详情与动作校验使用；`progress` 直接调用 `metrics._evaluate_lead`。
- 可开判定只有一处：`prepare_validation_from_run` 里的 `validation.check_openable`，W4 开任务与管理接口共用。
- 动作的业务写入全部经既有业务层（`validation.open_task`、`validation.record_event`），管理接口不复制付款方核对、推进须引用有效报价、关闭规则、同 id 去重这些规则。
- 版本核对、业务写入、动作登记在同一个 `BEGIN IMMEDIATE` 事务内；幂等键在事务外预查、事务内再查一次。
- 守卫沿用 M4：回环 Host、同源 Origin、CSRF、JSON、响应脱敏；未配置管理时读写均 503。

**验证现状**（均在上述修订上执行）

| 完成标准 | 检查与命令 | 结果 |
|---|---|---|
| 1 | `uv run --frozen --project api python -m api.export_openapi --check` | 已验证：退出 0，`d4fe5afb…393c`，278206 字节 |
| 1 | `api/.venv/bin/python data/ui2-m5/contract-diff.py 2dc2568` | 已验证：退出 0，21 → 25 路径、81 → 122 组件，既有操作与组件零改动（`data/ui2-m5/contract-diff-final.txt`） |
| 2 | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | 已验证：`Ran 161 tests in 39.863s`，OK，退出 0（`data/ui2-m5/final-api.log`） |
| **3** | 旧入口 3.11：`api/.venv/bin/python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests`；3.14：`python3.14 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | **未完成**：3.11 运行到约 691 / 999 项时停止，3.14 未开始；`data/ui2-m5/final-legacy.log` 是部分输出，不作为证据 |
| 4 | 隔离联调实例 | 已登记（见「隔离联调实例就绪」与本节）；`data/ui2-m5/verify-8810.py` 44/44 通过，退出 0（`data/ui2-m5/verify-8810.txt`） |
| 5 | `shasum -c data/ui2-m5/ops-fingerprints.txt`；`lsof -nP -iTCP -sTCP:LISTEN` | 已验证（20:15）：5 个文件全 OK，`data/ops-001`、`data/ops-002` 无旁文件；8802（93499）、8804（27492）、8807（88148）、8943–8946（55202–55205）与开工时一致 |
| 6 | `git status --short`、`git rev-parse HEAD` | 已验证（20:15）：改动仅上表文件与本记录；`data/ui2-m5/` 被忽略；HEAD `2dc2568`，未提交、未推送 |

跳过与未验证：旧入口回归（原因见上）。因此「重构不改 W4 既有行为」目前只有代码审查与 API 全量支撑，没有旧入口证据，确信度：中。

`test_opportunities.py` 的 25 项覆盖：种子前提；列表 / 分组计数 / 详情同口径；8 种预置状态的状态得出；溯源与缺失标注；事务内外版本一致；重跑与跨 Scout 去重；筛选、稳定排序、越界页、与 M3 同一排序函数；响应不含本机路径；开任务（询价 / Demo 分支）与硬规则、未过粗排的拒绝；详情动作与实际提交一致；反馈前后指标（已满观察期与未满两种）；三种关闭及关闭后规则；确认后拒绝仍是 verified；幂等重放、同键不同内容 409、旧版本 409；并发（同版本两个意图只成功一个、同键双击只执行一次）；缺字段 / 多余字段 / 越权身份；Demo 留存、查看与被改动后不可打开；写保护与 415；M3 路由不受影响；未配置管理时读写均 503；业务层加入调用方事务后的原子性。

**数据来源区分**　本轮未使用任何真实数据源（实例未配置 real，`mode=real` 返回 503 `real_not_configured`）。录制样本：随库 fixtures 的路径 A 公告包（10 条）与路径 B 博主候选（6 条）。模拟补量：`replay_seed.py` 生成的合成公告与合成博主候选，标题带「【模拟】」。两者在接口里都是 `data_class: simulated`。

**8810 实例（交接时点）**

- 地址 `http://127.0.0.1:8810`，监听 PID **63686**，启动器 PID 63682（`data/ui2-m5/server-8810.pid`），20:11 CST 用上表修订重建后启动；日志 `data/ui2-m5/server-8810.log`。
- 数据与「隔离联调实例就绪」一节相同：126 条，全部 simulated；20:15 实测分组 pending 15 · passed 89 · rejected 18 · verified 4（含核对脚本经接口写入的 1 条）。预置状态 x1–x8 见该节。
- 启动：`uv run --frozen --project api python -m api --port 8810 --legacy-url http://127.0.0.1:8945 --admin-config data/ui2-m5/admin-replay.json`；停止：`kill $(lsof -ti tcp:8810)`；重建：停止后 `rm -rf data/ui2-m5/isolated`，再 `uv run --frozen --project api python -m api.tests.replay_seed data/ui2-m5/isolated/wb-replay.sqlite --inputs-dir data/ui2-m5/isolated/sim`，然后启动并跑核对脚本。
- **实现有任何改动后须重启实例**（进程加载的是启动时的代码）；核对脚本每跑一次会经接口多写入 1 条 verified / advanced，想让计数回到登记值就重建。

**待处理**（按建议顺序；均未实现）

1. **补齐完成标准第 3 条**：在当时的修订上跑旧入口 3.11 与 3.14 各一次（命令见上表），各须退出 0。`pigsy_scout/validation.py`、`webfollow.py` 有改动，这条不能省。两版各约 10 分钟，期间不要并行跑其他重任务。
2. **事务内任务绑定的修正缺专门用例**：`api/opportunities.py:720` `_bound_task_ids` 现在在全部发现线索里取首个命中（与 W4 一致），但「任务关联的线索属于被排除的其他路径」这一场景没有用例。确信度：中。
3. **三个读接口多声明 404 / 415**：`api/app.py:1214`、`1246`、`1254` 沿用 M4 的响应集合。改它会动契约，须重新导出、重新比对、登记新指纹，并通知 B 重新生成类型。
4. **跨模块引用 `FollowStore` 私有方法**：`api/opportunities.py:699`（`_enrich_task`）、`:733`（`_lead_keys_for_task`）。
5. **规模**：`_snapshot`（`:685`）每次读取全量枚举，`list`（`:941`）在分页前构建全部列表项；126 条商机、15 个任务时列表约 140 ms，万级时需要改为按键查询。
6. **历史批次快照的合成任务不在管理商机里**：W4 首页为带历史快照的运营数据合成负数 id 的任务，`_snapshot` 只收真实任务 id。按代码阅读得出，未在运营数据上验证，确信度：中。
7. **同刻归属**：两个 Scout 在同一时刻首次命中同一需求时，归属沿用 W4 的排序（观察时刻、运行 id，`pigsy_scout/webfollow.py:522`），没有改为按创建先后。
8. **范围外但相关**：`frontend/verification/m4/http_verify.py` 钉的是 M4 契约指纹 `20df4751…`，对 M5 契约会报不一致；那是 M4 修订的证据脚本。
9. 已确认不做的：W5 交接、W3 收益评估写入、核实任务处理（Q3、D6）；`thumbnail` 恒为 null；`progress` 是当前参考口径（D5）。

**本会话的初见审查已处理的 3 处**（供复核）

1. 配置里的默认报价时限，重构初稿在准备阶段就校验；重构前只在调用方没显式给值时才读取。已改回（`prepare_validation_from_run` 原样带出，校验在 `_validation_open_args`）。工作台保存配置时已强制该值在 1–8760，实际数据上触发不了。
2. 事务内任务绑定的候选线索集合对齐 W4（即上面待处理第 2 项的来源）。
3. 时间线同一时刻先业务事实（建任务、事件）后登记记录。

另外在实例上发现并修正了两处预置状态的时间不自洽（任务晚于自己的事件；事件落在观察期之外），核对脚本因此多了一项「先建任务后发生事件」。

**下一条检查**　先做待处理第 1 项（旧入口回归）；之后每改一处，重跑 `test_opportunities.py` 与 API 全量；涉及契约的改动按第 3 项的流程走；全部改完后在最终修订上重跑上表全部检查、重启或重建 8810 并跑核对脚本，再把本节的指纹与结果更新为最终值。

### M5-B · 第二段（未完成，交接）：契约 v2 绑定、管理详情与动作、拖放，及已加载页数解析修复 · ZCode GLM-5.4，2026-12-07 20:03–20:31 CST

**状态一句话**　代码已写完并通过类型检查、既有单测、lint 与构建；**管理界面的专项单测、浏览器与 HTTP 核对、与 A 的联调都还没有做**。本段不计入验收通过，只登记为「已实现、待验证」。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`。ZCode，模型 GLM-5.4（`ListModels` 显示 `[current]`），思考强度高（用户指定；会话内无法读取核实，确信度：中）。只写 `frontend/` 与本记录；未提交、未推送、未外联。契约 `api/openapi.json` 278206 字节，sha256 `d4fe5afb79ff761e22d75a0f5f1cd372a65b88d296163e15e71f69d5e793393c`，与 A 登记的 v2 一致，20:31 复核未变；`npm run gen:api` 退出 0，`src/api/schema.d.ts` sha256 `173ad0e5c78994f5e0c2100c9f0b4ca598f78a379a499b01d5def01bd54e9181`（3253 → 4980 行）。

**开工澄清**（会改变交付物，已向用户确认，均按推荐项）
1. 真实模式下实例开放管理（`capability.write_enabled`）时，列表、看板、详情改读 `/api/v1/admin/opportunities`（工作台数据）；未开放时保持 M3 只读列表不变，概览下钻的 M3 id 深链仍走 M3 详情。
2. 看板拖放采用本地预演：确认期间卡片在目标列顶部显示占位、源列暂不显示，不改查询缓存；未成功即撤掉占位回到源列原位置，成功后按服务端刷新的列表落位。

**追加的 review 项**　用户要求修复「看板第 50 页后 51 被解析器丢弃导致重置」并补覆盖、避免无界并发加载。复现：`parseLoaded` 的正则只认 1–2 位且要求数值 ≤ 50，`pending-51` 与 `pending-100` 都被丢弃，该组退回第 1 页；从界面可达（某组加载到第 50 页后仍显示「加载更多」，再点一次即写入 51）。修复：超过上限按上限截断（含超长数字串得到的非有限值）；`formatLoaded` 不再写出超过上限的值；到达上限后不再提供「加载更多」，改为说明文字。每组发出的请求数仍以 50 页为界。

**完成标准对照**（机械判定）

| 标准 | 结果 |
|---|---|
| typecheck / build / 既有单测 / lint | 达成：`npx tsc -b` 退出 0；`npm run build` 退出 0；`npx vitest run` 7 个文件 **137 项**通过（既有 135 + 新增 2），退出 0；`npx oxlint` 0 错误、10 警告（= 基线） |
| 解析修复的覆盖 | 达成：纯函数 1 项（截断、边界与非法值）加页面 1 项（地址写 `pending-999` 时该组只发出 50 次请求、无「加载更多」、其他组不受影响） |
| 新增用例覆盖管理详情、共用确认流程、失败恢复、冲突重载、成功刷新、只读无动作、按探测回显 | **未达成**：只把 3 个按探测定位的旧用例改为经管理列表读取并断言只读列表未被调用。管理详情、动作面板、拖放、冲突与成功刷新没有专项用例 |
| 隔离回放实例上的真实 HTTP 与浏览器核对 | **未执行** |
| 改动范围、不提交不推送、现有服务不变 | 本段改动仅 `frontend/` 与本记录；未提交未推送。监听前后对比：8802 / 8804 / 8807 / 8943–8946 的 PID 一致；8810 在本段中途重新出现（PID 63686，A 重建的实例），本段没有访问 |

**构建指纹（最终修订）**　`index-C__5kOBf.js` 685.63 kB（gzip 215.88 kB）sha256 `6238e126419dac2c71f1a902f57311bd2947589a5b36bff7440018554cf36e4b`；`index-t1UAF9y-.css` 66.52 kB sha256 `2349401d8f18da3b3a9d2e436c0b2cfec2d19a663b3be10a5798817289351317`。第一段的 56 项浏览器与 22 项 HTTP 证据都取自旧构建 `index-CISxtbIN.js`，**不适用于本修订**。

**实际改动**（`frontend/src`，未提交；逐文件 sha256 见 `frontend/verification/m5/seg2-fingerprints.txt`）

| 文件 | 改动 |
|---|---|
| `api/opportunity-center.ts` | 按契约 v2 重写：管理类型、`ManageActionBody` / `ManageActionDraft`、`OpportunityCenterApi`（列表 / 详情 / 提交动作 / Demo / 按探测回显）、`ACTION_STATUS`（动作去向）、`DROP_TARGETS`、`ACTION_PARTY`（买家、供应商、拒绝、超时分开标识）、`ACTION_GROUPS`、`ACTION_ROLES`、`isManageId`、`isManagePage`、`MANAGE_NOTE`；解析修复 |
| `api/live.ts` | 绑定 `opportunityCenterApi`：同一管理信封与写守卫，幂等键放请求体；CSRF token 提到模块级与 M4 共用，提交前缺失则补一次能力发现；`adminRequest` 支持中断信号 |
| `hooks.ts` | 列表与看板增加 `manage` 读取来源（查询键加范围段，管理数据与 M3 缓存不混用）；新增 `useManageOpportunityDetail`、`useDemoContent`、`useOpportunityAction`（成功写回详情缓存并让列表与计数失效；幂等键按载荷分配，同载荷重送复用）；`useAdminMutation` 增加可选成功回调 |
| `routes/opportunity-manage-detail.tsx`（新增） | 管理详情（概要、进度、筛选与规则决定、收益假设及逐项依据、验证任务、证据、时间线、缺失项、指标归因、Demo 查看）；动作区（不允许的禁用并写原因）；共用确认面板 `ActionPanel`（9 个动作的表单、必填校验、失败留面板可重试、版本冲突重新读取并提示） |
| `routes/opportunity-drawer.tsx` | 管理分支：`wbop-` 商机走管理详情与动作区；来源标识按回放 / 工作台措辞；只读标识仅在非管理时显示 |
| `routes/opportunity-board.tsx` | 管理模式下卡片可拖（只有已确认、已淘汰两列接受放下）、每张卡片带「操作」入口、拖放的占位预演；到达上限后的说明文字 |
| `routes/opportunities.tsx` | 能力发现决定数据来源；能力读取中不发列表请求，读取失败整页报错不回退；按探测定位只走管理列表并要求回显；拖放与键盘入口的状态；预演的撤销与落位 |
| `api/contract.ts`、`api/schema.d.ts` | 注释一行；生成类型 |
| `opportunity-center.test.tsx` | 接缝桩补齐；3 个按探测用例改经管理列表；新增解析修复 2 项 |

**验证命令与结果**（均在最终修订上执行，输出存 `frontend/verification/m5/seg2-final-*.txt`）
`npx tsc -b` 退出 0 · `npx vitest run` 退出 0（137 项）· `npx oxlint` 退出 0（10 警告 0 错误）· `npm run build` 退出 0。中途一次全量检查失败过：两个用例里声明了未使用的探针，typecheck 退出 2、警告 12、构建未执行；补上断言后重跑才是上面的结果。运营五文件 `shasum -c data/ui2-m5/ops-fingerprints.txt` 5 项 OK（20:31）。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「开放管理后真实模式的列表换了一份数据，用户知道吗？」* 页头来源标识随能力发现给出（回放工作台或管理工作台），抽屉写明数据类别。确信度中，未在浏览器核对。
2. *「靠 `wbop-` 前缀区分两套 id 可靠吗？」* 前缀是 A 登记的口径。前缀若变，管理商机会被当作 M3 id 去读只读详情并显示错误，不会静默显示错数据。确信度中。
3. *「时间字段发什么格式？」* `at`、`due_at` 由 `datetime-local` 经 `new Date(v).toISOString()` 发 UTC，服务端是否接受未经核对。确信度低，联调第一项。
4. *「推进时引用哪条报价、是否有效怎么知道？」* 契约的时间线条目没有结构化的报价有效性，这里按服务端写好的摘要里的「有效报价」「无效报价」判断并禁用无效项。依赖文案，确信度低；建议 A 在时间线条目补一个字段。
5. *「冲突后表单保留、版本换新，幂等键呢？」* 载荷含新版本即视为新意图换新键；内容不变重送复用原键。未验证。
6. *「预演占位会不会一直挂着？」* 各列在提交后都刷新过即撤销；刷新迟迟不返回时 8 秒兜底撤销，此时卡片按已缓存数据显示，可能与服务端不一致直到下次刷新。确信度中。
7. *「失败后占位已撤，用户在同一面板重试成功呢？」* 卡片不经占位直接出现在新列。可接受，未验证。
8. *「证据的公告地址是外链。」* 只有点击才打开，页面不自动请求；联调时不点。是否保留外链请 Codex 定。确信度中。
9. *「分组计数端点为什么没用？」* 总数仍取各列首屏响应，与列表天然一致；`group_by=status` 留作联调时的对账口径。未改数据流，请 Codex 确认是否要求改用。确信度中。

**受阻与跳过**（均不计入通过）
- **跳过**：管理界面的专项单测。本段新代码只经过类型检查与 lint，运行时行为没有任何自动化证据。
- **跳过**：新构建上的浏览器复核（含第一段 56 项的回归）、自建隔离实例上的 HTTP 核对。
- **受阻**：与 A 的联调。8810 已重新监听，等 A 确认后再用；联调只做只读核对，写入只在自建的临时库里做。
- **说明**：A 的 `pigsy_scout/validation.py`（角色规则，253–261 行）与 `api/opportunities.py`（动作允许条件、事件映射）只读参考过，用于确定各动作的角色选项。

**遗留与建议（未实现）**
- 构建产物 685.63 kB（第一段 656.79 kB），继续超过 500 kB 提示线。
- 第一段提给 Codex 的三个设计选择仍未裁定，本段沿用。
- 列表视图没有逐行动作入口，动作只在抽屉与看板卡片上；窄屏靠卡片上的「操作」。请 Codex 确认是否足够。

**下一条检查**（新对话从本记录恢复）
1. 补管理界面专项单测：只读实例不发管理请求且无动作；能力读取失败整页报错；管理详情字段与缺失标注；动作区禁用并写原因；提交成功后列表、计数与详情刷新；网络失败重送复用同一幂等键；409 重新读取并提示、换新键；拖放后占位、失败回到原位、成功落位；键盘入口与拖放打开同一面板；Demo 按纯文本显示。
2. 自建隔离实例（独立端口与临时库，参照 `data/ui2-m5/admin-replay.json` 的 `replay_only=true`）做 HTTP 核对：列表与 `group_by=status` 的各组总数对账、按探测回显、9 个动作的成功与失败、409、时间字段格式。先确认时间格式与报价有效性这两处低确信项。
3. 在新构建上重跑 `frontend/verification/m5/http_verify.py` 与 `browser_verify.mjs`，再补管理模式的浏览器项与截图。
4. A 确认后联调 8810，按同一最终修订重录源码、契约与构建指纹。

未提交、未推送。对话已达交接线。

### M5-A · 复审修复 A2：任务归属复核与 Demo 文件收尾（最终修订；A 的 6 条完成标准在此修订上全部重跑通过）· ZCode GLM-5.4，2026-12-07 20:05–20:58 CST

**状态一句话**　P1、P2 已修复，新增 7 个用例先在修复前失败、修复后通过；契约未变（B 不需要重新生成类型）；A 交接时未完成的完成标准第 3 条已补齐（旧入口 3.11 与 3.14 各 999 项通过、退出 0），A 的 6 条完成标准在本修订上全部达成；8810 已在本修订上重建并通过核对，**B 可以联调**。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（`git rev-parse` 核对），全部改动未提交、未推送。ZCode，模型 GLM-5.4（运行环境给出的模型标识），思考强度高（用户指定；会话内无法读取核实，确信度：中）。只改 `api/opportunities.py`、`api/tests/test_opportunities.py` 与本记录；未改 `pigsy_scout/`、`frontend/`。未外联：测试、契约导出与实例核对都在离线守卫或回环地址下进行，`uv` 一律加 `UV_OFFLINE=1`。起点核对：开工时未改动的 8 个文件（`app.py` `35568b88aaacc2b2`、`admin.py` `95ee555a96a89182`、`openapi.json` `d4fe5afb79ff761e`、`replay_seed.py` `4e02bedb8f96f885`、`test_openapi.py` `e8718d54c3d72995`、`test_admin.py` `675ab8f6d98f99f9`、`validation.py` `5a29790f244ee226`、`webfollow.py` `f10ea7156eb91315`）的 sha256 前 16 位与 A 交接表逐一相同。

**最终修订指纹**（sha256 前 16 位；全值 `data/ui2-m5/a2/fingerprints-final.txt`）

| 文件 | sha256 前 16 位 | 相对 A 交接 |
|---|---|---|
| `api/opportunities.py` | `ab186022df1dce05`（1535 行） | **改**（本轮） |
| `api/tests/test_opportunities.py` | `cd1896c2ff2e174e`（1199 行，32 项） | **改**（本轮，25 → 32 项） |
| `api/openapi.json` | `d4fe5afb79ff761e`（完整值见「契约更新 v2」，278206 字节） | 未变 |
| `api/app.py`、`api/admin.py`、`api/tests/replay_seed.py`、`test_openapi.py`、`test_admin.py`、`pigsy_scout/validation.py`、`pigsy_scout/webfollow.py` | 同上方「设置」一行 | 未变 |

**复审问题与修复**（都在 `api/opportunities.py` 的 `OpportunityCenter`）

1. **P1 · 归属**。原 `_plan` 用 `snap.tasks.get(task_id)` 在全库任务里取任务，没有核对它属于 URL 里的商机：别的商机的 `task_id` 照收，事件写进对方的任务，`demo` 还会把文件写进对方任务的目录。现在核对两次，都要求「按绑定属于本商机」且「数据类一致」，不符一律 404 `not_found`（沿用已发布契约的文案与错误码）：
   - 落盘前（`_plan`，读取快照时）：`_check_binding(task, row["data_class"], self._task_ids(row))`。此后到进事务之前的准备不写库、不写文件。
   - 事务内（`BEGIN IMMEDIATE` 之后、版本核对之前）：`_bound_now` 用既有 `_bound_task_ids` 按当前绑定重算，再过一次 `_check_binding`。`_version_in` 复用这份结果，算法未变。
2. **P2 · Demo 文件**。原来文件在事务外先落盘，过期版本、业务层拒绝、回滚都会留下未被引用的文件。现在落盘挪进写事务，放在归属与版本核对之后、登记事件之前（`_save_demo`）——过期版本与归属不符的请求根本不写文件；此后的失败（业务层拒绝、动作登记或提交失败）由 `_discard_demo` 收尾：另开一个 `BEGIN IMMEDIATE`，确认没有任何验证事件引用该路径才删。同任务同内容共用一个文件（按内容指纹命名），被既存事件引用的保留。
3. **顺查 · webfollow 默认报价时限重复校验**：结论是**不重复，未改**。开任务的报价时限在 webfollow 内只有 `_validation_open_args` 一处范围校验（`pigsy_scout/webfollow.py:826-832`），显式值与配置默认值走同一个判断；`prepare_validation_from_run` 只原样带出配置值不校验（`:789-790`）；旧入口 `open_validation_from_run` 只调它一次；`validation.open_task` 只存不校验。与 HEAD 逐句对照是同一段表达式换了位置，行为等价。默认值到达 webfollow 之前已由 `config.py:237` 与 `workbench.py:932-938` 各校验一次，属先于 M5 的分层冗余。批次复盘用的 `quote_hours` 是另一个参数，webfollow 内只在 `_evaluate_multi_cohort_creator` 入口校验一次，HEAD 即如此。依据是代码阅读与 `git diff`，没有加用例，确信度：高。

**默认决定（可退回）**

- **A2-D1** 归属不符统一返回 404 `not_found`，事务内的复核排在版本核对之前。理由：归属是「能不能写这个任务」的前提，应独立成立；版本相等不代表任务仍属于本商机。契约文本已写明「任务不属于该商机」为 404，所以不需要改契约。
- **A2-D2** 把落盘挪进事务，而不是保持「事务外先落盘、失败后补清理」。理由：后一种做法下，清理与并发请求的落盘有竞态——另一个请求发现文件已存在而不重写，本请求的清理却把它删了，前者随后提交的事件就指向已删文件。落盘进写事务后，两者被同一把写锁串行。
- **A2-D3** 被拒的请求不占幂等键（原行为），补了断言：越权请求被拒后，同一个键仍可用于合法请求。

**新增用例**（7 项，`api/tests/test_opportunities.py`；真实 HTTP、隔离临时库、离线守卫下；修复前基线 `data/ui2-m5/a2/new-tests-before.log`：`Ran 7 tests`，`FAILED (failures=7, errors=7)`，退出 1）

| 用例 | 钉住的行为 | 修复前的表现 |
|---|---|---|
| `test_feedback_naming_another_opportunities_task_is_refused_without_writing` | 拿别的商机的任务提交 reply / quote / demo：404；对方任务的事件数、Demo 文件、两边版本与动作登记数不变；不占幂等键 | `reply` 返回 200（事件写进对方任务），`demo` 把文件写进对方任务目录 |
| `test_feedback_cannot_reach_a_task_of_another_data_class`（`CrossDataClassTest`） | simulated 与 operational 商机各有一条任务，互相提交 reply / demo：404 且无写入；写自己数据类内的任务照常 200 | 四个子用例全部 200 |
| `test_task_ownership_is_rechecked_inside_the_write_transaction` | 快照之后、进事务之前把任务改挂到别的线索：事务内复核后 404，无事件、无文件、无登记 | 409，且留下文件 |
| `test_ownership_check_accepts_exactly_the_tasks_the_detail_shows` | 防误伤：每条有任务的商机，快照绑定与事务内当前绑定一致，详情列出的任务都通过核对 | —（新口径） |
| `test_stale_version_demo_is_refused_before_any_file_is_written` | 过期版本上的 demo：409，且没有发生任何落盘 | 文件落盘后遗留 |
| `test_demo_file_of_a_refused_feedback_is_removed_unless_an_event_shares_it` | 任务关闭后的 demo（业务层在事务内拒绝）：422；新内容的文件被清掉，与既存事件同内容的文件保留且仍可打开 | 两个文件都遗留 |
| `test_rollback_after_the_demo_event_leaves_no_file_and_no_event` | Demo 事件写入后动作登记失败（测试注入触发器）：整体回滚，无事件、无文件、无登记 | 文件遗留 |

`CrossDataClassTest` 的造数：把 `replay_seed.py` 生成的合成博主候选另存一份，只把 `data_class` 改标为 operational，内容仍是合成的，只在临时目录与临时库。回放模式会阻断 operational 的博主输入，所以这个类用 `replay_only=false` 的配置，只跑本地文件来源，不调度。

**完成标准对照**（机械判定；除「修复前基线」外均在最终修订上执行，输出在 `data/ui2-m5/a2/`）

| 标准 | 命令 | 结果 |
|---|---|---|
| 1 契约 | `uv run --frozen --project api python -m api.export_openapi --check`；`api/.venv/bin/python data/ui2-m5/contract-diff.py 2dc2568` | 已验证：退出 0，`d4fe5afb…393c`，278206 字节（`contract-check.log`）；增量比对退出 0，21 → 25 路径、81 → 122 组件，只增不改（`contract-diff-final.txt`） |
| 2 全量 API | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | 已验证：`Ran 168 tests in 49.257s`，OK，退出 0（A 的 161 + 新增 7；`api-full-final.log`），无外联拦截 |
| 3 旧入口 3.11 | `api/.venv/bin/python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | 已验证：`Ran 999 tests in 653.017s`，OK，退出 0（解释器 3.11.15；`legacy-3.11.log`），无外联拦截 |
| 3 旧入口 3.14 | `python3.14 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | 已验证：`Ran 999 tests in 599.999s`，OK，退出 0（解释器 3.14.4；`legacy-3.14.log`），无外联拦截。两版顺序运行（20:34–20:54），期间只做了写本记录等轻量操作；跑完后 10 个文件的指纹与上表相同（`fingerprints-after-legacy.txt`） |
| 4 隔离实例 | 重建后 `api/.venv/bin/python data/ui2-m5/verify-8810.py` | 已验证：**44/44 通过，退出 0**（`a2/verify-8810.txt`） |
| 5 运营与现有服务 | `shasum -c data/ui2-m5/ops-fingerprints.txt`；`lsof -nP -iTCP -sTCP:LISTEN` | 已验证（20:34–20:35 与 20:56 两次核对，结果相同）：5 个文件全 OK、退出 0（`a2/ops-fingerprints-check.txt`、`a2/ops-fingerprints-final.txt`），`data/ops-001`、`data/ops-002` 无 `-wal` / `-shm` / `-journal`；8802（93499）、8804（27492）、8807（88148）、8943–8946（55202–55205）与开工时一致（`a2/listeners-after.txt`、`a2/listeners-final.txt`） |
| 6 范围 | `git status --short`、`git rev-parse HEAD` | 已验证：本轮改动只有上表两个文件与本记录；`data/ui2-m5/` 被忽略；HEAD `2dc2568`，未提交、未推送 |

**8810 刷新（含一次操作失误）**

- 结果：`http://127.0.0.1:8810`，监听 PID **71586**（启动器 71583，`data/ui2-m5/server-8810.pid`），20:33:57 CST 在最终修订上干净重建后启动；日志 `data/ui2-m5/server-8810.log`。核对 44/44 通过；之后实测共 126 条，全部 simulated，pending 15 · passed 89 · rejected 18 · verified 4，与「隔离联调实例就绪」登记值相同；Demo 目录只有预置的那一个文件。启动、停止、重建命令不变。进程启动（20:33:57）晚于本轮两个文件的最后修改（`api/opportunities.py` 20:28:36、`api/tests/test_opportunities.py` 20:22:12），加载的是最终修订；实例 `/openapi.json` 与契约文件逐字段相同（核对脚本的一项）。
- 刷新前只读查库：库内只有 A 的种子（「联调种子」，20:11:15）与 A 核对脚本的 4 条写入（「核对脚本」，20:11:33–34），没有任何 B 的数据；B 第二段记录也写明没有访问 8810。
- **失误**：第一次刷新时停止命令没有生效——`kill` 收到的 pid 带了尾随空格（zsh 不对未加引号的变量分词），报 `illegal pid`；而我没有把清空重建做成以停止成功为前提，清空与重新造数就在旧进程 63686 仍在运行时执行了。此后约半分钟（20:33，从旧库文件被删除到旧进程退出）旧进程继续以旧代码监听 8810，占用的是已删除的旧库文件。处理：随即用 `kill 63686` 正确停止（进程与启动器均退出、8810 无监听），然后在无进程运行的状态下把清空重建整套重做了一遍，20:33:57 启动，上面的结果全部来自这次重做。影响只在隔离实例；其他服务与运营库未受牵连（见完成标准 5）。访问日志未开启，无法从日志证明这半分钟内没有请求。
- 8810 上只跑了 A 的核对脚本，没有为 P1 / P2 另做写入实测，以保持登记的计数；这两项的真实 HTTP 证据来自上面的测试（真实 uvicorn + 回环 HTTP）。在 8810 上做过写入之后要回到登记值，按 A 登记的步骤重建。

**给 B 的联调提示**（只读核实，未改代码）　B 第二段初见审查第 3 项问服务端是否接受浏览器写法的时间：`2026-12-08T04:00:00.000Z`（带毫秒、Z）在 `rules.parse_utc_timestamp`、`webfollow._fmt_utc`、`validation._parse_utc` 三个入口都能解析。只核实了解析层，没有做端到端提交。第 4 项（时间线条目补报价有效性的结构化字段）要改契约，未做，请 Codex 裁定。

**数据来源区分**　真实数据源：无。录制样本：随库 fixtures 的路径 A 公告包与路径 B 博主候选（只读使用）。模拟：`replay_seed.py` 生成的合成数据，以及 `CrossDataClassTest` 里改标为 operational 的合成副本（仅临时库）。测试与核对脚本里的买家、供应商、博主均为虚构。

**初见审查**（多疑的资深工程师可能提出的反驳）

1. *「绑定一变版本就对不上，409 已经拦住了，事务内何必再核归属？」* 版本相等不代表任务仍属于本商机（同时少一个任务、多一条事件，数字可以凑平）；归属是能否写这个任务的前提，所以单独成立、排在版本核对之前，并用 404 而不是 409。确信度高。
2. *「清理会不会删掉别的请求刚提交引用的文件？」* 管理接口的 Demo 落盘都在各自的写事务内；收尾的查引用与删文件在同一个 `BEGIN IMMEDIATE` 里，与它们串行：对方已提交就能查到事件、不删；对方排在后面，进事务时文件已不在，会重新落盘。旧 W4 入口的上传在事务外落盘，但它登记事件时在写锁内读文件算指纹，文件已被删会得到「Demo 文件读不了」的拒绝，不会留下指向已删文件的事件；代价是极小概率的一次上传失败重试。确信度中（按代码推理，没有并发实测）。
3. *「`_discard_demo` 把异常吞了？」* 收尾是尽力而为：出错时不删文件、不改写原本的拒绝结果，最坏是多一个未被引用的文件，不比修复前差。读不懂的事件 payload 按「可能被引用」处理。api/ 没有日志设施，收尾失败无处记录，列为建议。确信度高。
4. *「文件 I/O 进了写锁，占锁多久？」* Demo 文本上限 20 万字符（UTF-8 至多约 800 KB），一次写盘，可忽略。确信度高。
5. *「过期版本用例断言『一个文件都没写』，是不是把实现钉死了？」* 有意为之：这是「不留孤儿文件」最强的形式。将来若改成先写后清，这条用例要同步修改，届时应保留「目录里没有遗留文件」的断言。确信度高。
6. *「把合成数据改标成 operational，算不算造了运营数据？」* 不算：内容仍是合成的，只改标签，只在临时目录与临时库，用完即删。确信度高。
7. *「新用例依赖私有方法（`_bound_now`、`_check_binding`）？」* 是，绑定一致性用例直接比较快照绑定与事务内绑定，这两个是仅有的入口；没有把对私有方法的引用扩大到生产代码。确信度高。
8. *「旧入口回归的证据覆盖了谁？」* 覆盖 A 对 `pigsy_scout/validation.py`、`webfollow.py` 的改动；本轮没有改 `pigsy_scout/`。确信度高。

**限制与遗留**（均未实现）

- 进程在「Demo 落盘之后、提交之前」被强杀（`kill -9`、断电）仍会留下未被引用的文件；没有启动时的扫描清理。
- 收尾失败没有日志（审查 3）。
- A 交接「待处理」第 2–9 项本轮未动。其中第 2 项（任务关联的线索属于被排除的其他路径）与 P1 相关，仍缺用例。
- `_snapshot` 仍是全量枚举（A 待处理第 5 项），P1 没有加重：事务内绑定每请求算一次（原来版本核对也要算一次）。

**下一条检查**

1. B 在 8810（最终修订，指纹见上表）联调；做完写入后按 A 登记的步骤重建以回到登记计数。
2. Codex 终审本节与 A 交接节，并裁定 B 提出的契约项（时间线条目的报价有效性字段）。
3. 本节的指纹、结果与限制已是最终值；此后任一文件指纹变化，须重跑受影响的检查并重启或重建 8810。

### M5-B · 第三段：时间与报价裁定落地、「在列表继续」、管理界面专项单测，及四处缺陷修复 · ZCode GLM-5.4，2026-12-07 20:35–21:06 CST

**状态一句话**　交接第 1 项（管理界面专项单测）已补完，三条 Codex 裁定已落地；专项用例暴露并修复了 3 处缺陷，另修正 1 处第二段遗留的类型错误。typecheck、全量单测、lint、构建均在最终修订上通过。浏览器与 HTTP 核对（交接第 2–4 项）属 C，本段未执行，不计入通过。本节追加时上方已有 A 的「复审修复 A2」一节（20:57），其结论与本节一致：契约未变，B 无需重新生成类型。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（`git rev-parse` 核对，与 `origin/main` 一致）。ZCode，模型 GLM-5.4（`ListModels` 显示 `[current]`），思考强度高（用户指定；会话内无法读取核实，该模型级别为 low / high / max、默认 max，确信度：中）。只写 `frontend/` 与本记录；未提交、未推送、未外联。本段没有访问、启停任何服务（含 8810 / 8818 / 8819），只执行过一次离线纯函数调用（`api/.venv/bin/python -B`，不连库不联网）。契约未变：`api/openapi.json` sha256 `d4fe5afb79ff761e…793393c`（278206 字节），`frontend/src/api/schema.d.ts` `173ad0e5…`，与第二段一致。

**完成标准对照**（动手前登记，机械判定，均在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 `npm run typecheck` 退出 0；`npx vitest run` 退出 0 且既有 137 项不回退；`npx oxlint` 0 错误、警告 ≤ 10；`npm run build` 退出 0 | 达成：typecheck 0；**8 个文件 156 项**通过（137 + 新增 19）；oxlint 0 错误、10 警告（= 基线）；build 0 |
| 2 「在列表继续」：到达上限且有剩余页的组显示入口，点击后去掉 `view`、`status=<该组>`、`page=51`，其余条件逐项保留；纯函数与页面各有用例 | 达成：`opportunity-center.test.tsx` 新增 2 项 |
| 3 三个时间字段按北京时间换算成 UTC 发送，`valid_until` 为时间选择器，有用例钉住 | 达成：纯函数 1 项 + 表单 1 项 |
| 4 最终构建指纹与源码指纹写入本记录 | 达成（见下） |
| 5 改动仅 `frontend/` 与本记录；不提交不推送不外联；现有服务 PID 前后一致 | 达成，一处例外如实登记：8802 / 8804 / 8807 / 8810 / 8943–8946 的 PID 前后一致；**8818、8819 的 PID 由 73598 / 73599 变为 80918 / 80919**，不是本会话的操作（未访问、未启停），应是 C 重建了自己的实例 |

**已登记的裁定**　Codex：列表不加入口，抽屉与卡片动作足够；保留当前排序入口、默认列表与可访问名称；50 页后仍截断，但须提供访问剩余项的入口。用户：时间输入按北京时间；`valid_until` 改为时间选择器；报价不按摘要文案判断、不预选（契约 v2 不改）。

**时间语义（已核实）**
- **格式一致，已验证**：前端发 `toISOString()` 的 `2026-12-07T04:00:00.000Z`；服务端 `rules.parse_evaluated_at`（`pigsy_scout/rules.py:138`，正则 `_AWARE_DT_RE` 在 `:32`）接受并规范为 `2026-12-07T04:00:00Z`，不带时区的 `2026-12-07T12:00`、`2026-12-07`、`2026-12-07 12:00:00` 均被拒。命令与退出值见下表。`due_at` 走 `webfollow._fmt_utc`（`webfollow.py:166`），同一条解析路径。确信度：高（格式）；端到端 HTTP 属 C 的第 2 项，与 A「给 B 的联调提示」一致。
- **时区口径**：原实现 `new Date(raw)` 把时间选择器的值按浏览器时区解释，与页面「时间均为北京时间」及 `formatBeijing` 不一致。现由 `beijingToIso` 固定按 UTC+8 换算，不随浏览器时区变化；三个时间字段的提示写明北京时间。
- **`valid_until`**：原为文本框、原样发送，而服务端要求带时区的 ISO 8601 且须晚于报价时刻（`validation.py:293-300`），否则 422。现为时间选择器。

**报价语义（已核实，并按裁定改写）**
- 有效性只有一个来源：`validation.derive` → `quote_gaps`（`validation.py:504`）；时间线摘要在 `api/opportunities.py:1190` 写成「有效报价」或「无效报价：缺口」。原实现按摘要任意位置 `includes` 这两个词判断并禁用，依赖文案：供应商名、规格、交付条件是人工文本，含「无效报价」四字时有效报价会被误禁。
- **现实现**：选项只列同一任务的报价（时间线顺序），标签是服务端原摘要，不预选（占位项「请选择要引用的报价」），不禁用不改写，下方提示「能否据此推进由服务端在提交时校验，不能推进时会说明原因」。
- 供联验参考的服务端口径：未推进时按读取时刻判是否过期，提交时按推进动作自己的 `at` 判（`validation.py:634`）；有效报价须规格与买家确认完全相同、数量相等或范围覆盖、有单价 / 币种 / 交付条件、不早于确认、未过期；数量与数量范围只能给其一（`validation.py:277-281`）；角色选项与 `validation.py:30-38, 253-262` 一致。

**修复的缺陷**（前三处由本段专项用例先复现、修复后通过；第四处为类型错误）
1. **成功提交后抽屉崩**：`hooks.ts` 的 `useOpportunityAction` 把提交响应整份写进详情缓存，而响应是 `{data: {action, opportunity}, meta}`，详情缓存期望 `{data: <详情>, meta}`。提交成功后 `current.actions` 为 undefined，抛 `Cannot read properties of undefined (reading 'filter')`，详情查询又不在失效范围内，不会自行恢复。第二段记录的「成功写回详情缓存」实际不成立；`setQueryData` 的键是不带类型的数组，类型检查发现不了。修复：写入响应里的 `opportunity`。修复前 5 条用例因此失败。
2. **拖放后「返回」关不掉面板**：目标列只有一个候选动作时面板自动选中它（`opportunity-drawer.tsx` 的 `chosen`），「返回」只清掉手动选择，面板立刻重现；动作不可执行时那个只有「返回」的面板同样退不出去。修复：面板关闭时由页面放下拖放目标（抽屉新增 `onPanelClose`）。反向核对：去掉修复后拖放 / 键盘 3 条用例全部失败（`expected <section> to be null`），恢复后文件逐字节一致。
3. **拖进空列时没有占位**：列为空时直接渲染「暂无」，占位写在列表分支里（`opportunity-board.tsx` 的列渲染）。把第一张卡拖进空的「已确认」或「已淘汰」列时，源列隐藏了卡片、目标列只显示「暂无」。修复：有卡片待确认移入时走列表分支。修复前用例失败于 `expected null not to be null`。
4. **第二段修订上类型检查不通过**：`opportunities.tsx` 给看板的 `moving` 传 `done`，看板的属性类型没有声明它，列组件又要求它；`tsc -b` 退出 2。与第二段 20:31 的指纹逐文件比对，只有本段改的文件不同，所以这两处在该段登记的修订上就存在，与该段「`npx tsc -b` 退出 0」不符。修复：按页面与列组件的实际用法给看板的 `moving` 加上 `done: boolean`（只改类型）。第二段的构建 `index-C__5kOBf.js` 产自哪个修订，本段无法确认。

**实际改动**（`frontend/src`，未提交；逐文件 sha256 见 `frontend/verification/m5/seg3-fingerprints.txt`）

| 文件 | 改动 |
|---|---|
| `lib/utils.ts` | 新增 `beijingToIso`：北京时间墙钟值 → UTC ISO，`formatBeijing` 的逆运算 |
| `api/opportunity-center.ts` | 新增 `continueInList(params, status)`：去掉 `view`、写入该组 `status` 与 `page = 上限 + 1`，其余参数原样带走，不改传入的地址 |
| `routes/opportunity-manage-detail.tsx` | 时间字段经 `beijingToIso` 发送并注明北京时间；`valid_until` 改为时间选择器；`quoteOptions` 只给原摘要；`FieldDef.placeholder`；`defaults` 不再预选报价 |
| `routes/opportunity-board.tsx` | 新增 `continueTo`，到达上限后给出「在列表继续」链接；空列也显示占位；`moving` 类型补 `done` |
| `routes/opportunities.tsx` | 传入 `continueTo`；`onPanelClose` |
| `routes/opportunity-drawer.tsx` | `ActionPanel` 关闭时调用 `onPanelClose` |
| `hooks.ts` | `useOpportunityAction` 成功后写入 `result.data.opportunity` |
| `opportunity-center.test.tsx` | 上限提示的断言随文案更新；新增 2 项（纯函数、页面） |
| `opportunity-manage.test.tsx`（新增 17 项） | 见下 |

**测试覆盖**（`opportunity-manage.test.tsx` 17 项，全部为本文件合成桩：内存里的商机、详情与提交结果；不含真实、演示服务或回放数据）
数据来源 3：未开放管理时保持只读列表、不发管理请求、抽屉只读无动作、看板不可拖无操作；能力读取失败整页报错且不回退、重试后才读管理商机；开放管理后改读管理商机。详情与动作区 2：详情字段与缺失标注、管理商机只走管理详情；动作区禁用并写原因、点了不开面板、分组顺序固定。提交 5：成功后详情版本前进、列表重新读取、面板关闭并提示；必填留空不提交并逐项提示；网络失败留面板保内容、重送同一幂等键；409 重新读取并提示、表单保留、按新版本换新键；422 原因留在面板、不算已登记。拖放与键盘 3：空列占位、返回回原位、失败回原位、同面板重试成功直接落位（即第二段审查第 7 条，本次有了证据）；新拖放成功先显示「已提交」、各列刷新完才落位、两列计数更新；键盘入口与拖放打开同一面板且字段一致、拖到无可用动作的列时面板说明原因。Demo、时间与报价 4：Demo 按纯文本显示且点开才读取；`beijingToIso`；时间选择器与发出的形状（`at`、`valid_until`、`due_at`）；报价选项不预选、不按文案禁用、留空不提交、422 后换一条用新键。

**验证命令与结果**（均在最终修订上执行；输出存 `frontend/verification/m5/seg3-*.txt`）

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型 | `npm run typecheck` | 退出 0 |
| 单测 | `npx vitest run` | 8 个文件 156 项通过，退出 0；控制台输出 3 段均来自既有 `manage.test.tsx`（M4），新增用例无输出 |
| lint | `npx oxlint` | 0 错误、10 警告（= 基线），退出 0 |
| 构建 | `npm run build` | 退出 0 |
| 时间格式（离线） | `api/.venv/bin/python -B -c "…rules.parse_evaluated_at('2026-12-07T04:00:00.000Z')…"` | 接受并规范为 `2026-12-07T04:00:00+00:00`，三种不带时区的写法被拒，退出 0 |
| 反向核对（缺陷 2） | 临时去掉 `onPanelClose` 后 `npx vitest run src/opportunity-manage.test.tsx -t "拖放与键盘入口"` | 3 项失败、退出 1；恢复后通过 |

**构建指纹（最终修订）**　`index-Cmbab0gG.js` 686.47 kB（gzip 216.21 kB，686477 字节）sha256 `433b09116f6ff57427bf9184089ba06863a3a74af6c40dfc4423ecaf10ebc56b`；`index-D7X3Ll8X.css` 66.56 kB（66561 字节）sha256 `779c9f280534b06d0e4c885b146fa6fdd4bf2e1a5695c18d9bf608a3873f6c44`；`boar-Be2jxIXl.png` sha256 `dbc7f125…3114aa7`（未变）。8810 的 `/app/` 按请求读磁盘上的 `frontend/dist`，C 可直接用，无需重启。

**证据位置**（`frontend/verification/m5/`，被忽略，只留本机）　`seg3-typecheck.txt`、`seg3-vitest.txt`、`seg3-oxlint.txt`、`seg3-build.txt`、`seg3-build-fingerprint.txt`、`seg3-fingerprints.txt`、`seg3-listeners-before.txt`、`seg3-listeners-after.txt`。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「换了时区换算，原有行为算不算被改掉？」* 是用户裁定的口径变更。浏览器设成北京时间时新旧结果相同；不是时，新实现才与页面展示一致。确信度高。
2. *「不预选报价会不会多一步？」* 会，这是裁定的取舍：界面不再知道哪条有效，预选等于替填写人猜。留空提交会提示必填。确信度高。
3. *「选了报价之后占位项消失，改不回未选。」* 是。该项必填，改回去也没有意义。确信度高。
4. *「`beijingToIso` 收到不合法的值会抛错。」* 会（`toISOString` 对无效日期抛 RangeError）。只有时间选择器能给值，浏览器不会给出不合法的墙钟串；留空不换算。与改动前同一失败面，未加防护。确信度中。
5. *「`continueInList` 把 `loaded` 与 `selected` 也带过去了。」* 是，与既有的视图切换同一规则（`KEEPS_LOADED`）：切回看板仍还原 50 页，入口再次出现，可以循环使用。确信度高。
6. *「第 51 页与看板已加载的最后一页连得上吗？」* 连得上：列表与看板该组同一接口、同一筛选排序与每页条数，用例断言了两次查询的条件一致。服务端稳定排序属 A 的契约，未在本段复验。确信度中。
7. *「页头的来源标识改了吗？」* 没改。它在 mock 传输下固定显示「真实数据 · 未配置」，`回放工作台 · 隔离测试` 字样只有 live 传输才出现，单测覆盖不到，属 C 的浏览器项。抽屉里的来源标识有用例。
8. *「三条用例能证明修复，会不会是凑出来的？」* 缺陷 1、3 是先看到失败再修；缺陷 2 修复在先，所以补了反向核对。缺陷 4 由类型检查本身证明。确信度高。

**受阻与跳过**（均不计入通过）
- **跳过**（属 C）：新构建上的浏览器复核、隔离实例的 HTTP 核对（9 个动作的成功与失败、409、时间格式的端到端）、截图、与 A 的联调。
- **说明**：本段未使用任何真实数据源，也未访问 8810 上的回放工作台。旧入口回归已由 A 在「复审修复 A2」补齐，不属于本段。

**遗留与建议（未实现）**
- 提交被服务端按业务规则拒绝（422）后，面板仍提示「可以直接再次提交：内容不变时服务端按幂等键返回原记录」——这句话只适用于网络失败，对 422 有误导。建议按错误类型区分。
- 报价表单里「数量」「数量下限」「数量上限」可同时填写，都填时服务端 422 并说明；建议做成互斥输入。
- 确认面板标题对「供应商报价」显示为「供应商报价」加同文案徽标，看着重复（`ACTION_PARTY` 与动作标签同名）。
- 多条报价摘要完全相同时，下拉选项无法区分（裁定是展示原摘要，未加时间）。
- 既有 `manage.test.tsx`（M4）的控制台告警 3 处：渲染期间更新别处组件、列表缺 `key`、`<td>` 直接放在 `<tbody>` 下。不属于 M5，未动。
- 构建产物 686.47 kB，继续超过 500 kB 提示线。
- 第二段的验证证据与 20:31 指纹是否属于同一修订，请 Codex 复核（见缺陷 4）。

**下一条检查**
1. C：在构建 `index-Cmbab0gG.js` 上做 HTTP 与浏览器核对；时间字段的端到端形状与「引用的报价」被服务端拒绝后的文案是本段确信度最低的两处，建议先做。
2. 请 Codex 复核四处缺陷修复，特别是缺陷 4 牵涉的第二段证据归属。
3. 任一源文件指纹变化后，重跑上表全部检查并更新构建指纹。

未提交、未推送。本段对话已接近约定的交接线，后续请在新的对话从本记录恢复。

### M5-C · 联合验收第一轮（交接项 2、3 已验证；管理界面浏览器核对未完成，交接）· ZCode GLM-5.4，2026-12-07 20:35–21:08 CST

**状态一句话**　第二段交接「下一条检查」的第 2 项（自建隔离实例的 HTTP 核对）与第 3 项（新构建上重跑既有两份只读回归）已在快照修订上验证：HTTP 112 项里 111 通过，唯一失败是后端与契约的出入（发现 ①）；只读回归 22/22 与 56/56。**管理界面的浏览器核对（拖动、键盘、失败回滚、截图）没有完成**，只做了探针，不计入通过；探针发现管理态看板的卡片溢出列宽并互相遮挡（发现 ⑤，前端）。第 4 项（8810 联调、最终指纹复测）未开始。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（改动均未提交）。ZCode，模型 GLM-5.4（运行环境给出的模型标识），思考强度高（用户指定；会话内无法读取核实，确信度：中）。写入范围：`frontend/verification/m5/`、`frontend/screenshots/m5/m5c-readonly/` 与 `m5c-manage/`（都在 `frontend/.gitignore` 忽略目录内，只留本机）、本记录；自建实例、临时库与探针在 `/tmp/pigsy-m5c/`。未提交、未推送、未外联（脚本与浏览器只访问 127.0.0.1 的 8818 / 8819）；未改 `frontend/src`、`api/`、`pigsy_scout/`。

**被测修订（20:38 CST 快照）**　后端与构建产物先快照到 `/tmp/pigsy-m5c/` 再运行，导入路径确认解析到快照目录。后端 `.py` 清单 sha256 `3b0e17b0ae183be7…`（`frontend/verification/m5/m5c-base-manifest.txt`）；`api/opportunities.py` `ab186022df1dce05`、`api/tests/test_opportunities.py` `cd1896c2ff2e174e`、`api/openapi.json` `d4fe5afb…393c`（278206 字节）、`api/app.py` `35568b88aaacc2b2`、`api/admin.py` `95ee555a96a89182`、`pigsy_scout/validation.py` `5a29790f244ee226`、`webfollow.py` `f10ea7156eb91315`——**与本记录 A2「复审修复」一节登记的最终修订逐项相同**，所以下面的 HTTP 结论落在 A2 的最终后端修订上。构建是 B 第二段的 `index-C__5kOBf.js`（685638 字节，sha256 `6238e126…e4b`）与 `index-t1UAF9y-.css`（`2349401d…1317`），当时前端源码 10 个文件与 `seg2-fingerprints.txt` 一致。**不是 B3 的最终构建**：21:05 复查，工作区前端源码已全部不同于第二段指纹，`frontend/dist` 已是新构建 `433b0911…`。发现 ⑤ 是否仍在，要以 B3 的最终构建复测为准。完整指纹见 `m5c-snapshot-fingerprints.txt`。

**完成标准对照**（开工时写下，机械判定）

| 标准 | 结果 |
|---|---|
| 自建隔离实例上的 HTTP 核对运行完成并给出逐项清单 | 达成：`m5c_http_verify.py` **112 项，通过 111、失败 1、跳过 0，exit 1**（失败项即发现 ①，按契约口径断言，未放宽） |
| 既有 `http_verify.py`、`browser_verify.mjs` 在新构建上重跑并登记 | 达成：**22/22 exit 0**；**56/56 exit 0** |
| 管理界面浏览器核对（拖动、键盘、失败回滚）与桌面、移动截图 | **未达成**：没有断言清单，只有 4 次探针；截图 2 张（`m5c-manage/00-probe-board-overflow-{1440,390}.png`，是发现 ⑤ 的证据，不是通过的证据） |
| 问题逐条记入本记录并注明归属 | 达成（见「发现」） |
| 自建实例已停；现有服务与运营文件前后一致；未提交未推送 | 达成：8818 / 8819 无监听；8802（93499）、8804（27492）、8807（88148）、8810（71586）、8943–8946（55202–55205）前后一致；运营五文件 5 项 OK，无旁文件（`m5c-isolation-before.txt`、`m5c-isolation-after.txt`） |

**自建实例**（已停止；脚本 `frontend/verification/m5/m5c_instance.sh snapshot｜seed｜start｜stop｜status`）　8819 管理回放：`replay_only=true`、调度关闭、独立临时库 `/tmp/pigsy-m5c/wb/wb-replay.sqlite`，造数命令与 8810 相同（126 条，全部 simulated；干净造数后 pending 15 · passed 90 · rejected 18 · verified 3）。8818 只读回归：管理未配置，真实模式指向 `/tmp/pigsy-m5b/real/`（冻结样本副本）的再复制。两个实例只服务快照的 `dist`。`stop` 只对命令行含 `pigsy-m5c` 的**监听**进程发 SIGTERM。重新开工：`snapshot` → `seed` → `start`（整体重建临时目录，写入全部丢弃）。

**验证命令与结果**（均在上述快照修订上；数据为录制样本 + 标注的模拟补量，没有真实数据源）

| 检查 | 命令（输出文件都在 `frontend/verification/m5/`） | 结果 |
|---|---|---|
| 管理 HTTP | `python3 frontend/verification/m5/m5c_http_verify.py http://127.0.0.1:8819 /tmp/pigsy-m5c` → `m5c-http-verify.txt` | 112 项：通过 111、失败 1、跳过 0，exit 1 |
| 只读回归 HTTP | `python3 frontend/verification/m5/http_verify.py http://127.0.0.1:8818 /tmp/pigsy-m5c/base/api/openapi.json` → `m5c-http-verify-readonly.txt` | 22/22，exit 0 |
| 只读回归浏览器 | `ego-browser nodejs < frontend/verification/m5/browser_verify.mjs` → `m5c-browser-verify-readonly.txt` | 56/56，exit 0；14 张截图在 `frontend/screenshots/m5/m5c-readonly/` |
| 看板卡片溢出复现 | `ego-browser nodejs < frontend/verification/m5/m5c_board_overflow.mjs` → `m5c-board-overflow.txt` | 不断言，exit 0；数值见发现 ⑤ |

**HTTP 核对覆盖**（真实 HTTP，站在前端依赖的角度，不重复 A 的 44 项）
- 同源与构建：4 个静态深链 200；实例契约与快照的 `api/openapi.json` 逐字段相同；服务的 JS 与快照构建逐字节一致；能力可写、仅回放、调度关闭。
- 看板口径：9 组筛选（未筛选、采购、博主、仅活跃、关键词、数据类别、标题正序、按探测、采购叠加关键词倒序）下「四个状态各自的列表总数 = `group_by=status` 的分组计数」，合计 = 总数 = 逐页取回的条数；分组数不受页码、分组与每页条数影响；四个状态的组内第 2 页与按状态筛选的第 2 页同一顺序；首屏 10 条是大页的前缀。
- 按探测定位：每个 Scout 的响应回显同一 id、名称与该组总数；未筛选不回显；叠加状态筛选仍回显；不存在返回 422 `scout_unknown`。管理 id 全部带 `wbop-`；列表项字段与详情逐项相同（抽 26 条）；不允许的动作都写明原因或原因码。
- 动作（A–E 五条流程，9 个动作都有成功用例）：A 一条采购商机走完 开任务 → 确认前报价 → 推进被拒 → 买家确认 → 三条报价 → 引用无效报价被拒 ×2 → 推进 → 办结后关闭被拒 → 补记回复；B 五种角色的回复、留存 Demo、运营淘汰、关闭后补记与多余字段；C 买家拒绝；D 采购负责人确认并推进；E 开任务 8 秒后超时。失败用例覆盖缺必填字段、枚举外角色、多余字段、越权角色（界面 `ACTION_ROLES` 提供的全部被接受，不提供的全部被拒）、未到期超时、确认方与收件方不是任务的付款方、办结后的关闭动作、未过粗排的开任务。另核对：同键同内容重放（`replayed: true`、同一 `action_id`、版本不变）、同键不同内容 409 `idempotency_payload_mismatch`、旧版本 409 `version_conflict`（带文案与 `request_id`）、被拒的提交都没有留下写入、动作响应里的详情与重新读取的逐字段相同、四种成功动作后列表计数随之变化、Demo 内容逐字相同（含标签与换行）、不存在的商机 404、同源缺 CSRF 返回 403 `csrf_required`。
- **时间格式（第二段低确信项 3）**：界面发出的 `2030-01-15T02:30:00.000Z`（带毫秒的 UTC）用于 `due_at` 与 `at` 都被接受，保存为同一时刻 `2030-01-15T02:30:00Z`。A2 只核实了解析层，这里是端到端提交。
- **报价有效性（第二段低确信项 4）**：时间线摘要对有效报价写「有效报价」、无效报价写「无效报价：原因」，界面 `quoteOptions` 按文案的判断在四条报价上与预期一致（确认之前的、规格不符的为无效）；服务端对这两条的推进都返回 422 `action_not_allowed`，对有效的放行。有效性按事件时间在读取时判定，同一条报价在确认之前是「尚无买家确认」、确认之后可能变有效，界面每次动作后拿到的刷新详情跟得上。

**发现**（均未修改实现，按归属列出）

1. **后端 → A2（中）**：商机的 `open_task` 在详情里是 `allowed=false`、`reason_code=task_in_progress`，带当前版本再次提交，服务端返回 **409 `version_conflict`「验证任务已被其他操作创建：请重新读取详情」**，契约写的是 422 `action_not_allowed`。带不带 `task_kind` 结果相同；没有留下写入（版本不变，仍只有一个任务）。任务**办结后**的同一提交是 422 `action_not_allowed`，符合契约，出入只在「进行中」。原因：`api/opportunities.py` 的 `_plan` 对 `open_task` 分支不做允许性检查，`_perform` 里业务层返回 `created=False` 时抛 409。对前端的影响：正常流程到不了（按钮已禁用；详情过期时先被真正的版本核对拦下）；真到这一步，界面会按冲突处理并重新读取，不产生错数据。
2. **后端说明 → A2 / Codex 裁定（低）**：没有任何任务的商机，详情的 `actions[]` 只列 `open_task`（干净造数后 114 / 126 条如此），A 的说明写的是「把全部动作列出」，契约对该字段没有描述。前端按服务端给出的条目渲染，两种都兼容。
3. **后端 → A2（低，观察）**：请求体校验先于同源与 CSRF 检查——请求体不合法时不带 Origin 与令牌也返回 422 而不是 403；请求体合法时同源缺令牌返回 403 `csrf_required`。没有写入。
4. **后端文案 → Codex 裁定（低）**：字段校验的文案是英文技术文本（`body.reply.evidence_ref: Field required`、`Extra inputs are not permitted`、`Input should be 'buyer', …`），符合契约的「文案指出字段」，但会原样显示在提交失败卡片里（界面的必填校验拦住时看不到）。
5. **前端 → B3（高，第二段构建 `6238e126…`）**：管理态看板的卡片溢出列宽并互相遮挡。桌面 1440：四列各 287px，卡片 `li` 宽 694–696px，向右伸出自己的列；右侧列在 DOM 中靠后、画在上面，左侧三列卡片的「操作」按钮（x≈1195–1237）被「已淘汰」列的卡片盖住，鼠标点不到，点卡片右半部分会命中别列的卡片；整页出现横向滚动（文档宽 1836 对视口 1440）。**手机 390 下布局视口被撑到 719px**。原因已定位：卡片里不换行的编号行（`wbop-… · <批次> · <来源> · scout-… · <时间>`）内容宽 673px，撑大了列内 `ul.grid` 的隐式轨道。只用于定位的验证：页面内临时注入 `[data-status] ul.grid { grid-template-columns: minmax(0, 1fr) }` 后卡片回到 265px、横向滚动消失（没有改源码）。同一构建在只读实例（M3 冻结样本）上卡片 294px、列内容宽 265px，是同一原因的轻微表现；第一段的检查只看整页溢出，所以没有发现。复现：发现 ⑤ 的命令一行；截图 `m5c-manage/00-probe-board-overflow-1440.png`、`-390.png`。
6. **前端 → B3 / Codex（建议）**：回复表单的「发给」只提示「运营角色填写时表示运营外联」，没有说明运营角色的收件方必须是该任务列出的付款方 / 博主身份；填错时服务端返回 422 `action_not_allowed` 并列出有效身份。

**对既有脚本的改动**（`frontend/verification/m5/`）　`browser_verify.mjs` 改三处：截图目录与浏览器空间名改为 `m5c-readonly`（不覆盖第一段构建的 14 张截图）；缩略图一段的等待条件补上「已渲染 10 行」。原条件「表格里的图片都加载完成」在还没有图片时恒真，第二段构建在重新请求期间保留旧行，于是抢在新一页渲染前取值而误报（改前 55/56；探针证明同一构建同一注入下列表渲染了 1 张 32px 缩略图）。断言未动。

**HTTP 脚本的迭代说明**　`m5c_http_verify.py` 共跑 6 轮，每轮都在干净造数后运行。前 5 轮的失败逐条定性后再改，改掉的都是脚本自身的错误或假设：对静态页面做了 JSON 解码；把请求体当成首个响应；分组顺序按看板列序比较（服务端顺序是 pending、passed、rejected、verified，现只比键集合与数值）；`actions[]` 按说明假定为全部动作（改为发现 2 的实测口径并登记）；给第一条报价填的发生时间晚于确认、误以为按提交顺序判定；补记回复随手填了不是付款方的收件方（由此得到发现 6）。唯一保留的失败是发现 1。最后一轮即 `m5c-http-verify.txt`。

**受阻与跳过**（均不计入通过）
- **未执行**：管理界面的浏览器核对——拖动成功与落位、键盘入口与共用确认流程、失败回滚、版本冲突重载与提示、成功后刷新、管理详情的溯源字段与禁用态、窄屏，以及对应的桌面与移动截图。原因是本轮输出到达用户约定的交接线（250k）。
- **跳过**：8810 联调与最终指纹复测。A2 一节已写明 8810 在最终修订上重建并通过核对、B 可以联调；本轮按用户指令只用自建实例，没有访问 8810。
- **未重跑**：A 的 44 项、后端测试、前端单测与构建（分属 A2、B3）。B3 的新构建 `433b0911…` 上本轮的任何一项都没有跑。

**探针得到、下一轮可直接用的事实**（不是通过的证据；均在第二段构建 + 8819 上）
- 页头标识为「回放工作台 · 隔离测试 · API mode=admin · 截至 …」；管理态看板只请求 `/api/v1/health`、`/api/v1/admin/capability`、`/api/v1/admin/opportunities`，资源来源只有实例本身。
- 只有已确认、已淘汰两列带 `data-drop-target`；每张卡片是 `li[draggable="true"]`，内含 `a[aria-label="查看商机 <标题>"]` 与 `button[aria-label="操作商机 <标题>"]`。动作区是 `section[data-actions-target]`，确认面板是 `section[data-action-panel="<动作>"]`，预演占位是 `li[data-moving]`。
- `page.dragAndDrop(<源卡片链接>, "loc=css:[data-status='verified']", { force: true })` 触发了真实的 HTML5 拖放：出现占位并打开 `buyer_confirmation` 面板。不带 `force` 时会被工具的命中检查拦下，原因就是发现 5；修复后应先试不带 `force` 的拖动。发现 5 修复前，左侧三列的「操作」按钮鼠标点不到，键盘入口可用（焦点加 Enter）。
- 经接口准备数据：`page.fetch` 提交动作要带 `x-csrf-token`（取自 capability）。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「HTTP 证据取自一个快照，算哪一版？」* 后端三个指纹与 A2 登记的最终修订逐项相同，HTTP 结论有效；前端是 B 第二段构建，发现 5 只对该构建负责，须在 B3 最终构建上复测。确信度高。
2. *「111 / 112 是不是脚本太松？」* 失败项按契约口径断言。为了通过而改预期的只有两处，都有依据：分组顺序（数值仍逐项比较）与办结后再开任务（原以为 409，服务端给的是契约口径的 422，现断言 422）。确信度中。
3. *「只读回归是改了脚本才过的？」* 改的是等待条件，断言未动；改前失败的那一项已由探针证明产品行为正常。确信度高。
4. *「发现 5 会不会早已修好？」* 可能。工作区已是新构建，本轮没有验证，不预设结论。
5. *「`stop` 会不会误停别人的服务？」* 只对监听在该端口、且命令行含 `pigsy-m5c` 的进程发信号；本轮出现过一条对浏览器客户端连接的误报提示（未动该进程），已收紧为只看监听套接字。确信度高。

**下一条检查**（新对话从本记录恢复；范围仍是 `frontend/verification/m5` 与本地证据）
1. 等 B3 给出最终构建并说明发现 5 的处理：`sh frontend/verification/m5/m5c_instance.sh snapshot` → `seed` → `start`，登记新的快照指纹；先跑 `m5c_board_overflow.mjs` 确认桌面与手机都不再溢出，再重跑 `m5c_http_verify.py`（看发现 1 是否已改为 422）、`http_verify.py`、`browser_verify.mjs`。
2. 写并运行管理界面的浏览器核对（建议 `m5c_browser_manage.mjs`，截图进 `m5c-manage/`）：真实拖动到已确认、已淘汰（占位、确认面板、成功后按服务端刷新落位、列表计数与详情刷新）；失败回滚（注入 500 与真实的 409 版本冲突两种，卡片回到源列原位置、面板留错可重试）；键盘入口打开同一面板、Esc 关闭后焦点回到卡片；管理详情的溯源与决策字段、缺失标注、禁用并写原因；成功后列表、计数与详情刷新；桌面 1440、平板 1024、手机 390 截图。
3. A2 已确认 8810：在上面两步通过后到 8810 做只读联调（分组对账、按探测回显、详情字段），不写入；按同一最终修订重录源码、契约与构建指纹。

未提交、未推送。本轮输出到达用户约定的交接线（250k），管理界面的浏览器核对交下一对话。

### M5-B · 第四段：管理态看板卡片溢出列宽（M5-C 发现 ⑤）修复与命中回归 · ZCode GLM-5.4，2026-12-07 21:05–21:18 CST

**状态一句话**　发现 ⑤ 已修复，改动只有一处（看板列内列表加显式可收缩轨道）。typecheck、全量单测、lint、构建在最终修订上通过；自建隔离回放实例上，浏览器命中脚本 30 项在修复后的构建上全部通过（exit 0），同一脚本在修复前的 B3 终版构建 `index-Cmbab0gG.js` 上 12 项失败（exit 1）——即发现 ⑤ 在 B3 终版上仍在，现已消除。M5-C 发现 ⑥ 未改（待裁定，见下）。56 项只读浏览器回归与 HTTP 核对未重跑，属 C2。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`（`pwd` 核对），`main`，HEAD `2dc2568`，未提交、未推送、未外联。ZCode，模型 GLM-5.4（`ListModels` 显示 `[current]`），思考强度高（用户指定；会话内无法读取核实。`ListModels` 列出该模型级别为 low / high / max、默认 max，确信度：中）。21:05–21:10 只读定位；用户告知 B3 已交接后接手 `frontend/src`，接手基线：`shasum -a 256 -c frontend/verification/m5/seg3-fingerprints.txt` 12 项全 OK。只写 `frontend/`（1 个源文件、`verification/m5/b4_*` 证据、截图）与本记录；未改 C 的脚本（`m5c_*`、`browser_verify.mjs`）与 `api/`、`pigsy_scout/`；未使用 8818 / 8819 与 `/tmp/pigsy-m5c`（C2 独占），未访问 8810。

**完成标准对照**（动手前写下，机械判定；均在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 `npm run typecheck` exit 0；`npx vitest run` exit 0 且 156 项不回退；`npx oxlint` 0 错误、警告 ≤ 10；`npm run build` exit 0 | 已验证：typecheck 0；8 个文件 156 项通过，exit 0；oxlint 0 错误、10 警告（= 基线），exit 0；build 0 |
| 2 自建隔离回放实例上，命中脚本断言「每张卡片不超出自己列的内容宽、每个『操作』按钮中心命中是按钮自身、整页无横向滚动、390 下布局视口仍为 390」；修复后 exit 0，修复前 exit ≠ 0 | 已验证：修复后 30/30 exit 0；修复前 30 项里 12 项失败，exit 1 |

**根因与改动**
- 根因：`routes/opportunity-board.tsx` 列内的卡片列表 `ul.grid` 没有显式列轨道。隐式 `auto` 轨道按内容最小宽度定尺寸；卡片里不换行的编号行（`id · 批次 · 来源`，`truncate`）在管理态下内容宽 673px，把 `li` 撑到 691–693px，而列内列表只有 265px（1440 下四列各 287px）。右侧列在 DOM 中靠后、画在上面，所以左三列卡片的右半部与「操作」按钮被右邻列盖住；整页出现横向滚动；手机 390 下布局视口被撑宽。只读真实看板是同一原因的轻微表现。
- 改动：`opportunity-board.tsx` 一处——`ul` 的类名加 `grid-cols-1`（产物 CSS 为 `repeat(1,minmax(0,1fr))`，与 C 定位时页面内注入的试探相同），另加一行注释说明原因。编号行此后在卡片内按省略号截断；完整的编号、批次与来源在详情里仍可读。

**验证命令与结果**（输出存 `frontend/verification/m5/`）

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型、单测、lint、构建 | 在 `frontend/` 下依次 `npm run typecheck`、`npx vitest run`、`npx oxlint`、`npm run build` → `b4-typecheck.txt`、`b4-vitest.txt`、`b4-oxlint.txt`、`b4-build.txt` | exit 0 × 4；156 项通过；10 警告 0 错误 |
| 命中回归 · 修复后 | `sh frontend/verification/m5/b4_instance.sh start after`；`echo after > /tmp/pigsy-m5b4/run-label.txt`；`ego-browser nodejs < frontend/verification/m5/b4_board_hit.mjs` → `b4-board-hit-after.txt` | 30/30，exit 0 |
| 命中回归 · 修复前（反向核对） | `sh … start before`（服务重新构建之前保存的 `dist-before`）；`echo before > …run-label.txt`；同一脚本 → `b4-board-hit-before.txt` | 30 项：通过 18、失败 12，exit 1 |

**量到的数值**（同一脚本、同一份造数；只读实例管理未配置）

| 场景 | 修复前（B3 终版 `index-Cmbab0gG.js`） | 修复后（`index-Cl68agHc.js`） |
|---|---|---|
| 管理态 1440 | 文档宽 1833（视口 1440）；56 张卡片全部超出列（最宽 693，列内列表 265）；56 个「操作」按钮里 36 个中心命中的不是按钮；56 张卡片里 55 张右缘命中别列 | 文档宽 1440；卡片 265，超出 0；按钮未命中 0；右缘命中别处 0 |
| 管理态 1024 | 文档宽 1326；卡片 693，列表 356；按钮未命中 18 | 文档宽 1024；卡片 356；未命中 0 |
| 管理态 390 | 布局视口与文档宽都是 716；卡片 693，列表 344（命中两项通过：纵向堆叠时没有互相遮挡，表现为整页被撑宽） | 视口与文档宽 390；卡片 344；未命中 0 |
| 只读 · 真实 1440 | 卡片 294，列表 265，22 张全部超出（文档不溢出） | 卡片 265，超出 0 |
| 只读 · 演示 1440、只读 390（真实与演示） | 通过（卡片 265 / 344） | 通过（同左） |

各场景页面异常与控制台告警均为 0。修复前每次量之前逐个按钮做了 `scrollIntoView`，而修复前的页面可以横向滚动，所以「未命中个数」只在修复后解读为 0；卡片宽与是否超出列不随滚动变化。

**指纹（最终修订）**
- 源码：`frontend/verification/m5/b4-fingerprints.txt`（与 B3 `seg3-fingerprints.txt` 同一组 12 个文件）；相对 B3 终版只有 `routes/opportunity-board.tsx` 不同，sha256 `4dc2d25c87d3279a19fa6f6d945d6d682dc522382d2084a1ea41879e26393c63`（260 行，最后修改 21:12:35，早于本节全部检查）。
- 契约未变：`api/openapi.json` `d4fe5afb79ff761e…793393c`（278206 字节）；`frontend/src/api/schema.d.ts` `173ad0e5…`。
- 构建：`index-Cl68agHc.js` 686.48 kB（gzip 216.22 kB，686489 字节）sha256 `82219b157e8943f5e6df97feaf1d7b8946b51fda3ed3bb0256b37b4671857538`；`index-D7X3Ll8X.css` 66561 字节 `779c9f280534b06d0e4c885b146fa6fdd4bf2e1a5695c18d9bf608a3873f6c44`（未变）；`boar-Be2jxIXl.png`（未变）。21:17 复核：`frontend/dist` 与快照逐字节一致，构建之后没有再改源码。

**自建隔离实例**（已停止；`frontend/verification/m5/b4_instance.sh snapshot｜seed｜start after|before｜stop｜status`）　`/tmp/pigsy-m5b4`，端口 8821（管理回放：`replay_only=true`、调度关闭、独立临时库，造数命令与 C 相同）与 8820（只读：管理未配置，真实模式指向 `/tmp/pigsy-m5b/real/` 冻结样本副本的再复制）。后端与两种构建产物先快照再运行。`dist-before` 是重新构建之前从 `frontend/dist` 复制的 B3 终版构建（`index-Cmbab0gG.js` `433b0911…`）。`stop` 只对命令行含 `pigsy-m5b4` 的监听进程发 SIGTERM；21:17 停止后 8820 / 8821 无监听。

**需要如实登记的两点**
- **后端快照不是 A2 终版**：`api/opportunities.py` `c3df48c24b28bfac`、`api/tests/test_opportunities.py` `6da621efbbb56d2f`（A2 登记为 `ab186022…`、`cd1896c2…`），快照时与工作区相同；其余 6 个关键文件与契约相同（`b4-snapshot-fingerprints.txt`）。本段只就前端布局下结论，不构成对该后端修订的任何验收。
- **运行期间 8818（PID 88920）、8819（PID 88919）出现监听**，是 C2 的实例，不是本段操作；未访问、未启停。8802（93499）、8804（27492）、8807（88148）、8810（71586）、8943–8946（55202–55205）的 PID 前后一致；运营五文件 5 项 OK，无旁文件（`b4-listeners-before.txt`、`b4-listeners-after.txt`）。

**证据位置**（均在 `frontend/.gitignore` 忽略目录内，只留本机）　`frontend/verification/m5/`：`b4-typecheck.txt`、`b4-vitest.txt`、`b4-oxlint.txt`、`b4-build.txt`、`b4-build-fingerprint.txt`、`b4-fingerprints.txt`、`b4-snapshot-fingerprints.txt`、`b4-seed.log`、`b4-board-hit-before.txt`、`b4-board-hit-after.txt`、`b4-listeners-before.txt`、`b4-listeners-after.txt`，脚本 `b4_board_hit.mjs`、`b4_instance.sh`。截图 `frontend/screenshots/m5/b4-after/`（管理态 1440、1024、390）与 `b4-before/`（同三种，修复前）。修复后的 1440 与 390 两张已目视：四列各自成列，编号行以省略号截断，「操作」按钮在列内。数据为录制样本与标注的模拟补量，没有真实数据源。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「编号行被截断，信息丢了？」* `truncate` 本就意图省略号；修复前它在窄列里从未生效，因为卡片被撑宽代替了截断。完整的编号、批次与来源在详情里可读。确信度高。
2. *「只读看板也变了（真实样本 294 → 265），算不算顺手改了只读视图？」* 同一个列表元素、同一个原因，C 的对照已量出只读卡片 294 大于列内容宽 265；演示样例编号短，前后都是 265。只读 1440 与 390 两种数据都已量过。确信度高。
3. *「为什么不加单测？」* jsdom 不计算布局，能写的只有类名断言，钉不住原因。这里的钉子是 `b4_board_hit.mjs`，有修复前失败、修复后通过的证据。是否再加一条类名断言，请 Codex 定。
4. *「390 下修复前命中两项是通过的，脚本在手机上测不出问题？」* 测得出，表现不同：纵向堆叠时没有互相遮挡，问题是布局视口被撑到 716 与卡片伸出列外，由另外三项断言抓到。确信度高。
5. *「后端不是 A2 终版，证据还算数吗？」* 对布局算：契约未变，页面读取的是同一形状的列表（请求范围沿用 C 探针记录的事实，本段没有重新抓包）。对后端不算，已在上面登记。确信度中。
6. *「只验证了 Chromium 模拟视口？」* 是。真机与 Safari 未验证。

**未做与待裁定**
- **发现 ⑥ 未改**：指令里的「C 其余确认的前端缺陷」有两种解读，已向用户列出并请确认——A（推荐）不纳入本轮，因为 C 把它归为「建议 → B3 / Codex 裁定」而不是缺陷，服务端拒绝时面板会显示列出的有效身份；B 纳入，在回复表单「发给」的提示里补一句约束。本段按 A 交付。若裁定为 B，需改 `routes/opportunity-manage-detail.tsx` 并重新构建，本节指纹随之作废。
- **未重跑**（属 C2，对同一构建 `82219b15…`）：`browser_verify.mjs` 56 项、`http_verify.py` 22 项、`m5c_http_verify.py` 112 项，以及管理界面的浏览器核对（含 C 记录里说的不带 `force` 的拖动）。
- **观察（未改）**：390 下页头的来源标识折成两行。这是页头在真实 390 宽度下的既有排版，此前被看板撑宽的布局视口掩盖，与本修复无关；是否处理请 Codex 定。

**下一条检查**
1. C2：在新构建 `index-Cl68agHc.js`（`82219b15…`）上快照并重跑 `m5c_board_overflow.mjs`、`browser_verify.mjs`、`http_verify.py`、`m5c_http_verify.py`，再做管理界面的浏览器核对。
2. Codex：裁定发现 ⑥ 是否纳入，并复核本节。
3. 任一源文件指纹变化后，重跑 typecheck、单测、lint、构建与 `b4_board_hit.mjs`（先 `b4_instance.sh snapshot`）。

未提交、未推送。

### M5-A · 复审修复 A3：当前版本重开同分支任务的契约偏差（409 → 422；最终修订）· ZCode GLM-5.4，2026-12-07 21:05–21:23 CST

**状态一句话**　C 第一轮「发现」第 1 项已修复：同分支已有进行中任务时按当前版本再次开任务，现在返回 422 `action_not_allowed`（此前 409 `version_conflict`）；实现只改 `api/opportunities.py` 的 `_perform` 一处（+3 / −1 行），契约未变。真正旧版本与并发冲突仍是 409、同键重放仍返回原记录，由既有用例与新增的 3 个用例钉住。API 全量 `Ran 172 tests` 通过、契约检查通过，均在下表的最终修订上执行。**未做**：8810 按指令没有重启，它仍运行 A2 修订的代码，这一条路径上仍返回 409；实例上的实测留给 C 自建实例。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（`git rev-parse` 核对），全部改动未提交、未推送。ZCode，模型 GLM-5.4（运行环境给出的模型标识），思考强度高（用户指定；会话内无法读取核实，确信度：中）。只改 `api/opportunities.py`、`api/tests/test_opportunities.py` 与本记录；未改 `pigsy_scout/`、`frontend/`、`api/openapi.json`、`api/app.py`。未外联：`uv` 一律加 `UV_OFFLINE=1`，测试在离线守卫下运行；证据脚本只读本机文件与 git 对象。测试全部用各自新建的临时库（`tempfile` 目录，用完即删），没有访问任何运行中的实例，没有启停任何服务。开工核对（21:06）：`api/opportunities.py ab186022df1dce05`、`test_opportunities.py cd1896c2ff2e174e`、`openapi.json d4fe5afb79ff761e` 与其余 7 个文件同 A2 终审表逐一相同（`data/ui2-m5/a3/fingerprints-before.txt`）。本节追加时，上方已有 B 第三段、C 第一轮与 B 第四段三节（本会话开工后由别的会话写入），均未改动 `api/`。

**最终修订指纹**（sha256 前 16 位；全值 `data/ui2-m5/a3/fingerprints-final.txt`，21:21）

| 文件 | sha256 前 16 位 | 相对 A2 终审 |
|---|---|---|
| `api/opportunities.py` | `c3df48c24b28bfac`（1537 行） | **改**（本轮，+3 / −1） |
| `api/tests/test_opportunities.py` | `8b6b32529783a07e`（1344 行，36 项） | **改**（本轮，32 → 36 项，+145 / −0） |
| `api/openapi.json` | `d4fe5afb79ff761e`（278206 字节，完整值见「契约更新 v2」） | 未变 |
| `api/app.py` `35568b88aaacc2b2`、`admin.py` `95ee555a96a89182`、`replay_seed.py` `4e02bedb8f96f885`、`test_openapi.py` `e8718d54c3d72995`、`test_admin.py` `675ab8f6d98f99f9`、`validation.py` `5a29790f244ee226`、`webfollow.py` `f10ea7156eb91315` | 同左 | 未变 |

两个改动的文件是未跟踪文件，`git diff` 看不到本轮改动，所以用 `data/ui2-m5/a3/reconstruct.py` 从当前文件反推修复前副本：副本指纹恰为 A2 的 `ab186022df1dce05` 与 `cd1896c2ff2e174e`，因此相对 A2 的全部改动就是同目录 `opportunities.diff` 与 `test_opportunities.diff` 的内容。

**问题与修复**（`api/opportunities.py:1484-1487`）

- 偏差（C 第一轮发现 1）：详情把 `open_task` 标为 `allowed=false` / `task_in_progress`（同分支已有进行中任务）时，按当前版本提交返回 409 `version_conflict`「验证任务已被其他操作创建：请重新读取详情」。契约（上文「动作」一节）规定提交不允许的动作返回 422 `action_not_allowed`；而版本并没有变，重新读取详情得到的是同一状态，这个 409 让客户端原地打转。
- 可达条件（按代码阅读，确信度：高）：`submit` 在同一个 `BEGIN IMMEDIATE` 事务里依次做幂等复查、归属核对、版本核对，然后才调 `_perform`，所以 `_perform` 收到「未创建」时版本必已与请求相等。业务层 `validation.open_task` 只在同去重键 `(data_class, scope_key, kind)` 已有**进行中**任务时原样返回它（`created=False`，没有异常也没有文案）；已有办结任务时抛 `ValidationError`，本来就是 422。详情的 `_open_task_action` 用同一个去重键查询，对前一种状态标的就是「不允许」。
- 修复：`_perform` 里 `not created` 改为 `AdminError(422, "action_not_allowed", f"已有进行中的验证任务 #{task['task_id']}")`。`_plan` 没有另加允许性预检：加了也是同一句 422，没有可观察的差别。
- 保留未动：版本核对 `:1330-1333`（旧版本与并发 → 409 `version_conflict`）、`_replay` 的同键不同内容 `:1364`（409）、事务外预查 `:1312-1314` 与事务内复查 `:1322-1325` 两处重放（都排在版本核对之前）。修复后代码里抛 409 的只剩前两处。

**默认决定（可退回）**

- **A3-D1** `_perform` 里不再区分「进行中任务在快照时是否已存在」，一律 422。理由：能到这里版本必已相等，区分没有可观察的差别；真正的并发冲突在版本核对处已是 409。
- **A3-D2** 文案取与详情 `task_in_progress` 相同的一句。业务层对这条路径不给文案，契约说的「文案来自既有业务层」在这里没有可复用的内容；用例断言提交的文案与详情给出的原因相等，两处不会悄悄分叉。

**新增用例**（4 项，`api/tests/test_opportunities.py`；真实 HTTP、隔离临时库、离线守卫下）

| 用例 | 钉住的行为 | 修复前的表现 |
|---|---|---|
| `test_reopening_at_the_current_version_is_refused_as_not_allowed` | 采购与博主两个分支：同分支已有进行中任务，按当前版本再开 → 422 `action_not_allowed`；文案与详情给出的原因相等并点名进行中的任务；显式带 `task_kind` 的写法结果相同；没有第二条任务、没有新登记、版本不变；被拒的键仍可用于合法请求 | 两个分支都是 409 `version_conflict` |
| `test_reopening_on_a_stale_version_is_a_version_conflict` | 带开任务前的旧版本再开 → 409 `version_conflict`，无写入（版本核对排在业务规则之前） | 通过（钉住要保留的行为） |
| `test_reopening_with_the_original_key_replays_the_first_action` | 同键同内容重放（请求带的是旧版本）→ 200、`replayed: true`、同一 `action_id` 与任务；事务外预查命中与绕过预查后在事务内发现两种都测；同键不同内容 → 409 `idempotency_payload_mismatch` | 通过（同上） |
| `test_concurrent_open_tasks_execute_once` | 同一版本两个不同键并发：一个 200、一个 409 `version_conflict`，只多一条任务与一条登记；同键双击（绕过预查）：一个执行、一个重放 | 通过（同上） |

修复前基线 `data/ui2-m5/a3/new-tests-before.log`，在 `ab186022df1dce05` 上：`Ran 4 tests`，`FAILED (failures=2)`，退出 1，两个分支都得到 `(409, version_conflict)`，文案是「验证任务已被其他操作创建：请重新读取详情」。基线取于补上头部说明与 `task_kind` 写法之前；失败的断言在此之前，不受影响。`task_kind` 写法在修复前的表现没有自动化基线（本用例走不到那一条），依据是 C 第一轮发现 1 的实测：带不带 `task_kind` 同为 409。

附带两个辅助函数：`ActionTest._open_body`（指定键的开任务请求体）与 `SeededCase.task_rows`（全部验证任务数；库里还没有任务表时记 0）。

**完成标准对照**（机械判定；除「修复前基线」外均在最终修订上执行，输出在 `data/ui2-m5/a3/`）

| 标准 | 命令 | 结果 |
|---|---|---|
| 1 新用例先失败后通过 | `UV_OFFLINE=1 uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t . -k reopening -k concurrent_open_tasks` | 已验证：修复前 `Ran 4 tests`，`FAILED (failures=2)`，退出 1；修复后 `Ran 4 tests`，OK，退出 0（`new-tests-after.log`）；另连跑 5 次全部 OK（`new-tests-repeat.txt`） |
| 2 旧版本 409、并发只执行一次、同键重放 | 既有 `test_idempotent_replay_and_payload_mismatch`、`test_concurrent_submits_execute_once`、`test_stale_version_demo_is_refused_before_any_file_is_written` 与上表后 3 项 | 已验证：全部包含在下面的全量运行里，通过 |
| 3 API 全量 | `UV_OFFLINE=1 uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | 已验证：`Ran 172 tests in 58.774s`，OK，退出 0（A2 的 168 + 新增 4；`api-full-final.log`），无外联拦截 |
| 4 契约 | `UV_OFFLINE=1 uv run --frozen --project api python -m api.export_openapi --check`；`api/.venv/bin/python data/ui2-m5/contract-diff.py 2dc2568` | 已验证：退出 0，`d4fe5afb79ff761e22d75a0f5f1cd372a65b88d296163e15e71f69d5e793393c`，278206 字节（`contract-check.log`）；增量比对退出 0，21 → 25 路径、81 → 122 组件，只增不改（`contract-diff-final.txt`）。B 不需要重新生成类型 |
| 5 范围、运营与现有服务 | `git status --short`、`git rev-parse HEAD`、`shasum -c data/ui2-m5/ops-fingerprints.txt`、`lsof -nP -iTCP -sTCP:LISTEN` | 已验证（21:21）：本轮改动只有上表两个文件与本记录；`data/ui2-m5/` 被忽略；HEAD `2dc2568`，未提交、未推送；运营 5 个文件全 OK、退出 0，`data/ops-001`、`data/ops-002` 无 `-wal` / `-shm` / `-journal`（`ops-fingerprints-final.txt`）；监听见下 |

**跳过**：旧入口 3.11 / 3.14 回归。理由：本轮没有改 `pigsy_scout/`（两个文件指纹与 A2 相同），按 A 完成标准第 3 条不需要重跑，沿用 A2 的两版日志。

**实例与监听**（`listeners-before.txt` 21:06、`listeners-after.txt` 21:14、`listeners-final.txt` 21:21）

- 8810：PID 71586，20:33:57 在 A2 修订上启动，三次快照一致。按指令没有重启、没有访问，**它加载的仍是修复前的代码**。
- 8802（93499）、8804（27492）、8807（88148）、8943–8946（55202–55205）：三次快照一致。
- 8818、8819、8820、8821 在本会话期间被别的会话反复启停：开工时 8818（80919）、8819（80918）已在监听；21:14 多出 8820（87706）、8821（87705，命令行带 `/tmp/pigsy-m5b4/`）；21:21 时 8820、8821 已不在，8818、8819 换成 88920、88919。本会话没有执行过任何启动或停止命令，也没有访问它们。
- 本记录的 HTTP 证据全部来自测试（真实 uvicorn + 回环 HTTP + 临时库），不是任何实例。

**数据来源区分**　真实数据源：无。录制样本：随库 fixtures 的路径 A 公告包与路径 B 博主候选（只读使用）。模拟：`replay_seed.py` 生成的合成数据。全部只在临时库；测试里的买家、供应商、博主均为虚构。

**初见审查**（多疑的资深工程师可能提出的反驳）

1. *「把『未创建』一律改成 422，会不会把并发冲突也吞成 422？」* 不会：并发的另一个请求一旦建了任务并提交，本商机版本至少加 1（经管理接口另加 1 条登记），后进事务的请求在版本核对处就是 409，到不了 `_perform`；新增的并发用例实测后到者得到 `(409, version_conflict)`。确信度高。
2. *「同去重键、但不绑定在本商机名下的任务（版本里数不到）呢？」* 这种任务让版本核对通过、`_perform` 收到未创建，现在是 422。详情对同一状态按去重键查询，给出的也是 `task_in_progress`，所以与契约一致；回 409 反而不对，因为版本没变。这一条是按代码推理，没有专门用例。确信度中。
3. *「文案在两处重复？」* 是。`_open_task_action` 与 `_perform` 各有一句 `已有进行中的验证任务 #N`。抽成共用函数要动 `_open_task_action`，不属于本次修复，列为建议；目前由用例的相等断言守住。
4. *「新用例在修复前真的失败吗？」* 只有第一条：两个分支都得到 `(409, version_conflict)`。另外三条在修复前就通过——它们钉的是要保留的行为（旧版本 409、重放、并发只执行一次），修复前后都通过才是对的。
5. *「基线取过两次，怎么回事？」* 第一次选跑这 4 个用例时并发用例报 ERROR：我加的 `task_rows` 在库里还没有 `validation_tasks` 表时直接查询（单独选跑时它第一个执行）。这是测试辅助函数的问题，不是实现问题；改成先只读判断表是否存在（没有表记 0）后重取基线。两次都在未修复的实现上，存档的是第二次。
6. *「并发用例稳定吗？」* 两个竞态的结局都与谁先拿到写锁无关：不同键时后到者必在版本核对处 409；同键时后到者必在事务内的幂等复查处重放。最终修订上共 6 次运行全部通过（上面 1 次加连跑 5 次）。次数有限，确信度中。
7. *「全量日志里的『不一致：api/openapi.json 与当前导出不同』是什么？」* `test_openapi.py:23-24` 的反向用例：把文件内容打桩成 `{}`，断言检查会报 1。属预期输出，A2 的日志里同样有；随后的 `--check` 单独运行退出 0。
8. *「前端拿到 422 而不是 409 会怎样？」* 本会话没有验证。按 B 第三段的记录，422 走「原因留在面板、不算已登记」且有单测，409 走「重新读取并提示」；C 第一轮判断正常流程到不了这一步（按钮已禁用，详情过期时先被真正的版本核对拦下）。本修复把这一种情况从 409 路径挪到 422 路径，是否与界面的处理完全吻合，请 B 或 C 在实例上确认。

**限制与遗留**（均未实现）

- 8810 与最终修订不一致（仅这一条路径有差别）；重启或重建按 A 登记的步骤做。
- 实例上的真实 HTTP 实测没有做，等 C 自建实例。
- 前端对 `open_task` 422 的处理没有在本轮验证（审查 8）。
- `task_in_progress` 文案两处重复（审查 3）；未绑定任务的情形缺用例（审查 2）；`task_kind` 写法没有修复前的自动化基线。
- C 第一轮「发现」第 2–4 项（`actions[]` 只列 `open_task` 的说明出入、请求体校验先于同源与 CSRF、英文校验文案）本轮未动，其中第 2、4 项待 Codex 裁定。
- A 交接「待处理」第 2–9 项本轮未动。

**下一条检查**

1. Codex 终审本节，核对指纹、`reconstruct.py` 的两个 diff 与证据日志属于同一修订。
2. C 按「联合验收第一轮」下一条检查第 1 项重新快照后端（应为上表指纹），重跑 `m5c_http_verify.py`：发现 1 应已改为 422 `action_not_allowed`，112 项应全部通过；另在实例上复测旧版本 409、同键重放、并发只执行一次。
3. 8810 若继续用于联调，先按 A 登记的步骤重启或重建，再跑核对脚本。
4. B 或 C 确认前端对 `open_task` 422 `action_not_allowed` 的处理（审查 8）。

### M5-C · 联合验收第二轮（C2：最终快照上 HTTP、只读回归、溢出复测通过；管理浏览器 61 项通过 57，E / G / H 三段因脚本中断未完成，交接）· ZCode GLM-5.4，2026-12-07 21:11–21:45 CST

**状态一句话**　B4 与 A3 交付后的同一最终快照（2026-12-07 21:39:49）上：管理 HTTP **112 / 112，exit 0**（第一轮发现 ① 已改为 422），只读回归 **22 / 22** 与 **56 / 56**，溢出复测 1440 与 390 均无横向溢出（发现 ⑤ 已修）。新写的管理浏览器核对 `m5c_browser_manage.mjs` **61 项：通过 57、失败 4、跳过 0，exit 1**——1 项是新产品缺陷（发现 7），3 项是脚本自身在 E / G / H 三段中断，**「拖到已确认成功落位」「注入 500 回滚」「真实 409 冲突」这三项目前没有浏览器证据**。8810 只读对账 6 项通过 4，其余 2 项是脚本对响应形状的假设未核实。按用户指令接近 250k，在此交接。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（改动均未提交）。ZCode，模型 GLM-5.4（运行环境给出的模型标识），思考强度高（用户指定；会话内无法读取核实，确信度：中）。写入范围：`frontend/verification/m5/`（新增 `m5c_browser_manage.mjs`、`m5c2_readonly_8810.py` 与 `m5c2-*` 证据；`m5c_instance.sh` 只加了 `TAG` 证据前缀，默认 `m5c2`，第一轮的 `m5c-*` 未覆盖）、`frontend/screenshots/m5/m5c2-manage/`（11 张）与 `m5c2-readonly/`（14 张）、本记录。未改 `frontend/src`、`api/`、`pigsy_scout/`；未外联、未提交、未推送；只动过 8818 / 8819 上命令行含 `pigsy-m5c` 的自建进程。

**被测修订**　快照与证据见 `m5c2-snapshot-fingerprints.txt`（21:39:49 重新快照并干净造数后跑完整序列）：后端 `.py` 清单 sha256 `2b22216b914fbc63…`；`api/opportunities.py` `c3df48c24b28bfac`、`api/tests/test_opportunities.py` `8b6b32529783a07e`（与 A3 一节登记的最终修订相同）；`api/openapi.json` `d4fe5afb…393c`（未变）；构建 `index-Cl68agHc.js` `82219b157e8943f5`（686489 字节）、`index-D7X3Ll8X.css` `779c9f280534b06d`（与 B4 一节登记的最终构建相同）；浏览器实测服务的 JS sha256 也是 `82219b15…7538`。快照期间工作区与快照一致（6 个关键文件 same 共 6 行）。

**验证命令与结果**（数据为录制样本 + 标注的模拟补量；实例与脚本同第一轮）

| 检查 | 命令（输出都在 `frontend/verification/m5/`） | 结果 |
|---|---|---|
| 溢出复测 | `sed 's/m5c-manage/m5c2-manage/' m5c_board_overflow.mjs \| ego-browser nodejs` → `m5c2-board-overflow.txt` | 1440：文档宽 1440 / 视口 1440，四列 287px、卡片 265px（修复前 694–696）；390：390 / 390（修复前 719） |
| 管理 HTTP | `python3 m5c_http_verify.py http://127.0.0.1:8819 /tmp/pigsy-m5c` → `m5c2-http-verify.txt` | 112 项：通过 112、失败 0、跳过 0，exit 0 |
| 只读回归 | `http_verify.py` → `m5c2-http-verify-readonly.txt`；`browser_verify.mjs`（截图目录经 sed 改为 m5c2-readonly）→ `m5c2-browser-verify-readonly.txt` | 22 / 22，exit 0；56 / 56，exit 0 |
| 管理浏览器 | `ego-browser nodejs < m5c_browser_manage.mjs` → `m5c2-browser-manage.txt` | 61 项：通过 57、失败 4、跳过 0，exit 1（拖动与点击均不带 force） |
| 8810 只读对账 | `python3 m5c2_readonly_8810.py` → `m5c2-8810-readonly.txt`（只发 GET） | 6 项：通过 4、失败 2 |

**管理浏览器已验证的（均 PASS）**　A：页头「回放工作台 · 隔离测试 · API mode=admin」、资源只来自实例、1440 / 1024 / 390 无整页横向溢出且每列前两张卡片的「操作」按钮中心点命中按钮自己。B：真实拖到「已确认」后目标列顶部出现占位、源列不显示该卡片、动作区只列能移到该列的动作并写明目标列与版本、焦点落在动作区、面板写明从哪列到哪列 / 作用于哪个任务 / 带第几版；「返回」后占位撤掉、整列顺序复原、抽屉仍开且动作区不再限定目标列；确认期间 Esc 关闭抽屉、占位撤掉、卡片回原位。C：在「操作」上按 Enter 打开抽屉、焦点在动作区、列出接口给出的全部 9 个动作；打开的买家确认面板与拖放打开的字段相同、按钮为「确认提交」；Esc 后地址无 selected、焦点回到该卡片。D：有任务与缺项两条商机，溯源字段、批次与「查看采集运行」链接、进度、筛选与规则决定、收益假设 / 任务 / 证据 / 时间线条数、缺失项都同接口；动作区禁用态与原因同接口、分组顺序固定；点不允许的动作不打开面板；必填项留空不发请求并逐项提示（缺项商机没有允许的表单动作，此项不适用）；三个宽度下抽屉无横向溢出。F：拖到「已淘汰」有多个候选时不自动选；选「运营淘汰」提交后落位、计数 −1 / +1、时间线多一条验证事件与一条管理操作。I：四列总数与已加载卡片顺序同接口第 1 页，合计 126。

**发现**
7. **前端 → B4 / Codex（高）**：拖放确认期间按 Esc 关闭抽屉，再从**卡片链接**打开同一商机，会恢复已取消的拖放——实测 `动作区限定的目标列 = verified、占位 1 个、自动打开 buyer_confirmation 面板、卡片不在源列`。即运营人员没有拖动却看到「待确认移入」并被带进确认面板；此时提交的后果本轮未验证。复现：`m5c_browser_manage.mjs` B 段最后一项（两次独立运行都复现）。原因推断（确信度：中）：`opportunities.tsx` 的 `moving`、`panel` 只在面板「返回 / 成功 / 失败」时更新，抽屉被 Esc 关闭这条路径没有清掉。
8. **后端说明 → Codex 裁定（低，观察）**：「运营淘汰」后版本 +2（时间线新增一条 `event` 与一条 `action`），买家确认 +1。脚本按实测口径断言。
9. **前端文案 → B（低，建议）**：数量框留空时提示「请填写数字」，其余必填项是「请填写这一项」。
10. **8810 的版本（确信度：中高）**：监听进程仍是 A2 在 20:33:57 重建的那个（PID 71586），即后端是 A2 修订、**不含 A3 的 409 → 422 修复**；它直接服务工作区的 `frontend/dist`，所以现在给出的是 B4 最终构建 `82219b15…`；契约规范化指纹与 C2 快照相同。要在 8810 上看 A3 修订需重启。对账里 5 组筛选的「合计 = 分组之和 = 逐页条数」数值逐组相同（126 / 80 / 46 / 108 / 126），但**分组键集合与按探测回显两项失败，原因是脚本假设了响应里的键名，未核实，不计入通过也不算缺陷**。
11. **工具限制（记录给下一轮）**：ego-browser 的 `dragAndDrop` 在 50 张卡片的长列里自动滚动超时，脚本把场景页视口设为 1440×6400 免滚动（截图仍按常规视口取）。

**完成标准对照**（开工时写下）

| 标准 | 结果 |
|---|---|
| 脚本存在并给出逐项清单、有失败 exit 1 | 达成（61 项，exit 1） |
| 最终快照上溢出复测无溢出；管理 HTTP 全过且发现 ① 为 422；22 / 22；56 / 56；1440 / 1024 / 390 截图 | 达成 |
| 管理浏览器清单无「未执行」、失败逐条定性 | **部分达成**：无 SKIP，但 E / G / H 三段中断等同于未执行；4 条失败都已定性 |
| 8810 只发 GET 对账并标明版本 | 部分达成：只发了 GET、版本已标明；2 项因脚本假设未核实 |
| 8818 / 8819 无监听、其他进程未动、运营五文件 OK、HEAD 未变 | 达成（`m5c2-isolation-before.txt`、`-after.txt`：8802 / 8804 / 8807 / 8810 PID 前后相同；B4 的 8820 / 8821 与新出现的 57860 不是本会话的进程，未动） |

**未完成与原因（不计入通过）**　E「拖到已确认提交成功」、G「注入 500 回滚」、H「真实 409 冲突」三段在脚本内中断，不是产品失败：E 报页内求值 `[role='dialog'] section[data-action-panel'] is not a valid selector`（开发轮 1 也出现过，没定位到是哪一次调用）；G、H 是提交后某个等待 15 秒超时（没定位到哪一个）。上一轮运行（同一最终快照、未重新造数）里 F 已通过，可作旁证但不单独计。

**下一条检查**（新对话从本记录恢复；范围仍是 `frontend/verification/m5` 与本地证据）
1. 给 `scenario` 的 catch 加一段状态转储（面板动作、提示、`role=status` 文案、占位数、`window.__m5cPosts`），`clickText` 改成页内 `click()`，定位 E 的报错与 G / H 的超时点。
2. 修复后重新 `snapshot` → `seed` → `start`，只重跑 `m5c_browser_manage.mjs`（HTTP 与只读回归的证据不受脚本改动影响）；预期除发现 7 外全部通过。
3. `m5c2_readonly_8810.py`：先看一眼分组与回显的实际键名再改断言，重跑并把发现 10 的两项补成通过或缺陷。
4. 发现 7 请 Codex 裁定归属与优先级；8810 是否按 A3 修订重启由 Codex 决定。

**初见审查**
1. *「三段没跑完，这轮算联验通过吗？」* 不算。通过的是 HTTP、只读回归、溢出复测与管理界面的 A–D、F、I；失败回滚与落位只有单测与 HTTP 层的证据。确信度高。
2. *「发现 7 会不会是脚本造成的？」* B 段在它之前的每一项都通过，路径只有 拖动 → Esc → 点卡片链接；两次独立运行结果相同。确信度高；原因推断为中。
3. *「8810 的两项失败是不是缺陷？」* 现有输出只说明数值相同、键名假设不成立，不能下结论。确信度中。

### M5-C · 联合验收第三轮（C3：B5 最终快照上全部联验通过——管理浏览器 79 / 79、管理 HTTP 114 / 114、只读 56 / 56 与 22 / 22、溢出 6 / 6、8810 对账 6 / 6；新发现 13–14 待裁定）· ZCode GLM-5.4，2026-12-07 21:50–22:40 CST

**状态一句话**　B5 第五段（发现 7、12 已修）之后的同一最终快照（22:20:40）上，联合验收清单全部通过：管理浏览器 **79 / 79**（拖动与点击不带 force；发现 7 由失败转为通过，同一断言未改）、管理 HTTP **114 / 114**、只读回归 **56 / 56** 与 **22 / 22**、溢出复测 **6 / 6**、8810 只读对账 **6 / 6**，`m5c_final_run.sh` 退出 0；合计 **283 项通过、失败 0、跳过 0、受阻 0**。C2 交接的三段中断（E / G / H）都是脚本自身的问题，不是产品失败，原因见「阶段一」。本轮新增三项发现（12 已由 B5 修复并在浏览器复测；13 后端语义、14 文案待裁定）并更正 C2 发现 8。自建实例已停，未改产品代码，未提交、未推送。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（改动均未提交）。ZCode，模型 GLM-5.4（`ListModels` 显示 `[current]`），思考强度高（用户指定；会话内无法读取核实。`ListModels` 列出该模型级别为 low / high / max、默认 max，确信度：中）。写入范围：`frontend/verification/m5/` 下的 C 系列脚本与 `m5c3-*` 证据、`frontend/screenshots/m5/m5c3-*/`、本记录。未改 `frontend/src`、`api/`、`pigsy_scout/`；未外联（脚本与浏览器只访问 127.0.0.1 的 8818 / 8819，8810 只发 GET）；未提交、未推送；只启停过 8818 / 8819 上命令行含 `pigsy-m5c` 的自建进程。开工基线 `m5c3-isolation-before.txt`（21:53）：8802（93499）、8804（27492）、8807（88148）、8810（71586）、8943–8946（55202–55205）等监听已登记，8818 / 8819 空闲，运营五文件 5 项 OK、无旁文件。

**完成标准对照**（开工时写下，机械判定）

| 标准 | 结果 |
|---|---|
| 阶段一：旧快照上 `m5c_browser_manage.mjs` 的 E–I 无中断，除发现 7 外全部通过 | 达成：79 项，通过 78、失败 1（发现 7）、跳过 0，exit 1（`m5c3-dev-browser-manage-6.txt`） |
| 阶段一：`m5c2_readonly_8810.py` 只发 GET，6 项全过 | 达成：6 / 6，exit 0 |
| 阶段二：B5 交付后 `rebuild`，同一最终快照上 溢出复测 / 管理 HTTP / 只读 HTTP / 只读浏览器 / 管理浏览器 / 8810 对账 全部 exit 0 | 达成：6 / 6、114 / 114、22 / 22、56 / 56、79 / 79、6 / 6，全部 exit 0；另发现 13 探针 exit 0 |
| 收尾：8818 / 8819 无监听、其他进程与运营五文件前后一致、HEAD 未变、未提交未推送 | 达成（`m5c3-isolation-after.txt`，22:22:31） |

**阶段一：三段中断的原因与修复**（都在 `m5c_browser_manage.mjs`；开发轮 `TAG=m5c3dev`，拖动带 force，不算通过的证据）
1. **E**：第 490 行选择器多一个单引号（`section[data-action-panel']`），页内求值直接抛 SyntaxError。
2. **G、H（连同 C2 的两次超时）**：场景视口不够高，鼠标落到了别的卡片上。管理态卡片高 171px，「筛选通过」50 张的列高 8999px、文档高 9269px，而脚本把视口设成 1440×6400。要拖的卡片（列内第 39 张，y=7223）与目标列「已确认」（y≈222–1200）不能同时在视口内，工具在拖动途中滚动，按下时落在另一张卡片上——两次运行里地址选中的都是 `wbop-28dbdb62…`（版本 0、没有任务），于是抽屉开了、面板不会出现，`panelOf` 超时。修复：载入后按整个文档的实际高度调够视口（`fit`），并在拖动后断言「地址选中的就是这张卡片」，落错时当场报出。发现 11「长列里自动滚动会超时」是同一原因的另一种表现。
3. **E、G、H 的「版本 +1」假设是错的**：经管理接口登记买家确认，时间线多一条验证事件和一条管理操作，版本 **+2**（契约 D2：版本 = 任务 + 事件 + 登记）。实测两张卡各只有 1 条买家确认事件与 1 条对应的管理操作，没有重复登记。**更正 C2 发现 8**：该条写的「买家确认 +1」不对，买家确认也是 +2。脚本改为按时间线新增条数核对（`now.version === d.version + 2` 且时间线恰好多 2 条）。

**对脚本的其余改动**
- `m5c2_readonly_8810.py`：两处断言缺陷。① `active_only` 分支既要求分组键集合等于全部四个状态、又要求不含 `rejected`，自相矛盾；实测响应四个键都列出，`rejected` 的 total 为 0，现按此断言。② 非 200 响应体被丢弃，422 的 `error` 取不到；现保留响应体。另把「契约规范化指纹」从只看 HTTP 200 改为必须与快照相等。
- `m5c_http_verify.py`：新增第 6 节 2 项（A3 交接项 2 要求在实例上复测）：同一版本、两个不同幂等键同时补记回复 → 一个 200、一个 409 `version_conflict`；版本只 +2，时间线只多 2 条、并发回复只 1 条。112 → 114 项。
- `m5c_board_overflow.mjs`：从只量不断改为带断言（任一 FAIL exit 1），并加测 1024；截图目录随 `TAG`。3 项 × 3 个宽度 = 6 项。
- `m5c_browser_manage.mjs`：新增 **J 段**（真实的 422 → 改正后重交成功 → 发生时间端到端）、C 段末尾一条观察（见发现 12）、`scenario` 中断时输出「卡在哪一个等待」与页面状态转储、`TAG` 决定截图目录与是否允许 force、标记文字由 `m5c2` 改 `m5c3`（只影响写进隔离库的文字）。
- `m5c_instance.sh`：新增 `reseed`（停 → 删库 → 造数 → 启动，快照不变）与 `rebuild`（停 → snapshot → seed → start）；子命令互调改用绝对路径（脚本没有可执行位）。默认 `TAG=m5c3`。
- `browser_verify.mjs`：截图目录改为 `m5c3-readonly`（原为写死的 `m5c-readonly`，C2 用 sed 临时改）；断言未动。
- 新增 `m5c_event_time_probe.py`：发现 13 的对照实验。

**发现（本轮新增；均未改实现）**

12. **前端 → B5 / Codex 裁定（中，观察）**：键盘入口也有「恢复已取消的面板」——在卡片「操作」上按 Enter → 选「买家确认」→ Esc 关闭 → 再在「操作」上按 Enter 打开同一商机，**之前选过的确认面板自动打开，表单是空的**（实测 `自动打开 buyer_confirmation`，各字段为空串、角色回到默认的买家）。与发现 7 同源（选中的动作只按商机 id 记着，关闭抽屉不清）：没有误导性的占位，但运营人员没有点动作却被带进一个空表单。是否随发现 7 一并处理请裁定；B5 新构建上的复测结果见阶段二。
13. **后端语义 → A / Codex 裁定（中）**：买家确认的发生时间填在**未来**时，服务端返回 200 并写入事件，但商机**仍是 `passed`、`progress.confirmed=false`**；而确认面板事先写明「提交后商机从『筛选通过』移到『已确认』」，成功提示也写「已按服务端结果刷新」，卡片留在原列。时间选择器没有上限，服务端也不拒绝。与 D5「截止为读取时刻」的口径自洽，属于要误操作才触发的情形，没有数据损坏。建议三选一：服务端拒绝晚于读取时刻的发生时间；界面把选择器限制到此刻之前；或成功提示说明「发生时间在未来，尚未计入状态」。复现：`sh frontend/verification/m5/m5c_instance.sh reseed` 后 `python3 frontend/verification/m5/m5c_event_time_probe.py`（三张卡各登记一次买家确认，只让发生时间不同）：

   | 发生时间 | 服务端 | 商机状态 | `progress.confirmed` |
   |---|---|---|---|
   | 1 分钟前 | 200，登记 | `verified` | true |
   | 开任务之前（2 小时前） | 200，登记 | `verified` | true |
   | 未来（2030-01-15） | 200，登记 | `passed` | false |

14. **前端文案 → B / Codex（低，B 第三段遗留项的实证）**：真实的 422（确认方不是任务列出的付款方，服务端 `action_not_allowed` 并列出可用身份）之后，面板仍提示「可以直接再次提交：内容不变时服务端按幂等键返回原记录，不会重复登记」。这句话只适用于网络失败，对业务拒绝并不适用。其余行为正确：占位撤掉、卡片回到源列原位置、已填内容不丢、版本不变；改正确认方后换新的幂等键重交成功。

**工具限制（不是产品缺陷，记给下一轮）**
- ego-browser 的 `fill` 对 `datetime-local` 只改 DOM 的值，不触发 React 的受控更新，下一次渲染就被重置为空（探针：`fill` 后点面板里的别的按钮，值变回空；用原生 setter 写入并派发 `input` 事件后，重渲染仍保留）。真实用户在选择器里选时刻走的是浏览器自己的事件，不受影响。脚本因此多了第三处页内注入 `pickTime`。
- `dragAndDrop` 的源与目标不能同时在视口内时会落到别的卡片上（见上文第 2 点）；场景页视口必须容得下整个文档。
- `page.fetch` 在新标签页上发跨源请求会被 CORS 拦下，要先 `goto`。

**阶段二：最终快照上的全量复测（22:20:39–22:22:05）**

**被测修订**　快照在 B5 第五段登记（22:20）之后取得，先核对再快照：B5 登记的 12 个源文件指纹全部一致，源码最后修改（22:13:29）早于构建（22:14:01）。证据 `m5c3-snapshot-fingerprints.txt`、`m5c3-base-manifest.txt`、`m5c3-seed.log`。
- 后端 `.py` 清单 sha256 `2b22216b914fbc63…`（与 C2 相同）；`api/opportunities.py` `c3df48c24b28bfac`、`api/tests/test_opportunities.py` `8b6b32529783a07e`、`api/openapi.json` `d4fe5afb…393c`（278206 字节），即 A3 登记的最终修订。
- 构建 `index-TbbF3R7l.js`（686671 字节）sha256 `6d9dca43638acb842c317183905edb45b475151cbb07e54938e37d3707d5f310`、`index-D7X3Ll8X.css` `779c9f28…`（未变）、`index.html` `29ee9235…`，与 B5 第五段登记的最终构建逐项相同；前端 12 个源文件与 `b5-fingerprints.txt` 全部一致。
- 快照时工作区与快照相同（6 个关键文件 same）；整轮跑完后复查，前端 12 个文件与后端 3 个关键文件仍与快照一致。浏览器实测 8819 服务的 JS sha256 也是 `6d9dca43…`，页面 `29ee9235…`。

**验证命令与结果**（`sh frontend/verification/m5/m5c_final_run.sh`，退出 0；每一步的完整输出在同目录的 `m5c3-<步骤>.txt`）

| 检查 | 结果 |
|---|---|
| 溢出复测 `m5c_board_overflow.mjs` | **6 / 6**，exit 0。1440：文档宽 1440 / 视口 1440，四列各 287px、最宽的卡片 265px；1024：1024 / 1024，378 / 356；390：390 / 390，366 / 344。三个宽度下超出所在列的卡片都是 0，每列前两张卡片的「操作」按钮 8 个里 0 个点不到 |
| 管理 HTTP `m5c_http_verify.py` | **114 项：通过 114、失败 0、跳过 0**，exit 0（含新增的并发 2 项：一个 200、一个 409 `version_conflict`，版本 2 → 4，时间线只多 2 条） |
| 只读回归 HTTP `http_verify.py`（8818） | **22 / 22**，exit 0 |
| 只读回归浏览器 `browser_verify.mjs`（8818） | **56 / 56**，exit 0；14 张截图在 `frontend/screenshots/m5/m5c3-readonly/` |
| 管理浏览器 `m5c_browser_manage.mjs`（8819） | **79 项：通过 79、失败 0、跳过 0**，exit 0；拖动与点击不带 force；14 张截图在 `m5c3-manage/`（另有溢出复测的 3 张） |
| 8810 只读对账 `m5c2_readonly_8810.py` | **6 / 6**，exit 0（只发 GET） |
| 发现 13 的探针 `m5c_event_time_probe.py` | exit 0，结果与阶段一相同 |

**发现 7、12 在最终构建上的复测**
- **发现 7 已修复（修复前失败、修复后通过，断言未改）**：B 段「Esc 之后从卡片链接再次打开同一商机：不恢复已取消的拖放」在 22:13 的 B4 构建上是 FAIL（`m5c3-dev-browser-manage-6.txt`，78 / 79：动作区限定 `verified`、占位 1 个、自动打开 `buyer_confirmation`、卡片不在源列），在 B5 构建上是 PASS（限定的目标列 null、占位 0、自动打开的面板 null、卡片仍在源列）。
- **发现 12 已修复**：C 段的观察由「自动打开 buyer_confirmation，表单为空」变为「没有自动打开」。它仍是观察项（INFO）而不是断言；B5 的单测钉住了同一行为。

**管理浏览器在最终构建上验证的（79 项）**　A：页头标识、资源只来自实例、1440 / 1024 / 390 无整页横向溢出且「操作」按钮点得到。B：拖到「已确认」的占位、动作区只列能移到该列的动作、面板说明、返回后复原、确认期间 Esc、Esc 后重开不残留。C：键盘入口打开同一面板、Esc 后焦点回到卡片。D：有任务与缺项两条商机的溯源、进度、规则决定、收益假设 / 任务 / 证据 / 时间线条数、缺失标注同接口；禁用态与原因同接口；必填留空不发请求；三个宽度下抽屉无横向溢出。E：拖到「已确认」提交后落位，计数「筛选通过」85 → 84、「已确认」5 → 6，与接口相同，详情刷新为第 4 版。F：拖到「已淘汰」有多个候选时不自动选，选「运营淘汰」后落位。G：注入的 500 之后卡片回原位、面板留错、已填不丢、版本不变；撤掉注入后重试复用同一个幂等键与同一个版本，只登记一次（第 4 版）。H：真实的 409 之后回原位、详情重读为第 4 版、表单保留；换新键按新版重交成功（第 6 版），只登记一次买家确认。J：真实的 422 之后回原位、面板列出可用的确认方、版本不变；改正后重交，发出 `2026-12-07T14:20:00.000Z`（选择器里填的北京时间 22:20），服务端保存 `2026-12-07T14:20:00Z`，抽屉时间线显示「2026-12-07 22:20 · 验证事件 · 买家确认」。I：收尾对账四列总数与已加载卡片的顺序同接口，15 + 80 + 9 + 22 = 126。

**8810 的版本**　监听进程仍是 20:33:57 启动的 PID 71586，即后端为 A2 修订、不含 A3 的 409 → 422 修复（本轮未重启、未写入）；它现在给出的前端构建已是 B5 终版（取回的 JS sha256 `6d9dca43…`），契约规范化指纹与快照相同。对账只走读取路径（A3 未改动），结论只对这些读取路径成立。

**数据来源区分**　真实数据源：无。录制样本：随库 fixtures 的路径 A 公告包与路径 B 博主候选（只读使用；8818 的 M3 只读视图读的是其冻结样本副本）。模拟：`replay_seed.py` 生成的合成补量。全部只在隔离实例的临时库，买家、供应商、博主均为虚构。最终轮：通过 283 项（6 + 114 + 22 + 56 + 79 + 6），失败 0，跳过 0，受阻 0；另有不断言的探针 1 份、观察 2 条（发现 12 的面板重现在最终构建上已消失；发现 14 的提示仍在，`m5c3-browser-manage.txt` 第 98 行）。

**证据位置**（均在被忽略的目录，只留本机）　`frontend/verification/m5/`：`m5c3-snapshot-fingerprints.txt`、`m5c3-base-manifest.txt`、`m5c3-seed.log`、`m5c3-rebuild.txt`、`m5c3-board-overflow.txt`、`m5c3-http-verify.txt`、`m5c3-http-verify-readonly.txt`、`m5c3-browser-verify-readonly.txt`、`m5c3-browser-manage.txt`、`m5c3-8810-readonly.txt`、`m5c3-probe-event-time.txt`、`m5c3-instance-status.txt`、`m5c3-isolation-before.txt`、`m5c3-isolation-after.txt`；脚本 `m5c_final_run.sh`、`m5c_event_time_probe.py`。截图 `frontend/screenshots/m5/m5c3-manage/`（17 张）与 `m5c3-readonly/`（14 张）。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「九步 86 秒跑完，是真的跑了吗？」* 每一步都有逐项清单（114 / 22 / 56 / 79 行），31 张截图的修改时间在 22:20:43–22:21:56，管理浏览器输出第 4 行记录了服务端 JS 的 sha256 `6d9dca43…`。全部在本机回环，没有网络等待。确信度高。
2. *「发现 7 通过，是不是把断言放宽了？」* 没有。同一脚本、同一断言在 22:13 的 B4 构建上失败（78 / 79），在 B5 构建上通过（79 / 79），两份输出都在。确信度高。
3. *「只读的 56 项与 22 项是在新构建上吗？」* 是。8818 与 8819 服务同一份快照的 `dist`，`http_verify.py` 核对了服务的 JS 与快照构建逐字节一致。确信度高。
4. *「版本改成 +2，会不会把重复登记掩盖掉？」* 不会。断言同时要求数出来的买家确认事件恰为 1 条、对应的管理操作恰为 1 条、时间线恰好多 2 条；重复登记会是 4。确信度高。
5. *「证据与指纹属于同一修订吗？」* 快照 22:20:40，全部步骤在其后 86 秒内完成；跑完后复查工作区与快照仍一致。确信度高。
6. *「J 段的时间是注入填的，算真实路径吗？」* 注入只替时间选择器写入它本来会产生的值（工具的 `fill` 对这类输入框不触发 React 更新，见「工具限制」），提交、幂等键、服务端保存与时间线显示都是真实的。确信度中高。
7. *「并发 2 项稳不稳？」* 结局与谁先拿到写锁无关（不同键时后到者必在版本核对处 409），开发轮与正式轮各一次通过。运行次数有限，确信度中。
8. *「8810 的 6 / 6 能说明 A3 修复吗？」* 不能。8810 仍是 A2 修订的进程，对账只走读取路径。是否重启由 Codex / A 决定。
9. *「发现 13 是缺陷吗？」* 事实部分复现了四次（界面一次、HTTP 三次，最终快照上仍成立）；是否算缺陷以及怎么处理待 Codex 裁定。与 D5「截止为读取时刻」自洽。
10. *「只验证了 Chromium？」* 是。真机与 Safari 未验证。

**阶段一证据位置**（`frontend/verification/m5/`，被忽略，只留本机）　`m5c3-isolation-before.txt`、`m5c3-dev-browser-manage-{1..6}.txt`（开发轮 6 次，最后一次是跑通的版本）、`m5c3-dev-http-verify.txt`（114 / 114）、`m5c3-dev-http-verify-readonly.txt`（22 / 22）、`m5c3-dev-board-overflow.txt`（6 / 6）、`m5c3-dev-probe-event-time.txt`、`m5c3dev-seed.log`；截图 `frontend/screenshots/m5/m5c3dev-manage/`。开发轮的证据只说明脚本可用，**不替代最终快照上的正式轮**。

**未做与待裁定**（均不计入通过）
- 发现 13（未来发生时间的买家确认登记但不生效）、发现 14（422 之后仍提示可以直接再次提交）待 Codex 裁定；发现 12 是否在浏览器清单里由观察升为断言待定（未实现）。
- 8810 仍是 A2 修订的进程，是否按 A3 修订重启由 Codex / A 决定。
- 未重跑（分属 A3、B5）：A 的 44 项、后端测试、前端单测、typecheck、lint 与构建。
- 只验证了 Chromium 模拟视口；真机与 Safari 未验证。
- C1、C2 的发现 2–4、6、9–11 本轮未复测、未处理（9 的提示「请填写数字」仍在最终输出的 D 段里出现）。

**下一条检查**
1. Codex 终审本节：核对快照、证据与 A3、B5 的指纹属于同一修订；裁定发现 13、14 与发现 12 的处理方式。
2. 8810 若按 A3 修订重启，重跑 `python3 frontend/verification/m5/m5c2_readonly_8810.py`。
3. 任一源文件指纹变化后：`sh frontend/verification/m5/m5c_instance.sh rebuild` 之后 `sh frontend/verification/m5/m5c_final_run.sh run`（或直接 `sh frontend/verification/m5/m5c_final_run.sh`）重跑全部。

未提交、未推送。本轮已到用户约定的交接线（250k），后续请在新的对话从本记录恢复。


### M5-B · 第五段：关闭抽屉后重开同一卡片残留（C2 发现 7、C3 发现 12）修复与回归 · ZCode GLM-5.4，2026-12-07 21:38–22:20 CST

**状态一句话**　发现 7 已修复：拖放确认期间用 Esc、点遮罩或浏览器返回关掉抽屉，再打开同一张卡片，不再恢复已取消的拖放。同一根因的发现 12（键盘入口选过的面板在重开后自动打开）与「已登记」提示重现一并修复。改动是两个源文件各加一段复位（+12 / 0、+11 / −1，焦点相关代码未动）和一个测试文件（+95 / −3，新增 7 项）。typecheck、全量单测（163 项）、lint（10 警告 = 基线）、构建在最终修订上均 exit 0。**真实浏览器上的复测没有做**：按指令由 C3 在第三轮阶段二完成，本会话没有访问、启停任何实例。

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `2dc2568`（改动均未提交、未推送）。ZCode，模型 GLM-5.4（`ListModels` 显示 `[current]`），思考强度高（用户指定；会话内无法读取核实。`ListModels` 列出该模型级别为 low / high / max、默认 max，确信度：中）。写入范围：`frontend/src` 的 3 个文件、`frontend/dist`（构建）、`frontend/verification/m5/b5-*` 与 `b5-src/`（证据，被忽略）及本记录。未改 C 的脚本（`m5c*`、`browser_verify.mjs`），未改 `api/`、`pigsy_scout/`，未外联。接手基线：21:39 `shasum -a 256 -c frontend/verification/m5/b4-fingerprints.txt` 12 项全 OK。用户中途收窄范围：只修实际失败的「Esc / 关闭 / 历史返回后重开残留」，已通过的焦点机制不重构，其余脚本问题归 C3。

**完成标准对照**（动手前写下，机械判定；除「修复前」一行外均在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 新增回归在修复前失败、修复后通过 | 已验证：7 项在 B4 修订上**全部失败**，各败在「重开后残留」的断言上（`b5-new-tests-before.txt`，退出 1）；修复后通过 |
| 2 `npm run typecheck` | 已验证：退出 0 |
| 3 `npx vitest run` 退出 0 且 156 项不回退 | 已验证：8 个文件 **163 项**通过（156 + 7），退出 0 |
| 4 `npx oxlint` 0 错误、警告 ≤ 10 | 已验证：0 错误、**10 警告**（= 基线，10 处位置与 B4 相同），退出 0 |
| 5 `npm run build` 退出 0，源码与构建指纹写入本记录 | 已验证 |
| 6 改动只在 `frontend/src` 与本记录（另有被忽略的证据和构建产物）；不提交不推送；不访问、不启停任何实例；现有服务与运营文件前后一致 | 已验证（见「监听与运营文件」）。8818 / 8819 的 PID 在本会话期间变化，是 C2 / C3 重启自己的实例，本会话没有执行过启动或停止命令 |

**根因**
- 页面 `routes/opportunities.tsx`：拖放预演 `moving` 与操作入口 `panel` 是页面状态，只在面板「返回 / 成功 / 失败」时更新。关闭抽屉的三种方式都只是去掉地址里的 `selected`，不经过这些回调；显示时靠 `selectedId === moving.id`、`panel.id === selectedId` 挡住，状态本身还在，重新打开同一张卡片就恢复。
- 抽屉 `routes/opportunity-drawer.tsx`：在动作区选中的动作 `picked` 与「已登记」提示 `notice` 同理。原注释「关闭后不再沿用，不需要 effect 复位」只对「换一条商机」成立，对「重开同一条」不成立。`picked` 即 C3 发现 12。

**改动**
- 两处都用「渲染期间按上一次的值复位」（React 文档 *You Might Not Need an Effect* 里调整 state 的写法）：记下上一次的 `selected`，它**从有变成没有**时清掉本轮状态。页面只清 `confirm` 那一种 `moving` 与 `panel`；`done`（已提交、等各列按服务端刷新）保留，卡片照旧落到新列，8 秒兜底不变。抽屉清 `picked` 与 `notice`。
- 只在 `selected` 真正变化时复位，不按 id 比对：拖放是先记下预演、地址随后才更新（路由的更新晚一次渲染），按 id 比对会把刚开始的拖放清掉。

**走过的两段弯路（如实登记）**
1. 第一版「按 id 比对 + effect」：既有 3 条拖放用例与新 3 条拖放用例全部变红（`expected null not to be null`，占位没有出现），原因见上一条。
2. 改成「`selected` 变化时」的 effect 后该文件 24 / 24 通过，但 oxlint 警告 10 → 13：两处 `react(set-state-in-effect)`、测试文件一处 `react(globals)`（渲染时改写模块变量）。改为渲染期间复位、测试里的返回改成真实的测试按钮后回到 10，没有用任何 disable 注释。

**回归用例**（`opportunity-manage.test.tsx` 新增 `describe('关闭抽屉后不残留')` 7 项；本文件合成桩，不含真实、演示服务或回放数据）

| 用例 | 钉住的行为 |
|---|---|
| 拖放确认期间关闭抽屉 × 3（Esc / 点遮罩 / 浏览器返回） | 占位撤掉、卡片回源列；从卡片链接重开同一张：无占位、动作区不限定目标列、不自动打开面板、卡片仍在源列、没有发出提交 |
| 面板还开着时关闭抽屉 × 3（同上三种） | 「操作」Enter → 选「供应商报价」→ 关闭 → 再「操作」Enter：不自动打开面板、没有发出提交 |
| 已登记提示 × 1（Esc） | 提交成功后关闭，重开同一张不再显示「已登记」 |

三种关闭在 jsdom 里的驱动方式：Esc 是键盘事件；点遮罩是点击 `[data-slot="sheet-overlay"]`（该组件没有关闭按钮，遮罩是唯一的点击关闭入口）；浏览器返回是内存路由上的 `navigate(-1)`，与真实返回键一样是地址回退、不经过界面的关闭回调。测试辅助的改动：`open(url, { back: true })` 多渲染一个测试专用的「浏览器返回」按钮（只在用到返回的 6 项里出现），`Location` 与 `pick` 的签名没有改变行为。

**验证命令与结果**（在 `frontend/` 下执行，输出存 `frontend/verification/m5/`）

| 检查 | 命令 | 结果 |
|---|---|---|
| 修复前基线 | 临时把两个源文件还原成 B4 内容（指纹核对为 `c8d460b2…`、`7bc2d9d1…`）后 `npx vitest run src/opportunity-manage.test.tsx -t "关闭抽屉后不残留"` → `b5-new-tests-before.txt` | `Tests 7 failed | 17 skipped`，退出 1。拖放 3 条败在 `freshOpen` 的占位断言，面板 3 条败在面板断言，提示 1 条败在「已登记」断言 |
| 还原核对 | 还原修复版后 `cmp` 与 `shasum -a 256` 对照保存的副本 | 两个文件逐字节一致 |
| 单文件 | `npx vitest run src/opportunity-manage.test.tsx` → `b5-new-tests-after.txt` | 24 项通过，退出 0 |
| 类型 | `npm run typecheck` → `b5-typecheck.txt` | 退出 0 |
| 全量单测 | `npx vitest run` → `b5-vitest.txt` | 8 个文件 163 项通过，退出 0 |
| lint | `npx oxlint` → `b5-oxlint.txt` | 0 错误、10 警告，退出 0 |
| 构建 | `npm run build` → `b5-build.txt` | 退出 0（22:14:01） |

两个源文件的最后修改 22:13:29、测试文件 22:12:22，上表全部检查都在此之后执行。

**指纹（最终修订）**
- 源码：`frontend/verification/m5/b5-fingerprints.txt`（与 B4 同一组 12 个文件）。相对 B4 只有 3 个文件不同，其余 9 个（含契约 `api/openapi.json` `d4fe5afb…393c` 与 `schema.d.ts` `173ad0e5…`）未变：

| 文件 | sha256 | 相对 B4 |
|---|---|---|
| `routes/opportunities.tsx` | `9dd294e4505ec883a7debb9496e6cc4158d0de8dc3d33bdcefb197115c49b648` | 改（+12 / 0） |
| `routes/opportunity-drawer.tsx` | `0127a531eca81b19a45bc0f0003b4e5ee2fdceb9ac0bd882b241a8ad5828354b` | 改（+11 / −1） |
| `opportunity-manage.test.tsx` | `c9a39fa09c958066974ba4b561ead77a068bc2430bb207b3447639e28ed71075` | 改（+95 / −3，17 → 24 项） |

- 相对 B4 的完整 diff：`frontend/verification/m5/b5-src/*.diff`。它们由 `b5-src/reconstruct.py` 从终版反推出 B4 副本（三个副本的 sha256 都等于 B4 指纹）再 `diff -u` 得到，所以就是本轮的全部改动。
- 构建：`index-TbbF3R7l.js` 686.67 kB（gzip 216.29 kB，686671 字节）sha256 `6d9dca43638acb842c317183905edb45b475151cbb07e54938e37d3707d5f310`；`index-D7X3Ll8X.css` 66561 字节 `779c9f28…`（未变）；`boar-Be2jxIXl.png`（未变）；`index.html` `29ee9235…`。全值见 `b5-build-fingerprint.txt`。
- 8810 按请求读工作区的 `frontend/dist`，自 22:14 起给出的是这个构建。

**监听与运营文件**　21:38（开工时的命令输出，未另存文件）：8802（93499）、8804（27492）、8807（88148）、8810（71586）、8943–8946（55202–55205）、8818（99808）、8819（99807）。22:17（`b5-listeners-after.txt`）：前五组相同；8818（16416）、8819（16415）。本会话没有执行过任何启动或停止命令，也没有向任何实例发过请求，全部检查是 jsdom 单测与本地构建。运营五文件 `shasum -c data/ui2-m5/ops-fingerprints.txt` 5 项 OK、退出 0，`data/ops-001`、`data/ops-002` 无 `-wal` / `-shm` / `-journal`（`b5-ops-fingerprints.txt`）。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「为什么不是 `moving.id !== selectedId` 就清？」* 试过，会把刚开始的拖放清掉（见弯路 1）。确信度高。
2. *「为什么不用 effect？」* 为了不增加警告；两种写法在这 7 项下结果相同（effect 版也是 24 / 24）。现在的写法复位发生在同一次提交里，不多一次渲染。确信度高。
3. *「抽屉开着时地址直接从 A 变到 B，A 的状态不清。」* 界面到不了：抽屉是模态的，拖放、操作、卡片链接都在抽屉关着时才写 `selected`；历史里带 `selected` 的条目两侧都是不带的。按代码推理，没有用例。确信度中。
4. *「提交成功后各列还在刷新时关掉抽屉呢？」* `done` 占位保留到各列刷新完成或 8 秒兜底，与修复前相同。没有「关闭时」的直接用例。确信度中。
5. *「`picked`、`notice` 超出退回范围？」* 同一根因：只按商机 id 记着、关闭不清。`picked` 就是 C3 发现 12；`notice` 是重开后再次显示上次的「已登记」。各一两行，可退回。确信度高（范围是我的判断）。
6. *「jsdom 等于真实浏览器吗？」* 不等于。真实拖动、真实返回键、退场过渡期间的时序都没有在本轮验证，由 C3 阶段二在 8818 / 8819 复测。对三种关闭在真实浏览器里同样成立的确信度：中（状态只取决于 `selected` 的变化，与运行环境无关；但这是推理）。
7. *「焦点机制动了吗？」* 没动：diff 里抽屉的焦点 effect 与 `Sheet` 均未改。唯一相关变化是关闭后 `panel` 变为 null（以前留着），重开时与以前一样由入口重新设置。既有「键盘入口与拖放打开同一个确认面板」（断言焦点落在动作区）在全量里通过。确信度高。
8. *「回归是不是凑出来的？」* 最终用例在 B4 修订上 7 项全败，且都败在残留断言，不是超时或找不到元素。确信度高。

**未做与待裁定**（均未改）
- 真实浏览器复测（C3 第三轮阶段二）。
- C3 发现 13（发生时间在未来仍返回 200、状态不变）、发现 14（业务拒绝后仍提示「可以直接再次提交」）、C2 发现 9（数量框留空提示「请填写数字」）：不在本轮收窄后的范围，待 Codex 裁定。
- 构建产物 686.67 kB，继续超过 500 kB 提示线。

**下一条检查**
1. C3：`sh frontend/verification/m5/m5c_instance.sh rebuild` 后在最终快照上复测。预期：发现 7 由失败变通过；发现 12（「操作」Enter → 选动作 → Esc → 再 Enter）不再自动打开面板。建议脚本补「拖放确认期间点遮罩」「拖放确认期间浏览器返回」两种关闭后的重开。
2. 请 Codex 复核本节：`b5-src/` 的三个 diff、`b5-fingerprints.txt` 与各项证据是否属于同一修订，并裁定发现 9、13、14。
3. 任一源文件指纹变化后，重跑本节全部检查并更新构建指纹。

未提交、未推送。

## Codex 终审 · 2026-12-07 · M5 内部隔离验收通过

基线 2dc2568。ZCode GLM-5.4 高。按 A3 后端 c3df48c2、契约 d4fe5afb、B5 构建 6d9dca43 与 C3 阶段二快照核对。复核任务归属双重校验、事务与 Demo 收尾、重复任务 422 与冲突 409、报价选择、看板宽度、深分页续查、取消状态复位及测试。七个取消回归、前端 163 项、API 172 项通过。业务层沿用 A2 的双版本各 999 项。C3 共 283 项通过，含仅在 A2 实例 8810 上做的 6 项只读对账。录制和模拟数据，不代表生产联验。

发现 7、12 关闭。保留表头排序、看板独立排序、Scout 默认列表及现有卡片名称。采用浏览器命中测试，无需固定 CSS 类名。发现 9 的数量提示可接受。发现 13 按读取截止时间计数，未来反馈会保存但暂不计入，下一轮优先加发生时间上限和提示。发现 14 应将业务拒绝与网络重试提示分开。收件方说明、构建拆包、异常断电后孤立 Demo 清理留待后续。03-390-board.png 实际为桌面，窄屏依据 00-probe-board-overflow-390.png 与实测布局记录。未检验真机、Safari 或线上写入。未提交推送。
