# UI 2.0 联合验收与体验优化

基线 main 5ea134f。Codex 定义范围与终审，ZCode GLM-5.4 高实施。按组追加设置、修订、命令、实测结果、失败和遗留项。仅隔离本地合成及回放，禁止业务外联、改运营库、共享 dist、已有服务和提交推送。本次核验 UI 集成，非线上发布或全量 V1 业务认证。

## U 体验优化

A1、A5。七个入口与详情页按实际路由显示可区分的浏览器标题，支持前进后退和未知页，不拼接业务输入。改善键盘跨模块导航，切换主页面后能从主内容继续，跳过导航有效；筛选、抽屉、表单输入不抢焦点，移动菜单关闭不夺回焦点。保留模式、深链与现有业务行为。仅改 frontend/src，补测试，类型、lint、全套前端及独立构建 /tmp/pigsy-joint-dist。

## Q 全平台浏览器与接口

A1–A6 相关界面。使用 U 最终版与 5ea134f API，在独立端口与隔离库实测七模块桌面和窄屏，验证侧栏、标题、键盘、深链、刷新、返回、页面溢出、演示/只读/管理边界及异常。覆盖采购和博主样本，从概览或探测追到商机证据、收益或缺项、供应商或项目关联、分析下钻、设置回到 Scout。核对实际可达链路和数据一致性，缺口单列。只写 frontend/verification/joint 与本单，留源码构建和服务指纹、浏览器与 HTTP 证据，关闭自建服务。

## R 后端及数据

A1–A6。对 5ea134f 执行 API 全套、契约检查与核心离线回归，核对两条路径的授权、重复输入、收益缺失、确认率分母口径。记录具体覆盖与未覆盖，失败定位，不改实现。仅写本单和隔离临时目录。

## Codex 终审

2026-12-09，Codex 终审通过本轮 UI 集成与导航体验范围。基线 5ea134f，以 U-1、G-1 与 Q2 最终记录为准。核对路由静态标题、菜单关闭与主内容焦点、抽屉保护、代理端口处理和临时工作库隔离。优化版 JS 27e28426、CSS b7b93182 与独立重建及三实例实服一致。核心 1005、API 282、前端 292、HTTP 41、浏览器 66 项通过。基线 6 项标题与焦点失败均已消除。采购 10 项缺口、博主证据、项目和报价回链、分析下钻与接口对齐，实例已释放。

限本地隔离模拟和回放。浏览器只读，未重复全模块表单写入、窄屏全部深链和设置来源抽屉焦点。采购离线筛选的授权规则覆盖与既有 SQLite ResourceWarning 留作后续，不据此认定 V1 全量发布通过。未切换共享构建，优化未提交。

---

# R 组交付记录 · 后端及核心离线回归

## R-1（对 5ea134f 执行契约检查、API 全套、核心离线回归与四项口径核对）· ZCode GLM-5.4，2026-12-09

**状态**：**已执行，部分达成**（契约检查与 API 全套通过；核心离线回归 1002 项中 1000 通过、1 ERROR，已定位为用例未隔离库。未改实现，未提交未推送）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `5ea134f`（`5ea134f0e735201b3cdbe04c5f2769249d51af5b`，开工与收尾一致，reflog 末条仍为该提交，`git diff --cached --quiet` 退出 0，相对 `origin/main` ahead 0 / behind 0）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。仅追加本单；证据目录为隔离临时目录 `/tmp/pigsy-joint-r.VV4qju/`。

**被测修订**：`git status --porcelain -- api pigsy_scout tests configs fixtures` 为空，`git diff --quiet HEAD` 于这些目录退出 0，被测代码等同 5ea134f。HEAD 树对象前 12 位：`api 6363cfb77cfd`、`pigsy_scout 783d2ccd5ab5`、`tests 0151d863d4f8`、`configs e4a4c5e1d313`、`fixtures 7c4e43db454e`。解释器：系统 `python3` 3.15.2，`api/.venv` 3.11.15（fastapi 0.165.2、uvicorn 0.55.0），uv 0.11.7。

**完成标准（动手前写定）**：三条命令在禁外联加隔离临时目录下跑完并记录退出码与计数；四项口径映射到具体测试并列出未覆盖；运营库、共享 dist、已有服务指纹前后一致且无暂存无提交；R 段追加本单。

### 验证命令与结果

三条命令均在同一包装下执行：`sandbox-exec -f offline.sb` 前缀，环境变量 `TMPDIR=/tmp/pigsy-joint-r.VV4qju/tmp`、`PYTHONDONTWRITEBYTECODE=1`、`UV_OFFLINE=1`、`UV_NO_SYNC=1`。时间均为 UTC。

