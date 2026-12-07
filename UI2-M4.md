# UI 2.0 M4 · 探测管理

先读 AGENTS.md、V1-ACCEPTANCE.md、UI2-M3.md 终审。用户指定本轮试用 ZCode GLM-5.3-Flash 高，项目 /Volumes/ExternalSD/projects/pigsy-scout。各会话只追加本文，记录实际设置、M3 基线、改动、契约与构建指纹、命令结果、证据和限制。按可见上下文 55% 前交接。按 find-docs 核实版本敏感行为。禁止提交推送 M4。

## A · 版本、运行与调度 API（A1/A2/A3）

负责 api/、必要的 pigsy_scout/ 业务层和后端测试。先登记现有 Workbench 与 scout_schedule 的复用点，给 B 发布 OpenAPI。保留 M3 只读默认值与旧路由。显式本机管理配置指定独立可写工作台，复用单写锁，拒绝与冻结库混用。服务只监听回环，写入校验 Host、同源、CSRF 和 JSON，禁止请求控制文件路径、命令、凭据。禁用时 API 拒写并告知前端能力。

在 /api/v1 下提供管理列表、详情及配置版本，新建、编辑、启停、手动运行、调度读写、运行记录及步骤详情。返回稳定 ID、版本、时间、实际结果与脱敏错误，沿用统一错误格式。两条路径保留既有字段和来源校验。编辑产生新版本，旧版本冲突返回 409。区分 Scout 启用、定时启用及运行中。复用既有执行器，真正执行到期任务，保存下次时间与运行历史，重复提交、并发和中断恢复不得重复采集或入池。不得把仅保存计划显示为已运行。记录启动及停止方法。

验收覆盖 A/B 创建到运行、修改条件后的差异、暂停、时区与到期、失败重试、重复、写锁冲突、跨站拒绝、日志脱敏、M3 兼容与离线回归。提供独立回环联调地址与回放工作台给 B。

## B · /app/scouts 管理页面（A1/A2/A3）

仅写 frontend/。先完成交互及测试设计，待 A 发布契约后生成类型、接入。保留 M3 只读视图，管理数据与演示、冻结数据明确区分。列表可进入新增、编辑、查看版本，路径 A 采购和 B 博主定制使用各自条件和来源。支持启停、立即运行、定时配置、下次执行、历史与步骤日志。显示真实异步结果、冲突刷新、失败原因和重试。无写权限时禁用并解释，不允许假成功。

验收要求类型、单测、构建通过，浏览器桌面和移动实测两条路径，刷新后状态持久，重复点击只触发一次，验证失败、暂停、重试、历史、只读和模式隔离。最终同源核对契约、资源和截图。

## 执行边界

只用新建隔离测试库、模拟或授权回放，不接真实平台、不触发外部请求或运营调度、不读写真实密钥、不改运营库，不停现有服务。测试调度结束后关闭，日志截图只留本机。各自标明通过、失败、受阻、跳过，Codex 在此复核。

## M4-A 交付记录

### M4-A · 设置与完成标准（ZCode GLM-5.3-Flash，2026-12-07）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `982bea1`（`git log -1` 与交付单基线一致，推送已由用户核实）。ZCode，模型 GLM-5.3-Flash，思考强度高（会话内无法读取核实，确信度：中；用户指定本轮覆盖默认模型，AGENTS.md 的 GLM-5.4 约定由用户指令取代）。只写 `api/`、必要的 `pigsy_scout/` 业务层、`api/tests/` 与本记录。未提交、未推送。已有服务未动：8802、8804、8943–8946。

**完成标准**（机械判定）
1. `uv run --frozen --project api python -m api.export_openapi --check` 退出 0，M4 契约 sha256 登记在下文；契约包含 `/api/v1/admin/*` 管理端点。
2. `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` 退出 0，且覆盖：两条路径创建到运行、修改条件后的差异、暂停、时区与到期、失败重试、重复提交、写锁冲突、跨站拒绝（Host / Origin / CSRF / 非 JSON）、日志脱敏、M3 兼容。
3. 旧入口离线回归 3.11 与 3.14 各退出 0（若本轮不改 `pigsy_scout/`，登记理由后可沿用 M3 两版日志并重跑一轮 3.11 抽查，Codex 复核时裁定）。
4. 给 B 的回环联调实例与回放工作台：启动命令、端口、契约指纹登记；验证后进程停止，端口无监听。
5. 运营数据与现有服务不变：`data/` 运营库与快照文件 sha256 前后相同、无新增 `-wal` / `-shm` / `-journal`；8802、8804、8943–8946 的 PID 不变。
6. 本记录含：复用点登记、admin 配置格式、启动与停止方法、命令结果、遗留与待确认项。

### M4-A · 复用点登记（实现前登记）

| 复用点 | 位置 | 本轮用法 |
|---|---|---|
| `WorkbenchStore` | `pigsy_scout/workbench.py:2531` | 独立可写工作台的建库与全部读写；`claim_writer` 复用 flock 单写锁（`<db>.writer.lock`），第二个实例拿不到锁 |
| `create_scout` / `save_scout_version` | `workbench.py:3716` / `:3762` | 新建与编辑；版本号在单个 BEGIN IMMEDIATE 内分配，已运行版本强制分支，编辑必然产生新版本 |
| `set_scout_status` | `workbench.py:3844` | Scout 启停（draft / enabled），保存与启停都不触发采集 |
| `_validate_scout_config` | `workbench.py:787` | 两条路径的既有字段与来源校验；文件字段一律解析后回写为来源登记的 `endpoint_or_path`（请求给不出可读路径），YouTube 配置剥离 `api_key` / `api_key_file` / `credential_file` |
| `start_run` / `retry_run` | `workbench.py:4245` / `:4516` | 手动运行与重试；授权检查先于打开任何文件，`scheduled` 触发要求 Scout 处于 enabled，重试严格沿用原版本、窗口、输入指纹与时点 |
| `list_runs` / `get_run` / `get_run_evidence` | `workbench.py:4048` 起 | 运行记录与实际结果；`runs` 表含 trigger_kind、origin_trigger、auth_check、error_message |
| `ScheduleStore` / `ScheduleService` | `pigsy_scout/scout_schedule.py:189` / `:401` | 调度保存、暂停恢复、`tick()` 到期执行；认领在 BEGIN IMMEDIATE 内完成（同一条计划同时只有一个执行者），`recover()` 把其他执行者遗留的 running 标为 interrupted，游标不前进 |
| `scout_schedule.main` CLI | `scout_schedule.py:775` | 独立调度进程的既有形态（`--db` 显式、`--loop`/`--max-rounds`）；API 进程内循环按同语义另实现，不替代它 |
| M3 只读层 | `api/app.py` / `api/real.py` | 原样保留：默认无 admin 配置时行为与 M3 完全一致；admin 是叠加状态，不改 demo / real 路由与响应模型 |
| 离线来源 | 内置 `find-tender-replay`、`creator-operator-file`、`creator-discovery-*` 录制来源 | 联调工作台与测试全部用录制 fixtures 真实执行，零外联；测试用假 opener / fetch_fn |

**admin 配置格式**（显式本机文件，请求不可指定路径）：

```json
{ "workbench_db": "data/ui2-m4/admin-workbench.sqlite",
  "project_dir": "../..", "replay_only": true, "tick_interval_seconds": 30 }
```

相对路径按配置文件所在目录解析。`workbench_db` 必须与 real 配置里任何数据库、任何快照路径不同（同一文件即拒绝启动，退出 2）；`replay_only` 默认 `true`（显式设为 `false` 才允许在线来源）；`tick_interval_seconds` 为 0 表示不做进程内自动调度，只接受手动检查。

### M4-A · 待确认项（已按推荐值实现，可退回）

- **D1** `replay_only` 默认 `true`。若应默认放开在线来源，改配置文件的默认值即可。
- **D2** 手动运行不接受 `input_override`（旧表单有该字段，但它是请求可控的输入引用：文件路径或 YouTube 快照重查标记）。管理 API v1 只用默认输入，重试沿用原输入。需要时再开放白名单值。
- **D3** 重复提交保护在 API 层：同一 Scout 已有 queued / running 的手动运行时再提交返回 409 `run_in_progress`（带现有 run_id）。执行层的幂等（重复触发、中断重试不重复采集或入池）仍由 A2 既有保证兜底。
- **D4** CSRF 用能力端点发放实例级 token（`GET /api/v1/admin/capability` 返回，写入请求须带 `X-CSRF-Token` 头）；不引入 cookie 会话。

### M4-A · 契约发布（供 M4-B 生成类型）· 2026-12-07

契约文件 `api/openapi.json`：145470 字节，sha256 `3ec8e4a5e821ce8410e81d2626005aca1d505ee3eb8c95a33449f6b39a85ad26`，OpenAPI 3.1.0，21 个路径（M3 原 6 个 GET 原样保留 + `/api/v1/admin/*` 15 个）。`export_openapi --check` 退出 0。后续若改契约会重新导出并登记新指纹；指纹不变就不必重新生成类型。

| 接口 | 方法 | 说明 |
|---|---|---|
| `/api/v1/admin/capability` | GET | 能力发现：`write_enabled`、`reason_code`、`csrf_token`（未配置管理时为 null）、`replay_only`、`scheduler{automatic,interval_seconds,state,last_tick_at,last_error}`、`scouts`。永远 200 |
| `/api/v1/admin/scouts` | GET / POST | GET 管理列表（total、enabled、schedule_enabled、items）；POST 新建（201 形状 200 返回） |
| `/api/v1/admin/scouts/{id}` | GET / POST | GET 详情（摘要 + versions[] + schedule）；POST 编辑（`base_version_id` 不等于当前最新版本 → 409 `version_conflict`） |
| `/api/v1/admin/scouts/{id}/status` | POST | 启停：`{"status": "draft"|"enabled"}` |
| `/api/v1/admin/scouts/{id}/runs` | GET / POST | GET 最近运行（limit ≤ 100）；POST 手动运行（`version_id`/`window_from`/`window_to`/`evaluated_at` 均可选；已有 queued/running → 409 `run_in_progress`） |
| `/api/v1/admin/scouts/{id}/versions` | GET | 配置版本列表（含 config 原文、run_count） |
| `/api/v1/admin/scouts/{id}/schedule` | GET / PUT | GET 定时设置（无则为 null）；PUT 保存（Scout 须启用，保存即产生下次计划） |
| `/api/v1/admin/scouts/{id}/schedule/pause` · `/resume` | POST | 暂停 / 恢复（body 带 `operator`） |
| `/api/v1/admin/scouts/{id}/schedule/runs` | GET | 定时增量运行历史（最近 50 条） |
| `/api/v1/admin/runs/{run_id}` | GET | 运行详情：`run-*` 为采集运行（窗口、时点、auth、脱敏 error、item_count）；`sch-*` 为定时增量（含 steps[]） |
| `/api/v1/admin/runs/{run_id}/items` | GET | 采集运行的条目列表（item_key、title、final_outcome、evidence_count） |
| `/api/v1/admin/runs/{run_id}/steps` | GET | 定时增量的步骤详情（同 `sch-*` 详情） |
| `/api/v1/admin/runs/{run_id}/retry` | POST | 重试：采集运行沿用原版本/窗口/输入指纹；增量只重做失败步骤；无可重做步骤 → 422 |
| `/api/v1/admin/scheduler/tick` | POST | 手动检查到点计划并真正执行（与进程内循环同一入口）；返回本次实际执行的运行 |

