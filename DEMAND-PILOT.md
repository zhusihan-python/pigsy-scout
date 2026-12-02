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