| # | 命令 | 退出码 | 结果 | 日志 sha256（前 16 位） |
|---|---|---|---|---|
| R-1 | `uv run --frozen --project api python -W ignore::DeprecationWarning -m api.export_openapi --check` | 0 | `一致：api/openapi.json sha256 d1f8ed87f7c28e2677f50e25bd37329a080e5d8952e17eaaadc088898e6e30ab（574306 字节）`，与 M9 发布钉值及 HEAD 文件一致 | `01-contract.log` `b2849f0c51af42b3` |
| R-2 | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t . -v` | 0 | `Ran 282 tests in 144.503s`，OK，0 失败 0 跳过；与 M9 单末尾 A2 段的 282 一致 | `02-api.log` `71c66ded27e35fb4` |
| R-3 | `python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests -v` | **1** | `Ran 1002 tests in 557.557s`，`FAILED (errors=1)`：1000 通过、0 FAIL、1 ERROR、0 跳过 | `03-core.log` `f38a0ce5bea86b7` |

- **API 分模块（全通过）**：test_admin 54、test_analytics 9、test_app 29、test_demo 18、test_m8_frozen 4、test_openapi 8、test_opportunities 36、test_projects 50、test_real 29、test_settings 12、test_suppliers 33，合计 282，与各文件 `def test_` 数逐个相等。
- **外联**：两次全套运行均未出现 `offline_guard: 拦截到非本机网络访问` 提示（该提示出现即整次判失败），按退出码口径 0 次外联尝试。
- **日志里的预期噪声**：API 日志 3 条 `Exception in ASGI application` 来自故障注入用例（`test_app` 的 `RuntimeError: synthetic failure`，`test_projects.AtomicityTest` 两个回滚用例）；1 条「不一致：…」来自 `api/tests/test_openapi.py:21` 对 `--check` 失败分支的断言。
- API 全套在隔离临时目录留下 2 个未清理的 `tmp*` 目录（用例未清理，不影响结果）。

### 隔离方式

- **OS 层**：`sandbox-exec`（`offline.sb`，sha256 `ff4b4d45926260589158978c987f7f524ffa9e1f4964a649c5d95cb712644289`）拒绝全部网络，仅放行回环/本机地址的入站、出站、绑定与本地 Unix 套接字；拒绝 mDNSResponder 解析套接字；拒绝本机系统代理端口 10808（本机系统代理启用且指向 `127.0.0.1:10808`，否则 HTTP 库会经代理出网而绕过地址拦截）；拒绝写整个仓库目录。
- **沙箱终检** `sandbox-check.txt`：3.15.2 与 3.11.15 各 14/14（外网地址、网关、10808、mDNS 套接字、仓库写入均返回 EPERM；回环 HTTP、socketpair、asyncio、临时目录写入正常）。探测只用不发包的内核内路径（UDP connect、空端口 connect）。
- **进程层**：成文命令自带的 `tests/offline_guard.py`。
- **自检中修正的两处沙箱配置**（均在执行任何测试之前）：出站曾被 `(allow network* (local ip "localhost:*"))` 漏放；`listen()` 按本地地址检查入站，需单独放行。SBPL 的主机只能写 `*` 或 `localhost`，且 `localhost` 含本机 LAN IP（只到本机，不出网）。

### 失败定位（均未改实现）

1. **R-3 唯一 ERROR：`tests/test_web.py:658` `test_open_server_reports_before_listening` 用例未隔离库。**
   - 现象：`test_web.py:663` 调 `web.open_server(0, ROOT, root=DEMO)`，`pigsy_scout/web.py:1451` 以默认路径建工作台库，`pigsy_scout/workbench.py:2620` `open(self.lock_path, "a+")` 抛 `PermissionError: [Errno 1] Operation not permitted: '…/data/workbench.sqlite.writer.lock'`。
   - 原因：该用例直接用仓库 `fixtures/web-demo` 且不传 `workbench_db`，落到仓库 `data/workbench.sqlite`。沙箱拒写仓库导致 ERROR，不是 5ea134f 的产品回归。
   - 旁证：在 `git archive 5ea134f` 导出的临时副本（同样禁网、允许写副本）单跑该用例，`Ran 1 test in 0.066s`，OK，退出 0；该用例新建了 `data/workbench.sqlite` 与 `data/workbench.sqlite.writer.lock` 两个文件（`rp-startup-copy.log` `555fdd5be4dcee38`）。
   - 影响：常规环境下执行成文回归命令，这条用例会以写模式打开并独占加锁运营库旁的写锁文件（`flock(LOCK_EX|LOCK_NB)`）。本次因沙箱未写成：`data/workbench.sqlite.writer.lock` mtime 仍为 `2026-12-07T20:52:38+0800`。
   - 范围：`tests/` 中 `root=DEMO` 仅此 1 处。确信度：高。
2. **`tests/offline_guard.py:41` 环境含 `no_proxy` 时启动即崩。**
   - 现象：首轮 R-2、R-3 均退出 1、0 项执行，`TypeError: int() argument must be … not 'NoneType'`。
   - 原因：我在环境里加了 `NO_PROXY='*'`，`getproxies()` 因此带 `no` 键，值不是「地址:端口」，`.port` 为 None；`_system_proxy_ports()` 只捕获 `ValueError`。
   - 复现：`NO_PROXY='localhost,127.0.0.1'` 下 `python3 -W error::ResourceWarning tests/offline_guard.py tests.test_offline_guard` 退出 1、0 项执行（`rp-guard-noproxy.log` `ba673af9d205f67c`）；对照不带该变量时 `_system_proxy_ports()` 返回 `[10808]`。
   - 处置：去掉我加的代理变量后重跑，即上表结果。本机 shell 无代理变量，常规环境不受影响；`tests/test_offline_guard.py` 未覆盖该场景。确信度：高。

### 四项口径核对

授权按「采集前权限」与「离线筛选规则」分开核对。标「按用例名」的只确认用例存在且通过，未逐条读断言。

| 项 | 已覆盖（断言已读） | 不足 |
|---|---|---|
| 授权 · 采集前权限 | 设置接口 `api/tests/test_settings.py:287` 对采购与博主来源断言 `authorization.allowed=False`、`pre_collection_intercept=True`、`status` 与 `next_step`；`pigsy_scout/webfollow.py:1366` 按运行用途复核，`tests/test_webfollow.py:1515` 断言授权主体清空后 `discovered=[]`、计数归零；`tests/test_creator_discovery_workbench.py` 运行前与排队后重读权限（按用例名） | 采集前权限只在设置接口与博主采集流程上有断言；采购路径的采集前拦截仅经 `test_settings.py:287` 覆盖 |
| 授权 · 离线筛选规则 | 博主路径排序门禁三态：`tests/test_creator_ranking.py` forbidden→`blocked`/`commercial_use_forbidden`、unknown→`verify`/`signal_collection_usage_unknown`，均不精算；价值筛选 `tests/test_value_screen.py:137` unknown→`hold` 并列「授权依据」缺口、`:127` forbidden 阻断、`:89` 补入后重算 | 采购路径配置 `configs/validate-procurement.json` 的筛选规则只有 `tender_deadline`，`configs/validate-creator.json` 无 screening 段；`pigsy_scout/ranking.py`、`rules.py` 无授权或用途规则；`pigsy_scout/webfollow.py:657` 对非博主线索只挂 `tender_deadline`。采购路径没有「来源使用权限」的离线筛选规则，也无对应测试；两条验收配置与 V1-ACCEPTANCE 筛选阶段的可配置项不对应 |
| 重复输入 | 采购路径 `tests/test_validation.py:234` 重开任务输出「未重复创建」且任务表 1 行；`tests/test_replay.py:281` 第 4 步中断后重试「已存在 8 条」不重复；`tests/test_metrics.py:253` 重跑结果一致。API `test_opportunities.py:771` 并发只执行一次、同键双提交只多 1 条事件，`:858` 原键重放返回首次动作；`test_admin.py:687`、`:727` 故障注入跨重启不重复；`test_real.py:329` 跨批次重复只计一次 | 「新增独立证据仍能关联到既有商机」未定位到直接断言，仅 `test_replay.py` 间接覆盖（中） |
| 收益缺失 | 采购路径 `tests/test_ranking.py:451` `supplier_moq` 未知→`pending_inputs`、`missing=["supplier_moq"]`；博主路径 `tests/test_creator_ranking.py:191` 缺 `design_cost`→`pending_inputs`、无 `scenario_mid`、`executable=False`；API `test_opportunities.py:355` 缺评估与任务逐项列入 `missing`，不给数字 | 未见不足 |
| 确认率分母口径 | `tests/test_metrics.py::test_sample_numbers` 断言确认率 5/100、已联系确认率 5/10、限时有效报价 2/5 及四桶；`test_unmatured_leaves_zero_denominators`、`test_no_data_reports_zero_denominators`；`:459` 供应商报价、粉丝回复、无组织买家回复不计为联系；博主路径粉丝兴趣既不是联系也不是确认。API `test_real.py:202` 未成熟批次为 `(0, 0, None)` 且 `state=no_data`，`:142` 接口指标与 CLI 报表逐项一致；`test_opportunities.py:673` 观察期未满的确认不进分子且指标输入不变 | `tests/test_metrics.py` 中未检索到「已否认线索留在分母」的显式断言，仅由 100/5/10 样例隐含覆盖（中） |

### A1–A6 覆盖与未覆盖

- **A1**：核心有 `tests/test_ranking.py:90` 端到端，`tests/test_validation.py:271`、`:260` 两条路径分支（按用例名）。R 组未从真实运行入口重跑 A1 全流程，归 Q 组。
- **A2、A3、A4、A6**：见上表。采购路径硬规则三态由 `tests/test_deadline_rule.py` 覆盖（按用例名）。
- **A5**：`tests/test_validation.py:271`、`:323`（按用例名）；API `test_opportunities.py:541` 硬规则淘汰与待核实的商机开任务被拒且不留任务。浏览器侧归 U、Q。
- **未覆盖**：核心回归未在 3.11、3.14 解释器下重跑（M3、M5 曾用）；未跑前端 vitest 与构建（归 U、Q）；API 用例使用录制回放与合成样本，不含真实数据源。

### 收尾指纹（追加本段前取）

- HEAD、reflog、`git diff --cached --quiet`（退出 0）与 `git status --porcelain` 哈希同开工前一致，无暂存，未提交未推送。
- 共享 `frontend/dist` 5 文件 sha256 逐项一致；`data/` 下 368 个 sqlite 及旁文件的大小与 mtime 指纹一致（`81b8489acf8d561b`）。
- 仓库内自开工戳以来被修改的文件共 16 个，全部在 `frontend/verification`（Q 组）；`frontend/src`、`api/`、`pigsy_scout/`、`tests/`、`configs/`、`fixtures/`、`data/`、`frontend/dist` 下为 0。
- 监听：127.0.0.1:8876–8878 三个实例的 PID 由 61438/61452/61468 变为 61895/61910/61929（Q 组自行重启，非本组），其余不变；本组残留进程 0。

### 初见审查

- **反驳：1002 项里 1 个 ERROR，凭什么不算回归？** 回溯里唯一失败的操作是被沙箱拒写的 `open(…writer.lock, "a+")`，同一用例在可写的导出副本中通过。该用例在常规环境的通过以触碰 `data/` 为代价，所以作为缺口上报而不是略过。
- **反驳：R-3 退出 1，还能算通过吗？** 不能。R-3 的结论是 1000/1002、1 项受阻于隔离约束，是否放行由 Codex 裁定。
- **反驳：沙箱会不会掩盖别的失败？** 沙箱只拒绝非回环/本机网络与仓库写入。其余 1000 项与 API 282 项在同样约束下通过，说明它们不依赖外联与仓库写入。
- **反驳：首轮两次退出 1 是否被淡化？** 首轮由我在环境里加 `NO_PROXY` 触发，已单列定位与复现，未归因于产品。
- **确信度**：R-1、R-2 结果与两处失败定位为高；A1、A5 及按用例名覆盖的项为中。

### 遗留项（供 Codex 裁定，均未改实现）

1. `tests/test_web.py:658` 应改用隔离库或显式 `workbench_db`，否则成文回归命令会加锁运营库旁的写锁文件。
2. `tests/offline_guard.py:41` 应跳过 `no` 键或同时捕获 `TypeError`，并补一条带 `no_proxy` 的用例。
3. 采购路径缺「来源使用权限」的离线筛选规则与测试，两条验收配置与筛选阶段可配置项不对应。
4. 核心回归未在 3.11、3.14 解释器下重跑。
5. 证据目录 `/tmp/pigsy-joint-r.VV4qju/` 是临时目录，需要留存请另行归档。

# Q 组交付记录 · 全平台浏览器与接口

## Q-C1（准备段：独立联验脚本 + 基线 5ea134f 预演；正式联验待 U 最终版）· ZCode GLM-5.4，2026-12-09

**状态**：**脚本已备并已预演，正式联验未执行**（按派工等 U 最终版同版再跑）。预演 `TAG=qcprep SNAP_SOURCE=head sh frontend/verification/joint/qc_run.sh` exit 1：HTTP **41 通过 / 0 失败**；浏览器 **57 通过 / 0 失败 / 6 项 U 依赖失败 / 0 受阻**。6 项失败全部是标题与键盘焦点断言（编号 T、K），基线没有这些行为，属预期；exit 1 只由它们造成。自建 3 个实例已关闭。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `5ea134f`（`staged=0`、`ahead=0`，未提交、未推送）；模型 `GLM-5.4`；**思考强度：会话标签为 `max`，与派工「高」及项目约定「≤ xhigh」不符，会话内无法自行调整，开工时已报告，未纠正**。只新增 `frontend/verification/joint/` 与本段；未动 `api/`、`frontend/src/`、`pigsy_scout/`、`data/`、共享 `frontend/dist`、运营库与既有服务。实例与造数进程挂外联绊线（`*_PROXY=http://127.0.0.1:9`），三实例非回环 TCP=`none`。