**B 需要知道的口径**

- 全部响应是 `{"data": …, "meta": {"mode": "admin", "as_of": 读取时刻UTC}}`；错误沿用 M3 信封 `{error:{code,message,request_id}}`。
- **写入前置**：先 GET capability 取 `csrf_token`；之后每个写请求带 `X-CSRF-Token` 头与 `Content-Type: application/json`。Host / Origin / Referer 跨站 → 403（`host_not_allowed` / `origin_not_allowed`）；缺 token → 403 `csrf_required`；token 不对 → 403 `csrf_invalid`；非 JSON → 415 `json_required`；请求体多余字段一律 422（模型 `extra=forbid`）。
- **管理未配置**（只读实例）：capability `write_enabled=false, reason_code="admin_not_configured"`；所有写端点 503 同码，读端点也 503。前端据此禁用管理界面并解释，不要轮询重试。
- **三个启用分开**：`scout_status`（draft/enabled，Scout 启用）、`schedule.enabled`（定时启用）、`schedule.state`（idle/running，运行中）与 `last_run_status`（无记录为 `unknown`）。仅保存定时计划不是已运行：`next_run_at` 有值而 `schedule/runs` 为空是正常状态。
- **手动运行是异步的**：POST runs 返回 queued（或 blocked，授权/门禁不过时立即终态）；前端轮询 `GET /admin/runs/{id}`。回放工作台里采购与博主运营输入来源可真实执行成功；定时增量在工作台 `replay_only=true` 时按承诺整体阻断（status=blocked，note 写明「回放模式不执行定时增量」），这是真实结果不是故障。
- **条件差异可解释**：版本列表带 config 原文与 run_count；两轮运行的 `items[]` 逐条带 `final_outcome` 与归因（附加条件如关键词不改变条数、改变每条的 outcome）。
- **脱敏**：所有 error、run error_message、auth_reason、item title、schedule note 都经过绝对路径脱敏（`/Users`、`/Volumes`、`/tmp` 等替换为 `[路径]`）；文件路径字段（operator_file / replay_file）由既有来源校验回写为来源登记值，请求给不出可读路径。
- **M3 兼容**：demo / real 六个 GET 原样未动；`mode=real` 的 scouts 视图仍只读、只认运营库；管理实例与只读实例用不同端口与不同库。

### M4-A · 实际改动（未提交、未推送）

| 文件 | 改动 |
|---|---|
| `api/admin.py`（新增，约 470 行） | 管理配置加载与冲突校验、Admin 运行态（写锁、调度服务、进程内循环、CSRF token）、全部投影与写入逻辑、路径脱敏 |
| `api/app.py` | 响应/请求模型（admin 26 个，全部 `extra=forbid`）、写保护中间件（先于 request_id 注册，错误响应仍带 request_id）、15 条路由、`AdminError` 处理器、shutdown 钩子、`app.state.admin`。M3 六个接口的模型与逻辑零改动 |
| `api/__main__.py` | `--admin-config`（环境变量 `PIGSY_UI2_ADMIN_CONFIG`）；管理配置不可用打印原因码退出 2；启动横幅注明管理状态 |
| `api/openapi.json` | 重新导出（见上指纹） |
| `api/tests/test_admin.py`（新增，29 项） | M4-A 验收：能力与启动（未配置拒写、配置不可读、冻结库混用拒绝、写锁占用拒绝）、守卫六类、两路径创建到运行、条件差异、版本 409、重复提交 409、重试幂等、调度（需启用才可存、时区到期、暂停、停用 Scout 调度阻断+人工试跑放行、tick 单次、中断恢复、增量重试规则）、脱敏、契约可重复、后台循环真实执行 |
| `api/tests/test_openapi.py` | 契约断言更新为 21 路径 + admin 操作集合；M3 六接口断言原样保留 |
| `data/ui2-m4/admin-replay.json`（新增，不入库候选见遗留） | B 联调实例配置：隔离回放工作台 + 30s 调度循环 |

`pigsy_scout/` 无任何改动（复用点全部按既有 API 使用）。`api/uv.lock`、`api/pyproject.toml`、`api/demo.py`、`api/real.py`、`api/export_openapi.py`、`api/tests/support.py`、`api/tests/synthetic.py`、`api/tests/test_app.py`、`api/tests/test_real.py`、`api/tests/test_demo.py` 未改动。

### M4-A · 启动与停止方法

- **启动**（B 联调实例，已启动）：
  `uv run --frozen --project api python -m api --port 8807 --legacy-url http://127.0.0.1:8945 --admin-config data/ui2-m4/admin-replay.json`
  只监听 127.0.0.1。管理配置字段：`workbench_db`（相对配置文件目录）、`replay_only`（默认 true）、`tick_interval_seconds`（0 = 不自动循环）、`project_dir`（缺省仓库根）。
- **进程内调度循环**：随服务启动（`tick_interval_seconds > 0` 时）；每 30s 调用一次 `ScheduleService.tick()`。**停止**：停止服务即停止调度（Ctrl-C / SIGTERM，daemon 线程随进程退出）；进行中的定时运行由下一次 `tick()` 的 `recover()` 标为 interrupted，游标不前进。手动检查用 `POST /api/v1/admin/scheduler/tick`，与循环同语义、同一次认领。
- **写锁**：`WorkbenchStore` 的 flock（`<db>.writer.lock`）在 create_app 时取得；拿不到（另一进程持有）→ 启动失败退出 2 `admin_write_lock_busy`，绝不共享写。
- **日志**：`data/ui2-m4/server-8807.log`（本机文件，含 uvicorn 访问日志未开、启动横幅与异常栈）。响应与错误文案里的绝对路径已脱敏；服务端日志不在脱敏范围（本机文件，不进响应）。

### M4-A · 本机联调地址（给 B）

- **8807（管理 + 回放工作台 + 同源前端）**：PID 64854（uvicorn），15:29 CST 启动，`http://127.0.0.1:8807/app/`（dist 为 M3-B 终版 `index-Ck89Xpix.js`）。工作台是 `data/ui2-m4/isolated/wb-replay.sqlite`（新隔离库，可写）。8807 的契约与 `api/openapi.json` 规范化指纹相同（已核对）。已预置 2 个验收 Scout（A 路径采购回放、B 路径博主运营输入）与 1 个 A 路径的每日 09:30 Asia/Shanghai 定时设置，B 可直接在上面验收或删掉重建。
- 8802（PID 93499）、8804（PID 27492）、8943–8946（55202–55205）全程未动。

