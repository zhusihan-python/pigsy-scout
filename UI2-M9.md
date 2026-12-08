# M9 系统设置交付单

基线 main 2db1158。Codex 制定范围与验收并终审，ZCode GLM-5.4 高实现与验证。先读 AGENTS.md、V1-ACCEPTANCE.md。各组在本单追加实际设置、进度、修订指纹、验证命令和证据、遗留项。仅隔离离线样本和独立端口，不动运营库、已有服务、共享 dist，不提交推送。

## A 后端与契约

负责 api/ 及测试。先发布 OpenAPI 与字段说明供 B、C 使用。复用 WorkbenchStore、现有授权判断与 M4 调度接口，管理入口沿用 /api/v1/admin。只读设置摘要与来源列表、详情和来源新建、编辑分开。保留现有 /health 与管理能力边界。

1. A1、A3。展示连接器、访问方式、范围、用途、限频、授权记录引用及受影响 Scout。支持既有连接器的安全配置，遵循既有允许目录、来源绑定和参数校验。区分授权记录、凭据配置与平台实际验证，缺证据显示未知或待授权，不得视为已通。禁止或缺授权的采集在请求前拦截。
2. A2、A3。默认只读，显式开放管理后沿用同源、CSRF、幂等、并发冲突保护。重试不重复创建、过期编辑返回 409、失败无部分写入。脱敏占位不可覆盖原配置。仅接收允许字段和安全引用，不接收或返回密钥、任意本机路径和含凭据 URL，错误与日志同样脱敏。
3. A1、A2、A6。汇总 Scout 调度状态、下次运行、近期结果、异常与健康信息，复用 M4 编辑、暂停、恢复。区分计划启用、实际运行、数据新鲜度与服务存活。无证据不推断在线。读取、保存设置不触发探测、调度 tick、外联或历史数据重算。

## B 页面与测试

负责 frontend/src。替换 /app/settings 占位，按数据源、平台授权、探测调度、系统健康组织。先做结构，按 A 契约生成类型并接真实接口。提供来源筛选、创建和编辑，保存前说明影响范围，错误保留输入，冲突可刷新。调度复用 M4 操作并可返回对应 Scout。区分演示、未配置、只读和可写，未授权提供原因及下一步；不新增登录、第三方授权流程或明文密钥输入。覆盖加载、空态、失败重试、键盘、窄屏、深链返回。执行类型检查、lint、全套测试，独立构建至 /tmp/pigsy-m9-dist。

## C 独立联验

仅负责 frontend/verification/m9 的脚本与证据。先准备采购和博主两条路径，覆盖授权允许、禁止、缺失，合法与越界来源，脱敏、重复提交、过期冲突、刷新持久化、只读拒写、调度启停与异常提示。验证无意外网络、探测和历史指标变化。待 A、B 同版后以隔离实例执行真实本地 HTTP、浏览器及 M4、M8 相关回归。记录服务字节、源码、契约、构建指纹、通过失败跳过受阻数量，区分合成、回放及真实数据。关闭自建实例。

## Codex 终审

**2026-12-08 Codex 终审通过（A1、A2、A3、A6，限隔离离线范围）。** 基线 main 2db1158，采用 ZCode GLM-5.4 高的 A2、B2 和 C2 最终记录。核对 settings.py 0c15b061、OpenAPI d1f8ed87、前端源码 8f5d552b、实服构建 JS 90ff8ca6。运行时契约与导出 JSON 内容一致。

首轮退回的问题已复核。更换平台或文件须新建来源，部分更新保留隐藏配置与字段权限，URL 片段凭据拒写且旧值脱敏。旧入口变更会使过期版本失效，编辑草稿锁定基线，冲突须明确确认后重载。超过 20 条来源可翻页。管理写入保护、授权拦截和调度复用符合交付范围。

后端 282、前端 280、独立 HTTP 92、浏览器 59 项通过。以 frontend/verification/m9/m9c2-* 为准。浏览器写入前后运行记录、调度 tick 与分析及冻结指标无意外变化，隔离实例已关闭。旧入口同秒冲突依据 A2 进程内测试，M4/M8 使用 C2 相关回归，未重跑各自整套独立脚本。未验证第三方在线授权或生产操作，未部署。

---

# A 组交付记录 · 后端、契约发布与离线测试

## M9-A1（契约发布、系统设置与数据源读写实现、专项测试与全量回归）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（契约 `api/openapi.json` 已发布并验证可重复一致；M9 专项测试 8/8、OpenAPI 契约测试 8/8、全量 11 个 API 测试模块 278/278 全部通过，0 失败 0 跳过 0 受阻）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（开工与收尾均核对一致，`git diff --cached --quiet` 退出 0，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动 `api/` 下 7 个文件与本交付单追加段；未动 `pigsy_scout/`、`frontend/`、`data/`、共享 `frontend/dist`、运营库与现有服务；全量测试均在隔离临时目录与独立回环端口离线执行，收尾核对无残留 `pigsy-m9` 进程。（收尾检查工作区时观测到 `frontend/src/` 有 B 组并行改动，非本组所改。）

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | `uv run --frozen --project api python -W ignore::DeprecationWarning -m api.export_openapi --check` 退出 0 | **已验证达成**：退出 0，sha256 `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`（574,306 字节） |
| ② | `api/tests/test_settings.py` 与更新后的 `test_openapi.py`、`test_admin.py` 全部通过（exit 0） | **已验证达成**：`test_settings` 8/8 OK、`test_openapi` 8/8 OK（合并 16 tests in 5.263s），`test_admin` 并入全量通过 |
| ③ | 全量 `api/tests` 11 个模块回归（M3–M9）返回 exit 0 | **已验证达成**：`Ran 278 tests in 134.471s — OK`，退出 0 |
| ④ | 未暂存未推送、不动运营库/既有服务/共享 dist，并追加本单记录 | **已验证达成**：`staged=0`、`frontend/dist` 未改动、无残留进程、本段已追加 |

### 实际改动（仅 `api/`，未提交）

- `api/settings.py`（新增）：`SettingsCenter` 与全部严格 Pydantic 契约模型（所有请求/响应模型均设 `ConfigDict(extra="forbid")`，无宽松 `dict`）。
  - 读路径严格经 SQLite `?mode=ro` 打开管理工作台，物理保证零写入；复用 `WorkbenchStore` 的 `sources`、`scouts`、`scout_versions`、`runs`、`source_requests`、`scout_schedules`、`scout_schedule_runs`、`scout_schedule_steps`、`scout_schedule_backlog` 表及 `check_source_authorization`、`source_is_recorded`、`resolve_project_file`、`_sanitize_youtube_source`、`replay_block`、`youtube_discovery.key_status`、`find_tender.is_official`。
  - 写路径在同一 `BEGIN IMMEDIATE` 事务内原子写入 `sources`、管理元数据表 `admin_source_meta`（乐观版本 `version` 与 `auth_record_ref`）和幂等登记表 `admin_source_writes`，异常全量回滚无部分写入。
  - 安全与脱敏：连接器级字段白名单；文件类来源仅接受允许目录内相对路径（拒绝绝对路径、`..`、`~`、盘符、协议头与越界符号链接）；官方在线连接器锁定固定官方端点；拒绝凭据字段、明文密钥形态、任意协议的含凭据 URL 与敏感查询参数；拒绝任何脱敏占位文本（`[路径]`、`[REDACTED]`、`[已脱敏]`、`[MASKED]`、`[SECRET]`、`<redacted>`、`***`、`•••`、`●●●` 等）覆盖原配置；输出与错误文案统一脱敏且不回显请求自由文本/路径/密钥。
- `api/admin.py`：在 `Admin.__init__` 组合根挂接 `self.settings = SettingsCenter(self)`。
- `api/app.py`：新增 `AdminSettingsEnvelope`、`AdminSourcesEnvelope`、`AdminSourceDetailEnvelope`、`AdminSourceWriteResultEnvelope` 及 3 条路由（5 个操作）：`GET /api/v1/admin/settings`、`GET/POST /api/v1/admin/sources`、`GET/POST /api/v1/admin/sources/{source_id}`；保留 `/api/v1/health`、`/api/v1/admin/capability`、全部 M3–M8 路由与 `admin_guard` 中间件不变。
- `api/openapi.json`：重新导出（管理路径 `27→30`，写操作 `15→17`）。
- `api/tests/test_openapi.py`：登记 M9 的 3 条路径 / 5 个操作，新增 `test_m9_settings_contract` 钉住全模型 `additionalProperties: false` 与关键常量/必填字段。
- `api/tests/test_admin.py`：更新契约断言计数（管理路径 30、写操作 17）。
- `api/tests/test_settings.py`（新增，8 项）：覆盖默认只读与 503、Host/Origin/CSRF/JSON 守卫、只读零写入与零外联/零历史指标变化、授权/凭据/验证三态区分（含候选平台与 YouTube 密钥配置）、采购与博主双路径采集前拦截与受影响 Scout、幂等创建与编辑、真并发 409 版本冲突、原子失败回滚、脱敏占位不可覆盖原配置、越界路径/符号链接/含凭据 URL/密钥拒绝与错误脱敏、M4 调度联动与四维健康及异常汇总。

### 契约与字段说明（供 B、C 使用）

- **契约指纹**：`api/openapi.json` sha256 `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`（574,306 字节）；管理路由 `30` 条、写操作 `17` 个。
- **访问边界**：沿用既有 `/api/v1/health`（恒 200）与 `/api/v1/admin/capability`（恒 200；未配 `--admin-config` 时 `write_enabled=false, reason_code="admin_not_configured", csrf_token=null`）。以下 5 个端点均要求本机回环 `Host`（否则 `403 host_not_allowed`）且已显式配置 `--admin-config`（否则 `503 admin_not_configured`）；两个 `POST` 写端点另经 `admin_guard` 校验严格同源 `Origin/Referer`（403）、`X-CSRF-Token`（403）与 `Content-Type: application/json`（415）。错误信封统一为 `{error: {code, message, request_id}}`。

#### 1. `GET /api/v1/admin/settings`（只读设置摘要，仅 GET；写方法返回 405）

响应 `data`（`meta: {mode: "admin", as_of}`）：
- `source_kind`: 恒为 `"workbench"`；`replay_only: bool`；`side_effect_notice`: 声明读写均不触发探测、调度 tick、外联或历史指标重算。
- `catalog`:
  - `connectors[]`: 已注册连接器目录（`connector / label / access_modes / access_mode_labels / default_purpose / path_types / credential_requirement / endpoint_fixed_modes / official_endpoint / editable_config_keys`）。
  - `purposes[]`: 系统已知用途目录（`purpose / label`）。
  - `usage_policies[]`: `allowed / forbidden / missing_auth` 及标签。
  - `field_permissions[]`: 博主发现导出的 10 项字段权限定义（`field / label / self_disclosed_only / display_only`）。