**开工前定的完成标准对照**

| # | 标准 | 结果 |
|---|---|---|
| ① | 只新增 `frontend/verification/joint/` 与追加本单；`git diff --cached --quiet` 退出 0；共享 `frontend/dist` 指纹不变 | **已验证达成**：退出 0；隔离前后共享 dist 逐行一致 |
| ② | 四个脚本 `sh -n`（两个）、`py_compile`、`node --check` 均退出 0 | **已验证达成**：四项均返回 0 |
| ③ | 预演命令产出合计行与证据；结束后 8876/8877/8878 无监听、无本组残留进程 | **已验证达成**：证据 22 个文件 + 9 张截图；三端口 0 监听 |
| ④ | 本段写明设置、修订、命令、结果、失败、遗留项 | **已验证达成**（即本段） |

**脚本与证据**（`frontend/verification/joint/`；口径沿用 M9-C2，未复用各组测试代码）

- `qc_instance.sh`：派生自 `m9c_instance.sh`。独立端口 8876 W / 8877 R / 8878 D、快照目录 `/tmp/pigsy-qc`、只停命令行含 `pigsy-qc` 的进程。造数复用各组原脚本（M8 冻结批 → `replay_seed` → 资源中心追加 → M7 项目样本 → M9 设置样本）；新增「后端相对 BASE_REV 差异」与「既有数据库类文件清单」两项取证。
- `qc_http_verify.py`：41 项。同版绑定 5、链路与一致性 26、演示/只读/管理边界 7、零副作用与泄露 3。只发 GET，唯一的状态变更尝试是不带 CSRF 的写入（实测 403 `csrf_required`，总数不变）。
- `qc_browser.mjs`：63 项。侧栏、窄屏、深链与刷新、返回前进、边界、异常、链路、标题与键盘、全程检查、同版。编号 T（标题）、K（键盘焦点）依赖 U；全程只读，不提交表单。
- `qc_run.sh`：一键编排（`all` / `run` / `close`），退出码口径同 M9-C2。
- 证据：`qcprep-snapshot-fingerprints.txt`、`qcprep-instance-status.txt`、`qcprep-http.txt`、`qcprep-browser.txt`、`qcprep-isolation-before/after.txt`、`qcprep-protected-db.txt`、`qcprep-seed-*.{json,log}`、`qcprep-base-manifest.txt`、`qcprep-front-src-manifest.txt`、截图 `shots/qcprep/*.png`（9 张）。

**验证命令与结果**（全部为隔离离线合成与录制回放样本，零真实运营数据、零外联）

| 命令 | 退出码 | 通过 | 失败 | U 依赖失败 | 受阻 | 说明 |
|---|---:|---:|---:|---:|---:|---|
| `TAG=qcprep SNAP_SOURCE=head sh frontend/verification/joint/qc_run.sh`（HTTP） | 0 | 41 | 0 | — | 0 | 基线 5ea134f 后端 + 基线构建 |
| 同上（浏览器，`ego-browser nodejs`，桌面 1280 与窄屏 390） | 1 | 57 | 0 | 6 | 0 | **仅预演，不作终验结论** |
| `sh -n qc_instance.sh`；`sh -n qc_run.sh`；`python3 -m py_compile qc_http_verify.py`；`node --check qc_browser.mjs` | 0 | — | — | — | — | 语法检查 |

**同版与指纹**（`qcprep`，基线 `main 5ea134f`）

- 后端：快照清单 `f042df89…`（与 M9-C2 记录一致）；相对 5ea134f 的已跟踪差异 `changed_count=0`；契约 `d1f8ed87…`，三实例实服内容与快照一致。
- 构建：`/tmp/pigsy-m9-b2-dist`（`index.html d170a75c…`、`index-CBodjwyR.js 90ff8ca6…`、`index-DEW-1z-Z.css f9291fbb…`），三实例实服 `/app/` 逐字节一致。
- 脚本：`qc_instance.sh 8a123934…`、`qc_http_verify.py 49d0f4ae…`、`qc_browser.mjs f24e2b77…`。
- 隔离：数据库类文件清单 287 项，前后 sha256 一致；共享 dist 前后一致。

**缺口与观察（单列，未改实现）**

1. **跨源数字不一致**：概览卡片与漏斗读冻结报告源（总数 105，`status=pending` 98），点「待核实」落地的商机中心读工作台源（总数 126，同筛选 15）；漏斗 `passed=7` 而公开列表 `status=passed` 为 0。属基线既有口径，是否算缺陷请 Codex 裁定。脚本只对同源数字断言相等。
2. **基线无标题逻辑**：七个入口、详情页与未知页标题均为 `Pigsy Scout`（`T1-1`、`T1-2`、`T1-5`）。
3. **基线焦点行为**：窄屏菜单关闭后焦点落到 `body`（`K2-1`）；经菜单切换后下一次 Tab 回到跳转链接（`K2-2`）；侧栏链接回车切换后焦点留在侧栏、下一次 Tab 落到下一项导航（`K1-3`）。第 2、3 条正是 U 的目标项，正式段应转为通过。
4. 未知 Scout 详情与 Scout 编辑页没有一级标题，只有 `role=alert` 提示（`B7-2` 事实行）。
5. 只读实例 R 的探测页开头仍写「读写管理工作台。」，后面才说明写入已禁用（`B6-2` 事实行），文案自相矛盾。
6. 分析页条目下钻的商机 ID 来自冻结报告源，工作台接口不可解析；抽屉以「真实数据 · 只读视图」呈现（`B8-12` 事实行）。
7. 「缺项」只核到区块存在与接口字段：两个链路样本 `missing` 均为空，P1 的缺项在 `baseline.missing_items`，页面未逐项核对文案。

**初见审查（反驳与回应）、确信度**

