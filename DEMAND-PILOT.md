# 电子元件需求探测与工作台交付 · 2026-12-03

## 工作台交付

目标是从本地 Web 工作台找到 3 条已有线索、供应证据和 2 条已发布回帖。来源及原始状态见 [12 月 2 日运营记录](PRODUCT-SOURCES.md)。对应 A1、A2、A5、A6，基线为 `8e04d2e`。Codex 复核产品、配置、正常 Web 入口和去重计数，ZCode 中的 GLM-5.4 负责实现并执行验证。

验收要求如下。

- 从运营视图进入每条线索的详情，可查看完整料号和所关联的原帖、供应渠道与联系回执。ST 为待人工跟进，u-blox 已联系发帖人，LED 已联系转述人。
- 对同一批重复执行导入，仍为 3 条线索、2 条联系回执，买家确认和通过验证均为 0。保留真实证据与回放标识，其他批次计数可独立复算。
- 记录实际运行的项目路径、模型及思考档、变更、命令结果、运营页面链接和未验证内容。Codex 在此记录签收意见。
- 本轮第二批另有 2 条待核实，按批次独立访问。合计应为 5 条、主动联系回执 2 条、买家确认 0 条、通过验证 0 条。发帖人、代客户转述的人和付款人分别记录，首次入池按实际观察时间起算。

### GLM 交付记录 · 最终修订（ZCode GLM-5.4，思考强度低）

**完成标准**　①普通服务上从导航 tab「需求线索」可达两个批次及 5 条线索详情，含完整料号、原帖、全部供应渠道与 2 条回帖链接，状态为待人工 / 已联系发帖人 / 已联系转述人；②同一清单重复导入后首批 3 线索 2 回执、次批 2 线索 0 回执，合计 5 / 2 / 0 确认 / 0 验证；③`python3 -m unittest discover -s tests` exit 0；④两采购批次与既有未提交文件与会话起始哈希一致。

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`；基线 `8e04d2e`；Python 3.14.7（`/opt/homebrew/bin/python3`）。全程无对外联系、未提交、未推送。

**实际变更**　新增 `pigsy_scout/demand_pilot.py`、`tests/test_demand_pilot.py`、`fixtures/demand-pilot-20261202/leads.json`；`pigsy_scout/webviews.py` 仅加 1 个导航 tab 与模块注册（+7 行）；`data/demand-pilot-20261203/leads.json` 补 `author`（procurement15、simmikan2022），文件已重新导入。未改 `web.py`、验证 / 事件 / 指标模块。

| 审查项 | 实现 |
|---|---|
| 只记录不推进 | 不建询价任务、不写 `validation_*` 表（最终库中两表不存在）、无粗排 / 精排成绩。首批 3 条 `payer_keys` 均为空，`author` / `contact` 独立字段 |
| 回执 | 独立表 `demand_receipts`：`direction=outbound`、我方发送方、联系角色（发帖人 / 转述人）、实际时间（UTC）、回帖链接。不是买家 reply；清单里的来向「买家回复」会被拒 |
| 去重 | 稳定键 `post_key`＝站点 + 主题号：`/t/73354`、`/t/<slug>/73354`、`/t/73354/4`、带片段 / 追踪参数归一键；ST `<slug>-<id>`、SE `/questions/<id>` 同理。批内清单重复或跨批撞键（库内 `UNIQUE`）均整批回滚 |
| 原子导入 | 清单先全量校验（含 `title`、`parts[].manufacturer`、回执各必填字段、URL 仅 http(s)、`data_class` 须为 `operational`），再单事务 `BEGIN IMMEDIATE`，任一失败 `ROLLBACK`。批次元数据冻结清单指纹，同 `batch_id` 指纹不同（含换光 `lead_id`）一律拒绝 |
| 回放隔离 | 只认显式 `--replay`（`wb.replay_only`）：不列线索、拒绝导入（HTTP 409），与库文件名无关。普通服务历史批次自动回退成回放样本不影响展示 |
| 导入入口 | 绑定运行中的普通工作台：`POST /demand-pilot/import` 由持有 `wb` 的进程执行；库须为已初始化工作台（空文件、采购历史库拒绝）；清单须在项目目录或工作台登记的额外根目录内 |
| 观察期 | 发现时间只有北京时间日期。成熟时点＝发现日当天结束（次日 00:00 +08:00）再满 14 × 24h：首批 `2026-12-16T16:00:00Z`，次批 `2026-12-17T16:00:00Z`。页面只显示条数与已满 / 未满，当前两批均未满，不出现任何比率 |
| 报价窗 | 清单缺省 72 小时；首批 `first_discovered_at` 为 2026-12-02，不按原帖发布日 |

**数据与页面**　独立运营库 `data/demand-pilot/workbench.sqlite`；服务 PID 93669，命令 `python3 -m pigsy_scout web --port 8893 --workbench-db data/demand-pilot/workbench.sqlite`。早期试验库与当时的页面证据分别归档在 `data/demand-pilot/superseded-v1|v2|v3/`，与最终库分开。

- 总览 [http://127.0.0.1:8893/demand-pilot](http://127.0.0.1:8893/demand-pilot) · JSON `…?format=json`
- 首批 [demand-pilot-20261202](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261202)：[ST](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261202/st-stm32l433rct6p) · [u-blox](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261202/ublox-lea-6h-0-001) · [LED](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261202/led-ld-cu3536af)
- 次批 [demand-pilot-20261203](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261203)：[73873](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261203/digikey-73873) · [73984](http://127.0.0.1:8893/demand-pilot/demand-pilot-20261203/digikey-73984)

**验证（均为最终修订上实际执行，证据在 `data/demand-pilot/`）**

| 检查 | 命令 | 结果 | 证据 |
|---|---|---|---|
| 文件指纹 | `shasum -a 256 …` | `demand_pilot.py` `4c88807a…`、`webviews.py` `6ee84b4c…`、测试 `d6f90890…`、首批清单 `5ee46149…`、次批清单 `da6c20ec…` | `02-revision-fingerprints.txt` |
| 导入前为空 | `python3 -m pigsy_scout.demand_pilot status --url http://127.0.0.1:8893` | exit 0，`{"batches": []}` | `05-status-before.json` |
| 复导两批 | 同上 `import`（首批、次批各 2 次） | 4 次 exit 0。首批 3 线索 / 24 证据 / 2 回执，次批 2 / 5 / 0；复导 `batch_created=0`、`leads_added=0`；合计 5 / 29 / 2 / 0 确认 / 0 验证，成熟 0、未成熟 5 | `06-*.json`、`07-*.json`、`09-import-summary.txt` |
| 拒绝 1 | 同 `batch_id` 改过的清单 | exit 2，HTTP 409「清单指纹已变」 | `11-refuse-changed.*` |
| 拒绝 2 | 新批次重复首批 3 帖（无 slug 楼层链接、改名 slug、同 URL） | exit 2，HTTP 409「同一原帖…整批回滚」 | `13-refuse-dup.*` |
| 拒绝 3 | 缺 `parts[].manufacturer` 的清单 | exit 2，HTTP 409 | `15-refuse-bad.*` |
| 库内行数 | 只读 SQLite | 批次 2、线索 5、证据 29、回执 2；`post_key` 5 个互不相同；`validation_tasks/events` 表不存在；5 条 `payer_keys=[]` | `16-db-counts.txt` |
| HTTP 状态码 | `curl` 19 个路径 | 正常页与直链全部 200；错批次下的线索、未知线索、GET import 均 404 | `17-http-status.txt` |
| 页面内容 | `bash data/demand-pilot/http-verify.sh` | 三个页面均有「需求线索」tab；总览 5 / 29 / 2 / 0 / 0 且无比率单元格；首批 3 状态齐、次批 2 条待人工；5 条详情含完整料号、去重键、作者 / 联系人、观察期止、未确认；2 条回执为「我方外发」并在 `15:48:13Z` / `15:49:02Z` 发给转述人 / 发帖人 | `18`–`27`、`27-http-page-checks.txt` |
| 其他入口 | 导入前后 `/scouts`、`/batches` | 首页 5 项 KPI 前后均为 0，批次页仍列出 `ops-001`、`ops-002` | `04-scouts-before-import.html`、`24-scouts-after-import.html`、`25-batches.html`、`27-http-page-checks.txt` |
| 单测 | `python3 -m unittest tests.test_demand_pilot` | 24 项 OK（稳定键、清单校验、成熟边界差 1 秒、原子回滚、跨批撞键、普通 / 回放服务、真实回环套接字下 CLI） | — |
| 全量回归 | `python3 -m unittest discover -s tests` | **630 项，exit 0，失败 0、错误 0、跳过 0** | `30-unittest-full.log` |
| 受保护文件 | 按路径逐文件比对会话起始 sha256 | `data/ops-001` 37 文件、`data/ops-002` 128 文件、`PRODUCT-SOURCES.md`、`manifest-now.txt`、`design/scout-*.png` 7 个、`data/workbench.sqlite`、`workbench-replay.sqlite` 全部一致；8892 回放服务未动 | `31-protected-check.txt` |