- `sources_summary`: `total / authorized / missing_auth / forbidden / purpose_mismatch / recorded_count / live_count / replay_only_blocked_count`。
- `platforms[]`（平台授权矩阵，含已注册连接器与 `CANDIDATE_PLATFORMS` 候选平台 `shopify`、`amazon-sp-api`）：
  - `platform_id / name / integration_status ("registered"|"candidate") / connector / data_content / source_ids / source_count`。
  - 三维分列：`authorization_status ("authorized"|"partial"|"forbidden"|"missing_auth"|"pending_integration")` + `authorization_summary`、`credential_requirement ("none"|"server_api_key_file")` + `credential_status ("not_required"|"configured"|"not_configured")` + `credential_summary`、`verification_status` + `live_platform_verified` + `verification_summary`；另附 `next_step` 与 `doc_url`。
- `schedules`（调度状态汇总，复用 M4 接口）：
  - `scheduler`: 进程内调度循环状态（`automatic / interval_seconds / state / last_tick_at / last_error / note`）。
  - `counts`: `total_scouts / enabled_scouts / configured_schedules / schedule_enabled / schedule_paused / currently_running / with_recent_anomalies`。
  - `items[]`（每 Scout）：`scout_id / name / path_type / scout_status / source_id / source_name / source_authorization_status / version`；**状态分列**：`schedule_configured`、`schedule_enabled`（计划启用，未配置为 `null`）、`schedule_state`、`actually_running`（实际运行中）、`next_run_at`、`schedule`（同 M4 `ScheduleView`）、`last_schedule_run`、`last_collection_run`、`freshness_status ("recorded_succeeded"|"last_run_unsuccessful"|"no_runs")`、`latest_succeeded_at`、`latest_run_at`、`backlog_videos`、`anomalies[]`、`m4_actions`（`can_edit_schedule` 仅 `scout_status=="enabled"` 为 `true`、`can_pause`、`can_resume` 及 M4 端点路径；*注意 M4 `PUT /schedule` 新建计划默认 `enabled=false`，须经 `POST /schedule/resume` 启用*）。
- `health`（四维健康与异常汇总，无证据不推断在线）：
  - `service`: `api_status: "ok"`、`api_version: "v1"`、`legacy_url`、`legacy_status: "unknown"`（永不主动探活旧入口）、`legacy_note`、`checked_at`。
  - `workbench`: `mode: "admin"`、`write_enabled`、`writer_lock_held`、`replay_only`、`real_frozen_configured`、`real_frozen_batch_count`、`data_scope_note`。
  - `data_freshness`: `status ("has_data"|"no_runs_yet")`、`latest_collection_run_at`、`latest_succeeded_collection_at`、`latest_schedule_run_at`、`latest_succeeded_schedule_at`、`latest_source_updated_at`、`note`。
  - `external_platforms`: `live_probe_performed: false`（恒 false）、`summary_status: "not_probed_online"`、来源授权与验证统计计数及 `note`。
  - `anomalies`: `total_anomalies / failed_collection_runs / blocked_collection_runs / failed_or_partial_schedule_runs / interrupted_schedule_runs / items[]`（异常码涵盖 `scheduler_loop_error`、`schedule_enabled_but_scout_disabled`、`schedule_enabled_but_loop_disabled`、`schedule_enabled_but_source_blocked`、`last_schedule_run_anomaly`、`last_collection_run_anomaly`、`schedule_backlog_pending`、`affected_source_unauthorized`）。

#### 2. `GET /api/v1/admin/sources` 与 `GET /api/v1/admin/sources/{source_id}`（只读来源列表与详情）

- 列表查询参数（全选填）：`q`、`connector`、`access_mode`、`usage_policy ("allowed"|"forbidden"|"missing_auth")`、`purpose`、`recorded_only (bool)`、`page (≥1)`、`page_size (1–100)`、`sort ("name"|"updated_at"|"created_at"|"source_id")`、`order ("asc"|"desc")`。返回 `items / total / page / page_size / sort / order / applied_filters / filter_options`。
- 来源核心字段：
  - 基础与版本：`source_id / name / connector / connector_label / connector_registered / access_mode / access_mode_label / is_recorded / path_types / description / data_scope / endpoint_or_path / endpoint_masked / version (≥1) / last_run_at / last_result_summary / created_at / updated_at / updated_by`。
  - 限频快照 `rate_limit`: `limit_per_hour / used_last_hour / remaining_last_hour / allowed_now / reason`。
  - 授权记录 `authorization`: `usage_policy / usage_policy_label / status ("allowed"|"forbidden"|"missing_auth"|"purpose_mismatch") / allowed / pre_collection_intercept / checked_purpose / checked_purpose_label / auth_subject / auth_record_ref / allowed_purposes / allowed_purpose_labels / auth_note / reason / next_step / replay_only_blocked / replay_only_reason`。
  - 凭据配置 `credential`: `requirement ("none"|"server_api_key_file") / status ("not_required"|"configured"|"not_configured") / accepts_api_input: false / reason / next_step`。
  - 平台实际验证 `verification`: `status ("verified_historical"|"local_verified"|"last_run_failed"|"blocked"|"pending_authorization"|"unknown") / status_label / live_platform_verified / evidence_run_id / evidence_at / evidence_data_class / last_error / note`（仅真实/运营在线成功运行历史记为 `verified_historical` 与 `live_platform_verified=true`；授权通过或密钥已配但无实测运行一律 `unknown`；本地回放成功记为 `local_verified` 且 `live_platform_verified=false`）。
  - 详情追加字段：`config`（严格白名单 `SourceConfigView`）、`masked_fields[]`（发生脱敏替换的字段名，编辑时应省略）、`purpose_checks[]`、`affected_scouts[]`、`impact`（`affected_scout_count / enabled_scout_count / scheduled_scout_count / note`）、`editable_config_keys[]`、`endpoint_fixed`、`endpoint_hint`。未知 `source_id` 返回 `404 not_found`。

#### 3. `POST /api/v1/admin/sources` 与 `POST /api/v1/admin/sources/{source_id}`（来源新建与编辑）

- 新建必填：`name / connector / access_mode / usage_policy / rate_limit_per_hour (1–10000) / idempotency_key / operator`；选填：`description / data_scope / auth_subject / auth_record_ref / allowed_purposes / auth_note / endpoint_or_path`（文件类必填安全相对引用；固定官方端点可省略）、`config`（`SourceConfigInput`，按连接器白名单校验）。
- 编辑必填：`expected_version (≥1) / idempotency_key / operator`；其余可编辑字段全选填（`null`/省略保留原值，**不覆盖脱敏原配置**；`clear_auth_record_ref: true` 显式清空 `auth_record_ref`，不可与非空 `auth_record_ref` 同时传）；`connector` 与 `access_mode` 不可篡改。
- 返回 `AdminSourceWriteResult`：`{write: {record_id, kind, source_id, operator, recorded_at, replayed}, source: AdminSourceDetail}`。
- 关键错误码：
  - `409 version_conflict`（过期编辑，数据库未变）、`409 idempotency_payload_mismatch`（同键不同载荷）。
  - `422 masked_placeholder_not_allowed`（提交脱敏占位文本试图覆盖原配置）、`422 config_path_not_allowed`、`422 path_outside_allowed_dir`、`422 credential_in_url_not_allowed`、`422 secret_not_allowed`、`422 endpoint_not_allowed`、`422 unsupported_connector`、`422 unsupported_access_mode`、`422 config_field_not_allowed`、`422 invalid_parameter`。

### 验证命令与结果（全部隔离离线合成与录制回放样本，无真实运营库与外联）