1. *反驳：「预演中途改过断言才变成 0 失败，是不是为了通过而改？」*
   - **回应**：改的都是脚本对基线行为的错误假设——首页实际路径是 `/app/`、演示态文案是「演示模式 · 隔离」、抽屉是弹层不在 `main` 内、未知 ID 的抽屉要等读取落定、跨端口不能用页面内 fetch。没有放宽任何产品判据；`K1-3` 是由空过改为真实键盘操作，更严了。确信度：**高**。
2. *反驳：「证据和脚本是同一修订吗？」*
   - **回应**：最终证据来自补丁后的完整重跑。中途有一次命令被 zsh 通配符报错中止、没有真正执行，屏幕上沿用了旧输出，已按证据文件时间早于脚本识别并重跑。确信度：**高**。
3. *反驳：「隔离前后监听集合不一致。」*
   - **回应**：唯一差异是并行会话启动的后端测试进程（pid 74913，`tests/offline_guard.py discover`，监听 127.0.0.1:54272），出现在预演窗口内，本组未动。本组三端口 0 监听、无残留进程。归属依据命令行推断，确信度：**中**。
4. *反驳：「指纹里写着构建不早于源码=否。」*
   - **回应**：`SNAP_SOURCE=head` 取的是提交时间 23:37:29，基线构建产于提交前的 22:39:11，这项比较在 HEAD 模式下没有意义。内容上核对过工作区 `frontend/src` 清单与 `m9c2-front-src-manifest.txt` 逐行一致（核对时工作区还没有 U 的改动）。确信度：**中**。
5. *反驳：「覆盖够不够终审？」*
   - **回应**：浏览器全程只读，没有经界面写入；深链、返回前进和整条链路只在桌面宽度执行，窄屏只覆盖七个入口与菜单。够不够请 Codex 裁定，确信度：**中**。

**遗留与交接**

- **正式段未执行**。U 落单后运行 `TAG=qc sh frontend/verification/joint/qc_run.sh`（默认取 `/tmp/pigsy-joint-dist` 与工作区后端），到时 6 项 U 依赖断言的失败计入结论。跑之前先确认该构建目录存在且不早于 U 源码。
- 工作区在本会话期间出现**非本组改动**：`frontend/src/components/app-shell.tsx`、`frontend/src/route-meta.ts`、`frontend/src/navigation-ux.test.tsx`、`tests/offline_guard.py`、`tests/test_offline_guard.py`、`tests/test_web.py`。推测来自并行的 U 与后端会话，本组未读未改。
- 建议（未实现）：正式段可把 m5/m6/m7/m8 各自的专用套件参数化后挂到同一实例上回归；本轮只做了套件内断言。
- 本对话用量已到交接线，后续请从本段恢复。

---

# G 组交付记录 · 离线保护与测试库隔离修复（A1 / A3）

## G-1（修复 `tests/offline_guard.py` 遇 `no_proxy` 崩溃、`tests/test_web.py:658` 触碰默认库，并补回归）· ZCode GLM-5.4，2026-12-09

**状态**：**已完成并已验证**（仅修改 `tests/offline_guard.py`、`tests/test_offline_guard.py`、`tests/test_web.py` 与追加本段；未改业务代码，未提交未推送，未动已有服务、运营库或共享 dist）。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `5ea134f`（`5ea134f0e735201b3cdbe04c5f2769249d51af5b`，开工与收尾一致，`git diff --cached --quiet` 退出 0）；模型 `GLM-5.4`（运行环境声明 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工为「高」（会话内无法机械读取，**未核实**）。独立临时目录 `/tmp/pigsy-joint-g.kspJD4/`（与 R 组 `/tmp/pigsy-joint-r.VV4qju/` 独立）。解释器：系统 `python3` 3.15.2，`api/.venv/bin/python3` 3.11.15。

**被测修订与文件指纹**：
- 业务目录无改动：`git diff --stat -- pigsy_scout api configs fixtures` 为空。
- 测试修改文件 sha256（与 `/tmp/pigsy-joint-g.kspJD4/src/` 内实测副本 `diff -q` 逐字节一致）：
  - `tests/offline_guard.py`：`831004802d94b664ea86b02c68ec7eb39c0cc6bd26bfde24e25694e7c792267d`
  - `tests/test_offline_guard.py`：`aac7c5d240b2203c6ca9022cbf11ed62e42470a7e52a93f455135a624b0842cc`
  - `tests/test_web.py`：`aeea3b340c5edb4d3993a66bd2b5148d0bc393a113cd82e8623700c6f3db08e9`

**实际改动**：
1. `tests/offline_guard.py`：
   - 抽出 `_extract_proxy_ports(proxies)`：跳过绕行列表键（`_BYPASS_KEYS = frozenset({"no", "no_proxy"})`，大小写无关）；对空白、非字符串、缺失端口（`urlsplit(...).port` 为 `None` 或 `0`）与非法端口（`ValueError`）安全跳过，避免 `int(None)` 抛 `TypeError`，同时保留真实代理端口。
   - `_system_proxy_ports()`：合并 `_originals.get("getproxies", urllib.request.getproxies)` 与 `getproxies_environment`、`getproxies_macosx_sysconf`、`getproxies_registry`。原因：macOS/Windows 下 `urllib.request.getproxies()` 遇任意非空环境变量（即便仅有 `no_proxy`）会短路跳过平台系统代理，且脚本入口 `__main__` 提前将 `urllib.request.getproxies` 替换为 `{}` 后会导致后续导入的 `tests.offline_guard` 读不到环境代理；合并来源后既不崩也保留本机真实系统代理端口（如 `10808`）的拦截。
2. `tests/test_offline_guard.py`：
   - 新增 3 条回归：`test_extract_proxy_ports_skips_bypass_list_and_missing_ports`（绕行键含端口、缺失端口、非法端口、真实代理端口）、`test_no_proxy_env_does_not_crash_or_hide_real_proxies`（纯 `no_proxy` 与混合 `no_proxy`+`http_proxy`+缺失端口 `https_proxy` 下均保留真实代理且不误拦绕行端口）、`test_fresh_process_with_no_proxy_installs_and_blocks_real_proxy`（独立子进程 `-W error::ResourceWarning` 验证安装成功并实测 `ExternalNetworkBlocked` 拦下代理端口）。
   - `test_system_proxy_cannot_smuggle_requests_out` 改用 `with socket.socket(...) as sock: sock.connect(...)` 替代 `socket.create_connection`，避免 `ExternalNetworkBlocked`（非 `OSError`）跳过 `create_connection` 的异常处理而遗留未关闭 socket 产生 `ResourceWarning`（原因为此前脚本入口下 `self._proxy_ports` 被遮空，修复后该循环开始真实执行而暴露）。
3. `tests/test_web.py:658`（`StartupEntry.test_open_server_reports_before_listening`）：
   - 两次 `web.open_server(...)` 显式传入 `workbench_db=self.base / "open-server.sqlite"`，不再落向默认 `data/workbench.sqlite` 或触碰其写锁文件。

### 隔离方式

- **无 `data/` 独立源码副本**：从 `git archive 5ea134f api pigsy_scout tests configs fixtures` 导出至 `/tmp/pigsy-joint-g.kspJD4/src/` 并覆写上述 3 个已改测试文件；确认副本无 `data/` 目录（`COPY_NO_DATA=OK`）；API 全套时将原仓库 `api/.venv` 只读符号链接至副本 `api/.venv`（供 `test_admin` 内子进程 `uv run --frozen --project api` 使用）。
- **OS 层沙箱**：`sandbox-exec -f /tmp/pigsy-joint-g.kspJD4/offline.sb`（sha256 `6833df15e4223f72…`）拒写整个 `/Volumes/ExternalSD/projects/pigsy-scout` 仓库目录，拒绝全部非回环网络、拒绝 `mDNSResponder` 与本机系统代理端口 `10808`，放行回环与临时目录写入。沙箱自检 5/5 通过（`ext_ip=EPERM`、`proxy_10808=EPERM`、`repo_write=EPERM`、`tmp_write=OK`、`loopback_http=ok`）。
- **进程层**：所有测试均经 `tests/offline_guard.py` 启动，且开启 `-W error::ResourceWarning`、`PYTHONDONTWRITEBYTECODE=1`、`TMPDIR=/tmp/pigsy-joint-g.kspJD4/tmp`。

