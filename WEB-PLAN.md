# Pigsy Scout 本地 Web 工作台实施计划

2026-12-02 · **Codex 最终验收通过。** [11 项开发任务](#开发任务与进度)全部完成，覆盖[第一版验收 A1–A6](V1-ACCEPTANCE.md)及实施、交付、维护扩展。ZCode 的 GLM-5.4 完成实现和验证，思考强度为低。工作台当前交付在本地工作区。现有 CLI 的代码基线为 `22798df`，本地交接文档提交为 `e85873d`。

独立验收于北京时间 01:33:52 完成。Python 3.11.15 与 3.14.7 依次运行完整测试，各通过 455 项，零失败、零错误、零跳过。101 个源码、配置、样例和测试文件在回归前后的 SHA-256 清单完全一致，总指纹为 `e99297846c19ca0c28c236035f90d58de6c0d241b68d611b0a027a434d310131`。最终浏览器回放使用隔离数据库，外部请求为 0。此前第四轮的一次公开接口读取和随后的模拟反馈留在独立测试库，已从运营结果中排除。[独立验收报告](data/web-integration/report.json) · [双版本回归收据](data/web-integration/final/accepted/regress-summary.txt)

在项目根目录运行 `python3 -m pigsy_scout web`，浏览器打开 [Scout 列表](http://127.0.0.1:8765/scouts)。体验样本时使用 `python3 -m pigsy_scout web --replay`。两种启动方式分别使用 `data/workbench.sqlite` 和 `data/workbench-replay.sqlite`。顶部可切换「探测流程」「数据源」「批次记录」。

### 本次交付如何核对

| 入口 | 可核对的结果 | 本机证据 |
|---|---|---|
| [打开已启动的免登录演示](http://127.0.0.1:8766/scouts) | 一个可编辑的录制样例 Scout，近 30 天发现 10 条、有效 0 条、通过验证 0 条。演示服务使用独立数据库。 | [启动参数和复验时间](data/web-ui/DEMO-ENTRY.txt) |
| 来源与批次 | Find a Tender 真实窗口取得 10 条记录，10 条原文校验一致，全部待核实。真实论坛窗口取得 2 帖，命中 0 帖。两个并发 Scout 的合成回放各自保留 2 条命中和对应原文。 | [真实采购](data/web-w2/20-real-receipt-final.json) · [真实论坛](data/forum-pilot/fixed-window-runs.jsonl) · [论坛回放](data/web-integration/tmp-final-forum2/forum.json) |
| 估算、验证与交付 | 采购样例起订量从 100 改至 260 时净收益由 1,062 降至 −858 美元。另一次模拟交付中，运费多 200 美元、人工多 3 小时，合计使收益少 219.50 美元。博主首批与补货各有自己的估算和实际记录。 | [采购与博主浏览器记录](data/web-integration/tmp-final-replay2/smoke.json) |
| 冻结批次与后续运营 | 原有两个真实采购批次分别有 3 条和 20 条线索。北京时间 2026-12-15 13:41:38 起，两批都能完成 14 天买家需求确认率复盘。 | [成熟批次复算命令](HANDOFF.md) |

## 首版要跑通的工作

运营人员打开本机浏览器，新建一个 Scout，选择可用来源，预览将采集的内容，保存配置并发起运行。从发现的商机打开原始证据，判断要不要核实；对值得跟进的商机选择收益模型，调整一个关键假设，比较两次估算，决定询价、做 Demo、补证据或停止跟进。

首版采用免登录的本地 Web、监听回环地址的 Python 服务和本机 SQLite。浏览器负责配置和查看，本机服务负责授权检查、运行任务和计算收益。关掉标签页后，已启动的任务在服务运行期间继续。桌面安装包、团队账号和远程部署留待有相应使用场景时再排期。

| 页面入口 | 操作与数据 |
|---|---|
| 探测流程 | 首页展示统计面板和 Scout 列表。新增、查看、编辑共用阶段布局。每个 Scout 有跨版本稳定的标识，修改已用配置时生成新版本。保存配置和运行是两个独立动作。 |
| 数据源 | 管理来源、连接方式、授权对象、允许的数据及用途、访问频率上限、连接状态和最近采集结果。同一连接可供用途相符的多个 Scout 复用。凭据由本机服务保管，页面和运行记录只保存引用。 |
| 批次记录 | 展示运行状态、来源和配置版本，以及入池、去重、淘汰、待核实的明细。逐条打开证据、筛选理由和商机详情。标明真实接入、录制回放、模拟输入或反馈。 |
| 商机详情 | 从首页数字或批次明细进入，查看买家、需求、标段、证据、收益评估和验证记录。实施后的交付、维护和实际收益也归属于这一项商机。 |

视觉沿用[探测流程总览](design/scout-overview-v3.png)、[流程编辑](design/scout-editor-v3.png)、[数据源](design/scout-data-sources-v2.png)和[小野猪标志](design/pigsy-scout-boar.png)。三个顶级入口共用同一导航；设计稿中的数字只作示例。

## 路径 B 按条件发现博主

2026-12-03 登记，对应 A1、A2、A3。文件筛选及 Web 流程已通过模拟验收，真实平台联验待授权。路径 B 支持博主发现导出，也保留原有授权需求运营文件入口。[数据源选择](pigsy_scout/webviews.py) · [工作台运行逻辑](pigsy_scout/workbench.py)

入口为「新增或编辑 Scout → 路径 B → 数据源」。运营选择平台、数据来源及筛选条件，预览命中的账号、命中理由和缺失字段，再保存配置。候选博主按平台账号 ID 去重。受众求购或 DIY 证据仍沿用现有需求评估流程；仅命中博主画像时计入发现的账号。

| 筛选条件 | 字段口径 |
|---|---|
| 博主类别、地区、国籍、性别 | 类别采用有出处的内容标签。博主所在地、受众主要地区、博主国籍分别记录。国籍和博主性别只使用本人披露且获准用于筛选的字段；受众性别分布单独列示。 |
| 粉丝数、粉丝增长速度 | 支持粉丝数区间及指定窗口的净增人数、增长率。优先保留来源口径；自行计算须使用同一平台、同一账号、允许留存的可比快照。增长率为净增人数除以期初粉丝数。缺任一端或期初为零时，增长率显示未知。 |
| 活跃粉丝数 | 例如近 30 天至少互动一次的去重粉丝人数。记录来源、时间窗、活跃动作和是否限已关注账号。若只有互动率、观看次数或互动账号总数，则以原指标提供可选筛选，将活跃粉丝数标为不可用。 |

**实施顺序。** 先用一份获准使用的导出文件验证筛选流程。平台候选为 YouTube、TikTok、Instagram。三个平台均有面向品牌的博主发现入口。逐个平台核对可用账号范围、支持字段、程序化查询或导出权限及允许用途，选第一个具备所需授权的平台做生产联验。[YouTube Creator Partnerships](https://support.google.com/google-ads/answer/16901401?hl=en) · [TikTok One](https://ads.tiktok.com/resources/help/article/how-to-find-creators-who-work-with-tiktok-one?lang=en) · [Instagram Creator Marketplace](https://about.fb.com/news/2024/02/creator-marketplace-for-brands-and-creators-to-collaborate-on-instagram/)

**验收。** 从新建页配置「DIY、博主所在地美国、粉丝 1 万至 10 万、近 30 天增长率至少 5%」，保存并重新打开，预览和正式运行在相同输入下得到相同账号。用命中、边界值、未命中、缺字段和无授权样本核对结果。缺少必选条件值的账号单列待核实，来源不提供的条件在配置时说明。编辑阈值可追溯命中差异；重复运行不增加独立账号或买家确认数。回放和真实来源分别记验收结果。

### 从路径 B 页面查询 YouTube（2026-12-03）

负责人为 ZCode 中的 GLM-5.4，Codex 复核。基线 `6605251`。数据来自 YouTube Data API v3 的公开视频搜索及频道信息；运营备注属于本地数据。

**Codex 验收通过（A1、A2、A3、A5 的本次范围）。** 页面支持查询预览、保存和编辑、运行、候选视频证据及人工标记回读。命中与标记产生的商机和买家确认均为 0。已复核最终 9 个实现文件、2 个测试文件的 SHA-256 与测试前后清单一致。全量首次运行 729 项，728 项通过，既有英国采购接口因 TLS 连接中断报错。原失败用例在相同修订单独重跑通过，退出码 0。

12 月 3 日北京时间 13:57，在本机 [新增路径 B Scout](http://127.0.0.1:8906/scouts/new?path_type=creator) 所用的联验实例上，两组均按频道公开国家 US、公开订阅数 10,000–100,000 查询两页。下表是最终修订重新联网的结果。每组新查询各发出四次请求，随后复算均使用原快照，未新增请求。逐频道核对后，每组复算的账号集合及每个账号的判定均与原运行一致。

| 方向 | 联网批次 / 同输入复算 | 视频 | 去重频道 | 命中 | 待核实 | 排除 |
|---|---|---:|---:|---:|---:|---:|
| 木工夹具 | [联网](http://127.0.0.1:8906/runs/run-0e929c44bb) / [复算](http://127.0.0.1:8906/runs/run-6ddc0a433f) | 100 | 63 | 10 | 3 | 50 |
| 桌面收纳 | [联网](http://127.0.0.1:8906/runs/run-ae2c373728) / [复算](http://127.0.0.1:8906/runs/run-b42806ed5a) | 100 | 67 | 2 | 5 | 60 |

| 任务 | 入口与验收 |
|---|---|
| A1、A3 配置及查询 | 在正常「新增 Scout → 路径 B」选择 YouTube，填写关键词、频道公开国家及订阅数上下限，预览、保存、重开编辑和运行。展示查询时间、视频数、独立频道数、按条件排除与待核实数量、名单及逐项理由。缺失频道国家或隐藏订阅数时给出对应缺项。 |
| A2、A5 候选复核 | 每个候选关联实际命中的 YouTube 视频。运营可标为值得跟进并填写理由，重开后可见。同一份输入重跑，名单、独立账号数和商机数一致。新查询记录时间、条件及差异。画像和标记均不产生确认或商机。 |
| 双方向真实联验 | 通过普通新建页分别查询木工夹具和桌面收纳，以 US 与订阅 1 万至 10 万为起点。记录两批配置、实际查询与分项计数、同输入复算、视频依据和标记理由回读。区分线上 HTTP、回放、模拟与实际浏览器步骤。 |

实现沿用既有数据源权限、回放隔离及 API 使用期限。凭据仅由服务端读取；用户提供的本机文件用于本轮配置。导出文件来源及历史版本仍可使用。GLM 在本节填写设置、改动、验收证据、修订指纹和遗留项。Codex 在此签收或退回。

**第二轮复核记录。** 普通入口的授权用途和编辑基准版本已接通。终验核对以下剩余行为。

- 页面按原运行 ID 取回 Scout、版本、快照与原指纹，按原输入重跑必须可以在本地完成；缺少或冲突的引用应返回明确提示。新查询和标记同样核对来源与实际运行。
- 版本详情按文本展示关键词。汇总展示缺失及隐藏订阅数，并解释条件可重叠。
- 比较到期批次时保留可比汇总，原始名单已清理则说明明细无法比较。跟进理由按记录所属来源判断可见性。

#### 实施与阶段性验证记录（GLM-5.4 · 低思考强度，2026-12-03）

- **执行环境与设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 `6605251`（未提交、未推送），模型 `GLM-5.4`，思考强度 `低`。
- **代码改动与文件指纹（SHA-256 前 8 位）**：
  - 新增 `pigsy_scout/youtube_discovery.py`（`2b9d0d26`）：YouTube Data API v3 公开只读连接器（`youtube_public_api` / `youtube_data_api`），固定官方 `https://www.googleapis.com/youtube/v3` 端点、禁重定向、仅以 `X-Goog-Api-Key` 请求头发送服务端只读密钥并脱敏异常、区分网络/HTTP 失败与合法空结果、三态筛选评估（命中/待核实/排除，缺失频道国家与隐藏订阅数单列待核实）、30 天 TTL 到期清理。
  - 新增 `pigsy_scout/youtube_discovery_ui.py`（`c411c934`）：原生路径 B 表单区块、预览（含超 50 条截断提示、`source_purpose` 用途门禁、缺失/隐藏订阅及分项可重叠说明）、`base_version_id` 归属保留、历史运行页 `_post_rerun`/`_post_requery` 严格从服务端按隐藏 `run_id` 读取原 run/version/snapshot+sha（空快照拒绝回退联网）、视频依据展示与带 `run_id` 的持久人工标记表单（空理由等校验失败返 HTTP 400 回显）。
  - 修改 `pigsy_scout/config.py`（`d80f5ec1`）、`pigsy_scout/workbench.py`（后端专项维护）、`pigsy_scout/webviews.py`（`20266c68`，含 `filters_summary` 转义）、`pigsy_scout/web.py`（`71a61197`）、`pigsy_scout/cli.py`（`c7859a38`）、`pigsy_scout/webstatic/app.js`（`2ad4374f`，含 YT/运营文件互切同步 `source_operator_file`）。
  - 新增 `tests/test_youtube_discovery.py`（`0af4963a`）：12 项全合成测试（不含真实 YouTube 原始数据）。
- **自动化验证（模拟/单元测试）**：
  - 专项：`python3 -m unittest tests/test_youtube_discovery.py -v` → **12 / 12 通过**（exit 0）。
  - 全量：`python3 -m unittest discover -s tests` → **710 / 710 通过**（exit 0，310.9s；UI 最终返工后已重跑专项 12/12 通过）。
  - 最终修订真实浏览器复验（端口 `8906`）：重启加载最终代码后，对 `run-0003b21818` 点击「用同一份数据重跑」生成 `run-2f75d554eb`（复用 `ytsnap-c55e1a6844`，100 视频 → 69 独立频道，命中 1 / 待核实 5 / 排除 63，摘要显示 `缺失订阅` 与 `分项可重叠`）；真实表单提交空理由标「值得跟进」返回 400 错误提示页（不 500）。
- **双方向真实浏览器联验（非 `--replay` 隔离本地 Web，端口 `8906`，不替换 `8892`/`8897`）**：
  - 受控可打开验收入口：[http://127.0.0.1:8906/scouts](http://127.0.0.1:8906/scouts)（独立临时库 `/private/tmp/pigsy-yt-live-8906/workbench.sqlite`，未进入 Git；8892/8897 保持原样运行）。
  - **方向 1（木工夹具）**：`scout-22ab5347fe`（关键词 `DIY woodworking jig`、频道公开国家 `US`、订阅 `10,000–100,000`、2 页）。
    - 浏览器预览（`2026-12-03T05:40:38Z`）：100 条视频 → 59 独立频道（去重 41），命中 9 / 待核实 2（缺国家 7 / 隐藏订阅 0）/ 排除 48（国家不符 20 / 订阅不符 40），截断提示显示正常。
    - 首次运行 `run-0eef3f63a5`（`ytsnap-a4aee1579c`，`2026-12-03T05:41:25Z`，到期 `2027-01-02T05:41:25Z`）：100 视频 → 64 独立频道，命中 11 / 待核实 3 / 排除 50。
    - 同数据重跑 `run-e4839e45d9`：复用 `ytsnap-a4aee1579c`，100 视频 → 64 独立频道，命中 11 / 待核实 3 / 排除 50（与首次运行完全一致，未二次调用 API）。
    - 重新查询 `run-4e86282816`（新快照 `ytsnap-34919942aa`，`2026-12-03T05:41:34Z`）：100 视频 → 56 独立频道，命中 8 / 待核实 3 / 排除 45。
    - 人工标记回读：首个命中频道关联 2 条实际命中 YouTube 视频，标为「值得跟进」并填写结合视频的理由（注明仅操作验收备注、未联系），重开页面回读通过。
  - **方向 2（桌面收纳）**：`scout-8d8be28b26`（关键词 `DIY desk organizer`、频道公开国家 `US`、订阅 `10,000–100,000`、2 页）。
    - 浏览器切源验证：切到 YouTube 启用输入、切回导出源禁用输入、再切回 YouTube 启用。
    - 首次运行 `run-d4c5ece0eb`（`ytsnap-77cc52ff25`，`2026-12-03T05:42:50Z`，到期 `2027-01-02T05:42:50Z`）：100 视频 → 67 独立频道，命中 2 / 待核实 4（缺国家 11 / 隐藏订阅 0）/ 排除 61（国家不符 46 / 订阅不符 50）。
    - 同数据重跑 `run-59de093f5e`：复用 `ytsnap-77cc52ff25`，100 视频 → 67 独立频道，命中 2 / 待核实 4 / 排除 61（完全一致）。
    - 重新查询 `run-0003b21818`（新快照 `ytsnap-c55e1a6844`，`2026-12-03T05:43:30Z`）：100 视频 → 69 独立频道，命中 1 / 待核实 5（缺国家 13 / 隐藏订阅 0）/ 排除 63（国家不符 44 / 订阅不符 50）。
    - 人工标记回读：首个命中频道关联 1 条实际命中 YouTube 视频，标为「值得跟进」并填写理由（注明仅操作验收备注、未联系），重开页面回读通过。
  - **无敏感数据收据汇总**：隔离库共 2 个 Scout、6 次运行、4 份快照、2 条本地人工标记；所有画像命中与标记均不产生需求商机或买家确认；本记录与测试/Git 均不含真实频道 ID、昵称、链接或 API 密钥。
- 快照归属、到期与逐请求授权的验证见下方后端专项，最终结论见本节开头。

#### 最终联合验收（冻结修订 · GLM-5.4 低，2026-12-03）

- **冻结修订文件指纹（运行前后 `diff` 完全一致，SHA-256）**：
  - `pigsy_scout/youtube_discovery.py`：`658ad1d80139808988c270d8e589a38c0ba29e6fc250bf01916f5005ba76fa19`
  - `pigsy_scout/youtube_discovery_ui.py`：`c411c934bd8eced769cd941ec199f06027c91eca1c22184d0378b4bd932741a6`
  - `pigsy_scout/config.py`：`d80f5ec1f0a9bb2e93e90c5a4d551604217de42424c1ae397647a1499f9b9f1b`
  - `pigsy_scout/workbench.py`：`81dad64119f6267a9d08606638b49eef1faa4eb6e1027311515e735eb009ecc0`
  - `pigsy_scout/webviews.py`：`20266c68619d27fd4cecdd48bea80135eb24df7db67f5ab93981cb9807678b6b`
  - `pigsy_scout/web.py`：`71a611976cb4bc016fa6ff939053a51deaefd61300de436864b5b2f8165215ac`
  - `pigsy_scout/cli.py`：`c7859a3851ace94ea1c390d1096deeb0230882aa179a594f187458af0a8bc216`
  - `pigsy_scout/webfollow.py`：`e01dbab1ace9bb34d4d5d2e85f8a527fb5ade95238336139f39eb2fc7e3b57ee`
  - `pigsy_scout/webstatic/app.js`：`2ad4374fc6e0e0ae206d47c4e107faf36d0355bc8bf37e4309ca84333f0ce470`
  - `tests/test_youtube_discovery.py`：`0af4963a9d81bd8e3e8a0e4c34df4cd3f10bb4ad3bbff7a8c0b6a09cdfcadb3a`
  - `tests/test_youtube_guardrails.py`：`e4202fdf8218f630990b87061dcc3a78320e67bd2fa724d128809033af886edf`
- **全量回归与单项复跑（保留两份日志，原样记录）**：
  - 首次全量：`python3 -m unittest discover -s tests` → `Ran 729 tests in 332.944s`，`FAILED (errors=1)`，exit `1`；唯一 ERROR 为既有 Find a Tender 官网瞬时 TLS EOF（`tests.test_web_integration.ReplayOnlyGuarantee.test_auto_fallback_without_explicit_replay_keeps_real_sources_configurable`），日志：`/tmp/pigsy-yt-live-8906/full-regress-final.log`。
  - 原失败用例单项复跑：`python3 -m unittest -v tests.test_web_integration.ReplayOnlyGuarantee.test_auto_fallback_without_explicit_replay_keeps_real_sources_configurable` → `Ran 1 test in 2.894s`，**`OK`**，exit `0`；日志：`/tmp/pigsy-yt-live-8906/full-regress-rerun-single.log`。
- **8906 最终修订双 Scout 真实浏览器联验（[http://127.0.0.1:8906/scouts](http://127.0.0.1:8906/scouts)，保留运行，未触碰 `8892`/`8897`）**：
  - **木工夹具（`scout-22ab5347fe`）**：
    - 重新查询 `run-0e929c44bb`：快照 `ytsnap-f6f7c9112c`（**请求上游**，`2026-12-03T05:57:40Z`，到期 `2027-01-02T05:57:40Z`），100 视频 → 63 独立频道，命中 `10` / 待核实 `3`（缺国家 9 / 隐藏订阅 0 / 缺失订阅 0）/ 排除 `50`（国家不符 21 / 订阅不符 41；分项可重叠）。
    - 锁定同一快照重跑 `run-6ddc0a433f`：复用 `ytsnap-f6f7c9112c`（**未请求上游**），100 视频 → 63 独立频道，命中 `10` / 待核实 `3` / 排除 `50`（两次统计完全一致）；标「值得跟进」并填写理由后跨页面重开回读通过。
  - **桌面收纳（`scout-8d8be28b26`）**：
    - 重新查询 `run-ae2c373728`：快照 `ytsnap-16394d6e04`（**请求上游**，`2026-12-03T05:57:51Z`，到期 `2027-01-02T05:57:51Z`），100 视频 → 67 独立频道，命中 `2` / 待核实 `5`（缺国家 13 / 隐藏订阅 0 / 缺失订阅 0）/ 排除 `60`（国家不符 41 / 订阅不符 47；分项可重叠）。
    - 锁定同一快照重跑 `run-b42806ed5a`：复用 `ytsnap-16394d6e04`（**未请求上游**），100 视频 → 67 独立频道，命中 `2` / 待核实 `5` / 排除 `60`（两次统计完全一致）；跨会话「值得跟进」理由回读通过。
  - **运营总览 `/overview?mode=operational`**：Scout 总数 `2`、活跃 Scout `2`、发现商机 `0`、有效商机 `0`、通过验证 `0`（画像命中与人工标记均不产生需求商机或买家确认，未对外联系）。

#### YouTube 后端专项返工（GLM-5.4 · 低思考强度，2026-12-03）

**设置**　`/Volumes/ExternalSD/projects/pigsy-scout`，`main`，基线 `6605251`，未提交未推送。只改 `pigsy_scout/workbench.py`、`youtube_discovery.py`、`webfollow.py`，新增 `tests/test_youtube_guardrails.py`；全部为细粒度插入，保留主线并行修改。零真实 API 请求。

**完成标准**　`python3 -W error::ResourceWarning -m unittest tests.test_youtube_guardrails tests.test_youtube_discovery tests.test_creator_discovery_workbench tests.test_creator_discovery_permissions tests.test_workbench tests.test_webfollow` 退出码 0，且每个专项用例对应下列一项具体缺陷。

**改动**
1. 回放与漏斗：`youtube_public_api` 在 `source_is_recorded` 固定为 False，预览 / 运行 / 重试在联网前以 `replay_only_mode` 阻断。`webfollow.py` 首页漏斗、批次报告、开验证任务按 `profile_only`（连接器或条目标记）排除，不再只认导出连接器；`_scout_profile_stats` 同时统计 YouTube 运行。
2. 逐请求门禁：`fetch_youtube_public` 每个真实 HTTP GET 前回调，重读来源、重查用途授权与回放门禁、原子扣 1 次限流；命中已存快照零扣费。来源创建与编辑共用同一校验：端点固定为官方地址，`config` 只允许 `platform=youtube`。
3. 快照绑定：显式与自动复用都核对 Scout、来源、关键词、页数、TTL 与 SHA-256，任一不符即失败并提示「重新查询 YouTube」，不回退联网。新快照在评估前即写入运行的 `input_ref` / `input_sha256`，`retry_run` 沿用原快照 id 与哈希。
4. 到期与撤权：到期后清空快照内容、历史运行明细与证据键；读取时再次投影。写锁持有者启动即清理，并按 `PIGSY_YOUTUBE_PURGE_INTERVAL_SECONDS`（默认 3600 秒）后台清理。撤权后历史运行返回阻断摘要，详情与对比不列明细。
5. 跟进标记：写入要求账号属于该 Scout 当前可见的成功运行；给出 `run_id` 时只认该次运行并绑定其来源。读取按（来源, 账号）判定可见性。
6. 第二轮复核项：`compare_runs` 遇到期批次返回 `roster_unavailable=True`，新增 / 减少 / 变化清单为空，仅保留计数差。过期运行涉及的累计计数返回 `None` 并说明原因，最新一次到期时同样为 `None`。`load_api_key` 拒绝多行或含非可见 ASCII 字符的密钥，只报格式，异常不带密钥内容。分页途中被限流或撤权时运行记为 `blocked`，`ingest_channel=blocked_mid_fetch`，摘要记录已发请求数。

**验证**（Python 3.14.7，属性：模拟 / 合成 opener，真实外网请求 0）

| 检查 | 命令 | 结果 |
|---|---|---|
| 专项 + 相邻回归 | 上方完成标准命令 | `Ran 139 tests … OK`，exit 0（其中 `test_youtube_guardrails` 19 项） |
| 页面套件（只读回归） | `python3 -W error::ResourceWarning -m unittest tests.test_web tests.test_web_integration tests.test_webviews` | `Ran 89 tests … OK` |
| 专项逐项 | `python3 -W error::ResourceWarning -m unittest -v tests.test_youtube_guardrails` | 19 / 19 OK |
| 跳过 | Python 3.11 | 本机无 `python3.11`，未跑 |
| 跳过 | 全量 discover、真实浏览器 | 按分工由主线执行 |

**指纹**（SHA-256 前 16 位，写入本节时）
`workbench.py` `81dad64119f6267a`；`youtube_discovery.py` `658ad1d801398089`；`webfollow.py` `e01dbab1ace9bb34`；`tests/test_youtube_guardrails.py` `e4202fdf8218f630`。

**交接给主线的接口**
- `compare_runs` 新增返回键 `roster_unavailable`、`unavailable_run_ids`；`profile_stats` 新增 `expired_runs`、`counts_unknown_reason`，`latest` 新增 `expired`。差异页与 Scout 详情需据此显示「名单不可比」「未知」。
- `save_creator_review_mark` 新增可选 `run_id`（UI 已传）。
- 条目 `matched_values` 新增 `subscribers_status`（`hidden` / `not_provided` / `available`）；`breakdown` 新增 `missing_subscribers`、`unavailable_subscribers`。
- 运行 `summary` 新增 `partial_stop`、`requests_sent`、`youtube_data_expired`；`source_requests` 现在按真实 GET 计数，不再是每次运行 1 次。

### 本次实施与复核

**Codex 签收（2026-12-03）。** 本地模拟版本通过。打开[路径 B 新建页](http://127.0.0.1:8897/scouts/new?path_type=creator)可切换来源、设置条件并预览，另有[已保存的示例 Scout](http://127.0.0.1:8897/scouts/scout-a5a70df375)。

| 复核项 | 签收依据 |
|---|---|
| 需求（Spec） | DIY、美国、1 万至 10 万粉丝及近 30 天增长率至少 5%。18 行去重为 17 个账号，5 个命中、6 个待核实、6 个排除。浏览器完成新建、切源、预览、保存、重开、运行、改阈值和版本对比。阈值从 5% 到 6% 再回到 5%，当批命中依次为 5、3、5，累计命中保持 5，画像新增商机为 0。[预览](data/path-b-discovery/e2e-8897/02-preview.json) · [收紧阈值](data/path-b-discovery/e2e-8897/07-detail-after-v2.json) · [放宽阈值](data/path-b-discovery/e2e-8897/08-detail-after-v3.json) |
| 规范与数据流（Standards） | 两项重点返工已复核。跨版本累计账号取历次可见命中并集。撤回用途或用于筛选的字段授权后，历史运行和对比页隐藏可反推出受限字段的账号与结果；重试读取冻结版本并重查当前权限。[浏览器撤权证据](data/path-b-discovery/e2e-8897/13-compare-and-detail-blocked.json) · [恢复记录](data/path-b-discovery/e2e-8897/15-restored.json) |
| 同修订运行 | GLM-5.4 执行最终全量 698 项，通过，退出码 0。开始和结束的文件清单摘要一致，SHA-256 前缀为 `460ece8770a2`。真实博主导出与平台在线查询按用户选择留待授权。[最终全量日志](data/path-b-discovery/full-regress-final.log) · [文件指纹](data/path-b-discovery/sha256-final.txt) |

计划基线为 `c5709b5`。ZCode 中的 GLM-5.4 实现并执行验证，Codex 复核同一修订的配置、数据流和验收记录。

| 顺序 | 交付内容 | 验收依据 |
|---|---|---|
| 1 · 授权文件与筛选 | 读取字段能力及来源，按平台账号去重，分别记录匹配、缺项与排除原因，兼容既有博主运营输入。 | A2、A3。检查区间边界、零基期、缺失授权及活跃粉丝口径。 |
| 2 · 配置到运行 | 在路径 B 的新增和编辑页设置条件并预览。保存版本后可重开并正式运行，查看当次账号和依据。 | A1、A2。用上方 DIY 场景对比预览与运行，改阈值后核对差异和漏斗计数。 |
| 3 · 平台联验 | 按允许的用途和字段，选择有可用授权的平台或导出进行实测。记录测试账号覆盖和获取时间。 | A1、A3。模拟、真实授权文件与平台在线调用分别记结论。缺授权时列出所需材料。 |

### 阶段交接 1 · 实现完成，页面取证与全量待续（GLM，2026-12-03，待 Codex 复核）

**设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，模型 GLM-5.4，思考强度低，基线 `main c5709b5`。未提交、未推送、未联系博主。会话按 60% 上限交接，本节由新会话续写。

**完成标准（机械判定）**：① `python3 -m unittest discover -s tests` exit 0；② 隔离实例真实页面完成 新建→切源→预览→保存→重开→运行→改版→重跑 并留 HTML/截图；③ 本节含同修订指纹、可访问链接与生产阻塞说明。

**已改动**（均为工作区，未提交）
- 新增 `pigsy_scout/creator_discovery.py`：合规导出文件解析、字段能力 × 来源权限脱敏、筛选评估、`平台:账号ID` 去重。
- 新增 `pigsy_scout/creator_discovery_ui.py`：筛选条件区块、原生预览端点（`POST /scouts/preview-creator`、`/scouts/<id>/preview-creator`，整份表单提交，按钮用 `formaction`）、演示入口 `GET /creator-discovery`（顶部导航「路径 B · 发现博主」）。
- `workbench.py`：新连接器 `creator_discovery`（接入方式 `creator_export_file`）、随库模拟源 `creator-discovery-simulated`、保存校验、采集前字段权限阻断、单次读取后冻结**脱敏**输入、历史运行读取时按当前授权重新投影、画像统计。
- `webviews.py` / `web.py` / `webfollow.py` / `config.py` / `webstatic/app.js`：路径 B 表单接入、数据源字段权限登记、回放默认来源排除、W4 不把画像命中计入商机、切源脚本。
- 样本 `fixtures/creator-discovery/simulated-youtube.json`（18 条模拟账号，含重复 1 条；全部为夹具构造）。

**已定口径（多轮 review 合并）**：增长窗口天数须等于起止间隔且以导出观察日为锚；来源直接报告的净增（可为负）可单独筛，增长率须有允许留存的可比快照两端且期初 > 0，来源报告的 rate_pct 不绕过；`comparable` 缺省按不可比；禁止留存的快照原数不冻结；活跃粉丝只认 `followers_only is True` 且 `deduplicated is True`，互动账号数走替代指标；待核实不计命中；受众性别分布只列示、权限独立；错误与日志不回显字段值；只能读数据源登记的文件；显式回放在任何持久化前拒绝 operational；预览与运行同一评估时点；重试不重读导出、按冻结输入 ∩ 当前授权再脱敏；`delay` 后重读数据源；撤权后历史运行详情重新投影；画像带来的商机为 0（发现数只认命中）。

**平台官方核实（find-docs，子代理读官方页；未做任何登录或凭据操作）**
- YouTube Creator Partnerships（Google Ads 内，活跃账户可用，联系方式功能需分配与验证）：[功能与筛选项](https://support.google.com/google-ads/answer/16901401?hl=en)、[准入](https://support.google.com/google-ads/answer/15471603?hl=en)；程序化仅 Google Ads API `ContentCreatorInsightsService.GenerateCreatorInsights`（Beta、白名单、需数据合规审计）：[文档](https://developers.google.com/google-ads/api/docs/insights/creator-insights)。**列表导出：官方文档未见（待核）**。
- TikTok One Creator Marketplace（需企业认证）：[找博主与字段](https://ads.tiktok.com/resources/help/article/how-to-find-creators-who-work-with-tiktok-one?lang=en)；TikTok One API `GET /open_api/v1.3/tto/tcm/creator/discover/`（需开发者应用与合作伙伴经理审批）：[文档](https://business-api.tiktok.com/portal/docs?id=1825017307843585)；导出仅项目报表：[说明](https://ads.tiktok.com/resources/help/article/about-tiktok-one-campaign-reporting?lang=en)；数据只能用于 TikTok One 产品：[条款](https://ads.tiktok.com/resources/article/tiktok-one-terms-of-service?lang=en)。**博主检索结果导出：未见文档（待核）**。
- Instagram creator marketplace（Meta Business Suite，需支持地区与已验证商业资产）：[功能](https://www.facebook.com/business/help/409900697639125)、[资格](https://www.facebook.com/business/help/27735909062705411)、[使用限制](https://www.facebook.com/business/help/488723392994445)；Creator Discovery API `GET /{ig-user-id}/creator_marketplace_creators`（权限需高级访问审核）：[文档](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/creator-marketplace.md)。**导出仅见 CSV 上传，导出能力待核**。
- 以上子代理报告中的链接由其读取官方页得出，我未逐条复开；标「待核」的三项导出能力在新会话复核前不得作为生产依据。

**生产阻塞**：三个工作台库（只读查询来源名，未读 config_json 与密钥）均无 YouTube / TikTok / Instagram 数据源，项目内无平台导出文件，环境变量无相关凭据名。真实联验所需：平台品牌账号与企业认证、API 应用审批（白名单 / 合作伙伴经理 / 高级访问）、各字段（尤其本人披露的国籍性别、受众性别分布）允许用于筛选与留存的授权记录。当前只有模拟回放，不代表任何真实平台导出。

**已验证**
- 专项回归 62 项通过（`python3 -m unittest tests.test_creator_discovery tests.test_creator_discovery_permissions tests.test_creator_discovery_workbench` → `Ran 62 tests … OK`），分三个文件、每方法一个独立断言点；AST 检查无重复方法名、无无断言测试、无截断名：[收据](data/path-b-discovery/test-integrity.txt)。
- 上一轮全量曾因回放默认来源把新连接器算作采购来源而 3 项失败，已在 `web.py` 修正。修正后的全量在会话结束时跑完：`python3 -m unittest discover -s tests` → exit 0，`Ran 692 tests in 300.350s OK`，0 失败 0 错误（[日志](data/path-b-discovery/full-regress.log)、[退出码](data/path-b-discovery/full-regress.exit)）。该轮启动于 `app.js` 切源脚本与筛选控件标注补丁**之前**，这两处改动只有专项回归与 JS 语法检查覆盖，新会话须再跑一次全量。

**待做（新会话按序）**
1. 重跑全量并存证（覆盖切源脚本补丁）：`python3 -m unittest discover -s tests > data/path-b-discovery/full-regress.log 2>&1; echo "exit=$?" > data/path-b-discovery/full-regress.exit`。
2. 启动隔离实例（8893 已被另一 Python 进程占用，**勿动 8892**）：`python3 -m pigsy_scout web --port 8897 --replay --workbench-db data/path-b-discovery/workbench.sqlite`，从 `/scouts/new?path_type=creator` 普通入口操作（不经 preset）：选中「博主发现导出（模拟样本）」→ 切到「博主授权运营输入」再切回，核对筛选控件与权限提示随来源变化、已填名称与条件保留 → 预览 → 保存 → 重开 → 运行 → 改阈值存新版本 → 重跑与版本对比。需真实浏览器截图加只读 DOM 状态作证据（`app.js` 的切源脚本只做了语法检查，**尚未在浏览器里验证**）。
3. 在数据源页把模拟源的「受众性别分布」勾选为授权后重跑，核对详情页显示分布；撤回后核对历史运行不再显示。
4. 重算同修订指纹（`data/path-b-discovery/sha256-session1.txt` 为阶段指纹，总指纹前缀 `d4d3aa1eba10e83e`；后续再改文件须重算），写最终交付记录替换本小节的「待做」。
5. 已知小项：`_fmt_rate` 对浮点会显示 `5.0001%`（可接受，未改）；演示页的预填入口 `preset=diy-us` 只指向随库模拟源。

**下一条命令**：`cd /Volumes/ExternalSD/projects/pigsy-scout && cat data/path-b-discovery/full-regress.exit; tail -4 data/path-b-discovery/full-regress.log`

> 上方「待做」已由阶段交接 2 全部完成。`full-regress.log` / `full-regress.exit` 已被后续一次全量覆盖（698 项、1 个旧测试 error），不再是上节「已验证」所述的 692 项结果；最终结果以 `full-regress-final.*` 为准。

### 阶段交接 2 · 最终浏览器验收与两项关键复核（GLM，2026-12-03，模拟范围已签收）

**设置**：项目 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 `c5709b5`，模型 GLM-5.4，思考强度低。全部改动在工作区，**未提交、未推送、未外联、未读密钥、未自动创建博主商机**。8892 / 8893 两个既有实例全程未动。

**完成标准（机械判定）与结果**

| 标准 | 结果 |
|---|---|
| 最终修订 `python3 -m unittest discover -s tests` 退出码 0 | **通过**：`Ran 698 tests in 305.084s OK`，exit `0`。UTC `2026-12-02T18:45:46Z` 开始、`18:50:52Z` 结束，期间零实现修改（起止指纹 `diff_rc=0`）。[日志](data/path-b-discovery/full-regress-final.log) · [退出码](data/path-b-discovery/full-regress-final.exit) · [开始](data/path-b-discovery/full-regress-final.start.txt) · [结束](data/path-b-discovery/full-regress-final.end.txt) · [修订核对](data/path-b-discovery/sha256-final-revcheck.txt) |
| 专项回归 | `tests.test_creator_discovery` + `…_permissions` + `…_workbench` + `tests.test_webviews`：`Ran 86 tests … OK`，exit 0（[日志](data/path-b-discovery/targeted-regress.log)，早于最后一次只动测试的修订）。路径 B 专项 67 项（上一阶段 62 + 本阶段 5） |
| 同修订指纹 | 41 个文件逐一列名（[清单](data/path-b-discovery/final-files.txt)），非空（[sha256-final.txt](data/path-b-discovery/sha256-final.txt)），总指纹 `460ece8770a2bcf638003eaa1af1d7ee216c55d14aa800bfe7fb0794383e336f`。前缀与 Codex 在全量运行中实取的六个值一致：core `01c67849`、workbench `c40e89ee`、UI `1e183641`、webviews `337f88bd`、JS `0d0fe697`、test_workbench `025b1ed9` |
| 隔离实例真实浏览器全链路 | **通过**，见下表。证据 50 个文件在 `data/path-b-discovery/e2e-8897/` |

**指纹与日志的如实说明**
- 中途四次全量因修订变化或被我主动停止，均不作依据。其中 UTC `18:38:25–18:43:37` 的一次（[日志](data/path-b-discovery/full-regress.log)，exit `1`）是 `Ran 698 … FAILED (errors=1)`，失败项为旧测试 `test_webviews.py` 的 `test_custom_source_prefill_uses_selected_endpoint_not_builtin_fixture`：断言把 `data-endpoint` 紧跟 `data-source-kind` 的属性顺序写死，单独跑和按模块跑都通过，只在全量顺序下出错。**该次不是通过**。
- 那一次的起始指纹文件为空（zsh 下未加引号的变量不分词，`shasum` 收到一个不存在的路径）。起始指纹未留证；修订由 Codex 在运行中实取的六个前缀确认，并由最终一次的完整起止指纹复核。
- 修复只动测试：先取选中的 `<option>` 标签，再按属性读取 `data-source-kind`（仍断言为 `replay_file`）与 `data-endpoint`，保留「预填必须等于所选来源端点」的原意。产品代码未改，8897 上的服务与已取证的浏览器收据仍是同一份产品修订。失败的顺序依赖根因未单独定位——确信度**中**。

**可访问入口（服务运行中，隔离库 `data/path-b-discovery/workbench-8897.sqlite`，`--replay`）**

| 入口 | 链接 |
|---|---|
| 正常入口 | [新建 Scout（路径 B）](http://127.0.0.1:8897/scouts/new?path_type=creator) · [Scout 列表](http://127.0.0.1:8897/scouts) · [数据源页](http://127.0.0.1:8897/sources/creator-discovery-simulated) |
| 演示入口 | [路径 B · 发现博主](http://127.0.0.1:8897/creator-discovery)（顶部导航「路径 B · 发现博主」） |
| 已运行 Scout | [路径B DIY 美国博主发现验收](http://127.0.0.1:8897/scouts/scout-a5a70df375)（v1 / v2 / v3，5 次成功运行） · [路径B 传统受众需求（兼容）](http://127.0.0.1:8897/scouts/scout-5ed856fad5) |
| 结果 | [v1 · 5%](http://127.0.0.1:8897/runs/run-ff22860c82) · [v2 · 6%](http://127.0.0.1:8897/runs/run-a286d5083f) · [v3 · 降回 5%](http://127.0.0.1:8897/runs/run-7afdf059ac) · [对比 5%→6%](http://127.0.0.1:8897/runs/compare?run_a=run-ff22860c82&run_b=run-a286d5083f) · [对比 6%→5%](http://127.0.0.1:8897/runs/compare?run_a=run-a286d5083f&run_b=run-7afdf059ac) · [账号详情](http://127.0.0.1:8897/runs/run-7afdf059ac/items/youtube%3AUC-hit-01) · [传统运行](http://127.0.0.1:8897/runs/run-f7e9153077) |
| 重启 | `python3 -m pigsy_scout web --port 8897 --replay --workbench-db data/path-b-discovery/workbench-8897.sqlite`（[日志](data/path-b-discovery/server-8897.log)） |

**浏览器实测**（ZCode 内置浏览器，原生表单提交；从 `/scouts/new?path_type=creator` 普通入口手工填写，**未经 preset**）

| 步骤 | 读数 | 证据（`e2e-8897/`） |
|---|---|---|
| 切源 | 选「博主发现导出（模拟样本）」→「博主授权运营输入」→ 切回。切走时筛选控件与预览按钮全部禁用、来源提示显示、字段提示隐藏；切回后即时恢复，已填名称与 DIY / US / 1 万–10 万 / 5% 全部保留 | `01-switch-source-state.json` · `01-new-switch-back.png` |
| 预览 | 导出内 18 条，去重后 17，重复 1；**命中 5 / 待核实 6 / 排除 6**；表单值保留 | `02-preview.html/.json/.png` |
| 保存 → 重开 | 保存不触发采集；重开编辑页各条件与提交值一致 | `03-saved-detail.*` · `04-reopened-edit.*` |
| 正式运行 v1 | 已完成；通过 5 / 待核实 6 / 淘汰 6，与预览相同输入得到相同账号 | `05-run-v1.*` |
| 改阈值 6% → v2 重跑 | 通过 3 / 待核实 6 / 淘汰 8；详情「命中账号（本次 / 累计）3 / 5」 | `06-v2-saved.json` · `07-run-v2-6pct.*` · `07-detail-after-v2.json` |
| 反向降回 5% → v3 重跑 | 通过 5 / 待核实 6 / 淘汰 6；「5 / 5」「6 / 6」，两个边界账号在两处均计入历次命中 | `08-run-v3-5pct.*` · `08-detail-after-v3.*` |
| 版本对比 | 5%→6%：2 条结论变化（`UC-edge-low`、`UC-edge-high` 通过→淘汰），`passed 5→3`；6%→5% 反向对称 | `09-*` · `10-*` |
| 去重 | 同配置再跑一次：仍 5 / 6 / 6，累计命中与待核实不变 | `16-dedup-rerun.json` |
| 画像商机与确认 | 画像带来的商机 0；仅画像 Scout 存在时总览面板发现商机 0、有效 0、通过验证 0（模拟口径） | `16-overview-simulated.html` |
| 受众性别分布 | 授权后重跑，账号详情显示「女 62% / 男 35% / 其他 / 未说明 3%」；撤回后同一运行显示「未知」。此前未授权时的旧运行保持「未知」 | `11-*` · `12-*` · `13-item-after-revoke-audience_gender.html` |
| 筛选字段撤回 | 撤回「博主所在地」后，三次历史运行均返回授权阻断摘要，0 行，页面不含账号名与账号键；账号详情页 404；对比页返回阻断摘要、无配置与条目表；Scout 详情计数显示「—」 | `13-history-blocked.*` · `13-compare-blocked.html` |
| 用途撤回 | 恢复地区、撤回 `creator_scouting` 后同样全部阻断 | `14-purpose-withdrawn.*` |
| 恢复 | 勾回用途后历史明细恢复 17 行 | `15-restored.json` · `18-final-discovery-detail.*` |
| 传统受众需求路径 | 切到「博主授权运营输入」，筛选区块禁用；保存、启用、运行完成，读 `fixtures/m2/simulated-creator-base.json`，通过 4 / 待核实 1 / 阻断 1，无画像结论区块，该 Scout「发现商机 6」 | `17-legacy-*` |

**模拟源的当前状态（已恢复）**：与初始一致——类别、博主所在地、受众主要地区、粉丝数、粉丝增长、活跃粉丝、替代指标 7 项勾选；国籍、性别、受众性别分布 3 项未勾选；用途 `creator_scouting` 允许。取证中只改动过受众性别分布、博主所在地与用途三项，均已复原。

**本阶段实际改动（相对阶段交接 1）**
- `workbench.py`：`_scout_profile_stats` 区分「本次」（最近一次可见成功运行）与「累计」（历次按平台 + 账号 ID 并集）；历次命中优先，累计待核实、累计排除与之不重叠，累计命中数与 `_scout_discovered_count` 同源。`_decode_run` 不再镜像 `items_json` 等原始列。历史运行读取时：用途或数据源被撤回、或参与本次筛选的字段被撤回，整次运行返回授权阻断摘要（不列账号、姓名、命中与筛选条件，归档原件保留在库）；仅展示类字段撤回只移除该字段。`compare_runs` 遇受影响运行返回阻断摘要。`get_run_item` 对阻断运行报错。
- `creator_discovery_ui.py` / `webviews.py` / `app.js`：阻断摘要与「本次 / 累计」的呈现；切源提示始终渲染、由脚本切换显隐；顶部导航加入「路径 B · 发现博主」并挂载预览与演示路由。
- 浏览器取证中发现并修复的缺陷（均有回归）：① `creator_discovery_ui.register()` 从未被调用，预览端点与演示入口 404；② 演示入口 GET 处理器参数个数不符，500；③ 演示页 `<p>` 未闭合；④ 数据源详情页（授权与撤回的操作入口）在无表单回显时 500；⑤ 新建页把发现类来源的路径预填进「运营输入文件」框，切到另一来源再保存被拒。
- 测试：`test_creator_discovery_workbench.py` 新增 5 项（反向降阈值、正向升阈值、累计不重叠、撤权阻断与对比阻断、路由挂载）；`test_webviews.py` 新增真实 HTTP GET 回归 1 项并修正上述顺序写死的断言。

**边界与遗留（未实现，按约定只记录）**
- 全部为**模拟回放**（`data_class=simulated`，夹具构造），不代表任何真实平台导出；真实联验仍受限于阶段交接 1 所列的授权缺口。
- Scout 首次成功运行之前，详情页显示通用「发现商机 0」而不是画像计数条（此时没有可统计的运行）。
- 版本对比的「配置项变化」把整个筛选条件字典原样打印，可读性差，未改。
- 受众性别分布在授权之前产生的运行不会补显示，需授权后重跑——这是冻结口径的既定行为。
- 平台官方深链沿用阶段交接 1（由子代理读取官方页得出，本阶段未复开、未外联）。**三家的博主检索结果导出能力均未见可证官方文档，记为待核**，不得作为生产依据。

**初见审查**。多疑的读者会问：(1) 「累计命中取并集，会不会把后来被排除的账号也算命中？」——会，这是「历次命中」的定义，与发现数一致；本次计数另列，两者不混。(2) 「撤回一个筛选字段就阻断整次历史运行，是否过度？」——否则 `filters` 加逐账号结论可以反推出该字段的取值，这是需求指定的口径；只撤回展示类字段不受影响。(3) 「顺序依赖的失败没有定位根因，修测试算不算掩盖？」——断言改为按属性读取后仍严格要求选中来源是 `replay_file` 且端点正确，原意未弱化；根因未定位已如实标注。(4) 「698 项通过是否覆盖浏览器里的五个缺陷？」——①②③④ 有真实 HTTP 与渲染回归，⑤ 有预填断言，但没有端到端的「切源后保存」自动化用例，只有本次浏览器取证——确信度**中**。

## 实施顺序与验收

### W1 · 在浏览器中查看现有批次

**已通过 · A2、A5、A6 的读取部分。** 建立本地启动入口和共用导航，先用只读路径打开已冻结的采购批次。从批次到需求、标段和公告原文都能追溯。历史批次按冻结的成员及截止时间展示。

**验收**：在浏览器分别打开 ops-001 的 3 条线索和 ops-002 印刷终版 v2 的 20 条线索。Dundee 两个标段各有入口；第二批另列的 164 条全行业线索只用于采集诊断。12 月 1 日快照中的两项比率均显示「0/0，暂无数据」。在干净仓库中也能用已随代码交付的回放样本演示，页面明确标注来源。

### W2 · 配置 Scout、接入来源并后台运行

**已通过 · 依赖 W1 · A1、A2、A3。** 实现新增、详情、编辑草稿、保存新版本、启用和手动运行。运行记录绑定 Scout、配置版本、来源、采集窗口与输入。先接 Find a Tender 并保留原有筛选与重跑行为；采购分类和关键词的官方网页补查仍在页面标为人工步骤。博主定制路径继续支持已授权的运营输入文件。

论坛由数据源页维护名称、网址、RSS/API/网页方式、用途和频率上限；各 Scout 选择版块、关键词、窗口及运行频率，解析方式和去重逻辑由连接器负责。选择一个允许该用途且有稳定入口的真实论坛作为首个试点，提供「预览最近帖子」。已支持的格式可直接配置；新网页结构标「待适配」。Shopify、Amazon 首版列为候选平台；有明确店铺、用途和所需权限后，再单独实施平台连接器和授权。

**验收**：从页面创建 Scout 并运行，关闭页面后再打开，可看到同一次运行的进度或结果。复制旧版本、改变一个筛选条件并重跑，可定位结果差异；重复触发、中断重试均按已有证据键去重。论坛预览可打开帖子原文，正式运行保留命中依据，定时与手动运行共用频率限制；来源用途被禁止时阻断采集，缺少授权的来源说明原因。论坛试点若受来源可用性限制，单列受阻证据，采购链路继续交付。

### W3 · 按交易方式评估收益

**已通过 · 依赖 W2 · A3、A4。** Scout 在精排阶段指定默认模型；商机详情先说明谁付款、我们交付什么、按哪一批测算。运营可以根据实际交易方式改选兼容模型并记录原因。初版复用现有两套计算，Web 和 CLI 共用同一套公式。

| 模型 | 输入与决策 |
|---|---|
| 采购供货 | 用买家量和供方最低起订量确定实际采购量。按可售数量算收入，按实际采购量算采购和运费，再扣包装、税费、打样、人工等。多买的库存占用资金。 |
| 博主定制 | 用博主采购价和首批交付量算收入，扣生产、设计、打样、履约和人工等。补货单列情景。仅有粉丝求购时保留需求待验证状态。 |

每次估算保存模型版本、币种、周期、输入来源和计算时点。页面并列展示净收益区间、峰值资金占用及其回款假设、工时、ROI 和关键缺项。输入标明实报、历史或暂定；缺关键成本时展示待补字段和下一步核实动作。允许复制情景做试算，保留原始证据与原估算。收益可信度和买家确认状态分别展示。后续可按真实案例扩展自营零售、特许经营或服务撮合模型。

**验收**：用既有模拟采购样例将起订量从 100 提至 260，买家仍要 200 件。页面和 CLI 均应显示多出 60 件，基准净收益由 1,062 美元降至 −858 美元；两次结果均可复查。博主定制用首批与补货样例核对，一次性设计成本只计一次。再用真实运营记录展示关键输入缺失的情形，结论可以是「待核实」，不填虚构利润。[既有对照结果](M2.md)

### W4 · 验证商机，完成总览和批次复盘

**已通过 · 依赖 W2、W3 · A1、A5、A6。** 从商机详情打开询价或 Demo 任务，记录关系到该需求的买家确认、有效报价、买家推进、拒绝或超时。对外联系由运营人员决定。首页默认展示近 30 天，每个数字可打开构成它的记录。历史运行能核实 Scout 归属时补入映射；缺成功运行记录的旧批次保留为可查历史，活跃数只统计有成功运行证据的 Scout。

| 面板指标 | 统计口径 |
|---|---|
| Scout 总数 | 当前保存的独立 Scout 数，含草稿，同一 Scout 的多个版本计一次。 |
| 活跃 Scout | 所选期间内至少成功运行过一次的独立 Scout 数。 |
| 发现商机 | 期间首次入池的去重需求数。跨 Scout 汇总按需求归并，可查看各发现来源。 |
| 有效商机 | 上述需求中，截至统计时点已有合格买家确认的数量。 |
| 通过验证 | 上述已确认需求中，有有效报价且买家针对同一报价明确推进的数量，可查看报价与推进证据。 |

**验收**：用同一需求命中两个 Scout、重复报价、仅有供应商报价、买家超期推进四种情况核对明细。首页显示累计进展；批次复盘单独按冻结观察期和报价时限计算两项比率。买家超期推进可体现在首页，批次指标单列超期。用 A6 合成样例复现 5/100、5/10 和 2/5，再核对两份真实首日冻结快照。[批次命令和资料位置](HANDOFF.md)

**首版可用节点**：W1–W4 完成后，运营可独立完成「建 Scout → 运行 → 查证据 → 算收益 → 记录验证 → 看指标」，每一步都能回到当时使用的来源和配置。

### W5 · 从实施、交付到维护，回看实际收益

**已通过 · 依赖 W3、W4 · 属于 Web 新增验收，衔接 A5。** 流程编辑页配置交接要求，每条商机独立流转。验证通过后，由运营决定是否启动实施，记录双方确认的范围、负责人、计划交付日并引用当时的估算。交付时记录交付物、日期和验收结果。有后续服务或复购跟进时进入维护，记录责任人及下次跟进时间。交付后填实际收入、成本与工时，按同一币种、周期和成本口径对比实施前的估算。

**验收**：同一个 Scout 下，一条商机仍在验证，另一条已交付，Scout 可继续采集。打开已交付商机能追到验收凭据、当时采用的估算和实际差额，区分运费、数量、人工等差异。没有真实交付记录时，用明确标注的模拟事件走通流程。

## 执行与交接

### 开发任务与进度

**12 月 2 日凌晨交接**　已通过 W1.1、W1.2、W2.1、W3.1、W3.2。正式采购小窗取回 10 条授标公告，原文 10/10 核验；论坛真实试点 2 帖、0 命中。独立第五轮在空隔离库走通采购、博主、论坛和 W4/W5，真实网络请求 0，运营视角五项全 0；模拟商机实际与预计差 −219.50 美元，全部由运费和工时解释。此前第四轮误触发的 1 次真实公开 GET 和其模拟反馈仅在独立测试库，保留原收据。

ZCode 于同日 00:16 左右报告五小时用量达到上限，界面给出的重置点为北京时间 **01:15:04**。用户于约 00:29 通知额度已恢复，Codex 于 00:30 在原项目核实四个 GLM-5.4 低档会话已恢复工作。W2 主线继续关闭连接器级别的纯回放判定、运营博主文件与默认数据库隔离；论坛 worker 补两批同正文异标题的通用证据读取和双版本限频收据；W4/W5 worker 完成首页禁止来源零读取及交接历史最终验收；独立 QA 在相同修订串行回归两个 Python 版本，Codex 在本表逐项签收。该记录是进度停点，后续复核结果见本文件末尾。

下表是派工与 review 的索引。GLM 在本文件末尾按任务号追加交付结果及证据，Codex 在相同记录中写入复核结论。每个里程碑按上文定义验收。后续任务依赖的是表中列明的能力，外部来源受阻时可继续独立任务。

| 任务 | 前置 | 入口与交付 | worker 须演示的通过条件 | 当前状态 |
|---|---|---|---|---|
| W1.1 回放浏览 · A2/A5 | 既有 CLI | 本机 Web 启动、共用导航、无运营库时的已附样本 | 监听本机；从浏览器打开回放批次、成员、证据；重开仍能查到同一成员，标明回放类型 | 通过 |
| W1.2 冻结批次 · A2/A5/A6 | W1.1 | 批次详情和原始证据 | 核对 3 与 20 条、两个 Dundee 标段、两项 0/0；核对单条原文与冻结证据引用；原文缺失仍可读冻结结果；浏览前后历史库/快照一致 | 通过 |
| W2.1 Scout 管理 · A1 | W1 | 新建、查看、编辑、启用；采购和博主配置 | 重开后仍在，已运行版本继续可查，改一个筛选条件生成新版本，保存不触发采集 | 通过 |
| W2.2 来源与运行 · A1–A3 | W2.1 | 来源选择/预览、后台运行、批次状态与恢复 | 授权检查先于取数；关页重开仍是同一运行；录制输入重复触发或中断重试不重计；配置差异能解释筛选变化 | 通过 |
| W2.3 论坛试点 · A1–A3 | W2.2 | 选一个允许用途的论坛，来源配置、帖子预览、规则、手动与定时采集 | 原帖与命中理由可查；两次采集同帖去重；受限来源不取数；两种触发共同遵守频率上限；真实试点与回放分别记录 | 通过 |
| W3.1 采购情景 · A3/A4 | W2.1、W2.2 | 商机详情选模型、缺项清单、修改参数并保存情景 | 复现 1,062→−858 美元、余量 60，保留两次估算、来源和模型版本；真实线索缺成本时能解释为何待核实 | 通过 |
| W3.2 博主情景 · A3/A4 | W3.1 | 授权运营输入、博主采购价、首批与补货 | 对照 CLI 得到同一结果；首批与补货分别呈现，一次性费用不重复；仅有粉丝意向时显示 Demo 分支 | 通过 |
| W4.1 商机验证 · A1/A5 | W2.2、W3 | 验证任务、证据与事件时间线 | 完成一条询价、一条 Demo；未确认、拒绝、仅报价、有效报价加买家推进可区分，重复录入不重计 | 通过 |
| W4.2 首页与复盘 · A2/A6 | W4.1 | 五项面板及下钻、按批次冻结时点复算 | 两个 Scout 共用需求去重；失败运行不算活跃；核对 5/100、5/10、2/5 和零分母，超期推进归入正确报告 | 通过 |
| W5.1 商机交接 · 扩展 A5 | W3、W4.1 | 实施、交付、维护及凭据 | 同一 Scout 下两条商机独立推进；留存进入条件、负责人、验收和下次跟进 | 通过 |
| W5.2 收益复盘 · 扩展 A4/A5 | W5.1 | 实施时估算与交付实际差额 | 按同一币种与周期逐项还原数量、人工、运费差异；后续情景修改不影响当初采用的估算 | 通过 |

**首轮派工记录**：W1.1/W1.2 在同一 ZCode 新会话执行。Codex 已于 12 月 1 日在界面核对项目目录、GLM-5.4、低档；首次工作中读数为 44,987 / 1,000,000。worker 已开始读取必读文件。其余任务按依赖派发，修订和验证证据齐备后写 review 结果。

**12 月 2 日复核**　W2.3 第五轮的 7 项文件指纹一致，两个 Python 版本各通过 86 个论坛用例。同一帖子只改标题后，两个批次各自保留当时的标题和指纹。预览与详情已使用作者署名、主页与许可字段。W5.1 的隔离浏览器收据显示，同一 Scout 下的两条商机可分别停在报价和维护；交付驳回、整改、重新验收、历史交接与实际记录可回查。Codex 签收这两项。

**01:00 复核**　W4.1、W4.2、W5.2 已签收。旧博主记录只解析核过原始指纹的字节，证据入口读取异常保留缺项。撤回授权后，面板和下钻会按运行用途排除所涉记录。零工时却保留人工成本的输入会提示更正。正式入口回放完成了两条商机的验证与交付并核对实际收益。独立全量回归复现了两次运行同时首次写同一论坛帖的唯一键冲突，已重新打开 W2.3，原失败收据与后续修正分开保留。

**01:26 复核**　重新签收 W2.3。两个论坛 Scout 经网页原生表单保存为 v1，同时运行后均取得所选论坛的录制帖子，各自保留两条命中及冻结原文。首次登记和冻结成员已在同一数据库各自的写事务内完成。五个并发用例在两个解释器上各重复 30 次，累计 300 次通过。主线两版集成套件各通过 29 项。[两个首版运行](data/web-integration/tmp-final-forum2/forum.json) · [演示入口及重启方法](data/web-ui/DEMO-ENTRY.txt)

**W1 首轮过程审查**：初稿已落盘，Codex 退回以下问题，由同一 worker 修改并复验。干净仓库的演示应使用已经随库分发的样本；冻结运营材料留在本机。摘要与详情须同样校验原文指纹；商机定位须包含轮次、标段。多线程本机服务需核实 SQLite 连接归属、正常并发读取和关服；启动与已有 CLI 保持 Python 3.11 语法兼容。待最终修订及浏览器证据后给出验收结论。

**W2.3 选型备注**：可用 Board & Card Games Stack Exchange 试点近期公开问题。用确定性关键词选取可核实的需求信号，保存站点、帖子 ID、标题、链接、可用署名和内容许可，按站点与帖子 ID 去重。预览、手动、定时共用请求缓存，遵循 API 返回的 backoff 和额度。社区选题可能很少出现直接求购，验收依据为采集与证据链路。当前仅调研官方资料，尚无真实试点运行结果。[公开问题接口](https://api.stackexchange.com/docs/questions) · [限频](https://api.stackexchange.com/docs/throttle) · [API 条款](https://stackoverflow.com/legal/api-terms-of-use) · [可接受用途](https://stackoverflow.com/legal/acceptable-use-policy) · [社区范围](https://boardgames.stackexchange.com/help/on-topic)

- Codex 负责范围、依赖、进度和最终 review。ZCode 中的 GLM-5.4 负责编码、运行与验证。每次开工记录路径、修订、实际模型和思考强度（≤ xhigh）；上下文按 1M 计，目标低于 60%，上限 70%。版本敏感的实现依[项目约定](AGENTS.md)执行。
- 每项开工后在对应小节追加状态、实际改动、使用的配置与数据、验证结果和证据位置、遗留项。区分通过、失败、跳过和受阻。Codex 在同处对最终修订写明通过、退回或受阻的理由。
- **独立运营节点**：北京时间 **2026-12-15 13:41:38** 起，使用原数据库、各自白名单与实际截止时间，分别复算两批成熟线索。保留首日快照并另存结果。无论 Web 当时交付到哪一步，已有 CLI 都能执行此项复盘。[复算说明](HANDOFF.md)
- **第一项派工**：从 W1 开始。交付一条浏览器可操作的路径，从批次列表打开 Dundee 的两个标段，分别看到证据，并与冻结快照核对。这一步通过后再接入配置写入和后台采集。

## W1 worker 交付

### W1.1 回放浏览 · W1.2 冻结批次 · 2026-12-01 · 待 Codex 复核

**设置**　工作目录 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，代码基线 HEAD `e85873d`，本次改动全部在工作区、**未提交、未推送、未外发**。模型 GLM-5.4，思考强度低。实际运行环境 Python 3.14.7（默认 `python3`）与 Python 3.11.15（uv 安装，用于 3.11 兼容验证）。上下文用量无法可靠读取；本会话经历三轮过程审查、输出较多，建议 W2 换新会话。

**正常启动方式**（仓库根目录）：

```bash
python3 -m pigsy_scout web                 # 读 data/ 下的两批冻结快照；只监听 127.0.0.1:8765
python3 -m pigsy_scout web --port 8800     # 换端口；没有监听地址选项，不会绑到 0.0.0.0
python3 -m pigsy_scout web --replay        # 强制用随代码交付的演示样本，不读 data/
python3 -m pigsy_scout web --root DIR      # 指定数据目录；带回放清单的目录按回放标注，否则按真实运营数据
```

`data/` 不存在时自动改用演示样本并在页面标明。启动后打开 [http://127.0.0.1:8765/batches](http://127.0.0.1:8765/batches)，Ctrl-C 退出码 0。重新生成演示样本：`python3 -m pigsy_scout.webreplay`（只读已交付的两个文件，逐字节可重现）。

**实际改动**（指纹为 sha256 前 16 位，全量见 `data/web-w1/08-fingerprints.txt`）：

| 文件 | 说明 | 指纹 |
|---|---|---|
| `pigsy_scout/web.py`（新，697 行） | 回环只读服务与页面：批次列表、批次详情、线索详情、公告原文、采集诊断 | `04f2fea280281d34` |
| `pigsy_scout/webstore.py`（新，466 行） | 只读数据层：按模式分开的注册表、根目录约束、证据核对与回放核对、启动核对分级 | `05454b09cd552e77` |
| `pigsy_scout/webreplay.py`（新，126 行） | 由 `fixtures/fts-2026-11-30.json` + `configs/validate-procurement.json` 生成演示样本 | `03ae5708a4d381c6` |
| `pigsy_scout/cli.py`（改 +9/−1） | 新增 `web` 子命令与 `WebStoreError` 出口；其余命令未动 | `ce44c31c4d31fb3e` |
| `pigsy_scout/webstatic/`（新） | `app.css`、`boar.png`（标志与 `design/pigsy-scout-boar.png` 同一文件，sha256 `dbc7f125…`） | — |
| `fixtures/web-demo/`（新，13 个文件，72 KB） | 演示样本：快照、10 份公告原文、`manifest.json`、`README.md` | `4bb48df590f4891a` |
| `tests/test_web.py`（新，41 项） | 数据层、HTTP、真实启动入口、浏览器无关的页面断言 | `56cc7878f5876efb` |
| `data/web-w1/`（新，本机） | 本次证据：日志、取证脚本、9 张截图。不含任何改写过的历史资料 | — |

**读取范围与只读保证**　服务只读注册表 `webstore.OPERATIONAL_BATCHES` / `DEMO_BATCHES` 列出的目录和文件；路径全部由注册表和已冻结的公告编号拼出，不取自请求。历史库以 `mode=ro&immutable=1` 打开，每次取原文各开各关一个连接，不跨线程共用。没有任何写入路径：只接受 GET，其余方法 405。浏览前后 `data/` 既有 174 个文件 sha256 逐一相同，无新增 `-journal/-wal/-shm`；`design/` 7 个文件相同（`data/web-w1/07-data-unchanged.log`）。

**W1.1 / W1.2 通过条件对照**　属性栏区分：真实＝本机 `data/` 运营资料；回放＝随代码交付的演示样本（录制公告 + 模拟指标）；模拟＝`data_class=simulated`。

| 通过条件 | 结果 | 属性 | 证据 |
|---|---|---|---|
| 监听本机 | 通过。六个进程全部 `127.0.0.1`；非回环 `Host` 或缺 `Host` → 403 | 真实 + 回放 | `01-http-real-process.log`、`tests.test_web.HttpServer` |
| 从浏览器打开回放批次、成员、证据 | 通过。Ego 浏览器实际点击：列表 → 批次 → 线索 → 公告原文；样式与标志均 200 并渲染 | 回放（干净目录，无 `data/`） | `03-browser-path.log`、`screenshots/08-replay-demo.png` |
| 重开仍能查到同一成员，标明回放类型 | 通过。进程 Ctrl-C 关服（退出码 0）再启动，同一地址页面逐字节相同 | 真实 + 回放 | `02-restart-same-member.log` |
| 核对 3 与 20 条、两个 Dundee 标段、两项 0/0 | 通过。ops-001 线索 3 行（Dundee 标段 1、2 同 OCID 各成一行，标题不同），ops-002 线索 20 行；两页确认率与报价率均为「0/0，暂无数据」 | 真实 | `01-http-real-process.log`、`screenshots/02-ops-001.png`、`03-dundee-lot1/2.png` |
| 164 条只用于采集诊断 | 通过。诊断单列一页 164 行，成员表 0 行，页面声明「不是冻结成员（本批 20 条）」，不开详情 | 真实 | `screenshots/06-diagnostic.png` |
| 核对单条原文与冻结证据引用 | 通过。每份原文的 sha256 对快照证据行的冻结值；`metrics.load_snapshot` 只用清单复算，与冻结所存报告逐项相同（两批及诊断快照均「复算一致」）；线索按完整 lead_key 取出的证据条数与哈希指纹等于快照所记 | 真实 + 回放 | `tests.test_web.EvidenceVerification`、`LeadKeyBinding` |
| 原文缺失仍可读冻结结果 | 通过。删掉一份公告原文后经真实入口启动：提示并照常运行，批次页 10 条线索与 0/0 不变，该公告页保留冻结清单并标「原文不可用」；被改动的原文标「不一致」且不展示；必需的清单或快照缺失/不符则拒绝启动、退出码 2 | 回放 | `01-http-real-process.log` 末段、`StartupEntry` |
| 浏览前后历史库/快照一致 | 通过（见上「读取范围」） | 真实 | `07-data-unchanged.log` |

**过程审查退回项的处理**（三轮，均已复验）：

| 退回项 | 处理 | 复验 |
|---|---|---|
| 初稿把 `data/ops-*` 的快照、事件、全池复制进 `fixtures/web-replay` | 已删除该目录。改为独立命名的 `fixtures/web-demo`：只用已随代码交付的 `fixtures/fts-2026-11-30.json`，经已交付配置入池冻结，`simulated`、无任务无事件。样本内搜索 `ops-00[12]`、Dundee、Abri、withdraw、ZCode 均无命中；3.14 与 3.11 各重建一次均与随代码样本逐字节相同 | `06-demo-reproducible.log` |
| 摘要须与原文共用哈希验证 | `Batch.original()` 是唯一入口，先核对 sha256；标题、采购方等展示字段只从核对通过的原文取，取不到或不符时为 None，页面只显示冻结清单 | `EvidenceVerification` |
| 标段路由以完整 lead_key 绑定（含 round，支持 `/`） | 线索地址改为 `/batches/<批>/leads/<ocid>/<标段>/<轮次>`，轮次可含 `/`（Abri `P/ABRI 0976/2024` 编码与字面写法均 200）；查找按冻结的 lead_key 两种形态精确匹配；证据绑定口径同 `metrics._pool_leads`，并核对条数与指纹 | `LeadKeyBinding`、`01-http-real-process.log` |
| 缺原件时保留冻结页面 | 见上表「原文缺失」行 | `01-http-real-process.log` |
| SQLite 连接不可跨请求线程共用 | 初版缓存单个连接，已改为每次各开各关；真实模式 12 线程并行请求后正常关服、库无变化。并行测试还暴露了监听队列默认 5 导致连接被重置（非 SQLite 问题），已调为 64 并容忍客户端提前断开 | `HttpServer.test_sequential_and_parallel_requests_then_clean_shutdown` |
| static URL 实际返回 CSS / 猪标 | 路由键初写错致 404，已改；HTTP 与真实浏览器均 200（`app.css` 6076 B、`boar.png` 535567 B，标志解码 1254×1254） | `01-http-real-process.log`、`03-browser-path.log` |
| Python 3.11 语法（嵌套同引号 f-string） | `web.py` 整体重写为外层双引号、表达式内单引号、不嵌套 f-string；用 3.11.15 实际编译并跑全量测试 | `05-unittest-3.11.log` |
| 公告区分官方日期接口入库与官网补查回放入库，并与展示模式分别标明 | 依据证据行入池时记录的配置版本：`ops-002-1` → 官方日期接口入库，`ops-002-1+web-replay` → 官网补查·回放入库（如 BBC 112292-2026）；演示批次标「录制来源包·回放入库」；其他版本号如实标「未标注」。展示模式另列一项，二者独立 | `IngestChannel`、`screenshots/07-notice-112292.png` |
| 根路径重定向 Content-Length、`--root` 指向录制样本的标签 | 303 改为 `Content-Length: 0` 且无正文；`--root` 目录含回放清单或同给 `--replay` 即按回放标注 | `01-http-real-process.log` 首项、`RootResolution`、`StartupEntry` |
| `serve()` 遇可选原文缺失拒绝启动；测试绕过 `serve`；清单路径不受根目录约束 | 启动核对分两级：必需（清单、各快照）有问题不启动；可选（公告原文）缺失只提示并照常启动。清单及其条目经 `_inside()` 解析，越出根目录即报。拆出 `open_server()` 供 `serve()` 与测试共用，并新增 7 项经 `python -m pigsy_scout web` 子进程的测试与一份真实进程日志 | `01-http-real-process.log`、`StartupEntry` |

**验证证据汇总**（均为最终修订上重跑；通过 / 失败 / 跳过 / 受阻）：

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 全量回归 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 238 tests … OK`，exit 0（原 197 项未改 + 新 41 项） | 模拟 / 回放 |
| 全量回归 3.11 | 同上，用 Python 3.11.15 | `Ran 238 tests … OK`，exit 0 | 模拟 / 回放 |
| 真实进程 HTTP | `python3 data/web-w1/httpcheck.py`（对六个真实进程发请求） | 37 项通过，0 失败，exit 0 | 真实 24 项、回放 13 项 |
| 重开同一成员 | `python3 data/web-w1/restart_check.py` | 10 项通过；两次关服退出码 0 | 真实 + 回放 |
| 浏览器路径 | Ego 浏览器（ego-browser）实际点击并断言 | 12 项通过；截图 9 张 | 真实 10 项、回放 2 项 |
| 演示样本可重现与洁净 | `python3 -m pigsy_scout.webreplay --to 临时目录` + `diff -r` + `grep` | 两种版本重建一致；无真实批次字样 | 回放 |
| 资料未改动 | `find data … shasum` 前后比对 | 174 个文件一致；无附属文件 | 真实 |

取证脚本自身出过错并已更正，与服务无关：一处把带 `.json` 的文件名当公告编号（服务正确 404）、一处把中文路径未编码直接发请求、一处序列化了 DOM 元素、一处用了被页面 CSP 禁止的页内 `fetch`、一段 shell 改 `IFS` 后命令全部找不到。最终日志均为更正后的结果。浏览器检查另抓到两个真实缺陷并已修：批次列表一个 `<td>` 未闭合导致整行错位（已加表格格数回归测试）、时间列折行。

**初见审查**　多疑的读者会提：(1) 「入库途径」靠配置版本后缀判断，是约定不是数据列——确信度**中**。若将来有别的命名方式，页面会标「未标注」而不是猜错，但建议后续给证据加独立字段。(2) 3.11 兼容只在 3.11.15 一个补丁版上实测——**中高**；全量测试通过，未在 3.11.0–3.11.14 逐一验证。(3) 演示样本的 10 条公告没有标段，所以「同公告两标段」只能在有真实 `data/` 的本机核对，干净仓库里演示不到这一点——这是来源包的事实，已如实标注。(4) 页面 CSP 为 `default-src 'none'`，脚本发请求会被拦——W1 页面无脚本，属有意加固；W2 需要交互时须按需放开 `connect-src`。

**遗留与建议（未实现，按约定只记录）**

- 未提交、未推送。`design/` 与 `WEB-PLAN.md` 仍是未跟踪文件；标志复制了一份进包，是否改为只引用 `design/` 由 Codex 定。
- `data/web-w1/` 是本次新增的本机证据目录，含真实公告截图，不应进入交付的 fixtures。
- 探测流程首页、新增/编辑 Scout 属 W2，导航中显示为「W2 待实施」且不可点。
- 建议：给证据增加独立的入库途径字段；W2 前调整 CSP；标志原图 535 KB 每页重新加载，可另存小尺寸；诊断页 164 条可加筛选。
- 12 月 15 日的复算节点不受影响：CLI 与快照均未改动。

### W1 Codex 复核 · 通过

已复核正常启动入口、回环 HTTP、独立连接的只读 SQLite、原文指纹、标段路由、演示资料来源及最终浏览器截图。代码及测试指纹与 `data/web-w1/08-fingerprints.txt` 的提交审查版本匹配。真实批次 3/20、诊断 164、两标段独立，原文缺失可看冻结清单；记录的 Python 3.11.15 和 3.14.7 回归均为 238 项通过。已核对修正后的浏览器断言以及 174 个既有数据文件的前后清单。W1.1、W1.2 通过，放行 W2。该结论适用于本次两个真实批次与已登记演示样本。新增来源的入库方式须有可追溯记录，不能套用旧版本命名约定。

### W2 至 W5 派工

已在相同项目路径核对三个独立 ZCode 会话，实际均为 GLM-5.4、低档。主线负责 W2.1/W2.2 的 Scout、运行及共用 Web 入口；另一会话实现 W2.3 的授权论坛连接器和独立检查；收益会话实现 W3.1/W3.2 已有模型的情景与编辑组件。两组组件可先实现与 W2 无关的部分，正常 Web 接入与端到端验收依赖主线的 Scout、运行和商机标识。W4/W5 已发给第四个独立 ZCode 会话，同路径、同模型、低档。该 worker 负责验证记录、五项指标及实施后复盘，先做独立模块，再按 W4、W5 的顺序从正常入口验收。

W2 的页面呈现另由同项目的新 ZCode 会话承担，已核对 GLM-5.4、低档。该 worker 负责探测流程和来源页、浏览器表单、局部页面测试与截图。W2 主线拥有共享 Web 启动入口和路由，负责正常集成；W3 与 W4/W5 负责各自的详情区。沿用同一份任务验收与证据记录。

已安排独立的端到端验证会话（同项目、GLM-5.4、低档）。该 worker 从正式 CLI 启动服务，使用隔离的工作台数据库和浏览器表单复核跨模块流程，按来源性质、入口、结果和代码指纹留证于本机 `data/web-integration/`，发现问题交回各模块负责人。最终 review 以可重复的正常入口和对应修订为准。

**W2 主线首轮过程审查**：初版运行引擎退回。已派回当次成员隔离、持久化实际采集窗口、版本保存与运行引用的事务一致性、共享配额的原子预留、默认评估时间五项。复验还须覆盖同一工作区的第二个服务实例（不得把在途任务误判为中断）、上游访问次数与真实分页请求的一致性。证据来自当前工作树的静态审查；运行验收由 GLM 在修正后执行。

**W2 正常入口复验补充**　用途被禁止的本地来源须在打开文件前返回受阻；停用后不得接受定时采集。采购回放文件同名替换后，重试仍须能核对原输入。采购手动时间窗遵守配置的时长上限。存在更正公告时，当批成员按本次公告选取，该成员的截止规则仍须读取当时已知的先前公告；页面能分别定位当次命中及决定依据。工作区 9d1c3a84d9c7 的静态复核已发现这些情况，待最终修订复验。

**W2.3 过程审查**　真实预览取得 2 帖，当前 6 个关键词均无命中。已退回批次归属、并发请求和错误响应缓存三个问题；预览、手动和定时须使用同一来源配额，同时分别保留当次成员与命中依据。待工作台入口与最终证据。

**W3 过程审查**　已退回采购表单空字段的成本处理、MOQ 情景切换、试算假设与买家确认的隔离、两种来源属性的映射及同一商机情景的可比性。W2 和 W3 共同补齐按运行和成员加载冻结证据的入口，包括采购买家标识和当时的博主授权输入。待 GLM 用浏览器演示 1,062→−858 与真实缺项的两条路径。

**W4 过程审查**　初稿已按同一条有效报价的事件标识关联买家推进。复核退回冻结批次读取接口、后续事件出现在早期报告、同一需求重跑后被归入最新版本，以及多个博主输入共用最早入池日。W3/W4 还需统一商机键，使验证任务引用该次运行的真实粗排和估算，正式页面与数据层一并验收。

**W5 过程审查**　实施时只可选当时已经存在的本商机估算。首批与补货的币种、周期、一次性成本须对应；预计和实际同样剩余 60 件时库存差额为 0。拒收允许整改后重新验收；每阶段须检查该 Scout 版本约定的交接字段。人工、运费与数量差额要能还原总差额。上述场景已列入返工与正常表单验收。

### W2.3 论坛试点 · 对接说明（worker 追加，待 Codex 复核）

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 HEAD `e85873d`，改动全部在工作区、未提交未推送。ZCode GLM-5.4，思考强度低。Python 3.14.7 与 3.11.15。只新增 `pigsy_scout/forum.py`、`tests/test_forum.py`、`fixtures/forum-synthetic/`，**未改** web/cli/config/webstore 等共享文件。

**连接器调用方式**（W2 主 worker 接入点）

| 用途 | 调用 | 返回 |
|---|---|---|
| 校验来源配置（数据源页保存的 JSON） | `forum.load_source(raw) -> dict` | 规范化配置；`mode` 不是 `stackexchange-api` 抛 `UnsupportedSource`（页面显示「未适配」，不要猜着解析）；字段非法抛 `ForumError` |
| 建连接器 | `forum.connect(source, state_path, *, fetch=None, clock=None, sleep=None) -> StackExchange` | 三个可选参数供测试替身；真实调用不传 |
| 用途检查（取数前） | `connector.blocked_reason() -> str \| None` | 非 `allowed` 时返回原因文字；`collect` 遇到时抛 `SourceBlocked`，**不发请求** |
| 预览 / 手动 / 定时采集 | `connector.collect(trigger, *, now=None) -> dict`，`trigger ∈ ("preview","manual","scheduled")` | 摘要见下；三者在同一 `state_path` 上共用缓存、限频、backoff 与额度，跨进程也共用 |
| 最近帖子（预览列表、原帖链接、命中依据） | `connector.state.posts(matched_only=False, limit=20) -> list[dict]` | 每行含 `site, post_id, title, link, author_name, author_link, content_license, created_at, tags, matched, hits[{keyword,in_title,in_body,excerpt}], first_seen_at, last_seen_at, first_trigger, sightings, body_sha256, body` |
| 稳定哈希 | `connector.state.pool_hash()` / `pool_hash(matched_only=True)` | 对 `site:post_id:body_sha256` 排序后 SHA-256，供批次证据与去重比对 |
| 请求记录 | `connector.state.requests(limit=50)` | 每次请求的 trigger、status（ok / cache_hit / api_error / fetch_error / bad_json）、quota_remaining、backoff |

- **摘要字段**：`status(ok|blocked|unsupported|error)`、`mode:"live"`、`trigger`、`requests`、`cache_hits`、`fetched`、`new_posts`、`repeat_posts`、`pool_total`、`pool_matched`、`max_sightings`、`pool_sha256`、`matched_sha256`、`throttle{last_request_at,backoff_until,quota_remaining,quota_max}`、`observed_at`。摘要**不含**标题和正文。
- **来源配置字段**：`name, mode, site(API 站点参数), url, purpose(allowed|forbidden|unknown), purpose_note, keywords[], window_days(1–90), min_interval_seconds(≥1), max_pages(1–10), pagesize(≤100), cache_seconds(默认 60)`。
- **去重键**：`(site, post_id)` 主键。重看不新增行，只更新 `last_seen_at`、`sightings` 和可变字段（标题、正文、署名、许可、命中）；`first_seen_at`、`first_trigger` 不变。
- **命令行**：`python3 -m pigsy_scout.forum --source <json> --state <sqlite> --trigger preview|manual|scheduled [--record <jsonl>]`，退出码 0 成功 / 2 配置 / 3 未适配 / 4 受阻 / 5 请求失败。
- **需 W2 接入的点**：(1) 数据源页保存上述字段，`mode` 非 `stackexchange-api` 显示「待适配」；(2) 来源预览按钮调 `collect("preview")` + `state.posts(limit=…)`，列表须标明 Stack Exchange 为来源并显示署名与许可（API 条款要求）；(3) Scout 运行的论坛采集步骤调 `collect("manual" | "scheduled")`，把摘要写入运行证据，`pool_sha256` 作为去重证据键；只有 `matched = 1` 的帖子才进入后续筛选；(4) 后台定时与手动必须指向**同一个** `state_path`，否则频率上限不共用；(5) 页面 CSP 需允许外链打开原帖（只读 GET，不在页面内调 API）；(6) 回放：用 `fetch` 替身读 `fixtures/forum-synthetic/page-N.json`，摘要 `mode` 应由接入方标为「回放」，不要套用 `"live"`。

**已核实的官方约定**（2026-12-01，api.stackexchange.com/docs：questions、paging、filters、throttle、types/question；stackoverflow.com/legal/api-terms-of-use）：`sort=creation`+`fromdate` 取观察窗；`pagesize≤100`，`has_more` 分页；`withbody` 附正文；question 含 `content_license`、`owner.display_name/link`；响应带 `backoff` 必须等待该秒数才能再请求同一方法；相同请求不应超过每分钟一次；应用须标明 Stack Exchange 为来源。**实测与文档不同**：`quota_max` 实测为 **300**，文档写默认 10,000——按实测值 conservatively 处理，额度以 API 返回为准。错误对象字段 `error_id/error_name/error_message` 文档页未渲染出，代码按通用方式处理——确信度**中**，真实运行未遇到错误响应，该路径只有合成测试覆盖。

**实现要点**　观察窗起点取 `window_days` 天前的 UTC 零点，同一天内请求地址稳定，缓存才能命中。先按 JSON 读，失败再尝试 GZIP / zlib / raw DEFLATE（真实响应为压缩体）。请求前在 `BEGIN IMMEDIATE` 事务里占住「最近请求时刻」与 backoff 截止时刻，不够间隔就等待。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 论坛单元测试 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_forum` | `Ran 20 tests … OK`，exit 0 | 模拟（合成样本，不联网） |
| 论坛单元测试 3.11.15 | 同上 | `Ran 20 tests … OK`，exit 0 | 模拟 |
| 全量回归 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 258 tests … OK`，exit 0（原 238 + 新 20） | 模拟 / 回放 |
| 真实预览 | `python3 -m pigsy_scout.forum --source data/forum-pilot/boardgames.source.json --state data/forum-pilot/boardgames.sqlite --trigger preview --record data/forum-pilot/runs.jsonl` | `status ok, requests 1, fetched 2, new_posts 2, pool_matched 0, quota_remaining 299, pool_sha256 83c09bf5…c9907`，exit 0 | **真实**（Board & Card Games，近 30 天） |
| 真实手动（紧随预览） | 同上 `--trigger manual` | `requests 1, cache_hits 1, new_posts 0, repeat_posts 2, max_sightings 2, pool_sha256` 与预览**相同**，exit 0 | **真实** |
| 本机字段完整性 | 只读查询 `forum_posts` 计数 | 2/2 含许可 `CC BY-SA 4.0`、署名、署名链接、站内原帖链接、正文 | 真实 |
| 真实 backoff / 错误响应 | — | **跳过**：真实运行未返回 `backoff` 或错误，不能人为制造；这两条路径仅合成测试覆盖 | — |
| 真实命中 | — | 0 条命中（6 个关键词：manufacturer/custom/prototype/supplier/kickstarter/factory）。与选型备注「社区很少出现直接求购」一致，**不是失败** | 真实 |

合成测试覆盖：未适配 mode 如实提示；配置非法拒绝；forbidden/unknown 用途零请求、零记录；按 `(site, post_id)` 去重与首见信息保留；确定性命中依据与摘要；三种触发共用缓存（请求日志 `cache_hit`，过期后重取）；最小间隔；backoff 等待；跨实例共用限频；API 错误与请求失败落请求记录；`max_pages` 封顶；池哈希随内容变化；三种压缩体解码；拒绝非 API 地址；请求地址形状；命令行只输出数量不输出帖子内容且写记录；受阻 / 未适配退出码。

### W4 / W5 对接契约（供 W2/W3 主线与页面 worker 读取 · 2026-12-01）

**设置与文件边界**　工作目录 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 HEAD `e85873d`，ZCode GLM-5.4、思考强度低。W4/W5 使用独立模块与测试，**不修改** `workbench.py` / `web.py` / `cli.py` / `webstore.py` / `webassess.py` / `forum.py` 及 `data/ops-*` / `fixtures/`：
- `pigsy_scout/webfollow.py`：W4.1 验证闭环 + W4.2 五项首页指标/下钻 + 批次复盘与 A6 合成样例。
- `pigsy_scout/webfollow_w5.py`：W5.1 单商机实施→交付→维护独立流转 + W5.2 同币种同周期实际收益对比 W3 不可变估算。
- `pigsy_scout/webfollow_ui.py`：HTML 渲染、表单校验、可挂载路由 `FollowRouter`（供 `web.py` 一行接入）及独立回环调试入口 `open_follow_server`。
- `tests/test_webfollow.py`、`tests/test_webfollow_w5.py`：独立测试套件（兼容 Python 3.11 / 3.14）。

**数据存储与隔离约定**
- 共用主线工作台 SQLite（如 `data/workbench.sqlite`），每次访问独立开闭短连接（WAL 模式、写事务 `BEGIN IMMEDIATE`）；绝不写入 `data/ops-*`。
- 直接复用 `validation.TABLES_SQL`（`validation_tasks`、`validation_events`）与 `validation.*` / `metrics.*` 校验和计算规则；补充表统一前缀 `webfollow_`（`webfollow_task_links`、`webfollow_merge_groups`、`webfollow_legacy_scout_map`、`webfollow_batch_snapshots`、`webfollow_handovers`、`webfollow_handover_events`、`webfollow_actuals`）。
- 严格隔离运营与演示：工作台 `runs.data_class ∈ ('real', 'operational')` 映射为验证/指标 `data_class='operational'`；`('replay', 'simulated')` 映射为 `data_class='simulated'`，二者绝不混算。仅记录运营人工确认与已发出的联系事实，**不代替运营执行外联**。

**依赖的 W2 / W3 上下文字段**
- W2 `WorkbenchStore`：`list_scouts()`、`get_scout(scout_id)`、`get_version(version_id)`（读取 `config.validation.quote_deadline_hours` / `default_owner` 及 `config.implementation` / `delivery` / `maintenance`）、`list_runs()`、`get_run(run_id)`、`get_run_item(run_id, item_key)`、`get_run_evidence(run_id, item_key=...)`。
  - `run` 所需字段：`run_id, scout_id, version_id, version_tag, source_id, connector, data_class, ingest_channel, status, observed_at, evaluated_at, started_at, finished_at, created_at, input_ref, pool_db_path, summary, items`。
  - `item` 所需字段：`item_key, ocid, round_id, lot_id, title, buyer, final_outcome, rule_outcome, extra_outcome, evidence_count, release_ids`（采购）或 `stage`/`lot_id`（博主）。
- W3 `webassess.AssessmentStore`：`list_assessments(opportunity_key=..., data_class=...)`、`get_assessment(assessment_id)`、`snapshot_ref(assessment_id)`（读取 `ref_format, assessment_id, snapshot_sha256, inputs_sha256, opportunity_key, data_class, model_id, model_version, currency, period, summary_metrics, cost_breakdown, source_evidence_refs`）。
- W1 `webstore.Store`（只读）：用于复核 `ops-001`、`ops-002` 与 `web-demo` 冻结快照。

**导出的核心函数与类**
- `webfollow.FollowStore(db_path, *, project_dir, workbench=None, assessment_store=None, w1_store=None, demo_roots=())`
  - `canonical_opportunity(run_row, item, *, merge_groups=None) -> dict`（返回规范 `opportunity_key`、`lead_key`、`scope_key`、`payer_keys`、`data_class`）
  - `open_validation_from_run(run_id, item_key, *, owner, question, due_at, opened_at=None, kind=None, quote_deadline_hours=None, entry=None, payer_aliases=()) -> tuple[dict, bool]`
  - `record_validation_event(task_id, raw_event, *, recorded_at=None) -> dict`
  - `save_demo_artifact(filename, content_bytes, *, task_id=None) -> str`
  - `get_opportunity_validation(opportunity_key, *, data_class, reference_at=None) -> dict`
  - `overview_metrics(*, data_class="operational", as_of=None, window_days=30, window_from=None, window_to=None) -> dict`（返回 5 项 KPI 及每项下钻明细列表；默认近 30 天、跨 Scout 去重、失败运行不计活跃、有效与通过验证不依赖成熟期、首页通过验证含超期推进并标注）
  - `batch_review_workbench(*, data_class, observation_hours, quote_hours, cutoff, pooled_from, pooled_to, run_ids=None, source_filter=None, config_version_filter=None, merge_groups=None) -> dict`（复用 `metrics.evaluate`，沿用成熟期与报价时限，超期推进单列）
  - `batch_review_a6_synthetic(*, observation_hours=336, quote_hours=72, cutoff=None) -> dict`（生成并验证 A6 合成样例：5/100、5/10、2/5、超期推进单列、首页累计对比、零分母与边缘样例）
  - `batch_review_frozen(batch_id) -> dict`（只读复用 W1 冻结快照）
- `webfollow_w5.HandoverStore(db_path, *, follow_store, assessment_store=None, workbench=None)`
  - `get_handover(opportunity_key, *, data_class) -> dict | None`、`list_handovers(*, scout_id=None, data_class=None, stage=None) -> list[dict]`
  - `start_implementation(opportunity_key, *, data_class, scout_id, version_id, owner, confirmed_scope, planned_delivery_date, assessment_id=None, assessment_ref=None, recorded_by=None, at=None, note="") -> dict`
  - `record_delivery(opportunity_key, *, data_class, deliverables, actual_delivery_date, acceptance_result, acceptance_evidence_ref, recorded_by, at=None, acceptance_note="") -> dict`
  - `enter_maintenance(opportunity_key, *, data_class, maintenance_owner, next_followup_at=None, service_note="", recorded_by=None, at=None) -> dict`
  - `record_actuals(opportunity_key, *, data_class, currency, period, revenue, quantities, items, labor_hours, labor_hourly_rate=None, peak_cash=None, recorded_by="", evidence_ref="", at=None, note="", scope="primary") -> dict`
  - `compare_actual_vs_estimate(opportunity_key, *, data_class, actual_id=None) -> dict`

**路由与主线 `web.py` 挂载契约**（`webfollow_ui.FollowRouter`）

| 路由 | 方法 | 用途 |
|---|---|---|
| `/overview` | GET | W4.2 五项首页指标面板（`?mode=operational\|simulated&window_days=30&as_of=...`） |
| `/overview/drilldown/<metric>` | GET | 五项指标下钻（`total_scouts` / `active_scouts` / `discovered` / `effective` / `validated`） |
| `/review` | GET | 批次复盘总览（工作台批次、W1 冻结批次、A6 合成验收样例） |
| `/review/a6` | GET | A6 合成样例实算页面（`5/100`、`5/10`、`2/5`、超期推进与首页累计口径对照、边缘样例） |
| `/review/frozen/<batch_id>` | GET | 只读复核 W1 冻结批次（`ops-001` / `ops-002` / `web-demo`） |
| `/review/workbench` | GET / POST | 按冻结观察期与报价时限复算工作台批次指标 |
| `/runs/<run_id>/items/<item_key>/follow` | GET | 运行商机验证 + W5 交接与收益复盘详情页 |
| `/runs/<run_id>/items/<item_key>/validation/open` | POST | 从运行商机打开询价或 Demo 验证任务 |
| `/validation/tasks/<task_id>` | GET | 验证任务详情、时间线、报价有效性、Demo 预览与事件录入表单 |
| `/validation/tasks/<task_id>/events` | POST | 录入确认/报价/推进/回复/拒绝/超时/淘汰/Demo 事件 |
| `/validation/tasks/<task_id>/demo/<event_id>` | GET | 校验 sha256 后只读查看 Demo 文件内容 |
| `/opportunities/<opportunity_key>/followup` | GET | W5 单商机交接（实施/交付/维护）与实际收益复盘页 |
| `/opportunities/<opportunity_key>/implementation/start` | POST | W5.1 人工启动实施（冻结 W3 `assessment_id` 引用与指纹） |
| `/opportunities/<opportunity_key>/delivery/record` | POST | W5.1 记录交付物、日期与验收凭据 |
| `/opportunities/<opportunity_key>/maintenance/enter` | POST | W5.1 进入维护并记录责任人与下次跟进时间 |
| `/opportunities/<opportunity_key>/actuals/record` | POST | W5.2 记录实际收入/成本/工时并对比实施时估算 |

- **主线接入方式**：`web.py` 在路由分发前调用 `router.dispatch(method, path, query=..., form=...)`；返回 `(status, content_type, body)` 即接管响应，返回 `None` 交回原路由。商机详情页与首页亦可直接调用嵌入片段函数 `render_overview_panel(...)`、`render_opportunity_validation_panel(...)`、`render_opportunity_handover_panel(...)`。


证据位置：`data/forum-pilot/runs.jsonl`（2 行，真实）、`data/forum-pilot/boardgames.sqlite`（真实帖子正文，**仅本机**，不应进入交付 fixtures）、`data/forum-pilot/boardgames.source.json`（真实来源配置）。文件 SHA-256 前 16 位：`forum.py fff08b08bbcd8313`、`test_forum.py 91dc8f6ed5396d2f`、`manifest 6b6e02fc762d4aa8`、`page-1 1357e5a589b6867e`、`page-2 2cd06c084062c80a`。

数据边界：真实帖子只写入本机 SQLite；命令行与本文档只出现数量、状态、哈希；没有把真实标题或正文输出到会话、没有注册账号、没有发送帖子、没有调用模型。

**初见审查**　多疑的读者会提：(1) 「真实只取到 2 条、0 命中，怎么证明链路有用？」——验收依据是采集与证据链路；去重与缓存共用在真实数据上成立，命中逻辑由合成样本 7001/7004 覆盖。(2) 「关键词是否过宽/过窄？」——`custom` 会命中大量非需求帖（如 custom deck 的规则问题），命中只代表进入后续筛选，不等于商机；建议 W2 接入后在筛选阶段再收紧，本次未调整——确信度**中**。(3) 「`quota_max` 为 300 与文档矛盾」——以实测为准，代码只用返回值做记录，没有写死额度。(4) 「跨进程限频靠 SQLite 行锁，高并发下是否可靠？」——`BEGIN IMMEDIATE` 保证单个写者，未做并发压测——确信度**中**，对「预览+定时」两路低频足够。(5) 「HTML 去标签用正则」——对匹配与摘要够用，正文原文照存不受影响。(6) 「匹配只用单词边界，不含短语」——是，短语关键词会被当作整体精确匹配，配置时须注意。

**遗留与建议（未实现）**　未提交未推送。真实定时运行尚未接入 Web 后台（依赖 W2.2）。端到端（页面预览→入池→运行证据）待主线接入后在本机补做。建议：给 evidence 增加来源类型字段以区分 live / 回放；回放样本的 `mode` 标记由接入方负责。

## W3 对接及交付

### W3.1 / W3.2 Codex 复核 · 通过

2026-12-02 核对两条正常网页路径、输入冻结指纹、模型兼容检查、版本归属与追加保存。采购模拟情景在浏览器保留 1,062 和 −858 美元两次结果，采购 260 件、可售 200 件、余量 60 件。博主模拟首批净收益 2,750 美元，800 件补货单列 9,480 美元，一次性设计及打样费用在补货列为零；真实现有采购公告缺少可核对的关键输入时保留待核实或粗排未通过的结论。商机验证和实施可按原快照指纹引用估算。W3 专项文件的前后指纹一致，证据见 `data/web-w3/` 和 `data/web-integration/report.json` 第四轮。跨模块的两个 Python 版本全量结果由独立联验在最终冻结后另行记录。

### W3.1 采购情景 · W3.2 博主情景 · 静态复核高优先整改与 W4/W5 对齐交付（worker 第三轮，2026-12-01，待 Codex 复核）

**设置**　工作目录 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，代码基线 HEAD `e85873d`，未提交、未推送。ZCode GLM-5.4，思考强度低。Python 3.14.7 与 Python 3.11.15。独立交付文件：`pigsy_scout/webassess.py`、`pigsy_scout/webassess_ui.py`、`tests/test_webassess.py`；**未修改** `web.py`、`cli.py`、`webstore.py`、`workbench.py`、`webviews.py`、`webfollow.py`、`app.css` 或 `data/ops-*`。

**两轮过程/静态审查退回项的全部根治**

| 审查项 | 根因与处理 | 验证用例 |
|---|---|---|
| 博主不再重读磁盘原路径，改用 W2 `get_run_evidence` 中 `verified` 冻结候选/授权 | `WorkbenchResolver._resolve_creator` 完全从 `get_run_evidence` 读取 `verified=True` 的冻结 `candidate` 与 `authorization` 原件，绝不打开磁盘 `input_ref`；实测把原磁盘 JSON 替换破坏乃至删除后，已存情景与全部 6 条候选解析仍正常返回并与 CLI 一致；若冻结证据自身哈希不符则拒绝加载、绝不回退读磁盘 | `test_creator_uses_verified_frozen_evidence_even_after_disk_file_replaced_or_deleted`、`test_creator_restock_form_matches_cli_without_repeating_one_time_costs`、`test_creator_tampered_frozen_evidence_in_run_rejected` |
| 采购 `fine.inputs_file` 绑定指纹与冻结原件；无法确认列缺项；缺候选不默认 `explicit_request=True/reported` | `WorkbenchResolver._resolve_procurement` 严格校验 `fine.inputs_sha256` 并优先从 `frozen_inputs` 表读原件（原磁盘文件被替换后仍精确复用冻结原件）；无指纹或无法核对时绝不读取磁盘同名文件充当旧报价，按缺项展示并附告警 `data-unverified-inputs="1"`；缺候选时 `explicit_request=False`、`basis="tentative"`、`buyer_confirmation.status="not_requested"` | `test_unverified_fine_inputs_file_never_trusted_and_missing_defaults_not_explicit_or_reported`、`test_frozen_procurement_inputs_survive_disk_replacement_and_match_cli` |
| 论坛帖不套用采购模型 | 非 `find_tender` / `operator` 连接器（如 `stackexchange-forum`）`compatible_models` 两模型均为不兼容，`resolve` 返回 `model_supported=False`，GET 展示不适用提示卡 `data-unsupported-source="1"`，POST 返回 400 | `test_forum_post_never_applies_procurement_model` |
| W3/W4/W5 `opportunity_key` 一致、保留 `run_id`+`item_key` 及轮次/标段/双数据性质 | 直接调用 `webfollow.canonical_opportunity(run, item)` 生成 `opportunity_key`（并保存 `run_id`/`item_key`/`lead_key`/`scope_key`/`round_id`/`lot_id` 与 `source_data_class`/`data_class`），与 `webfollow.FollowStore` 按 `(opportunity_key, data_class)` 无缝互查，且同一 OCID 不同标段严格区分 | `test_embedded_in_webviews_item_detail_full_form_reproduces_1062_to_minus_858_leftover_60`、`test_local_real_operational_missing_inputs_and_distinct_lot_keys` |
| 明确呈现兼容模型选择与改选理由 | 摘要卡始终展示 `data-block="compatible-models"`（标明兼容/不兼容及原因、Scout 默认与当前使用）；基准与试算表单始终渲染 `model_id` 选择框（不兼容项禁用并附原因）与 `model_change_reason` 输入框；改选非默认模型缺原因报错，填写后展示 `data-model-change-reason="1"` | `test_compatible_model_switch_requires_reason_and_renders_reason`、`test_embedded_in_webviews_item_detail_full_form_reproduces_1062_to_minus_858_leftover_60` |
| 网页从条目详情嵌入（对齐 `webviews.render_run_item_detail` 契约） | 新增 `AssessmentRouter.render_item_detail_slot(run_id, item_key, ...)` 直接对接 `webviews.render_run_item_detail(..., assess_html=...)`，表单以服务端白名单 `return_to="item"` 安全回跳条目详情页，完整实测从条目详情页提取表单全字段保存基准与 MOQ=260 试算复现 `1,062 → −858`、余量 `60` | `test_embedded_in_webviews_item_detail_full_form_reproduces_1062_to_minus_858_leftover_60` |
| 上轮已认可项持续保留 | `purchase_quantity_mode`（`auto`/`manual`）、`other_fixed_cost` 默认 0 与未知复选框、服务端防伪造 403、按 `final_outcome` 淘汰门控、缺 `buyer_id`/无原文/`verified=False` 降级、情景数量不改原始 RFQ/买家确认、比较四要素强校验 | `test_manual_mode_other_fixed_cost_and_freight_up`、`test_final_screening_reject_and_anti_forgery`、`test_degradation_and_quantity_isolation_and_comparison_validation` |

**主线 `web.py` 挂载与条目详情嵌入契约**（`pigsy_scout.webassess` + `pigsy_scout.webassess_ui`）

1. 初始化（共享工作台 SQLite）：
   ```python
   assess_store = webassess.AssessmentStore(wb.db_path)
   assess_router = webassess_ui.AssessmentRouter(
       assess_store,
       webassess.WorkbenchResolver(wb),
       render_page_fn=lambda title, body: webviews.render_page(
           title, body, active_tab="batches",
           extra_head='<link rel="stylesheet" href="/static/webassess.css">',
       ),
   )
   ```
2. **条目详情页嵌入**（`GET /runs/<run_id>/items/<item_key>?active=<id>&compare=<id>`）：
   ```python
   st_a, assess_html = assess_router.render_item_detail_slot(
       run_id, item_key, active_id=active_id, compare_id=compare_id
   )
   # 将 assess_html 传入 webviews.render_run_item_detail(wb, run_id, item_key, assess_html=assess_html, ...)
   # 并在页面 <head> 引入 <link rel="stylesheet" href="/static/webassess.css">
   ```
3. **主线路由分发**（在路由分发前透传 `handled = assess_router.dispatch(method, path, query_string, body)`）：

| 路由 | 方法 | 行为 |
|---|---|---|
| `/runs/<run_id>/items/<item_key>/assess` | GET | 独立收益评估页（支持 `?active=<id>&compare=<id>` 及含 `/` 的 `item_key`） |
| `/runs/<run_id>/items/<item_key>/assess/baseline` | POST | 仅凭路径 `run_id`/`item_key` 服务端保存不可变基准估算，拒绝伪造归属（403）；按白名单 `return_to=item\|assess` 303 回跳 |
| `/runs/<run_id>/items/<item_key>/assess/scenario` | POST | 校验 `parent_assessment_id` 归属当前 `(run_id, item_key)`，解析试算表单追加保存 `what_if` 情景；303 回跳至 `?active=<new_id>&compare=<parent_id>` |
| `/assessments/<assessment_id>` | GET | 只读查看任意已保存不可变评估快照（供 W5 回跳与审计） |
| `/assessments/<assessment_id>/snapshot-ref.json` | GET | 返回 `pigsy-scout-assessment-ref/1` 不可变 JSON 引用包（含 canonical `opportunity_key`、`lead_key`、`run_id`、`item_key`、`cost_breakdown`、`snapshot_sha256`） |
| `/static/webassess.css` | GET | 返回 W3 独立样式表（`text/css; charset=utf-8`），无需修改 `app.css` 或放开 `'unsafe-inline'` |

**验证证据**（本轮最终修订上实测；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| W3 组件与条目嵌入测试 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webassess -v` | `Ran 12 tests in 1.484s … OK`，exit 0 | 回放 + 模拟 + 本机真实 `ops-001` 只读核实 |
| W3 组件与条目嵌入测试 3.11.15 | `/Users/allen/.local/share/uv/python/cpython-3.11.15-macos-aarch64-none/bin/python3 -W error::ResourceWarning -m unittest tests.test_webassess -v` | `Ran 12 tests in 1.514s … OK`，exit 0 | 同上 |
| 基线 + W3 + W4 联调回归 3.14 | `PYTHONPATH=tests:. python3 -W error::ResourceWarning -m unittest tests.test_replay tests.test_online tests.test_deadline_rule tests.test_ranking tests.test_creator_ranking tests.test_validation tests.test_metrics tests.test_web tests.test_webassess tests.test_webfollow` | `Ran 260 tests in 13.472s … OK`，exit 0 | 模拟 / 回放 / 真实只读 |
| 基线 + W3 + W4 联调回归 3.11.15 | 同上（Python 3.11.15） | `Ran 260 tests in 12.975s … OK`，exit 0 | 模拟 / 回放 / 真实只读 |
| `data/ops-*` 只读核查 | `find data/ops-001 data/ops-002 -type f \( -name "*-journal" -o -name "*-wal" -o -name "*-shm" \) \| wc -l` | `0`，无附属文件，零写入 | **真实（只读）** |
| 共享入口跨页浏览器验收 | — | **受阻（等待主线 `web.py` 挂载 W2/W3/W4 路由）**：待主线接线完成后补做跨页浏览器验证与最终合并指纹 | — |

**W3 最终文件 SHA-256 指纹**

| 文件 | SHA-256 |
|---|---|
| `pigsy_scout/webassess.py` | `bbe40d4c8ec1dba69c5fa5d4e2ba5b1a4a07fc4ff39b1e14878fdb1a8a63a7ab` |
| `pigsy_scout/webassess_ui.py` | `dc1c14d405be9b02a4955683c33b29784e0cb7af9eab0b16f2946013a1c3a06d` |
| `tests/test_webassess.py` | `60766fe60f5be2175141cda084d3fba68951b2f83403d3348f6db4e905c5d2b2` |

**初见审查**　多疑的读者会提：(1) 「如果一个采购 Scout 运行时有 `fine.inputs_sha256`，但运行后人工清空了 `frozen_inputs` 表，且磁盘同名文件没改，为什么还允许按哈希一致读磁盘文件？」——因为 `sha256` 逐字节相等即证明文件内容与冻结时完全一致，绝非拿不同内容充当旧报价；文件只要改 1 字节就会降级为缺项。(2) 「`webfollow.canonical_opportunity` 若未来支持 `merge_groups`，W3 需透传合并组吗？」——确信度**中**：当前无合并组参数，默认行为与 W4/W5 完全一致；若主线后期启用跨来源归并组，可在 `canonical_opportunity_info` 透传 `merge_groups`。(3) 「`render_run_item_detail` 自身尚未在 `extra_head` 中自动带 `/static/webassess.css`」——已明确写在主线挂载契约第 2 条（或由主线传入 `include_css=True` 兜底，但推荐走 `<link href="/static/webassess.css">` 保持严格 CSP）。

**遗留与待办**　未提交、未推送。待主线 `web.py` 挂载 `AssessmentRouter` 与条目详情插槽后，执行跨页浏览器验收与最终合并指纹登记。

### W3 共享入口集成复验 · 真实浏览器 303 回跳与情景切换（worker 第四轮，2026-12-01/02，待 Codex 复核）

**设置**　同上路径与分支，ZCode GLM-5.4，思考强度低，未提交未推送。主线已把 `AssessmentRouter` 挂进 `web.py`（`App._mount_extensions`），并修复 D5（`_router_response` 把 headers 里的 `Location` 搬到 body）。本轮 W3 只改一处：`render_embedded_section` 默认 `return_to="item"`——主线在 `/runs/<id>/items/<key>` 调的是这个方法而非 `render_item_detail_slot`，原默认 `"assess"` 会让条目页表单提交后跳去独立评估页，改后回到条目详情页。**未修改** `web.py` / `webviews.py` / `webfollow.py` / `workbench.py` / `forum_workbench.py`。

**真实浏览器环境**　`python3 -m pigsy_scout web --port 8811 --replay --workbench-db data/web-w3/workbench.sqlite`（隔离库；采购 `run-c7a29130e6` 10 条、博主 `run-7a421064cc` 6 条，均为录制回放/模拟）。Ego Lite / Chrome，原生表单提交，未用 HTTP 代替过验。证据：`data/web-w3/01…07-*.png`（7 张）、`server.log`。

**关于集成收据里的 W3 失败项**　`data/web-integration/report.json` 记录的 6 个 `test_webassess` 旧用例失败（`test_cli_parity_all_five…`、`test_creator_refuses_tampered_frozen_file…`、`test_normal_form_preserves_all_fields…` 等）对应的是旧修订的测试文件（指纹 `725d0845…` / `aa04a16f…`），已在第三轮整体重写为 12 项；收据里 `webassess_ui.py` 指纹 `0c501982…` 亦为旧值。当前修订下这 12 项全部通过（见下表），其中五候选/缺项/粗排由 `test_frozen_procurement_inputs_survive_disk_replacement_and_match_cli` 与 `test_unverified_fine_inputs_file_never_trusted…` 覆盖，博主旧用例由 `TestCreatorFrozenEvidenceWithoutDiskAndCliParity` 三项覆盖。

**浏览器实测（每步均为 303 自动跳转后的落地页读数）**

| 步骤 | 操作 | 落地 URL | 页面读数 | 结果 |
|---|---|---|---|---|
| 1 | 条目页点「保存为基准估算」 | `/runs/run-c7a29130e6/items/…?active=asm_9d79bfb35ac6`（条目详情页，非空白） | 「收益评估 · #1 基准估算」、`USD 1,062.00`、历史 1 行；试算表单预填 `purchase_quantity_mode=auto`、`other_fixed_cost=0`、未勾选未知 | 通过 |
| 2 | 仅改 MOQ=260 并填依据，提交 | `…?active=asm_9faa810d12ef&compare=asm_9d79bfb35ac6` | 「#2 MOQ 提至 260」、`−USD 858.00`、亏损提示；对比卡 `1,062.00 → −858.00`（`−USD 1,920.00`）、余量 `0 → 60`、峰值 `7,938 → 9,858` | 通过 |
| 3 | 历史表基准行「查看」 | `…?active=asm_9d79bfb35ac6` | 「#1 基准估算」、`USD 1,062.00`、无亏损提示、当前行高亮基准 | 通过 |
| 4 | 基准页点试算行「与当前对比」 | `…?active=asm_9d79bfb35ac6&compare=asm_9faa810d12ef` | 对比卡 `−858.00 → 1,062.00`（`+USD 1,920.00`）、余量 `60 → 0` | 通过 |
| 5 | 打开 `/assessments/asm_9d79bfb35ac6/snapshot-ref.json` | 200 | `opportunity_key=find_tender\|ocds-h6vhtk-07c5d0\|EDC/2026/4493\|*`、`lead_key`、`run_id`、`item_key`、`source_data_class=replay`、`data_class=simulated`、`net_mid=1062` | 通过 |
| 6 | 博主条目页保存基准 | `/runs/run-7a421064cc/items/sim-creator-a?active=asm_4ddf24d44242` | 「#1 博主首批基准」、`USD 2,750.00`、`data-creator-stage=demo`、补货 `off`、确认 `unconfirmed` | 通过 |
| 7 | 勾选补货、填 800 件及全部补货字段，提交 | `…?active=asm_1404e2159266&compare=asm_4ddf24d44242` | 首批仍 `USD 2,750.00`；补货 `USD 9,480.00`（生产 6,800 + 履约 2,800 + 税 0 + 人工 120，「不重复计入设计/打样」）；合并 `USD 12,230.00`、合并峰值 `USD 14,470.00` | 通过 |
| 8 | 博主历史表基准行「查看」 | `…?active=asm_4ddf24d44242` | 「#1 博主首批基准」、`USD 2,750.00`、补货 `off` | 通过 |

取证过程说明（不影响结论，如实记录）：ego 的 `page.click()` 在本环境未触发表单提交与链接导航，改用「聚焦 + 原生 Enter」与 `form.requestSubmit()`，均为浏览器原生提交与 303 跳转；页内 `fetch` 被页面 CSP 拦截属预期。步骤 7 曾有两次未跳转，原因是我用脚本直接改 `checked` 未进入表单数据，改用真实点击复选框后通过。期间用 curl / Node 端 replay 各产生过 1 条非浏览器记录（`asm_254f4cec9c03`、`asm_7ecdf926e701`），已从隔离库删除，不计入证据。`waitForURL` 谓词写反导致两次超时属取证脚本错误，落地页读数均正确。

**最终修订上的测试重跑**

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| W3 组件 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webassess` | `Ran 12 tests in 1.515s … OK`，exit 0 | 回放 / 模拟 / 本机 `ops-001` 只读 |
| W3 组件 3.11.15 | 同上（3.11.15） | `Ran 12 tests in 1.581s … OK`，exit 0 | 同上 |
| M1–M3 + W1 + W3 3.14 | `PYTHONPATH=tests:. python3 -W error::ResourceWarning -m unittest tests.test_replay tests.test_online tests.test_deadline_rule tests.test_ranking tests.test_creator_ranking tests.test_validation tests.test_metrics tests.test_web tests.test_webassess` | `Ran 250 tests in 13.297s … OK`，exit 0 | 同上 |
| M1–M3 + W1 + W3 3.11.15 | 同上（3.11.15） | `Ran 250 tests in 11.412s … OK`，exit 0 | 同上 |
| 全量 `discover` 3.14 | `PYTHONPATH=tests:. python3 -W error::ResourceWarning -m unittest discover -s tests`（日志 `data/web-w3/unittest-3.14.log`） | `Ran 416 tests in 311.216s`，`FAILED (failures=4, errors=8, skipped=2)`，exit 1；**其中 `test_webassess` 0 失败** | — |
| 全量 `discover` 3.11.15 | 同上（日志 `unittest-3.11.log`） | `Ran 416 tests in 339.060s`，`FAILED (failures=3, errors=8, skipped=2)`，exit 1；**其中 `test_webassess` 0 失败** | — |
| 修订绑定 | `shasum pigsy_scout/*.py tests/*.py` 测试前后（`fingerprints-before.txt` / `-after.txt`） | **未能绑定单一修订**：全量运行期间 6 个非 W3 文件被并行改动（`forum_workbench.py`、`webfollow.py`、`workbench.py`、`test_forum_workbench.py`、`test_workbench.py`，新增 `test_webfollow_normal_entry.py`）；W3 三个文件前后一致 | — |
| `data/ops-*` 只读 | `find data/ops-001 data/ops-002 … -journal/-wal/-shm \| wc -l` | `0` | 真实（只读） |

全量剩余 12 项失败均不在 W3：`test_workbench` / `test_forum_workbench` 的限频与配额用例（`test_preview_and_run_share_the_same_quota`、`test_cached_request_succeeds_when_limit_is_already_full` 等）、`test_web.StartupEntry.test_missing_optional_original_starts_with_a_hint`、以及主线新写的 `tests/test_web_integration.py` 四个类（`AttributeError: object has no attribute 'app'`，测试类未完成 `setUp`，发生在调用应用之前；其中 `W3RedirectForwarding` 要验的 303 转发已由上表浏览器步骤 1、2、6、7 实证）。这些属主线/W2.3 在途改动，W3 未修改。

**W3 最终文件 SHA-256**

| 文件 | SHA-256 |
|---|---|
| `pigsy_scout/webassess.py` | `bbe40d4c8ec1dba69c5fa5d4e2ba5b1a4a07fc4ff39b1e14878fdb1a8a63a7ab`（与第三轮相同） |
| `pigsy_scout/webassess_ui.py` | `db69873777d753e697a7f600bd7d30c1bc5b721f352f229d32c32fa056ef049e`（`render_embedded_section` 默认回条目页） |
| `tests/test_webassess.py` | `60766fe60f5be2175141cda084d3fba68951b2f83403d3348f6db4e905c5d2b2`（与第三轮相同） |

**初见审查**　多疑的读者会提：(1) 「浏览器验证用的是隔离库和回放数据，不是真实运营批次。」——是。真实 `ops-001` 只做了只读缺项核实（单测 `test_local_real_operational_missing_inputs_and_distinct_lot_keys`）；真实条目要等主线在正式工作台库跑出运行记录后才能在页面上评估。(2) 「主线调的是 `render_embedded_section` 而非 `render_item_detail_slot`，契约里写的后者还有意义吗？」——两者行为现已一致（默认都回条目页）；`render_item_detail_slot` 保留作为显式入口，主线可不改。(3) 「`tests/test_web_integration.py` 的 W3 用例失败为什么不算 W3 的？」——失败点在 `self.app` 属性不存在，测试尚未触达任何应用代码；主线补齐 `setUp` 后若仍失败再退回 W3。(4) 「情景切换只在同一条目内验证，跨条目/跨运行切换呢？」——跨条目与跨运行派生在单测 `test_final_screening_reject_and_anti_forgery` 里验证为 403，浏览器未重复。

**遗留**　未提交、未推送。`data/web-w3/` 为本机证据目录（含隔离工作台库与 7 张截图），不应进入交付 fixtures。全量回归需待主线工作树稳定后重跑一次以绑定单一修订。


### W2.3 论坛试点 · 退回修正与工作台接入（worker 第二轮，待 Codex 复核）

**设置**　同上轮路径与分支，ZCode GLM-5.4，思考强度低，未提交未推送。新增 `pigsy_scout/forum_workbench.py`、`tests/test_forum_workbench.py`；重写 `pigsy_scout/forum.py`、`tests/test_forum.py`。仍**未改** workbench / web / cli / config / webstore。

**三项退回的根因与修正（代码级）**

| 退回 | 根因 | 修正 | 对照验证 |
|---|---|---|---|
| ① 预览或第二个 Scout 覆盖第一个的命中 | 共享表 `forum_posts` 存了 `matched/hits`，每次采集按当次关键词 UPDATE | 拆成两份：共享库 `forum_identity` 只存 `(site, post_id)` 身份、首见/最近见到、次数；命中、关键词、正文版本写入**当批** `forum_members`（主键 `run_id, site, post_id`）和 `evidence`（`release_id` = 正文哈希）。`fetch_window()` 只返回带命中 的帖子，`freeze_batch()` 才落当批 | `test_two_scouts_sharing_a_connection_keep_their_own_hits`：甲 `custom`→2 命中、乙 `rules`→1 命中，再用第三组关键词预览，两批数量与哈希不变，身份仍 4 条。`test_empty_window_…`、`test_same_posts_without_hits_…`：上一窗 2 命中，本窗 0；本批 `members 0 或 4、matched 0`，旧批复查哈希与当时记录一致。工作台层面 `test_second_scout_and_preview_…`、`test_zero_hit_batch_…` 同样对照 |
| ② 并发同 URL、缓存下限、额度 | 没有在途保护；`cache_seconds` 允许 0；不看 `quota_remaining` | `forum_inflight` 表 + `BEGIN IMMEDIATE` 占位：后来者等待后**重查缓存**，不重复请求；`cache_seconds` 下限 60（低于即拒绝）；请求前 `quota_remaining ≤ 0` 直接 `quota_exhausted` 停止，额度只取响应返回值 | `test_concurrent_same_url_shares_one_request`（真实双线程、同一状态库）：两页各只发 1 个请求，请求记录恰为 2 个 `ok` + 2 个 `cache_hit`；`test_cache_floor_is_one_minute`；`test_quota_zero_stops_further_requests`：第一页报 0 后不再发第二页，下一次触发同样不请求 |
| ③ 错误响应进缓存 | 响应体在解析**之前**就写入缓存 | 先 `parse_response()` 校验（须为对象、无 `error_id/error_name`、`items` 为列表、每条有 `question_id/creation_date`），通过才 `store_cache()`；任何异常都释放在途标记 | `test_api_error_is_not_cached`、`test_bad_json_…`、`test_missing_or_invalid_items_…`、`test_item_without_id_…`、`test_fetch_error_…`：连续两次都真的请求并失败，`forum_cache` 0 行，无残留在途 |

对照中额外抓到并修正：重写时漏了 `has_more` 终止翻页；工作台条目曾从「取到的 5 条」生成，同帖跨页重复时进两次条目，现改为只从冻结后的当批成员生成（取到 5 → 成员 4 → 条目 2）。

**`forum_workbench.py` 代码级事实**

- `register()` 调 `workbench.register_connector("stackexchange-forum", access_modes=("api",), preview_fn=preview, run_fn=run, validate_fn=validate_scout, default_purpose="forum_scouting")`，幂等。
- `ensure_sources(wb)` 按 `source_id` 补两条数据源，已存在的不改：`boardgames-stackexchange-api`（真实，`rate_limit_per_hour=30`）与 `forum-synthetic-replay`（`config.replay_dir=fixtures/forum-synthetic`，有 `replay_dir` 即走 `replay_fetch` 读合成样本，**永不触网**，结果 `data_class=replay`）。
- Scout 规则放在版本配置 `source` 段：`forum_keywords`（逗号文字或数组，按 Scout 各自保存，保存时 casefold 去重）、`forum_window_days`、`forum_min_interval_seconds`、`forum_max_pages`、`forum_pagesize`、`forum_schedule_minutes`（0 不定时，非 0 须 ≥15）。
- `run()` 冻结到工作台分配的 `pool_db`（`workbench-pools/<scout>-<数据类>.sqlite`）的 `forum_members`；共享库在工作台库旁 `forum-shared/<site>.sqlite`。摘要含 `fetched/parsed/requests/cache_hits/batch_members/batch_sha256/matched_sha256/throttle/window_from`。只有命中的帖子成为 `items`，`final_outcome=verify`、`reason_code=forum_keyword_hit`，`reason` 逐个关键词列出标题/正文次数与摘录并附署名说明。`evidence_keys` 用 `source=stackexchange:<site>`、`ocid=<site>:<post_id>`、`release_id=正文哈希`、`raw_sha256`，与 `wb.get_run_evidence()` 读取口径一致（合成回放下 `verified=True`）。
- 框架约束（未改主文件，如实记录）：`_validate_scout_config` 只接受 `procurement/creator`，论坛 Scout 用 `path_type="procurement"`；框架在调用 `validate_fn` **之前**已把用途填成 `procurement_scouting`，所以 `validate_scout` 一律改写为 `forum_scouting`，否则运行会被判 `purpose_mismatch` 阻断。Scout 状态值为 `draft/enabled`。
- 定时：`run_scheduled(wb, scout_id, *, sync, fetch_fn, now_dt)` 先看 Scout 的间隔与最近一次运行的 `observed_at`，未到返回 `started=False` 及原因，到了才 `wb.start_run(trigger_kind="scheduled")`；`due_scouts(wb)`、`tick(wb)` 供调度循环，`start_scheduler(wb, interval_seconds=60)` 起一个守护线程并返回停止函数。工作台框架目前**没有**调度循环，是否在服务启动时调用 `start_scheduler` 由主线决定。

**主文件最少注册说明（给 W2 主 worker）**

1. 在创建 `WorkbenchStore` 的入口模块加：`from . import forum_workbench`，然后 `forum_workbench.register()`；首次拿到 `wb` 后 `forum_workbench.ensure_sources(wb)`（幂等，放每次启动也可以）。需要定时再调 `stop = forum_workbench.start_scheduler(wb)`。
2. 页面可直接复用的服务函数：`preview_scout(wb, scout_id)`（走 `check_source_authorization` + `acquire_rate_limit`，返回与 `wb.preview_source` 同形的 `{ok, auth, rate_limit, preview}`）；`run_scheduled(...)`；`handle(wb, method, path, form)` → `(状态码, JSON)`。
3. `handle` 现有路由：`GET/POST /api/forum/sources`、`POST /api/forum/scouts/<id>/preview`、`POST /api/forum/scouts/<id>/run`（表单 `sync=1` 同步）、`POST /api/forum/scouts/<id>/schedule`、`GET /api/forum/schedule`、`GET /api/forum/runs/<run_id>/members`。页面挂载时把它接到主路由即可；`POST /api/forum/sources` 遇 `mode≠stackexchange-api` 返回 400 与 `unsupported`。
4. 来源页与 Scout 编辑页需暴露上面 `forum_*` 字段；预览列表须显示 `attribution`、作者名、`content_license`、原帖链接（API 条款要求）。
5. 本轮**没有**与正常页面联调：`web.py` 仍是 W1 只读路由，尚未引入 workbench。接口形状已用真实本机 HTTP 服务验证（`RoutesOverHttp.test_routes_over_http`）。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 连接器测试 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_forum` | `Ran 28 tests … OK`，exit 0 | 模拟（合成样本 + 真实线程） |
| 工作台接入测试 3.14 | `… -m unittest tests.test_forum_workbench` | `Ran 25 tests … OK`，exit 0 | 回放（合成样本，真实 HTTP 本机服务） |
| 两套 3.11.15 | `… -m unittest tests.test_forum tests.test_forum_workbench` | `Ran 53 tests … OK`，exit 0 | 模拟 / 回放 |
| 全量回归 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 291 tests … OK`，exit 0（238 + 28 + 25） | 模拟 / 回放 |
| 真实手动运行（经工作台） | 独立工作台库 `data/forum-pilot/workbench.sqlite` + `wb.start_run(sync=True)` | `status succeeded, data_class real, fetched 2, batch_members 2, evaluated_items 0, requests 1, quota_remaining 298, batch_sha256 27f621ff…bdb66`，exit 0 | **真实** |
| 真实定时（间隔内） | `run_scheduled(...)` 紧随手动 | `started=false`，原因「距上次运行 0 分钟，未到 240 分钟」 | **真实**（未发请求） |
| 真实命中 / 真实 backoff / 真实错误响应 | — | **跳过**：真实窗内 0 命中、无 backoff 与错误，不能人为制造；这些路径只有合成测试覆盖 | — |
| 与正常页面联调 | — | **受阻**：W2 页面路由尚未引入 workbench，无可联调页面 | — |

证据位置：`data/forum-pilot/workbench-runs.jsonl`（真实，只含数量与哈希）、`data/forum-pilot/forum-shared/boardgames.sqlite`（真实共享库）、`data/forum-pilot/workbench-pools/`（真实当批）。上轮的 `data/forum-pilot/boardgames.sqlite` 是旧表结构的遗留，未被新代码读取。文件 SHA-256 前 16 位：`forum.py 313a4afbda1793dd`、`forum_workbench.py 9b72de7ab6007372`、`test_forum.py 4e9c0a3995caae78`、`test_forum_workbench.py 031fe4a9996966f1`；合成样本三个文件未变。

数据边界不变：真实帖子只写入本机 SQLite，本轮输出只有数量、状态、哈希；没有把真实标题或正文输出到会话。

**初见审查**　多疑的读者会提：(1) 「`evidence` 表借用了采购库的列名，会不会被别的代码误读？」——只有 `get_run_evidence` 按冻结键读取，且 `source` 前缀为 `stackexchange:`；但同一 `pool_db` 文件里同时存在两套表结构，确信度**中**。(2) 「回放运行写进 `-real` 池文件」——工作台按 `access_mode` 定池路径，回放也是 `api`；回放只发生在测试的临时目录，但若将来有人在正式库上注入 `fetch_fn`，回放成员会与真实成员同库不同 `run_id`——建议主线给 `start_run` 增加显式的数据类参数。(3) 「定时靠轮询 `observed_at`，时钟回拨或两个服务实例同时 tick 会怎样？」——两个实例可各触发一次，间隔判断不是原子的；工作台的 `acquire_rate_limit` 仍兜底每小时的次数。确信度**中**，未做多实例并发测试。(4) 「`start_scheduler` 吞掉异常」——是有意的，失败原因在运行记录里；但 `continue` 不留日志，排查时不方便。(5) 「预览 `limit` 默认 10，但命中统计按整窗算」——`matched` 是整窗命中数，`shown` 是展示数，页面需分别标注。

**剩余项**
- 与正常页面联调并验收：等主线把 workbench 接入 `web.py` 后，在本机走「来源页 → Scout 规则 → 预览 → 手动运行 → 当批成员 → 定时」。
- 主线决定是否在服务启动时调用 `start_scheduler`，以及是否增加显式数据类参数。
- `forum_schedule_minutes` 与 `rate_limit_per_hour` 是两道独立的频率上限，页面需向运营说明。
- 旧结构遗留文件 `data/forum-pilot/boardgames.sqlite`、`runs.jsonl` 保留作上轮证据，不删。

## W2/W4 页面与主线接口契约（`pigsy_scout/webviews.py`）

**模块范围**　独占 `pigsy_scout/webviews.py`、`pigsy_scout/webstatic/app.css`、`pigsy_scout/webstatic/app.js`、`tests/test_webviews.py`；**不修改** `web.py`、`cli.py`、`workbench.py`。所有函数兼容 Python 3.11+，直接复用 `workbench.WorkbenchStore` 与 `workbench.compare_runs`；缺 W4 状态时展示空值 `—`，不编造数字；不复制或伪造旧批次的 Scout 归属。

### 路由、函数与参数契约

| 路由 | 方法 | 视图 / 解析函数（`pigsy_scout.webviews`） | 关键参数与返回 |
|---|---|---|---|
| 共用壳 | — | `render_page(title, body, *, active_tab, sourcebar_html="", notice="", error="", extra_head="") -> str` | `active_tab ∈ ("scouts","sources","batches")`，顶栏含 `/static/boar.png` 与三项主导航（探测流程 `/scouts`、数据源 `/sources`、批次记录 `/batches`） |
| `/scouts` | GET | `render_overview(wb, *, days=30, mode="operational", query="", status_filter="", path_filter="", metrics=None, notice="", error="") -> str` | `metrics` 接收 W4 `FollowStore.overview_metrics(...)` 或 `{total_scouts, active_scouts, discovered, effective, validated, window_days, mode, drilldowns:{key:url}, per_scout:{scout_id:{discovered,effective,validated}}}`；默认下钻至 `/overview/drilldown/<metric>?mode=...&window_days=...`；无 W4 数据或字段为 `None` 时显示空值 `—`，绝不编数字 |
| `/scouts/new` | GET | `render_scout_editor(wb, *, path_type="procurement", source_id=None, stage="source", form_values=None, notice="", error="") -> str` | 9 阶段真实 `<form method="post" action="/scouts">`，含采购（路径 A）/博主（路径 B）/论坛（`forum_*` 按字段）及实施/交付/维护交接字段 |
| `/scouts` | POST | `parse_scout_form(form, *, existing_config=None) -> dict` | `form` 为 `parse_qs(..., keep_blank_values=True)`；返回 `{name, path_type, change_note, base_version_id, create_new_version, config}`，主线调用 `wb.create_scout(...)` → 303 `/scouts/<scout_id>` |
| `/scouts/<scout_id>` | GET | `render_scout_detail(wb, scout_id, *, version_id=None, stage="source", schedule_info=None, scout_metrics=None, notice="", error="") -> str` | 只读 9 阶段配置、版本历史、启停表单、手动/计划运行表单、运行列表与差异对比入口；`schedule_info` 无则显示「未配置计划」 |
| `/scouts/<scout_id>/edit` | GET | `render_scout_editor(wb, *, scout=..., version=..., stage="source", form_values=None, notice="", error="") -> str` | 9 阶段真实 `<form method="post" action="/scouts/<scout_id>/versions">`，支持 `?base=<version_id>` 基于旧版本保存新版本 |
| `/scouts/<scout_id>/versions` | POST | `parse_scout_form(form, *, existing_config=...) -> dict` | 主线调用 `wb.save_scout_version(scout_id, name=..., config=..., base_version_id=..., change_note=..., create_new_version=...)` → 303 `/scouts/<scout_id>` |
| `/scouts/<scout_id>/status` | POST | `parse_status_form(form) -> str` | 返回 `"draft"` 或 `"enabled"`，主线调用 `wb.set_scout_status(scout_id, status)` → 303 `/scouts/<scout_id>` |
| `/scouts/<scout_id>/run` | POST | `parse_run_form(form) -> dict` | 返回 `{version_id, trigger_kind, window_from, window_to, input_override, evaluated_at}`，主线调用 `wb.start_run(scout_id, **parsed)` → 303 `/runs/<run_id>` |
| `/sources` | GET | `render_sources(wb, *, platform="", show_create=False, form_values=None, notice="", error="") -> str` | 可用数据源（授权状态、近 1 小时用量、最近结果）、新增数据源表单、候选平台（Shopify / Amazon SP-API，支持 `?platform=<id>` 无 JS 展开权限说明） |
| `/sources/new` | GET | `render_source_form(wb, *, form_values=None, error="") -> str` | 独立新增数据源表单页，论坛按字段配置（站点、版块/种子 URL、关键词、窗口天数、最小间隔、最大页数、每页条数），非 `stackexchange-api` 明确标「待适配」 |
| `/sources` | POST | `parse_source_form(form) -> dict` | 返回 `{create: kwargs_for_create_source, update: kwargs_for_update_source, config: dict}`，主线调用 `wb.create_source(**parsed["create"])` → 303 `/sources/<source_id>` |
| `/sources/<source_id>` | GET | `render_source_detail(wb, source_id, *, preview_result=None, preview_form=None, form_values=None, notice="", error="") -> str` | 数据源详情/编辑表单（`POST /sources/<id>`）+ 预览表单与预览结果表（论坛展示 `attribution`、署名、许可、整窗命中/展示数、命中依据与原帖外链） |
| `/sources/<source_id>` | POST | `parse_source_form(form, *, existing_source=...) -> dict` | 主线调用 `wb.update_source(source_id, **parsed["update"])` → 303 `/sources/<source_id>` |
| `/sources/<source_id>/preview` | POST | `parse_preview_form(form) -> dict` | 返回 `{purpose, stages, window_from, window_to, file_override}`，主线调用 `wb.preview_source(source_id, **parsed)` → 200 `render_source_detail(..., preview_result=res, preview_form=...)` |
| `/batches`（嵌入）或 `/runs` | GET | `render_runs_section(wb, *, scout_id="", status_filter="", data_class="", limit=50) -> str`<br>`render_runs_page(wb, *, legacy_batches_html="", scout_id="", status_filter="", data_class="", limit=50, notice="", error="") -> str` | `render_runs_section` 返回工作台运行卡片片段，可直接并列嵌入 W1 历史冻结批次页且不退化样式、不伪造旧批次 Scout 归属 |
| `/runs/<run_id>` | GET | `render_run_detail(wb, run_id, *, outcome_filter="", query="", notice="", error="") -> str` | 运行状态/窗口/输入 sha256/授权检查/中断重试按钮（`POST /runs/<id>/retry`）、结果筛选明细表、批次差异对比表单、证据下钻链接 |
| `/runs/<run_id>/retry` | POST | — | 主线调用 `wb.retry_run(run_id)` → 303 `/runs/<new_run_id>` |
| `/runs/compare` | GET | `render_run_compare(wb, *, run_a_id="", run_b_id="", scout_id="", error="") -> str` | 复用 `workbench.compare_runs(run_a, run_b, ver_a, ver_b)`，展示配置变化、汇总变化、状态变化与增删条目 |
| `/runs/<run_id>/items/<item_key>` | GET | `render_run_item_detail(wb, run_id, item_key, *, assess_html="", verify_html="", followup_html="", follow_url="", notice="", error="") -> str` | 复用 `wb.get_run_item(run_id, item_key)`，展示商机明细、冻结证据与原文 sha256 核验；预留 W3/W4/W5 HTML 片段插槽及 W4 入口（默认 `/runs/<run_id>/items/<item_key>/follow`） |

- **错误回显**：POST 校验失败捕 `WorkbenchError` 后，主线将原始 `form` 传给 `form_values`、异常文本传给 `error`，重新调用对应 `render_*` 返回 HTTP 400。
- **静态资源与 CSP**：`pigsy_scout/webstatic/app.css` 增量扩展且保持 W1 选择器不变；`pigsy_scout/webstatic/app.js` 仅作渐进增强（阶段页签切换、增删交接字段行），禁用 JS 时所有表单均原生可提交。主线开放交互页时 CSP 建议 `default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'self'`。

## W4 / W5 最终交付（GLM，2026-12-02 · 定点返工后 · 可冻结）

**设置**　工作目录 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 HEAD `e85873d`，ZCode GLM-5.4、思考强度低，Python 3.14.7 与 3.11.15。改动全部在工作区，**未提交、未推送**。W4/W5 只新增独立模块与测试，**未修改** `workbench.py` / `web.py` / `cli.py` / `webstore.py` / `webassess.py` / `webviews.py` / `forum*.py` / `data/ops-*` / `fixtures/`。主线 `web.py` 已自行挂载 `FollowStore` + `HandoverStore`（GET/POST 均经 `follow_router.dispatch`），本 worker 未对其做任何编辑。

**最终指纹（SHA-256，完整）**

| 文件 | 说明 | SHA-256 |
|---|---|---|
| `pigsy_scout/webfollow.py` | W4.1 验证闭环 + W4.2 首页五项指标/下钻 + 批次复盘/A6 | `3f71d26b72615c71ff8fe3e7e9a907a1c07d526b7c7bbc28e7e1f3e0ff91c90a` |
| `pigsy_scout/webfollow_w5.py` | W5.1 实施→交付→维护 + W5.2 实际收益复盘 | `d3ff926fb782dcf377d2b60587dc631156ec11238ce7162cf3d2cc95d352c239` |
| `pigsy_scout/webfollow_ui.py` | 渲染片段、`FollowRouter`、回环服务 | `afbc09e983277d6580ce1656f0eadb8f513ae78629739f362785a0ccb3549021` |
| `tests/test_webfollow.py` | W4 16 项 | `c0b0c1e5fe95788c70ab2d0929b2e7a8ed45345100a1536ed5675314dee3ed95` |
| `tests/test_webfollow_w5.py` | W5 7 项 | `db347476929d7e3c37eabc30de1509dab93d234c99fc9c098c8245782a267f58` |
| `tests/test_webfollow_normal_entry.py` | 正常入口跨页 2 项 | `5dfd265e9b03906b4d2b7620edd9ca724a92ef66cf2f3db7f33ba6764beec7e2` |

**各轮审查项的收口（均已实现并有断言）**

| 审查项 | 收口 |
|---|---|
| W1 `Store.batches` 是 dict | 改用 `all_batches()` + `batch.spec`；冻结批次按冻结报告显示成员明细。历史批次仅在**显式核实映射**时纳入首页成员（独立查、不乱推归属）；缺成功运行证据不计活跃 |
| `reference_at` 时点 | `_derive_task_at` 同时按事件发生时刻与记录时刻还原当时状态；任务 `status/outcome/quote_deadline_at` 一并按当时值推导。W5 实施按启动时刻校验，昨日实施不能借用今天才录入的推进 |
| 重复公告首次入池 | 按池库 `evidence.observed_at/config_version` 取最早与原版本；运行按时间升序遍历，不按 `list_runs` 最新先抢 |
| 博主每条独立观察 | `_evaluate_multi_cohort_creator`：每条候选按自身首次观察时刻与原版本独立评估；单一批次才走 `metrics.evaluate` |
| 上万运行不截断 | `_all_workbench_runs()` 用 `limit=-1`（已验证 SQLite `LIMIT -1` 不截断） |
| 开询价只用实际 W3 粗排 | 去掉 0.75 回退与 `coarse_pass_override`；`latest_w3_assessment` 必须匹配同 `run_id + item_key`；缺评估 → 拒绝并给 `/assess` 引导，POST 同样不开任务 |
| 冻结博主证据 | `_load_creator_candidate_for_run` 只用 `verified=True` 的冻结件；校验失败**不读磁盘同名文件**。`get_run_evidence` 抛异常直接缺项，不落入兼容分支。仅「明确读成功且确实无快照」的旧行可按原冻结 `input_sha256` 兼容：原件只 `read_bytes` 一次，hash 与解析针对同一份字节（经一次性临时副本交 `creator.load_inputs`，不再二次打开可变原件）。`open_validation_from_run` 与批次复盘不再把 `get_run_item` 顺带返回的 evidence 当作读成功（定点返工 1 + 一行补齐） |
| 共同 canonical key | W3 `webassess.canonical_opportunity_info` 直接复用 `webfollow.canonical_opportunity`（`connector\|item_key`）；W5 再核对 `run_id/item_key` 归属 |
| 禁止/无授权来源零读 | `_run_source_allowed`：按每次运行登记的用途（`auth_check.purpose`）复用 W2 现行 `check_source_authorization`，不只看 policy——撤授权主体、移除该 Scout 用途同样零读；同来源其他合法用途的运行不受影响；恢复后读数可逆（定点返工 2） |
| 不凭空推论性质 | `_classify_scout_data_class` 只认运行记录 `data_class` 与来源登记声明的接入方式（`replay_file`/`api`）；删除读文件猜性质与 `operational` 兜底。无运行且未声明性质的 Scout 两面板都不读 |
| 业务凭据 | 事件 `evidence_ref` 空白必填 + placeholder；W5 表单去掉写死日期/范围/备注/负责人：负责人仅带入 Scout 配置 `validation.default_owner`，其余留空必填，日期以今天为下限保留人工输入 |
| W5 五项 | 实施前已存在（`created_at ≤ started_at`）且归属一致；余量 `leftover_not_counted` 不计收入；首批/补货两套口径（补货不重复一次性设计/打样）；差额归因（量效/率效/固定与税费/残差）；拒收→整改→复验时间线 |
| 人工勾稽 | 给了时薪：`labor_cost ≠ 工时 × 时薪`（容差 0.005）阻断；未给时薪但 **0 工时却有成本**同样阻断，提示填真实工时或把非工时计价支出拆到其他固定费用、人工填 0。不再出现矛盾却宣称已解释（定点返工 3） |
| 交接字段 | 每版本自定义字段在阶段表单可填（必填 `required`）、缺失阻断、版本外字段拒绝；同名列「选填→必填」按必填；填写值与当时字段要求快照写入事件可审计；进行中交接按启动时冻结的版本配置校验 |
| 可查 | 两个正式 GET（`/opportunities/<key>/followup`、`/runs/<id>/items/<key>/follow`）列出全部 actuals（口径/周期/时刻/凭据），`?actual_id=` 切换查看每笔差额，越界 id 回显错误；持久化 `handover.events` 渲染为时间线 |

**验证证据（最终修订上重跑）**

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| W4/W5 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webfollow tests.test_webfollow_w5 tests.test_webfollow_normal_entry` | `Ran 24 tests … OK`，exit 0 | 模拟 / 回放 + 只读真实快照 |
| W4/W5 3.11.15 | 同上，Python 3.11.15 | `Ran 24 tests … OK`（含于下方 213 项） | 模拟 / 回放 |
| 全量回归 3.14 | `PYTHONPATH=tests python3 -W error::ResourceWarning -m unittest test_web test_workbench test_webviews test_webassess test_webfollow test_webfollow_w5 test_webfollow_normal_entry` + `… test_replay test_online test_deadline_rule test_ranking test_creator_ranking test_validation test_metrics test_forum test_forum_workbench` | `Ran 139 tests … OK` + `Ran 283 tests … OK`（共 422），exit 0 | 模拟 / 回放 |
| 回归 3.11.15 | `PYTHONPATH=tests python3.11 -W error::ResourceWarning -m unittest test_validation test_metrics test_web test_workbench test_webviews test_webassess test_webfollow test_webfollow_w5 test_webfollow_normal_entry` | `Ran 213 tests … OK`，exit 0 | 模拟 / 回放 |
| 正常入口跨页（进程内） | `tests.test_webfollow_normal_entry`：经 `web.open_server`（与 `python3 -m pigsy_scout web` 同入口，同源 POST 头校验）走 首页指标 → 商机详情 → W3 引导 → 估算 → 开询价 → 录事件 → 下钻/A6/冻结批次 → W5 实施到复盘 | 通过 | 回放（simulated） |
| 正常入口正式 GET（真实进程） | `python3 -m pigsy_scout web --replay --workbench-db data/web-w4w5/wb/workbench.sqlite --port 8766`，curl 取 5 页 + Ego 浏览器点击切换 `actual_id`，断言全部通过；截图 8 张 | 通过 | 回放（simulated，独立库） |
| W1 两批只读复核 | `ops-001` 3 条 / `ops-002` 20 条，两项比率 `0/0`，快照复算一致；映射前后读数 | 通过 | **真实**（只读） |
| 真实外联 / 真实买家事件 | — | **跳过**：仅本机内部，不代替运营执行外联；所有买家/供应商事件均为标明 simulated 的样本 | — |

证据位置　`data/web-w4w5/`（本机，不应进入交付 fixtures）：`01-followup.html`、`02-run-item-follow.html`、`03-followup-restock.html`、`04-scouts.html`、`05-task.html`（正式 GET 落盘）、`screenshots/01–08*.png`（时间线、历史、补货切换、首页、事件表单）、`seed_demo.py`（生成独立取证库）、`server.log`。

**定点返工收据（2026-12-02，Codex 三项 + 一行补齐）**

| 项 | 修正 | 定点回归 |
|---|---|---|
| (1) 旧记录二次打开可变原件 | 原件只 `read_bytes` 一次并核原 SHA；解析针对同一份字节；`get_run_evidence` 异常直接缺项；`open_validation_from_run`/批次复盘不再把 bundle 顺带的 evidence 当读成功 | `test_w4_review_creator_frozen_evidence_only_no_disk_fallback`：隔离副本（不覆写仓库 fixture）、`mock(get_run_evidence 抛异常)` 断言 `Path.read_bytes` 未被调用且返回缺项、`load_inputs` 抛异常不回退、临时副本清理 |
| (2) 仅看两个 policy | 按运行用途复用 `check_source_authorization` | `test_w4_review_authorization_by_run_purpose_not_policy_only`（撤主体 / 仅撤用途 / 恢复 / 零取数 / 下钻 / 同源其他合法用途）+ `test_normal_entry_authorization_revoked_zeroes_homepage_and_drilldown`（正式入口首页与下钻零读） |
| (3) 0 工时 + 空时薪 + 人工成本 30 | 矛盾输入阻断并说明归因去向 | `test_w5_regression_zero_hours_with_labor_cost_is_blocked`：30 不得入库；拆到其他固定费用后归因残差 0、解释率 ≤ 100% |

返工中发现并一并修正：首版 `_run_source_allowed` 用了未导入的 `workbench` 名且 `except Exception` 吞掉了 NameError，会把合法来源也判为未授权——已改为显式导入且不吞异常（6 个老测试随即转绿，作为旁证）。

**初见审查**　多疑的读者会提：(1) 「禁止来源零读会不会丢历史？」——不丢：运行记录与池库原样保留，只是首页不读；恢复授权后读数立即回来（测试覆盖可逆）。(2) 「`input_sha256` 旧行兼容会不会被绕过？」——只能读运行记录里登记的那个 hash 对应的内容；攻击者改磁盘必须同时改 runs 行，而 runs 行由工作台写锁保护——确信度**中高**。(3) 「人工勾稽容差 0.005」——按两位小数记账足够；若将来有四位小数币种需放宽——确信度**中**。(4) 「博主草稿 Scout 两面板都不显示」是有意为之：无运行、来源未声明性质时，任何归类都是猜测；它仍可在 `/scouts` 列表里看到——确信度**高**。(5) 3.11 兼容只在 3.11.15 一个补丁版实测。

**遗留**　未提交未推送。`web.py` 的 `/opportunities/*/followup` 在 W5 未挂载时返回 501 由主线处理。源文件已按上述指纹冻结，不再改动。

## W2.1 Scout 管理 · W2.2 来源与运行 · 主线交付（GLM，2026-12-01，待 Codex 复核）

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 HEAD `e85873d`，改动全部在工作区、**未提交未推送**。ZCode GLM-5.4，思考强度低。Python 3.14.7（默认 `python3`）与 3.11.15（uv）。本轮会话经多轮 review 返工与集成，上下文用量无法可靠读取，**建议复核后换新会话**。

**主线范围与指纹**（sha256 前 16 位，均为本记录对应修订）

| 文件 | 归属 | 指纹 | 说明 |
|---|---|---|---|
| `pigsy_scout/workbench.py` | 主线 | `66be2818c61b417b` | 可写数据层、授权、原子限流、连接器注册、后台运行引擎、冻结证据 |
| `pigsy_scout/web.py` | 主线 | `3f1a01663de1b768` | 正常 GET/POST 路由整合；页面全部委托 `webviews`，**已删除**临时内置 W2 页面与备用路由，无假数据 |
| `pigsy_scout/cli.py` | 主线 | `f06d5891402ecaf1` | `web` 子命令新增 `--workbench-db` / `--read-only`（+11/−1，其余命令未动） |
| `tests/test_workbench.py` | 主线 | `94db686d56b9db89` | 26 项运行引擎回归（下表反例全覆盖） |
| `pigsy_scout/webviews.py` | 页面 worker | `a1bfb58383e2b941` | 生产页面模块，主线只调用 |
| `pigsy_scout/forum_workbench.py` / `webassess_ui.py` / `webfollow_ui.py` | 各自 worker | `0d984237…` / `0c501982…` / `7297c0ec…` | 经主线挂载，未修改 |

**正常启动**（仓库根目录）：`python3 -m pigsy_scout web`　默认即完整工作台，`/` → `/scouts`。`--replay` 历史批次改用随库演示样本；`--workbench-db PATH` 指定独立库；`--read-only` 退回纯 W1 只读。工作台与运行样本只写 `data/workbench*.sqlite`、`workbench-pools/`、`forum-shared/`、`webfollow-demos/`，**绝不写 `data/ops-*` 或 `fixtures/`**。

**路由与挂载**（均限回环、校验 Host）：W1 `/batches*` 保持只读（POST → 405）；W2 `/scouts`（GET/POST）、`/scouts/new`、`/scouts/<id>`、`/scouts/<id>/edit`、`/scouts/<id>/versions|status|run`（POST）、`/sources`（GET/POST）、`/sources/new`、`/sources/<id>`（GET/POST）、`/sources/<id>/preview`（POST）、`/runs`、`/runs/<id>`、`/runs/compare`、`/runs/<id>/retry`（POST）、`/runs/<id>/items/<key>`；W3 `AssessmentRouter.dispatch`、W4/W5 `FollowRouter.dispatch`、论坛 `forum_workbench.handle` 均在 W2 之前匹配（`/runs/<id>/items/<key>/follow|assess` 比 W2 更具体）。模块缺失只少对应区块，不影响主线启动。

**本机写入来源保护**　POST 校验 Origin、Sec-Fetch-Site、Referer：跨站、`Origin: null`、`Sec-Fetch-Site: cross-site` 任一命中 → 403。**修复**：交互页此前整页 `Referrer-Policy: no-referrer`，真实浏览器原生表单被误判 403；现交互页改为 `same-origin`（保留浏览器原生 Origin 供核对），W1 只读页保持 `no-referrer`。CSP 交互页为 `default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'self'`。

**供 W3/W4/W5 复用的标识与方法**（`workbench.WorkbenchStore`）

| 用途 | 调用 | 返回 |
|---|---|---|
| 商机标识 | `item_key` ＝ 采购 `"<ocid>|<round_id>|<lot_id>"`、博主 `candidate_id`、论坛 `"<site>:<post_id>"` | 跨版本稳定；URL 中需 `quote(safe="")` |
| 单商机冻结包 | `get_run_item(run_id, item_key)` | `{scout:{scout_id,name,path_type,status}, version, run, item, evidence}` |
| 当批证据 | `get_run_evidence(run_id, item_key=None)` | 严格按该 run 的 `evidence_keys`；采购含 `buyer_id`、`buyer_name`、`raw_sha256`、`verified`/`verify_status`；博主含 `authorization`/`candidate` 原件与哈希，磁盘同名替换后仍原样可复查，哈希不符返回 `None`，**不越权补全** |
| 条目字段 | `item.final_outcome`（pass/reject/verify/blocked）、`item.reason`、`batch_release_ids`（当次命中）、`basis_release_ids`（决定依据）、`decision_evidence_refs`、`buyer_id` | 页面可分别定位当次命中与决定依据 |
| 运行字段 | `run.data_class`（real/operational/replay/simulated）、`ingest_channel`、`window_mode`、`evaluated_at`/`evaluated_at_mode`（runtime_frozen/configured/override）、`input_sha256`、`summary.input_verification` | 真实/录制属性随运行冻结 |
| 版本对比 | `compare_runs(run_a, run_b, ver_a, ver_b)` | `config_changes`、`metric_deltas`、`changed_items`（结论变化）、`reason_only_changes`（结论不变仅理由补充）、`added/removed_items`、`explanation` |
| 来源/限流 | `check_source_authorization(source, purpose)`、`acquire_rate_limit(source_id, limit, trigger)` | 授权三态；`BEGIN IMMEDIATE` 内原子计数并占位，预览/手动/定时/重试/在线分页每页共用 |
| 扩展挂载 | `register_connector(...)`、`web.register_web_extension(fn)`、`App.add_route/add_nav_tab` | W2.3/W3/W4 挂载点 |

**review 退回项复验**（`tests/test_workbench.py`，每项对应反例）

| 退回项 | 反例与结果 | 测试 |
|---|---|---|
| 当批成员误读历史池 | 回放 10 条后再跑空窗口：当批 **0** 成员、`pool_evidence_total` 仍 10 不混入；API 空窗口 `auto_empty` 零请求；跨页重复命中 `inserted 1 / existing 1`、成员 1 | `BatchMembership` |
| 自动窗口只在内存 | 推进游标并入库后、写结果前崩溃 → `failed`；重试复用已持久化 `08:00–09:00`（而非重算的 `09:00–10:00`），`inserted 0 / existing 1` | `InterruptedRun` |
| 第二实例误判中断 | 实例 A 运行中（fetch 阻塞），同工作区实例 B 拿不到写锁：`mark_interrupted_runs()==0`，A 仍 `running` 并最终 `succeeded`；A 退出后新实例才把遗留 `running` 标为可重试 | `InterruptedRun` |
| 版本/运行事务外读取 | 8 线程并发保存得到唯一 `v2…v9`；已运行版本 `create_new_version=False` 仍强制分支且原配置不变 | `VersionAtomicity` |
| 限流检查与占位分离 | 配额 1、12 线程并发：**恰 1 个通过**，`source_requests` 仅 1 行；在线两页实际 2 次 HTTP → 扣 2 次 | `RateLimit` |
| 默认评估时点 | 留空直接运行：`evaluated_at_mode=runtime_frozen`，`evaluated_at == observed_at`，10 条全部评估（9/1/0） | `AuthorizationAndDefaults` |
| 禁止用途须先于开文件 | monkeypatch `builtins.open`：`forbidden` 来源运行与预览均 `blocked`，**未打开**来源文件 | 同上 |
| 停用拒绝定时 | `draft` + `scheduled` → `WorkbenchError` 且不留运行记录；`manual` 照常 | 同上 |
| 手动窗口时长上限 | 超过 `max_window_minutes` → 拒绝 | `RateLimit` |
| 更正公告 | 当批成员 1 个 OCID；更正公告 11-2026 为 `batch_hit`，原公告 10-2026 为 `prior_decision_basis`；规则按轮次逐条评估（原轮 `pass`、更正轮 `reject`） | `BatchMembership` |
| 回放同名替换 | 首次 `matched`；磁盘替换后重试 `restored_from_frozen`，仍按原输入 10 条复现，`input_sha256` 不变 | `FrozenInputs` |
| 博主授权冻结 | 原输入被改成 `commercial_use=forbidden` 后，首次运行的冻结 `authorization` 不受影响；篡改哈希 → `verified=False`、`authorization=None` | 同上 |

**主线在排错中另外发现并修复的缺陷**　(1) `compare_runs` 原先把「理由文字变化」并入「状态变化」，页面会把 8 条真实结论变化报成 10 条——现拆为 `changed_items` 与 `reason_only_changes`，解释文案分别计数。(2) `_compute_auto_window` 收到带时区的 `now_dt` 时与伦敦无时区时刻比较崩溃——现先转伦敦墙钟。(3) 重试原先把沿用的 `evaluated_at` 误标为 `override`——现沿用原 `evaluated_at_mode`。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| W2 引擎回归 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_workbench` | `Ran 26 tests … OK`，exit 0 | 回放 / 模拟（fetch 替身） |
| W2 引擎 + W1 回归 3.11.15 | `python3.11 -W error::ResourceWarning -m unittest tests.test_workbench tests.test_web` | `Ran 67 tests … OK`，exit 0（26 + 41） | 回放 |
| 全量回归 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | 见下方「全量回归」行 | 回放 / 模拟 |
| 真实进程 HTTP | `python3 -m pigsy_scout web --port 8822 --replay --workbench-db data/web-w2/mainline-wb.sqlite` | `/`→303 `/scouts`；`/scouts` `/batches` `/sources` `/batches/web-demo` 200；`POST /batches` 405；跨站四变体均 403；同源原生表单 `POST /status` 303 | 回放（隔离库） |
| 关页重开同一运行 | 上一个进程（8821）发起 `run-df5fad4a62` 为 `运行中`；**新进程**（8822）重开为 `已完成`，20 条明细链接 | 通过 | 回放 |
| 幂等重试 / 改一条件 | 重试 `inserted 0 / existing 10`，同一 `input_sha256`；v2 改 `title_keywords=Water`：9/1/0 → 1/9/0，对比页 `结论变化 8 条…另有 2 条结论不变但理由补充` | 通过 | 回放 |
| 浏览器真实按钮（ego-browser，任务空间 27） | 新建（点「创建草稿」）→ 启用 → 「立即运行」（**不填任何时间**）→ 离开页面 → 重开同一运行 `已完成` → 编辑页只改标题关键词保存 v2 → 运行 v2 → 对比页 → 点「中断重试 / 幂等重跑」得 `新增入池 0 · 去重复用 10`；截图 `data/web-w2/screenshots/01–09` | 通过，12 步 | 回放 |
| 历史资料未改动 | `find data/ops-* fixtures/web-demo fixtures/fts-2026-11-30.json … shasum` 前后比对 | **179 个文件逐一相同**，无 `-journal/-wal/-shm`；`00-before.sha256` / `10-after.sha256` | 真实（只读） |
| **真实 Find a Tender 在线采集** | — | **跳过**：本轮所有在线分页用 `fetch` 替身验证（限流、分页、窗口持久化）；未对官方接口发真实请求，避免在验证期间消耗配额。待 Codex 指示后单独补一条真实运行 | — |
| 真实博主运营输入 | — | **跳过**：只用 `fixtures/m2/simulated-creator-base.json`（simulated）；未读取本机真实运营记录 | — |
| W4 `/review` 页 | — | 集成时曾因 `webfollow.list_frozen_batches` 调 `w1_store.batches()`（W1 的 `Store.batches` 是 dict）抛 TypeError；主线已让 `/scouts` 的 W4 指标失败不致崩页（按契约显示空值）。全量回归最终通过，该页以 W4 worker 的最终修订为准 | — |

全量回归 3.14：`Ran 365 tests … OK`，exit 0（139.7 s；W1 41 + W2 引擎 26 + 其余各 worker 模块），零失败。日志 `data/web-w2/11-regression-3.14.log`

**初见审查**　多疑的读者会提：(1) 「在线采集没有真实跑过，怎么算交付？」——限流按页、窗口持久化、中断恢复都用替身覆盖了逻辑，但真实接口的响应形状、`backoff`、配额头未经本轮实测，**确信度中**；这是本记录最大的缺口。(2) 「flock 写锁能跨机器吗？」——不能，只防同一台机器上的多实例；本工具定位本机单用户，够用——确信度**中高**。(3) 「`existing` 在 v2 运行里是 10 而不是 0，会不会把 v1 的数据算进 v2？」——不会：`existing` 是池库去重计数，v2 当批成员严格来自 v2 本次取得的 10 条证据键，`batch_hit` 逐条冻结——确信度**高**。(4) 「采购路径新建页默认选中的是论坛数据源」——这是页面 `<select>` 按创建顺序排列、论坛源先注册所致，属 `webviews` 的事，主线未改；建议默认按路径类型选中匹配的来源——确信度**高**（已复现）。(5) 「运行页要手动点刷新才更新」——页面设计如此（无轮询脚本，CSP 禁止 connect-src），关页重开后状态正确；若要自动刷新需放开 CSP 或加 `<meta refresh>`，未做。(6) 「为什么 `compare_runs` 要区分理由变化？」——真实浏览器复现：改关键词后 2 条结论未变只多了附加说明，若混在一起用户会把「8 条变化」读成「10 条变化」。

**遗留与建议（未实现）**　未提交未推送。`data/web-w2/` 为本机证据目录（含截图与隔离库），不应进入 fixtures。建议：采购新建页默认数据源按路径匹配；运行页加可选自动刷新；真实在线运行补一条带时间窗的证据；`allow_reuse_address=False` 使同端口快速重启偶发 `Errno 48`（W1 有意为之，未改）。

### W2.1 Codex 复核 · 通过

已核对独立浏览器、主线运行截图和默认权重的落库读数。采购、博主两条路径按默认值创建后运行数均为 0。浏览器走通启用、运行、离开再打开、编辑另存 v2、查看旧版与逐项对比，改变标题关键词后结果由 9 条通过变为 1 条。修复后的真实表单不再因同源检查或默认权重精度拒绝保存。主线复核基于 `workbench.py 66be2818`、`web.py 3f1a0166`，默认表单独立证据见 `data/web-ui/02-r3-01-default-weights-db.txt` 与同目录截图。W2.2 的来源继承、历史证据、真实连接与 W3 经济输入仍单独复验，后续集成须保留上述页面行为。

### W2/W4 页面呈现 · 页面 worker 交付（待 Codex 复核）

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，改动全部在工作区、**未提交未推送**。ZCode GLM-5.4，思考强度低。Python 3.14.7（`python3`）与 3.11.15。独占文件：`pigsy_scout/webviews.py`、`pigsy_scout/webstatic/app.css`、`pigsy_scout/webstatic/app.js`、`tests/test_webviews.py`；未改 `web.py` / `cli.py` / `workbench.py`。主线 `web.py` 已按上文「W2/W4 页面与主线接口契约」委托 `webviews`，本轮据主线实际调用形状对齐了三处：`render_runs_section` 增加 `legacy_batches_html`、`/runs` 筛选参数名为 `status`、新建页接受 `path_type=forum`；`_extract_overview_metrics` 按 W4 `overview_metrics` 真实返回形状（`stats` + `drilldown`）读取。

**实际改动**（sha256 前 16 位）

| 文件 | 行数 | 说明 | 指纹 |
|---|---|---|---|
| `pigsy_scout/webviews.py` | 2539 | 首页五项 KPI 与列表、9 阶段新增/编辑表单（实施/交付/维护交接字段可增删）、Scout 详情（启停、手动/计划运行、版本历史、只读配置）、数据源列表/新增/详情/预览（候选平台、论坛按字段配置、未适配提示、Stack Exchange 署名与许可）、运行列表/详情（结论与关键词筛选、重试）、批次差异对比、证据下钻与 W3/W4/W5 插槽；表单解析 `parse_*` | `0f169d9d009228ba` |
| `pigsy_scout/webstatic/app.css` | 715 | 仅在 W1 样式之后追加（`.btn/.kpi-*/.stage-*/.form-grid/.platform-*` 等），W1 既有选择器未改 | `78eb6eb2fca87071` |
| `pigsy_scout/webstatic/app.js` | 72 | 渐进增强：阶段页签切换、交接字段增删行、表单校验失败时切回所在阶段；禁用 JS 时全部面板纵向展开、表单原生可提交 | `ce9cf2e52d0c6401` |
| `tests/test_webviews.py` | 784 | 组件 + 自建挂载 + **主线 `web.open_server()` 真实挂载**三类测试 | `5c96986187f59ff9` |

**r3-01 默认权重阻断 · 已修**　根因：粗排四个权重输入写成 `min=0.01 step=0.05`，合法值只能是 0.01、0.06、…、0.36，默认 0.35/0.25/0.25/0.15 全部 `stepMismatch`，浏览器原生校验拦截提交且无提示。修正：权重与粗排阈值改为 `step="any" min="0"`，与 `_validate_scout_config` 一致（权重只要求正数、阈值 0–1）。回归 `test_default_forms_pass_native_checkvalidity_without_editing_weights`：对采购与博主两个新建页的全部 `type=number` 输入核对默认值落在 min/max/step 网格上，并把默认权重原样解析后经 `wb.create_scout` 校验通过。浏览器实测见下表。

**顺带发现并修正（我方文件内）**　主线记录初见审查第 (4) 条「采购新建页默认选中论坛数据源」已复现并修正：采购路径的候选数据源把论坛源排后，默认选中 Find a Tender。影响：修正前，采购路径只填名称直接保存并运行，会实际调用论坛实时接口（本轮验收中的 `scout-23dd852ba5` v1 即如此，见下「需知」）。回归 `test_procurement_new_page_defaults_to_find_a_tender_not_forum`。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 页面 + W1 回归 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webviews tests.test_web` | `Ran 53 tests … OK`，exit 0（页面 12 + W1 41） | 回放 / 模拟 |
| 同上 3.11.15 | 同上 | `Ran 53 tests … OK`（最终修订） | 回放 |
| 全量 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | 第二次 `Ran 364 tests … OK`；第一次 `1 failure + 8 errors` 未复现、未定位（发生在并行 worker 测试也在变动期间），日志未保留 | 混合 |
| 主线真实挂载 HTTP | `tests.test_webviews.MainlineMountedTests`（`web.open_server(0, …, replay=True, workbench_db=临时库)`） | 新增→400 回显→启用→运行→筛选→证据下钻（含 W3 插槽）→重试→编辑保存新版本→差异对比→论坛预览；`/batches` POST 仍 405；均通过 | 回放 |
| r3-01 浏览器 · 采购 | 正常入口 `python3 -m pigsy_scout web --port 8791 --workbench-db data/web-ui/workbench-ui-acceptance.sqlite`；浏览器 `checkValidity()` → 仅填名称 → 实点「创建草稿」 | 四个权重 `0.35/0.25/0.25/0.15 step=any valid=true`，填名后 `checkValidity=true`，303 到 `scout-23dd852ba5`，页面提示「Scout 已保存为草稿」；库中权重为默认值、`runs 0` | 回放（工作台隔离库） |
| r3-01 浏览器 · 博主 | 同上 `/scouts/new?path_type=creator` | 同样通过，303 到 `scout-1c73ce721c`；默认模型 `creator_product@1.0.0`、数据源 `creator-operator-file`；库中权重为默认值、`runs 0` | 模拟 |
| 默认数据源复核 | 修正后重启服务，浏览器读取采购新建页 | `find-tender-api` | — |
| 主要筛选 | `/scouts?status=draft&path_type=procurement`、`/runs/<id>?outcome=pass` | 列表行 2→1；运行明细 10→0（关键词 printing 无命中，与差异页一致） | 回放 |
| W1 历史页不退化 | 同视口 1280px：主线 `--read-only` 的 `/batches` 与工作台 `/batches` 对照 | 历史批次表渲染逐项相同（均 2 批、3/20 线索、0/0）；工作台页在其下方另列运行卡片 | 真实（只读） |

证据位置：`data/web-ui/`（本机，不应进 fixtures）——`01-server.log`、`02-r3-01-default-weights-db.txt`、`03-run-ids.txt`、`04-server-readonly.log`、`screenshots/01`–`14`（01/02 为两条 r3-01 创建成功页，09 为 W1 只读对照，14 为修正后的采购新建页）。

**需知**　(1) 验收中的 `scout-23dd852ba5` v1 运行（`run-a1c1bc5fab`）在默认数据源修正**之前**发起，实际以 `trigger=manual` 调用了一次 Board & Card Games Stack Exchange 实时接口（只读 GET，在来源允许用途内）；v2（`run-c2dbbb293f`）为 Find a Tender 回放。两者只写入隔离库 `data/web-ui/workbench-ui-acceptance.sqlite`。(2) 首页 KPI 在 W4 已接入时显示 W4 实算值（本例有效/通过验证为 0），未接入时显示「—」；两种情况均不估算。(3) 浏览器截图环节两次报 `UnknownVizError`，均为截图调用本身，页面操作已生效，重拍成功。

**初见审查**　多疑的读者会提：(1) 「r3-01 只测了两个新建页，编辑旧版本页呢？」——编辑页与新建页共用同一段粗排面板生成代码（`panel_coarse`），输入属性相同；但旧版本若保存过不在网格上的历史值，`step="any"` 下也合法，**确信度高**。(2) 「3.11 是否在最终修订上跑过？」——是，53 项通过，**确信度高**。(3) 「全量首跑的 9 个失败是什么？」——未定位，第二次全绿；不能排除并行 worker 测试的时序问题，也不能证明与我方无关，**确信度低**。(4) 「`/batches` 历史批次表首列逐字折行」——1280px 下 W1 只读路径完全相同，是主线 `_legacy_batches_html` 表格列多的既有表现，非本次退化；1700px 下正常。(5) 「运行页不自动刷新」——与主线一致，页面提供「刷新状态」按钮。

**遗留与建议（未实现）**　未提交未推送。建议：`/batches` 历史表在窄视口下可考虑允许首列换行或横向滚动；论坛新建 Scout 的关键词为空时保存会被 `validate_scout` 拒绝，页面已有 400 回显但未做前置必填提示。

### W2.3 论坛试点 · 第二轮复核四项修正与工作台复验（worker 第三轮，待 Codex 复核）

**设置**　同前，ZCode GLM-5.4，思考强度低，未提交未推送。改动文件：`pigsy_scout/forum.py`、`pigsy_scout/forum_workbench.py`、`tests/test_forum.py`、`tests/test_forum_workbench.py`、`fixtures/forum-synthetic/page-1.json`、`page-2.json`。未改 workbench / web / cli / config / webviews。

**四项的根因、修正与对照（代码级）**

| 项 | 根因 | 修正 | 对照验证 |
|---|---|---|---|
| ① 真实与录制共用缓存/帖子/额度 | 共享库路径只按 `site`；对真实来源注入 `fetch_fn` 时输入标识仍是 `live` | 库路径改为 `forum-shared/<site>-<key>.sqlite`：真实固定 `live`，回放目录按内容指纹 `replay-<16位>`，注入的 fetch 取 `replay_fingerprint` 属性或其限定名。backoff/额度另放 `api-<key>.sqlite`：官方按来源 IP 共享，所以所有真实站点共用 `api-live.sqlite`，每个录制输入各用各的 | `test_same_site_inputs_…`（一份录制报额度 0，另一份照常请求，缓存互不可见，双向）；`test_live_connections_share_backoff_and_quota_by_ip`（另一站点受同一 backoff 与额度约束）；`test_live_and_replay_inputs_on_same_site_are_isolated_both_ways`、`test_two_recordings_with_same_site_are_isolated`（工作台层，库文件恰好 2 个，标题改动互不可见，批次哈希不同） |
| ① 额度耗尽的恢复 | 原来到 0 就永久停止 | 记录 `quota_resume_at = now + quota_retry_seconds`（默认 900，配置项 60–86400）；到点放行一次探测，任何响应带回正额度立即恢复。官方没写明每日额度的重置时刻，所以用保守等待而不是猜零点——确信度**中** | `test_quota_exhaustion_recovers_after_retry_interval`：899 秒仍拒绝、901 秒放行、额度回到 5 后不再等待 |
| ② 署名与许可 | 预览把作者填进 `buyer`、许可填进 `deadline`；`evidence_count` 用关键词个数 | 预览与运行条目：`buyer=None`、`deadline=None/""`，`author_name / author_link / content_license` 为独立字段；`evidence` 表 `buyer_id/buyer_name` 留空并增加署名与许可列；每个命中帖子 `evidence_count=1`、一条 `evidence_keys`、`release_ids=[正文哈希]`，关键词次数只在 `matched_keywords/hits` 里 | `test_items_keep_attribution_apart_from_buyer_and_deadline`（2 个关键词、证据数 1，证据条数等于条目数，买家为空） |
| ③ 冻结窗口 | 之前只按观察时刻推下界，没有上界 | 请求同时带 `fromdate` 与 `todate`；运行取 `run_row.window_from/window_to`，没持久化时由 `observed_at` 推出（重试沿用原 `observed_at`，所以界相同）；客户端对**上界**硬拦截，晚于上界发布的帖子计入 `excluded_outside_window` 而不入批。请求里的上界按 UTC 日分桶（同一天地址稳定、缓存可命中），真实上界仍逐条拦截。**下界不在客户端拦**：静态合成样本的日期早于任何真实观察窗，硬拦会让随库回放永远为空；下界由接口按 `fromdate` 过滤，录制输入可能含早于窗口的帖子——已知不对称，确信度**中** | `test_posts_after_frozen_upper_bound_do_not_enter_batch_even_on_retry`（工作台：晚一天的帖子被拦，重试条目与哈希相同）；`test_posts_after_upper_bound_are_excluded_and_url_is_stable_within_a_day` |
| ④ 冻结完整版本 | 成员表只存正文哈希；同 run 重写会覆盖 | 增加 `version_sha256`（标题、正文、标签、署名、许可、链接、发布时间的规范化 JSON）；`batch_members()` 逐条校验 `intact`（版本哈希一致）与 `hits_reproduced`（用存下的标题正文能复现命中）；同 run 同帖再次写入：版本相同不动，不同则保留先冻结的版本并写 `forum_member_revisions`；`batch_sha256` 改为覆盖完整版本哈希（对照中发现只改标题时两批哈希相同） | `test_frozen_version_is_verified_and_same_run_is_not_overwritten`（改标题可检出、改命中可检出、修订可追、路由返回 `intact` 与 `revisions`）；`test_same_run_keeps_first_version_and_records_revision` |

顺带：合成样本发布时间改为确定的过去（2023-11-14），原来约在 2027，加上界后会被整批拦掉；`find_hits` 改为对反转义后的标题匹配，使命中可由存下的字段复现。

**与主线的对接事实**　主线已把 `forum_workbench.register()/ensure_sources()` 接进 `web.py` 的 `_mount_extensions`，POST 先经 `forum.handle`（非论坛路径返回 404 后继续），`workbench` 已接受 `path_type="forum"`，我的测试已切到它（`procurement` 仍可用）。页面实际 POST 路由是 `/sources`、`/scouts`、`/scouts/<id>/status`、`/scouts/<id>/run`、`/sources/<id>/preview`，写入要求同源头（Origin/Referer/Sec-Fetch-Site）。`get_run_evidence` 现在还读 `buyer_id` 等列，我的 `evidence` 表已补齐同名列。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 论坛两套 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_forum tests.test_forum_workbench` | `Ran 68 tests … OK`，exit 0（连接器 33 + 工作台 35） | 模拟 / 回放 |
| 论坛两套 3.11.15 | 同上 | `Ran 68 tests … OK`，exit 0 | 模拟 / 回放 |
| 全量回归 3.14 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 365 tests … FAILED (failures=5, errors=1)`，6 项全在 `test_webassess`（收益评估会话在途），论坛相关 0 失败 | 他人在途 |
| 页面联调（真实服务进程） | `python3 data/forum-pilot/page_joint.py`（`python -m pigsy_scout web --replay --workbench-db data/forum-pilot/web-joint.sqlite`） | exit 0，17 步全通过：来源页含 Stack Exchange；新建合成录制来源；来源预览；新建论坛 Scout 并启用；按 Scout 预览（4 条、2 命中、`buyer=null`、署名与许可独立、`data_class=replay`）；运行 `succeeded`（4 名成员、2 条目、`batch_intact=4`、窗口上下界、哈希 `531cd943…`）；条目 `buyer=null / deadline_raw="" / evidence_count=1`；成员路由 `intact=4、revisions=0`；条目页与运行页；定时被拒（未到 60 分钟）；`/api/forum/schedule` 为空；`rss` 接口返回 400 `unsupported`，页面表单保存为「待适配」 | 回放（合成样本，真实 HTTP） |
| 真实复验（经工作台） | 独立库 `data/forum-pilot/workbench.sqlite`：`create_scout(path_type="forum")`、`start_run(sync)`、`retry_run`、`run_scheduled` | 手动 `succeeded`，`input=live`，1 个请求，2 名成员、`batch_intact=2`，0 命中，窗口 2026-11-01..2026-12-01T15:26:20Z，`batch_sha256 130bced3…a24b0`，`quota_remaining 297`；重试 `succeeded`，命中缓存 1、哈希**相同**；定时 `started=false`（未到 240 分钟）；共享目录只有 `api-live` 与 `boardgames-live` 两个真实库 | **真实** |
| 真实命中 / backoff / 错误响应 / 额度耗尽 | — | **跳过**：真实站点未出现，不能人为制造；仅合成测试覆盖 | — |

证据位置：`data/forum-pilot/page-joint-steps.txt`（17 行 JSON）、`page_joint.py`、`web-joint.sqlite`（回放）、`workbench-runs.jsonl` 末行（真实，只含数量与哈希）。SHA-256 前 16 位：pigsy_scout/forum.py d53e372d9ac56cd5；pigsy_scout/forum_workbench.py 0d98423768f788ac；tests/test_forum.py 639d38d79335798d；tests/test_forum_workbench.py 6b70dd71c77f7f32；fixtures/forum-synthetic/manifest.json 6b6e02fc762d4aa8；fixtures/forum-synthetic/page-1.json 511dae23b62a580e；fixtures/forum-synthetic/page-2.json ed62c9d925bb6772；。

**页面联调中看到、属主线范围、未改的几点**（只记录）(1) `GET /sources/<id>` 页面没出现 `CC BY-SA 4.0` 字样，来源预览页与条目页也没显示作者名——API 条款要求展示时标明来源并保留署名与许可，数据已在接口返回的 `author_name / content_license` 里，页面需补显示。(2) 新建来源与 Scout 的成功响应是 200 成功页而不是 303，与运行、状态接口（303）不一致。(3) 页面路由表 `W2_POST_ROUTES` 仍列着 `/sources/new`、`/scouts/new`，与实际处理路径不一致。(4) `python -m pigsy_scout.web` 不启动服务也不报错（exit 0），入口是 `python -m pigsy_scout web`。

**初见审查**　多疑的读者会提：(1) 「下界不拦，录制里很旧的帖子会进批」——是，已在 ③ 写明；真实接口自己过滤。(2) 「额度恢复等 15 分钟是猜的」——是保守值，可配；任何正额度响应会立即恢复。(3) 「注入 fetch 的指纹靠限定名，两个同名闭包会撞」——会；调用方应设 `replay_fingerprint`，测试里已这么做。确信度**中**。(4) 「页面联调只走了 happy path」——是；阻断、限流、零命中的页面表现只有服务层测试覆盖。

**剩余项**
- 主线补页面上署名与许可的显示；统一来源/Scout 保存的响应方式；清理过期的路由表。
- 真实命中、backoff、额度耗尽仍无真实样本。
- 全量回归须等收益评估会话稳定后重跑取干净结论。

## 独立联验（专职验收 · 2026-12-01 · 待 Codex 复核）

**设置**　ZCode GLM-5.4、低；路径同上，HEAD `e85873d`，未提交未推送、未改生产代码与源码测试。隔离库 + `--replay`（最终一轮端口 8795），独立浏览器空间，未写 `data/ops-*`，未外联。**收据**：`data/web-integration/report.json`（结构化，含指纹与截图索引）、`data/web-integration/screenshots/`。

**已退回并复验通过**：交互页 `Referrer-Policy: no-referrer` 致同源表单 `Origin: null` → 全部 POST 403（对照实验 `tmp/echo/`）；主线调用 `webviews.render_*` 关键字不符致 4 个 GET 崩溃；W2.3/W3/W4 路由未挂载。

**run3 浏览器通过**：新建采购/博主 Scout（保存零采集）、启用、编辑出 v2、后台运行、关页重开同一运行、改筛选重跑 `/runs/compare` 解释 9→1、证据 sha256 核验、导航/Logo；论坛合成回放预览（署名/许可/原帖链接）；W3.1 `1,062→−858`、余量 60、真实缺项「待核实」；W3.2 补货 2,340 不含一次性设计/打样；W4.1 确认→有效报价→按该报价推进、重复事件幂等；五项面板 1/1/10/1/1；A6 5/100、5/10、2/5；ops-001/002 首日快照 3/20、0/0、复算一致。

**仍开放（交回主线）**：① `webviews.py:1177-1183` 权重默认值不满足 `min=0.01 step=0.05`，浏览器原生拦截「创建草稿」；② `webassess_ui` 的 303 `Location` 放在 headers 而 `web.py _send` 从 body 读 → 保存基准/情景后空白页（数据已存）；③ W5 `HandoverStore` 未挂载（`web.py:731`），`/opportunities/<key>/followup` 400，实施→交付→维护→实际差额 **受阻**；④ 全量回归在测试期间工作树持续变动（18 个文件），3.14 `Ran 370 FAILED (5F,1E)`、3.11 `FAILED (8F,1E)`，**未绑定稳定修订**，待整合冻结后重跑。跳过：真实论坛预览、Demo 分支事件、定时频率上限、CLI 数值对照。观察项见 report.json。

> **联验放行（主线，2026-12-01）**：W5 路由与 W3 303 转发**可联验**——独立联验可据此启动；下列收口项的最终指纹与证据在本节之后追加。

### W2/W4 页面呈现 · 第二轮（r2-01 模式一致 / 自定义来源预填 / 编码与回显）· 待 Codex 复核

**设置**　同前：`/Volumes/ExternalSD/projects/pigsy-scout`，`main`，未提交未推送，ZCode GLM-5.4，思考强度低，Python 3.14.7 与 3.11.15。仍只改 `pigsy_scout/webviews.py`、`pigsy_scout/webstatic/app.js`、`tests/test_webviews.py`（`app.css` 未动）；未改 `web.py` / `cli.py` / `workbench.py`。

| 文件 | 指纹（sha256 前 16 位） |
|---|---|
| `pigsy_scout/webviews.py` | `daf6327886f6207d` |
| `pigsy_scout/webstatic/app.js` | `707daa1863af7bbb` |
| `pigsy_scout/webstatic/app.css` | `78eb6eb2fca87071`（未变） |
| `tests/test_webviews.py` | `7f1d5bc7602fd2c0` |

**r2-01 概览徽标与下拉不一致 · 已修**　根因：主线按 `follow_router.default_mode`（回放根目录时为 `simulated`）算指标，却把 `mode` 参数默认成 `"operational"` 传给页面，徽标跟着指标走、下拉跟着参数走。修法（页面侧）：`_extract_overview_metrics` 把**实际算出指标的** `metrics["data_class"]` 作为唯一生效口径返回，徽标文字、下拉选中项、下钻链接的 `mode`、列表筛选隐藏域全部从它渲染；下拉选项文字改用与 W4 `DATA_CLASS_LABELS` 相同的措辞（「运营数据」/「演示 / 模拟数据」）。界面文案「取自 W4 验证记录」改为「取自验证记录」，页面不再出现内部代号。回归 `test_overview_mode_is_consistent_and_switches_both_ways`（经主线 `web.open_server(replay=True)`）。

**自定义来源预填被内置 fixture 覆盖 · 已修**　根因：新建页用 `default_scout_config()` 作底，其中自带 `fixtures/fts-2026-11-30.json` / `simulated-creator-base.json`，表单因此预填 fixture；提交后 `_validate_scout_config` 的 `src_cfg.get("replay_file") or 端点` 让 fixture 盖过来源 A。修法（页面侧）：新建页不再继承内置 fixture；文件型字段预填**所选来源的实际端点**，非文件型来源留空（留空＝workbench 回退到来源端点）；下拉选项携带 `data-endpoint`，切换来源时脚本同步字段，禁用 JS 时服务端按初始选中来源预填、留空同样继承。主线同期的 `workbench` 修正已落盘（内置 fixture 仅对内置来源 ID 生效），两侧一致。回归 `test_custom_source_prefill_uses_selected_endpoint_not_builtin_fixture`、`test_custom_operator_source_prefill_and_fingerprint`。

**编码参数与已填值回显（真实表单）**　`test_real_forms_encoded_params_and_value_echo`：经主线 HTTP，以 `application/x-www-form-urlencoded` 提交含中文、空格、`&`、`=`、`+`、`%` 的名称/描述/备注/交接条件/字段名；核对 303 `Location` 中文百分号编码、来源 ID 路径、400 回显原值（含非法的 `rate_limit_per_hour=abc` 与已勾选用途）、Scout 编辑页回显、运行页中文关键词筛选参数、条目键中 `|` 的百分号编码与可打开、重试与差异对比的运行 ID 参数。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 页面 + W1 回归 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webviews tests.test_web` | 连续两次 `Ran 57 tests … OK`（页面 16 + W1 41） | 回放 / 模拟 |
| 同上 3.11.15 | 同上 | `Ran 57 tests … OK` | 回放 |
| 两个本机来源 A/B 的预填与指纹 | 单元测试：A＝完整 10 条公告的本机包，B＝截到 3 条、文件名含中文与空格 | 新建页默认 / 显式 A / 显式 B 预填均等于所选来源端点且不含内置 fixture；按表单提交与留空提交都落到 A；预览 A＝10 条、B＝3 条；运行 `input_ref` / `input_sha256` 等于所选文件，A≠B≠内置 fixture | 回放 |
| 博主两个本机来源 | `simulated-creator-base.json` 与 `simulated-creator-restock.json` | 预填随所选来源；运行指纹等于所选文件 | 模拟 |
| 浏览器 · 来源 A（正常入口） | `python3 -m pigsy_scout web --port 8791 --workbench-db data/web-ui/workbench-prefill.sqlite`；来源 A/B 经真实 POST 表单创建；新建页 `?source_id=A` | 预填 `data/web-ui/inputs/来源A.json`；页面下拉切到 B 字段变 `来源B.json`，切回 A 复原；只填名称保存，详情页配置为 `来源A.json`；页面启用并运行，运行页「输入引用 / sha256」＝`来源A.json · 08ddfab21d31`；库中 `run-c7abd612c2` 的 `input_sha256` 等于文件 A 的 sha256；来源 A 页面点「预览采集内容」得 10 条，来源引用 `来源A.json` | 回放 |
| 浏览器 · 概览两态 | `/scouts`、`/scouts?mode=simulated`、`/scouts?mode=operational` | 三者的徽标文字、下拉选中文字、下钻 `mode`、隐藏域逐一相同：运营数据 / operational；演示 / 模拟数据 / simulated；再切回运营数据 / operational。演示口径 KPI 为 `1 1 10 0 0`，运营口径为 `0 0 0 0 0`（该隔离库只有回放运行）。页面无「W4」字样 | 回放 |

证据位置：`data/web-ui/`（本机）——`05-server-prefill.log`、`06-prefill-sources.txt`、`07-prefill-run-fingerprint.txt`、`inputs/来源A.json` 与 `来源B.json`、`workbench-prefill.sqlite`、`screenshots/15`–`20`。

**需知**　(1) 浏览器验收时，Playwright 定位器的 `click()` 在本会话的后半段持续超时（同一按钮此前可点），改用坐标点击与回车键触发后才完成保存、启用、运行与预览；每次都核对了落库结果与页面提示，不是「点了就算」。(2) 论坛测试 `test_sources_candidate_platforms_forum_fields_and_preview` 在一轮套件运行中出现过一次 0 条目，随后单独跑与三次整套跑均通过，原因未定位，**确信度低**。(3) 过程中有一轮 3 个测试报 `'WorkbenchStore' object has no attribute 'utc_now'`，当时 `workbench.py` 正被主线改写（mtime 落在两次运行之间），之后未再出现，判断为读到并行编辑的中间状态，**确信度中高**。

**初见审查**　多疑的读者会提：(1) 「页面侧改了，主线 `workbench` 的默认配置改没改？」——已核对：`default_scout_config` 现在只对内置来源 ID 填 fixture；页面侧即便不依赖这一点也不再把 fixture 带进表单，两侧独立成立。(2) 「留空提交会不会把编辑旧版本时已保存的路径清掉？」——会回退成来源端点；这是「留空＝继承」的定义，字段占位文字已说明，但没有做二次确认。(3) 「禁用 JS 时切换来源怎么办？」——服务端只按初始选中来源预填，切换后需带 `?source_id=` 重新打开页面；字段留空同样能继承，不会写错文件。(4) 「概览 mode 修在页面侧，主线两个默认值仍不一致？」——是；主线若统一默认值，页面侧行为不变，属于双保险，**确信度高**。

**遗留与建议（未实现）**　未提交未推送。建议：主线把 `render_overview` 的 `mode` 默认值统一为 `follow_router.default_mode`；论坛 0 条目的偶发值得单独复现；浏览器定位器点击超时属验收环境问题，与页面无关但影响后续取证效率。

### W2.3 论坛试点 · 第三轮复核补充（worker 第四轮，待 Codex 复核）

**设置**　同前，ZCode GLM-5.4，思考强度低，未提交未推送。改动：`pigsy_scout/forum.py`、`pigsy_scout/forum_workbench.py`、`tests/test_forum.py`、`tests/test_forum_workbench.py`、`fixtures/forum-synthetic/manifest.json`。未改 workbench / web / cli / config / webviews。

**逐项事实（代码级）**

| 复核项 | 修正 | 对照 |
|---|---|---|
| 录制样本与网络响应都按冻结上下界检查 | `fetch_window()` 对两类输入一样两头硬拦，分别计入 `excluded_before_window` / `excluded_after_window`。录制输入没有持久化界时，`moment` 取录制自带的演示观察时刻：`manifest.json` 新增 `demo_observed_at = 2023-11-14T23:00:00Z`（样本发布于同日 22:13–22:16），`window_basis = recording_demo_observed_at`；运行记录里有界的用记录（`run_row`）；注入的 fetch 可带 `demo_observed_at`，没有就按真实观察时刻严格检查。2023 年样本因此只在演示窗口内成立，**不会**被 2026 年的窗口收进任何批次 | `test_recorded_old_posts_are_checked_against_frozen_lower_bound`（比演示时刻早 40 天的旧帖被拦，今天触发的回放仍有 3 名成员，`window_to=2023-11-14T23:00:00Z`）；`test_injected_input_without_demo_date_is_checked_strictly`（无演示日期的旧样本 5 条全部拦下、0 成员）；`test_posts_before_lower_bound_are_excluded_like_network_responses` |
| 通用 `get_run_evidence` 用正文哈希定位，改标题后拿到旧标题 | 证据行改以**完整版本哈希**定位：`evidence.release_id`、条目 `release_ids` 与 `evidence_keys.release_id` 都用 `version_sha256`（标题、正文、署名、许可等全部字段）；`raw_json` 仍是正文，`raw_sha256` 仍是正文指纹。只改标题、正文不变 → 另一条证据行、`title` 是本次的；正文指纹相同。**旧记录兼容**：旧运行的 `evidence_keys` 里 `release_id` 是正文哈希，旧证据行仍在池库里，按同样三键仍能读出，不需要迁移；新旧行以 `release_id` 区分，互不覆盖 | `test_title_only_change_returns_this_run_title_and_fingerprint`（工作台：两批 `body_sha256` 相同、`version_sha256` 不同，`get_run_evidence` 各自返回本次标题与指纹、均 `verified`，旧批复查不变）；`test_title_only_change_is_a_separate_evidence_row` |
| 限流每次运行只扣 1，缓存也扣 | 连接器新增 `before_request` 钩子，只在**真正发往上游之前**调用；适配层用它逐次 `wb.acquire_rate_limit`。框架在调用前有一次预扣：算作第一个上游请求；本次零上游请求（全缓存）时退回这一笔（`refund_precharge`，只退 5 秒容差内同来源同触发的最晚一条）。`preview_scout` 不再预扣。额度耗尽与限流都在发出前停止，并受 API 共享 backoff 约束 | `test_rate_limit_charges_per_real_upstream_request`：两冷页扣 2；全缓存重跑退回（仍 2）；按 Scout 预览命中缓存不扣；清缓存后预览两冷页 → 4。`test_quota_exhaustion_charges_once_and_rate_limit_blocks_before_sending`：第一页报额度 0，第二页未发，只扣 1；请求记录 `ok, quota_exhausted`。`test_preview_respects_authorization_and_rate_limit`：每小时 1 次时第二页占位被拒、计数 1 |

新增命令行固定窗口：`python -m pigsy_scout.forum … --window-from <ISO> --window-to <ISO>`。

**验证证据**（最终修订）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 论坛两套 3.14.7 | `python3 -W error::ResourceWarning -m unittest tests.test_forum tests.test_forum_workbench` | `Ran 74 tests … OK`，exit 0 | 模拟 / 回放 |
| 论坛两套 3.11.15 | 同上 | `Ran 74 tests … OK`，exit 0 | 模拟 / 回放 |
| 全量回归 3.14.7 | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 391 tests … FAILED (errors=1)`，唯一错误在 `test_webfollow_w5`（验证跟进会话在途），论坛相关 0 失败 | 他人在途 |
| 固定窗口真实请求 | `python -m pigsy_scout.forum --source data/forum-pilot/boardgames.source.json --state data/forum-pilot/fixed-window.sqlite --trigger manual --window-from 2026-11-01T00:00:00Z --window-to <当时 UTC>` | `status ok, requests 1, members 2, matched 0, excluded 0/0`，窗口 2026-11-01..2026-12-01T15:44:10Z，`batch_sha256 130bced3…a24b0`，`quota_remaining 295`，exit 0 | **真实** |
| 工作台真实复验（计费） | 独立库 `data/forum-pilot/workbench.sqlite` 连续两次 `start_run(sync)` | 第一次 `upstream 1`、2 名成员均完整、哈希 `130bced3…`（与固定窗口一致），来源计数 3→4；60 秒内第二次 `upstream 0`、`cache_hits 1`、预扣已退回，计数仍 4，哈希相同 | **真实** |
| 正常页面复验 | `python3 data/forum-pilot/page_joint.py`（真实服务进程，回放模式） | 17 步 exit 0：回放按演示日期取窗（`window 2023-10-15..2023-11-14T23:00`，哈希 `531cd943…`），条目 `buyer=null / deadline_raw="" / evidence_count=1`，成员 `intact=4`，`rss` 标「待适配」 | 回放 |
| 正常页面显示署名与许可 | 同上 | **未通过**：页面已显示来源说明和许可列（`webviews.py:2026/2044`），但署名列读的是 `buyer`（`webviews.py:2033`），作者已按复核从 `buyer` 移到 `author_name`，于是显示「（未署名）」；条目页也没有作者。需页面改读 `author_name`（已通知页面 worker） | — |
| 真实命中 / backoff / 额度耗尽 | — | **跳过**：真实站点未出现 | — |

证据：`data/forum-pilot/fixed-window-runs.jsonl`、`workbench-runs.jsonl` 末行、`page-joint-steps.txt`。SHA-256 前 16 位：pigsy_scout/forum.py 7b541cb463e781df；pigsy_scout/forum_workbench.py aa488911b36ea59d；tests/test_forum.py b7657e6ef475536b；tests/test_forum_workbench.py 450b96302e2bddcb；fixtures/forum-synthetic/manifest.json f7141dcaa3bd66ba；fixtures/forum-synthetic/page-1.json 511dae23b62a580e；fixtures/forum-synthetic/page-2.json ed62c9d925bb6772；。

**初见审查**　(1) 「框架预扣 + 退回」是绕着不能改的 `_execute_run` 做的；两个运行在同一 5 秒内对同一来源同触发方式并发且都全缓存时，可能退掉别人的那笔——确信度**中**。干净做法是主线给连接器规格加「按请求计费」标记并跳过预扣，建议采纳。(2) 达到频率上限时框架在运行开始前就阻断，此时即使数据全在缓存里也拿不到——同样只能由主线改。(3) 回放目录里注入的 `fetch_fn` 不生效（以目录为准），这是有意的。(4) 旧记录兼容只在合成库上验证，没有对真实旧库做过读取——确信度**中**。

**剩余项**
- 页面：署名列改读 `author_name`；条目页显示作者与许可。
- 主线：连接器按请求计费时跳过预扣；来源/Scout 保存的响应方式与过期路由表。
- 真实命中、backoff、额度耗尽仍无真实样本。

### Round4 复验（专职验收 · 2026-12-01 · 待 Codex 复核）

隔离库 `data/web-integration/tmp4`，`report.json` 新增 `round4` 段。**W5 端到端通过**：`/opportunities/<key>/followup` 实施（冻结 `asm_31948612c1c5`，1,062）→ 交付（accepted，凭据可查）→ 维护 → 实际收支；净收益 1,062.00 → 842.50，运费 −200、人工 −19.50，解释比例 100%。同一 Scout（Dundee 两标段）仅标段 1 实施，标段 2 停在询价。已验证修复：默认表单无需改权重、两类评估 POST 自动回位、W5 挂载。W4 询价三事件与 Demo 任务（文件指纹校验、可查看）通过；首页 1/1/3/1/1，首日快照 3/20、0/0、复算一致，真实缺项「未通过粗排」不填利润。

**事故**：采购路径默认数据源为真实在线 `find-tender-api`，默认保存并运行时产生 1 次 Find a Tender 请求（2 条公告，仅隔离库）。建议 `--replay` 下默认回放源。**仍开放**：全量回归未绑定稳定修订（本轮按要求未重跑；run4b 期间仍有 6 个源码文件变动）。

### W2/W4 页面呈现 · 第三轮（r3-10 收益样式 / 论坛署名与许可）· 待 Codex 复核

**设置**　同前：`/Volumes/ExternalSD/projects/pigsy-scout`，`main`，未提交未推送，ZCode GLM-5.4，思考强度低，Python 3.14.7 与 3.11.15。只改 `pigsy_scout/webviews.py`、`tests/test_webviews.py`（`app.css`、`app.js` 未动）；未改 `web.py` / `cli.py` / `workbench.py` / `webassess_ui.py` / `forum_workbench.py`。指纹：`webviews.py d57260fa605d16c5`、`tests/test_webviews.py 01a39713361f154f`。

**r3-10 收益试算显示为浏览器默认控件 · 已修**　根因：收益模块的样式在独立样式表 `/static/webassess.css`（由 `webassess_ui` 按 GET 提供，不在 `webstatic/` 目录），商机页没有链入。修法：`render_run_item_detail` 在收到收益区块时通过 `render_page(extra_head=...)` 输出 `<link rel="stylesheet" href="/static/webassess.css">`；没有收益区块的商机页不加载。CSP 不变（`style-src 'self'`），同源 `<link>` 即可满足，未放开内联样式。

**运营页去掉开发编号**　商机页入口按钮「验证与跟进（W4/W5）」改为「验证与跟进」。页面自身区域（头部、商机信息、证据区）不再出现 W3/W4/W5。

**论坛预览行与商机页不显示署名 / 许可 · 已修**　根因两处，均在页面渲染：(1) 预览行把作者名读自 `buyer` 字段，而论坛连接器自第二轮起把作者放在 `author_name`、`buyer` 恒为空（作者不是买家），所以恒显示「—」；许可字段其实一直有值。(2) 运行条目 `item` 里已带 `author_name / author_link / content_license`，商机页从未读取。修法：预览行改读 `author_name`；商机页对论坛运行新增「帖子来源：来源：Stack Exchange」「作者署名」「内容许可」三项，原帖链接沿用「外部原文」。署名按可用字段分级：有名字则显示（有主页则带链接）；只有主页没有名字时显示「作者主页（未提供署名）」；两者都没有只记「未知作者」，不借用买家字段、不编造。许可缺失显示「未提供」。折叠标题「查看已核验原文 JSON」改为「查看已核验原文」（论坛证据的 `raw_json` 是帖子正文而非 JSON）。回归 `test_forum_preview_and_item_show_author_license_link_and_source`。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 页面 + W1 回归 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webviews tests.test_web` | `Ran 59 tests … OK`（页面 18 + W1 41） | 回放 / 模拟 |
| 同上 3.11.15 | 同上 | `Ran 59 tests … OK` | 回放 |
| 收益样式与 CSP（主线真实挂载） | `test_run_item_links_assess_css_and_keeps_csp_with_business_names`：经 `web.open_server(replay=True)` 新增→启用→运行→打开商机页 | 页面 `<head>` 含 `<link … /static/webassess.css>`；`GET /static/webassess.css` 200 `text/css`；商机页 CSP 仍为 `style-src 'self'`、无 `unsafe-inline`；页面无 `<style>`；页面自身区域无 W3/W4/W5，入口为「验证与跟进」并指向 `/follow` | 回放 |
| 论坛署名（单元，本地合成回放） | `fixtures/forum-synthetic`：4 条帖子，作者 Synthetic Designer / Synthetic Anonymous / Synthetic Artist / Synthetic Maker，许可均为 CC BY-SA 4.0 | 预览 4 行均显示作者名、`CC BY-SA 4.0`、原帖链接；运行 2 条命中，商机页显示来源、署名（带作者主页链接）、许可、原帖链接；空署名记录得「未知作者」「未提供」；非论坛运行不显示这三项 | 回放（合成） |
| 论坛署名（浏览器，正常入口） | `python3 -m pigsy_scout web --port 8791 --workbench-db data/web-ui/workbench-forum.sqlite`；Scout 经真实 POST 表单创建并运行（`run-50253cc8d4`） | 来源页点「预览最近帖子」：可见文本含来源声明「来源：Stack Exchange；帖子内容按 CC BY-SA 许可使用…」，表头「帖子标题（原帖链接）/ 作者署名 / 内容许可」，4 行作者名与 `CC BY-SA 4.0` 可见，标题与作者名分别为原帖与作者主页链接；商机页 `synthetic:7001` 与 `7004` 可见「帖子来源 = 来源：Stack Exchange」「作者署名 = Synthetic Maker / Synthetic Artist（带链接）」「内容许可 = CC BY-SA 4.0」「外部原文 = 原帖链接」 | 回放（合成） |
| 收益区块排版（浏览器） | 同上商机页 | 已加载样式表为 `app.css` 与 `webassess.css`；截图 24 中收益区块显示为带边框卡片、徽章与提示条，不再是默认控件。该条为论坛帖，收益模块判定「暂不适用现有模型」故无试算表单；**采购商机的试算表单排版未单独截图**，依据是样式表全页生效 | 回放 |

证据位置：`data/web-ui/`（本机）——`08-server-forum.log`、`09-forum-item-urls.txt`、`workbench-forum.sqlite`、`screenshots/21`–`24`。

**需知 / 遗留**　(1) 收益模块注入的片段内仍有开发编号文案，位于 `pigsy_scout/webassess_ui.py`（如「规范商机标识（W3/W4 一致）」「规范商机标识（W3/W4/W5 共用）」「评估标识（W5 可引用）」），浏览器截图中可见；该文件不属本 worker，**未改**，建议交收益 worker。(2) 商机页「采购方 / 博主」「标段 / 阶段」对论坛帖显示「—」与 `synthetic / forum_post`，是连接器如实留空，未改。(3) 浏览器验收中回车键触发提交不稳定，最终以坐标点击完成并核对可见文本；整页截图有拼接重复，以可见文本抓取为准。(4) 未提交未推送。

### Round5 复验 · 显式 --replay 纯回放（2026-12-02 · 待 Codex 复核）

Codex 已在独立报告中复核第五轮的新隔离库和金额分解。运营视角总览为 0 时，Scout 列表的「发现」还会取全部运行的累计数。恢复后由页面 worker 将每行数字与面板选择的模式、时间窗对齐；若列表保留所有配置，可继续显示这些配置，发现/有效/通过数使用对应筛选所含的记录。

隔离库 `data/web-integration/tmp6`，`report.json` 的 `round5` 段。**通过**：采购/论坛/无参数默认录制源，显式选真实源被改写，真实论坛源预览联网前阻断；全程真实源请求 0、real/operational 运行 0。采购/博主披露（录制回放 / 模拟运营）。模拟商机 A：W3 情景 → W4 询价确认-有效报价-推进 → W5 实施→交付→维护→实际收支，1,062.00→842.50（运费 −200、人工 −19.50，解释 100%），逐步截图 `r5-08`~`r5-12`；商机 B 停在询价。视角隔离：运营 0/0/0/0/0、下钻 0 条；模拟 4/4/16/1/1。I1 原库保留未计。重启前两处缺陷（论坛默认/改写目标、follow 页 `actuals_history` TypeError）在磁盘修订中已修。全量按指示待稳定通知后再跑。

### W2/W4 页面呈现 · 收尾合并记录（Round5 面板与列表口径）· 网页文件冻结 · 待 Codex 复核

**设置**　同前：`/Volumes/ExternalSD/projects/pigsy-scout`，`main`，未提交未推送，ZCode GLM-5.4，思考强度低，Python 3.14.7 与 3.11.15。本 worker 独占并到此冻结的文件与当前指纹：

| 文件 | sha256 前 16 位 |
|---|---|
| `pigsy_scout/webviews.py` | `6441ad197c3d331d` |
| `pigsy_scout/webstatic/app.css` | `78eb6eb2fca87071` |
| `pigsy_scout/webstatic/app.js` | `707daa1863af7bbb` |
| `tests/test_webviews.py` | `043dba2cd34f37e2` |

**Round5 遗留 · 列表口径与面板不一致 · 已修**　根因：`render_overview` 的列表每行「发现」在没有当期来源时回退到 `discovered_count`（跨口径的全部历史成功运行），所以纯回放库在运营口径下面板为 0、列表却显示模拟发现 10。修法：每行三项与五项面板取同一来源、同一数据性质、同一时窗的 `per_scout` 汇总——验证记录已接入时当期无来源记 **0**；验证记录未接入时记**未知「—」**；两种情况都不再回退到历史计数。列表本身不过滤：两种口径下已有 Scout 的查看 / 编辑入口均保留。

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 页面 + W1 回归 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_webviews tests.test_web` | `Ran 59 tests … OK` | 回放 / 模拟 |
| 同上 3.11.15 | 同上 | `Ran 59 tests … OK` | 回放 |
| 页面套件稳定性 3.14 | `python3 -m unittest tests.test_webviews` 连跑 4 次 | 4 次 `OK` | 回放 |
| 口径（主线真实挂载，纯回放库） | `test_overview_mode_is_consistent_and_switches_both_ways`：`web.open_server(replay=True)`，造 1 条模拟运行后分别请求两种口径 | 运营：面板五项 `0 0 0 0 0`，每行 `0/0/0`；模拟：面板 `1 1 10 0 0`，每行 `10/0/0`；两种口径的行集合相同；未接入验证记录（`metrics=None`）时每行 `—/—/—` | 回放 |
| 口径（浏览器，正常入口） | `python3 -m pigsy_scout web --port 8791 --replay --workbench-db data/web-ui/workbench-scope.sqlite`；Scout 经真实 POST 表单创建并运行 | `/scouts?mode=operational`：徽标「运营数据」，五项 0/0/0/0/0，唯一一行「发现/有效/通过 = 0/0/0」，查看 / 编辑链接保留；`/scouts?mode=simulated`：徽标「演示 / 模拟数据」，五项 1/1/10/0/0，该行 10/0/0 | 回放 |

证据位置：`data/web-ui/`（本机）——`10-server-scope.log`、`workbench-scope.sqlite`、`screenshots/25`–`26`。

**本轮累计交付（第一至第四轮，均在上表指纹的文件内）**　首页五项面板与列表、9 阶段新增 / 编辑表单（含实施 / 交付 / 维护交接字段）、Scout 详情、数据源与预览、运行与重试、批次差异、证据下钻；修正项：r3-01 默认权重 stepMismatch、采购新建页默认数据源、r2-01 概览口径徽标 / 下拉 / 下钻一致、自定义来源预填不再被内置 fixture 覆盖、r3-10 收益样式表链入（CSP 不变）、去掉页面自身区域与入口按钮的开发编号、论坛预览行与商机页显示署名 / 许可 / 原帖链接 / Stack Exchange 来源（无署名只记未知作者）、本轮列表口径。

**初见审查**　多疑的读者会提：(1) 「运营口径下『Scout 总数 = 0』但列表里有一条 Scout，是否矛盾？」——不矛盾：面板的「Scout 总数」由验证记录按数据性质分类统计，该 Scout 只有模拟运行；列表按约定保留全部 Scout 配置可查。这一口径来自 W4，页面未改，**确信度高**，但运营看到「0」旁边有一行可能困惑，建议 Codex 定夺是否在面板加注。(2) 「`per_scout` 是从下钻行按 `scout_ids` 聚合的，跨 Scout 同一需求会各计一次吗？」——会：同一需求命中两个 Scout 时两边各显示 1，而面板的「发现商机」按需求去重计 1。这是「每行 = 该 Scout 发现了什么」的合理含义，但与面板数字不能直接相加，**确信度中**，建议在列表表头注明。(3) 「本轮两次套件失败怎么解释？」——两次失败时主线多个文件（`web.py`、`workbench.py`、`webfollow*.py`、`forum*.py`）正在 00:30–00:33 被改写，之后 4 次整套与两版 Python 全过；判断为读到并行编辑的中间状态，**确信度中**，未能复现。

**遗留与建议（未实现）**　未提交未推送；网页文件自此冻结，后续改动请另开记录。建议：收益模块 `webassess_ui.py` 内仍有「W3/W4」「W5」开发编号文案（不属本 worker）；面板「Scout 总数」与列表行数口径差异是否加注；列表表头注明每行数字不可与面板相加。

### W2.3 论坛试点 · 最终收据与冻结（worker 第五轮）

**设置**　`/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，ZCode GLM-5.4，思考强度低，未提交未推送。本轮只做三件事：`register()` 改用主线参数 `rate_limit_per_request=True`；删除预扣/退回逻辑（`precharged`、`refund_precharge` 已不存在）；补回三条在被打断的脚本里没写进文件的测试。没有新增外联请求，没有跑全仓。

**限流最终行为（代码级）**　`charger(wb, source, trigger)` 经连接器的 `before_request` 钩子，只在真正发往上游前调一次 `wb.acquire_rate_limit`；上限已满抛 `forum.RateLimited`，运行路径转成引擎的 `_RateLimitBlocked`（运行记为 `blocked`、`ingest_channel=blocked_before_fetch`，请求记录为 `rate_limited`），按 Scout 预览以 `ok=False` 返回，框架 `preview_source` 以 `WorkbenchError` 返回。缓存命中、额度耗尽、限流都不扣。并发：`claim_inflight` 在同一个 `BEGIN IMMEDIATE` 里依次判断「缓存仍新鲜 / 已有在途 / 占位」，修掉了「查缓存与占位不原子、同页发两次」的竞态。

**同帖只改标题（通用原文入口）**　同 Scout、帖子 7001、正文不变只改标题，两次运行：
`get_run_evidence(run1)` 中 7001 的 `title` 与 `release_id` 等于第一批条目的标题与 `version_sha256`；`get_run_evidence(run2)` 中为「Renamed custom card question」与第二批的 `version_sha256`；两者 `raw_sha256` 相同、均 `verified`；按条目取（`item_key="synthetic:7001"`）各只有 1 条且是本次标题；第一批复查不变。用例：`test_title_only_change_returns_this_run_title_and_fingerprint`。

**收据**（均 `-W error::ResourceWarning`，无跳过）

| 用例 | 3.14.7 | 3.11.15 | 核对的事实 |
|---|---|---|---|
| 专属套件 `unittest tests.test_forum tests.test_forum_workbench` | `Ran 86 tests … OK`，exit 0 | `Ran 86 tests … OK`，exit 0 | 连接器 + 工作台接入 |
| `rate_limit_charges_per_real_upstream_request` | ok | ok | 两冷页扣 2；全缓存重跑扣 0；框架与 Scout 预览命中缓存不扣；清缓存后两冷页 → 4 |
| `quota_exhaustion_charges_once_and_rate_limit_blocks_before_sending` | ok | ok | 第一页报额度 0 后第二页未发，只扣 1；请求记录 `ok, quota_exhausted` |
| `cached_request_succeeds_when_limit_is_already_full` | ok | ok | 上限 2 已满：缓存运行 `succeeded / upstream 0`、两种预览 `ok`，计数仍 2；清缓存后再跑 `blocked`，原因「已达频率上限（近 1 小时 2/2 次）」，计数仍 2 |
| `concurrent_runs_share_requests_and_charge_each_upstream_page_once` | ok | ok | 两个运行并发：上游合计 2、计数 2、两批哈希相同 |
| `framework_preview_does_not_precharge` | ok | ok | 主线 `preview_source` 已按 `rate_limit_per_request` 跳过预扣 |
| `test_title_only_change_returns_this_run_title_and_fingerprint` | ok | ok | 见上 |
| `recorded_old_posts_are_checked_against_frozen_lower_bound` | ok | ok | 早于演示窗口 40 天的旧帖被拦（1 条），今天触发的回放仍有 3 名成员 |
| `injected_input_without_demo_date_is_checked_strictly` | ok | ok | 无演示日期的旧样本 5 条全部拦下、0 成员 |
| `concurrent_same_url_shares_one_request`、`quota_exhaustion_recovers_after_retry_interval`、`quota_zero_stops_further_requests` | ok | ok | 同址并发只发一次；额度恢复；额度 0 停止 |
| 主线 `tests.test_workbench.PerRequestRateLimitConnector` + `RateLimit`（只读核对） | `Ran 7 tests … OK` | 未跑 | 主线侧限流用例 |

服务路径逐条打印（合成回放，3.14.7）：冷运行 `succeeded, upstream 2, used 2`；缓存运行 `succeeded, upstream 0, used 2`；框架预览 `ok, cache_hits 2, used 2`；Scout 预览 `ok, used 2`；清缓存后运行 `blocked`，新增请求记录仅 `['rate_limited']`，`used 2`；框架预览 `WorkbenchError: 来源频率上限`，`used 2`；Scout 预览 `ok False, 2/2`。

**文件指纹（SHA-256 前 16 位，冻结版）**　pigsy_scout/forum.py f202903521eacafb；pigsy_scout/forum_workbench.py 90327c1cdc1dfa7d；tests/test_forum.py b7657e6ef475536b；tests/test_forum_workbench.py daf9ccdc2425bace；fixtures/forum-synthetic/manifest.json f7141dcaa3bd66ba；fixtures/forum-synthetic/page-1.json 511dae23b62a580e；fixtures/forum-synthetic/page-2.json ed62c9d925bb6772；

说明：`data/web-w3/unittest-3.14.log` 里的论坛失败取自交界修订——当时测试里「删缓存」跨了两个连接未提交、留下写锁，运行等锁超时后记为 `failed`，预览用例还是旧断言。以上为修正后在同一修订上的结果。

**冻结时的已知事实（不再改动）**
- 真实命中、backoff、额度耗尽没有真实站点样本，只有合成覆盖；本轮按指示未再外联。
- 页面署名列读的是 `buyer`，作者已移到 `author_name`，页面 worker 处理中。
- 录制目录来源上注入的 `fetch_fn` 不生效（以目录为准），是有意的。

### W2.1 / W2.2 收口与冻结 · Round4–Round5 · 2026-12-02 · 主线 GLM · 待 Codex 复核

**冻结声明**　本节之后主线不再改动代码。下列指纹为最终修订；独立 QA 请按此串行跑 3.11 / 3.14。设置：路径 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，基线 HEAD `e85873d`，**未提交未推送**。ZCode GLM-5.4，思考强度低。Python 3.14.7 / 3.11.15。本会话跨多轮返工，上下文用量无法可靠读取，**已按约定停止改动**。

**最终指纹**（sha256 前 16 位）

| 文件 | 归属 | 指纹 |
|---|---|---|
| `pigsy_scout/workbench.py` | 主线 | `9eeaf5358f37fa8d` |
| `pigsy_scout/web.py` | 主线 | `af2c8435f0a00afd` |
| `pigsy_scout/cli.py` | 主线 | `f06d5891402ecaf1` |
| `tests/test_workbench.py` | 主线 | `3a1bcb8d6ae28464` |
| `tests/test_web_integration.py` | 主线 | `9672cd7fb35ba492` |
| `tests/test_web.py`（W1） | 主线 | `a45b6168b099fb39` |
| `webviews.py` / `app.js` / `forum_workbench.py` / `webassess*.py` / `webfollow*.py` | 各 worker | `6441ad19…` / `707daa18…` / `90327c1c…` / `bbe40d4c…` `db698737…` / `3f71d26b…` `afbc09e9…` `d3ff926f…`（主线只调用，未改） |

**本轮收口项与证据**（全部用 fake transport / 临时干净项目，**零真实请求**）

| 项 | 结论 | 证据 |
|---|---|---|
| Round4 I1 · 显式 `--replay` 纯回放承诺 | `WorkbenchStore(replay_only=True)` **只由显式 `--replay` 设置**（自动回退历史样本不设）。联网前统一关卡 `replay_block()`：既有真实版本运行、定时、重试、预览、分页每页一律 `blocked (replay_only_mode)` 并说明原因；新建采购/论坛/博主默认选录制源；表单硬选真实来源自动改选录制来源并在 notice 说明（不弹确认框）；工作台每页顶部注入承诺横幅。 | `tests/test_web_integration.ReplayOnlyGuarantee`（5 项，含 mock 网络计数 = 0）；真实入口 `--replay` 三类型默认选项截图 `data/web-w2/screenshots/10–13` |
| Round5 ① · 按连接器真实能力判断录制 | `source_is_recorded()`：**Find a Tender `api` 永远 live**（夹带 `replay_dir` 不放行）；`operator` 为本地文件；论坛连接器 `config.replay_dir` 为录制。伪标录制的真实连接器 → `blocked`，外网 0；论坛合成回放照常 `succeeded/replay`，外网 0。 | `PureReplayInputs.test_recorded_predicate_follows_real_connector_capability`（6 行真值表）、`…_forged_replay_dir_on_real_api_connector_never_reaches_network` |
| Round5 ② · 显式回放禁止 operational 博主 | 授权通过、打开文件并解析后、**评估/冻结之前**核对文件内 `data_class`：`operational` → `blocked (replay_only_operational_input)`，0 条目 0 证据（零运营运行/反馈）；`simulated` 照常；**普通模式运营文件照常**（succeeded / operational / 6 条）。 | `PureReplayInputs.test_operational_creator_file_is_blocked_under_explicit_replay`、`…_still_works_in_normal_mode` |
| 补遗 · 来源预览同等阻断 | `_preview_operator` 在 `load_inputs` 后、**构建明细前**按真实 `data_class` 阻断；`preview_source` 把 `_PreviewBlocked` 转成 `ok=False`，`preview=None`。**`file_override` 同过此关卡**（simulated 来源 + override→operational 仍 `ok=False`）；页面 `POST /sources/<id>/preview` 显示原因、不泄露运营行。 | `CreatorPreviewGate`（5 项） |
| Round5 ③ · 两种默认库彻底分离 | `resolve_workbench_db` **只由显式 `replay` 决定**，不再看历史样本 mode。临时干净项目经真实入口切换：普通启动写 `data/workbench.sqlite`（正式），`--replay` 写 `data/workbench-replay.sqlite`（演示），两者历史批次都自动回退随库样本。 | `PureReplayInputs.test_default_workbench_db_is_split_from_history_fallback`、`…_real_entry_point_normal_vs_replay_default_db`（真实子进程） |
| 全量测试独立性 | W1 `StartupEntry` 四处子进程改传各自 `TemporaryDirectory` 下 `--workbench-db`（忙端口用例加 `--read-only`），保留全部真实启动断言；`IntegrationBase.setUp` **先登记清理再建 `self.app`**，`web.App` 抛错时关闭库并暴露真因，不再以 `has no attribute 'app'` 掩盖；`_stop`（SIGINT→SIGTERM→kill）入基类，所有子进程用例经 `finally` 结束，**套件后孤儿进程 0**。 | W1 41/41；集成 25/25；QA 日志 `data/web-w3/unittest-3.14.log` 所列 `已被另一个可写服务占用` 与 `has no attribute 'app'` 均不再出现 |

**此前轮次已收口（保留供 QA 对照）**　写锁：拿不到独占锁的第二个可写服务拒绝启动、退出码 2 并提示 `--read-only`；取数与分页前重读当前授权与用途。W5 `HandoverStore` 已挂到 `FollowRouter`；W3 的 303 `Location` 经 `_router_response` 转发，原生 POST 跳回正确记录。`register_connector(..., rate_limit_per_request=True)`（默认 False）：该类连接器预览与运行均不预占，由 `before_request` 按实际访问占位、缓存命中与额度满时纯缓存不占位；采购保持既有按页。重试记为 `retry` 并以 `origin_trigger` 沿用原触发类型，定时运行的重试在停用 Scout 上 `blocked (scout_disabled)`。A/B/C 返工：自定义来源预览与默认运行同文件、表单不能把来源指向随库 fixture；附加条件合并进规则草稿后再入库（缺最低金额→verify 任务、硬拒词→reject 且无未结任务）；展示字段按目标 round/lot 且 ≤ 冻结评估时点取证，未来或别轮更正不污染，`batch_hit` / `prior_decision_basis` 可区分；采购版本保存时经 `webassess.freeze_procurement_inputs()` 冻结样本，首次与重试同一指纹。真实 Find a Tender 小窗收据一条：`award` 阶段 60 分钟窗、4 次 HTTP = 4 页、10 条成员 10 条已验证证据（`data/web-w2/20-real-receipt-final.json`，**真实**，本轮未再取数）。

**验证证据**（最终修订，串行；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 全量 3.14（串行） | `python3 -W error::ResourceWarning -m unittest discover -s tests` | `Ran 446 tests`，**失败 1**：`test_webfollow_w5…zero_hours_with_labor_cost_is_blocked`，单独运行 `Ran 7 … OK`（W5 文件内的顺序依赖，非主线；见下）。日志 `data/web-w2/23-freeze-3.14.log` | 回放 / 模拟 |
| 全量 3.11.15（串行） | 同上 | **`Ran 447 tests … OK`，exit 0**。日志 `data/web-w2/23-freeze-3.11.log` | 回放 / 模拟 |
| 主线套件 3.14 | `unittest tests.test_workbench tests.test_web tests.test_web_integration` | 44 + 41 + 25 全部通过 | 回放 / 模拟（fetch 替身） |
| 独立性 | 全量运行期间看门狗 | 仓库 `data/workbench-replay.sqlite` **未被触碰**；主线孤儿进程 **0**（另一会话的页面 QA 服务 `--port 8766 data/web-ui/…` 属页面 worker，未动） | — |
| 历史资料 | `find data/ops-* fixtures/… shasum` 前后比对 | **179 个文件逐一相同** | 真实（只读） |
| 真实外网 | 本轮 | **零真实请求**（全部 fake transport）；仅保留上一轮一条真实小窗收据 | — |

**初见审查**　(1) 「3.14 有 1 个失败怎么能冻结？」——该失败只在全量 discover 下出现、单独 `OK`，且落在我无权修改的 `test_webfollow_w5.py`；主线三个套件在两个解释器均全绿，3.11 全量全绿。属 W5 文件内的测试顺序依赖，**确信度高**（已单独复跑核实）。(2) 「论坛 `register()` 尚未声明 `recorded_config_key`，会不会哪天被误判？」——当前按连接器分支：内置 `find_tender` / `operator` 由引擎固定判断，扩展连接器走 `recorded_config_key` 或 `config.replay_dir` 约定；真值表 6 行已固定。建议论坛 worker 补一行显式声明——确信度**中高**。(3) 「`replay_block` 对博主文件要先打开文件才能看 `data_class`，这算不算"零读取"？」——`forbidden` / `missing_auth` 仍在打开前阻断；只有授权通过的博主文件才读取以核对分类，读后阻断且不构建任何明细、不留条目与证据。这是为核对分类所必需的最小读取——确信度**高**。(4) 「横幅为何在路由层注入而不是页面壳？」——`webviews.render_page` 不接收 `sourcebar_html`，页面 worker 独占该文件；路由层注入不依赖其签名，W1 只读页不受影响。(5) 「`--replay` 下真实来源被 `blocked` 的运行记录 `data_class` 仍是 `real`？」——是，但 `status=blocked`、`summary={}`、`evidence_keys=[]`，不产生任何商机或反馈；W4 只统计 `succeeded` 运行。

**遗留与建议（未实现，已冻结）**　未提交未推送。`data/web-w2/` 为本机证据（截图、隔离库、日志），不应进 fixtures；QA 隔离库 `data/web-integration/`、`data/web-ui/` 原样保留供审计。建议：W5 修其测试顺序依赖；论坛 worker 在 `register()` 显式声明 `recorded_config_key="replay_dir"`；`webviews.render_page` 接受 `sourcebar_html` 以替代路由层注入；运行页可选自动刷新。

### W2 主线最终冻结 · 子进程管道清理收口 · 2026-12-02 · 待 Codex 复核

**范围**　只处理收据 `data/web-w2/22-final-3.14.log` 中 `test_web_integration.py:480` 的 `ResourceWarning: unclosed file`（子进程 stdout/stderr）。**仅改 `tests/test_web_integration.py` 一个文件**；产品文件与 W1 测试逐字节未动，无其他变更。设置：路径 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，基线 `e85873d`，**未提交未推送**。ZCode GLM-5.4，思考强度低。Python 3.14.7 / 3.11.15。主线自此停止改动。

**根因**　`_launch` 为子进程 stdout / stderr 各起一个读取线程；`_stop` 在进程退出后**直接关闭管道**，没有等读取线程读到 EOF。`22-final` 里那次的直接原因是当时的 `_stop` 还只定义在 `RealProcess` 内，`PureReplayInputs` 拿不到（已在上一轮改为基类方法）；但「先关管道、后结束线程」的竞态仍在，换个时机同样会报。`test_second_writable_instance…` 也有一处自行 `close()` 而不等线程，同类。

**修复**　(1) `_launch` 把读取线程挂到 `proc._pump_threads`；(2) `_stop` 在进程退出后**先 `join` 读取线程（到 EOF）再关闭两条管道**，SIGINT → SIGTERM → kill 的顺序不变；(3) 第二实例的收口改为经 `_stop`，不再手工 `close()`；(4) 新增 `SubprocessCleanup` 两项回归：显式断言进程已退出、读取线程已结束、两条管道 `closed`，并在 `simplefilter("error", ResourceWarning)` 下 `gc.collect()` 不抛错。W1 `test_web.py` 的启动用例在 `-W always` 下为 0 条告警，按约定**未改**。

**最终指纹**（sha256 前 16 位）

| 文件 | 归属 | 指纹 | 与上一冻结相比 |
|---|---|---|---|
| `pigsy_scout/workbench.py` | 主线 | `9eeaf5358f37fa8d` | 未变 |
| `pigsy_scout/web.py` | 主线 | `af2c8435f0a00afd` | 未变 |
| `pigsy_scout/cli.py` | 主线 | `f06d5891402ecaf1` | 未变 |
| `tests/test_workbench.py` | 主线 | `3a1bcb8d6ae28464` | 未变 |
| `tests/test_web.py`（W1） | 主线 | `a45b6168b099fb39` | 未变 |
| `tests/test_web_integration.py` | 主线 | **`c998f4d8742d6362`** | **已改**（原 `9672cd7f…`） |

**验证证据**（最终修订，串行；`-W always::ResourceWarning` 使告警可见）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 全量 3.14 | `python3 -W always::ResourceWarning -m unittest discover -s tests` | **`Ran 449 tests … OK`，exit 0**；`unclosed` 行 **0**。日志 `data/web-w2/24-freeze2-3.14.log` | 回放 / 模拟（fetch 替身） |
| 全量 3.11.15 | 同上 | **`Ran 449 tests … OK`，exit 0**；`unclosed` 行 **0**。日志 `data/web-w2/24-freeze2-3.11.log` | 回放 / 模拟 |
| 集成套件 ×3（告警升级为错误） | `python3 -W error::ResourceWarning -m unittest tests.test_web_integration` | 25/25 → 加回归后 **27/27 OK**，三轮一致 | 回放 |
| 子进程清理 | 全量运行后 | 主线孤儿进程 **0**；仓库 `data/workbench-replay.sqlite` **未触碰** | — |
| W1 启动用例 | `python3 -W always::ResourceWarning -m unittest tests.test_web.StartupEntry` | `Ran 7 … OK`，`unclosed` **0** | 回放 |
| 对照 | 旧收据 `22-final-3.14.log` | `unclosed` **6** 条（修复前）→ 现 **0** | — |
| 历史资料 | `data/ops-* fixtures/… shasum` 前后比对 | **179 个文件逐一相同** | 真实（只读） |
| 真实外网 | 本轮 | **零真实请求** | — |

上一冻结记录里 3.14 全量的 1 个失败（`test_webfollow_w5…zero_hours`，W5 文件内顺序依赖）在本轮两个解释器全量中均已通过；本轮未改 W5 文件。

**初见审查**　(1) 「`-W error::ResourceWarning` 下测试早就过了，凭什么说修好了？」——这类告警在解释器回收时才发出，不会让用例失败，所以单看 `OK` 不够；本轮用 `-W always` 全量扫 stderr 并以 `grep -c unclosed` 计数为 0，再加显式断言 `stream.closed` 与线程 `is_alive()==False`——确信度**高**。(2) 「为什么不顺手把 W1 `test_web.py` 的 `finish()` 也改成先 join？」——它在 `-W always` 下 0 告警，且本轮要求不扩展变更；若将来出现同类告警，改法与本轮相同——确信度**中高**。(3) 「两个仍在运行的服务是谁的？」——`--port 8766 data/web-ui/…`（页面 worker）与 `--port 8806 data/web-integration/tmp-final-replay/…`（独立 QA），均非主线，未动。

**遗留（未实现）**　未提交未推送。`data/web-w2/` 为本机证据，不应进 fixtures。建议 W1 `finish()` 采用同样的「先 join 读取线程再关管道」写法以保持一致。

### W2.3 论坛试点 · 并发首次写入缺陷修复与重新冻结（worker 第六轮，供独立 QA 冻结）

**设置**　同前，ZCode GLM-5.4，思考强度低，未提交未推送。没有新的网络请求；压力日志在 \`data/forum-pilot/stress/\`；未改独立 QA 的任何文件。

**确证的问题**　独立 QA 3.11 全量日志第 110 项（点阵首个 F）按同样发现顺序枚举，是 \`test_forum_workbench.RoutesOverHttp.test_concurrent_runs_share_requests_and_charge_each_upstream_page_once\`，属论坛范围。隔离复现：修复前两版各 25 次里各有 1 次失败，原始原因 \`UNIQUE constraint failed: forum_identity.site, forum_identity.post_id\`（3.14 第 19 次、3.11 第 3 次，日志 \`3.14-iter25.log\`、\`3.11-iter25.log\`）。根因：\`ForumState.see_post\` 先 \`SELECT\` 再 \`INSERT\`，而 Python 的 sqlite 在普通 \`SELECT\` 时不开事务，「查完再插」不原子，两个同期运行都判为首次见到并各自插入。\`freeze_batch\` 是同样写法。

**修正**（不靠重试）　两处都在同一事务里先 \`BEGIN IMMEDIATE\` 再查、再写：写锁串行化了同期运行，后到者读到先到者已写入的行，判为「已见过」并只增加次数；\`freeze_batch\` 同理保证各批成员归属各自的 \`run_id\`。改动只在 \`pigsy_scout/forum.py\`。

**新增用例**
- \`test_identity_first_write_takes_the_write_lock_before_reading\`（确定性）：另一连接 \`BEGIN IMMEDIATE\` 并一直持有写锁，\`see_post\` 在持锁期间不得完成（断言 \`in_transaction\` 仍为真）；放锁后读到对方已写入的那条，判为已见过，次数为 2。
- \`test_many_connections_first_write_the_same_posts\`（强并发）：8 个连接经 Barrier 同时首次写入 3 条帖子，5 轮；无异常，每条次数恰为 8，「首次见到」恰一次。
- \`test_eight_concurrent_runs_keep_their_own_batches_and_counts\`（工作台）：8 个运行并发，全部 \`succeeded\`，各批 4 名成员归各自 \`run_id\`，八批哈希一致，身份 \`total 4 / max_sightings 16\`，上游仍只有 2 个冷页。

**收据**（均 \`-W error::ResourceWarning\`，无跳过）

| 检查 | 3.14.7 | 3.11.15 |
|---|---|---|
| 专属套件 \`unittest tests.test_forum tests.test_forum_workbench\` | \`Ran 90 tests … OK\`，exit 0 | \`Ran 90 tests … OK\`，exit 0 |
| 压力：5 个并发用例各 30 次（每次新临时目录，冷缓存） | 150/150，0 失败 | 150/150，0 失败 |
| 修复前同两用例各 25 次 | 49/50（1 次 UNIQUE） | 49/50（1 次 UNIQUE） |

压力用例：\`RoutesOverHttp…concurrent_runs…\`、\`ForumWorkbenchCase…concurrent_runs…\`、\`…eight_concurrent_runs…\`、\`SharedLimitTests.test_concurrent_same_url_shares_one_request\`、\`…test_many_connections_first_write_the_same_posts\`。日志：\`data/forum-pilot/stress/3.14-after-fix-iter30.log\`、\`3.11-after-fix-iter30.log\`。

**最终文件指纹（SHA-256 前 16 位，以此为准，取代上一轮）**
\`pigsy_scout/forum.py 84e5585d84dae2f9\`；\`pigsy_scout/forum_workbench.py 90327c1cdc1dfa7d\`（未变）；\`tests/test_forum.py 02318d4df00ccfff\`；\`tests/test_forum_workbench.py e2b71b03b7c1339b\`；\`fixtures/forum-synthetic/manifest.json f7141dcaa3bd66ba\`；\`page-1.json 511dae23b62a580e\`；\`page-2.json ed62c9d925bb6772\`（样本未变）。

**边界说明**　共享库仍是默认的回滚日志模式；写锁等待靠连接的 30 秒 busy timeout，超时会报 \`database is locked\` 而不是重试——压力下未出现。本轮未重跑真实站点请求，上一轮的真实复验结果仍适用于未改动的采集路径；本次改动只影响并发首次写入。

### W2 主线冻结 · 论坛样例在 --replay 下不得被改成采购 · 2026-12-02 · 待 Codex 复核

**范围**　按最终浏览器记录只修 `web.py` 的 `POST /scouts` 改选逻辑，并在 `tests/test_web_integration.py` 增加一条正常入口回归（两用例）。其余产品文件逐字节未动；无额外改动。设置：路径 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，基线 `e85873d`，**未提交未推送**。ZCode GLM-5.4，思考强度低。Python 3.14.7 / 3.11.15。主线自此停止改动，可交独立 QA 冻结。

**缺陷（已复现）**　`/scouts/new?path=forum` 在 `--replay` 下正确默认 `forum-synthetic-replay`，但原生提交后 `web.py` 用 `chosen.access_mode == "api"` 判断「真实来源」，再按表单 `path_type` 调 `_first_recorded_source(path_type)` 改选。两处错：论坛合成回放也以 `api` 方式注册，被判成真实来源；论坛页的 hidden `path_type` 是 `procurement`，于是改选到 `find-tender-replay`。复现：原生字段 `path_type=procurement&source_id=forum-synthetic-replay` → 保存为 `find-tender-replay / find_tender`，两个论坛样例实际跑采购。

**修复**　改按**已选连接器的真实录制能力** `wb_mod.source_is_recorded(chosen)` 区分（不看 `access_mode`）：已录制（含 `forum-synthetic-replay`）**原样保留**；未录制时改选**同一连接器**的录制来源（新增 `_first_recorded_source_of_connector`），绝不跨类型——论坛直播 `boardgames-stackexchange-api` → `forum-synthetic-replay`（仍是论坛），采购直播 → `find-tender-replay`；该连接器无录制来源时说明原因、交引擎在采集前阻断，不改成别的类型。改选提示保留原兼容文本「已改选录制回放来源「…」」，同一连接器作为补充放在后面：「…已改选录制回放来源「X」，与所选来源使用同一连接器。」

**最终指纹**（sha256 前 16 位）

| 文件 | 归属 | 指纹 | 与上一冻结相比 |
|---|---|---|---|
| `pigsy_scout/web.py` | 主线 | **`654f97cbd97f96e7`** | **已改**（原 `af2c8435…`） |
| `tests/test_web_integration.py` | 主线 | **`78d600478a963b52`** | **已改**（原 `c998f4d8…`） |
| `pigsy_scout/workbench.py` | 主线 | `9eeaf5358f37fa8d` | 未变 |
| `pigsy_scout/cli.py` | 主线 | `f06d5891402ecaf1` | 未变 |
| `tests/test_workbench.py` | 主线 | `3a1bcb8d6ae28464` | 未变 |
| `tests/test_web.py`（W1） | 主线 | `a45b6168b099fb39` | 未变 |

**验证证据**（最终修订；通过 / 失败 / 跳过 / 受阻）

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| 集成套件全量 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_web_integration` | **`Ran 29 tests … OK`**（原 27 + 新 2；含原用例 `…_redirected_to_recorded_with_reason`） | 回放 / 模拟（fetch 替身） |
| 集成套件全量 3.11.15 | 同上 | **`Ran 29 tests … OK`** | 回放 / 模拟 |
| 四类型原生提交（`--replay`） | `ForumSampleKeptUnderReplay.test_recorded_forum_source_is_kept_and_live_forum_is_reselected_within_forum` | 论坛模拟 → 原样保留；论坛直播 → 改选 `forum-synthetic-replay`（仍论坛）；采购录制 → 保留；采购直播 → `find-tender-replay`；博主 → 保留；**外网 0** | 回放 |
| 论坛 Scout 首版运行 | `…test_forum_scout_v1_runs_as_forum_and_obtains_forum_sample` | 原生提交→启用→运行：versions `[1]`，`succeeded / replay / v1`，`connector=stackexchange-forum`，`site=synthetic`，`keywords=['custom']`，命中 `synthetic:7001`、`synthetic:7004`；Scout 详情含「论坛（合成回放样本）」与运行入口；**外网 0** | 回放 |
| 历史资料 / 进程 | `shasum` 前后比对；进程扫描 | W1 **179 文件逐一相同**；主线孤儿进程 **0** | 真实（只读） |
| 全量 3.11 / 3.14 | — | **未在本记录中重跑全量**：按指示先验证整个 `tests.test_web_integration` 两版无误即通知独立 QA；全量由 QA 冻结时串行执行。上一冻结的全量结果为 3.14 / 3.11 各 `Ran 449 … OK`（见上一节） | — |
| 真实外网 | 本轮 | **零真实请求** | — |

**初见审查**　(1) 「论坛页 hidden `path_type=procurement` 是不是页面 worker 的缺陷？」——是页面把论坛当作采购路径下的一种来源来编辑（`webviews.render_scout_editor` 归一化为 procurement），主线按已选连接器判断后不再依赖这个 hidden 值，所以无论页面发什么都不会改类型；是否要单独给论坛一个 path_type 属页面范围，未改——确信度**高**。(2) 「为什么用 `source_is_recorded` 而不是 `access_mode`？」——`source_is_recorded` 已按连接器真实能力区分（Find a Tender `api` 永远 live、论坛 `replay_dir` 为录制），是 Round5 定下的唯一判定口径；两处用同一口径才不会再分叉。(3) 「改选提示改过两次，会不会又打断别的用例？」——已恢复原兼容文本并只在句尾补充，原用例与新用例同时通过；提示文本只在这两个用例里断言。

**遗留（未实现）**　未提交未推送。`data/web-w2/` 为本机证据，不应进 fixtures。建议页面 worker 为论坛编辑页给出独立的 `path_type`（或在 hidden 字段里发真实类型），使页面与引擎不再依赖归一化约定。

### 最终独立验收（2026-12-02 · 冻结树 · 待 Codex 复核）

**结论：通过。** 同一冻结树（101 个文件，排序 SHA-256 总指纹前后一致 `e99297846c19ca0c…310131`，差异 0 行；`web.py` `654f97cbd97f96e7`、`tests/test_web_integration.py` `78d600478a963b52`、`forum.py` `84e5585d84dae2f9`）上串行执行 `python -W error::ResourceWarning -m unittest discover -s tests`：**3.11.15 `Ran 455 tests … OK`，exit 0，257 s；3.14.7 `Ran 455 tests … OK`，exit 0，231 s**；两版 failures/errors/skipped 均 0，无 ResourceWarning。

浏览器烟测（隔离临时库，外部请求 0）：① `--replay` 纯回放——采购/博主/论坛默认录制源，真实论坛源预览联网前阻断；采购与博主两 Scout 默认表单可保存运行；路径 A/B 各走 W3 情景 → W4 确认-有效报价-推进 → W5 实施→交付→维护→实际收支（A 1,062.00→842.50，运费 −200、人工 −19.50，解释 100%）；运营视角五项 0/0/0/0/0、下钻 0 条，模拟视角 2/2/16/2/2。② 不带 `--replay`（仅 GET）默认为真实源、无回放横幅，默认库与回放库按文件名隔离，共享库哈希前后不变。③ 干净库 `/scouts/new?path_type=forum` 原生 v1（Source=`forum-synthetic-replay`、连接器 `stackexchange-forum`）两 Scout 并发运行均成功，同批 `batch_sha256` 一致、分别取到 7001/7004、共享缓存 2+2。

过程中退回并已修：`--replay` 下新建论坛 Scout 被改写为采购回放；`forum_identity` 并发 UNIQUE；notice 文案与断言不一致。交接表单不再预填记录人等必填项（需运营填写）。**证据**：`data/web-integration/final/accepted/`（前后清单、两版日志、summary）、`data/web-integration/report.json` 的 `final_acceptance` 段、截图 `screenshots/final-01`~`final-08`。