| 命令 | 退出码 | 结果 | 数据来源 |
|---|---:|---|---|
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m api.export_openapi --check` | 0 | `一致：api/openapi.json sha256 d1f8ed87…（574306 字节）` | 静态契约导出 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest -v api.tests.test_settings api.tests.test_openapi` | 0 | `Ran 16 tests in 5.263s — OK`（`test_settings` 8/8 + `test_openapi` 8/8） | 隔离回放 + 合成样本（外联已打桩拦截） |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_admin api.tests.test_analytics api.tests.test_app api.tests.test_demo api.tests.test_m8_frozen api.tests.test_openapi api.tests.test_opportunities api.tests.test_projects api.tests.test_real api.tests.test_settings api.tests.test_suppliers` | 0 | `Ran 278 tests in 134.471s — OK`（全部 11 模块通过，0 失败 0 跳过 0 受阻） | 离线回放 + 合成冻结 + 模拟 |
| `git diff --cached --quiet && pgrep -fl pigsy-m9` | 0 | `staged=0`，无残留自建进程；`frontend/dist` 5 文件指纹与基线逐项一致 | 工作区隔离核验 |

### 修订与文件指纹（SHA-256，基线 `main 2db1158`）

- 后端清单（`find api -maxdepth 3 -type f \( -name '*.py' -o -name 'openapi.json' \) -not -path 'api/.venv/*' | sort | xargs shasum -a 256 | shasum -a 256`）：`bd06c0b54448c2a663e5e588456898dbe81c99f4862a7ef22536ca958f7f560e`
  - `api/settings.py`：`f2a7ba4b669807c2878ace4901d9b28e71fb25fe8cd3173d9e59138b19599809`
  - `api/admin.py`：`534ffc073123e273358d11caf5ccdb585e6adda07d9afd53f76a285923b03754`
  - `api/app.py`：`d2d86ab16c010cd902bd57b7a51427f9b0da5505d7e32847629be8c1762f3c4b`
  - `api/openapi.json`：`d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`
  - `api/tests/test_settings.py`：`70c89be3b8c0f48aaa4a859bd43d4eff1f5111c8cca2b7f39f96e3396033a62b`
  - `api/tests/test_openapi.py`：`66f18e8cdfd341c53b8491b5553fa8c8b1deccb0fdd37cbf562c33d55b71a7d0`
  - `api/tests/test_admin.py`：`b1b475d600365845e7112edafc44d2da1b263ddd03a479b68abe58be3e1bd545`
- 共享 `frontend/dist` 保护（未改动）：`index.html` `70d16fe7…`、`assets/index-BfL1tfqH.js` `7a3c0c66…`、`assets/index-3o6CLLSO.css` `14c9b62a…`。

### 初见审查（多疑资深工程师反驳与回应）、确信度与遗留项

1. *反驳：「你把 `version` 存在伴随表 `admin_source_meta` 而非直接改 `pigsy_scout/workbench.py` 的 `sources` 表，如果外部进程或旧入口直接调 `WorkbenchStore.update_source()` 改了来源，你的 `expected_version` 不会递增，可能错过一次旧入口引起的并发覆盖。」*
   - **回应**：成立。按分工 A 组职责限定在 `api/` 及测试且不动 `pigsy_scout/`；同时管理工作台已由 `WorkbenchStore` 的 `flock` 单写锁保证单进程独占写入，因此在管理服务运行期间不存在其他进程写同一库。若后续需要在同一进程内同时暴露旧入口与 UI 2.0 写操作，建议将 `version` 或更新时间戳校验下沉至 `WorkbenchStore.update_source`（列为优化建议，本次不顺手改动 `pigsy_scout/`）。确信度：**高**。
2. *反驳：「`POST /api/v1/admin/sources/{source_id}` 允许修改文件类来源的 `endpoint_or_path`（校验相对路径与允许目录），若已有 Scout 绑定了该来源，旧 Scout 版本里缓存的 `replay_file`/`operator_file` 可能与新路径不一致，后续编辑该 Scout 时会触发 `_require_source_file` 报错。」*
   - **回应**：成立。这与 `WorkbenchStore.update_source` 的既有边界一致（来源文件变更后需更新受影响 Scout 版本或新建来源）；详情接口已完整列出 `affected_scouts` 与 `impact.note` 提示影响范围，且编辑来源本身不会修改已有 Scout 的冻结版本或重算历史运行。确信度：**高**。
3. *反驳：「`POST /api/v1/admin/sources` 支持 `stackexchange-forum` 的配置分支（当该连接器注册到 `CONNECTORS` 时），但本服务默认启动未注册论坛连接器，该分支目前仅靠静态审查未在 `test_settings.py` 中实跑。」*
   - **回应**：成立。默认管理服务只注册了 4 个内置连接器（`find_tender`、`operator`、`creator_discovery`、`youtube_public_api`），全部 4 个内置连接器均已在 `test_settings.py` 实跑覆盖；`stackexchange-forum` 仅在未来显式注册时生效，当前未注册状态会正确返回 `422 unsupported_connector`。确信度：**中**（已如实登记为未测扩展分支）。
4. **遗留项**：B 组前端接线/测试/独立构建及 C 组同版真实 HTTP/浏览器联验与 M4/M8 回归，待 B/C 组基于已发布的 `api/openapi.json`（`d1f8ed87…`）完成并交 Codex 终审；本组未做任何提交或推送。

---

# B 组交付记录 · 系统设置页面、A 契约接线与测试

## M9-B（结构实现、按 A 契约 `d1f8ed87…` 生成类型与 `live.ts` 接线、全套测试与独立构建）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（先完成四区块页面结构与离线测试，随后检测到 A 组已发布 `api/openapi.json` `d1f8ed87…`，立即执行 `npm run gen:api` 对齐全部契约类型并完成 `live.ts` 接线、运行时校验 `SETTINGS_CHECKS`、全套前端验证与 `/tmp/pigsy-m9-dist` 独立构建）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（开工与收尾均核对一致，`git diff --cached --quiet` 退出 0，未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动 `frontend/src` 下 21 个文件（新增 9、修改 12）与本交付单追加段；未改动 `api/`、`pigsy_scout/`、`data/`、共享 `frontend/dist`；未安装依赖、未启动任何服务、未发外部请求、未触碰运营库。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | `cd frontend && npm run -s typecheck`、`npm run -s lint`（0 错误、警告 ≤ 基线 10）、`npm run -s test`（既有与新增全通过）均返回 exit 0 | **已验证达成**：typecheck exit 0；lint exit 0（10 既有警告 0 错误，新文件 0 警告）；test exit 0（14 文件 **276 项**通过 = 既有 260 + `settings.test.tsx` 15 + `live.test.ts` M9 契约 1；0 失败 0 跳过） |
| ② | `npx vite build --outDir /tmp/pigsy-m9-dist --emptyOutDir` 返回 exit 0，且共享 `frontend/dist` 5 文件 sha256 与基线逐项一致 | **已验证达成**：独立构建 exit 0（160ms，产物 5 文件输出至 `/tmp/pigsy-m9-dist`）；共享 `frontend/dist` 5 文件指纹前后逐行相同 |
| ③ | 若收尾前 A 组发布 OpenAPI 契约，执行 `npm run gen:api` 并完成 `live.ts` 接线与契约校验 | **已验证达成**：对齐 `api/openapi.json` `d1f8ed87…`，生成 `schema.d.ts` `1c88b7e7…`，`live.ts` 绑定 5 个 M9 端点并启用 `SETTINGS_CHECKS` 运行时逐字段校验 |
| ④ | 仅改 `frontend/src` 与 `UI2-M9.md`，不提交不推送 | **已验证达成**：`staged=0`，未触碰 `api/`、`pigsy_scout/`、`data/` 与共享 `dist` |

### 实际改动（仅 `frontend/src`，未提交）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/api/schema.d.ts` | 由 `npm run gen:api` 从 A 组 `api/openapi.json`（`d1f8ed87…`）重新生成，包含 M9 全部设置与数据源模型。 |
| `frontend/src/api/settings.ts`（新增） | M9 契约投影（直接引用 `schema.d.ts`）、运行时校验 `SETTINGS_CHECKS`（`summary/sources/detail/write`）、URL 参数读写与深链往返（`settingsPath`/`sourceNewPath`/`sourceEditPath`/`scoutFromSettingsPath`）、脱敏占位与明文密钥/含凭据 URL/任意本机路径拦截、全字段 `masked_fields` 省略保护与 `clear_auth_record_ref`、保存前影响范围计算 `computeSourceImpact`、演示/未配置/只读边界文案。 |
| `frontend/src/api/live.ts`、`contract.ts`、`index.ts` | 在 `liveApi(true)` 挂载 `settingsApi()`（`GET /admin/settings`、`GET/POST /admin/sources`、`GET/POST /admin/sources/{id}`，写请求带 `X-CSRF-Token` 与请求体 `idempotency_key`，读写均经 `SETTINGS_CHECKS` 校验；`liveApi(false)` 演示模式不暴露 `settings`）。 |
| `frontend/src/data-mode.ts` | `useSwitchDataMode` 从真实切回演示时清理设置专用参数 `SETTINGS_REAL_ONLY_PARAMS`（使用 `source_q` 避免与演示商机页 `q` 冲突）。 |
| `frontend/src/hooks.ts` | 新增 `useSettingsAccess`（严格区分 `demo / unconfigured / unwired / settling / failed / readonly / writable`；对 `admin_not_configured` 不发 503 设置请求，对已挂工作台只读实例可读摘要与来源但禁写）、`useSettingsSummary`、`useSettingsSources`、`useSettingsSourceDetail`（404 不重试）、`useCreateSettingsSource` 与 `useEditSettingsSource`（按意图分配体字段 `idempotency_key`）；`useSaveSchedule` / `useSchedulePauseResume` 写后同步失效 `['settings-summary', mode]`。 |
| `frontend/src/components/settings-sources.tsx`（新增） | 区块 1「数据源配置」：关键词/连接器/接入方式/授权策略/用途筛选（写入 URL、支持清除）、桌面表格与窄屏卡片（`data-narrow="sources-cards"`）、限频近 1 小时用量、授权/凭据/验证三态标识、受影响 Scout 计数与新建/编辑入口；详情抽屉（`?source=<id>` 深链、Escape 关闭、三态核查、逐用途门禁、受影响 Scout 跳转与 404/错误独立重试）。 |
| `frontend/src/components/settings-authorizations.tsx`（新增） | 区块 2「平台授权与合规边界」：展示已注册与候选平台矩阵，分列授权记录、服务端凭据配置、平台实际验证（缺证据示未知/待授权，不视为已通），提供原因、下一步与来源/官方文档跳转；明确声明不新增登录、第三方授权流程或明文密钥输入。 |
| `frontend/src/components/settings-schedules.tsx`（新增） | 区块 3「探测调度汇总」：调度循环状态与异常条、每 Scout 分列配置状态/计划启用/实际运行/数据新鲜度与近期结果/异常；直接复用 M4 `ScheduleForm`、`useSaveSchedule`、`useSchedulePauseResume`（尊重 `writable` 与服务端 `m4_actions`，含 409 冲突刷新），并可跳转对应 Scout 详情且支持深链返回。 |
| `frontend/src/components/settings-health.tsx`（新增） | 区块 4「系统健康与运行边界」：分列 `/api/v1/health` 服务存活（无证据不推断在线）、数据新鲜度、外部平台未外联探测与调度器状态、工作台读写边界与异常汇总及旧工作台入口。 |
| `frontend/src/routes/settings.tsx`（新增） | `/app/settings` 主页：分区锚点键盘导航、模式/权限横幅、计数汇总、摘要与来源列表独立加载与重试、保存/创建返回提示、来源详情抽屉。 |
| `frontend/src/routes/settings-source-form.tsx`（新增） | `/app/settings/sources/new` 与 `/app/settings/sources/:id/edit`：受控连接器与接入方式、固定官方端点锁定展示、`auth_record_ref` 与 `auth_note`、白名单 `config.platform`、保存前影响范围说明（关联 Scout、策略收紧预警、脱敏保留与无副作用声明）、校验/服务端/网络错误保留输入、409 版本冲突支持「刷新最新配置（保留当前输入）」与「载入最新配置」、深链返回保留原筛选。 |
| `frontend/src/App.tsx`、`components/app-shell.tsx`、`routes/scout-detail.tsx` | 替换 `/app/settings` 占位并新增来源新建/编辑路由；移除侧栏「系统设置」`wip` 标记；`ScoutDetailPage` 支持 `?from=settings&return=...` 时展示「← 返回系统设置」深链回跳。 |
| `frontend/src/test/settings-fixtures.ts`、`settings.test.tsx`（新增）、`api/live.test.ts`、`app.test.tsx`、`projects.test.tsx` | 同步原「系统设置未开放」旧侧栏/路由断言；新增 15 项设置页面/表单/纯函数/调度复用测试与 1 项 `liveApi(true).settings` 契约集成测试。 |

### 验证命令与结果（全部为 jsdom + 内存合成夹具模拟结果，无真实服务、回放库、外联或真实浏览器）

| 检查 | 命令 | 退出码 | 结果 | 属性 |
|---|---|---:|---|---|
| OpenAPI 生成 | `cd frontend && npm run -s gen:api` | 0 | `../api/openapi.json → src/api/schema.d.ts`（`1c88b7e7…`） | 静态契约生成 |
| 类型检查 | `cd frontend && npm run -s typecheck` | 0 | 通过 | 静态检查 |
| Lint | `cd frontend && npm run -s lint` | 0 | 10 警告 0 错误（全为基线既有警告，新增/改动文件 0 新警告；93 文件） | 静态检查 |
| 全套测试 | `cd frontend && npm run -s test -- --reporter=dot` | 0 | **14 文件 276 项通过**（0 失败 0 跳过；7.09s） | jsdom 内存合成模拟 |
| 独立构建 | `cd frontend && npx vite build --outDir /tmp/pigsy-m9-dist --emptyOutDir` | 0 | 通过（160ms，5 文件输出至 `/tmp/pigsy-m9-dist`） | 离线构建产物 |
| 共享 dist 保护 | `find frontend/dist -type f \| sort \| xargs shasum -a 256` | 0 | 5 文件 sha256 与开工基线逐项一致，未改动 | 隔离核验 |

### 修订、契约与构建指纹（SHA-256，基线 `main 2db1158`）