### 验证命令与结果（全部隔离离线、录制回放/合成样本，零真实外联）

| # | 环境与命令 | 退出码 | 结果 | 日志 sha256（前 16 位） |
|---|---|---:|---|---|
| G-0（修复前复现） | `NO_PROXY="localhost,127.0.0.1" sandbox-exec -f offline.sb python3 -W error::ResourceWarning tests/offline_guard.py tests.test_offline_guard` | 1 | 0 项执行，`TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'` | `00-repro-before.log` `ba673af9d205f67c` |
| G-1a（专项 · 3.15 含 `no_proxy`） | 副本内 `no_proxy="localhost,127.0.0.1,127.0.0.1:18081" NO_PROXY="localhost,127.0.0.1,::1" sandbox-exec -f offline.sb python3 -W error::ResourceWarning tests/offline_guard.py -v tests.test_offline_guard` | 0 | `Ran 9 tests in 0.566s`，OK，0 `ResourceWarning`，0 外联拦截 | `01-guard-noproxy.log` `8b9d143f07e03a97` |
| G-1b（专项 · 3.15 对照无 `no_proxy`） | 副本内 `env -u no_proxy -u NO_PROXY ... tests/offline_guard.py -v tests.test_offline_guard` | 0 | `Ran 9 tests in 0.566s`，OK，0 `ResourceWarning`，0 外联拦截 | `01b-guard-clean.log` `1b2b03387b0f740c` |
| G-1c（专项 · 3.11 含 `no_proxy`） | 副本内 `no_proxy="localhost,127.0.0.1" NO_PROXY="*" ... api/.venv/bin/python3 -W error::ResourceWarning tests/offline_guard.py -v tests.test_offline_guard` | 0 | `Ran 9 tests in 0.557s`，OK，0 `ResourceWarning`，0 外联拦截 | `01c-guard-311-noproxy.log` `347b764c17f277f1` |
| G-2（专项 · `test_web` 含 `no_proxy`） | 副本内 `no_proxy="localhost,127.0.0.1" NO_PROXY="localhost,127.0.0.1,::1" sandbox-exec -f offline.sb python3 -W error::ResourceWarning tests/offline_guard.py -v tests.test_web` | 0 | `Ran 41 tests in 5.037s`，OK，0 外联拦截；副本无 `data/` 目录 | `02-web-noproxy.log` `cee26c00c52fa4d6` |
| G-3（API 全套 · 含 `no_proxy`） | 副本内 `no_proxy="localhost,127.0.0.1,::1" NO_PROXY="localhost,127.0.0.1,::1" UV_OFFLINE=1 UV_NO_SYNC=1 sandbox-exec -f offline.sb uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t . -v`（16:19:28Z–16:21:43Z） | 0 | `Ran 282 tests in 134.263s`，OK，0 失败 0 跳过，0 外联拦截；副本无 `data/` 及 sqlite/lock 文件 | `03-api-noproxy.log` `85c5785be438bcfc` |
| G-4（核心全套 · 含 `no_proxy`） | 副本内 `no_proxy="localhost,127.0.0.1,::1" NO_PROXY="localhost,127.0.0.1,::1" sandbox-exec -f offline.sb python3 -W error::ResourceWarning tests/offline_guard.py discover -s tests -v`（16:21:56Z–16:31:45Z） | 0 | `Ran 1005 tests in 588.018s`，OK（原 1002 + 新增 3 项），0 失败 0 ERROR，0 外联拦截；`test_open_server_reports_before_listening` OK；副本无 `data/` 及 sqlite/lock 文件 | `04-core-noproxy.log` `2f314bcb29bbd808` |

- **默认库隔离确认**：G-1 至 G-4 全部跑完后，对比 `/tmp/pigsy-joint-g.kspJD4/src-before.txt` 与 `src-after.txt`，副本目录仅多出只读符号链接 `api/.venv`；`data/` 目录不存在（`any data/ in copy: NO`），除原始 `api/uv.lock` 外未创建任何 `*.sqlite*` 或 `*.lock` 文件。
- **过程说明（透明记录）**：首轮运行 API 全套未建 `api/.venv` 符号链接，导致 `test_admin.py:1146` 内部 `uv run --project api` 建空 venv 失败 1 项；补充只读符号链接后重跑 282/282 全部通过（G-3）。
- **既有噪声观察（未改业务代码）**：核心全套日志第 919 行在既有 `test_webfollow_w5.W5HandoverAndProfitReviewTests.test_w5_final_round_same_opportunity_get_history_timeline_and_guards` 期间 GC 打印 1 条 `Exception ignored while finalizing database connection` `ResourceWarning`（被 finalizer 吞掉，不影响退出码 0，非本次改动引入）。

### 收尾指纹（追加本段前取）

- HEAD `5ea134f0e735201b3cdbe04c5f2769249d51af5b`、`git diff --cached --quiet` 退出 0（无暂存，未提交未推送）。
- 业务目录 `pigsy_scout/`、`api/`、`configs/`、`fixtures/` `git diff` 均为 0；测试目录仅 `tests/offline_guard.py`、`tests/test_offline_guard.py`、`tests/test_web.py` 3 文件有改动（工作区另存在并行 U 组对 `frontend/src/` 的改动，本组未触碰）。
- 共享 `frontend/dist` 前后 sha256 一致（`9658e20907b0f4ab`）；`data/` 下 368 个 sqlite 及旁文件大小与 mtime 指纹前后一致（`7da492c8a71d048e`）；本机监听集合前后逐行一致（`LISTENERS_UNCHANGED=OK`），本组残留进程 0。

### 初见审查

- **反驳：为什么 `_system_proxy_ports()` 不只读 `getproxies()`，还要额外读 `getproxies_environment` 和 `getproxies_macosx_sysconf`？会不会在测试 mock `getproxies` 时出意外？**
  - **回应**：Python 标准库在 macOS/Windows 上实现 `getproxies()` 为 `getproxies_environment() or getproxies_macosx_sysconf()`。一旦环境带 `no_proxy`，`getproxies()` 会短路跳过 `getproxies_macosx_sysconf()`，导致本机真实回环代理端口（`10808`）从 `proxy_ports` 中消失，离线保护被 `no_proxy` 意外削弱。同时以脚本方式运行 `tests/offline_guard.py` 时，`__main__` 已先把 `urllib.request.getproxies` 替换为 `{}`，后续再 `from tests import offline_guard` 会捕获到空代理函数，显式补充 `getproxies_environment` 才能读回环境代理。纯映射解析行为则由独立辅助函数 `_extract_proxy_ports()` 承接，单测可直接无副作用验证。确信度：**高**。
- **反驳：缺失端口的代理条目（如 `http_proxy=http://127.0.0.1`）直接跳过而不补默认端口 80/443，有没有绕过风险？**
  - **回应**：`offline_guard.install()` 同时将 `urllib.request.getproxies` 替换为空字典，且所有非回环目标均在 `getaddrinfo`/`connect` 前被拦截；不盲目把 80/443 加入 `proxy_ports` 可避免误伤本机非代理回环端口，也与原实现只提取显式代理端口的意图一致。确信度：**中**（如后续需要连同无显式端口的回环 HTTP/HTTPS 代理默认端口一并拦截，可单独评估）。
- **反驳：在无 `data/` 副本跑完核心全套 1005 项退出 0，能证明原仓库执行同样不会触碰运营库吗？**
  - **回应**：副本目录本身可写（未对副本目录禁写），且运行前无 `data/`，跑完后未创建 `data/` 与任何 sqlite/lock 文件，说明 1005 项均未尝试写入默认工作台库路径；原仓库被 `sandbox-exec` 拒写且 `data/` 368 个 sqlite 文件指纹前后完全一致。确信度：**高**。

### 遗留项

1. 证据目录 `/tmp/pigsy-joint-g.kspJD4/` 为独立临时目录，若 Codex 终审需长期归档请另行留存。
2. 核心全套仅在 Python 3.15.2 下跑完全量 1005 项（专项 `test_offline_guard` 已在 3.15.2 与 3.11.15 两版验证，API 全套在 3.11.15 下验证）；3.11.15 / 3.14.4 下的核心全量未重复执行。
3. 观察到既有 `test_webfollow_w5` 存在 1 条 finalizer 阶段未关闭 sqlite 连接的 `ResourceWarning`（非本次改动范围，未顺手修改）。