**未验证与遗留**

- 未做浏览器截图，本次为 HTTP 实测；页面为纯服务端 HTML，无脚本交互。
- 回放服务的拒绝导入由单测覆盖（真实回环套接字 + `replay_only=True`），未在 8892 现有回放实例上实际发 POST，以免触碰他人实例。
- 普通服务在 `data/` 缺历史批次时，页面顶部既有的 sourcebar 仍写「回放样本 · 工作台库为隔离库」（指历史批次，`web.py` 既有文案）。本实例 `data/` 齐全未触发；建议后续把该文案限定为历史批次，本次未改。
- Discourse 稳定键按「slug 含非数字」区分 `/t/73354/4`（主题 / 楼层）；纯数字 slug 的主题无法区分，目前两批清单无此情况。
- 端口释放晚于监听消失（`allow_reuse_address=False`），重启偶发 `Address already in use`，等约 2 秒重试即可。
- 服务未随会话常驻保障；停掉后用上面的命令重启，库内两批仍在。

### Codex 签收 · 12 月 3 日

本次两批真实线索的本机展示与幂等导入通过，运营入口为[需求线索](http://127.0.0.1:8893/demand-pilot)。此交付覆盖已记录的需求、供应证据与主动联系，后续买家回复仍需另行核实与登记。

| 复核项 | 最终结论 |
|---|---|
| 规范与数据流（Standards） | 跨批重见同一 DigiKey 原帖的长链、短链、楼层链接均按主题号识别。清单整批校验与写入；自定义名称的显式回放服务拒绝运营导入。两项返工后的独立静态复核通过。 |
| 需求与指标（Spec） | 两批 3 + 2 条、24 + 5 条供应证据、2 + 0 条外发回执。ST 待人工跟进；u-blox 联系原发帖人；LED 联系客户转述人。五项需求的付款方均未知，已确认 0、通过 0，均未满观察期。两条新需求的发帖账号可见。 |
| 同修订运行 | 核对模块 `4c88807a`、Web 导航 `6ee84b4c`、测试 `d6f90890` 与两批清单 `5ee46149`、`da6c20ec`。两批各复导一次后计数一致，5 个详情返回 HTTP 200，跨批错误链接返回 404。全量 630 项通过。[指纹](data/demand-pilot/02-revision-fingerprints.txt) · [复导记录](data/demand-pilot/09-import-summary.txt) · [页面检查](data/demand-pilot/27-http-page-checks.txt) · [全量回归](data/demand-pilot/30-unittest-full.log) |

两批电子元件线索的发现时间精确到北京时间日期，成熟时间保守取当天结束再加 14 天，分别为 12 月 17 日、18 日零时。原有采购批次仍在北京时间 12 月 15 日 13:41:38 复盘。[采购交接](HANDOFF.md)

## 第二批论坛探测范围

检索前固定首帖窗口为 2026-11-24 至 2026-12-02（含，UTC）。检索 DigiKey TechForum 的 Cross Reference 版及 Electronics Stack Exchange 的公开问题，关注缺货、求购、停产与替代请求。逐帖核首帖日期、需求对象及料号；排除纯理论讨论、仅有系列或丝印、无具体请求和上批已收录的同一需求。计数限于本次列明的页面样本。来源、检索时观察到的属性和供应页面分别引用。

实际采集时 UTC 的 12 月 2 日尚未结束。为保证重查使用相同边界，本批截止缩至 **2026-12-02 15:59:59 UTC**（北京时间 12 月 2 日 23:59:59）。DigiKey 的站内 Cross Reference 栏目与补充检索的全站替代、采购关键词分别计入下述同一候选清单；栏目导航页、搜索摘要和供应商页面均不计作独立需求。

| 来源样本 | 检查范围 | 新增待核实 |
|---|---|---|
| Electrical Engineering Stack Exchange | 官方接口按创建时间返回 33 个主题，`has_more=false`。逐条看标题，另读 774291、774284、774289、774236 四个可能相关的首帖。分别是 JHP 丝印识别、开关接线、电磁驱动设计和笔记本供电诊断。 | 0。[固定窗口 API](https://api.stackexchange.com/2.3/questions?site=electronics&fromdate=1795478400&todate=1796227199&sort=creation&order=desc&pagesize=100&page=1) · [四条原文](https://api.stackexchange.com/2.3/questions/774291;774284;774289;774236?site=electronics&filter=withbody) |
| DigiKey TechForum | 在 Cross Reference 栏目及全站检索进入下列 6 个窗口内的主题。3 个存在明确需求及完整料号，其中 1 个已在首批；其余 3 个排除。此处是定向检索样本。 | 2。新增项均来自栏目外的集成电路或 Q&A 版。[Cross Reference 栏目](https://forum.digikey.com/c/support/cross-reference/16) |

| DigiKey 帖号 | 首帖日期（UTC） | 入选或排除的依据 |
|---|---|---|
| [73873](https://forum.digikey.com/t/pn-mc68hc705c9acp-mc705c9acpe/73873) | 11-27 | 新增 1 条。发帖人求购能烧录现有固件的未编程 MCU，接受 `MC68HC705C9ACP` 或 `MC705C9ACPE`。两个完整料号对应同一项采购要求。 |
| [73984](https://forum.digikey.com/t/question-for-450301014042/73984) | 12-01 | 新增 1 条。发帖人询问能否下单指定 `450301014042` 修订 001.003，要求 24 VDC / 300 mA。能否按版交货是阻碍采购的条件。 |
| [73990](https://forum.digikey.com/t/alternative-for-es-led-driver-ld-cu3536af/73990) | 12-01 | ES 驱动器，已在上一批，去重 1 条。 |
| [73810](https://forum.digikey.com/t/alternative-parts-for-te-power-relays-over-2-amps/73810) | 11-25 | 通用继电器替代建议，没有人提出具体采购需求。 |
| [73931](https://forum.digikey.com/t/part-identification-support-qsc-k10-amplifier/73931) | 11-30 | 希望找出连接器型号，只有设备型号及引脚数。 |
| [73927](https://forum.digikey.com/t/1528-1358-nd-solder-or-qt-connectors/73927) | 11-30 | 询问开发板接线与连接器版本，未提出求购、缺货或指定版本下单要求。 |

**供应核对。** NXP 已停产此系列。当日 ComSIT 的 `MC705C9ACPE` 商品页列出 270 件，Allelco 的 `MC68HC705C9ACP` 商品页列出 14,750 件。两家均未提供与可发批次对应的空白 OTP 证明或确切发货日，保留为询价渠道。Würth 原厂数据表支持买家所述修订；DigiKey 两周前索引列同号 7,294 件，目录仍标旧额定值。原帖答复说明同号出库无法指定修订。符合要求的数量与交期均未知，本批未对外联系。[NXP 原厂](https://www.nxp.com/products/68HC705C9A?tab=Package_Quality_Tab) · [ComSIT](https://parts.com-sit.com/part/132589/freescale-mc705c9acpe) · [Allelco](https://www.allelcoelec.com/productdetails/Freescale-NXP-Semiconductors/MC68HC705C9ACP.html) · [Würth 数据表](https://www.we-online.com/en/components/products/datasheet/450301014042.pdf#page=2) · [第二批清单](data/demand-pilot-20261203/leads.json)

## 首批线索的保本条件

沿用现有采购供货模型，令 Q 为采购量、S 为可售量、t 为按销售额计的税费率。保本单价为 **[Q ×（采购单价 + 单件运费）+ S × 单件包装 + 打样费 + 人工小时 × 小时成本 + 其他固定费] ÷ [S × (1 − t)]**。要求 S 大于 0、t 小于 1，所有输入使用同一币种。u-blox 的工程验证工时须单列，分担到这次交易的部分才进入人工成本。[模型实现](pigsy_scout/webassess.py)

为说明批量对保本价的影响，下表暂设 Q=S，以「每批另外承担 25 个本币单位的总成本」作为敏感性假设，按售价征费暂取 0%，单价向上取到分。25 只用于比较，不代表已取得运费、工时或税费报价。采购价取 12 月 2 日页面；LED 的 10 件场景还假设店铺能供足 10 件且单价相同。实际毛利与最低值得接单的数量，仍取决于买家的可接受售价及成本。

| 料号和币种 | 采购价依据 | 1 件保本单价 | 10 件保本单价 |
|---|---|---:|---:|
| ES `LD-CU3536AF`，CAD | Mastervox 标价 19.99/件 | 44.99 | 22.49 |
| u-blox `MAX-M10S-00B`，USD | 立创商城 1 件档 10.8995，10 件档 10.6527 | 35.90 | 13.16 |

按此假设，若可接受售价不超过对应档采购单价，增加批量也无法摊回这笔固定开支。若可接受售价高于采购价，可在对应价格档求最小整数 S，使 S ×（单件售价 − 单件采购价）覆盖该批额外成本。运费、税率、实际采购数量、打样及改板验证成本尚待核实；本表只供内部决定是否投入询价。[Mastervox](https://www.mastervox.com/en/new-products/ldcu3536af-led-driver-cc-350ma-3-36v) · [立创商城](https://www.lcsc.com/product-detail/C4153167.html)

## 英国印刷采购

本轮优先跟踪 Bromley 居民杂志，每期约 145,000 册。采购人正征询市场意见，设计印刷和入户投递可能分标。HS2 同期征询出版、仓储和履约服务能力，独立印刷范围仍待明确。两条均作早期线索；后续若发布正式招标，可用相同采购流程标识关联。详细规格、日期、去重依据与排除项见[本轮公告核对表](data/ops-print-20261203/REPORT.md)。

## 买家证据与限时有效报价率

对应[第一版范围与验收](V1-ACCEPTANCE.md)的指标二（A2、A5、A6）。实现、测试与复核记录见 [G2/QUOTE.md](data/governance-20261212/G2/QUOTE.md)，本节只讲怎么用。

### 入口

清单导入（`import`）只记录我方外发回执，批次元数据又冻结了清单指纹，所以买家侧的事实不进清单。它们走独立入口：一份 JSON 绑定**已有批次的一条线索**，追加若干事件。

```bash
python3 -m pigsy_scout.demand_pilot import-evidence --url http://127.0.0.1:<端口> --evidence-file <证据文件>
```

- 由持有该工作台的普通服务执行，与清单导入同构：显式 `--replay` 的服务拒绝导入；文件须在项目目录内；`--url` 只接受本机回环地址；除访问本机服务外不向任何站点发请求，链接只作凭证保存。
- 顶层只有 `batch_id`、`lead_id`、`events` 三个键，`events` 非空。多写、少写都整份拒绝。
- 录入时刻不写在文件里，取导入时的真实时钟。发生时刻晚于录入时刻的事件被拒；补录过去发生的事可以，但它只从录入那一刻起计入读数。
- `status` 是只读命令，列出各批次的计数与 `quote_rate`；导入命令打印同一份读数，另带 `actions` 和合计 `all_batches`。

| 事件类型 | 类型专属字段 | 谁提供（`role`） |
|---|---|---|
| `buyer_confirmation` | `organization`、`spec`、`quantity` | `buyer` 或 `procurement_lead` |
| `quote` | `supplier`、`spec`；可选 `quantity`（或 `quantity_low` 加 `quantity_high`）、`unit_price`、`currency`、`delivery_terms`、`moq`、`valid_until` | `supplier` 或 `operator` |
| `advance` | `organization`、`quote_event_id`、`action`（`sample`、`trial_order`、`contract`） | `buyer` 或 `procurement_lead` |

公共字段：`event_id`、`data_class`、`type`、`at`（发生时刻，带时区）、`by`、`role`、`evidence_ref`（http(s) 链接），可选 `note`。出现未知字段整份拒绝。

报价缺价格、币种或交付条款时照实不写：报价照样入库，但不算有效报价。粉丝兴趣、供应商转述、运营代填都不算买家确认或推进。

### 合成示例（可直接执行）

`fixtures/demand-quote-synthetic/` 全部虚构，`data_class` 都是 `simulated`，复现 V1 样例里报价率的部分。它只有 5 条已确认线索，不是「100 条线索、联系 10 条」的确认率样例。时间线（UTC）：发现日 2026-11-20，首次买家确认 2026-11-24T10:00:00Z，时限 72 小时，截止 2026-11-27T10:00:00Z。

合成样例只经 `simulate` 命令进它自己的隔离模拟库：

```bash
python3 -m pigsy_scout.demand_pilot simulate
```

不带参数时在项目目录之外新建一个一次性模拟库，自动挑端口，打印地址，按 Ctrl-C 停止（退出码 0）。页面如实标「模拟数据」，历史批次用演示样本。`--workbench-db` 指定库路径时，必须是项目目录之外的模拟库：新建，或重启时重开。指向运营库会被拒绝。导入命令用 `--url` 连这个服务，与运营入口相同。

下面的块把服务放到后台，一口气走完 2/5 与隔离检查。

| 文件 | 内容 | 落点 |
|---|---|---|
| `batch-quote-sample.json` | 5 条线索、2 条我方外发回执 | — |
| `evidence/ontime-sample.json` | 确认 → 报价 → 截止时刻索样 | 按时成功（截止含边界） |
| `evidence/ontime-trial.json` | 确认 → 两家各报一次 → 按时要试单 | 按时成功（一条线索只计一次） |
| `evidence/quote-only.json` | 确认 → 有效报价，买家没有推进 | 仅报价 |
| `evidence/late-advance-1-confirm-quote.json`、`evidence/late-advance-2-advance.json` | 确认与报价；截止后的合同讨论另起一份 | 先是仅报价，追加后变超期推进 |
| `evidence/no-quote.json` | 只有确认 | 无有效报价 |
| `batch-quote-legacy.json`、`evidence/legacy-lead.json` | 旧回执场景 | 见「已有批次与旧回执」 |
| `rejected/`（7 份） | 应当被拒绝 | 见下表 |
| `legacy-mislabeled/` | 旧版错标样例：内容同上，却标成 `operational` | 投向运营入口时被拒（第 ⑩ 步） |

```bash
# 在项目根目录执行。① 起模拟服务：全新的一次性模拟库（仓库外）、自动挑空闲端口、历史批次用演示样本。
#    全部是合成样例，只进这个模拟库。演示不要指向 8881（试用）或 8893（运营）上的服务。
#    服务放在后台，停服务用 kill -INT，等同 Ctrl-C。zsh 交互终端可以整块粘贴；写进 bash 脚本执行时先开作业控制
#    （set -m），否则后台进程忽略 SIGINT，wait 会一直等。
DEMO_DIR=$(mktemp -d "${TMPDIR:-/tmp}/pigsy-demand-sim.XXXXXX")
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()'; }
PORT=$(free_port); BASE=http://127.0.0.1:$PORT
python3 -m pigsy_scout.demand_pilot simulate --port "$PORT" --workbench-db "$DEMO_DIR/simulated.sqlite" > "$DEMO_DIR/sim.log" 2>&1 &
SIM_PID=$!
F=fixtures/demand-quote-synthetic
quote() { python3 -m pigsy_scout.demand_pilot status --url "$BASE" | python3 -c 'import json, sys
for b in json.load(sys.stdin)["batches"]:
    print(b["batch_id"], "确认", b["buyer_confirmed"], "通过", b["validated"], b["quote_rate"])'; }
show() { python3 -c 'import json, sys
for name in sys.argv[1:]:
    d = json.load(open(name))
    print(name.rsplit("/", 1)[-1], d["actions"], d["quote_rate"])' "$@"; }
for i in $(seq 1 40); do python3 -m pigsy_scout.demand_pilot status --url "$BASE" > "$DEMO_DIR/00-status-empty.json" 2>/dev/null && break; sleep 0.5; done
cat "$DEMO_DIR/sim.log" "$DEMO_DIR/00-status-empty.json"    # 模拟库在 DEMO_DIR 下，data_class 是 simulated，还没有批次
curl -s "$BASE/demand-pilot" > "$DEMO_DIR/00b-page-index.html"; grep -o "模拟数据 · simulated · 合成样例，非真实运营记录" "$DEMO_DIR/00b-page-index.html"    # 总览页头：模拟标识

# ② 清单：5 条线索、2 条我方外发回执。外发不是买家确认，报价窗未起算；复导不增加任何计数。
python3 -m pigsy_scout.demand_pilot import --url "$BASE" --data-file "$F/batch-quote-sample.json" > "$DEMO_DIR/01-import-batch.json"
python3 -m pigsy_scout.demand_pilot import --url "$BASE" --data-file "$F/batch-quote-sample.json" > "$DEMO_DIR/02-import-batch-again.json"
show "$DEMO_DIR/01-import-batch.json" "$DEMO_DIR/02-import-batch-again.json"
quote
curl -s "$BASE/demand-pilot/quote-sample" > "$DEMO_DIR/02b-page-batch.html"; grep -o "限时有效报价率 0/0 · 暂无数据" "$DEMO_DIR/02b-page-batch.html"    # 批次页：零分母也写分子、分母与「暂无数据」

# ③ 买家证据：一份文件一条线索，只能追加到已有批次。先导入 4 条的前半段。
for f in ontime-sample ontime-trial quote-only late-advance-1-confirm-quote; do
  python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/evidence/$f.json" > "$DEMO_DIR/03-$f.json"
done
show "$DEMO_DIR"/03-*.json
quote    # 确认 4、通过 2、2/4；late-advance 此刻只有报价，算「仅报价」

# ④ 应当被拒绝的 6 份（理由见下表）：每份 exit 2，库内读数不变。
quote > "$DEMO_DIR/04-before-reject.txt"
for f in wrong-lead changed-content other-leads-quote operational-event audience-confirmation partial-rollback; do
  python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/rejected/$f.json" > "$DEMO_DIR/05-$f.out" 2> "$DEMO_DIR/05-$f.err"; echo "$f exit $?"
done
cat "$DEMO_DIR"/05-*.err
quote > "$DEMO_DIR/06-after-reject.txt"; cmp "$DEMO_DIR/04-before-reject.txt" "$DEMO_DIR/06-after-reject.txt" && echo "拒绝前后读数相同"

# ⑤ 剩下两份。无报价的进分母；超期推进追加进来后分子不变、late 加 1：一条线索只计一次。
python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/evidence/no-quote.json" > "$DEMO_DIR/07-no-quote.json"
quote    # 2/5，late 0
python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/evidence/late-advance-2-advance.json" > "$DEMO_DIR/08-late-advance-2.json"
quote > "$DEMO_DIR/09-status-final.txt"; cat "$DEMO_DIR/09-status-final.txt"    # 2/5，late 1，rate 0.4

# ⑥ 复导清单与全部证据：events_added 0，读数不变。复导清单不会清掉已导入的买家证据。
python3 -m pigsy_scout.demand_pilot import --url "$BASE" --data-file "$F/batch-quote-sample.json" > "$DEMO_DIR/10-again-batch.json"
for f in ontime-sample ontime-trial quote-only late-advance-1-confirm-quote late-advance-2-advance no-quote; do
  python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/evidence/$f.json" > "$DEMO_DIR/10-again-$f.json"
done
show "$DEMO_DIR"/10-again-*.json
quote > "$DEMO_DIR/11-status-reimport.txt"; cmp "$DEMO_DIR/09-status-final.txt" "$DEMO_DIR/11-status-reimport.txt" && echo "复导前后读数相同"

# ⑦ 已有批次与旧回执。旧回执是过去直接写库的买家来向记录，现在的入口产生不了；下面两条 INSERT 只在
#    含合成批次的库里生效（WHERE EXISTS），用来复现旧库的样子。
python3 -m pigsy_scout.demand_pilot import --url "$BASE" --data-file "$F/batch-quote-legacy.json" > "$DEMO_DIR/12-import-legacy.json"
sqlite3 "$DEMO_DIR/simulated.sqlite" <<'SQL'
PRAGMA foreign_keys = ON;
INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient, sent_at, sender, url, body, result)
SELECT 'quote-legacy', 'legacy-lead', 'rc-legacy-confirm', 'buyer_confirmation', 'poster', '合成发帖人（虚构）',
       '2026-11-24T10:00:00Z', '合成买家 A 有限公司（虚构）', 'https://quote-sample.example.invalid/t/6/3',
       '旧版本直接写库的买家确认（合成）', ''
WHERE EXISTS (SELECT 1 FROM demand_batches WHERE batch_id = 'quote-legacy' AND title LIKE '【合成示例·非真实】%');
INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient, sent_at, sender, url, body, result)
SELECT 'quote-legacy', 'legacy-lead', 'rc-legacy-advance', 'buyer_advance', 'poster', '合成发帖人（虚构）',
       '2026-11-26T08:00:00Z', '合成买家 A 有限公司（虚构）', 'https://quote-sample.example.invalid/t/6/4',
       '旧版本直接写库的买家推进（合成）', ''
WHERE EXISTS (SELECT 1 FROM demand_batches WHERE batch_id = 'quote-legacy' AND title LIKE '【合成示例·非真实】%');
SQL
quote > "$DEMO_DIR/13-legacy-before.txt"; cat "$DEMO_DIR/13-legacy-before.txt"    # quote-legacy 确认 1、通过 1、0/1
python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/rejected/legacy-same-id.json" 2> "$DEMO_DIR/14-legacy-same-id.err"; echo "沿用旧回执号 exit $?"; cat "$DEMO_DIR/14-legacy-same-id.err"
python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE" --evidence-file "$F/evidence/legacy-lead.json" > "$DEMO_DIR/15-legacy-lead.json"; show "$DEMO_DIR/15-legacy-lead.json"
quote > "$DEMO_DIR/16-legacy-after.txt"; cat "$DEMO_DIR/16-legacy-after.txt"      # 1/1；确认仍是 1，同一条线索不重复计
curl -s "$BASE/demand-pilot/quote-legacy/legacy-lead" > "$DEMO_DIR/17-page-legacy.html"; grep -o "录入时间未记录" "$DEMO_DIR/17-page-legacy.html" | wc -l    # 旧回执不补造录入时间：两张旧回执各一处

# ⑧ 页面：批次页「报价窗」，线索详情「买家来向证据」「限时有效报价」。
curl -s "$BASE/demand-pilot/quote-sample" > "$DEMO_DIR/18-page-batch.html"; grep -o "限时有效报价率 [0-9]*/[0-9]*（[^<]*" "$DEMO_DIR/18-page-batch.html"
curl -s "$BASE/demand-pilot/quote-sample/ontime-sample" > "$DEMO_DIR/19-page-ontime-sample.html"; grep -o "按时成功：[^<]*" "$DEMO_DIR/19-page-ontime-sample.html"
curl -s "$BASE/demand-pilot/quote-sample/late-advance" > "$DEMO_DIR/20-page-late-advance.html"; grep -o "超期推进：[^<]*" "$DEMO_DIR/20-page-late-advance.html"

# ⑨ 停模拟服务：给自己记下的 PID 发 SIGINT（等同 Ctrl-C），退出码 0。只结束自己记下的 PID，不要按进程名批量结束。
quote > "$DEMO_DIR/21-status-before-stop.txt"
kill -INT "$SIM_PID"; wait "$SIM_PID"; echo "模拟服务已停，退出码 $?"

# ⑩ 错投与反向误投：两侧互不相认，拒绝之后库没有变化。
#    运营入口 = 普通服务 + 仓库外的空运营库。不要把这一步指向真实的运营库。
sha() { shasum -a 256 "$1" | cut -c1-64; }
PORT2=$(free_port); BASE2=http://127.0.0.1:$PORT2
python3 -m pigsy_scout web --port "$PORT2" --root fixtures/web-demo --workbench-db "$DEMO_DIR/operational.sqlite" > "$DEMO_DIR/web.log" 2>&1 &
WEB_PID=$!
for i in $(seq 1 40); do python3 -m pigsy_scout.demand_pilot status --url "$BASE2" > "$DEMO_DIR/22-op-status-before.json" 2>/dev/null && break; sleep 0.5; done
OP_SHA=$(sha "$DEMO_DIR/operational.sqlite")
#    模拟清单、模拟证据、旧版错标样例投向运营入口：每份 exit 2
for f in "$F/batch-quote-sample.json" "$F/legacy-mislabeled/batch-quote-sample.json"; do
  python3 -m pigsy_scout.demand_pilot import --url "$BASE2" --data-file "$f" 2>> "$DEMO_DIR/23-to-operational.err"; echo "import $f exit $?"
done
for f in "$F/evidence/ontime-sample.json" "$F/legacy-mislabeled/evidence/ontime-sample.json"; do
  python3 -m pigsy_scout.demand_pilot import-evidence --url "$BASE2" --evidence-file "$f" 2>> "$DEMO_DIR/23-to-operational.err"; echo "import-evidence $f exit $?"
done
cat "$DEMO_DIR/23-to-operational.err"
python3 -m pigsy_scout.demand_pilot status --url "$BASE2" > "$DEMO_DIR/24-op-status-after.json"; cat "$DEMO_DIR/24-op-status-after.json"    # 仍是空库
kill -INT "$WEB_PID"; wait "$WEB_PID"; echo "运营入口的演示服务已停，退出码 $?"
[ "$(sha "$DEMO_DIR/operational.sqlite")" = "$OP_SHA" ] && echo "运营库字节未变"
#    simulate 指向运营库：拒绝，不打开
python3 -m pigsy_scout.demand_pilot simulate --workbench-db "$DEMO_DIR/operational.sqlite"; echo "simulate 指向运营库 exit $?"
[ "$(sha "$DEMO_DIR/operational.sqlite")" = "$OP_SHA" ] && echo "运营库字节未变"
#    反向：普通服务指向模拟库。读数与需求页都拒绝（HTTP 409），不给运营读数。
SIM_SHA=$(sha "$DEMO_DIR/simulated.sqlite")
PORT3=$(free_port); BASE3=http://127.0.0.1:$PORT3
python3 -m pigsy_scout web --port "$PORT3" --root fixtures/web-demo --workbench-db "$DEMO_DIR/simulated.sqlite" > "$DEMO_DIR/web-on-simulated.log" 2>&1 &
WEB_PID=$!
for i in $(seq 1 40); do curl -s -o /dev/null "$BASE3/scouts" && break; sleep 0.5; done
python3 -m pigsy_scout.demand_pilot status --url "$BASE3"; echo "普通服务读模拟库 exit $?"    # exit 2：本库是模拟库
curl -s -o "$DEMO_DIR/25-page-refused.html" -w "需求页 HTTP %{http_code}\n" "$BASE3/demand-pilot"; grep -o "不提供运营读数" "$DEMO_DIR/25-page-refused.html"
kill -INT "$WEB_PID"; wait "$WEB_PID"; echo "退出码 $?"
[ "$(sha "$DEMO_DIR/simulated.sqlite")" = "$SIM_SHA" ] && echo "模拟库字节未变"

# ⑪ 重启：同一个 --workbench-db 重开模拟库，读数还在。换一个端口，上一个端口要过一会儿才释放。
PORT=$(free_port); BASE=http://127.0.0.1:$PORT
python3 -m pigsy_scout.demand_pilot simulate --port "$PORT" --workbench-db "$DEMO_DIR/simulated.sqlite" > "$DEMO_DIR/sim-restart.log" 2>&1 &
SIM_PID=$!
for i in $(seq 1 40); do python3 -m pigsy_scout.demand_pilot status --url "$BASE" > /dev/null 2>&1 && break; sleep 0.5; done
head -1 "$DEMO_DIR/sim-restart.log"    # 还是同一个模拟库
quote > "$DEMO_DIR/26-status-restart.txt"; cmp "$DEMO_DIR/21-status-before-stop.txt" "$DEMO_DIR/26-status-restart.txt" && echo "重启前后读数相同"
kill -INT "$SIM_PID"; wait "$SIM_PID"; echo "模拟服务已停，退出码 $?"
echo "一次性库在 ${DEMO_DIR}，确认不用后可整目录删除"
```

读数对照：

| 看到什么 | 含义 |
|---|---|
| ② 导入清单后 `quote_rate` 四个数全为 0，`rate` 为 `null` | 本批尚无买家确认，未起算；批次页照样写「限时有效报价率 0/0 · 暂无数据」并说明原因 |
| ③ 之后 2/4 | 两条按时成功；`late-advance` 此刻只有报价，算仅报价 |
| ④ 之后仍是 2/4 | 六份被拒，库内没有变化 |
| ⑤ 之后 2/5、`late` 1、`rate` 0.4 | V1 样例 |
| ⑥ 之后不变 | 复导不加计数，也不清掉买家证据 |
| ⑦ 从 0/1 变 1/1，「确认」始终是 1 | 旧回执留在分母；补结构化证据后成立，同一条线索不重复计 |
| ⑨ 退出码 0 | SIGINT 等同 Ctrl-C，服务正常收尾 |
| ⑩ 四份都是 exit 2，之后两个库的字节都不变 | 模拟数据进不了运营库，`simulate` 打不开运营库，普通服务也不读模拟库 |
| ⑪ 之后读数相同 | 模拟库的类别标记和导入的记录都在，重开接着用 |

被拒绝的 7 份：

| 文件 | 错在哪里 | 服务的回答里有 |
|---|---|---|
| `wrong-lead.json` | 线索不在该批次 | 线索 … 不存在 |
| `changed-content.json` | 事件号已存在，内容不同 | 只能重导同一内容，更正请使用新的 event_id |
| `other-leads-quote.json` | 推进绑到别的线索的报价 | 不是线索 … 的报价 |
| `operational-event.json` | 运营事件想进模拟批次 | 模拟与运营数据不得混用 |
| `audience-confirmation.json` | 粉丝兴趣当买家确认 | 须由买家或采购负责人提供 |
| `partial-rollback.json` | 一条合格、一条运营类别 | 整份拒绝，合格那条也不留 |
| `legacy-same-id.json` | 沿用旧回执号 | 同一回执号不能改写 |

### 运营数据与合成数据

合成示例是**模拟数据**，只经 `simulate` 命令进它自己的隔离模拟库，用完删除。不要导入试用（8881）或运营（8893，`data/demand-pilot/workbench.sqlite`）的服务。

入口、文件、库三处的类别必须一致，不一致就拒绝，库不动：

| 做法 | 结果 |
|---|---|
| 模拟清单或模拟证据投向普通服务 | 拒绝：清单或事件的 `data_class` 必须为 `operational` |
| 运营清单或运营证据投向模拟服务 | 拒绝：模拟入口只收 `simulated` |
| 旧版错标样例投向任一入口 | 拒绝。旧版合成报价样例曾标成 `operational`，现在按内容识别三处保留标记：批次标题的「【合成示例·非真实】」、`record_source` 里的「合成示例（模拟数据」、链接域名 `quote-sample.example.invalid`（保留域名，永不解析）。改名、复制、挪目录照样拒 |
| 普通 `web --workbench-db` 指向模拟库 | 需求页、读数与需求写入一律拒绝（HTTP 409），不给运营读数 |
| `simulate --workbench-db` 指向运营库 | 拒绝，不打开 |

模拟库带持久类别标记（表 `demand_store_class`），只写得进 `simulated`。没有这张表的库都是运营库，旧库不迁移。库里若留着旧版错标的合成报价样例，普通读数同样拒绝，并点名批次。真实批次的证据文件不要用 `qs-` 事件号前缀，也不要用这个域名。

### 安全操作

| 做法 | 原因 |
|---|---|
| 先 `status`，再导入 | 确认端口背后是哪个库、有哪些批次；`status` 不写库。模拟服务的 `status` 多一个 `data_class: simulated`。再核对服务启动时打印的库路径 |
| 事件号全库唯一，带上批次或线索前缀 | 同号同内容是重复，不写，保留首次的录入时刻；同号异内容拒绝；事件号已属于别的线索也拒绝 |
| 更正用新事件号 | 没有修改或删除事件的入口，改过内容的同一事件号会被拒 |
| 一份文件只写一条线索，不合格就整份重写 | 任一条不合格整份回滚，不留部分结果 |
| 停服务只结束自己记下的 PID | 按进程名批量结束会误伤 8881、8893 和其他会话的实例 |
| 合成样例只在 `simulate` 里演示 | 普通服务拒绝模拟数据与模拟库；显式 `--replay` 的服务拒绝一切导入 |
| 一次性库用完删掉 | 模拟库里的合成记录没有保留价值，留着只多一个要辨认的库 |

### 已有批次与旧回执

已有批次不需要迁移，也不需要重导清单。

- 还没有买家确认的批次照常显示，`quote_rate` 为 0/0，批次页写「本批尚无买家确认，未起算。限时有效报价率 0/0 · 暂无数据」。已确认但时限都未满的批次写「时限未满 N 条」和同样的「0/0 · 暂无数据」。读取不写库，只有第一次导入证据时才建事件表。
- 买家确认来了，就为那条线索写一份证据文件，`batch_id` 与 `lead_id` 用已有批次的。批次页列出全部线索，链接末段就是 `lead_id`。报价时限从首次确认起算，小时数取批次清单里的 `quote_deadline_hours`（缺省 72）。
- 复导同一份清单不清掉已导入的买家证据（上面第 ⑥ 步）。清单内容不能改，买家侧的事实只经证据文件进入。
- 旧回执指过去直接写进回执表的买家来向记录（方向 `buyer_confirmation` 或 `buyer_advance`，没有录入时刻）。现在的入口产生不了它们，读取时原样保留：
  - 旧确认按可得的 `sent_at` 留在分母里；详情页写「录入时间未记录」，不补造录入时间。
  - 旧推进让线索继续算「通过验证」，但绑不到有效报价，不能据此判成功。报价率里这条线索算无有效报价，即上面第 ⑦ 步的 0/1。
  - 要让它成立，补一份结构化证据（确认、报价、推进）。确认的 `at` 照实写首次确认的发生时刻；期限取旧回执的 `sent_at` 与结构化确认里最早的一个。成立后同一条线索仍只计一次。
  - 事件号不要沿用旧回执号，同号回执已存在且内容不同会被拒。

这套读取口径由 `tests/test_demand_evidence.py` 的 `LegacyTests` 和 `LegacyAdoptionTests` 钉住；服务上的演示是上面第 ⑦ 步。那两条 `INSERT` 只用来复现旧库的样子，并且只在含合成批次的库里生效，不要对别的库执行。

### 报价率怎么读

- 分子：时限内（含截止时刻）既有有效报价、买家又在时限内推进的需求数。分母：报价时限已满的已确认需求数。`immature` 是已确认但时限未满的条数，到期后才计入分母。`late` 是超期才推进且没有按时成功的条数。分母为 0 时 `rate` 为 `null`，页面写「0/0 · 暂无数据」；有比率时百分比保留 1 位小数。
- 有效报价覆盖已确认的规格与数量（固定单量须相等，范围须覆盖），含价格、币种、交付条款，不早于确认，起订量不高于确认数量；给了 `valid_until` 的，在推进时刻未过期。
- 推进引用同一条线索的一张报价，不早于确认和报价；推进方与确认方是同一买家（按 `organization` 比较，去空白、不区分大小写）。
- 一条线索有多张报价、多次推进只计一次，取最好的一桶。多批合计按分子、分母相加后再算比率。
- 确认率里的「观察期已满 / 未满」是另一回事（首次发现起 14 天），与报价时限无关。

### 已知边界

- `evidence_ref` 只收 http(s) 链接，比验证闭环的事件规则严。一份证据文件只绑一条线索。
- 发生时刻不得晚于录入时刻，没有时钟容差。
- 已有确认之后，补录一份更早、且规格、数量或买家不同的确认会被拒，即使还没有推进。如确属另一项需求，另建线索。
- 旧版错标样例靠三处保留标记识别，标记全被改掉的副本认不出来，见「运营数据与合成数据」。

## D6 跨站转载的核实和撤销

先核对转载中指向原帖的链接、料号以及买家信息。作者、标题、正文或料号相近都不足以判定为转载。没有同源依据时保留为两条独立线索。服务只校验本库记录，不会打开外部网页替人判断。

- 新清单可在转载行同时提供 `original_post_url` 与 `repost_reason`。前者须完整匹配同批或已入池的一条原帖 `post_url`，后者填写可复核的同源依据（1–500 字）。同批行顺序不限。失败时回滚整批。
- 已导入的两条线索通过本地工作台执行以下命令。批次和线索 ID 均填**转载**的，网址填**原帖**的。按操作选一条命令，先核实 `WORKBENCH_URL` 指向本次有权操作的服务与库。不要用试用库验证示例。模拟服务使用 `--data-class simulated`。普通服务与模拟服务互斥，回放服务拒绝写入。

```bash
python3 -m pigsy_scout.demand_pilot link --url "$WORKBENCH_URL" \
  --data-class operational --batch-id "$COPY_BATCH" --lead-id "$COPY_LEAD" \
  --original-post-url "$ORIGINAL_URL" --reason "$VERIFIED_REASON"
```

仅在确认原关联有误时运行撤销命令。

```bash
python3 -m pigsy_scout.demand_pilot unlink --url "$WORKBENCH_URL" \
  --data-class operational --batch-id "$COPY_BATCH" --lead-id "$COPY_LEAD" \
  --original-post-url "$ORIGINAL_URL" --reason "$UNDO_REASON"
```

- 仅允许直接归入原帖。原帖批次发现日不得更晚、报价时限必须一致、双方至少有一个相同料号。付款方冲突、确认主体或规格数量冲突、无法安全合并的旧回执、错误目标、自引和循环都拒绝。补录冲突的确认时整份证据回滚。仍按原有规则在同一来源记录有引用关系的确认、报价与推进。
- `POST /demand-pilot/repost` 接收表单字段 `action`、`data_class`、`batch_id`、`lead_id`、`original_post_url`、`reason`。同一操作重复执行返回 `changed=false`。每次变更在 `demand_repost_log` 追加服务器时间、双方标识、动作和理由，无需改写冻结清单。复导相同清单不会重建已撤销的关系。
- 原始行、事件、回执、来源链接始终保留。按 `as_of` 时已生效的归属，将独立线索、成熟分母、联系线索、买家确认、通过验证、限时报价归给原帖批次。采用组内最早可见确认起算报价时限，归并不会自行产生确认或推进。不同站点重复收录同一外发（链接、时间、发件人、收件人、正文相同）或同一供应凭据（链接、料号、渠道、依据、观察内容相同）取单个来源的最大记录数。仅采集日期不同不增加凭据数。未归并线索维持原计数。

## 冻结后补录外发

沿用 `import-evidence`。一个文件只针对一个批次和一条线索，只放外发回执，不与买家确认、报价或推进混录。以下是模拟示例，仅在模拟服务上使用，文件放在项目目录或登记的额外根目录内。运营服务仅收本库真实批次的 `operational` 凭证。

```json
{
  "batch_id": "batch",
  "lead_id": "a",
  "data_class": "simulated",
  "outbound_receipts": [
    {
      "receipt_id": "r1",
      "direction": "outbound",
      "kind": "poster",
      "sender": "模拟运营",
      "recipient": "模拟发帖人",
      "sent_at": "2026-11-02T09:00:00Z",
      "url": "https://forum.example.test/t/910001/2",
      "body": "请提供完整规格、数量和交付时间。"
    }
  ]
}
```

```sh
python3 -m pigsy_scout.demand_pilot import-evidence --url "$SIMULATION_URL" --evidence-file "$OUTBOUND_JSON"
python3 -m pigsy_scout.demand_pilot status --url "$SIMULATION_URL"
```

回执须带真实发出时刻和原始凭证链接。补录时刻由服务写入。重复提交相同编号和内容不会增加计数，同号内容冲突或另换编号重复同一外发时整份回滚。原清单不可改，复导不会删除补录。只记录已经完成的联系，不会代发消息。新补录须发出和录入都不晚于读取时点才可见。原清单无单笔补录时刻，仅依发出时间。

实时买家确认数 `buyer_confirmed` 与成熟确认率分开。观察期截止当刻及之前发生、读取时已录入的确认，才计入成熟批次的 `confirmation_rate`。已联系确认率 `contacted_confirmation_rate` 的分母是观察期内已有外发或买家主动确认、推进的成熟线索，含对发帖人或转述人的外发，不能推断已直接联系付款人。`contacted_leads` 仅表示截至读取时已有外发的独立线索。分母为零时比例为空。观察期外确认仍启动独立报价时限。