- 契约与生成类型：`api/openapi.json` `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`；`frontend/src/api/schema.d.ts` `1c88b7e76d5f05acdaeaf524c2f44f7c0bfff9619e1a5a830da8bf5f7dd2017a`。
- 前端源码清单（`git ls-files -m -o --exclude-standard -- frontend/src | sort | xargs shasum -a 256 | shasum -a 256`，21 文件）：`f7b4c0f5f906a4739fc56658894ebf006408a9a10c23d6b23f03973bca91278a`
  - `frontend/src/App.tsx`：`2ab64bdf6b01426b…` · `frontend/src/components/app-shell.tsx`：`2cb17c48667696ef…`
  - `frontend/src/api/contract.ts`：`24e9dc27f487f8b5…` · `frontend/src/api/index.ts`：`343a5abca18268a4…` · `frontend/src/api/live.ts`：`3bd3c7f682112acd…` · `frontend/src/api/settings.ts`：`5db815632b47fff6…`
  - `frontend/src/data-mode.ts`：`c7c6c1c8ca7aa1d8…` · `frontend/src/hooks.ts`：`82766e51e98388cc…` · `frontend/src/routes/scout-detail.tsx`：`9ba8bc11be561406…`
  - `frontend/src/components/settings-sources.tsx`：`2c709c5b2a478c12…` · `frontend/src/components/settings-authorizations.tsx`：`408fbd80a9cba49e…` · `frontend/src/components/settings-schedules.tsx`：`351deaee8a0838fa…` · `frontend/src/components/settings-health.tsx`：`a5ad7db059910cc5…`
  - `frontend/src/routes/settings.tsx`：`9b82f2b8345eba71…` · `frontend/src/routes/settings-source-form.tsx`：`b7b28eb3dd584235…`
  - `frontend/src/settings.test.tsx`：`d4f8017e7acd7b4e…` · `frontend/src/test/settings-fixtures.ts`：`955de7eaeaeb4395…` · `frontend/src/api/live.test.ts`：`be3a23c025b8349a…` · `frontend/src/app.test.tsx`：`d701cbf3a3ed08d4…` · `frontend/src/projects.test.tsx`：`ea81f3551c56e99b…`
- 独立构建 `/tmp/pigsy-m9-dist`：
  - `index.html`：`1dac08388facf0f0650bb4feee96a508928187aad2972853e904c9a307d8d306`
  - `assets/index-CUlWcEGV.js`（941.18 kB）：`6c24c14779720d24c2f54b0cd27f03f320894e0f67e48d65d44c4c62199944e7`
  - `assets/index-BqfZSbau.css`（71.90 kB）：`7f483ecaf372ba07f95802b5bce678e4ed8c86e5c53d83935ff0eebf1bfd09cc`
- 共享 `frontend/dist` 未变：`index.html` `70d16fe7…`、`assets/index-BfL1tfqH.js` `7a3c0c66…`、`assets/index-3o6CLLSO.css` `14c9b62a…`。

### 初见审查（多疑资深工程师反驳与回应）、确信度与遗留项

1. *反驳：「`SettingsSourceFormPage` 在编辑连接器级 `config` 时目前仅开放了白名单字段 `platform`（针对 `creator_discovery`/`youtube_public_api`），并未在前端表单里直接渲染 `creator_discovery` 的 10 项 `field_permissions` 或 `find_tender` 的 `stages/window_days` 编辑控件，编辑这些来源时是否会把既有 `config` 字段洗掉？」*
   - **回应**：已核对 `buildSourceEditBody` 与 A 组 `api/settings.py`：`buildSourceEditBody` 仅在 `platform` 确实发生变化时才携带 `config: { platform }`，未改动时彻底省略 `config` 字段；同时 A 组服务端在合并 `config` 时以 `existing_config=current["config"]` 为底增量合并，不会洗掉既有 `field_permissions` 或其他配置键。若后续需要在 UI 2.0 内直接编辑 10 项博主字段权限或采购抓取窗口，可按 `catalog.field_permissions` 与 `editable_config_keys` 增量扩展（列为后续建议，不顺手扩范围）。确信度：**高**。
2. *反驳：「`GET /api/v1/admin/sources` 默认 `page_size=20`，但 `SettingsSourcesSection` 未渲染分页翻页条；若工作台登记超过 20 个数据源，列表页仅能通过筛选缩小范围查看第 1 页。」*
   - **回应**：成立。当前单工作台内置与试点来源通常为个位数，列表已提供 `source_q / connector / access_mode / usage_policy / purpose` 组合筛选并展示 `共 N 个数据源`；但超过 20 条时缺少分页控件确实是已知边界，已登记为后续优化建议，待有超过 20 个来源的场景再补充翻页。确信度：**高**。
3. *反驳：「本轮验证全部跑在 jsdom + 内存合成夹具上，尚未针对 A 组真实本地 FastAPI 实例用真实浏览器跑完新建/编辑/409/M4 调度联动。」*
   - **回应**：成立且符合分工。本组只负责 `frontend/src` 实现、单元测试与独立构建 `/tmp/pigsy-m9-dist`；真实本地 HTTP、真实浏览器联验与 M4/M8 回归已交接给 C 组基于同版 `api/openapi.json`（`d1f8ed87…`）与 `/tmp/pigsy-m9-dist`（`6c24c147…`）独立执行。确信度：**高**（针对静态契约与单元测试）；真实端到端联验待 C 组实测确认。
4. **遗留项**：真实本地 HTTP/浏览器端到端联验及 M4/M8 联验回归待 C 组执行；未做提交、推送或更新共享 `frontend/dist`。

## M9-B2（退回修复：来源分页与失效页处理、编辑基线防漂移与 409 显式确认丢弃重载、编辑锁定来源平台与文件地址）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（`typecheck` exit 0、`lint` exit 0 / 0 错误 / 10 既有警告、`vitest` 全套 14 文件 **280/280** 通过、独立构建 `/tmp/pigsy-m9-b2-dist` exit 0、共享 `frontend/dist` 未变）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（`git diff --cached --quiet` 退出 0，未暂存、未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动 `frontend/src` 下 7 个文件与本交付单追加段；未动 `api/`、`pigsy_scout/`、`data/`、`frontend/verification/`、共享 `frontend/dist`、既有服务与运营库；全部验证均隔离离线执行，收尾核对无 `pigsy-m9` 进程残留。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | 仅改 `frontend/src` 与追加 `UI2-M9.md`，不触碰 `api/`、既有服务、运营库与共享 `frontend/dist`，不提交推送 | **已验证达成**：仅改 `frontend/src` 7 文件 + `UI2-M9.md`，`staged=0`，无 `pigsy-m9` 进程，共享 `frontend/dist` 5 文件 sha256 与基线逐项一致 |
| ② | `cd frontend && npm run -s typecheck`、`npm run -s lint`（0 错误、警告 ≤ 基线 10）、`npm run -s test`（全套通过）均返回 exit 0 | **已验证达成**：typecheck exit 0；lint exit 0（0 错误 10 既有警告，0 新增警告）；test exit 0（14 文件 **280 项**通过，0 失败 0 跳过） |
| ③ | `cd frontend && npx vite build --outDir /tmp/pigsy-m9-b2-dist --emptyOutDir` 返回 exit 0 | **已验证达成**：exit 0（893ms，5 文件输出至 `/tmp/pigsy-m9-b2-dist`） |

### 实际改动（仅 `frontend/src` 下 7 文件，未提交）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/api/settings.ts` | ① 新增 `SETTINGS_SOURCE_PAGE_SIZES`（`[10, 20, 50]`，默认 20）与 `SettingsSourceListFilters`；`SETTINGS_REAL_ONLY_PARAMS` 加入 `source_page`、`source_page_size`；`readSettingsUrl` 解析并兜底非法/非正分页与每页条数参数（兼容读取 `page` / `page_size`）。② 编辑模式在 `validateSourceDraft` 拒绝篡改 `endpoint_or_path` 与 `config_platform`，`buildSourceEditBody` 始终省略 `endpoint_or_path` 与 `config`，`computeSourceImpact` 同步说明编辑锁定来源身份。③ 新增 `diffSourceDetails(baseline, latest)` 纯函数用于版本漂移/409 差异对照。 |
| `frontend/src/routes/settings.tsx` | 拆出 `patchSourceFilters`（任一筛选变更自动清 `source_page`/`page` 回第 1 页）、`clearSourceFilters`（清筛选并重置第 1 页，保留每页条数）、`changeSourcePage`（翻页写入 `source_page` 并清旧 `page`）、`changeSourcePageSize`（变更每页条数并重置第 1 页）；`fromSearch` 原样保留 `source_page`/`source_page_size` 供抽屉、编辑、新建与 Scout 深链往返保页。 |
| `frontend/src/components/settings-sources.tsx` | 区分 `data.total === 0` 与越界失效页（`data.total > 0 && data.items.length === 0`）：失效页不再误报「暂无数据源」或「无匹配」，桌面与窄屏统一展示显式失效页卡片（含「回到末页（第 N 页）」「回到第 1 页」及筛选态「清除筛选条件」）；新增 `<nav aria-label="数据源分页">` 分页条（上一页/第 X / Y 页/下一页/每页 10·20·50 条/总数与当前区间，越界页点上一页直达末页）。 |
| `frontend/src/routes/settings-source-form.tsx` | ① 编辑页在 `SourceFormInner` 内用 `useState` 冻结 `baseline`，后台 `detailQuery` 刷新仅更新 `latest`，`expected_version` 与脱敏/差异基线绝不随刷新漂移。② 后台刷新版本变更（`stale`）或提交遇 `409 version_conflict` 时保留用户输入供对照、展示 `baseline → latest` 字段差异、禁用保存按钮（彻底禁止旧草稿套用新版覆盖）。③ 要求勾选版本绑定的显式确认框（若确认期间服务端再次推进版本自动取消勾选）并点「确认丢弃草稿并重载最新配置」；重载失败时保留原草稿且继续禁写，成功后重置 `baseline` 与 `draft` 为服务端最新配置。④ 编辑模式将连接器、接入方式、来源平台（`data-locked-field="platform"`）与文件/端点地址（`data-locked-field="endpoint_or_path"`）全部锁定为只读展示，提示更换来源身份须新建并提供保留原筛选/页码的「新建数据源」链接；新建模式保留完整可编辑配置。 |
| `frontend/src/test/settings-fixtures.ts` | 修正 `filterSynthSources` 按 `page` / `page_size` 真实切片；补全 `creator_discovery` 目录项，新增 `synthCreatorDiscoverySource` 与 `synthManySources(count)` 合成夹具。 |
| `frontend/src/settings.test.tsx` | 更新 URL 解析、编辑锁定校验/载荷、差异计算与切回演示清理断言；新增 4 项专项测试（19 项总计）：超过 20 条分页/每页条数/筛选重置/抽屉与编辑往返保页（及 Scout 往返保页）、非法与越界失效页及编辑后末页失效一键恢复、编辑锁定来源平台与文件地址及新建可编辑、后台刷新基线防漂移（含 v4→v5 再次推进重置勾选）与 409 禁旧草稿覆盖/重载失败保草稿/显式确认丢弃重载。 |
| `frontend/src/api/live.test.ts` | 补充 `settings.listSources` 透传 `page=2&page_size=20` 的请求 URL 与响应字段断言。 |

### 验证命令与结果（全部隔离离线：静态检查 + jsdom 内存合成模拟 + 离线独立构建，无真实服务/运营库/外联）