---

# U 组交付记录 · 导航体验优化与独立构建

## U-1（路由静态标题、键盘跨模块导航、焦点保护、前端测试与独立构建）· ZCode GLM-5.4，2026-12-09

**状态**：**已完成并已验证（前端离线测试与独立构建全部通过，交 Q 组做真实浏览器联验）**。未提交、未推送，未触碰已有服务、运营库或共享 `frontend/dist`。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；基线 HEAD `5ea134f`（`git diff --cached --quiet` 退出 0，无暂存，未提交推送）；模型 `GLM-5.4`（`ListModels` 标 `[current]`，为 `account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工「高」（会话内无法直接读取实际档位，`ListModels` 仅显示模型支持 `low/high/max`、默认 `max`，未机械核实）。写入范围仅限 `frontend/src/`（3 文件）、`/tmp/pigsy-joint-dist`（独立构建）与本单。

### 实际改动（仅 `frontend/src`）

| 文件 | 变更 | SHA-256（最终版） |
|---|---|---|
| `frontend/src/route-meta.ts`（新增） | 与 `App.tsx` 一一对应的静态路由标题表（7 主入口、8 详情/新建/编辑页、未知页、错误页），经 `react-router` `matchRoutes` 按 `pathname` 解析，不拼接路径参数/查询串/业务名；提供 `normalizePathname` 与 `hasRouteDrawer`（`/opportunities?selected=`、`/resources?selected=`、真实态 `/settings?source=`） | `86b8529c3124f261b6b416283ed40bb8c9a6ce51aa2b30ba5a3a25c6c072c993` |
| `frontend/src/components/app-shell.tsx`（修改，+151 / −10） | ① `AppShell` 与 `RouteErrorPage` 按路由同步静态 `document.title`（支持前进/后退与未知页）；② `<main id="main" tabIndex={-1}>` 配内嵌 `focus-visible:-outline-offset-2`（避免窄屏横向溢出），「跳到主要内容」保留原生 `#main` 锚点并显式聚焦主内容；③ 主页面 `pathname` 切换或纯主点击主导航项后移焦主内容并加微任务兜底，首次加载与同页筛选/分页/模式切换不触发，带抽屉深链、已打开非菜单抽屉或表单输入已获焦时不抢焦点；④ 移动导航抽屉标记 `data-nav-sheet="true"` 并绑定 `menuTriggerRef` 与 `finalFocus`，导航或历史前进后退关闭、或焦点已离菜单时不夺回焦点到打开按钮，仅未导航按 Esc/关闭时回到触发按钮 | `0a0ff59026200d7202258f6e359854904cc4ac4e1e937d97d1802ae4024094c9` |
| `frontend/src/navigation-ux.test.tsx`（新增，12 项） | 覆盖 16 类路由独立静态标题与不拼接业务输入、前进/后退/未知页/错误页标题、跳过导航、键盘跨模块导航（含 `?mode=real` 保留、修饰键点击与后退）、筛选/模式/跨路由抽屉/同页抽屉/新建表单输入/离开抽屉不抢焦点、移动菜单导航关闭/同页点击/后退关闭不夺回焦点及 Esc 关闭回归触发按钮 | `eebc33660a47b07cedd6250ebe292cffb585e661c104776ddda49e728e95766e` |

### 验证命令与结果（全部为隔离离线环境）

| 检查项 | 命令 | 退出码 | 结果 | 数据性质 |
|---|---|---:|---|---|
| 类型检查 | `cd frontend && npm run typecheck` | 0 | 通过（0 错误） | 静态检查 |
| Lint | `cd frontend && npm run lint` | 0 | 通过（0 错误，10 警告 = 基线 10 警告，未新增） | 静态检查 |
| 全套前端单测 | `cd frontend && npm test -- --reporter=dot` | 0 | **15 文件 / 292 项全部通过**（原 280 + 新增 12，耗时 7.19s） | 合成桩 + 浏览器内样例（`VITE_DATA_MODE=mock`） |
| 独立生产构建 | `cd frontend && npx vite build --outDir /tmp/pigsy-joint-dist --emptyOutDir` | 0 | 通过（161ms，输出 5 文件，默认 `live` 传输指向同源 `/api/v1`） | 离线生产构建产物 |
| 共享 `frontend/dist` 隔离核对 | 对比构建前后 `frontend/dist` 全部 5 文件 SHA-256 | 0 | 逐项一致，未改动 | 文件指纹 |

### 独立构建 `/tmp/pigsy-joint-dist` 指纹（供 Q 组同版消费）

- `/tmp/pigsy-joint-dist/index.html`：`2174136532cf0060b8a7f203bdf921b432cf1607f999d758ec38a59825518f79`
- `/tmp/pigsy-joint-dist/assets/index-CF7lNCTe.js`：`27e28426890445ee165c6ef6cc05531128f77aecd5262c1668c5449e2f4529c3`
- `/tmp/pigsy-joint-dist/assets/index-D6LLeVkm.css`：`b7b93182fd57fc898bc5c52f4dc42e77bd4dd47dd2b209b0f1fbf30048dc240d`
- `/tmp/pigsy-joint-dist/assets/boar-Be2jxIXl.png`：`dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7`
- `/tmp/pigsy-joint-dist/icons.svg`：`b45fa506195cfcdef406ba9f0c77b36ddc1a7c224040926ec70abc2fdea7b93a`

共享 `frontend/dist` 前后一致：`index.html` `70d16fe7…`、`index-BfL1tfqH.js` `7a3c0c66…`、`index-3o6CLLSO.css` `14c9b62a…`、`boar-Be2jxIXl.png` `dbc7f125…`、`icons.svg` `b45fa506…`。

### 初见审查与确信度

- **反驳 1：「真实浏览器里移动菜单关闭有 200ms 退出过渡，jsdom 没有过渡动画，怎么保证过渡结束后 `@base-ui/react` 的 `FloatingFocusManager` 不会把焦点夺回『打开导航』按钮？」**
  - **回应**：核对过 `node_modules/@base-ui/react/floating-ui-react/components/FloatingFocusManager.mjs` 与 `@base-ui/utils/useValueAsRef.mjs`：`returnFocus` 在弹出层卸载时通过 `finalFocus()` 决定回焦目标，返回 `false` 时 `getReturnElement` 直接返回 `null` 不执行回焦。本实现把 `suppressMenuReturnRef`（点击导航项时同步置 `true`）与 `locationKeyRef`（`useLayoutEffect` 更新，早于菜单在过渡后卸载）接入 `finalFocus`，且当焦点已移出 `[data-nav-sheet="true"]` 时也返回 `false`；同时用 `menuTriggerRef` 兜底仅 Esc/关闭菜单时的触发按钮回焦，避免鼠标打开后 Esc 落到 `body`。确信度：**高**（实现逻辑已对齐库源码，真实过渡动画时序由 Q 组在 Chromium 实测确认）。
- **反驳 2：「`route-meta.ts` 的 `TITLE_ROUTES` 与 `App.tsx` 分处两文件，日后新增路由会漂移；且跨路由抽屉判定 `hasRouteDrawer` 只认识 `/opportunities`、`/resources`、`/settings`，是否脆弱？」**
  - **回应**：`navigation-ux.test.tsx` 已针对 `<App />` 全部 16 条路由逐一断言独立标题；`hasRouteDrawer` 覆盖当前所有 3 个业务抽屉并额外叠加 DOM 层 `hasOpenContentDialog()`（扫描全部非菜单 `[role="dialog"]`/`[role="alertdialog"]`），解决 Base UI `FloatingPortal` 多提交挂载早于被动 effect 的竞态。若未来新增路由，按常规同步更新 `TITLE_ROUTES` 即可（本次范围未改动 `App.tsx`）。确信度：**高**。

### 遗留项