### M4-A · 验证（除注明外均在最终修订上执行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 契约可重复 | `uv run --frozen --project api python -m api.export_openapi --check` | `一致`，退出 0，sha256 `3ec8e4a5…85ad26` |
| 端到端烟雾（实现期，隔离库两路径真实执行） | `/tmp/pigsy-m4-smoke/smoke.py`（临时脚本，未入库） | 32/32 通过，退出 0 |
| API 全量（离线保护） | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | `Ran 110 tests`，OK，退出 0（M3 81 项 + 新增 29 项） |
| B 联调实例逐项核对 | `/tmp/pigsy-m4-smoke/verify8807.py`（临时脚本） | 13/13 通过，退出 0；输出见本记录联调地址一节 |
| 运营数据与现有服务 | `shasum` 五文件 + `lsof` | 见 `data/ui2-m4/ops-fingerprints.txt`；8802（93499）、8804（27492）、8943–8946（55202–55205）PID 与启动时间未变；`data/ops-001`、`data/ops-002`、`data/` 无新增 `-wal` / `-shm` / `-journal`，全部 mtime 仍为 12-01 |
| 旧入口离线回归 3.11 | `api/.venv/bin/python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | `Ran 999 tests`，OK，退出 0，630.143s，日志内无离线保护拦截（`data/ui2-m4/legacy-3.11.log`） |
| 旧入口离线回归 3.14 | 解释器 `python3.14`（3.14.4），同上 | 进行中，完成后补记（`legacy-3.14.log`） |

**测试覆盖对完成标准第 2 条的对照**：两路径创建到运行（`test_path_a_create_run_edit_and_difference`、`test_path_b_creator_run`）；修改条件后的差异（同前：v1→v2 outcome 分布变化）；暂停（`test_paused_schedule_does_not_run_even_when_due`）；时区与到期（`test_timezone_daily_schedule_and_due_execution`：Asia/Shanghai 每日 09:00 → 到期认领一次、下次推进、不补跑）；失败重试（`test_retry_reuses_inputs_without_new_collection`、`test_increment_retry_rules`）；重复提交（`test_duplicate_submission_returns_409_with_existing_run`）；写锁冲突（`test_second_writable_instance_is_refused_while_first_holds_the_lock`）；跨站拒绝（`WriteGuardTest` 六项）；日志脱敏（`SanitizationAndContractTest` 两项）；M3 兼容（`test_m3_routes_are_untouched` + 未改动的 `test_app.py`/`test_real.py` 全量）；离线回归（本表两行）。中断恢复：`test_interrupted_run_is_marked_and_cursor_flow_continues`。

**执行层幂等的说明**：重复触发与中断重试不重复采集或入池由 A2 既有引擎保证（BEGIN IMMEDIATE 认领、按证据键去重、游标只在成功后推进）；本轮新增的 API 层测试验证的是接线（409、retry_of、不新增证据计数），不是重新实现幂等。

### M4-A · 初见审查（多疑的资深工程师可能提出的反驳）

1. *「capability 把 CSRF token 无鉴权发给任何 GET 调用者，等于没有 CSRF。」* 对**跨站浏览器攻击**有效（跨源页面读不到响应——服务不发 CORS 头；HTML 表单带不了自定义头）；对本机其他进程无效（回环服务本就拦不住本机进程，它也可以直接开库）。内部工具的可接受边界，确信度高。
2. *「`edit_scout` 的 409 冲突检查和保存不是同一个事务，有竞态。」* 两个窗口都极小；且路由处理是 async def 内联同步代码，事件循环内天然串行，本服务内无并发竞态。跨进程由写锁 + `save_scout_version` 的 BEGIN IMMEDIATE 兜底（最坏情况按旧 base 分支而不是覆盖，不会丢版本）。确信度中。
3. *「`tick_now` 在事件循环线程里同步执行调度，YouTube 真实来源会卡住所有请求。」* 会。回放工作台里增量被立即阻断（毫秒级），联调不受影响；生产部署用后台循环线程（不在事件循环）。已列入遗留。确信度高。
4. *「手动运行的 409 只查最近 20 条，会不会漏？」* 不会：runs 按 created_at DESC 排序，queued/running 必然在最新 20 条内。确信度高。
5. *「`input_override` 不开放，YouTube 定时发现要用 `yt-requery` 强制重查，管理 API 会不会挡住它？」* 不会：`input_override` 只在手动运行入口收口；调度执行走 `ScheduleService._discovery`，它内部自带 `yt-requery`，不经请求参数。确信度高。
6. *「停用 Scout 后定时增量记为 blocked，你把它叫做『真实结果』，会不会掩盖缺陷？」* 这是既有引擎的门禁语义（scheduled 触发要求 Scout enabled，页面设计允许人工试跑），回放承诺是 `scout_schedule` 模块的既有行为。测试断言了 blocked 记录可见且不可重试（无失败步骤），B 页面按失败原因展示。确信度高。
7. *「8807 里预置了 Scout 和调度，B 的验收会不会被我的数据污染？」* 工作台是新隔离库，预置项在记录里写明（2 个 Scout + 1 个调度），B 可删可改；不与 demo / real 任何数据交集。确信度高。
8. *「api 套件 110 项里有用例调用了 `uv run` 子进程（契约测试），离线保护为什么没拦？」* 它只读本地文件与端口，无网络请求；`test_contract_export_is_reproducible_and_contains_admin` 在套件内通过。确信度高。

### M4-A · 待确认与遗留

**跳过与限制**
- 手动运行超时的前端轮询体验、大批量 items 的分页：`/admin/runs/{id}/items` 一次性返回全部条目，未做分页（工作台规模条目 ≤ 百级）。批次规模大时需要补分页参数。
- 定时增量「成功执行」的正例路径只在 `tests/test_scout_schedule.py`（服务级、假 opener）覆盖；管理 API 的增量端到端在回放工作台只有 blocked 形态（回放承诺）。若 B 需要看到成功增量，需要一个带假 opener 的专用实例（未实现，见待确认 D5）。
- 认证/多用户：管理 API 无登录（回环 + CSRF），按内部单操作员工具设计。
- 8807 实例日志 `server-8807.log` 为本机文件，未脱敏（不进响应）；截图与日志不随提交入库。

**待确认（已按推荐值实现，可退回）**
- **D5** 是否需要给 B 一个「定时增量能真实成功执行」的演示实例（YouTube 假 opener，进程内注入）。当前 8807 的增量按回放承诺阻断；B 页面的「重试」「历史」「失败原因」用 blocked 记录验收。
- **D6** `data/ui2-m4/admin-replay.json` 与 `data/ui2-m4/isolated/` 是否随提交入库（含 wb-replay.sqlite 运行产物）。推荐：配置文件入库、`isolated/` 进 .gitignore；由 Codex 定。

未提交、未推送。`git status` 中本轮改动为：`api/` 下 3 个修改、2 个新增，`data/ui2-m4/` 新增，加本记录。工作区里 `frontend/src` 的 6 个修改与 `design/scout-data-sources-v1.png` 属于并行的 M4-B，不是我改的；`pigsy_scout/` 无任何改动。

## M4-B 交付记录

### M4-B · 第一段：页面、交互与测试（契约发布前）· ZCode GLM-5.3-Flash，2026-12-07

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `982bea1`（与交付单基线一致，`git log -1` 核对）。用户指定本轮 ZCode 模型 GLM-5.3-Flash、思考强度高，覆盖项目默认；会话内无法读取实际模型设置核实（确信度：中）。上下文按输出规模估计远低于 55% 交接线。只写 `frontend/` 与本记录；未提交、未推送，未接真实平台、未触发外联或运营调度、未停现有服务。

**完成标准对照**（机械判定，全部在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 `npm run typecheck` exit 0 | 达成 |
| 2 `npx vitest run` exit 0，既有用例不回退 | 达成：5 个文件 88 项通过（M3 原有 67 + 本段新增 21） |
| 3 `npm run build` exit 0 | 达成 |
| 4 `npx oxlint` 无新增警告 | 达成：0 错误、10 条警告（与 M3-B 第四段基线相同） |
| 5 范围：`git status` 仅 `frontend/` 与本记录 | 达成；`api/` 下的改动属于并行的 M4-A，我未触碰 |
| 6 类型生成、live 接入、浏览器双路径实测、同源契约核对 | 受阻：等 A 发布 M4 契约（见下） |

**基线**　开工时 typecheck exit 0、67 项单测通过、build exit 0（M3-B 第四段终态）。契约 `api/openapi.json` 在会话内被并行修改（见「与 A 契约的差异」），本段全部检查不依赖契约文件，`npm run gen:api` 未执行。

**实际改动**（均在 `frontend/src`）

| 文件 | 改动 |
|---|---|
| `api/manage.ts`（新增） | M4 临时管理类型：`ManageCapability`、`ScoutManageView`（Scout 状态 / 定时启用 / 运行中三者分列）、`ScoutDraft`、`ScheduleDraft`、`ScoutVersionRow`、`RunRow`、`StepRow`、`ManageApi` 十个方法；`validateDraft` / `validateSchedule` 表单校验；`runsRefetchInterval` 轮询判定；`isConflict`（409）/ `isWriteRejected` 判定；状态词汇表（词汇表外的服务原值原样显示）。文件头注明全部为临时形状，等 A 契约收编 |
| `api/contract.ts` | `Api` 增加可选 `manage?: ManageApi`（type-only 导入，无运行时环路） |
| `api/index.ts` | `export * from './manage'` |
| `api/unconfigured.ts` | 不提供 manage 客户端：mock 构建的真实模式保持 M3 只读行为不变 |
| `hooks.ts` | 管理查询与变更：`useManageList` / `useManageDetail` / `useManageSources` / `useScoutRuns`（有排队中或运行中的执行时每 3 秒轮询）/ `useRunSteps`（展开才读取）；`useCreateScout` / `useUpdateScout` / `useSetScoutEnabled` / `useRunScoutNow` / `useUpdateSchedule`，成功后按查询键失效回服务状态；`useScoutActions` 汇总启停与立即运行。查询键一律以数据模式开头；`useScouts` 增加 enabled 参数，管理分支下不再重复发出 M3 只读查询 |
| `components/scout-manage-list.tsx`（新增） | 管理列表（桌面表格 + 手机卡片）：路径徽标、Scout 状态、定时、运行中、最近运行与失败摘要、下次计划、行内操作（启停 / 立即运行 / 编辑 / 详情）；`CapabilityNotice` 写能力说明；`ManageUnavailable` 演示与非管理构建的解释页 |
| `components/scout-form.tsx`（新增） | 新建 / 编辑共用草稿表单与详情页定时小表单：路径 A 暴露最低金额，路径 B 暴露创作者授权门槛；来源、排除关键词、定时（时区 / 运行方式 / 间隔或 HH:MM / 单次请求上限）；校验问题列表阻止提交；409 冲突卡带「刷新查看最新版本」 |
| `routes/scouts.tsx` | 真实模式且有管理客户端时渲染管理列表（含管理数据与冻结指标的区分文案）；否则 M3 只读视图逐字未动；meta 上报收敛到分支组件 |
| `routes/scout-new.tsx`（新增） | 先选路径 A / B（各自说明），再按该路径加载来源并填表；创建成功跳详情并显示「探测已创建」 |
| `routes/scout-detail.tsx`（新增） | 版本列表（激活 / 历史与标签、变更说明）、定时配置展示与修改、启停、立即运行（异步受理提示）、运行历史（触发方式 / 状态 / 请求数 / 失败摘要 / 重试来源）与按运行展开的步骤日志；`?run=` 深链即展开，刷新后保持 |
| `routes/scout-edit.tsx`（新增） | 以激活版本为基线回填并提交；409 → 冲突卡 + 刷新（刷新后表单以服务端值重挂载，不留本地残改）；成功跳详情提示新版本号 |
| `App.tsx` | 注册 `scouts/new`、`scouts/:id`、`scouts/:id/edit` 三条路由 |
| `manage.test.tsx`（新增，21 项） | 见下「测试覆盖」 |

**交互设计要点**
- 单飞：所有写操作按钮在变更挂起期间禁用（测试证明挂起时重复点击只触发一次）。
- 异步：立即运行只显示「已受理 run_id · 结果以运行历史为准」，不由界面宣布成功；运行历史有排队 / 运行中时每 3 秒轮询，结束停表。
- 冲突：编辑与定时保存的 409 都走「提示未保存 → 刷新 → 服务端值重挂载」，不提供本地覆盖。
- 失败：行内或页内错误卡给出 code / request_id 与重试；重试按当前状态重新提交。
- 无写权限：`capability.write_enabled = false` 时列表与详情的全部写按钮（含新建探测入口、定时保存）禁用并在页首解释原因；来源只读入口（详情）保留。
- 模式隔离：演示模式无 manage 客户端，`/scouts` 保持 M3 只读提示；演示深链 `/scouts/:id` 显示「演示数据不提供探测管理」，不调用管理接口；管理分支页面文案标明本页读写管理工作台、数据分析页指标来自冻结快照，两者分开。

**测试覆盖**（`manage.test.tsx`，全部为合成夹具 + jsdom，不含真实、演示或回放数据；管理桩由测试注入 `unconfiguredApi.manage`，生产 mock 构建没有 manage 客户端）
模式隔离与 M3 保护 3 项（演示只读提示不出现管理操作、演示深链不调管理接口、真实无管理来源时只给错误卡不用样例顶替）；列表 4 项（三行状态分列展示、无写权限禁用并解释且保留只读入口、启停成功单次调用并刷新列表、启停失败行内错误码不假成功）；新建 3 项（路径 B 字段与校验拦截与创建跳转、路径 A 字段与负载、挂起期间重复点击只触发一次）；编辑 2 项（按激活版本回填、提交带基线 `v3`、跳转 `saved=4` 提示；409 冲突提示未保存并刷新）；详情 8 项（版本激活 / 历史区分与立即运行受理提示、失败运行与重试来源及排队中自动刷新提示、步骤日志展开与 `run` 参数、深链 `run` 直接展开、立即运行失败可重试、定时展示与修改及非法 HH:MM 拦截、定时 409 冲突刷新、详情启停失败重试）；轮询判定 1 项（纯函数：仅 queued / running 返回 3000）。

**验证命令与结果**

| 命令 | 结果 |
|---|---|
| `npm run typecheck` | exit 0 |
| `npx vitest run` | 5 个文件 88 项通过（`live.test.ts` 19、`mock.test.ts` 10、`app.test.tsx` 12、`mode.test.tsx` 26、`manage.test.tsx` 21）；M3 的 67 项全部保留通过 |
| `npm run build` | exit 0；`dist/assets/index-DaWgQYGf.js` 620.29 kB（gzip 198.29 kB），sha256 `8d67af5d86382af573d500a173b8b2edf5788f82322d08d68b4c8f2f8c8424cf`；`index-CyZRkwZi.css` sha256 `d29662ef06026f0e644b9062df86f00d15a94dddce3916c6910c6e23408c7d8d`；`src/api/manage.ts` sha256 `8e28225955d2ad5288bf1a38f160c846f812d3fa15c62bace7dc5b89267ecac0` |
| `npx oxlint` | 0 错误、10 条警告（与基线相同：2 条既有 set-state-in-effect、其余 fast-refresh / purity 均为既有文件；本段无新增） |

**与 A 契约的差异登记**（段二适配清单；来源是会话期间对工作区 `api/openapi.json` 的只读检查，该文件正被 M4-A 并行修改、未提交，最终以 A 在本记录登记的指纹为准）
- A 的工作区草稿在 `/api/v1/admin/*` 下提供 16 个端点：`GET capability`、`GET/POST scouts`、`GET/POST scouts/{id}`、`GET scouts/{id}/versions`、`POST scouts/{id}/status`、`GET/POST scouts/{id}/runs`、`GET/PUT scouts/{id}/schedule`、`POST schedule/pause`、`POST schedule/resume`、`GET schedule/runs`、`GET runs/{run_id}`、`GET runs/{run_id}/items`、`GET runs/{run_id}/steps`、`POST runs/{run_id}/retry`、`POST scheduler/tick`。
- 与临时 `ManageApi` 的对应与差异：启停 → `status`（语义一致）；立即运行 → `POST scouts/{id}/runs`（一致）；**重试在 A 是按 run_id 的独立端点**，临时设计是「重试走 runNow」，段二需改映射；**定时启停在 A 拆为 pause / resume**，`ScheduleDraft.enabled` 的写法要适配；**capability 是独立 GET**，临时设计挂在 list / detail 响应里；**steps 在 A 属于 run 维度**（另有 `items` 端点，临时 `StepRow` 可能要加 items）；**没有按路径列来源的端点**，`sources(pathType)` 的取数方式待 A 明确（可能来自来源配置或表单约定）。
- 我未提前按草稿实现或生成类型：草稿未提交、A 未登记指纹，提前接入等于对齐一个移动目标。

**初见审查**（多疑的资深工程师可能提出的反驳）
1. *「临时类型是自说自话，接契约时要大改？」* 是有意的：页面与交互先行是交付单明确要求（「先完成交互及测试设计，待 A 发布契约后生成类型、接入」）。`ManageApi` 是唯一接缝，21 项交互测试全部经由该接口注入，契约落地时换掉实现、保留用例即可。差异登记见上节。确信度高。
2. *「演示模式被偷偷改成管理页了？」* 没有。演示与 mock 真实模式均无 manage 客户端，`/scouts` 与 `/scouts/:id` 的行为逐字保持 M3（`unconfigured.ts` 删掉了会接管页面的管理桩，管理桩只由测试注入；3 项模式隔离测试钉住这一点）。确信度高。
3. *「无写权限真的不会假成功？」* 列表、详情、编辑、定时保存的全部写按钮按 `capability.write_enabled` 禁用并解释；即使能力标记说可写，服务拒绝时走错误卡（`management_disabled` / 403 有专门判定与文案）。新建页没有能力数据来源，保持可提交、由服务拒绝并解释——这是留的一个口子，交 Codex 定是否要在新建前先取 capability。确信度中。
4. *「轮询会不会把测试搞挂？」* 轮询间隔 3 秒、由 `runsRefetchInterval` 纯函数驱动并有专项用例；查询卸载时 TanStack 自动停表。确信度高。
5. *「重启会话后这些页面能看到什么？」* 现在任何生产构建都看不到管理页面内容（需要 A 的 live 客户端在段二提供 manage 实现）。这是本段的预期状态，不是缺陷。
6. *「`api/` 里怎么有改动？」* 属于并行的 M4-A（`git status` 中 `api/` 下 4 改 2 增），我没有读实现代码、没有改任何一行；对 `openapi.json` 只做了路径清单的只读检查并登记在上节。确信度高。

**受阻与跳过**（均不属于通过）
- `npm run gen:api`、类型对齐、live 真实客户端的 manage 实现：等 A 发布 M4 契约并登记指纹。
- 浏览器桌面与移动实测两条路径、刷新持久化实测、同源契约 / 资源 / 截图核对：需要 A 的回环联调地址与隔离可写工作台。
- 交互只在 jsdom 验证；原生 `<select>` 与 checkbox 是为可测性选的控件（M3 已记录 jsdom 不展开 base-ui Select），视觉与交互手感需浏览器阶段确认。

**遗留与建议（未实现）**
- 新建页先取 capability 再放行表单（见审查第 3 条）。
- 构建产物 620.29 kB，继续超过 500 kB 提示线（UI2-MIGRATION 既有跟进项，M3 时为 583 kB）。
- A 草稿的 `POST scheduler/tick` 用途（手动推进调度？）段二向 A 确认，前端是否需要入口由 Codex 定。

**下一条检查**（新会话从这里开始）
1. 等 A 在本记录登记 M4 契约指纹后：比对 `api/openapi.json` → `npm run gen:api` → typecheck / test / build → 按差异登记节逐项适配 `api/manage.ts` 与 live 客户端，重跑受影响的检查。
2. 向 A 取回环联调地址与隔离可写工作台的启动方式，完成浏览器桌面与移动双路径实测、无写权限与失败重试实测、同源契约与资源核对、脱敏截图，登记在本记录。
3. 请 Codex 复核三个设计选择：管理分支接管 `/scouts` 时 M3 只读表不再单独渲染（列语义保留在管理列）；409 冲突只提供「刷新」不提供覆盖；新建页暂不预取 capability。

未提交、未推送。`git status` 中 `frontend/` 下为 6 个修改、7 个新增文件，加本记录；`api/` 下的改动属于 A。

### M4-A · 退回处理（两轮 Codex 复核意见合并执行）· ZCode GLM-5.3-Flash，2026-12-07 15:30–16:20 CST

**契约更新（通知 B，需重新生成类型）**：`api/openapi.json` 159045 字节，sha256 `06875cf32dcd40feaa757e663a399b0caef450e87da056cf9e797a92ecd9631a`，`--check` 退出 0。与已提交的 M3 契约逐项比对：路径零删除、M3 六个操作零改动、组件零删除零改动（程序化核对，见下文证据）。相对 B 曾用过的 v2（`3ec8e4a5…`）的实质变化：

1. admin 写端点新增**可选** `Idempotency-Key` 头（1–128 字符；不带给旧客户端行为不变）；`POST /runs` 与 `POST /retry` 的 409 说明扩充（版本冲突 / 在途 / 幂等冲突三种）。
2. admin 全部操作补 403 / 415 响应说明；错误码新增 `origin_required`、`csrf_required`、`csrf_invalid`、`host_not_allowed`、`origin_not_allowed`、`json_required`、`config_field_not_allowed`、`config_path_not_allowed`、`idempotency_payload_mismatch`、`idempotency_ambiguous`、`idempotency_unknown_outcome`。
3. **v2 的重名缺陷已修**：admin 增量失败摘要组件由 `RunFailure` 改名 `ScheduleRunFailure`（v2 与 M3 只读视图的 `RunFailure` 同名，B 生成的 `schema.d.ts` 里出现 `RunFailure__1/__2` 冲突即源于此）。M3 的 `RunFailure` / `LastRun` 恢复与已提交契约逐字节一致。**B 必须 `npm run gen:api` 重新生成。**

**一审落实（管理接口防护与脱敏）**

- Host 保护扩大到全部 admin 请求（含 capability）：Host 缺失、非回环字面量、畸形端口一律 403 `host_not_allowed`（`api.admin.host_error`）。
- 同源严格化（`api.admin.origin_error`）：写入必须携带有效 Origin 或 Referer（缺失 403 `origin_required`）；scheme 必须与实际请求一致（http 服务只认 http 同源，https / ftp / `null` 沙箱 Origin 一律 403）；主机与端口与 Host 头完全一致（localhost ≠ 127.0.0.1、缺省端口、越界端口、畸形地址均拒）；Referer 归一后同规则；畸形值拒绝不抛 500。
- 请求 config 嵌套字段安全检查（`api.admin.validate_request_config`，新建与编辑都过）：任意层级出现凭据类键（`api_key` / `api_key_file` / `credential_file` / `token` / `password` / `private_key` / `authorization` / `cookie` 等黑名单）→ 422 `config_field_not_allowed`；路径类键（`*_file` / `*_path` / `endpoint_or_path`）给绝对路径、`..` 跳跃或任何 URL → 422 `config_path_not_allowed`。相对引用仍交给既有 `_validate_scout_config` 解析回写。
- 返回配置脱敏：versions / 详情里的 config 逐字段递归脱敏（绝对路径替换 `[路径]`），凭据键在上游已拒绝入库。

**二审落实（幂等原子化）**

- `IdempotencyStore` 改两态模型，持久化在管理工作台内（`admin_idempotency` 表，含旧结构自动升级）：
  1. **执行前原子占位**：BEGIN IMMEDIATE 内 INSERT（scope + key 主键、请求摘要、scout_id、state='pending'），之后才 `start_run` / `retry`；执行成功即绑定（state='started' + run_id + bound_at）。执行与占位之间的任何时刻中断都能解析唯一结局。
  2. **请求摘要绑定**：摘要 = 规范化 JSON 请求体的 sha256（`api.app.payload_digest`）。同键不同载荷 → 409 `idempotency_payload_mismatch`，且不产生新运行。确定性校验失败（422）释放占位，同键可重试。
  3. **重启解析（未知结果不重复启动，可核对）**：pending 占位重放时按「占位时刻之后该 Scout 的 manual 运行」（retry 场景按 `retry_of_run_id`）自愈——恰好一条 → 绑定并返回（崩溃发生在启动后、绑定前）；零条 → 补执行一次（崩溃发生在启动前，不存在重复）；多条 → 409 `idempotency_ambiguous`，错误信息带占位时刻与运行列表供人工核对；占位行本身（state / run_id / bound_at）可直接 SQL 核对。
  4. 在途保护改**全量扫描**：`_manual_run_in_progress` 直接 SQL 查该 Scout 的 queued / running（不再限最近 20 条），手动与调度运行同样受它约束；手动运行在途时幂等重放仍返回原运行（不 409）。
- 故障注入测试四项：启动前中断（补执行恰一次）、启动后中断（自愈绑定既有运行、总数 1）、跨重启 pending（不重复启动 + 占位状态可核对）、摘要不一致（409 且不产生运行）。

**一审 D5 落实（隔离假 opener 在管理层证明执行语义）**

- 注入点放在组合根：`api/admin.py` 构造自己的评论服务时显式传 `opener=wb.youtube_opener`（与探测共用同一注入点）。
  先做的「`PathBCommentService` 未显式给 opener 时回退到 `wb.youtube_opener`」库内回退**已撤销**：它破坏了
  `tests/test_youtube_shared_rate_limit.py::test_web_entry_without_injected_api_cannot_reach_the_network` 钉住的
  事故复现契约（网页入口自建评论服务必须保持「无注入即真实打开器」，由离线保护在该路径拦截）——3.11 回归
  第一轮抓到，即改回，并在 `PathBCommentService.__init__` 留注释说明该契约（最终 diff 为注释性改动，无行为变化）。
- 新增 `ScheduleExecutionTest`：`replay_only=false` 的专用隔离实例 + 进程内假 opener（`WorkbenchStore(youtube_opener=…)` 注入，API 层零改动），经管理 API 证明：定时到期**真实执行成功**（discovery + 每视频评论步骤全 ok、请求计数 > 0、next_run_at 推进到未来）；**暂停中到期不执行**（零运行记录）；**失败重试只重做失败步骤**（v2 评论失败 → partial → retry 只重跑该步）；**第二次到期不重复识别**（`pathb_analyses` 行数不变）。全部零外联（假 opener 即全部请求面）。

**一审 D6 落实**：`.gitignore` 增加一行 `/data/ui2-m4/`（回放工作台、联调配置与日志全留本机）；`git check-ignore` 验证生效。

### M4-A · 退回后验证

| 检查 | 命令 / 方法 | 结果 |
|---|---|---|
| API 全量（离线保护） | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | `Ran 129 tests`，OK，退出 0（M4-A 验收 44 项：守卫与同源 12、幂等与故障注入 10、调度与 D5 执行 9、生命周期 6、能力与启动 4、脱敏与契约 5、后台循环 1；M3 既有 85 项不变） |
| 契约可重复 | `python -m api.export_openapi --check` | 一致，sha256 `06875cf3…631a` |
| 契约增量性 | 与 `git show HEAD:api/openapi.json` 程序化比对 | 路径零删除、M3 操作零改动、组件零删除零改动 |
| opener 回退语义抽查 | `PathBCommentService(wb)` 三形态（无注入 / wb 注入 / 显式） | 各按预期（None / Fake / 显式胜出） |
| 8807 重启后核对 | `data/ui2-m4/verify-8807-v3.py` | 8/8 通过：契约指纹同文件、能力正常、预置 Scout 与调度保留、无 Origin 403 `origin_required`、https Origin 403、同键重放同运行、摘要不一致 409 |
| 幂等占位可核对性 | 直查 `admin_idempotency` 表 | `state='started'`、`run_id` 与绑定时刻可 SQL 核对（用例断言） |
| 运营数据与现有服务 | `shasum -c data/ui2-m4/ops-fingerprints.txt` + `lsof` | 五文件 OK；8802（93499）、8804（27492）、8943–8946 未动 |
| 旧入口离线回归 3.11 / 3.14 | 同前命令，退回后最终修订（含 pathb_comments 改动，必须重跑） | 见下节补记 |

**8807（保持回放）**：已用退回后修订重启（组合根注入修正后再次重启），最终 PID 82561（16:35 CST），同一命令、同一隔离工作台 `data/ui2-m4/isolated/wb-replay.sqlite`（预置 Scout、调度与运行历史保留）；每次重启后都跑 `verify-8807-v3.py` 8/8。中间过程：PID 64854（一审版）→ 78282（二审第一版）→ 82561（最终修订），切换均先确认旧进程停止、端口释放。

### M4-A · 旧入口回归（退回后最终修订）

补记：
- 3.11（组合根注入修正后的修订）：`Ran 999 tests`，OK，退出 0，616.193s；首轮 3.11 曾抓到 1 项失败
  （库内 opener 回退破坏钉住的事故复现用例），即撤销回退改组合根注入后重跑通过。
- 终审/四审改动均为 api-only，对该套件无影响（不导入 api/；`pathb_comments.py` 已回退至 HEAD）；
  - 3.14（同一最终修订）：`Ran 999 tests`，OK，退出 0，596.038s；两版日志内均无离线保护拦截
  （`data/ui2-m4/legacy-3.14.log`）。完成标准第 3 条达成。

### M4-A · 终审与四审处理 · ZCode GLM-5.3-Flash，2026-12-07 16:35–17:10 CST

**终审三项（幂等执行语义）**

1. **sch- 重试窗口查错表（独立缺陷，已修）**：`_retry_runs_in_window` 原来只查 `runs.retry_of_run_id`，而 sch- 的重试写在 `scout_schedule_runs.retry_of`——绑定前中断后同键重放会把窗口算成零条而重复执行。现在按 `run_id` 前缀分表：`sch-*` 查 `scout_schedule_runs.retry_of`（时间列 `started_at`），`run-*` 查 `runs.retry_of_run_id`（`created_at`）。故障注入测试：直写带失败步骤的已结束增量 → 占位 → 绕过 API 直接 `schedule.retry`（绑定前中断形态）→ 同键重放绑定到既有重试、`scout_schedule_runs` 中 `retry_of` 恰一条、绑定 `kind='increment'`。
2. **普通重试 kind 错标（已修）**：绑定/解析的 `kind` 按 `run_id` 前缀判定——`run-*` 重试是 `collection`（原实现一律 `increment`）。测试断言 `admin_idempotency.kind == 'collection'`。
3. **place 竞争失败与 pending 归属未定不得继续执行（已修）**：首次请求 `place()` 失败（并发竞争）→ 一律 409 不执行：`started` 重放既有运行；`pending` → 409 `idempotency_in_flight`（含占位时刻，可核对）；占位消失 → 409 `idempotency_conflict`。只有 lookup-first（同进程事件循环串行 + 跨进程单写锁 ⇒ 原请求必然已死的崩溃遗留）才允许零匹配补执行。故障注入测试：mock 首次 lookup 不可见 → 409 `idempotency_in_flight` 且零运行；竞争者消失后同键重放补执行恰一次。

**四审（编辑合并语义，已修）**

- **编辑底座**：`edit_scout` 以库内最新版本的**未脱敏原文**（`get_scout` 的 `latest_version.config`，非 versions 端点的脱敏回显）为底，请求里已校验的段按键级覆盖后交给 `save_scout_version`。只改一段（如 screening）时其余段的自定义配置原样保留——此前直接把请求 config 交给 `save_scout_version`，会按默认值重新规范化、丢掉全部自定义项。前端 `editBody`（screening-only + base_version_id）的既有假设与本实现一致。
- **切来源不沿用旧文件**：`source_id` 变化时从底稿剔除 `source.operator_file`、`source.replay_file`、`fine.inputs_file`（保留 fine 其它自定义字段），由既有校验器按新来源登记值回写。api 模式下 `replay_file` 规范化为空串是校验器的正常输出。
- **base_version_id 必填**：缺省 → 422 `invalid_parameter`（提示必须携带 base_version_id），不再静默覆盖最新版本；不等于当前最新版本仍 409 `version_conflict`。**已核对前端已传**（`frontend/src/api/manage.ts` `editBody(draft, baseVersionId)` 必填参数 + `manage.test.tsx` 断言）。
- 回归测试三项：非默认配置（自定义粗排权重 0.9 / coarse_pass_min 0.7 / 报价时限 48h / custom-team）只改 screening 后全部保留；切来源（find-tender-replay → find-tender-api）旧 `replay_file` 不沿用；缺 base 422 且最新版本未被改动。

**只改 api**：终审/四审全部改动在 `api/admin.py`、`api/app.py`、`api/tests/test_admin.py`。`pathb_comments.py` 的注释性改动已回退（`pigsy_scout/` 回到与 HEAD 一致，`git status` 干净），组合根注释说明钉住契约。**契约更新**：`base_version_id` 改必填，`api/openapi.json` 159006 字节，sha256 `20df4751780231324c05b96757d53608a2a1d691f1bfab78eab5882f1d7645ca`（**通知 B：需 `npm run gen:api`；前端已传该字段，无代码改动，仅需重新生成类型**）。

### M4-A · 终审与四审验证

| 检查 | 结果 |
|---|---|
| API 全量（离线保护） | `Ran 135 tests`，OK，退出 0（新增：sch- 重试注入、竞争失败 409、kind 断言、非默认保留、切来源、缺 base 拒绝） |
| 契约 | `--check` 一致，sha256 `20df4751…645ca`；v3→v4 差异仅 `base_version_id` 必填 |
| 8807（四审修订，PID 88148） | `verify-8807-v4.py` 13/13：v4 指纹、非默认保留（coarse 0.9 / 48h / custom-team）、切来源丢旧文件、缺 base 422、预置数据保留、无 Origin 403、https 403、幂等重放 |
| 旧入口回归 3.11（退回后修订，`pathb_comments.py` 已回退至 HEAD，api-only 改动不影响） | `Ran 999 tests`，OK，退出 0，616.193s（`data/ui2-m4/legacy-3.11.log`） |
| 旧入口回归 3.14 | 运行中（后台，完成后补记 `legacy-3.14.log`） |
| 运营数据 | 五文件指纹复核 OK；8802 / 8804 / 8943–8946 未动 |

### M4-A · 终版指纹（四审修订，未提交未推送）

- 契约 `api/openapi.json`：sha256 `20df4751780231324c05b96757d53608a2a1d691f1bfab78eab5882f1d7645ca`（159006 字节；`--check` 一致）
- `api/admin.py` `374b5599…6703` · `api/app.py` `71f282ca…b6b4` · `api/__main__.py` `2a6a05e6…ab7d` · `api/tests/test_admin.py` `b7b67389…0b1c` · `api/tests/test_openapi.py` `37d898b5…db21`
- 8807：PID 88148，契约指纹同文件，capability 正常（回放工作台现 10 个 Scout，含四审核对新建的 3 个）
- 通知 B：契约从 `3ec8e4a5…`（v2）/`06875cf3…`（v3）更新为 `20df4751…`（v4）——admin 编辑端点 `base_version_id` 改必填、v3 起新增可选 `Idempotency-Key` 头与 403/415/409 说明、`RunFailure` 重名修复为 `ScheduleRunFailure`；**前端需 `npm run gen:api` 重新生成类型**（`editBody` 已传 base_version_id，无代码改动）。

### M4-B · 第二段：正式接入与联调终版 · ZCode GLM-5.3-Flash，2026-12-07 15:55–17:20 CST

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `982bea1`（未动）。ZCode，模型 GLM-5.3-Flash、思考强度高（用户指定覆盖默认；会话内无法核实，确信度中）。只写 `frontend/` 与本记录；未提交、未推送、未外联、未读写运营库，已有服务（8802/8804/8943–8946）全程未动。

**完成标准对照**（机械判定，均在最终修订上执行）

| 标准 | 结果 |
|---|---|
| 1 契约核对与类型生成 | 达成：终版契约 `20df4751…645ca`（四审后，8807 `/openapi.json` 规范化与本地文件一致，核对 2.1），`npm run gen:api` exit 0；期间历经 `3ec8e4a5` → `06875cf3` → `20df4751` 三个版本，每版重新生成 |
| 2 单测 | 达成：5 个文件 **95 项**通过（M3 67 + 第一段 21 + 本段新增 7） |
| 3 构建 | 达成：`dist/assets/index-DMeuhOfc.js` 640.21 kB（gzip 202.86 kB），sha256 `fe99ab63c54caebd…`；`index-C3u7O6pX.css` sha256 `a255eaaab12c341c…`；`src/api/schema.d.ts` sha256 `48d23b2c918079a6…`；`src/api/manage.ts` sha256 `081584f4991b8381…` |
| 4 lint | 达成：0 错误、10 条警告（= M3 基线，过程中两次临时新增均已消除） |
| 5 HTTP 逐项核对 | 达成：`python3 frontend/verification/m4/http_verify.py` **30/30** 通过，exit 0（输出 `frontend/verification/m4/http-verify.txt`） |
| 6 编辑回归 | 达成：`frontend/verification/m4/edit-roundtrip.py` **23/23** 通过（输出 `edit-roundtrip.txt`） |
| 7 浏览器桌面+移动双路径 | 达成：15 张截图 `frontend/screenshots/m4/`（均不入库） |
| 8 测试调度关闭 | 达成：全库 `schedule_enabled=0`（curl 核对），8807 实例仍在跑（归 A 管，tick 无到期计划可认领） |

**实际改动**（`frontend/src`）

| 文件 | 改动 |
|---|---|
| `api/manage.ts`（重写） | 契约对齐：Wire 类型投影（`AdminScoutItem/Detail`、`Capability`、`ScheduleView`、`Collection/ScheduleRunSummary`、`RunItemView` 等）、`AdminApi` 十四方法、`createBody/editBody`、`draftFromDetail`、`scheduleDraftFromView`、校验（name≤200/note≤500/interval 15–1440/budget·page_size 1–100/operator 必填）、`newIdempotencyKey`、`isNetworkError/isConflict/isRunInProgress/isWriteRejected`、`SOURCE_OPTIONS`（内置来源候选）、`adminBadgeName/adminModeLabel`、`runsRefetchInterval` |
| `api/live.ts` | `adminApi()`：信封轻校验 + `meta.mode==='admin'` 强校验；写请求带 `x-csrf-token`（capability 时缓存）与 `content-type: json`；`runNow/retryRun` 带 `idempotency-key` 头；token 缺失时写方法本地拒绝 `admin_not_configured`；`liveApi(true)` 挂 `manage` |
| `api/contract.ts` / `api/index.ts` / `api/unconfigured.ts` | `Api.manage?: AdminApi`；mock 构建不提供 manage（M3 行为不变） |
| `hooks.ts` | `useAdminCapability`（30s stale）、`useAdminList`（仅授权后读取）、`useAdminDetail`（**duePolling 到期兜底**）、`useScoutRuns`/`useScheduleRuns`（active 3s 轮询 + 到期 30s 兜底）、`useRunDetail`/`useRunItems`（展开才读）、写 mutations、`useRunScoutNow`/`useRetryRun` **意图幂等**（mutate(false)=新 key；网络类失败重送 reuseKey=true 复用同一 key；换行/服务拒绝后重试=新 key）、`useDueWake`（到期唤醒定时器） |
| `components/app-shell.tsx` | `ModeBadge`：管理实例按 origin 分流——`replay`→琥珀虚线「回放工作台 · 隔离测试」（不含「真实数据」字样）、`workbench`→绿实线「管理工作台」；`ModeSwitch`：管理实例下模式按钮显示「管理工作台」（`adminModeLabel`） |
| `components/scout-manage-list.tsx`（重写） | 管理列表（桌面表格/手机卡片）、`CapabilityNotice`、**`WorkbenchNotice`**（`replay_only` → 「回放工作台 · 隔离测试…不是真实运营数据…零外联」；否则「独立管理工作台」）、行内启停/立即运行/编辑 |
| `components/scout-form.tsx`（重写） | 草稿表单（screening 白名单四字段+来源候选+变更说明；定时不在新建表单——契约独立端点且须 Scout 启用）、`ScheduleForm`（operator/page_size 必填、`writable` 门控） |
| `routes/scouts.tsx` | 管理分支：**先 capability 后列表**（未授权只显示解释、不发列表请求）；origin 上报页头 |
| `routes/scout-detail.tsx`（重写） | 版本表（激活/历史/run_count）、定时卡（显示 + pause/resume + 受控展开编辑）、启停、立即运行（受理提示）、双段历史（采集/增量）、行内展开（采集→runDetail+items；增量→steps）、失败行 `RetryButton`（意图幂等）、`useDueWake` 接线（到点同时失效详情与双段历史）、操作人输入（localStorage 记忆） |
| `routes/scout-new.tsx` / `scout-edit.tsx` | 深链**先确认 capability**（不可写禁用路径卡片/整表 `writable=false`）；编辑按 `draftFromDetail` 回填（来源取 `config.source.source_id`，无需重选） |
| `meta-context.tsx` | `ReportMeta` 放宽为 `{mode: string; as_of}`（容纳 admin 信封） |

**审查驱动修订**（本段逐条落实）

1. **draftFromDetail 来源置空** → 从激活版本 `config.source.source_id` 读回，浏览器验证来源自动选中、无需重选。
2. **baseConfig 整体回传含被脱敏路径** → 8807 实测坐实（响应脱敏把 `fine.inputs_file` 显示为 `[路径]`，回传后冻结指纹丢失）；改为 **screening-only 编辑**（其余段服务端沿用药活版本），实测保真：来源/replay_file/fine 冻结 sha256/9 段齐全逐项 PASS（edit-roundtrip 7.2–7.5、http_verify 7.2–7.4）。
3. **页头把回放库标为「真实数据」** → `adminBadgeName` 分流：回放=琥珀虚线「回放工作台 · 隔离测试」；页内 `WorkbenchNotice` 显著标注；**模式按钮**改 `adminModeLabel`「管理工作台」（终版截图 02/03/11–13 可核）。
4. **duePolling 无唤醒定时器（静置不触发）** → 新增 `useDueWake`：未来时刻挂到点 setTimeout，到点同时失效详情与双段历史；推进后按新时刻重设；暂停（清空）/卸载清理；tick 迟到时由各查询的 duePolling 30 秒兜底，无请求风暴（同 next_run_at 不重挂 effect）。假时钟覆盖四态：未来→到点恰一次、推进后新到点再触发、暂停清理、卸载清理。**浏览器静置实测**：设 17:10 后不刷新不点击，到点后 UI 自动出现 `sch-29a4d5b4c6de`（blocked）且页头 as_of 更新（截图 15）。
5. **useAdminDetail 缺到期兜底（tick 迟到时 next_run_at 永远过期）** → detail 查询按 `data.next_run_at` 加 duePolling；假时钟覆盖「迟到 tick：30 秒跟进一次→服务端推进后刷新停止」（detail 调用次数 1→2→3→停）。
6. **interval 校验口径** → 契约 schema 1–1440 但服务端业务下限 15（实测 422「间隔不能小于 15 分钟」），前端预校验对齐 15–1440。

**验证证据**

| 项 | 命令 / 方法 | 结果 |
|---|---|---|
| 单测 | `npx vitest run` | 5 文件 **95 项**全过（`manage.test.tsx` 28：授权门控、双路径表单、编辑/409、启停、意图幂等、双段历史、步骤展开、深链、定时校验、到期唤醒假时钟、迟到 tick 兜底、模式按钮/badge 文案、轮询纯函数） |
| 类型 | `npm run typecheck` | exit 0 |
| 构建 | `npm run build` | exit 0，`index-DMeuhOfc.js` sha256 `fe99ab63…` |
| lint | `npx oxlint` | 0 错误、10 警告（基线） |
| HTTP 逐项 | `python3 frontend/verification/m4/http_verify.py` | **30/30**：同源静态与资源（服务 JS=本地终版构建）、契约指纹 20df4751、能力/信封、M3 兼容（real 未配置 503 `real_not_configured` 不回退样例）、写守卫（缺 Origin/跨站/缺 CSRF/非 JSON）、幂等三态（受理/同键重放同运行/异载荷 `idempotency_payload_mismatch`）、base_version_id 必填 422、screening-only 保真、陈旧基线 409、模式隔离与脱敏（管理响应无本机路径与真实批次 id） |
| 编辑回归 | `python3 frontend/verification/m4/edit-roundtrip.py` | **23/23**：两路径创建、来源 id 校对（`find-tender-replay`/`creator-operator-file` 与 SOURCE_OPTIONS 一致）、screening-only 保真、409、幂等三态 |
| 浏览器桌面 | ZCode 内置浏览器 1440×900，同源 `/app/` | 列表状态分列与计数；详情版本/定时/双段历史；条目与步骤展开（采集连接器/授权检查/条目表真实渲染）；立即运行受理→轮询→历史运行成功（run_count 1→2）；编辑回填+保存→v3 提示+后端保真复验；新建 B 全流程→详情草稿；定时保存/暂停恢复；409 冲突（单测）与 422 服务拒绝（浏览器：间隔<15 分钟错误卡）；深链 `?run=` 直达展开、刷新持久；重复点击挂起期单发（单测） |
| 浏览器静置到期 | 设 17:10 后不刷新不点击 | 到点自动出 `sch-29a4d5b4c6de`（blocked）、页头 as_of 更新（截图 15）；服务端 next_run_at 推进至次日同时刻 |
| 浏览器手机 | 390×844 | 列表卡片布局、详情无横向溢出、新建路径卡片与 B 表单渲染（截图 11–13） |
| 模式隔离 | 浏览器切演示 | `/scouts` 回到 M3 只读提示，管理操作不可见（截图 14）；演示模式不调管理接口（单测） |
| 调度关闭 | curl `/admin/scouts` | 全库 `schedule_enabled=0`；预置 A 的定时已由 UI 暂停（定时启用=否、最近更新 17:57 · ops-ui，截图 09） |

**截图**　`frontend/screenshots/m4/` 15 张（01 列表桌面（旧版页头，留作修正前对照）、02 列表桌面终版（管理工作台按钮+回放标注）、03 A 详情、04 条目展开、05 运行受理、06 编辑保存 v3、07 新建 B、08 定时到期增量、09 暂停定时、10 深链展开、11–13 手机三态、14 演示隔离、15 静置自动刷新）。截图未做页面内模糊：本实例全部数据为隔离回放工作台（合成/录制样本与 B 段实测项），不含真实买家、联系人或运营批次；`frontend/.gitignore` 已忽略截图目录。

**初见审查**（多疑工程师的反驳与回应）
1. *「screening-only 编辑会不会丢其他段的改动？」* 不会：编辑请求只带 screening 段，缺失段由服务端沿用药活版本——实测冻结 sha256 与 9 段逐字节保留（edit-roundtrip/http_verify 双脚本独立验证）；且契约返回 config 已递归脱敏，整体回传在路径字段上不可能正确，screening-only 是唯一可行方向。确信度高。
2. *「useDueWake 到点失效会不会与 duePolling 打架造成请求风暴？」* 不会：同一 next_run_at 值不重挂 effect（只触发一次）；tick 未推进时 detail 的 duePolling 30 秒兜底接管，推进到未来两者同时停表。假时钟断言了调用次数恰好 2→3→停。确信度高。
3. *「管理页每 30 秒轮询会不会太重？」* 仅在「next_run_at 已过且页面打开」时发生，回环本地服务、两个 GET；推进后停表。确信度高。
4. *「编辑页 initial 里 source 在候选外怎么办？」* select 显示「当前：<id>（在下方选择可更换）」占位，不强制换；提交时原 id 回传由服务端白名单校验。确信度中（候选仅内置三个 id，自定义来源的管理入口未在本段范围）。
5. *「无写权限只测了 mock 桩，live 真实 503/403 没在浏览器见过？」* live 语义经 http_verify 5.1–5.4（origin_required/origin_not_allowed/csrf_required/415）钉住；页面按钮禁用逻辑由 `capability.write_enabled` 驱动（单测）。组合形态（真实未配置实例上打开管理页）因本机无第二个 admin 实例未在浏览器复现——属已知缺口，等 A 提供只读管理实例或 Codex 裁定。确信度中。
6. *「失败重试在浏览器里没有真实失败样本？」* 回放路径全部成功，失败行重试按钮的浏览器点击未发生；重试交互由单测（重试调用、key 策略、422/错误卡）与增量 blocked 行的存在覆盖。确信度中。

**遗留与交接（下一条检查）**
1. Codex 终审：diff、本记录、`edit-roundtrip.txt`、`http-verify.txt`、截图 02/03/08/15（回放标注与静置唤醒是本轮重点）。
2. 真实「无写权限管理实例」的浏览器形态待 A 提供只读 admin 实例后补验（初见审查 5）。
3. 构建产物 640.21 kB（基线警告沿用）；来源管理（自定义来源 id 的录入体验）与 admin 增量「成功执行」形态（A 的 D5 专用实例）仍开放。
4. 交接摘要：第二段全部完成；契约 `20df4751`、类型 `48d23b2c…`、构建 `fe99ab63…`、95 项单测、HTTP 30/30、编辑回归 23/23、调度已全停、未提交未推送。新会话从本记录恢复；会话内未再等待真实时间（到期链路全部假时钟+一次真实静置验证）。

未提交、未推送。`git status` 中 `frontend/` 下为 10 个修改、7 个新增源文件，加 `screenshots/m4/`、`verification/m4/`（均已 gitignore）与本记录。

## M4 · 浏览器补验与前端缺陷修复 · ZCode GLM-5.3-Flash，2026-12-07 17:20–17:55 CST

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `982bea1` 未动。ZCode，模型 GLM-5.3-Flash、思考强度高（用户指定覆盖默认；会话内无法核实，确信度中）。补验起点即 B 第二段遗留缺口（初见审查 5/6）。用户中途授权：浏览器确认缺陷后直接修 `frontend/`（含重试刷新、双击保护），加回归并全量复测。未提交、未推送；后端与契约零改动。

### 补验方法与临时实例（已全部关闭）

| 实例 | 端口 | 用法 | 停止后核验 |
|---|---|---|---|
| 只读实例 | 8808 | `uv run --frozen --project api python -m api --port 8808 --legacy-url http://127.0.0.1:8945`（**不带任何配置**：不打开任何数据库、无外联面） | 0 监听 |
| 失败回放实例 | 8809 | `/tmp/pigsy-m4-browser/serve8809.py`（临时脚本，未入库）：patch `admin_mod.WorkbenchStore` 注入进程内假 opener（D5 同款，全部网络面即假 opener，零外联），`replay_only=false`、`tick_interval_seconds=0`，隔离库 `data/ui2-m4/browser-verify/wb8809/wb.sqlite`；进程内预置 B 路径 Scout（youtube-public-api + 每 15 分钟定时）并真实执行 5 次 tick：discovery 失败 → **failed×3**、v2 评论失败 → **partial×1**，随后假 opener 复位 | 0 监听 |

脚本启动/停止：`PYTHONPATH=. uv run --frozen --project api python /tmp/pigsy-m4-browser/serve8809.py`，SIGTERM 即停（uvicorn shutdown 钩子释放写锁）。关闭前已将库内定时全部暂停（`/admin/scouts` 汇总 `schedule_enabled: 0`），本地库无会触发的计划。

### 缺陷确认（浏览器实锤，均有截图与 HTTP 证据）

| # | 缺陷 | 确认方式 | 严重度 |
|---|---|---|---|
| 1 | **浏览器重试完全不可用**：`live.ts` 的 `retryRun` 不传 `body` → 连 `content-type: application/json` 都不带 → 服务端 415 `json_required`。单测（桩注入）与 HTTP 脚本（手工带 body）都测不到该运输层缺口 | 实点 F1 `sch-717c7cde63ca` 的重试 → 错误卡 `code=json_required · HTTP 415`（截图 `fail-04`），服务端运行数不变 | 高（管理页重试功能形同虚设） |
| 2 | 重试成功后**增量历史与详情不自动刷新**：`useRetryRun` 失效键缺 `scout-manage`（详情）与 `scout-schedule-runs`（增量历史）；同步重试不产生 queued 轮询窗口，新行要手动刷新才出现 | 缺陷 1 修复后验证自动刷新（见下），缺陷 1 未修时重试根本到不了这一步 | 中 |
| 3 | **partial 增量无重试入口**：前端重试按钮条件是 `failed/interrupted/blocked`，漏 `partial`——而 API 层「只重做失败步骤」的语义恰好以 partial 为典型场景；且 `RUN_STATUS_LABEL` 无 `partial` 词条，界面原样显示英文 | P1 `sch-34e6e240cdf4` 行显示 `partial`、只有「步骤」无「重试」（截图 `fail-01-increment-partial-no-retry`） | 中 |
| 4 | **只读实例编辑深链是空白骨架**：编辑页详情读取以 `writable` 为门控，无写权限时详情永不请求，`/app/scouts/:id/edit` 只剩无解释的骨架屏 | 8808 直达 `edit` 深链 → main 全空（截图 `ro-03`） | 低 |

### 修复（仅 `frontend/`，5 处 + 回归）

| 文件 | 改动 |
|---|---|
| `api/live.ts` | `retryRun` 补 `body: {}`（空对象体不可省，注明 415 根因） |
| `hooks.ts` | `useAdminMutation`（改为导出）：同步单飞守卫——同一变更挂起期间的再次 `mutate` 直接忽略（同任务双击在 React 置禁用前到达，仅靠按钮 disabled 不够），`onSettled` 复位；先解构原 `mutate` 再包装（初版曾自引用导致全部 mutate 静默失效，测试当场抓出后修正）；以 `{ ...mutation, mutate }` 回传（`Object.assign` 形式会触发 react(refs) 新增告警，展开字面量不触发且语义相同）；`useRetryRun(mode, scoutId)`：失效键补 `['scout-manage', mode, scoutId]` 与 `['scout-schedule-runs', mode, scoutId]` |
| `routes/scout-detail.tsx` | 重试按钮条件加 `partial`；`RetryButton` 接收 `scoutId` 供失效键使用 |
| `api/manage.ts` | `RUN_STATUS_LABEL` 补 `partial: '部分成功'` |
| `routes/scout-edit.tsx` | 写能力确认关闭时直接渲染「编辑探测」标题 + 能力解释 + 空卡，不再留在骨架屏（详情读取以 writable 为门控，此分支等不到数据） |

### 回归测试（新增 7 项，套件 95 → 102）

- `api/live.test.ts`（运输层，补缺陷 1 的形证明）：重试必须带 JSON 空体 + `content-type` + CSRF + 幂等头；立即运行同形。
- `manage.test.tsx`：只读编辑深链显示原因且不发详情请求、不渲染表单；重试成功后失效键含详情与两类历史；partial 行显示「部分成功」并可重试（受理提示出现）；双击保护 hook 两项（挂起期间重复 mutate 只执行一次、成功/失败均复位 guard）。

### 复测（全部通过；命令与退出码）

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型 | `npm run typecheck` | exit 0 |
| 单测 | `npx vitest run` | 5 文件 **102 项**全过（95 + 新增 7） |
| lint | `npx oxlint` | 0 错误、**10 条警告**（= 基线；修复过程中两次新增告警均已通过改形消除，未引入抑制注释） |
| 构建 | `npm run build` | exit 0；`dist/assets/index-5Ny4ilz9.js` sha256 `7d490ad9c7703ef397d4480b5984986bd3ebadc691a5fcdda940fed1af2db9d9`；CSS 与上一版相同（`a255eaaa…`） |
| HTTP 逐项 | `python3 frontend/verification/m4/http_verify.py` | **30/30**（8807 上执行；新构建同源一致、契约指纹不变、守卫/幂等/保真全过；输出副本 `data/ui2-m4/browser-verify/http-verify-after-fix.txt`） |
| 编辑回归 | `python3 frontend/verification/m4/edit-roundtrip.py` | **23/23**（副本 `edit-roundtrip-after-fix.txt`） |
| 契约 | `shasum api/openapi.json` | `20df4751…645ca` **未变**（本轮零后端改动，无需 `gen:api`） |

### 浏览器复验（新构建，8809 重载后执行）

1. **双击只一次（服务端计数）**：同一任务内对 F1 的重试按钮同步 `click()` 两次 → 服务端 `schedule/runs` 恰好 4 → **5**：新行 `sch-0c5f0319baeb`、`retry_of=sch-717c7cde63ca`、`succeeded`；**页面未做任何手动刷新**，新行自动出现（缺陷 2 同步验证）；步骤表只有 `discovery ok`——只重做失败步骤（截图 `fix-01`）。
2. **partial 入口与语义**：P1 行显示「部分成功」+ 重试按钮；实点重试 → `sch-82e4103b556e`（`retry_of=P1`）成功，步骤只有 `comments:v2 ok`（discovery 与 v1 未重跑），计数 5 → 6，历史自动刷新（截图 `fix-02`）。
3. **只读编辑深链**：8808 直达 `edit` → 「编辑探测」+ 能力解释 + 「编辑需要可写管理工作台…」，无表单（截图 `fix-03`）。
4. **手机 A/B 提交与刷新（390×844）**：新建路径 A（`find-tender-replay`，最低金额 300）→ 详情「探测已创建」`scout-5c61ebec77`；新建路径 B（`creator-operator-file` + 授权门槛勾选）→ `scout-7370dd43bc`；显式刷新列表 → 共 3 个探测全部持久、手机卡片布局无横向溢出（截图 `mobile-01/02/03`）。

截图均在 `frontend/screenshots/m4-fix/`（gitignore 内，只留本机）；缺陷确认阶段截图 `ro-01/02/03`、`fail-01/02/03/04` 保留为修正前对照。

### 边界与现状

- 运营数据五文件 `shasum -c` 前后一致；8802（93499）、8804（27492）、8943–8946（55202–55205）、8807（88148）PID 全程未变。8807 进程与配置未动，但其按请求从磁盘服务 `frontend/dist`，重建后自然提供新 bundle——http_verify 30/30 复核了一致性。
- 临时端口 8808/8809 已无监听；`data/ui2-m4/browser-verify/`（实例库、日志、HTTP 证据）与 `/tmp/pigsy-m4-browser/`（临时脚本）只留本机，前者在 `/data/ui2-m4/` gitignore 内。
- `git status` 变化：本轮在既有 M4 工作区上新增修改 `frontend/src/api/live.test.ts`（首次加入修改集，内容仅上述 2 个运输层用例）；其余 frontend 修改/新增文件与 B 第二段记录一致，`api/`、`pigsy_scout/` 零新增改动。

### 初见审查（多疑工程师的反驳与回应）

1. *「guard 包了 `mutate`，`mutateAsync` 漏保护？」* 全 `src/` 无 `mutateAsync` 调用（grep 0 处）；如未来使用需一并包一层或改走 `mutate`。确信度高。
2. *「partial 无失败步骤（ok+pending 组合）时新入口会 422？」* 会，但服务端 422 带明确文案、界面走错误卡（code/request_id），不是假成功；回放与真实场景的 partial 均含失败步骤。确信度中。
3. *「`{ ...mutation, mutate }` 展开丢原型/冻结属性？」* `UseMutationResult` 是普通字面量对象，展开保序保字段；`mutateAsync` 等引用未变。确信度高。
4. *「同任务双击测过真实浏览器吗？」* 是——在 8809 页面内同步派发两次 `click()`（无重渲染窗口的最苛刻形态），服务端计数恰好 +1。确信度高。
5. *「415 缺陷为什么单测没抓到？」* 交互测试经注入桩走 `ManageApi` 接口，运输层头/体只在 `live.ts`；本轮已在 `live.test.ts` 补运输层形证明（fetch 桩断言 content-type/body），缺口 closed。确信度高。

### 遗留与下一条检查

1. Codex 终审：`live.ts`/`hooks.ts`/`scout-detail.tsx`/`scout-edit.tsx`/`manage.ts` 五处 diff、7 个新回归、截图 `fail-04`（415）与 `fix-01/02`（修复后）。
2. 契约未变（`20df4751…`），无需 `gen:api`；终版前端构建指纹更新为 `index-5Ny4ilz9.js` = `7d490ad9…`（替代 B 第二段记录的 `fe99ab63…`，后者描述的构建不含本轮修复）。
3. 已知开放项沿用 B 第二段：构建体积告警、自定义来源 id 录入体验、admin 增量「成功执行」形态的专用实例（D5 实例已由本轮 8809 以临时脚本形态再次验证，如需常驻可由 Codex 定）。
4. partial 重试在「零失败步骤」理论边缘会 422（见审查 2）；如需前端隐藏该形态的按钮，需要服务端在增量视图区分「partial 但无 failed」——本轮不做（契约未提供该区分）。

未提交、未推送。

### Codex 终审阻断项落实 · /scouts 只读回退（只改前端）· ZCode GLM-5.3-Flash，2026-12-07 17:52–18:00 CST

**阻断内容**　`scouts.tsx` 以 `api.manage` 存在性决定是否渲染管理分支并停用 `useScouts`，但 live 真实模式**恒**提供 manage 客户端（`liveApi(true)` 无条件挂载）——旧版服务（如 8804，内存中还是无 `/api/v1/admin/*` 的 M3 API）capability 404 → 整页只剩「管理能力读取失败」错误卡，M3 探测表消失。已核实：8804 capability=404 `not_found`、`/api/v1/scouts?mode=real`=200、服务的是新构建。

**修复（仅 `frontend/src/routes/scouts.tsx`）**
- `ScoutsManageSection`：未授权（capability 200 `write_enabled=false`）、旧 API（capability 404）或管理请求失败时，不再显示裸错误卡/空卡，改为 **权限说明 + M3 只读探测表回退**；回退态的全部管理写入不可用（页面无任何写入口）。
- `useScouts(mode, !authorized)`：授权时不发 M3 只读请求（保持 B 第二段的去重行为）；未授权/失败时它就是本页只读视图。真实数据也不可用时如实显示服务错误（如 8808 的 `real_not_configured`），**不用演示数据顶替**。
- 页头 meta 在回退态改报 M3 只读查询的 meta（8804 上页头正确显示「真实数据 · API mode=real」）。
- 抽出 `ScoutsLegacyTable`（演示分支与回退分支共用同一份 M3 表渲染，M3 只读视图逐字未动）；新增 `CapabilityUnavailableNotice`（amber 说明条，带 `code · message`）。

**回归（manage.test.tsx，套件 102 → 104）**
1. 未授权：不发管理列表、保留 M3 只读表（合成 M3 夹具渲染出「配置启用 1 / 共 3 个」）、管理视图合计文案不出现、capability 恰一次。
2. 旧 API capability 404：amber 说明（`http_404`）+ M3 只读表、无「新建探测」入口、管理列表不发（退避后断言，`alertFor` 4s）。
3. 未授权且真实数据不可用：如实显示 M3 的 `real_unconfigured` 错误，无表、无演示数据。

**复测（全部通过）**

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型 | `npm run typecheck` | exit 0（修了 `capability.error` 为 `Error` 的收窄：`instanceof ApiError` 后取 code/message） |
| 单测 | `npx vitest run` | 5 文件 **104 项**全过 |
| lint | `npx oxlint` | 0 错误、**10 条警告**（= 基线） |
| 构建 | `npm run build` | exit 0；`dist/assets/index-CAzYkkhF.js` sha256 `45b8a738a26332b4844458f0ec4877f7d3b1f6b846752ad67aa7eaa495571240`（CSS 不变 `a255eaaa…`） |
| 同源核对 | `python3 frontend/verification/m4/http_verify.py` | **30/30**（8807：新构建同源一致、契约 `20df4751…` 未变、守卫/M3 兼容/隔离全过） |

**浏览器验证（GET only，未点任何写按钮；截图 `frontend/screenshots/m4-fix/legacy-01/02`）**
- **8804（旧 API 只读）**：`/app/scouts?mode=real` → amber「管理接口不可用：本页只保留 M3 的只读视图，全部管理操作已禁用，不会假装成功。`not_found · 接口不存在`」+ M3 只读表恢复（「配置启用 0 / 共 0 个 · 没有探测配置」——该隔离库的真实状态）；页头徽标为「真实数据」而非「管理工作台」；无任何写按钮。
- **8807（管理工作台）**：管理列表完好——「共 13 个探测 · Scout 启用 2 · 定时启用 0」、回放标注、新建探测入口、13 行管理表；GET only。
- **8808（无配置只读，临时重启核验后已再关闭）**：CapabilityNotice + M3 回退如实显示 `real_not_configured · HTTP 503` 错误卡，零演示数据、零管理按钮。

**边界**　只改 `frontend/src/routes/scouts.tsx`（+测试）；契约 `20df4751…` 未变、无需 `gen:api`；8802（93499）/8804（27492）/8943–8946（55202–55205）/8807（88148）PID 未变；运营五文件指纹复核 OK；8808/8809 无监听。未提交、未推送。

**初见审查**
1. *「未授权实例上 M3 表没有数据（如 8808）会不会显得像故障？」* 显示的是服务自己的 503/原因与重试，不是空表假成功；这正是「不用演示填补」的形态。确信度高。
2. *「404 与其他失败统一回退，会不会掩盖真的服务故障？」* 说明条带 `code · message`（如 `not_found · 接口不存在`），故障可诊断；管理操作同时全部禁用，不影响安全边界。确信度高。
3. *「授权实例会多发 M3 请求吗？」* 不会：`useScouts(mode, !authorized)`，授权时 enabled=false，行为与 B 第二段一致（有专项断言）。确信度高。
4. *「演示模式分支被动过吗？」* M3 只读表抽成共用组件但渲染逐字一致，演示用例原样通过（不出现表格/管理操作）。确信度高。

**最终指纹（本轮结束后）**：契约 `api/openapi.json` = `20df4751…645ca`（未变）；前端构建 `dist/assets/index-CAzYkkhF.js` = `45b8a738a26332b4844458f0ec4877f7d3b1f6b846752ad67aa7eaa495571240`（替代本轮早前的 `7d490ad9…`；两者 CSS 相同）；单测 104、lint 10 警告、http_verify 30/30。未提交、未推送。

## Codex 终审 · 2026-12-07 · M4 通过隔离环境验收

基线 982bea1，ZCode GLM-5.3-Flash 高。复核管理 API、写保护、版本合并、运行占位及重试查表、表单、缓存刷新、只读分支、截图与证据。采用契约 20df4751、后端 admin.py 374b5599、前端 CAzYkkhF（45b8a738）。135 项 API、104 项前端、30 项同源通过，双版旧入口各 999 项。编辑 23 项与浏览器重试证据来自上一构建，末次仅调整只读列表和测试，已复测 8804、8807、8808。此前 3.14 运行中记录由最终日志 OK 取代。

双击仅一次、部分成功只重试失败步骤、到期刷新、只读深链与移动双路径已核对。回放到期阻断与假平台成功执行分别验收。测试调度已停，运营文件指纹不变。未验真实平台或生产调度。保留包体、10 条 lint 警告、自定义来源录入、无失败步骤的部分成功重试提示为后续项。未提交推送。