| 检查 | 命令 | 退出码 | 结果 | 属性 |
|---|---|---:|---|---|
| 类型检查 | `cd frontend && npm run -s typecheck` | 0 | 通过 | 静态检查 |
| Lint | `cd frontend && npm run -s lint` | 0 | 10 警告 0 错误（全为基线既有警告，0 新增；93 文件） | 静态检查 |
| 全套测试 | `cd frontend && npm run -s test -- --reporter=dot` | 0 | **14 文件 280 项通过**（0 失败 0 跳过；7.31s；`settings.test.tsx` 19 项 + `live.test.ts` 等） | jsdom 内存合成模拟 |
| 独立构建 | `cd frontend && npx vite build --outDir /tmp/pigsy-m9-b2-dist --emptyOutDir` | 0 | 通过（893ms，5 文件输出至 `/tmp/pigsy-m9-b2-dist`） | 离线构建产物 |
| 隔离与共享 dist 核验 | `git diff --cached --quiet && find frontend/dist -type f \| sort \| xargs shasum -a 256 && pgrep -fl pigsy-m9` | 0 | `staged=0`；共享 `frontend/dist` 5 文件 sha256 与基线逐项一致；无 `pigsy-m9` 进程 | 工作区隔离核验 |

### 修订、契约与构建指纹（SHA-256，基线 `main 2db1158`）

- 契约与生成类型（未改动）：`api/openapi.json` `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`；`frontend/src/api/schema.d.ts` `1c88b7e76d5f05acdaeaf524c2f44f7c0bfff9619e1a5a830da8bf5f7dd2017a`。
- 前端源码清单（`git ls-files -m -o --exclude-standard -- frontend/src | sort | xargs shasum -a 256 | shasum -a 256`，21 文件）：`8f5d552bc99119fad058237528252ac094e5be256fc283563e478f0e989593c6`
  - `frontend/src/api/settings.ts`：`da2bdde41a479addd459371e100f2a8b9872c8681ba7229ed28b0c41b8f08d62`
  - `frontend/src/routes/settings.tsx`：`22721b6d7d9e730e2efbd06e9a61e754327bc9fdececa8e5de45171986ae2056`
  - `frontend/src/components/settings-sources.tsx`：`ee93bbe0d31489d5abf670d5a79b917b518f5a95a58d972a9459e6ca03fd65b8`
  - `frontend/src/routes/settings-source-form.tsx`：`ae9dea56fc0b285c4712f3411ecf907bcf146136eff6de5abd01501e683159b7`
  - `frontend/src/test/settings-fixtures.ts`：`6ca88b900c49e165c404eb36250fe1858cf5509eac385cc66f8ebb0d23889d582`
  - `frontend/src/settings.test.tsx`：`36351ba8bfc1df1362047249adb65e7168bc67a2931af9a212b5adad7a01ef1d`
  - `frontend/src/api/live.test.ts`：`9ab8727cf0b13a41a80713acb55a0c3f0c33d2b628de632b2c7a09c0e4b83f92`
- 独立构建 `/tmp/pigsy-m9-b2-dist`（供终验）：
  - `index.html`：`d170a75ce3985ccf1bebed7d03125e93c7455f65bc8864dd86d7f3fa5dc20b56`
  - `assets/index-CBodjwyR.js`（949.21 kB）：`90ff8ca60ab72cfd443be565b3c2e9c76497c501f4a26f1060222114b6fef65d`
  - `assets/index-DEW-1z-Z.css`（72.37 kB）：`f9291fbb24a6e13e68d3775578193bf614ae5e33327c9e7fcc0ff1817cdba71d`
  - `assets/boar-Be2jxIXl.png`：`dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7`
  - `icons.svg`：`b45fa506195cfcdef406ba9f0c77b36ddc1a7c224040926ec70abc2fdea7b93a`
- 共享 `frontend/dist` 未变：`index.html` `70d16fe7…`、`assets/index-BfL1tfqH.js` `7a3c0c66…`、`assets/index-3o6CLLSO.css` `14c9b62a…`。

### 初见审查（多疑资深工程师反驳与回应）、确信度与遗留项

1. *反驳：「`SETTINGS_REAL_ONLY_PARAMS` 纳入了 `source_page` / `source_page_size`，而 `readSettingsUrl` 也兼容裸参数 `page` / `page_size`；若用户手输 `?mode=real&page=2` 后切回演示模式，`useSwitchDataMode` 不会清掉裸 `page`。」*
   - **回应**：成立且为刻意权衡。`useSwitchDataMode` 在全站（含 `/opportunities` 演示页）共用，将裸 `page` / `page_size` 写入全局清理名单会误伤商机列表切演示的分页状态；设置页所有交互写回均规范化为 `source_page` / `source_page_size` 并删除裸参数，且演示模式在设置页不发任何列表请求，无数据串扰风险。确信度：**高**。
2. *反驳：「前端在 UI、校验与 `buildSourceEditBody` 三层锁定了来源平台与文件地址，但 `api/settings.py` 的 `POST /api/v1/admin/sources/{source_id}` 契约仍允许可选传 `endpoint_or_path` / `config`，绕过前端直调 API 仍可能改写。」*
   - **回应**：成立。按分工 B2 仅限 `frontend/src`、不动 `api/`；前端提交绝不携带 `endpoint_or_path` 与 `config`，并明确引导更换身份须新建数据源。若需服务端同步强制拒改，建议由 A 组另立改动收紧 `api/settings.py`（列为建议，不跨组顺手修改）。确信度：**高**。
3. *反驳：「本轮验证仍为 jsdom 内存合成夹具与静态构建，尚未针对真实本地 FastAPI 实例与真实浏览器走完 >20 条分页、失效页、后台刷新防漂移与 409 丢弃重载。」*
   - **回应**：成立且符合分工。已产出同版独立构建 `/tmp/pigsy-m9-b2-dist`（`90ff8ca6…`）及完整源码指纹（`8f5d552b…`），供 C 组隔离真实 HTTP/浏览器联验与 Codex 终审复核。确信度：**高**（静态与单元测试）；端到端实测待终验确认。
4. **遗留项**：待 C 组基于 `/tmp/pigsy-m9-b2-dist` 与同版后端完成真实本地 HTTP/浏览器终验及 Codex 终审；未做提交、推送或覆盖共享 `frontend/dist`。

---

# C 组交付记录 · 隔离样本、独立断言与同版正式联验

## M9-C1（准备段基线预检 + A1/B1 同版机械核对 + 正式轮真实本地 HTTP/浏览器/M4/M8 联验）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（正式轮 `TAG=m9c1` 针对 `M9-A1` + `M9-B1` `/tmp/pigsy-m9-dist` 返回 exit 0：**101 通过 / 0 失败 / 0 跳过 / 0 受阻** = HTTP 76/76 + 浏览器 25/25；3 个自建隔离实例 8866/8867/8868 已全部关闭）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（`account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅新增/修改 `frontend/verification/m9/` 下脚本与证据及本交付单追加段；不动 `api/`、`frontend/src/`、`pigsy_scout/`、`data/`、共享 `frontend/dist`、运营库与既有服务；所有隔离实例与造数进程均挂外联绊线（`HTTP_PROXY/HTTPS_PROXY/ALL_PROXY=http://127.0.0.1:9`，`NO_PROXY=127.0.0.1,localhost`）。

### 脚本与证据清单（`frontend/verification/m9/`）

- `m9c_seed_settings.py`：离线隔离造数（采购 + 博主双路径，7 个来源覆盖允许/禁止/缺失授权与官方固定端点，5 个关联 Scout 覆盖计划启用/暂停/从未运行/采集前阻断/失败运行/成功运行）。
- `m9c_instance.sh`：独立快照与三实例管理（`8866 W` 可写管理 + 冻结指标、`8867 R` 未配置管理只读对照、`8868 D` 演示对照），含指纹登记、非回环 TCP 连接抽样与隔离前后核对。
- `m9c_http_verify.py`：独立 HTTP 断言（76 项，钉住 A 契约与 B 构建指纹，覆盖只读拒写、CSRF/Origin/Host/Content-Type/Method 守卫、三态授权、凭据与平台验证分离、受影响 Scout、合法与 5 类越界路径/4 类凭据拒绝、脱敏占位不可覆盖原配置、省略与显式 `null` 保留原值、幂等重放与 409 冲突、原子失败回滚、重启持久化、M4 调度启停、M8 工作台分析与 M3 冻结指标零变化、全程零路径/密钥泄露）。
- `m9c_browser_settings.mjs`：独立浏览器断言（25 项，由 `ego-browser nodejs` 执行，覆盖实际服务字节一致、四区块渲染、筛选与详情抽屉深链、只读/演示区分、新建表单影响范围与越界拦截后保留输入、390px 窄屏卡片布局无溢出、键盘锚点与 Tab 焦点、Scout 详情深链返回恢复筛选、全程跨导航零外联与零控制台错误）。
- `m9c_final_run.sh`：一键编排脚本（`TAG=m9cprep SNAP_SOURCE=head` 准备段 / `TAG=m9c1` 正式段）。
- 证据文件：`m9c1-snapshot-fingerprints.txt`、`m9c1-instance-status.txt`、`m9c1-http-settings.txt`、`m9c1-browser-settings.txt`、`m9c1-isolation-before.txt`、`m9c1-isolation-after.txt`、`m9c1-seed-settings.json` 及截图 `shots/m9c1/*.png`。

### 验证命令与结果（全部为隔离离线合成与录制回放样本，零真实运营数据、零外联）

| 轮次 / 命令 | 退出码 | 通过 | 失败 | 跳过 | 受阻 | 数据来源 |
|---|---:|---:|---:|---:|---:|---|
| 准备段：`TAG=m9cprep SNAP_SOURCE=head sh frontend/verification/m9/m9c_final_run.sh` | 3 | 8 | 0 | 0 | 12 | HEAD `2db1158` 基线（仅新契约/新页面受阻） |
| 正式轮：`TAG=m9c1 sh frontend/verification/m9/m9c_final_run.sh`（HTTP + M4/M8 回归） | 0 | 76 | 0 | 0 | 0 | 隔离合成 + 录制回放（非真实运营数据） |
| 正式轮：`TAG=m9c1 sh frontend/verification/m9/m9c_final_run.sh`（真实浏览器） | 0 | 25 | 0 | 0 | 0 | 隔离合成 + 录制回放（`ego-browser nodejs`） |
| 正式轮合计 | **0** | **101** | **0** | **0** | **0** | 隔离实例 8866/8867/8868 已关闭，非回环 TCP=none |

### 同版与服务字节指纹（`m9c1`，基线 `main 2db1158`）

