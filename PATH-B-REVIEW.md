# 路径 B 单条需求复核与归档

基线 `ed2a346`。Codex 拆分任务并验收。由 ZCode 中的 GLM-5.4 实现并执行验证。

| 顺序 | 入口与工作 | 验收 |
|---|---|---|
| P0 · 单条需求 | 从候选的视频或原帖建立需求，记录提出人、付款方、交付物、证据和判断理由。提供待核实队列、详情、转商机及归档。 | A1/A2/A3/A5。重复提交和同一输入重跑可追溯且不重复。同一博主的两项需求可分别处理；归档保留理由、退出跟进队列。转商机只计一次，确认取决于真实买家证据。沿用原来源授权及回放隔离。 |
| P1 · YouTube 评论取证 | 从命中视频手动读取公开评论、展开博主回复、继续分页，引用具体原帖到单条需求。 | A1/A2/A5。展示已读范围和日期，重复读取或引用能去重。零评论、关闭、未授权、限频和错误可区分，沿用快照期限。用真实视频只读核验，回放与合成证据单列。 |
| P1 · 收益与验证 | 合格需求带着原始证据进入已有收益模型和验证流程，记录付款方、交付内容和未知成本。 | A2/A4/A5。运营可选择补证、询价或 Demo，并从估算或任务回到需求。重复操作不重复建商机、任务或确认。 |

真实验收样例为 Worst Workshop 的台锯图纸案例。保留其已归档、停止商业跟进的决定。正向转商机及两项需求独立处理可用隔离合成样例。记录实际模型设置、改动、各检查结果、工作区修订指纹与证据位置；真实运营库与验收库分开。

---

## GLM 交付记录 · P0 单条需求复核、收益与验证、共享文件集成（2026-12-03）

**会话设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，模型 GLM-5.4，思考强度 low。基线 `ed2a346`。工作区修订指纹见 `data/path-b-review/sha256-final.txt`（含 `pathb_comments*.py`，该两文件由评论取证 worker 维护）。未提交、未推送；`WEB-PLAN.md` 原有 34 行改动未触碰。

**状态**：P0 与「收益与验证」实现并验证；P1 评论模块本体由另一 worker 实现，本会话只做共享文件接线并在评论模块落盘后实测了入口。待 Codex 复核。

### 实现

| 文件 | 改动 |
|---|---|
| `pigsy_scout/pathb_demand.py`（新） | 需求表 `pathb_demands`（版本号、去重键含数据性质）；建需求 / 编辑 / 待核实 / 归档 / 恢复；收益估算复用 `creator_product`；转入验证为单一 SQLite 事务；到期真实清理接口文本。 |
| `pigsy_scout/pathb_demand_ui.py`（新） | `/demands` 队列、`/demands/new`、详情页及 `edit/note/archive/reopen/assess/forward`；每个写操作带页面版本号，缺令牌或版本过期一律拒绝。 |
| `pigsy_scout/webfollow.py` | 首页指标把「已转入验证」的需求计为商机（每条一次；待核实与归档不计）；`open_validation_task_in_tx` 在调用方事务内建任务与商机关联；任务详情页回链原需求。 |
| `pigsy_scout/validation.py` | `open_task` 可加入调用方已开启的事务（既有调用方行为不变）。 |
| `pigsy_scout/webassess.py` | 模型守卫：仅当来源为 YouTube 公开查询**且**候选已带完整博主结构时放行博主定制模型；原始条目仍被拒。 |
| `pigsy_scout/webassess_ui.py` | 估算详情页回链原需求。 |
| `pigsy_scout/workbench.py` | 到期清理联动钩子 `youtube_purge_hooks`（启动清理与定时循环后调用）。 |
| `pigsy_scout/creator_discovery_ui.py` | 修复：YouTube 候选详情页原先 500（`checks[].status` 与 `.state` 键不一致）。 |
| `pigsy_scout/youtube_discovery_ui.py`、`webviews.py` | 候选页每个命中视频的「建立单条需求」「评论取证」入口；导航页签；注册 `pathb_demand_ui` 与 `pathb_comments_ui`。 |
| `tests/test_pathb_demand.py`（新） | 19 项：去重与同博主独立、归档不进跟进与 KPI、采集许可≠商业许可、真实筛选结论、编辑与版本令牌、并发归档/编辑 vs 转入、同一提交重试、建任务后崩溃回滚、编辑使旧估算失效、到期清理、首页计数、正常 HTTP 入口、回链、清理钩子。 |