1. **真实浏览器实测待 Q 组完成**：本组验证在 jsdom（Vitest）与离线生产构建下完成，真实 Chromium 桌面/窄屏的 200ms 过渡时序、焦点可视化与无横向溢出交 Q 组使用 `/tmp/pigsy-joint-dist` 执行 `TAG=qc sh frontend/verification/joint/qc_run.sh` 核验。
2. 观察到工作区存在并行会话改动（`WEB-PLAN.md`、`tests/offline_guard.py`、`tests/test_offline_guard.py`、`tests/test_web.py`、`frontend/verification/joint/`），本组未触碰。

---

## Q2（正式段：U 最终版独立构建同版核对、重建一致性、七模块桌面/窄屏与键盘/移动交互、跨模块证据与关闭隔离实例）· ZCode GLM-5.4，2026-12-09

**状态**：**已完成并已验证（全部断言通过，0 产品失败，隔离三实例已关闭）**。等待 U-1 正式落单且 `/tmp/pigsy-joint-dist` 落盘后执行，未回退旧构建；离线源码重建逐文件 sha256 一致；`TAG=qc SNAP_SOURCE=worktree sh frontend/verification/joint/qc_run.sh` 总退出码 **0**：离线重建一致性 **3/3 通过**、HTTP **41/41 通过**、Chromium 浏览器 **66/66 通过**（含全部 17 项 U 标题与键盘/移动焦点断言，0 失败、0 U 依赖失败、0 受阻）。未改产品源码，未提交未推送。

**实际设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`；分支 `main`；HEAD `5ea134f`（`5ea134f0e735201b3cdbe04c5f2769249d51af5b`，`staged=0`、`ahead=0`，开工与收尾一致）；模型 `GLM-5.4`（`account:bigmodel-individual-coding-plan/GLM-5.4`）；思考强度按派工「高」（会话内无法机械读取实际档位，**未核实**）。仅改动 `frontend/verification/joint/`（脚本加固与 `qc-*` 证据）并追加本段；未动 `api/`、`pigsy_scout/`、`frontend/src/`、`configs/`、`fixtures/`、`data/`、共享 `frontend/dist` 与既有服务。实例、造数与离线重建均挂外联绊线（`*_PROXY=http://127.0.0.1:9`），三实例非回环 TCP=`none`，浏览器全程 2268 条请求 0 外联目标。

**开工前完成标准对照**

| # | 标准 | 结果 |
|---|---|---|
| ① | `/tmp/pigsy-joint-dist/index.html` 由 U 落盘且不早于最新 `frontend/src`，离线临时重建产物与 `/tmp/pigsy-joint-dist` 逐文件 sha256 一致，不改共享 `frontend/dist` | **已验证达成**：`R0-1..R0-3` 3/3 通过（`src 00:43:59` ≤ `dist 00:45:22`；5 文件清单 `4ba2ebcf…` `diff -u` 为空；共享 dist `9658e209…` 前后一致） |
| ② | 正式执行 `TAG=qc SNAP_SOURCE=worktree` 隔离三实例（8876 W / 8877 R / 8878 D）HTTP 与浏览器（桌面 1280 + 窄屏 390 + 键盘/移动菜单）联验，产出指纹、日志与截图 | **已验证达成**：总退出码 0；HTTP 41/41、浏览器 66/66、证据 25 文件 + 9 张截图（`shots/qc/*.png`） |
| ③ | 结束后 8876/8877/8878 0 监听、无 `pigsy-qc` 残留进程，受保护库与共享 `frontend/dist` 前后指纹一致，`git diff --cached --quiet` 退出 0 且未提交推送，追加本单 | **已验证达成**：三端口 `lsof` 退出 1（0 监听）、`ps` 无 `pigsy-qc`、隔离前后报告除时间戳外逐行一致、`staged=0 ahead=0` |

**相对 Q-C1 的脚本加固（仅 `frontend/verification/joint/`）**

- `qc_instance.sh`（`51455e21…`）：`SNAP_SOURCE=worktree` 下缺失 `$DIST_SRC/index.html` 直接退出 2，禁止静默回退旧基线或共享 dist；新增 `verify-rebuild` 子命令，在隔离目录 `/tmp/pigsy-qc/rebuild-dist` 离线执行 `vite build --emptyOutDir` 并与 `/tmp/pigsy-joint-dist` 逐文件比对 sha256，同时校核共享 `frontend/dist` 未变。
- `qc_run.sh`（`6c60171e…`）：正式段 `all` 编排加入 `verify-rebuild` 步骤，结束仍无条件执行 `stop` 与 `isolation after`。
- `qc_browser.mjs`（`9d219908…`）：补齐 3 项断言并收紧 2 项现有断言——窄屏菜单升级为真实键盘 focus+Enter 打开/回车导航并断言 `!focusIsMenuBtn`（`B2-3`/`B2-5`/`K2-1`/`K2-2`），新增点击菜单项不夺回焦点（`K2-3`）、项目详情标题区分且各详情/抽屉不拼业务名称或 ID（`T1-7`）、列表点行开抽屉同路径 search 变化不抢焦点且 Esc 关闭（`K1-7`），以及 P1 抽屉逐项核对 `baseline.missing_items` 文案（`B8-4采购`）。

**验证命令与结果**（全部为隔离离线合成与录制回放样本，零真实运营数据、零外联）

| 命令 | 退出码 | 通过 | 失败 | U 依赖失败 | 受阻 | 说明 |
|---|---:|---:|---:|---:|---:|---|
| `sh -n qc_instance.sh && sh -n qc_run.sh && python3 -B -m py_compile qc_http_verify.py && node --check qc_browser.mjs` | 0 | — | — | — | — | 脚本语法检查（`SYNTAX_OK`） |
| `shasum -a 256` 核对 U-1 3 个前端源码文件与 `/tmp/pigsy-joint-dist` 5 个构建文件 | 0 | — | — | — | — | 8 项 SHA-256 与 U-1 落单记录逐字节一致 |
| `TAG=qc SNAP_SOURCE=worktree sh frontend/verification/joint/qc_run.sh`（总编排） | **0** | — | — | — | — | `rebuild=0 verify-rebuild=0 instance-status=0 http=0 browser=0` |
| ↳ `verify-rebuild`（`qc-verify-rebuild.txt`） | 0 | 3 | 0 | — | 0 | 构建不早于源码；离线重建成功且共享 dist 不变；5 文件逐字节一致 |
| ↳ `http`（`qc-http.txt`） | 0 | 41 | 0 | — | 0 | 同版绑定 5、链路与一致性 26、演示/只读/管理边界 7、零副作用与无泄露 3 |
| ↳ `browser`（`qc-browser.txt`，`ego-browser nodejs` Chromium，桌面 1280 + 窄屏 390） | 0 | 66 | 0 | 0 | 0 | 含标题 7 项（`T1-1..T1-7`）与键盘/移动焦点 10 项（`K1-1..K1-7`、`K2-1..K2-3`）全通过 |
| `lsof -nP -iTCP:8876,8877,8878 -sTCP:LISTEN`；`ps aux \| grep pigsy-qc`；`diff -u qc-isolation-before.txt qc-isolation-after.txt` | — | — | — | — | — | 端口 0 监听（`lsof` exit 1）、0 残留进程（`grep` exit 1）、隔离前后仅时间戳行不同 |

**同版与指纹（`TAG=qc`，基线 `main 5ea134f` + U-1 前端）**