- 后端全部 `.py` 清单（`base-manifest`）：`dbe5d7d7266b8ba1b8ab2f6ec96fcdf20a3577a751c3ed5fa9efcd1d94602b91`
- 契约 `api/openapi.json`：`d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`（与 A 组发布钉值一致；8866 实测 `/openapi.json` JSON 内容一致）
- 前端源码清单（`front-src-manifest`）：`68c7e397725082c7dfcf73363fe2081ea157a7c27cf1276b834f95637f02d391`
- 独立构建 `/tmp/pigsy-m9-dist`（M9-B1，与 8866 实际服务 `/app/` 及资源逐字节一致）：
  - `index.html`：`1dac08388facf0f0650bb4feee96a508928187aad2972853e904c9a307d8d306`
  - `assets/index-CUlWcEGV.js`：`6c24c14779720d24c2f54b0cd27f03f320894e0f67e48d65d44c4c62199944e7`
  - `assets/index-BqfZSbau.css`：`7f483ecaf372ba07f95802b5bce678e4ed8c86e5c53d83935ff0eebf1bfd09cc`
- 共享 `frontend/dist` 5 文件指纹未变（`index.html` `70d16fe7…`、`assets/index-BfL1tfqH.js` `7a3c0c66…`、`assets/index-3o6CLLSO.css` `14c9b62a…`）。

### 初见审查（反驳与回应）、确信度与遗留项

1. *反驳：「`W5-2`（YouTube `config` 中夹带 `api_key`）返回了 `422 invalid_parameter`（Pydantic `extra="forbid"`），而不是 A 组契约文档里列出的 `config_field_not_allowed`。」*
   - **回应**：已实测确认密钥确实被 422 拒绝且响应中无密钥回显，安全边界成立；原因码落到通用 `invalid_parameter` 属于低严重度契约细化项，记为建议供 Codex 终审决定是否需要单独映射。确信度：**高**。
2. *反驳：「浏览器 `B4-2` 在填写 `../../etc/passwd` 后被前端客户端预校验直接拦截（`posts=0`），未在浏览器端实测服务端 422 返回后的保留输入。」*
   - **回应**：前端预校验拦截越界路径是更早的防线，且 `B4-3`/`B4-4` 已验证错误提示下保留全部输入且无路径泄露；服务端 422 与 409 冲突已由 `m9c_http_verify.py` 的 `W4-1..5`、`W7-2`、`W7-5` 真实本地 HTTP 全量覆盖。确信度：**高**。
3. **遗留项与交接（本轮仅作预检，终验另开任务）**：
   - 本轮 `m9c1` 覆盖 `M9-A1` + `M9-B1`（`/tmp/pigsy-m9-dist`），仅作脚本与样本预检交接，**不作为 A2/B2 终验结论**；A2、B2 正在修复中，终验将另开任务执行。
   - **终验接续要点**：
     1. 切换构建目录至 `/tmp/pigsy-m9-b2-dist`（`DIST_SRC=/tmp/pigsy-m9-b2-dist`），并同步更新 `m9c_http_verify.py`、`m9c_browser_settings.mjs` 中的 `EXPECT_DIST` 与 A2 最新 `api/openapi.json` 钉值。
     2. 补充/核对终验重点断言：**编辑锁定来源平台与文件地址**（不可在编辑态篡改来源身份）、**409 并发冲突显式确认丢弃重载**（保留输入 vs 确认丢弃并重载）、以及 **>20 条来源分页与失效页处理**。
     3. 确认 8866/8867/8868 端口空闲、共享 `frontend/dist` 与运营库零改动、不提交不推送。

---

## M9-A2（退回修复：来源身份不可变、旧 `WorkbenchStore.update_source` 同秒变更 409 与旧库兼容、空/部分 `config` 保隐藏键与字段权限、URL 片段/敏感键值/绝对路径读写脱敏拒写与错误日志联查）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（保持现契约不变：`api/openapi.json` sha256 维持 `d1f8ed87…` 零字节变动；`test_settings` 12/12 + `test_openapi` 8/8 共 20 项通过；全量 11 个 API 测试模块 **282/282** 全部通过，0 失败 0 跳过 0 受阻）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（`git diff --cached --quiet` 退出 0，未暂存、未提交、未推送）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动后端及测试 3 个文件（`api/settings.py`、`api/app.py`、`api/tests/test_settings.py`）与本交付单追加段；未动 `pigsy_scout/`、`frontend/`、`data/`、共享 `frontend/dist`、运营库与既有服务；全量测试均在隔离临时目录与独立回环端口离线执行，收尾核对无 `pigsy-m9` 进程残留。

**开工前定的完成标准对照（机械判定）**

| # | 标准（机械判定） | 结果 |
|---|---|---|
| ① | `uv run --frozen --project api python -W ignore::DeprecationWarning -m api.export_openapi --check` 退出 0 且保持现契约 | **已验证达成**：退出 0，`api/openapi.json` sha256 保持 `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`（574,306 字节）零变化 |
| ② | `api/tests/test_settings.py`（覆盖 4 项逐项回归及错误日志联查）与 `api/tests/test_openapi.py` 全部通过（exit 0） | **已验证达成**：`Ran 20 tests in 7.120s — OK`（`test_settings` 12/12 + `test_openapi` 8/8） |
| ③ | `api/tests` 全量 11 个模块回归通过（exit 0） | **已验证达成**：`Ran 282 tests in 145.144s — OK`（0 失败 0 跳过 0 受阻） |
| ④ | 共享 `frontend/dist` 未变、未动既有服务/运营库/前端文件、未暂存未推送并追加同单 | **已验证达成**：`staged=0`、`frontend/dist` 5 文件 sha256 与基线逐项一致、无 `pigsy-m9` 残留进程、本段已追加 |

### 实际改动（仅 `api/` 下 3 文件，保持现契约，未提交）

1. **`api/settings.py`（4 项退回修复）**：
   - **退回项 1 · 禁止编辑换平台/文件/来源身份沿用授权与字段权限**：
     - `edit_source` 在完成既有脱敏占位与安全路径校验后，校验显式提交的 `endpoint_or_path` 必须与库内当前值严格一致，变更文件或端点返回 `422 source_identity_immutable`，明确提示禁止通过编辑更换来源文件/地址沿用既有授权与字段权限、来源身份变化请新建数据源并重新登记；省略或回传原值保持兼容。
     - `_validate_config_for_connector` 编辑分支校验 `creator_discovery` / `youtube_public_api` 的 `config.platform` 及 `stackexchange-forum` 的身份配置键（`mode`、`site`、`url`、`replay_dir`）均不可变更，违者原子回滚并返回 `422 source_identity_immutable` 引导新建；同身份编辑元数据、授权与 `field_permissions` 正常放行。
   - **退回项 2 · 旧 `WorkbenchStore.update_source` 同秒变更禁采让过期 M9 保存 409，兼顾旧库，不影响运行结果写入**：
     - 在 `SettingsCenter.__init__` 的 `BEGIN IMMEDIATE` 事务内对 `sources` 安装 SQLite 触发器 `trg_admin_source_meta_bump`（`AFTER UPDATE OF name, connector, ..., config_json, status, updated_at ON sources WHEN (<任一配置列变化>)`），用全 SQLite 3.x 兼容的 `INSERT OR IGNORE` + `UPDATE` 自动递增 `admin_source_meta.version`、保留既有 `auth_record_ref`、清空 `updated_by` 与 `source_digest`。即使旧入口在**同一秒**（`updated_at` 字符串完全相同）将来源改为 `forbidden`，`version` 立即递增，过期 M9 保存必返回 `409 version_conflict`。
     - 显式排除 `last_run_at` 与 `last_result_summary`，采集运行结果写入（成功或阻断）完全不触发该触发器、不改变 `version`、不影响写入也不误触发 409。
     - 兼顾旧库：对无 `admin_source_meta` 表的原生 `WorkbenchStore` 旧库与 M9-A1 旧 5 列 `admin_source_meta` 表自动 `ALTER TABLE` 补 `source_digest` 并装触发器；同时用 `_source_config_digest`（排除运行结果列）与 `_effective_version` 做重启离线篡改兜底（只读路径仍在 `?mode=ro` 零写入）。
   - **退回项 3 · 空或部分 `config` 不丢旧隐藏键或字段权限**：
     - `_validate_config_for_connector` 在编辑模式（`existing_config is not None`）下始终以既有 `config_json` 深拷贝为底增量合并：`provided` 为空（如 `config: {}`）直接原样返回 `base`；`find_tender`（`api` / `replay_file`）、`operator`（`operator_file`）、`youtube_public_api`、`creator_discovery` 与 `stackexchange-forum` 均保留全部旧隐藏键；`creator_discovery` 传入空 `config: {}`、部分 `config`（不含 `field_permissions`）、空 `field_permissions: {}` 或部分 `field_permissions` 时，均完整保留既有授权项及旧扩展权限键。
   - **退回项 4 · URL 片段 `#access_token=abc123`、敏感键值与绝对路径读写脱敏拒写**：
     - 扩展 `_SENSITIVE_QUERY_KEYS`、`_SECRET_VALUE_RE`（含短 `Bearer`/`Basic`）、新增 `_SENSITIVE_KV_RE` / `_FRAG_OR_QUERY_SHORT_KV_RE` 及 `_redact_fragment` / `_fragment_has_sensitive`，覆盖标准片段（`#access_token=abc123`）、多参数片段、SPA 路由片段（`#/cb?access_token=...`）、独立片段与自由文本敏感键值（`api_key=...`、`password:...`、`client_secret=...` 等）。
     - 新增 `_KNOWN_ROOT_ABS_PATH_RE` 与 `_GENERIC_POSIX_ABS_PATH_RE`（兼容中文斜杠/日期/合法 HTTPS URL 不误伤），覆及 Unix 常见与任意多段绝对路径、`~/...`、Windows 盘符/UNC 路径与工作区/临时目录根；读路径 `sanitize_text`、`source_config_view`（含脏 `config.platform` 与未注册 `connector_label`）全部脱敏，写路径 `_reject_unsafe_text` 对全部文本与配置字段统一 422 拒写且不回显原值。
2. **`api/app.py`（错误响应脱敏兜底）**：
   - 在 `admin_error_handler`、`validation_handler`、`http_error_handler` 中统一经 `stg.sanitize_text(..., roots=_error_roots())` 兜底脱敏，防止任何 422/404/405/409 错误文案泄露 URL 片段、敏感键值或本机绝对路径。
3. **`api/tests/test_settings.py`（新增 `SettingsM9A2RegressionTest` 4 项逐项回归）**：
   - `test_1_edit_forbids_changing_platform_file_or_source_identity`：覆盖 `creator_discovery` 换平台/换文件/等价路径、`find_tender`/`operator` 换文件、`youtube_public_api` 换平台、`stackexchange-forum` 换端点/站点/URL/模式/回放目录均 422 `source_identity_immutable` 且原子无写入，并验证同身份编辑与运行参数更新正常通过。
   - `test_2_legacy_update_source_same_second_conflict_legacy_db_and_run_result_safety`：冻结 `wb_mod.utc_now` 复现旧 `WorkbenchStore.update_source` 同秒禁采 -> 过期 M9 保存 409 且维持禁采；验证离线采集运行写入 `last_run_at`/`last_result_summary` 不递增 `version` 且不误 409；覆盖原生旧库、M9-A1 旧 5 列 `admin_source_meta` 表升级、以及停服无触发器篡改后重启检测。
   - `test_3_empty_or_partial_config_preserves_hidden_keys_and_field_permissions`：覆盖 4 类内置连接器在 `config: {}`、部分 `config`、`field_permissions: {}`、部分 `field_permissions` 下均完整保留库内旧隐藏键（含遗留凭据键且响应不泄露）与既有字段权限/扩展权限键。
   - `test_4_url_fragment_sensitive_kv_abs_paths_read_write_and_error_logs`：覆盖 `#access_token=abc123`（标准 URL、SPA 片段、独立片段）、敏感键值与多类绝对路径的读脱敏（`/sources`、`/sources/{id}`、`/settings` + `masked_fields`）、新建/编辑拒写与 Pydantic 422 校验错误，并通过 `_captured_logs` 联查 `root`/`uvicorn`/`uvicorn.error`/`uvicorn.access` 全部日志，确认零敏感值/路径泄露且无 `Exception in ASGI application`。