按审查意见处理：采集用途取数据源现行授权，商业评估用途须运营逐条登记并填出处，两者都允许才过门禁；估算与转入都按当前配置复核授权与快照到期；最终筛选取运行记录真实结果；到期时真实清空频道名 / 标题 / 查询条件，候选只用标识；编辑后旧估算失效，须重新估算才能转入。

### 隔离实例（可供使用）

| 实例 | 地址 | 数据 | 启动 |
|---|---|---|---|
| 真实快照副本 | [单条需求队列](http://127.0.0.1:8940/demands) | `data/path-b-review/live-copy/workbench.sqlite`（原库一致性备份；运行记录里的 `pool_db_path` 已改指副本目录） | `python3 -m pigsy_scout web --port 8940 --workbench-db data/path-b-review/live-copy/workbench.sqlite --youtube-api-key-file /Volumes/ExternalSD/miyue/ytube_data_api` |
| 模拟案例库 | [单条需求队列](http://127.0.0.1:8941/demands) | `data/path-b-review/sim-copy/workbench.sqlite`（仅测试夹具的合成 YouTube 响应，无真实博主；未配置密钥） | `python3 -m pigsy_scout web --port 8941 --workbench-db data/path-b-review/sim-copy/workbench.sqlite` |

重建副本：`python3 data/path-b-review/build-copies.py`；重跑演示：`python3 data/path-b-review/http-demo.py real 8940`、`… sim 8941`；取证：`PYTHONPATH=. python3 data/path-b-review/collect-evidence.py`。

### 演示 URL

真实（operational，只归档，未触发任何商业动作；评论未抓取）：
- [需求详情 · 台锯系统图纸 Instructions.pdf 的受众需求](http://127.0.0.1:8940/demands/dem-ed419941027d) — 已归档
- [来源候选详情](http://127.0.0.1:8940/runs/run-0e929c44bb/items/youtube%3AUCSlJFsUnWv9BqSguz1gSfiQ) · [该需求的评论取证页](http://127.0.0.1:8940/youtube/comments?run_id=run-0e929c44bb&item_key=youtube%3AUCSlJFsUnWv9BqSguz1gSfiQ&video_id=_S6V6FW_hEw&demand_id=dem-ed419941027d)
- [首页指标 operational](http://127.0.0.1:8940/overview?mode=operational) · [simulated](http://127.0.0.1:8940/overview?mode=simulated)

模拟（simulated，合成数据）：
- [需求详情 · 【模拟】台锯治具套装首批 300 套](http://127.0.0.1:8941/demands/dem-ce7d15070981) — 已转入验证
- [收益估算详情](http://127.0.0.1:8941/assessments/asm_c513827070b2) · [验证任务 #1](http://127.0.0.1:8941/validation/tasks/1) · [首页指标 simulated](http://127.0.0.1:8941/overview?mode=simulated)

### 验证结果

| 检查 | 结果 | 证据 |
|---|---|---|
| `python3 -W error::ResourceWarning -m unittest tests.test_pathb_demand` | 通过，19/19（另连续 6 次稳定） | 会话输出 |
| 受影响模块回归 `tests.test_validation test_webfollow test_webfollow_w5 test_webfollow_normal_entry test_metrics test_deadline_rule test_web_integration test_youtube_discovery test_creator_discovery_workbench test_webassess test_pathb_demand` | 220 项，1 失败（基线既有，见下） | `data/path-b-review/targeted-regress-2.log` |
| 全套 `python3 -W error::ResourceWarning -m unittest discover -s tests`（最终修订） | 见下方「全套测试」 | `data/path-b-review/full-regress.log` `.exit` `.start` `.end` |
| 改动前基线全套 | 729 项，1 失败：`test_webfollow.W4ValidationAndMetricsTests.test_w4_review_point_in_time_validation_prevents_future_advance_leak`（`0 != 1`，与本任务无关，未修改） | `data/path-b-review/baseline-full.log` |
| 真实案例 HTTP 流程 10 步 | 状态码 `200,200,303,303,200,303,303,200,200,200`；空归档理由被拒；重复提交返回同一需求 | `evidence/10-00-http-log.json` |
| 模拟案例 HTTP 流程 13 步 | 状态码 `200,200,303,303,200,303,200,303,200,303,200,303,200`；未估算前无转入入口；转入重试返回原任务；转入后归档被拒 | `evidence/20-00-http-log.json` |
| 数据库层 | 真实副本：需求 1（archived），任务 / 关联 / 估算 / 交接均 0。模拟库：任务 1、关联 1、估算 1，需求 forwarded | `evidence/30-db-and-instances-after.json` |
| 首页指标（实例页面） | 真实副本 operational 与 simulated 发现商机均 0；模拟库 simulated 发现商机 1、有效商机 0，operational 0 | `evidence/10-overview-*.html`、`20-overview-*.html` |
| 回链与 P1 可达 | 候选页有需求与评论取证入口；需求详情有评论证据入口与已挂评论区块，评论取证页 200；估算详情、任务详情均回链原需求 | `evidence/40-link-checks.json` |
| 原库与既有实例 | 原库 sha256 `54bc47d84af28b4789639cf0c92811215d27f0c7bdc2f110c79491f545922326` 前后一致；8906 / 8893 / 8892 / 8897 四个实例 PID 与启动时间不变 | 同上 `30-…json` |

### 数据性质说明

- **真实**：`_S6V6FW_hEw`（Worst Workshop，快照 `ytsnap-f6f7c9112c`）。需求文字只写可核对内容：信号为快照内的视频本身（DIY 1 条）；「Instructions.pdf 为会员专享」来自本次任务说明，未逐帧核对；评论区未取证。
- **模拟**：全部落在合成频道上，标明模拟，`data_class = simulated`，与真实案例不同库。
- **跳过**：真实评论抓取与真实联验（属评论取证 worker）；真实来源的转入验证——当前 `youtube-public-api` 只登记了采集用途，未登记商业评估授权，按设计真实需求不能转入。

### 待 Codex 复核

1. `webassess.compatible_models` 对 YouTube 来源的放行条件（确信度：中）。
2. 商业评估授权目前由运营在估算表单逐条登记（下拉 + 出处文本），没有独立的授权记录表（确信度：中）。
3. 首页指标只把「已转入」的需求计入发现商机；同一候选下两条需求都转入会各计 1（口径为「一项需求」，确信度：中）。
4. 候选详情页 500 的修复改变了 `creator_discovery_ui.render_item_block` 的生效范围（仅导出发现路径）。

### 建议（未实现）

- `test_w4_review_point_in_time_validation_prevents_future_advance_leak` 在改动前即失败，疑似随日期变化，建议单独排查。
- 被清理的需求仍计入首页历史商机（决策是运营记录，非接口文本）；如需到期后剔除请明确。

---

## GLM 交付记录 · 最终集成回归接手（2026-12-03）

**会话设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，模型 GLM-5.4，思考强度 low。未提交、未推送、未重置任何实例数据。

**完成标准**：`data/path-b-review/full-regress.log` 中的 17 E + 2 F 清零；基线日期失败在不动断言的前提下修复；全量 `unittest discover` 无主任务相关失败。

### 修复

| 文件 | 改动 | 根因 |
|---|---|---|
| `pigsy_scout/pathb_demand_ui.py` `_mount` | 无工作台时不建服务、不注册路由 | `WEB_EXTENSIONS` 对每个 `App` 都执行；`test_web` 夹具与 `--read-only` 启动为 `workbench=None`，在 `wb.db_path` 崩溃。17 个 E 与 `test_busy_port_is_reported_not_crashed`（`1 != 2`）同为此因 |
| `tests/test_webfollow.py` W4 时点用例 | 开头调用同类已有的 `_fix_clock()`，断言未动 | 运行记录 `finished_at`/`created_at` 取真实 `utc_now`；UTC 过 10:00 后落在写死的 `as_of=2026-12-03T10:00:00Z` 之后，`discovered` 为 0。与产品逻辑无关 |
| `pigsy_scout/pathb_demand.py`、`pathb_demand_ui.py` | 见下「展示与回放边界」 | 审查指出的漏口：`--replay` 指到含真实记录的库时，队列 / 详情仍展示缓存原文，写操作可达 |

### 展示与回放边界

- **回放（`--replay`）**：operational 记录在队列（含计数）与详情整体隐藏；edit / note / archive / reopen / assess / forward 经 `_get_checked` 一律拒绝。simulated 记录保留用于演示。
- **接口原文**（`creator_handle`、`video_title`、来源里的查询条件）：回放、来源授权撤回（`summary.auth_blocked`）、快照到期或已清理、来源运行不存在时，读取时屏蔽并显示原因。不写库，授权恢复后重新可见。
- **保留**：需求名称、付款方、交付物、需求描述、笔记、决定日志、各类标识。
- `_number` 拒绝 NaN / Infinity（含 `1e999`）。

### 验证结果

| 检查 | 结果 | 证据 |
|---|---|---|
| `python3 -W error::ResourceWarning -m unittest tests.test_pathb_demand` | 通过，22/22（原 19 + 新增 3：回放隐藏与六种写操作拒绝、授权撤回屏蔽且不删库、非有限数拒绝） | `data/path-b-review/takeover-boundary.log`，exit 0 |
| `… tests.test_web tests.test_web_integration tests.test_webfollow` | 通过（原 17 E + 2 F 清零） | `data/path-b-review/takeover-targeted.log`（与 `test_pathb_comments` 合跑，共 90 项，仅评论 5 项出错） |
| W4 时点用例 | 通过，exit 0 | `data/path-b-review/takeover-w4.log` |
| 全套 `python3 -W error::ResourceWarning -m unittest discover -s tests` | **756 项，errors=5，exit 1**；5 项全部在 `test_pathb_comments`（评论 worker 独占文件，仍在修改中）。主任务与其余模块无失败 | `data/path-b-review/takeover-full.log` `.exit` `.start` `.end`；运行区间 2026-12-03T15:50:19Z – 15:55:57Z |
| 指纹 | `data/path-b-review/sha256-takeover.txt`（2026-12-03T15:50:48Z，含 `pathb_comments*.py`、共享文件与测试） | `pathb_comments.py` 与 `test_pathb_comments.py` 在全量运行期间已被评论 worker 再次修改；评论代码定稿后需重算 |
| 演示实例可达 | 8940 / 8941 的 `/demands`、`/overview`、`/scouts` 均 HTTP 200；PID 62383 / 62387，均 23:37:00 启动 | `curl` 会话输出 |
| 演示库数据 | `live-copy`：`dem-ed419941027d` archived / operational，无任务；`sim-copy`：`dem-ce7d15070981` forwarded / simulated，任务 1。只读查询，未重置 | 同上 |

**受阻 / 跳过**
- 评论模块 5 项错误未处理（不属本人文件）。最新报错：`App.__init__() got an unexpected keyword argument 'youtube_api_key_file'`、`'NoneType' object is not subscriptable`、`找不到 Scout 版本：v1`。第一条涉及共享文件 `web.py` 的 `App` 签名，待与评论 worker 确认契约。
- 8940 / 8941 仍运行 23:37 启动的进程，不含本轮修复；8940 由评论 worker 现场绑定，未重启。
- 真实案例仅归档，未触发任何商业动作；真实评论抓取属评论 worker。

### 待 Codex 复核

1. 回放下 simulated 记录允许改写（与 `product_quantities` 回放只写演示数据的惯例一致），接口原文仍不展示（确信度：中）。
2. 授权撤回后 archive / note / edit 仍允许：只写本地运营信息，估算与转入已有各自授权检查（确信度：中）。
3. `for_display` 每行读取一次运行记录做授权复核，与 `purge_expired` 同为逐行；队列变大后可合并（建议，未实现）。

### Codex 复核 · 真实评论引用

在 8940 的隔离库中，评论收集记录显示本次顶层分页读到末页，共 2 页、169 条顶层评论，另保存了 179 条回复。这些数字是此次读取的覆盖范围。2026-10-11 询问能否购买图纸的评论已从 Web 入口引用到归档需求，评论 ID 为 `UgyV8kDRoXjyZADe3Sd4AaABAg`。需求详情可查看引文和原帖。同一条询问涉及博主的会员图纸，未出现对 Pigsy Scout 的采购或委托。该需求继续归档。[归档详情](http://127.0.0.1:8940/demands/dem-ed419941027d) · [评论原帖](https://www.youtube.com/watch?v=_S6V6FW_hEw&lc=UgyV8kDRoXjyZADe3Sd4AaABAg)

评论专项由 ZCode GLM-5.4 低思考强度执行。5 项合成测试通过，覆盖重复翻页、跨视频引用、撤回授权、回放、到期、禁评、配额及错误响应。Codex 对照了隔离库中需求与引文的关联，以及实施文件和专项收据的 SHA-256。[专项测试日志](data/path-b-review/comments-final.log)

---

## GLM 交付记录 · 最终全套与实例重启（2026-12-04，覆盖上一节的「受阻 / 跳过」）

**会话设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，模型 GLM-5.4，思考强度 low。未提交、未推送；8892 / 8893 / 8897 / 8906 四个原用户实例的 PID 与启动时间未变。

**完成标准**：评论专项在 `-W error::ResourceWarning` 下 exit 0 且无该告警；全套 `unittest discover` exit 0；指纹与全套属于同一修订；8940 / 8941 加载该修订后两个详情 200、真实引用与模拟任务仍在。

### 改动

| 文件 | 改动 |
|---|---|
| `tests/test_pathb_comments.py` | 经授权仅修连接生命周期（第 98 行）：`contextlib.closing(...)` 负责关闭，同一连接的事务上下文负责提交（先提交后关闭）。夹具主体未动。评论 worker 定稿的 `pathb_comments.py`、`pathb_comments_ui.py` 与其收据（`/private/tmp/pigsy-pathb-comments-acceptance.md`）哈希一致，未改 |

### 最终验证结果（均为通过）

| 检查 | 结果 | 证据 |
|---|---|---|
| `python3 -W error::ResourceWarning -m unittest tests.test_pathb_comments` | `Ran 5 tests … OK`，exit 0，日志无 ResourceWarning | `data/path-b-review/comments-final.log` |
| 全套 `python3 -W error::ResourceWarning -m unittest discover -s tests` | **`Ran 756 tests in 352.501s — OK`，exit 0**。无 ERROR / FAIL，日志无告警行 | `data/path-b-review/full-regress.log` `.exit` `.start` `.end`；运行区间 2026-12-03T16:05:04Z – 16:10:57Z |
| 修订指纹 | `data/path-b-review/sha256-final.txt`（16:05:04Z，基线 `ed2a346`，17 个文件：两个评论模块及其测试、需求模块及其测试、共享文件、`test_webfollow.py`）。全套结束后 `shasum -c` 全部一致 | 同上 |
| 评论 worker 收据哈希 | `pathb_comments.py` `5f34011f…`、`pathb_comments_ui.py` `e61fb362…` 与收据一致；`test_pathb_comments.py` 因本次生命周期修复为 `3143948f…` | 收据 + `sha256-final.txt` |
| 8940 / 8941 重启 | 按原命令行重启加载同一修订，新 PID 74831 / 74832 | `data/path-b-review/ports-before-restart.txt`、`ports-after-restart.txt`、`instances-before-restart.txt` |
| 实例页面 | 8940 `/demands/dem-ed419941027d`、评论取证页，8941 `/demands/dem-ce7d15070981`、`/validation/tasks/1` 均 HTTP 200 | `restart-verify.txt`、`50-live-detail-final.html`、`51-sim-detail-final.html` |
| 真实引用 | `cit-3f28e1050248` → `dem-ed419941027d`（`UgyV8kDRoXjyZADe3Sd4AaABAg`）在库并在详情页展示；需求保持 archived，无估算、无任务；评论项 348 条（169 顶层 + 179 回复） | `restart-db-before.txt`、`restart-db-after.txt` |
| 模拟案例 | `dem-ce7d15070981` forwarded / simulated，估算 `asm_c513827070b2`，任务 1 | 同上 |
| 数据保留 | 重启前后两库需求 / 引用 / 评论行一致；全套运行前后两库 sha256 一致 | `restart-db-*.txt`、`demo-db-sha256-final.txt` |

### 数据性质说明

- **真实**：`live-copy` 上的评论与引用来自评论 worker 在 8940 对真实 API 的只读取证；本会话只做 HTTP GET 与只读查询，未发起抓取、未触发任何商业动作。
- **模拟**：`sim-copy` 为合成频道数据，与真实案例不同库。
- `live-copy` 的 sha256 与上一轮记录不同，原因是评论 worker 落库的真实评论与引用；`sim-copy` 未变。

### 仍待 Codex 复核（沿用上一节）

1. 回放下 simulated 记录允许改写（确信度：中）。
2. 授权撤回后 archive / note / edit 仍允许（确信度：中）。
3. `for_display` 逐行复核授权，队列变大后可合并（建议，未实现）。

### Codex 最终验收 · 2026-12-04 北京时间

通过本轮 P0 单条需求复核、P1 YouTube 评论取证及收益估算与验证入口。最终全量为 756 项通过，退出码 0。17 个代码及测试文件的 SHA-256 与运行清单一致。8940 的归档详情、评论页及 8941 的模拟需求、验证任务在重启后都返回 HTTP 200。[全量日志](data/path-b-review/full-regress.log) · [修订指纹](data/path-b-review/sha256-final.txt) · [页面与回链核验](data/path-b-review/evidence/40-link-checks.json) · [重启后库内状态](data/path-b-review/restart-db-after.txt)

回放可编辑模拟运营记录。授权撤回后可保留本地复核决定，读取来源数据及商业转入仍须通过相应检查。按行复核授权的性能尚无大规模数据测试。本轮在本地独立实例验收。文中提到的演示数据库、页面快照与临时调试资料保存在验收机器上。