- 后端：`base-manifest` `f042df893d13ffe2…`（= 基线 `5ea134f`，`changed_count=0` on `api pigsy_scout configs fixtures`）；契约 `api/openapi.json` `d1f8ed87f7c28e26…`（36 路径 / 30 管理路径），W/R/D 三实例实服解析内容与快照一致。
- 前端源码：`qc-front-src-manifest.txt` `6c4091680f9ef3fd…`，`front-manifest-B` `3f9b1ccbc9434a30…`；U-1 三文件（`route-meta.ts` `86b8529c…`、`app-shell.tsx` `0a0ff590…`、`navigation-ux.test.tsx` `eebc3366…`）与 U-1 落单一致。
- 独立构建 `/tmp/pigsy-joint-dist`：`index.html` `2174136532cf…`、`assets/index-CF7lNCTe.js` `27e284268904…`、`assets/index-D6LLeVkm.css` `b7b93182fd57…`、`assets/boar-Be2jxIXl.png` `dbc7f1253c71…`、`icons.svg` `b45fa506195c…`；5 文件清单 `4ba2ebcfd6fc3c99…` 与离线重建产物 `qc-rebuild-dist-manifest.txt` 逐字节一致，且 W/R/D 三实例实服 `/app/` 及 JS/CSS 逐字节一致（未混用旧基线 `index-CBodjwyR.js` 或共享 `index-BfL1tfqH.js`）。
- 隔离核对：`qc-isolation-before.txt` 与 `qc-isolation-after.txt` 除首行时间戳外完全一致；既有 16 项系统/服务监听不变；共享 `frontend/dist` 5 文件一致（汇总 `9658e20907b0f4ab…`）；`data/` 与 `configs/` 下 287 个数据库类文件清单一致（`00037bdce97e1f62…`）。
- 证据位置：`frontend/verification/joint/qc-*.txt`、`qc-seed-*.{json,log}`、`qc-dist-manifest.txt`、`qc-rebuild-dist-manifest.txt`、截图 `frontend/verification/joint/shots/qc/*.png`（9 张）。

**核心实测结果摘要（七模块、键盘与移动操作、跨模块证据）**

1. **静态浏览器标题（`T1-1..T1-7` 7/7 通过）**：七入口标题分别为「工作概览 / 商机中心 / 探测管理 / 项目管理 / 资源中心 / 数据分析 / 系统设置 · Pigsy Scout」；Scout 详情为「探测详情 · Pigsy Scout」、项目详情为「项目详情 · Pigsy Scout」、未知页为「未找到该页面 · Pigsy Scout」；前进/后退还原准确、模式切换不改标题、筛选关键词与业务名称/ID 均不拼接进标题。
2. **键盘跨模块导航与焦点保护（`K1-1..K1-7` 7/7、`K2-1..K2-3` 3/3 通过）**：
   - 桌面：首次 Tab 落到「跳到主要内容」，回车聚焦 `main#main` 且下一次 Tab 进主内容首个交互项；键盘聚焦侧栏「商机中心 / 项目管理 / 系统设置」并回车切换，均落焦 `main#main` 且下一次 Tab 依次落到搜索框 /「全部」/「数据源」；筛选输入（`包装`）、深链抽屉、列表点击开抽屉（同路径 search 变化，Esc 可关闭）与新建数据源表单输入（`Q焦点`）均不抢焦点、不丢输入。
   - 窄屏 390：七模块收起侧栏显示「打开导航」且无横向溢出（`overflow <= 1`）；键盘回车打开 7 项菜单，Esc 等待 500ms（越过 200ms 退出过渡）后焦点回到 `button||打开导航`；键盘回车选「商机中心」或点击选「资源中心」后菜单关闭、模式保留，等待过渡结束后均未夺回焦点到打开按钮（`isMenuBtn=false`），焦点落到 `main#main` 且下一次 Tab 进入主内容。
3. **跨模块证据（采购 P1 + 博主 C1，全部通过）**：
   - 概览「待核实」→ 商机中心 `status=pending`（工作台源 15 = 接口 15）；采购样本 P1 抽屉显示标题、证据、收益结论「未通过粗排（不精算）」且 API `baseline.missing_items` 全部 **10/10** 缺项文案在页面逐项命中；博主样本 C1 抽屉显示标题、证据（34 条信号）与收益结论「可估算」。
   - 项目列表 → 已关闭项目详情 →「来源商机」回链商机抽屉（双向一致，总数 1 与分析页一致）；资源中心 → 供应商抽屉（总数 38 = 造数）→ 报价事件关联直达商机；探测列表「商机」→ 按 Scout 筛选商机（总数 10 = 接口 10）；分析页「核对已确认商机」下钻（总数 20 = 接口 20）及条目下钻开抽屉；设置页 `#section-schedules`「打开 Scout」→ Scout 详情 → 后退回设置页且保留 `mode=real`。
   - 边界与异常：W 标明可写且无 CSRF 写入 403 `csrf_required`；R 四页无可用写入按钮且七个管理接口 503；D 缺省演示无写入按钮、侧栏不带 `mode=real`、`?mode=real` 深链明确提示只读/未开放；未知路由与未知详情/抽屉 ID 均明确提示无崩溃。

**遗留项与既有缺口核对（均未改产品实现，供 Codex 终审裁定）**

- **Q-C1 遗留项销项情况**：原 #2（无标题逻辑）、#3（基线键盘与移动焦点缺陷）已随 U-1 修复并在真实 Chromium 全部验证通过；原 #7（P1 缺项未逐项核对页面文案）本轮已核对命中 10/10。
- **仍存在的既有产品/口径遗留项（基线 5ea134f 既有行为，非 U-1 引入）**：
  1. **跨源数字不一致**：概览/公开列表（冻结报告源）总数 105、`pending=98`、`passed=7`（而公开列表 `status=passed=0`）；商机中心管理列表（工作台源）总数 126、`pending=15`、`passed=73`、`verified=20`、`rejected=18`（`C1-2` / `B8-2` 事实行）。
  2. **未知 Scout 详情与编辑页缺一级标题**：`/scouts/no-such-scout` 与 `/scouts/no-such-scout/edit` 无 `<h1>`，仅以 `role=alert` 呈现 404 提示（`B7-2` 事实行）。
  3. **只读实例 R 探测页文案自相矛盾**：开头仍写「读写管理工作台。」，后文才说明写入已禁用（`B6-2` 事实行）。
  4. **分析页条目下钻来自冻结报告源**：条目 ID（如 `m8-a6-synth-04a7499aa91f`）在工作台管理接口不可解析，抽屉以「真实数据 · 只读视图」展示（`B8-12` 事实行）。
  5. **目视截图发现的两条非阻塞观察**：① 未知页 `/app/no-such-page?mode=real` 右上角状态胶囊显示「真实数据 · API 读取中」（见 `shots/qc/w-not-found.png`）；② `qc_browser.mjs` 沿用 Q-C1 的两处截图时机，导致 `w-desktop-overview.png` 实际拍在七页循环末尾的 `/settings`、`r-settings-readonly.png` 实际拍在 R 四页循环末尾的 `/projects`（属脚本命名偏差，非产品缺陷，如实注明以免终审误读）。

**初见审查（反驳与回应）与确信度**

1. *反驳：「离线重建与 `/tmp/pigsy-joint-dist` 逐字节一致，会不会是重建悄悄复用了缓存或碰到了共享 `frontend/dist`？」*
   - **回应**：`verify-rebuild` 指定 `--outDir /tmp/pigsy-qc/rebuild-dist --emptyOutDir` 并在重建前后分别对共享 `frontend/dist` 5 文件求汇总 sha256（均为 `9658e209…`）；重建清单 `4ba2ebcf…` 与 U-1 落单哈希及三实例实服 `/app/` 逐字节一致，且 `index-CF7lNCTe.js` 与旧基线 `index-CBodjwyR.js`、共享 `index-BfL1tfqH.js` 明显不同。确信度：**高**。
2. *反驳：「浏览器全程只读、未通过界面提交写入，且窄屏未跑全部深链和 `/settings?source=` 抽屉焦点，能算完成 Q 组要求吗？」*
   - **回应**：按 `UI2-JOINT.md` Q 组范围已实测七模块桌面/窄屏、标题、键盘/移动菜单过渡后焦点、深链/刷新/返回、溢出、演示/只读/管理边界、异常与双路径跨模块证据，HTTP 端补测了无 CSRF 拒写（403）、R 拒写（503）及零副作用探针；未覆盖项（界面表单提交写入、窄屏深链全链路、`/settings?source=` 抽屉焦点）已透明单列，是否需加测由 Codex 裁定。确信度：**中**。
3. *反驳：「Q2 修改了联验脚本，是否放宽了 Q-C1 断言？」*
   - **回应**：未放宽任何既有断言；仅禁止缺独立构建回退旧构建、新增 3 项离线重建一致性检查与 3 项浏览器断言（`K2-3`、`T1-7`、`K1-7`），并将窄屏打开/导航菜单改为真实键盘 focus+Enter，同时补核 P1 10 项缺项文案。改后通过语法检查并在单次完整 `qc_run.sh` 跑通产出同版证据。确信度：**高**。