### 契约与交接说明（供 B 组、C 组终验与 Codex 终审）

- **现契约零变动**：`api/openapi.json` sha256 维持 `d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`（574,306 字节），路径、操作、请求/响应 schema 与 `frontend/src/api/schema.d.ts` 完全一致；M9-B2 独立构建 `/tmp/pigsy-m9-b2-dist` 无需重跑 `gen:api`。
- **新增 422 业务错误码（沿用既有 `ErrorBody` 信封）**：`source_identity_immutable`（编辑试图更改 `endpoint_or_path`、`config.platform` 或论坛身份键时返回，消息明确提示禁止沿用授权与字段权限、请新建数据源）；M9-B2 前端已锁定编辑态身份字段且对 422 错误展示服务端 `message` 并保留输入，直调 API 与页面边界现已双端闭合。
- **C 组终验衔接提示**：
  1. 以当前工作区 `api/`（清单 `823727aa…`）+ M9-B2 `/tmp/pigsy-m9-b2-dist`（`90ff8ca6…`）执行隔离终验；`api/openapi.json` 钉值无需修改（仍为 `d1f8ed87…`）。
  2. 终验可直接补充 HTTP 断言覆盖：直调 `POST /api/v1/admin/sources/{id}` 换文件/换平台 -> `422 source_identity_immutable`；同秒 `WorkbenchStore.update_source` 改禁采 -> 过期编辑 `409 version_conflict`；空/部分 `config` 不丢旧隐藏键/字段权限；`#access_token=abc123` 与敏感键值/绝对路径读写脱敏拒写且服务日志干净。

### 验证命令与结果（全部隔离离线合成与录制回放样本，无真实运营库与外联）

| 命令 | 退出码 | 结果 | 数据来源 |
|---|---:|---|---|
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m api.export_openapi --check` | 0 | `一致：api/openapi.json sha256 d1f8ed87…（574306 字节）` | 静态契约导出 |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest -v api.tests.test_settings api.tests.test_openapi` | 0 | `Ran 20 tests in 7.120s — OK`（`test_settings` 12/12 + `test_openapi` 8/8） | 隔离回放 + 合成样本（含日志捕获） |
| `uv run --frozen --project api python -W ignore::DeprecationWarning -m unittest api.tests.test_admin api.tests.test_analytics api.tests.test_app api.tests.test_demo api.tests.test_m8_frozen api.tests.test_openapi api.tests.test_opportunities api.tests.test_projects api.tests.test_real api.tests.test_settings api.tests.test_suppliers` | 0 | `Ran 282 tests in 145.144s — OK`（全部 11 模块通过，0 失败 0 跳过 0 受阻） | 离线回放 + 合成冻结 + 模拟 |
| `git diff --cached --quiet && (pgrep -fl pigsy-m9 \|\| echo no_pigsy_m9_proc) && find frontend/dist -type f \| sort \| xargs shasum -a 256` | 0 | `staged=0`、`no_pigsy_m9_proc`、共享 `frontend/dist` 5 文件 sha256 与基线逐项一致 | 工作区隔离核验 |

### 修订与文件指纹（SHA-256，基线 `main 2db1158`）

- 后端清单（`find api -maxdepth 3 -type f \( -name '*.py' -o -name 'openapi.json' \) -not -path 'api/.venv/*' | sort | xargs shasum -a 256 | shasum -a 256`）：`823727aae459603c5bf6cefe4677f50b680ec87c0e41e400a5e7e5492a4a345d`
  - `api/settings.py`：`0c15b061877ba2077702a03fab089f9a9eee56987c6c80a411313b0f6950c420`
  - `api/app.py`：`0221f7887aa05e226489c1735a221083c7a2aa6c8b52cb9643a2154231c96c4c`
  - `api/openapi.json`（未变动）：`d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab`
  - `api/tests/test_settings.py`：`b22ae81ad519104b33f45883381350478d63358f14f46e153bfbb6a246c7c095`
  - `api/admin.py`（沿用 A1）：`534ffc073123e273358d11caf5ccdb585e6adda07d9afd53f76a285923b03754`
  - `api/tests/test_openapi.py`（沿用 A1）：`66f18e8cdfd341c53b8491b5553fa8c8b1deccb0fdd37cbf562c33d55b71a7d0`
  - `api/tests/test_admin.py`（沿用 A1）：`b1b475d600365845e7112edafc44d2da1b263ddd03a479b68abe58be3e1bd545`
- 共享 `frontend/dist` 保护（未改动）：`index.html` `70d16fe7…`、`assets/index-BfL1tfqH.js` `7a3c0c66…`、`assets/index-3o6CLLSO.css` `14c9b62a…`。

### 初见审查（多疑资深工程师反驳与回应）、确信度与遗留项

1. *反驳：「你在 `sources` 上挂了 SQLite `AFTER UPDATE` 触发器 `trg_admin_source_meta_bump` 写伴随表 `admin_source_meta`；如果外部工具把 `admin_source_meta` 表删了或仅对 `sources` 做结构重建，旧 `WorkbenchStore.update_source` 会不会因为触发器报错？」*
   - **回应**：正常使用中 `admin_source_meta` 与触发器在 `SettingsCenter.__init__` 同一 `BEGIN IMMEDIATE` 事务内成对创建并随库持久共存；`WorkbenchStore` 自身不会删表或重建 `sources`（仅 `CREATE TABLE IF NOT EXISTS` 与 `UPDATE`），且如果表被意外删除，触发器亦随 `DROP TABLE sources` 自动清除。实测原生旧库与 M9-A1 旧表迁移、同秒 `update_source` 及离线采集写 `last_run_at`/`last_result_summary` 均无报错。确信度：**高**。
2. *反驳：「`test_1` 里你们把 `endpoint_or_path` 按字面字符串比较来禁止更换文件；如果旧库里有一条来源原本登记的是被脱敏的本机绝对路径（如 `/tmp/.../a.json`），运营想在线把它改成允许目录内的新相对路径，现在会被 `source_identity_immutable` 拒绝，只能新建数据源。」*
   - **回应**：符合退回项 1 的安全要求——旧绝对路径指向的外部文件与工作区内新文件身份不同，禁止通过编辑改绑文件以沿用既有授权与字段权限，确实应当新建数据源并重新登记授权；如需仅调整旧来源的限频/授权策略，省略 `endpoint_or_path` 即可正常保存。确信度：**高**。
3. *反驳：「`_SENSITIVE_KV_RE` 与 `_redact_fragment` 针对明文 `#access_token=abc123`、敏感键值与绝对路径做了双端拦截和脱敏，但如果有人提交经双重 URL 编码（如 `%2523access_token%253D...`）或 Base64 编码的混淆令牌，正则不会命中。」*
   - **回应**：成立。正则防护面向明文/标准 URL 片段、查询参数、常见敏感键值对及本机绝对路径，避免对正常自由文本造成误杀；对于故意编码混淆的任意字符串无法靠无语义正则穷举拦截。确信度：**高**（针对本轮需求边界与已测样本）。
4. **遗留项**：待 C 组基于 A2（`823727aa…`）+ B2（`/tmp/pigsy-m9-b2-dist` `90ff8ca6…`）执行隔离终验并交 Codex 终审；未做任何提交或推送。

---

## M9-C2（终验接续：适配 B2 构建与 A2 终版、增强浏览器 409 显式确认重载 / >20 分页 / M4·M8 回归、同版独立 HTTP 与浏览器终验）· ZCode GLM-5.4，2026-12-08

**状态**：**已完成并已验证**（终验轮 `TAG=m9c2 sh frontend/verification/m9/m9c_final_run.sh` exit 0：**151 通过 / 0 失败 / 0 跳过 / 0 受阻** = HTTP 92/92 + 浏览器 59/59；自建 3 个隔离实例 8866/8867/8868 已全部关闭）。本轮未发现产品缺陷；预检与终验之间只修正过 1 处本组断言脚本缺陷（见初见审查 1）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `2db1158`（`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`（`account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅改动 `frontend/verification/m9/` 下 5 个脚本、新增证据与本单追加段；未动 `api/`、`frontend/src/`、`pigsy_scout/`、`data/`、共享 `frontend/dist`、运营库与既有服务（隔离前后现有监听集合逐行一致）。实例与造数进程均挂外联绊线（`*_PROXY=http://127.0.0.1:9`，`NO_PROXY=127.0.0.1,localhost`），全程非回环 TCP=`none`。**与首轮不同**：本轮浏览器端在隔离库上有真实写入，且只作用于 M9-C 专用样本（`m9-edit-409` 的并发编辑与基于新基线保存、`M9 采购定时探测` 的暂停/恢复并复原）。

**开工前定的完成标准对照（机械判定）**

| # | 标准 | 结果 |
|---|---|---|
| ① | 仅改 `frontend/verification/m9/` 与追加本单；`git diff --cached --quiet` 退出 0；共享 `frontend/dist` 5 文件 sha256 与基线一致 | **已验证达成**：`staged=0 ahead=0`；共享 dist `70d16fe7…`/`7a3c0c66…`/`14c9b62a…` 隔离前后一致 |
| ② | 脚本适配 B2 `/tmp/pigsy-m9-b2-dist` 与 A2 终版，覆盖 >20 分页/失效页、编辑锁定、真实浏览器 409 显式确认重载与 M4/M8 回归；`node --check`、`py_compile`、`sh -n` 均 exit 0 | **已验证达成**（三项语法检查均返回 0） |
| ③ | A2 落单后在最终同版执行 `TAG=m9c2 …m9c_final_run.sh`，核对指纹并关闭实例 | **已验证达成**：exit 0；8866/8867/8868/9 端口 0 监听、无 `pigsy-m9` 进程 |

### 实际改动（仅 `frontend/verification/m9/`，未提交）

| 文件 | 改动 |
|---|---|
| `m9c_instance.sh` | 默认构建目录切至 `/tmp/pigsy-m9-b2-dist`、默认 `TAG=m9c2`；快照指纹新增与 A/B 记录**同命令**的同版对照行（后端 A 组口径清单、前端 B 组口径清单 `git ls-files -m -o`） |
| `m9c_seed_settings.py` | 新增 3 类隔离样本：`m9-edit-409`（浏览器并发冲突专用，不关联 Scout）、`m9-dirty-redact`（经 `WorkbenchStore` 写入含 URL 片段令牌与假绝对路径的旧库脏记录）、10 条 `pg-iso-NN` 分页样本 → 初始来源 26 个（>20） |
| `m9c_http_verify.py` | 钉值切至 B2 构建并新增 A2 后端钉值；HTTP 断言 76 → **92**（新增见下表） |
| `m9c_browser_settings.mjs` | 钉值切至 B2；浏览器断言 25 → **59**（新增见下表）；结束时 `task.finish()` 关闭浏览器任务空间 |
| `m9c_final_run.sh` | 默认 `TAG=m9c2`；TAG 替换不再写死 `m9c1` |

### 终验重点与实测（全部为隔离离线合成与录制回放样本，零真实运营数据、零外联）

| 重点 | 断言 | 终验实测 |
|---|---|---|
| 同版绑定 | HTTP `S1-0`–`S1-5`、浏览器 `B0-1` | 快照后端 = A2 钉值；契约 `d1f8ed87…`；构建与三实例实服 `/app/`、JS/CSS 逐字节 = B2 钉值 |
| >20 分页（契约） | `L7-3`–`L7-5` | 初始 `total=26`：每页 20 → `20+6` 且互不重叠；每页 10 → `10+10+6`；`page=99` → HTTP 200、`total=26`、`items=[]` |
| >20 分页（浏览器） | `B7-1`–`B7-12` | `total=31`（HTTP 阶段合法新建 5 个后）两页 `20+11`；`source_page`/`source_page_size` 写入 URL；筛选变更回第 1 页；失效页提示「第 9 页没有数据源（共 2 页）」并可回末页/第 1 页/清除筛选；非法参数兜底第 1 页；抽屉与编辑往返保页；窄屏卡片数 = 全部来源数 |
| 编辑锁定来源身份（B2） | 浏览器 `B8-1`–`B8-3` | 连接器/接入方式/文件地址/来源平台均为只读锁定且无可编辑控件；「新建数据源」保留原分页条件；YouTube 平台与官方端点锁定 |
| 409 显式确认丢弃重载（B2） | 浏览器 `B8-4`–`B8-10` | 旧基线草稿提交 → 告警「HTTP 409…编辑基线版本 v1，服务端最新为版本 v2」；草稿保留、保存禁用、列出字段差异；未勾选时重载不可用且服务端未被覆盖；勾选并确认后载入 v2 为新基线、保存恢复；基于新基线保存为 v3（`updated_by=m9c-browser`，未混入已丢弃草稿名称） |
| A2 来源身份不可变（HTTP） | `W7-7`–`W7-9` | 换文件地址、换平台 → `422 source_identity_immutable` 且原值与版本未变；空/部分 `config` 编辑保留平台与字段权限 |
| A2 片段/敏感键值/路径（HTTP + 页面） | `W5-5`–`W5-7`、`L11-2`、`Z9-1`、`Z9-2`、浏览器 `B8-11` | 独立片段令牌、`password:` 键值均 `422 secret_not_allowed` 且不回显；旧库脏记录读取脱敏并登记 `masked_fields=['auth_note','description']`；全部响应与 8866 服务端日志无探针泄露、无未处理异常；抽屉页面显示 `#access_token=[已脱敏]` |
| M4 回归 | HTTP `M4-1`–`M4-3`、浏览器 `B10-1`–`B10-6` | 暂停/恢复同步「计划启用」；列表与详情一致；`PUT /schedule` 默认停用 → 恢复启用 → 暂停停用且不触发实际运行；设置页暂停/恢复后样本复原；异常码、调度深链与「打开 Scout」返回链正常 |
| M8 回归 | HTTP `M8-1`、`M8-2`、`Z1-2`、浏览器 `B11-1`–`B11-2` | 工作台分析与冻结指标结构正常；Scout 效能运行计数与 M4 运行接口独立真值逐 Scout 一致；分析页五区块渲染无只读/错误提示，列出全部 5 个样本 Scout |
| 零副作用 | HTTP `Z1-1`–`Z1-3`、`Z2-1`、浏览器 `B12-1`–`B12-3`、`B9-1`–`B9-3` | HTTP 阶段与浏览器写入前后运行清单均不变（9 次）；M8 分析与 M3 冻结指标仅时间戳字段不同；来源总数 `26→31` = 合法新建 5；全程 2085 条页面请求无回环以外目标、无控制台错误、页面文本无本机路径 |

### 验证命令与结果

| 轮次 / 命令 | 退出码 | 通过 | 失败 | 跳过 | 受阻 | 说明 |
|---|---:|---:|---:|---:|---:|---|
| 预检：`TAG=m9c2pre sh frontend/verification/m9/m9c_final_run.sh` | 1 | 145 | 1 | 0 | 0 | HTTP 90/90 + 浏览器 55/56；唯一失败 `B8-9` 为**本组断言脚本缺陷**（见审查 1）。**仅作脚本预检，不作终验结论** |
| 终验（第 1 次）：`TAG=m9c2 sh frontend/verification/m9/m9c_final_run.sh` | 0 | 148 | 0 | 0 | 0 | HTTP 92/92 + 浏览器 56/56；自查发现浏览器写入后的零副作用未复核，补 `B12` 后重跑 |
| 终验（最终，证据以此为准）：`TAG=m9c2 sh frontend/verification/m9/m9c_final_run.sh` | **0** | **151** | **0** | **0** | **0** | 快照 23:17:51，HTTP 92/92 + 浏览器 59/59；实例已关闭 |
| `node --check …m9c_browser_settings.mjs`；`python3 -m py_compile`（两个 .py）；`sh -n`（两个 .sh） | 0 | — | — | — | — | 语法检查 |

首轮 `m9c1-*`、准备段 `m9cprep-*` 与本轮预检 `m9c2pre-*` 均保留在证据目录并以此命名区分，**均不作为终验结论**。

### 同版与服务字节指纹（`m9c2`，基线 `main 2db1158`）

- 后端（A 组口径清单，与 M9-A2 记录一致）：`823727aae459603c5bf6cefe4677f50b680ec87c0e41e400a5e7e5492a4a345d`；`api/settings.py` `0c15b061…`、`api/app.py` `0221f788…`、`api/admin.py` `534ffc07…`、`api/openapi.json` `d1f8ed87…`（8866 实服 `/openapi.json` 解析后内容与快照契约一致）。
- C 组口径 `base-manifest`（快照内 `api` + `pigsy_scout` 全部 `.py`）：`f042df893d13ffe2ac5624ea40b807742b3f0007bec5933cf4188d8d27a185d9`。
- 前端源码（B 组口径清单，与 M9-B2 记录一致，21 文件）：`8f5d552bc99119fad058237528252ac094e5be256fc283563e478f0e989593c6`。
- 构建 `/tmp/pigsy-m9-b2-dist`（与 M9-B2 记录及三实例实服一致；源码时间 22:38:40 · 构建 22:39:11 · 构建不早于源码=是）：`index.html` `d170a75c…`、`assets/index-CBodjwyR.js` `90ff8ca6…`、`assets/index-DEW-1z-Z.css` `f9291fbb…`、`assets/boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`。
- 联验脚本：`m9c_instance.sh` `c0511ed3…`、`m9c_seed_settings.py` `d7c349c7…`、`m9c_http_verify.py` `ba5b4947…`、`m9c_browser_settings.mjs` `7a085e75…`、`m9c_final_run.sh` `368deac4…`；复用 `frontend/verification/m8/m8c_seed_frozen.py` `94c3dcb7…`（未改）。
- 证据：`m9c2-snapshot-fingerprints.txt`、`m9c2-base-manifest.txt`、`m9c2-front-src-manifest.txt`、`m9c2-instance-status.txt`、`m9c2-http-settings.txt`、`m9c2-browser-settings.txt`、`m9c2-isolation-before/after.txt`、`m9c2-seed-settings.{json,log}` 及截图 `shots/m9c2/*.png`（11 张）。

### 初见审查（反驳与回应）、确信度与遗留项

1. *反驳：「`B8-9` 在预检失败、终验通过，是不是为了通过改了断言？」*
   - **回应**：改的是本组脚本的错误假设，不是产品行为。原断言要求重载后确认框读数为 `false`；实际冲突解除后确认框随告警区块一并卸载，读数为 `null`（未渲染）。修正为「不得为已勾选」（`!== true`），其余条件（名称与说明 = 服务端最新、无告警、保存可用、基线 v2）原样保留；终验实测 `name=M9 浏览器并发冲突样本 desc=并发操作者已更新说明 v2 alerts= saveDisabled=false confirm=null`。同批另补了 `M4-3`、`M8-2`、`B12`，均为新增覆盖。确信度：**高**。
2. *反驳：「浏览器阶段新增了真实写入，零副作用是不是只核对了 HTTP 阶段？」*
   - **回应**：终验第 1 次确实只核对到 HTTP 阶段；已补 `B12`（浏览器阶段开始前与全部写入后各取一次探针：各 Scout 运行清单、M8 分析、M3 冻结指标、设置摘要的新鲜度/调度 tick/实际运行/异常码）并重跑，三项均无差异。确信度：**高**。
3. *反驳：「M4、M8 的专用 HTTP 套件有没有在 M9 构建上重跑？」*
   - **回应**：没有。`frontend/verification/m4`（绑定 8807）与 `m8`（绑定 8856–8860 及其专用造数）的脚本不在 C 组可改范围，无法指向本实例。本轮 M4/M8 回归为套件内断言：HTTP `M4-1/2/3`、`M8-1/2`、`Z1-2` 与浏览器 `B10-1..6`、`B11-1..2`。建议（未实现）：把两套专用脚本参数化 base URL 与工作目录后纳入同一实例回归。覆盖深度是否满足终审要求，确信度：**中**，请 Codex 裁定。
4. *反驳：「A2 退回项 2（旧入口同秒 `update_source` → 过期保存 409）C 组独立验证了吗？」*
   - **回应**：没有独立复现。该路径需进程内直接调用 `WorkbenchStore.update_source`，无 HTTP 可达入口；本轮仅覆盖 HTTP 可达的 `409 version_conflict`（`W7-2`、浏览器 `B8-4`）。该项依赖 M9-A2 的 `test_2`。确信度：**中**。
5. *反驳：「实服 `/openapi.json` 的 sha256 是 `e5d25360…`，与钉值 `d1f8ed87…` 不一致。」*
   - **回应**：FastAPI 按紧凑 JSON 序列化，字节必然不同；`S1-2` 按解析后的 JSON 内容比对，与快照契约完全一致（与首轮口径相同）。确信度：**高**。
6. **遗留项与交接**：待 Codex 终审（配置、权限边界、数据流、最终差异与同版证据）；未做任何提交、推送或覆盖共享 `frontend/dist`。临时目录 `/tmp/pigsy-m9c`（隔离快照与隔离库）保留供复核。本对话用量已接近约定交接阈值，后续如需追加验证请另开会话并从本段恢复。
