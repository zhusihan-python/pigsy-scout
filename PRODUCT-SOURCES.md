# 按型号查询商品与论坛扩展

基线为已推送的 Web 提交 `35abb84`。入口以制造商和完整型号、GTIN 或平台商品标识查询，市场作为筛选条件，查询无需输入店铺。用户选择本轮用公开目录与回放验证。四项共用此记录，工作者只修改各自章节。ZCode GLM-5.4 记录设置、改动、回放与真实请求、缺项和最终文件指纹。Codex 复核。

## Codex 复核 · 2026-12-02

已发布的 Web 工作台基线对应 [35abb84](https://github.com/zhusihan-python/pigsy-scout/commit/35abb8420557676d7ae8908004b172051c87f10e)。本次提交包含 P1、P2、P3、F1 的实现、测试和合成样本，验收范围为公开目录实查和离线合成回放。文中 `data/` 路径指向验收机器保留的原始收据和日志。仅克隆仓库时，依赖本机收据的测试会跳过。

| 入口 | 本轮验证结果 |
|---|---|
| 商品目录 · P1 | Shopify 美国市场公开实查 `LM358`，用官方示例 agent profile 取得首批 10 个商品。其中 Nexus Electronics LLC 的商品标题为 `LM358`。返回记录缺少可核对的制造商料号，仅列为销售商候选。未取得销量或库存件数。[实查收据](data/qa-sources/probe-shopify-example/live-query-2.json) |
| 型号数量证据 · P2 | 本机可导入授权报表，销量展示统计周期，库存展示快照时间，两者都保留数据提供方和覆盖范围。合成回放覆盖精确匹配、零值、缺值、重复导入和无效批次整批零写入。 |
| Amazon 数量 · P3 | 按市场、ASIN 和日期查询授权账户销量，按卖家 SKU 核对 ASIN 后查询 FBA 可售库存。未授权真实请求返回 403。合成回放中 `B0SYNTH001` 的周期销量为 64 件，库存快照为 21 件；生产账户数值待有授权后联验。 |
| 论坛 · F1 | Electrical Engineering 与 Engineering Stack Exchange 的公开取样分别取得 50、15 篇帖子，本次默认关键词均命中 0 篇。两站回放分别命中 3、2 篇。复核覆盖选择来源、保存 Scout、执行批次和跨站同号帖子去重。 |

**验收结论**　P1、P2、P3、F1 在约定范围内通过。ZCode 在 Python 3.11.15 与 3.14.7 各运行 587 项测试，均通过，失败、错误、跳过及资源告警均为 0。回归前后及演示启动时的 117 个文件清单摘要均为 `41686522848cb7c823d946bbcaf3e9039c792c301648ad178c4edef430754769`。本机 8890 的 11 个页面均返回 HTTP 200，两个论坛回放批次均已完成。[完整回归](data/qa-sources/final/accepted-41686522/regress-summary.txt) · [页面与演示服务收据](data/qa-sources/final/demo-receipt.json)

较早一次测试清理按命令行模式终止进程，可能影响当时并行的其他 unittest 进程，影响范围未确认。本项目随后在隔离的临时目录完整重跑。演示收据还保留了早期浏览器脚本读取 HTTP 状态时的异常；最终各入口的状态、标题和页面内容见逐项记录。

## 任务与验收标准

### 下一阶段 · 先探测型号，再做卖家账户对账（2026-12-02）

基线为 `6216781`。首期沿用美国市场，以 Texas Instruments 的完整订购料号 `LM358DR` 为样例。运营从现有商品查询页输入制造商和料号，查看渠道供给、市场报价和需求迹象。首期可用公开资料和获准使用的回放启动，数据服务自身的开发者账号或订阅按来源单独评估。[TI 料号原页](https://www.ti.com/product/LM358/part-details/LM358DR)

| 首期任务 | 入口与依赖 | 验收标准 |
|---|---|---|
| 1 · 核对料号与渠道库存（A1/A3） | 从商品查询页进入。以 TI 核对制造商、完整料号和包装，优先评估 DigiKey；沿用数量证据入口接收有权使用的样本。 | 查询 LM358DR 能追溯原厂依据。LM358 系列名、不同后缀、不同制造商和套装分别显示匹配理由。渠道可供数附单位、包装、地区和时间；同一库存池的整卷与剪带报价避免重复求和。[DigiKey 查询说明](https://developer.digikey.com/products/product-information-v4/productsearch/keywordsearch) |
| 2 · 查 Amazon 商品与需求信号（A1/A3） | 在同一型号页评估获许可的市场数据服务，首选评估 Keepa 对美国站和该型号的实际覆盖。记录服务准入、费用、可展示及保留的字段。 | 有证据的 ASIN 显示销售商、包装数量、历史价格和来源可提供的需求信号。缺少型号依据的结果只列候选。排名保留原指标；销量估算标注方法、周期与覆盖。查无匹配、无访问权和真实零值可区分。[Keepa 数据说明](https://keepa.com/api-docs/) |
| 3 · 同页验收（A1/A2/A3） | 1 和 2 可并行。ZCode GLM-5.4 实现并验证，Codex 对照同一修订复核。 | 在没有 Amazon 卖家凭据的环境从页面完成一次查询，逐字段显示来源、时间、覆盖范围；重复运行不增加独立证据，显式回放零外联。提供真实来源与回放各自的结果。某渠道只完成回放时，该渠道生产状态保持待验。 |

**后续接入**　Shopify UCP 用于适用的采购找货场景，具备用途依据和 agent 身份后联验。Amazon SP-API 用于核对授权账户的实际销量和 FBA 库存，有合适账户和可核账 SKU 后启动。以下依赖只适用于各自任务。

**首期复核记录**　从现有商品页查询 TI `LM358DR` 已取得原厂 OPN、8 引脚 SOIC 和每卷 2,500 件包装规格。两次真实查询均只访问 `www.ti.com`，保留 1 条独立证据。DigiKey 美国商品页可人工核验渠道型号与包装；生产库存、Keepa 对此料号的实际 ASIN 覆盖、价格历史及购买次数仍待有权访问相应数据源后验证。回放同一型号两次并改用其中一个 ASIN 检索后，独立证据均为 11 条。复制改名的合成文件在普通服务中仍只计入模拟证据；授权文件的市场不匹配会被拒绝，缺少的观测时间显示为未知。[页面与请求收据](data/model-probe-lm358dr/web-acceptance-receipt.json) · [本机回放入口收据](data/model-probe-lm358dr/replay-demo/demo-receipt.json)

**发布后实查 · DigiKey 美国站**　2026-12-02 20:47:50（北京时间，UTC 12:47:50）读取公开商品页，制造商为 Texas Instruments，完整料号为 `LM358DR`。页面现货为 56,231 件，整卷标准包装为 2,500 件，另提供剪带和 Digi-Reel。三种包装共用页面列出的库存，按一条渠道观察记录。此时间为读取时间，生产 API 对账仍待授权。[DigiKey 商品页](https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658)

**Amazon 美国站与论坛实查 · 2026-12-02**　在 Amazon.com 以 `Texas Instruments LM358DR` 检索，本次结果页读取到 16 个不同 ASIN，打开标题相关的 3 个详情页。认定精确命中需要能核对制造商、完整订购料号及商品包装。从本页取得的证据仅支持候选关系。[检索入口](https://www.amazon.com/s?k=Texas+Instruments+LM358DR)

| 商品 | 实际页面字段 | 处理 |
|---|---|---|
| [B0FPQNCRGV](https://www.amazon.com/dp/B0FPQNCRGV) | 标题写 50 件，同时列出 LM358DR、LM358DR2G；制造商栏为 VANXY | 保留候选，芯片原厂待核 |
| [B09M3H61WF](https://www.amazon.com/dp/B09M3H61WF) | 100 件，制造商为 Reland Sun，Part Number 为 756552533014，标题含多个后缀 | 保留候选，原厂及完整料号待核 |
| [B09BVQSQ5V](https://www.amazon.com/dp/B09BVQSQ5V) | 标题写 50 件，当前选项为 LM358；制造商为 Reland Sun，Part Number 为 739227857462 | 保留为系列候选 |

检索页还返回 Texas Instruments 的 `MC1458P`，因型号不同排除。本次精确 ASIN 为 0，仅代表已检查的结果；TI 该料号的 Amazon 销量仍为未知，候选商品的价格、排名或购买次数不归入该料号。Keepa 订阅暂缓。当前项目环境未配置 DigiKey 生产凭据或授权导出，网页库存观察保留原时间，待有授权后再做同期 API 对账。

论坛检索覆盖 Electrical Engineering、Engineering Stack Exchange，并补查 TI E2E。Electrical Engineering 的[维修替代讨论](https://electronics.stackexchange.com/questions/646544/lm358dr-as-lmv358-replacement)询问损坏板上的 LMV358 能否由 LM358 替代，[规格讨论](https://electronics.stackexchange.com/questions/713402/difference-between-vid-and-vidr)比较 TI 与 onsemi 器件。两条均缺当前买家采购意向。另检索到的 [2,500 件询价](https://salespatriot.com/industries/distribution/electronics)出现在软件厂商产品演示中，未取得买方原始公告。此次新增可验证采购线索为 0。

### 从近期缺料与替代请求反查供应（2026-12-02）

按论坛显示的发帖日期记录。两位发帖人描述自己的需求，另一帖由分销商工作人员转述客户请求。三条均缺采购数量、收货地和最迟到货日，列为待跟进线索。下列库存来自各渠道公开页面的索引快照，检索日为北京时间 12 月 2 日。预计到仓指分销商的补货计划，厂家标准供期指超出现货时的生产估期。DigiKey 美国站现场核对停在人机验证页。

| 原帖与需求 | 完整料号与供应证据 | 下一项确认 |
|---|---|---|
| **待人工跟进 · 试产缺料**。11 月 19 日，开发者称投入 18 个月的设备因缺 MCU 延误试产板装配。11 月 21 日再次询问供货商，希望尽量保留硬件和固件。[ST 原帖](https://community.st.com/stm32-mcus-products-25/concern-over-stock-levels-stm32l433rct6p-169499) | STMicroelectronics `STM32L433RCT6P`。ST 商城旧快照曾标有货，未给出可订件数。Mouser 印度站上周索引显示现货 0，在订 1,920 件，预计 2027-02-22 到仓，厂家供期 52 周。帖中其他用户提到的 `STM32L443RCT6` 涉及板级变更。[ST 原厂料号页](https://estore.st.com/en/stm32l433rct6p-cpn.html) · [Mouser 供货页](https://www.mouser.in/en/ProductDetail/STMicroelectronics/STM32L433RCT6P?qs=5aG0NVq1C4w37CrDvhaloQ%3D%3D) | 核实试产是否仍待料、首批数量、收货地和最迟到货日，再向同料号渠道核实可分配数量与出货日。量产需求另行确认。 |
| **停产替代**。11 月 10 日，用户寻找定位、授时模块，询问替换后硬件与配置需改多少。[DigiKey 原帖](https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354) | u-blox 原件 `LEA-6H-0-001` 的可交付库存和交期未知。候选 `MAX-M10S-00B` 在 Mouser 美国站上周索引中现货 0，首批在订 14,814 件预计 2027-01-04 到仓，厂家供期 18 周。原帖回复指出封装和接口不同。[u-blox 系列停产通知](https://www.mouser.com/PCN/u-blox_u_blox6_Modules_EOL_UBX_23001070.pdf) · [Mouser 候选料号页](https://www.mouser.com/en/ProductDetail/u-blox/MAX-M10S-00B?qs=sGAEpiMZZMu3sxpa5v1qruWiePTuESx6CbUcaFAUPLg%3D) | 先确认维修原板还是允许改板，再核对现用 UART／USB 接口及授时脉冲要求。 |
| **客户请求转述**。12 月 1 日，DigiKey 工作人员转述客户正在寻找恒流 LED 驱动器的替代品，并给出两个候选。[DigiKey 原帖](https://forum.digikey.com/t/alternative-for-es-led-driver-ld-cu3536af/73990) | ES `LD-CU3536AF` 原厂有产品页，供量和交期未知。Candela 同号页面标记 MAGTECH，两仓合计 0 件，品牌对应关系待核。候选 MEAN WELL `APC-12-350` 在 ECAS 五天前索引中有 18 件可立即发货。另一候选是 Hatch `LC12-0350P-120-C`。[ES 原厂](https://www.esop-power.com/products_detail/58.html) · [Candela 同号页](https://www.candelacorp.com/product/LD-CU3536AF) · [ECAS 候选库存](https://store.ecas.ro/ro/products/mean-well-apc-12-350?variant_id=variant_01KWKK70ZTHWK3V9HB710G6HN7) · [Hatch 候选分销页](https://www.digikey.com/en/products/detail/hatch-lighting/LC12-0350P-120-C/19188606) | 需取得原件铭牌、输入电压、灯串工作电压及安装尺寸，才能判断哪个候选合用。客户身份及需求规模未知。 |

本轮仅记录公开需求与供货证据，买家直接确认 0 条，可直接报价 0 条。未联系发帖人或供应商，未写入工作台运营指标。

#### ST 试产线索复查（北京时间 2026-12-02）

展开原帖全部 9 条回复。作者在 11 月 23 日说明，其板上未使用外部开关电源，当初选择 P 版本是因为有对应评估板。他可以修改 PCB，但担心在试产前更换 MCU 需要重新验证。原帖已标为「已解决」，获选回复建议修改布局。作者未披露是否已改板、是否买到器件、首批用量、收货地或最迟到货日。状态更新为「历史缺料属实，当前需求待本人确认」。[原帖与采纳的回复](https://community.st.com/stm32-mcus-products-25/concern-over-stock-levels-stm32l433rct6p-169499?postid=756268#post756268)

| 精确料号与渠道 | 本次观察 |
|---|---|
| `STM32L433RCT6P` · [DigiKey 美国站](https://www.digikey.com/en/products/detail/stmicroelectronics/STM32L433RCT6P/8257917) | 当日实页显示现货 0，可接受欠单。810 件预计 2026-12-18 到仓，另有 150 件预计 2027-12-01 到仓。尚无针对该试产批次的配额或送达日。 |
| `STM32L433RCT6P` · [ST 商城](https://estore.st.com/en/stm32l433rct6p-cpn.html) · [TME 国际站](https://www.tme.eu/en/details/stm32l433rct6p/st-microcontrollers/stmicroelectronics/) | 当日实页分别显示缺货、库存 0。TME 列厂家标准供期 13 周。原厂旧快照的有货标记已过时。 |
| `STM32L433RCT6P` · [ODG Electronics](https://www.origin-ic.com/products/detail/STM32L433RCT6P/5336173) | 两周前的卖家页面索引显示香港发货、库存 6,004 件、1 件档 US$45.5927。实时商品页停在人机验证。当前可分配数量、批次来源和实际发货日待卖方确认，列为原件询价渠道。 |
| `STM32L443RCT6` · [DigiKey 美国站](https://www.digikey.com/en/products/detail/stmicroelectronics/STM32L443RCT6/6132760) | 12 月 2 日打开商品页，托盘装现货 916 件，1 件档 US$7.35，10 件档 US$5.635/件。可小批量订购。改板与验证仍待作者决定，送达日取决于数量、下单时间和目的地。 |
| `STM32L433RCT6` · [立创商城](https://www.lcsc.com/product-detail/C160656.html) · [ST 商城目录](https://estore.st.com/en/products/microcontrollers-microprocessors/stm32-32-bit-arm-174-cortex-174-mcus/stm32-ultra-low-power-mcus/stm32l4-series-page12.html?p=13) | 立创上月索引为 106 件，当日 ST 目录索引显示原厂商城缺货。此型号也须改板，尚未获作者选用。 |

当前状态为**待人工跟进**，尚未联系。ST 社区当前会话显示未登录，社区要求发帖、回帖由成员本人撰写。运营人员如在原帖跟进，先问试产是否仍在等带 P 的版本，若仍缺，再确认首批数量、收货国家或地区及最迟到货日。原帖如反馈已解决采购，则关闭该线索。[ST 社区发帖规则](https://community.st.com/community-guidelines-160/why-predominantly-ai-generated-posts-and-replies-on-the-st-community-are-not-allowed-127282)

#### u-blox 与 LED 驱动器供应复查（北京时间 2026-12-02）

两条请求均缺采购数量、目的地和最迟到货日。以下为当日打开的渠道商品页；Mouser 补货计划单独标明为上周索引。库存为各渠道展示量，实际到货日待收货地及卖方确认。

| 请求与精确料号 | 供应渠道、数量及交期 | 跟进条件 |
|---|---|---|
| u-blox 原模块 `LEA-6H-0-001` | 核对到原厂早期数据表中的完整型号。LEA-6H 系列最后发货日为 2024-01-31。本轮未找到该精确后缀有可核件数和发货日的渠道。[早期数据表](https://lamss.mit.edu/herons/docs/LEA-6_DataSheet_GPS-G6-HW-09004.pdf#page=2) · [停产通知](https://www.mouser.com/PCN/u-blox_u_blox6_Modules_EOL_UBX_23001070.pdf) | 若只接受原板维修，需核实同后缀余货、来源和批次。 |
| u-blox 替代模块 `MAX-M10S-00B` | 立创商城 C4153167 显示 **733 件可发，1 件起订**，单件 US$10.8995。Mouser 美国站上周索引为 0 件，首批预计 2027-01-04 到仓，超量厂家供期 18 周。[立创商城](https://www.lcsc.com/product-detail/C4153167.html) · [Mouser](https://www.mouser.com/en/ProductDetail/u-blox/MAX-M10S-00B?qs=sGAEpiMZZMu3sxpa5v1qruWiePTuESx6CbUcaFAUPLg%3D) | 封装不同，先确认能否改板、旧机使用 UART 还是 USB，以及授时脉冲的精度和配置要求。新模块提供 UART、I²C 和 TIMEPULSE，原生 USB 不在其接口列表中。[需求原帖](https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354) · [原厂数据表](https://content.u-blox.com/sites/default/files/MAX-M10S_DataSheet_UBX-20035208.pdf) |
| ES 原型号 `LD-CU3536AF` | 加拿大 Mastervox 商品规格和图片铭牌与原型号相符，页面显示**有货，CA$19.99/件**；数量、具体出货日待确认。Candela 同号条目标为 MAGTECH，加州和宾州两仓均为 0 件。[Mastervox 商品页](https://www.mastervox.com/en/new-products/ldcu3536af-led-driver-cc-350ma-3-36v) · [商品铭牌](https://assets.1.commercebuild.com/ad7cb032b5d5109c597ccff4162d0fbf/contents/LDCU3536AF/thumbnail/big_ldcu3536af.jpg) · [Candela](https://www.candelacorp.com/product/LD-CU3536AF) | 优先核对客户旧件铭牌和收货地区。ES 数据表的对应列为 350 mA、3–36 V、额定最大 8 W。[ES 原厂](https://www.esop-power.com/products_detail/58.html) |
| MEAN WELL 候选 `APC-12-350` | ECAS 商品页显示 **18 件可立即发货**。[ECAS](https://store.ecas.ro/ro/products/mean-well-apc-12-350?variant_id=variant_01KWKK70ZTHWK3V9HB710G6HN7) | 350 mA、9–36 V，尺寸 77 × 40 × 29 mm。原厂规格书注 5 排除欧盟和中国的 LED 灯具用途。须核安装地、用途、灯串电压及安装空间。[原厂规格书](https://www.meanwell.com/Upload/PDF/APC-12/APC-12-SPEC.PDF) |
| Hatch 候选 `LC12-0350P-120-C` | Super Bright LEDs 显示**有货**，未公布数量。常规订单按美国中部时间工作日 15:00 前通常当天发，FedEx 或零担订单截止 13:00。Candela 两仓当日为 0 件。[Super Bright LEDs](https://www.superbrightleds.com/lc12-0350p-120-c) · [发货规则](https://www.superbrightleds.com/shipping-info) · [Candela](https://www.candelacorp.com/product/LC12-0350P-120-C) | 120 VAC 输入、350 mA、6–32 V 输出，支持相位调光。确认现场电源、负载、尺寸及是否接受调光型号；230 V 市电排除此件。[原厂规格书](https://www.hatchlighting.com/wp-content/uploads/2022/09/LC12-C-Case_Spec-Sheet_09142022.pdf) · [需求原帖](https://forum.digikey.com/t/alternative-for-es-led-driver-ld-cu3536af/73990) |

**两条 DigiKey 原帖的需求确认（北京时间 2026-12-02）**　两条跟进均已发布，逐帖核对了正文与回帖链接。u-blox 已直接联系原发帖人。LED 已联系转述客户需求的 DigiKey 工作人员，尚未直接接触终端客户。两条均待回复，买家需求确认数新增 0。

- **u-blox，23:49:02 发给 Jimmy**：Are you repairing an existing board that needs the LEA-6H-0-001 footprint, or can you revise the PCB for the MAX-M10S-00B? LCSC lists the MAX module in singles. If a redesign is possible, which interface does the board use, and what timing accuracy do you need from the pulse output? [第 4 楼回执](https://forum.digikey.com/t/obsolete-lea-6h-0-001/73354/4)
- **LED，23:48:13 发给 Brian**：Mastervox in Canada lists the original LD-CU3536AF, and its product photo shows the ES label. Does that label match your customer’s driver? If they still need one, which country would it ship to, how many do they need, and when do they need them? That would help determine whether the original is a practical option. [第 2 楼回执](https://forum.digikey.com/t/alternative-for-es-led-driver-ld-cu3536af/73990/2)

| 后续任务 | 负责人及依赖 | 验收标准 |
|---|---|---|
| 2S · Shopify 用途与 agent 身份（A3） | 产品负责人先确认真实场景。向买家展示商品并协助采购可按官方使用指南设计；内部市场监测、持续采集或长期建库需先取得覆盖该用途的许可或另选授权来源。 | 记录适用用途、保留期限与对外归属链接。具备用途依据后，在自有 HTTPS 域名发布兼容的 UCP profile，配置现有 PIGSY_SHOPIFY_UCP_PROFILE；首选 Signed 层，增加请求签名、公钥发布及换钥测试。仅 profile 的匿名调用保留为开发测试。 |
| 3S · Shopify 正式目录联验（A1/A3） | 依赖 2S，用同一个美国市场查询在正式商品页手动触发 | 用己方 agent 查询 LM358 及相似后缀，记录协商结果、变体、销售商和可售状态；有结构化身份依据才精确匹配，保留商品归属链接。核验签名失败、429 退避与缓存过期。销量及精确库存如需纳入内部分析，由有权提供这些字段的商户或供应商通过现有报表入口交付。 |
| 2A · Amazon 授权（A1/A3） | 账户负责人确认是否有自有专业卖家账户或合作卖家、美国站点和可核账样品。自有账户走私有应用自授权，合作卖家走适用的第三方应用授权。 | 在开发者资料和应用中核对角色，以 Product Listing 验证目录、销量和 FBA 库存；报价另核 Pricing。角色变更后重新授权。沿用现有 LWA client ID、client secret、refresh token 配置和刷新逻辑，在目标市场发起真实只读调用。 |
| 3A · Amazon 数量对账（A1/A2/A3） | 依赖 2A，卖家提供一个可核账的子 ASIN、卖家 SKU、已结束周期的销量及带时间的库存对照 | 按相同市场、时区和周期核对 unitCount；记录库存查询时间、库存更新时间和波动，核对 fulfillableQuantity。用相似料号、零值或空记录复验展示。正数的范围限定于授权账户；每项差异有解释或保持待验。 |

Amazon 依据见[开发者接入](https://developer-docs.amazon.com/sp-api/docs/onboarding-overview)、[目录检索](https://developer-docs.amazon/sp-api/lang-en_en/docs/search-catalog-items)、[销量角色](https://developer-docs.amazon/sp-api/lang-en_US/docs/sales-api)与[FBA 库存角色](https://developer-docs.amazon/sp-api/lang-en_us/docs/fba-inventory-api)。Shopify 依据见[目录用途与缓存规则](https://shopify.dev/docs/agents/catalog)、[profile 协商](https://shopify.dev/docs/agents/profiles)与[认证和限流](https://shopify.dev/docs/agents/profiles/auth-and-rate-limiting)。

| 任务 | 入口与范围 | 验收 |
|---|---|---|
| P1 · A1/A3 | Web 数据源页进入商品查询。Shopify Global Catalog 与 Amazon Catalog Items/报价使用官方接口，支持未配置、实时和离线样本状态 | 按型号跨商家查找，保留来源、市场、变体、商家及证据。区分精确命中和相似候选，输入近似型号或不匹配品牌不能得到精确数值。无权限、限频、缺字段和确无结果可区分。显式回放零外联。 |
| P2 · A2/A3 | 同一查询查看数量证据。提供按型号导入获授权销售或库存报表的本机入口，可演示精确数值 | 明确销售数量和统计周期、库存数量和快照时刻、单位、数据覆盖的卖家或供应商和来源。未知与零分开，重复导入幂等。可售状态、销售排名和报价不可折算成件数。禁止冒称覆盖平台全量，卖家身份和制造商身份单独标注。 |
| P3 · A2/A3 | Amazon 精确 ASIN 的授权账户数量查询。提供 Sales API 的销量及有卖家 SKU 时的 FBA 可售库存查询，从商品查询页进入 | 使用现有平台鉴权与市场，不需填写店铺。按 ASIN、周期展示 unitCount，按 SKU 核对返回的 ASIN、市场、SKU 后展示 fulfillableQuantity 与库存时间。无授权、无记录、真实零、合成数据分别标记。 |
| F1 · A1/A2 | 扩展适合零件探测的论坛，沿用来源页、预览、Scout 与批次入口 | 加入至少两个公开工程社区。选定来源后能保存运行、取证与去重；不同站点同号帖分别保留。真实小窗口取样与模拟命中分别记载，验证权限与回放隔离。 |

官方协议核对入口包括 [Shopify Global Catalog MCP](https://shopify.dev/docs/agents/catalog/global-catalog)、[Amazon Catalog Items](https://developer-docs.amazon.com/sp-api/docs/catalog-items-api-v2022-04-01-reference) 和 [Stack Exchange questions](https://api.stackexchange.com/docs/questions)。

### P1 已核对的真实请求与范围

2026-12-02 的原始收据和协议快照在 `data/web-ui/p1-probes/`。Shopify Global MCP 的 tools/list 成功返回 schema。调用 search_catalog 缺少本项目的 agent profile 时，服务返回 HTTP 422、invalid_profile_url。Amazon 美国站目录缺少 LWA access token 时返回 HTTP 403、Unauthorized。上述请求均未取得商品或数量。用于查找的目录、报价与按权限获取的数量应保留各自的来源。报价适配器可直接核对 [Amazon 商品报价官方模型](https://github.com/amzn/selling-partner-api-models/blob/main/models/product-pricing-api-model/productPricingV0.json)。授权账户销量和 FBA 库存使用 [Sales v1 模型](https://github.com/amzn/selling-partner-api-models/blob/main/models/sales-api-model/sales.json) 和 [FBA Inventory v1 模型](https://github.com/amzn/selling-partner-api-models/blob/main/models/fba-inventory-api-model/fbaInventory.json)。

## P2 · 商品数量证据 · 对接契约（供主线挂载）

**模块边界**　新增 `pigsy_scout/product_quantities.py`（数据层 + 渲染 + 路由）与 `tests/test_product_quantities.py`。**不修改** `web.py` / `webviews.py` / `workbench.py` / `webfollow*.py`；复用 `webfollow.normalize_data_class` / `utc_now` / `ocds.format_utc`。兼容 Python 3.11。

**挂载方式**（与 W3/W4/W5 同形）

```python
from pigsy_scout import product_quantities as pq
store = pq.QuantityStore(wb.db_path, replay_only=wb.replay_only)  # 同一 SQLite；独立表 product_qty_records
# replay_only 仅由显式 --replay 设置；普通服务缺省 False，可导入经授权报表并按运营视角查询
router = pq.QuantityRouter(store, render_page_fn=self._extension_page)
resp = router.dispatch("GET", path, query=query)        # 未命中返回 None
resp = router.dispatch("POST", path, query=query, form=form)  # 须在主线同源校验之后调用
```

**P1 同页联动**（推荐，不要求跳页）：P1 查询页在拿到 `brand/model/market` 后直接调用

```python
records = store.query(q=model, brand=brand, market=market, data_class="simulated")
fragment = router.render_results_fragment(records, data_class="simulated", term=model, base_path="/product-quantities")
```

把 `fragment`（一段 `<div class="card">`，无 `<html>`/`<form>`）插在 P1 结果下方即可；`base_path` 决定「详情」链接前缀。

**GET 路由**

| 路由 | 用途 |
|---|---|
| `/product-quantities` | 查询页：`?q=<型号或GTIN>&brand=<品牌>&market=<市场>`。无 `q` 只显示表单与导入入口 |
| `/product-quantities/import` | 粘贴导入页：可复制的表头与样例、文本框；`?data_class=` 选导入到哪一类 |
| `/product-quantities/records/<record_id>` | 单条证据详情：来源、主体与角色、覆盖范围、原始行、指纹、导入时刻 |

**POST 路由**

| 路由 | 表单字段 | 返回 |
|---|---|---|
| `/product-quantities/import` | `csv_text`（必填，首行表头）、`source_label`（可选显示名）、`data_class`（`operational` / `simulated`；普通服务缺省 `operational`，`--replay` 服务缺省且只接受 `simulated`） | 全部成功/全部幂等 → 303 回查询页带 `msg`；任一行非法 / 与已有记录冲突 / `data_class` 非法（`--replay` 服务下非 `simulated` 即非法）→ 400，**逐行列出全部错误**（行级错误 + 可解析行的冲突一起列，横幅给出总数），原文原样回显在 textarea，整批零写入 |

**CSV 字段约定**（首行表头；列顺序无关，列名区分大小写；缺任一必填列整体拒绝）

| 列名 | 必填 | 说明 |
|---|---|---|
| `source_ref` | 是 | 报表出处：文件名 / 系统导出名 / 账期。同一 `source_ref` 视为同一份报表 |
| `brand` | 是 | 品牌名，原样 |
| `model` | 是 | **完整型号**，原样（只去首尾空白，内部大小写/空格/连字符不折叠）；不做模糊匹配 |
| `metric` | 是 | `sales` 或 `stock` |
| `value` | 二选一 | 数量，**十进制字符串原样保存与显示，不经 float**。计数单位（piece/set/pack）必须是整数；可计量单位（kg/liter）允许小数但须普通十进制写法（拒绝科学计数）。**`0` 是真实零**。未知则留空并填 `value_unknown=1`（同时给或都不给均非法） |
| `value_unknown` | 二选一 | `1` 表示该数量未知 |
| `unit` | 是 | `piece` / `set` / `pack` / `kg` / `liter`（其它拒绝） |
| `market` | 是 | 2–3 位字母市场代码，统一大写 |
| `seller_role` | 是 | `retailer` / `supplier` / `manufacturer`。**按证据如何标示填写**；单一店铺有销量/现货就是 `retailer`，不因是单一账号就叫供应商 |
| `seller_id` | 是 | 该主体的明确标识，每条必填；不再有 `*` |
| `scope` | 是 | `single`（该主体自身数据）/ `channel`（渠道聚合） |
| `scope_note` | `scope=channel` 必填 | 写明聚合范围（哪个渠道/站点/子店铺/区域），不得默认为全平台 |
| `period_start` / `period_end` | `metric=sales` 必填 | 统计周期，`YYYY-MM-DD`；`stock` 不得携带 |
| `as_of` | `metric=stock` 必填 | 快照时刻，`YYYY-MM-DD` 或**带时区** ISO 时刻；`sales` 不得携带 |
| `variant` | 否 | 变体/规格。留空才是该型号本体；填了只作该变体证据，不并入本体 |
| `gtin` | 否 | GTIN-8/12/13/14 纯数字；可作精确查询键。查询纯数字时**同时**匹配 GTIN 与 `brand+model`（纯数字型号仍可按品牌+型号查），且给了 `brand` 就一定套用品牌过滤 |

**展示口径**

- 只按 `brand+model` 或 `gtin` **精确相等**命中；不模糊、不跨变体；可售状态、销售排名、报价不折算成件数。
- 数量原样显示：`1234567` 不会变成 `1.23457e+06`，`0.30000000000000004` 不会被 float 改写；列表与详情一致。
- 同一商品多条记录**并列**展示，**不相加**：每条写明来源、主体与角色、覆盖范围、市场、单位、周期/时点、是否未知、是否零。不显示「平台总量」。
- 角色与覆盖是两个独立字段，互不推论：`retailer + channel`（某零售商的渠道聚合报表）与 `supplier + single`（某供应商自报）并列时不混算。

**幂等与冲突**

- 幂等键 = 全部字段规范化后的内容指纹（不含 `source_label`、导入时刻）。**原样重试**返回同一记录，不新增。
- 「同一格」= `(source_ref, seller_role, seller_id, scope, scope_note, market, brand, model, variant, metric, 周期或时点)`。同格已存在但 `value`/`unit` 不同 → 整次 400，提示「与已有记录冲突」，不覆盖。**不同卖方、不同覆盖范围不算冲突**，各自成条。
- **数据性质**：由 `QuantityStore(replay_only=wb.replay_only)` 注入，**仅显式 `--replay` 的服务**为 `True`。
  - 普通服务（缺省）：运营与演示两视角可切换，查询页缺省运营；可导入经授权报表；两类分库分键，互不混算、互不幂等，跨性质读单条 404。
  - `--replay` 服务：读、写、详情一律只允许 `simulated`。GET 查询 / 导入页 / 详情对 `operational`、`real` 返回 400 并说明「回放模式」；其中**导入页的 400 不含任何可提交表单**，只给说明与「前往演示数据导入页」链接；POST 导入返回 400 且连解析都不做；数据层 `validate_batch` / `import_rows` 另有一道同样拒绝，不依赖路由。页面不提供运营入口。


### P2 验收结果（GLM，2026-12-02 · 含契约 review 与追加验收 · 待 Codex 复核）

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，基线 `35abb84`，分支 `main`，ZCode GLM-5.4、思考强度低，Python 3.14.7 与 3.11.15。只新增下列 3 个文件，**未修改** `web.py` / `webviews.py` / `workbench.py` / `webfollow*.py`（工作树里 `web.py` 的 23 行差异属主线 F1 的站点映射，非本任务）。未提交、未推送、未外发；本模块不发起任何网络请求。

**文件与指纹（SHA-256）**

| 文件 | 说明 | SHA-256 |
|---|---|---|
| `pigsy_scout/product_quantities.py` | 数据层 `QuantityStore` + 路由 `QuantityRouter` + 可嵌入片段 | `a31974a89a71ecc9711e47bd286b049baf6fbb8ec176a1bd781709e26a520748` |
| `tests/test_product_quantities.py` | 45 项独立测试 | `4d3e9b2ddbce187c07192d1778a5e39ab6ad008cba1e16ac605595a7a15f7282` |
| `PRODUCT-SOURCES.md`（本文 P2 节） | 对接契约 | 见文件 |

**验证证据**

| 检查 | 命令 | 结果 | 属性 |
|---|---|---|---|
| P2 测试 3.14 | `python3 -W error::ResourceWarning -m unittest tests.test_product_quantities` | `Ran 45 tests … OK`，exit 0 | 模拟（临时库，零外联） |
| P2 测试 3.11.15 | 同上，Python 3.11.15 | `Ran 45 tests … OK`，exit 0 | 模拟 |
| 主线文件未改 | `git diff --stat HEAD -- pigsy_scout/webviews.py pigsy_scout/workbench.py pigsy_scout/webfollow.py` | 空 | — |
| QA-5 正式入口：11 行非法逐行列出 | `python3 -m pigsy_scout web --replay --workbench-db <隔离库> --port 8791`，对 `/product-quantities/import` POST `data/qa-sources/csv-v2/04-invalid-rows.csv` | HTTP 400；原生 HTML `<li>` 11 条（行 2–12）、横幅「共 11 处问题，整批零写入」、textarea 回显逐字等于原文、`rows=14`；隔离库 `product_qty_records` 0 行 | 模拟（合成 QA 样本，只读） |
| QA-5 正式入口：回放访问 operational 导入页 | 同上服务 `GET /product-quantities/import?data_class=operational` | HTTP 400；页面无 `<form>`、无 `<textarea>`、无 hidden `data_class`；含「前往演示数据导入页」链接 | 模拟 |

**验收项对照**

| P2 要求 | 覆盖测试 | 结果 |
|---|---|---|
| 明确销售数量与统计周期、库存数量与快照时刻、单位、主体与来源 | `test_each_record_shows_source_unit_period_market`、`test_stock_as_of_accepts_date_or_tz_datetime` | 通过 |
| 未知与零分开 | `test_zero_and_unknown_are_distinct_and_labelled`（未知留空+`value_unknown=1`；`0` 标「真实零」） | 通过 |
| 重复导入幂等 | `test_retry_is_idempotent_and_does_not_double_count`（含改 `source_label` 仍幂等） | 通过 |
| 可售状态/排名/报价不可折算成件数 | `metric` 只收 `sales`/`stock`，`rank` 等被拒（`test_row_level_errors_are_explicit_with_line_number`） | 通过 |
| 不冒称覆盖平台全量；角色与覆盖分开 | `scope=channel` 必填 `scope_note`；`seller_id` 必填无 `*`；页面写明「不声称任何平台全量」（`test_roles_are_taken_from_evidence_not_inferred`、`test_records_listed_side_by_side_never_summed_with_role_and_scope`） | 通过 |
| 避免混入其他变体 | `test_variant_not_merged_into_base` | 通过 |
| 避免跨商户重复累计 | 同一商品多记录并列、页面不出现求和（`…side_by_side_never_summed`）；同报表同格不同值整次拒绝（`test_same_cell_twice_in_one_batch…`、`test_conflict_with_existing_is_rejected_without_overwrite`）；不同卖方/不同覆盖范围各成条不互斥（`test_same_cell_different_scope_or_seller_is_not_a_conflict`） | 通过 |
| 合法数据错误明确 | 行级错误均带行号与列名；**全部收集不在首错停下**：11 行非法列 11 条，可解析行的冲突与行级错误一并列出；整批零写入、原文回显（`Qa5FullErrorListing`、`Qa5OverRealHttp` 经真实 HTTP 服务器） | 通过 |
| 回放硬限制，伪造 POST 不可选运营（仅显式 `--replay`） | `ReplayHardLimit`（`replay_only=True`）：写 `test_operational_import_rejected_at_store_level`（数据层）、`test_forged_post_with_operational_is_rejected_before_parsing`（含 `real`，连解析都不做）；读 `test_read_side_rejects_non_simulated_param`（查询 / 导入页 / 详情 400，页面无运营入口） | 通过 |
| 普通服务可导入授权报表、按运营视角查询 | `NormalServiceOperational`（缺省 `replay_only=False`）：`test_operational_import_and_query_work_by_default`、`test_default_view_is_operational_and_switchable`、`test_post_defaults_to_operational_and_import_page_offers_both`、`test_same_content_in_both_classes_is_not_idempotent_across`、`test_record_detail_in_operational_view`。**只用合成样本在隔离临时库验证，未导入任何用户真实私有数据** | 通过 |
| 卖方角色与覆盖范围分开（契约 review） | 角色 `retailer/supplier/manufacturer` 按证据标示；`scope` `single/channel` 单独声明，`channel` 必填 `scope_note`；`seller_id` 必填无 `*`。覆盖范围纳入冲突键，同卖方 `single` 与 `channel` 不互斥（`test_roles_are_taken_from_evidence_not_inferred`、`test_same_cell_different_scope_or_seller_is_not_a_conflict`） | 通过 |
| 精确数值原样（追加验收） | `1234567` 列表与详情原样；数量存十进制字符串不经 float；计数单位必须整数、可计量单位无损小数、拒绝科学计数（`test_large_count_displayed_verbatim_in_list_and_detail`、`test_count_units_must_be_integers_measure_units_lossless_decimal`）；29 位整数/小数不被 `Decimal.normalize()` 的 28 位精度静默舍入（`test_29_digit_values_are_never_silently_rounded`） | 通过 |
| GTIN+品牌核对、纯数字型号可查（追加验收） | 纯数字查询同时匹配 GTIN 与 `brand+model`，给了品牌必套过滤（`test_gtin_query_applies_brand_filter`、`test_numeric_mpn_still_found_by_brand_and_model`） | 通过 |
| P1 同页联动 | `render_results_fragment(...)` 片段无 `<html>`/`<form>`，链接前缀可配（`test_results_fragment_is_embeddable_for_p1`） | 通过 |

**过程中发现并修正的缺陷（均在测试或探针暴露后修复）**
1. 随页面分发的样例 CSV 与表头**错列**（`unit` 读成 `120`）。改为由同一函数按列顺序生成样例，结构上不可能再错位。
2. 「同一格」冲突键原先**不含 `scope`/`scope_note`**：同一卖方的 `single` 与 `channel` 两条记录被误判冲突，且提示里两边数值相同、无法理解。已把覆盖范围纳入冲突键与冲突 SQL。
3. 型号等标识原先用「压缩内部空白」归一，`DX  2`（双空格）会被当作 `DX 2` 命中。改为只去首尾空白、内部原样比对（`_ident`），并补测试。
4. 数量原先以 `float` 入库并用 `:g` 显示：`1234567` 显示为 `1.23457e+06`，`12.5 piece` 可入库，`0.30000000000000004` 经 float 会变。改为 `Decimal` 规范化字符串存储（`value TEXT`），计数单位强制整数，拒绝科学计数。其后发现 `Decimal.normalize()` 按默认 28 位精度会把 29 位整数 `…789` 静默舍成 `…790`；改为直接 `format(dec, "f")` 再只去小数部分冗余零，不做任何算术。
5. GTIN 查询给了 `brand` 仍返回其他品牌记录；纯数字型号（无 GTIN）查不到。改为纯数字同时匹配 GTIN 与 `brand+model`，品牌过滤始终套用。
6. 读侧原先对 `data_class=operational` 静默当成「空结果」而非拒绝；随后一度把「一律只允许 simulated」做成无条件，误伤了普通服务。
   最终更正为：限制只在显式 `--replay`（`QuantityStore(replay_only=wb.replay_only)`）下生效，普通服务缺省可导入运营并按运营视角查询。
7. QA-5：`parse_csv` 首错即停，11 行非法只报 1 条。改为 `collect_csv` 收集全部行级错误，`validate_batch` 只读校验并返回全部冲突，`import_rows` 先校验后写入；POST 把两类错误合并一次回显。顺带修正角色错误文案（原提示「须为 seller / supplier」与现行角色集矛盾）、textarea 高度随内容、错误横幅给出总数。
8. QA-5：回放模式下 `GET import?data_class=operational` 的 400 页仍带一个 `data_class=simulated` 的可提交表单。改为不含表单的说明页，并明确链接到演示导入页。

**初见审查**　多疑的读者会提：(1) 「`retailer + channel` 与 `supplier + single` 并列，运营会不会误以为可相加？」——每条独立成行、各自标角色与范围，页面明确「并列、不相加」；不做任何汇总数字。(2) 「为什么 `seller_id` 不允许 `*`？」——`*` 会隐式声称「全平台」，而任何报表都有具体出处与覆盖面；覆盖面用 `scope_note` 写明，不靠符号暗示。(3) 「回放硬限制会不会误伤真实运营导入？」——普通服务允许粘贴并保留获授权报表的原始行。显式回放服务只接受演示数据。(4) 「3.11 只在 3.11.15 一个补丁版实测」——确信度中高。

**遗留与建议（未实现）**　未提交未推送。主线挂载 P1 同页联动与 `web.py` 路由接入由主线完成。建议：后续若接入运营导入，另开独立入口并要求逐条授权出处，不复用本粘贴页。

## P1 → P3 · 公共 Amazon 授权 GET 契约（`pigsy_scout.product_sources`，P1 实现并维护；P3 只调用，不改本模块）

模块：`from pigsy_scout import product_sources as ps`。

```python
ps.amazon_get(market: str, path: str, params: dict | None = None, *,
              config=None,          # SourceConfig；缺省按「环境变量 → 工作台库旁 product-sources.local.json」读取
              fetch=None,           # 注入 fetch(method, url, headers=, body=, timeout=) -> (status, headers, body_bytes)；测试用
              replay_only=False,    # True：零外联，只查 fixtures/product-synthetic/*.json 录制样本
              fixture_dir=None)     # 回放样本目录；缺省 fixtures/product-synthetic
    -> dict              # 响应 JSON（已解析）；HTTP 非 2xx 一律抛 AmazonError，不返回
```

- **`market`**：ISO 3166-1 alpha-2 国家码（`UK` 视同 `GB`）。必须是 `ps.MARKETS` 已收录的市场，否则抛 `ValueError`。函数内部完成：市场 → 区域主机（NA / EU / FE，见 `ps.MARKETS`、`ps.AMAZON_REGIONS`）→ LWA `refresh_token` 换 `x-amz-access-token`（进程内缓存至到期前 60 秒）→ `GET https://{区域主机}{path}?{params}`。**不替调用方补任何业务参数**（`MarketplaceId`、`ItemCondition` 等由调用方在 `params` 里给）。
- **`params`**：普通 dict，按原样编码为查询串；值先转 `str`。
- **凭据**：只从服务端配置读取（`PIGSY_AMAZON_LWA_CLIENT_ID` / `PIGSY_AMAZON_LWA_CLIENT_SECRET` / `PIGSY_AMAZON_LWA_REFRESH_TOKEN`，可选 `PIGSY_AMAZON_REGION` 覆盖区域推断）。页面、日志、异常文本一律不含密钥或令牌。
- **错误类**：`ps.AmazonError(Exception)`，属性 `status: int`（HTTP 状态；未发出请求时为 0）、`code: str`、`message: str`、`details: str`、`path: str`。`str(exc)` 可直接展示，不含密钥。

| `code` | 触发条件 | `status` |
|---|---|---|
| `not_configured` | LWA `client_id` / `client_secret` / `refresh_token` 任一缺失（`message` 列出缺哪几项） | 0 |
| （`ValueError`） | `market` 不在 `ps.MARKETS`：直接抛内置 `ValueError`，不发请求 | 0 |
| `replay_miss` | `replay_only=True` 且样本目录里没有匹配的请求；零外联 | 0 |
| `forbidden` | SP-API 403（缺令牌、过期、角色/权限不足）；`code/message/details` 取自 `errors[0]` | 403 |
| `rate_limited` | 429 | 429 |
| `not_found` | 404 | 404 |
| `bad_request` | 400 | 400 |
| `server_error` | 5xx | 原状态 |
| `invalid_response` | 2xx 但不是 JSON 对象，或 `errors` 非空 | 原状态 |
| `token_failed` | LWA 换令牌失败（400 `invalid_request` / `invalid_grant` 等）；`message` 含 `error` 与 `error_description`，不含令牌 | 原状态 |
| `network` | 连接失败、超时 | 0 |

- **限频**：SP-API 目录/报价类接口约 5 次/秒。`amazon_get` 自身在真实模式下对每个区域主机做最小 0.25 秒间隔的节流（`ps.amazon_get` 内 `time.sleep`，测试可经 `ps.THROTTLE_SECONDS` 置 0）；调用方连续调用不必再sleep。
- **回放样本格式**（P3 可在 `fixtures/product-synthetic/` 新增自己的 `*.json`，不与 P1 文件混写）：顶层为列表，每项
  `{"note": "合成", "request": {"method": "GET", "host": "sellingpartnerapi-na.amazon.com", "path": "/products/pricing/v0/items/B0SYNTH001/offers", "query": {"MarketplaceId": "ATVPDKIKX0DER", "ItemCondition": "New"}}, "status": 200, "body": {...}}`。
  匹配规则：`method`、`host`、`path` 全等，且 `request.query` 中列出的每个参数都与实际请求相等（未列出的参数不参与匹配）。样本目录须有 `README.md` 并标明为合成；P3 的样本只给 P3 的路径用。

- **P1 挂载 P3 的方式**（不改 P3 文件）：P1 在 `product_sources_ui` 的扩展函数里尝试 `from pigsy_scout import amazon_quantities`，注册 `GET /amazon-quantities`（经 `app.add_route`，签名 `(app, groups, query, form)`），调用 `amazon_quantities.handle(query, *, replay_only=bool)`，返回 `(status, title, html_fragment)`，由 P1 用 `app._extension_page(title, fragment)` 包壳后输出；P3 抛出的异常由 P1 的路由统一转成 500 页面并保留 `str(exc)`。`replay_only = bool(getattr(wb, "replay_only", False))`。P3 模块缺失时路由不注册、链接不显示，不影响 P1。
- **P3 的链接**：`/amazon-quantities?market=<市场>&asin=<ASIN>`（精确 ASIN 结果的每一条）以及来源页面板里的 Amazon 区块（无 ASIN 时只带 `market`，如果用户填了）。只在 `amazon_quantities` 可导入时渲染。

## QA · 独立验收记录（ZCode GLM-5.4 / 低；不改产品代码）

### QA-1 · F1 · 新建论坛 Scout 切换来源后默认关键词不随来源更新 · 已修复（11:3x 复验通过，见「最终独立验收」）

- **现象**　`/scouts/new?path_type=forum` 初始默认来源为 `electronics-synthetic-replay`，关键词预填 electronics 的六个词。在下拉里改选 `engineering-synthetic-replay` 后，关键词仍是 electronics 的那组，页面没有任何更新或提示。
- **影响**　按页面默认值直接保存的 engineering Scout，关键词与站点不匹配，运行 0 命中（已实测：`run-639675a8d3`、`run-fc287589c9` 均为 0 条）。运营如果不手动改词，会以为该站没有零件信号。把关键词改为 engineering 自己的六个词后，同一来源命中 2 条（7001、7003）。
- **复现**　隔离库 `--replay`：打开新增页 → 读取 `input[name=forum_keywords]` → 选择 `engineering-synthetic-replay` → 再读，值不变。`webviews.py` 只在渲染时按初始来源填一次 `forum_keywords`，来源下拉变化没有联动。
- **建议**　来源切换时把关键词重置为新来源的默认词（运营已手改则提示）；或在保存时校验关键词与来源的默认词集合无关联时给出提示。
- **证据**　`data/qa-sources/tmp-f1-replay/f1.json`（`scout_engineering` 的两次运行成员为空）、`f1-engineering-v2.json`（改词后 2 条）、`screenshots/qa-f1-run-engineering-v2.png`。
- **确信度**　高。

### QA 观察项（不要求修）

- 刚发起运行、跳转到的运行页在排队状态下数据性质标签显示「真实在线接入」，而库中 `data_class=replay`；刷新后显示「录制回放样本」。疑为运行未落 `data_class` 前的默认标签。确信度中。
- F1 真实取样时，`source_requests` 账本只记到 electronics 的 2 次 preview，engineering 的预览请求未出现在账本里（页面正常返回 15 帖）。请 worker 核对 engineering 来源的请求记录。确信度中。

### QA-2 · P1 · Shopify 官方演示 profile 试查记录 · 仅记录

- **性质**　「官方演示 profile 公开接口试查」，免费、无账户、未保存为项目配置、不代表生产联通。
- **做法**　对 `https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json` 发 1 次 GET：HTTP 200，`application/json`，3609 字节。
- **内容**　`ucp.version=2026-08-25`；服务 `dev.ucp.shopping`、`dev.ucp.common`，传输 `mcp`，附规范与 OpenRPC 模式链接；能力含 `dev.ucp.shopping.catalog.search` / `catalog.lookup` 与 `dev.shopify.catalog.global`；`payment_handlers` 为空。
- **结果**　该 profile 只是能力声明，**不含任何可请求的服务端地址**（无 MCP server URL、无店铺域名），因此 LM358 / US 的目录查询**未执行**；没有猜测或拼接端点。若要做真实查询，需要 Shopify 文档另外公布的公开 MCP 端点地址。
- **外部请求**　1 次（仅取 profile 本身）。未启用账户、未付费。
- **证据**　`data/qa-sources/probe-shopify-example/record.json`、`profile.json`、`profile.headers`。

## P3 · Amazon ASIN 授权销量与 FBA 库存 · 接线契约与证据

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，基线 `35abb84`，ZCode GLM-5.4，思考强度低，Python 3.14.7（另在 uv 缓存的 3.11.15 复跑）。文件：`pigsy_scout/amazon_quantities.py`、`tests/test_amazon_quantities.py`。未改 `web.py`（工作区里 `web.py` 的修改不是 P3 所做），未提交未推送。用户本轮选择「公开目录 + 回放」，没有私有授权实测。

**接线契约**（挂载方按上文「P1 挂载 P3 的方式」执行，P3 不改）

```python
from pigsy_scout import amazon_quantities as aq
status, title, html_fragment = aq.handle(query, replay_only=bool(getattr(wb, "replay_only", False)))
# query：urllib.parse.parse_qs(raw, keep_blank_values=True) 的形状（值都是列表）
# 路由：GET /amazon-quantities?asin=<10 位>&market=<US|UK|DE…>&start=<ISO8601>&end=<ISO8601>&sku=<卖家 SKU，可选>
# status：参数不合法 400；其余 200，阻断原因写在片段内。title 恒为 "Amazon ASIN 销量与 FBA 库存"
# 可选第 3 个关键字 amazon_get=<与 ps.amazon_get 同签名的替身>，仅测试注入；挂载方不要传
```

| 行为 | 说明 |
|---|---|
| 无参数 | 200，说明 + 表单（区间预填为截至昨日的 7 个完整 UTC 日）+ 可点击的回放示例 |
| 只有 ASIN（P1 的链接形态，不带 start/end） | 200，预填表单 + 提示「请确认统计区间」；**不发请求**。只给一半区间 → 400。**回放模式且该 (ASIN, 市场) 有样本时**：预填样本区间并给出「用回放区间查询」链接（自动带合成 SKU），点击即出数；实时模式仍只是提示 |
| `replay_only=True` | 只读模块内置合成样本 `aq.REPLAY_SAMPLES`，**不导入 P1、零外网**；样本外的 (ASIN, 市场) 显示「回放样本中没有」 |
| `replay_only=False` | 延迟导入 `pigsy_scout.product_sources.amazon_get(market, path, params)`；模块或函数缺失 → `not_configured`。P3 不含凭据读取与 HTTP 代码 |

**请求形状**（两个调用都经 P1 的区域主机；`market` 传 ISO 站点码，`UK` 由 P1 视同 `GB`）

| 用途 | path | params（固定，无其它键） |
|---|---|---|
| 销量 | `/sales/v1/orderMetrics` | `marketplaceIds=<单市场>`、`interval=<start>--<end>`（UTC，`…Z`，左闭右开）、`granularity=Total`、`asin=<单个>` |
| 库存（仅 `sku` 非空时才发） | `/fba/inventory/v1/summaries` | `marketplaceIds`、`granularityType=Marketplace`、`granularityId=<单市场>`、`sellerSku=<单个>`、`details=true` |

绝不发送不带 `asin` 的销量请求或不带 `sellerSku` 的库存请求；不用 `sellerSkus`、`nextToken`、`startDateTime`。销量请求不带 `sku`（模型注明 ASIN 与 SKU 互斥）。

**状态与口径**（销量、库存各自请求、各自记状态；一项被拒绝不影响另一项，如账号只授权了 FBA）

- 销量 `state`：`ok` / `zero`（`unitCount` 为 0，真实零）/ `missing`（有记录但缺 `unitCount` → 未知）/ `no_result`（`payload` 为空 → 无记录，不等于 0）/ `interval_mismatch`（仅回放：请求区间不是样本区间）/ `error`。
- 销量严格核对：返回的 `interval` 两端换算成 UTC 后必须**分别等于**请求区间的起止时刻（时区表示可以不同，如市场本地时区；同一物理时刻即接受）。差一天、或同长但平移一周，都会把别的周期的销量误归到所查周期，因此一律 `missing` → 未知，不给数值。`unitCount` 负数 → `error`；`Total` 却返回多条也不合并。
- 库存 `state`：`ok` / `zero` / `missing` / `no_result`（账号在该市场无此 SKU）/ `mismatch` / `sku_missing`（未给 SKU，未请求）/ `error`。
- 库存严格核对：返回的 `asin`、`sellerSku`、`payload.granularity.granularityId` 必须与请求一致；`fulfillableQuantity` 必须是非负整数；`lastUpdatedTime` 必须是合法的 ISO8601 绝对时刻，否则快照时刻不明 → `missing`，不给数值。
- 阻断（销量或库存各自可单独出现）：`not_configured`、`forbidden`、`rate_limited`、`error`，按 P1 `AmazonError.code` 归类并展示 `str(exc)`；无 `code` 的异常只显示类名。销量请求得到 `not_configured` 时不再发库存请求（无凭据必然同样失败），两项都标未配置。回放的样本外 (ASIN, 市场) 为顶层 `no_sample`。
- 回放区间：样本销量只对应 `aq.REPLAY_INTERVAL`（`2026-11-01T00:00:00Z--2026-11-08T00:00:00Z`）；请求别的周期不给销量数字，库存快照不受区间影响。
- 与 P1 回放打通：`B0SYNTH001`（US）是 `fixtures/product-synthetic/p1-amazon.json` 里的精确 ASIN，P3 为它内置合成样本（销量 64、SKU `SYNTH-SKU-001` 的 FBA 可售 21）。在 `--replay` 下从商品查询页点该 ASIN 进入本页，页内直接给出「用回放区间查询」链接（带合成 SKU `SYNTH-SKU-001`），点击即得销量 64 / FBA 可售 21。
- 页内示例：说明页列出 `aq.REPLAY_EXAMPLES` 的可点击链接（`aq.example_link(asin, market, sku)`，固定回放区间与合成 SKU），用户不必猜参数。
- 口径明示：销量是**单个授权账号自身**在该 ASIN 上、**所有履约网络**的件数（请求未带 `fulfillmentNetwork`），不是平台总量；库存只指该账号 **FBA 可售**。

**已核实的一手资料（2026-12-02）**　raw.githubusercontent.com 与 jsDelivr 在本机连接被重置，经 GitHub Contents API 取到同仓 `main` 的文件，存于本机 `data/web-ui/p3-probes/`：`sales.json` sha256 `dd590a0c…593a5f`，`fbaInventory.json` sha256 `7c14bcdb…dcc5ab`。

- `getOrderMetrics`（`/sales/v1/orderMetrics`）：`marketplaceIds`、`interval`、`granularity` 必填；`asin`、`sku` 为可选过滤且**同时指定会报错**；`granularity=Total` 要求区间不超过 2 年；`interval` 须为 ISO8601 绝对时刻（Z 或偏移），左闭右开。响应 `payload[]`：`interval`、`unitCount`（integer）、`orderCount` 等。
- `getInventorySummaries`（`/fba/inventory/v1/summaries`）：`granularityType`、`granularityId`、`marketplaceIds` 必填；`sellerSku`（单个）或 `sellerSkus`（≤50）；`details=true` 才带 `inventoryDetails`。响应 `payload.granularity{granularityType,granularityId}` 与 `payload.inventorySummaries[]`：`asin`、`sellerSku`、`condition`、`lastUpdatedTime`、`inventoryDetails.fulfillableQuantity`（integer）等。**单条 summary 不含 marketplaceId**，市场只能核对 `granularity.granularityId`。
- 模型没有给出 `market` 码 → 区域主机的映射，该映射与主机选择属于 P1（`ps.MARKETS`、`ps.AMAZON_REGIONS`），P3 未重复实现。

**证据（2026-12-02，本机，无 SP-API 凭据；以下均为 10:35 CST 的修订）**

| 检查 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `python3 -m unittest tests.test_amazon_quantities`（3.14.7） | Ran 48，**OK** |
| 单元测试 | uv 缓存 `python3.11 -m unittest tests.test_amazon_quantities`（3.11.15） | Ran 48，**OK** |
| 回归 | 两版 `python -m unittest tests.test_product_quantities` | OK（P2 未受影响） |
| 回放零外联（真实传输层） | 不注入替身，把 `urllib.request.urlopen`、`socket.create_connection`、`socket.socket.connect` 都替换为抛错；3.14 与 3.11 | 样本区间：128 / 35；换周期（10-01 至 10-08）：销量「未取得 · 回放样本只覆盖区间 …」，库存 35。两种情况**外联尝试 0 次** |
| 实时无配置（真实 P1 函数） | 同上，`replay_only=False`，带 `sku`；3.14 与 3.11。复核中途 `product_sources.py` 曾被 P1 改写（10:35 暂无 `amazon_get`，当时显示「amazon_get 不可用」）；10:36 恢复后重跑 | 经真实 `ps.amazon_get`：销量、库存两行各自显示「未配置 Amazon 授权 · Amazon SP-API 未配置：缺 client_id、client_secret、refresh_token」，无数值，**外联尝试 0 次** |

补充：不注入替身、`urlopen` 与 socket 连接打成抛错，3.14 与 3.11 下说明页含示例链接；按 P1 链接形态 `?market=US&asin=B0SYNTH001` 进入后取到「用回放区间查询」链接并打开 `example_link("B0SYNTH001","US","SYNTH-SKU-001")` → 销量 64、FBA 可售 21，**外联尝试 0 次**。

用例覆盖（48 项）：参数边界；回放零外网（socket 禁用、不导入 P1、`urlopen` 抛错）；请求形状；销量区间核对（本地时区等价表示接受；同长平移一周、错一天、差 1 秒、倒序、缺失、无时区、非 ISO 一律未知）与负数拒绝；P1 精确 ASIN `B0SYNTH001` 回放打通与页内示例链接；库存非负与快照时刻；销量 403 时库存照常、库存 403 时销量照常、库存 429；无配置各项；P1 异常归类；HTML 转义。

**初见审查**　(1)「回放会不会落到网络分支？」——回放分支在读样本后直接 `return`；用例把 `urlopen` 打成抛错仍得到样本，去掉该 `return` 即失败。(2)「换一个周期是不是还能看到样本的 128？」——不能，请求区间与 `REPLAY_INTERVAL` 不同即 `interval_mismatch`。(3)「测试数字可信吗？」——上一修订曾报告 37 项通过，其中 6 项 `Blocking` 用例因辅助方法命名 `run` 覆盖了 `TestCase.run` 而**从未执行**；已改名并用「去掉修复会变红」复核（删除 `_request` 的补全键 → 4 errors）。(4)「返回区间和请求区间时区不同怎么办？」——将起止时刻分别换算成 UTC，并逐一核对。(5)「区域主机是否被验证？」——没有，P3 只断言传给 P1 的 `market`。(6)「同是 7 天的另一周会不会被当成所查周？」——不会：两端换算成 UTC 后分别相等才给数值，平移一周的用例为未知。

**遗留与建议（未实现）**

- **授权生产受阻**：本机无 `PIGSY_AMAZON_LWA_*` 凭据，未对真实 SP-API 发出任何带令牌的请求；实时取数只有替身与合成样本证据。
- **P1 联调**：异常仍按 `AmazonError.code` 归类（契约文档写有 `message: str` 属性，此前代码未提供，P3 用 `str(exc)`，请 P1 确认统一）。403 / 429 的真实分支只有替身证据，需带权限的账号实测。
- 起止时刻严格相等：若真实接口把 `Total` 区间取整到市场本地日界（起止差数小时），会被判为未知而不是数字。无凭据，未实测；联调时核对返回的 `interval`。
- `fulfillmentNetwork=AFN` 是否加到销量请求以只看 FBA 销量，需产品决定；当前为账号全网络口径。
- 区域映射里 BR 属 NA 一事未在本轮一手资料中核实（确信度中），只影响 P1 选主机。
- 建议联调时在 `--replay` 下从商品查询页点 ASIN 链接进入本页；本轮未做浏览器层验证。

**文件指纹（sha256，2026-12-02 10:39 CST）**　`pigsy_scout/amazon_quantities.py` `49b3abf5273b5d84c5b680b087d848fc78e76751ad052080453de252085014fc`；`tests/test_amazon_quantities.py` `ccbe011ed2513a07c9719c6ec4b917d4c4f3fe074e3a867f0b37b20d0c7fcea2`。

### QA-3 · P1 · 真实公开目录查询第 1 次 · 服务拒绝（请求形态问题）· 仅记录（由 QA 收据恢复）

- **性质**　「官方演示 profile 公开接口试查」：免费、无账户、未保存为项目配置、不代表生产联通。
- **请求**　`POST https://catalog.shopify.com/api/ucp/mcp`，JSON-RPC 2.0 `tools/call`，`params.name=search_catalog`，`arguments.catalog.query=LM358`、`context.address_country=US`、`pagination.limit=3`；`arguments.meta.ucp-agent.profile` 传入的是官方示例 JSON **对象**。
- **响应**　HTTP **422**，`application/json`，181 字节，0.77 s，request-id `5ef1b25b-73f3-4f5c-a3d7-27e904eee4d8-1796178613`。JSON-RPC `error.code=-32001`、`message="UCP discovery failed"`、`data.code="invalid_profile_url"`、`"Unable to fetch agent profile: Invalid uri format"`。
- **判断**　服务端把 `profile` 当作可抓取的 URL；嵌入对象被判为无效 URI。属 QA 请求构造问题，不是服务故障。
- **证据**　`data/qa-sources/probe-shopify-example/`：`request.json`、`response.body`、`live-query.json`。

### QA-4 · P1 · 真实公开目录查询第 2 次（纠正后）· 成功 · 仅记录（由 QA 收据恢复）

- **性质**　「官方演示 profile 公开接口试查」：只读、免费、无账户、未保存为项目配置、不代表生产联通。主审授权覆盖本次纠正后的请求。
- **请求**　`POST https://catalog.shopify.com/api/ucp/mcp`，`tools/call` → `search_catalog`，`arguments.meta.ucp-agent.profile` = 示例文件 URL 字符串，`catalog.query=LM358`，`context.address_country=US`，`pagination.limit=3`。
- **响应**　HTTP 200，`application/json`，54887 字节，0.74 s，request-id `44cd2dc1-bbfb-457a-a3b0-ea0ac0d38e0a-1796178741`。无 JSON-RPC 错误，`messages` 为空。
- **内容**　返回 **10 个商品**（请求 limit=3，未被遵守），`pagination.total_count=849`、`has_next_page=true`。
  - 标题恰为 `LM358` 的只有 1 个变体（Nexus Electronics LLC，`https://nexelec.com/products/nsc-lm358`）；其余为 `LM358N`、`LM358ADR`、`LM358P LM358N LM358 …`、`LM358 (Op-Amp)`、模块与多件装等相似候选。
  - 每个变体带卖方（`seller.name` / `url` / `domain`）与商品公开页面（`url`，含跟踪参数）、`price{amount,currency}`、`availability{available:true}`；返回的 10 个变体全部 `available=true`，**没有数量**。
  - **没有结构化的品牌 / 制造商 / MPN / GTIN / 型号字段**：型号证据只在标题文本里。
  - 请求带 `address_country=US`，但返回含埃及卖家（EGP）与日本卖家，市场参数不等于美国站商品。
- **对 P1 的含义（供 Codex 复核）**　① 不能把「limit」当作结果上限；② 「精确命中」没有结构化型号可依，只能按标题或 `seller_product_id` 判定，近似型号必须归为相似候选；③ 市场是上下文而非硬过滤，结果要逐条标卖方所在地/币种；④ `available` 是可售标记，不得折算成件数。
- **证据**　`data/qa-sources/probe-shopify-example/`：`request-2.json`、`response-2.body`、`response-2.structured.json`、`live-query-2.json`。两次合计外部请求 2 次。

### QA-5 · P2 · 非法行导入只报第一条错误 · 已修复（复验通过，见「最终独立验收」）

- **契约**　本文件 P2 POST 一节：「任一行非法 → 400 原页回显**全部**行级错误与原文，一行都不写入」。
- **实测**　提交含 11 行非法数据的样本（`data/qa-sources/csv-v2/04-invalid-rows.csv`：单位非法、数值与未知同给、都不给、销量缺周期、库存带周期、渠道缺范围说明、卖方为空、科学计数、计数单位小数、旧角色、库存时区不全），页面只显示 **1 条**：「第 2 行：unit 须为 piece / set / pack / kg / liter，实际为 'dozen'」，没有其余 10 行的错误，也没有回显原文行。
- **对照**　「一行都不写入」成立（导入前后精确命中均 7 条）。回放服务与普通服务结果相同。
- **建议**　收集并一次列出全部行的错误（上限可设），并把出错行原文并列显示。
- **证据**　`data/qa-sources/tmp-p2p3-replay/smoke.json` 与 `tmp-p2p3-normal/smoke.json` 的 `import_invalid.text`；截图 `screenshots/qa-p2-query-replay.png`。
- **文件指纹（当时）**　`product_quantities.py` `7cd296054b8ba160`。
- **确信度**　高。

### QA · P2 / P3 独立 smoke 结果（2026-12-02，隔离库，浏览器真实表单；由 QA 收据恢复）

**P2 通过**（回放服务 + 普通服务各一遍）：并列展示；销量带周期、库存带时点；真实零与未知分开；「并列展示，不求和」且无合计或平台总量；角色与覆盖范围并列；变体行标注；GTIN 精确命中；`1234567` 与 `0.30000000000000004` 原样显示；原样重导幂等（7→7）；同格不同值 400；近似型号不命中；普通服务两视角隔离；`--replay` 服务对 `operational` 的查询与导入页均拒绝。

**P3 通过**（回放服务）：`B0DEMO0001` + `DEMO-SKU-1` → unitCount 128 与 fulfillableQuantity 35；不带 SKU → 「未提供卖家 SKU，未请求库存」；`B0DEMO9999` → 无该组合样本，不展示数量；非法 ASIN 有提示。普通服务无凭据 → 「未配置 Amazon 授权 · 缺 client_id、client_secret、refresh_token」，页面不出现凭据值。

**观察项**　`--replay` 拒绝 operational 导入页时拒绝页仍带可提交表单（隐藏 simulated）；非法 ASIN 返回 200 表单加提示。

## P1 · 商品目录查询 · 交付记录（GLM-5.4，思考强度低；2026-12-02）

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，基线 `35abb84`，未提交未推送。验证解释器：`/opt/homebrew/bin/python3.14`（3.14.7）、`~/.local/share/uv/python/cpython-3.11-macos-aarch64-none/bin/python3.11`（3.11.15）。

**实际入口**

| 入口 | 说明 |
|---|---|
| 来源页 `GET /sources` | 面板「按型号查询商品目录」+ 配置状态 + 候选平台卡片的「商品查询」行（标明已接入只读查询、作为 Scout 连接器仍未适配） |
| `GET /product-sources?platform=…&market=…&brand=…&model=…&gtin=…&asin=…` | 查询页；参数不合法 400；同页并列 P2 数量证据（复用 `QuantityRouter.render_results_fragment`）并给 `/product-quantities`、`/product-quantities/import` 直达链接 |
| `GET/POST /product-quantities[/import, /records/<id>]` | 转交 P2 `QuantityRouter.dispatch`；`QuantityStore(wb.db_path, replay_only=wb.replay_only)`。POST 经主线 `_write_origin_ok` 之后才到此处（跨站 403 已测） |
| `GET /amazon-quantities` | 转交 P3 `amazon_quantities.handle(query, replay_only=…, amazon_get=…)`；普通模式注入绑定同一份 `SourceConfig` 的 `ps.amazon_get`，回放传 `None` 由 P3 用自带样本 |
| 挂载方式 | `webviews` 顶部可选导入 `product_sources_ui`，导入时经 `web.register_web_extension(_mount)` 注册；**未改 `web.py`** |

**凭据**　环境变量优先，其次工作台库旁 `product-sources.local.json`（`SourceConfig.load(db_path=…, project_dir=…)`）。页面只显示「已配置 / 未配置（缺哪几项）」。回放模式不调用 `SourceConfig.load`，显示「回放无需授权」（测试里把 `load` 换成会抛错的桩验证）。

### 按官方模型修正的内容（review 必修项）

一手资料：`amzn/selling-partner-api-models` `main/models/catalog-items-api-model/catalogItems_2022-04-01.json`（sha256 `1a029b01…00c2`）与 `…/product-pricing-api-model/productPricingV0.json`（sha256 `86d65f69…ded6`）。GitHub 直连与 jsDelivr 在本机被重置，经 `ghproxy.net` 镜像取到同一文件（HTTP 200）；Shopify 用本机保存的官方文档快照与真实响应。

| 项 | 修正 |
|---|---|
| Shopify 请求体 | JSON-RPC 2.0 `tools/call`：`params.name="search_catalog"`，`params.arguments` 才含 `meta.ucp-agent.profile` 与 `catalog{query, context.address_country, filters.condition, pagination.limit}` |
| Shopify 响应 | `result.structuredContent.products[]`；**缺 `products` 键报「缺字段」而不是无结果**；逐变体展开 `seller.name/domain`（去掉真实响应里的尾随空格）、`availability.available`、`url`、`source`；不折算件数、不给价格；`pagination.total_count/has_next_page` 随本次响应由 `shopify_catalog(payload)` 返回（不用函数属性等共享状态，并发查询不串号），提示结果未取全 |
| Amazon 目录 | `summaries[]` 与 `identifiers[]` 都按 `marketplaceId` 分组，只用所查市场那一组；`identifiers[].identifiers[]` 为 `{identifierType, identifier}`；响应键 `numberOfResults` / `items`，缺 `items` 报缺字段 |
| Amazon 报价 | `payload.Offers[]`；`ListingPrice.Amount` 是主货币单位，原样展示；`OfferDetail` 必含的 5 个字段与 `SellerId` 缺失时逐项标「缺字段」；`Summary.TotalOfferCount` 大于返回条数时提示只显示返回的条数（接口最多 20 条） |
| 精确 / 候选 | 精确命中要求：查询给出的每个标识都与该市场目录一致，且声明品牌时目录有品牌字段并一致。任一标识矛盾（如 ASIN 相同但 `modelNumber` 不同）、品牌不一致、声明品牌却无品牌字段、仅标题含型号 → 只算相似候选，不给价格。Shopify 无结构化品牌 / 型号 / GTIN 字段，结果一律候选 |
| 状态标签 | 错误分支的 `state_label` 读到旧状态 → 改为先算 `state` 再取标签；上游 `errors[0].code`（如 `Unauthorized`、`QuotaExceeded`）保留在 `AmazonError.upstream_code`、`detail` 与文本里 |
| 重定向 | `urllib_fetch` 用不跟随重定向的 opener；3xx → `AmazonError(code="redirect_refused")`，只在文本里给出目标主机。测试：本机 302 → 另一本机服务携带令牌，断言目标服务未被请求 |
| 令牌与密钥 | 上游返回的 message / details / LWA 错误描述在抛出前清除 LWA 参数与**本次使用的 access token 本身** |
| 回放隔离 | `amazon_get(replay_only=True)` 不读环境变量 / 配置文件、不调用 `_lwa_token`、不读写 `_token_cache`，请求头用占位 `REPLAY_TOKEN`。测试：先让 live 令牌进缓存，再把环境变量填满真实形态的值后回放，断言缓存仍为空、请求头只有占位令牌、未发生 LWA 请求 |
| 区域 | `MARKETS` 逐项取自官方 Store Identifiers 快照（含「North America and Brazil」分区，BR → na）；可用 `PIGSY_AMAZON_REGION` 覆盖 |

### 验证证据

- `python -m unittest tests.test_product_sources`：**25 通过 / 0 失败 / 0 跳过**（3.14.7 与 3.11.15 各一次）。覆盖：精确命中多卖家与原值价格、近似型号 / 品牌不一致 / 无品牌字段 / 标识矛盾只归候选、GTIN 原生形状、报价 403 / 缺字段 / 429 / 缺 `items` / 空结果、Shopify 请求体形状 / 422 / 缺 `products`、回放缺样本不外联、未配置零请求、LWA 缓存与失败脱敏、区域主机、不跟随重定向、回放与 live 的令牌 / 缓存隔离、配置文件与环境变量、真实入口路由（面板、400、P2 同源 403 与回放拒绝 operational、记录详情、P3 页面）、回放页不读凭据、P3 同配置注入。
- **真实数据源**（只读联测，不联网）：`data/qa-sources/probe-shopify-example/response-2.body`（官方示例 profile 对 `LM358` / `US` 的真实成功响应，sha256 `d7711279…0239`）走 `shopify_products` + `classify_shopify_product` + `render_result`：10 个商品全部为候选（含标题恰为 `LM358` 的两条），每个变体给出商家、可售性与链接，页面不含价格金额；`pagination.total_count=849` 触发「结果未取全」提示。该文件在 `data/` 下，缺失时此用例 skip。
- **录制样本**：`fixtures/product-synthetic/`，全部合成（`simulated`），字段按官方模型的原生形状手写。
- **模拟结果**：无。
- **受阻 / 未做**：带真实 LWA 凭据的 Amazon 实时调用**没有验证过**（本机无账号）；`payload.status` 的取值集合未在模型里找到枚举，页面原样显示，仅当不等于 `Success` 时附加提示。
- 全量测试：见下方「最终冻结」。

### QA-6 · F1 · 修复 QA-1 后从页面新建论坛 Scout 直接崩溃 · 已修复（复验通过，见「最终独立验收」）

- **现象**　`/scouts/new?path_type=forum` 填名称后点「创建草稿」，`POST /scouts` 抛异常，浏览器得到空响应页（`chrome-error://chromewebdata/`），Scout 未创建。
- **trace**　`pigsy_scout/web.py:1024 _apply_forum_default_keywords`：`rendered = (form.get("forum_keywords_rendered_default") or "").strip()` → `AttributeError: 'list' object has no attribute 'strip'`。`form` 是 `parse_qs` 的结果，值是列表。
- **影响**　QA-1 的修复（切换来源后关键词随来源更新）在页面上已生效，但保存即 500，论坛 Scout 无法从正常入口新建。回放服务下连续 3 次复现。
- **建议**　取值时用与其它字段相同的取首值方式（如 `_first(form, "forum_keywords_rendered_default")`）。
- **证据**　`data/qa-sources/tmp-p1-replay/server.log` 与 `tmp-p1-replay/smoke.json`（`error`、`f1_keywords`：切换后关键词已变为 engineering 的六个词）。
- **文件指纹**　`web.py` `a1c155b6a6af2779`。
- **确信度**　高。

### QA · P1 独立 smoke 结果（2026-12-02，回放服务，隔离库，连接审计零外联）

**通过**
- 数据源页有「打开商品目录查询」入口；页面明示「回放模式：只读合成样本，零外联」。
- 精确查询（`Acme Synth` + `SYN-X1`，US，双平台）：Amazon 目录 `modelNumber` 与品牌一致 → 精确命中 1 条，附 3 个 `SellerId` 的报价（价格、配送、字段完整性），并注明「该接口不返回卖家名称，也不标明是否 Amazon 自营」；相似候选单列并逐条给理由（型号不一致、品牌不一致、无品牌字段），**不提供价格**。Shopify 明示「只做文本搜索，响应无结构化品牌/型号/GTIN 字段：以下一律为相似候选」，逐变体列商家、可售标记与商品页链接，可售性不折算成件数。
- ASIN `B0SYNTH001` 精确命中且页面有带 ASIN 的 P3 链接（`/amazon-quantities?market=US&asin=B0SYNTH001`）；GTIN `0123456789012` 精确命中；`B0SYNTH009` 的报价缺字段被逐项标出。
- 四种失败可区分：Shopify 422 `invalid_profile_url` → 「无权限 / 被阻断」；Amazon 429 → 「限频」；响应缺 `items[]` → 「出错，不能当作无结果」；`SYN-NOPE` → 「确无结果」。报价接口 403 时目录命中仍可见，报价区标「无权限 / 被阻断」。非法 ASIN → 400「ASIN 需为 10 位大写字母或数字」。
- 回放样本未覆盖的请求标「出错 · replay_miss · 回放模式零外联，未发往真实接口」，不偷偷外联。
- 普通服务（无凭据）：Amazon、Shopify 均标「未配置」；审计钩子记录 `socket.connect` 0 次；日志与页面无任何凭据值；本机环境变量无 Amazon / Shopify 相关项。

**与 QA-4 真实响应的对照**　回放样本把 Shopify 结果一律标为相似候选、不提供价格，与我在真实公开目录看到的一致（真实响应无结构化品牌/型号，只有标题）。真实响应里 `pagination.limit=3` 返回 10 条；回放样本是否覆盖这种「limit 不被遵守」的情况未核对（确信度中）。

**观察项**
- 回放样本缺 `B0SYNTH005`（按 ASIN 查）与 `Other Brand` 品牌冲突两条请求，只能看到 replay_miss；品牌冲突的判定在 `SYN-X1` 结果里已可见（`Other Co` → 品牌不一致）。
- 本轮文件指纹：d392bc32730f1bf8 pigsy_scout/web.py;e4aff05f7a35f65d pigsy_scout/product_sources.py;07ebb1295f8479e5 pigsy_scout/product_sources_ui.py;49b3abf5273b5d84 pigsy_scout/amazon_quantities.py;a31974a89a71ecc9 pigsy_scout/product_quantities.py;d679df3f8637965b pigsy_scout/webviews.py;

### QA · F1 QA-1 重跑

- 切换来源后关键词已随来源更新（electronics → engineering 后变为 `supplier, prototype, custom, manufacturer, tolerance, certified`）。
- 但随后保存崩溃，见 QA-6；「无手改保存运行即有命中」本轮**未验到**，等 QA-6 修复后重跑。

### QA 回放冒烟未命中项的真实结论

复现方式：在进程内用相同的查询参数走 `ps.query(..., replay_only=True)`。`data/qa-sources/tmp-p1-replay/smoke.stdout` 里的 6 个 FAIL 都**不是**「不该精确却算精确」：

| QA 步骤 | QA 输入 | 实际状态 | 结论 |
|---|---|---|---|
| P1-2 近似型号只得候选 | `model=SYN-X10` | 以 SYN-X10 为查询时 `B0SYNTH002` 的 `modelNumber` 正是 SYN-X10 → 精确命中正确 | 断言问题。近似型号的回归是「查 SYN-X1 → SYN-X10 只归候选」，单测与 R1 覆盖 |
| P1-3 品牌不匹配 | `brand=Other Brand&model=SYN-X1` | 样本里没有这个关键词 → `replay_miss` 出错；页面里的「精确命中」来自数量证据空状态文字「没有精确命中的数量证据」 | 误判来自空状态文字。已补两条样本（查询词换成别的品牌 → 返回品牌不一致 / 标题未出现所查品牌的候选，全部不算命中），并把空状态改为「没有与该型号精确匹配的数量证据」 |
| ASIN 精确命中并可进 P3 | `asin=B0SYNTH001` | 精确命中正确；依据文案是「ASIN 一致 → 精确命中」，与断言的「ASIN 精确命中」不一致 | 文案问题，已统一为「ASIN 精确命中＋目录品牌一致」 |
| ASIN 与型号矛盾 | 只给了 `asin=B0SYNTH009`，没给型号 | 没有型号就没有矛盾，精确命中正确 | 脚本漏传 `model`；带 `model=SYN-X1` 时只归候选（单测覆盖） |
| GTIN 精确命中 | `gtin=0123456789012` | 精确命中正确，依据文案不一致 | 同上，已改为「GTIN 精确命中＋目录品牌一致」 |
| 报价 403 | 用 `asin=B0SYNTH005` 查，样本只录了 GTIN 搜索 | `replay_miss` 出错 | 输入与样本键不一致。已补 ASIN 搜索样本，现在目录命中、报价标「无权限 / 被阻断」（单测覆盖） |

同一份输出末尾的 `page.waitForURL timed out … chrome-error://chromewebdata/` 与 `server.log` 里的 `AttributeError: 'list' object has no attribute 'strip'`（`web.py _apply_forum_default_keywords`）属于 F1 的 Scout 创建路径，不在 P1 范围，未改动。

## F1 · Electronics 与 Engineering 论坛来源 · 交付记录

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，基线 `35abb84`，ZCode GLM-5.4，思考强度低；Python 3.14.7，另在 3.11.15 复跑。未提交未推送。改动：`pigsy_scout/forum_workbench.py`（新增来源声明）、`pigsy_scout/web.py`（回放映射与默认关键词修正，局部）、`pigsy_scout/webviews.py`（下拉选项与关键词输入各一处增量）、`pigsy_scout/webstatic/app.js`（切换来源时更新默认词，增量）、`tests/test_forum_workbench.py`、新样本目录 `fixtures/forum-synthetic-electronics/`、`fixtures/forum-synthetic-engineering/`。`forum.py` 未改。没有挂载改动：页面按来源 ID 含 `stackexchange` 识别论坛来源，新来源由启动时的 `ensure_sources(wb)` 幂等补齐，自动出现在数据源页。

**新增来源（`forum_sources()`，启动时幂等登记）**

| source_id | 站点参数 | 类型 | 默认关键词 | 翻页 |
|---|---|---|---|---|
| `electronics-stackexchange-api` | `electronics` | live（公开 GET） | obsolete, discontinued, substitute, shortage, counterfeit, refurbished | 1 页 × 50 |
| `engineering-stackexchange-api` | `engineering` | live（公开 GET） | supplier, prototype, custom, manufacturer, tolerance, certified | 1 页 × 50 |
| `electronics-synthetic-replay` | `electronics` | 合成回放（4 条虚构帖，3 条命中） | 同上 | 3 页 × 2 |
| `engineering-synthetic-replay` | `engineering` | 合成回放（3 条虚构帖，2 条命中） | 同上 | 3 页 × 2 |

两份合成样本的帖子 ID 刻意与桌游样本相同（7001–7004），用来验证「不同站点同号帖分别保留」。回放来源与同名真实来源共用站点参数，但缓存、帖子身份、额度按「站点 + 输入」分库，互不可见。

**隔离与去重（代码级）**　原帖身份主键 `(site, post_id)`，证据 `ocid = "<site>:<post_id>"`；共享库路径 `forum-shared/<site>-<输入>.sqlite`；两站的 live 请求共用按 IP 计的额度库 `api-live.sqlite`（官方口径）。

**回放模式映射（`web.py`，QA-1 与复核要求）**
- `_first_recorded_source_of_connector(connector, site=None)`：给了站点只返回**同站**录制来源；没有同站样本时仅 `boardgames` 显式映射到历史的 `forum-synthetic-replay`（常量 `LEGACY_FORUM_REPLAY`，不靠排序）；其余站点返回 `None`，页面提示「没有同站录制样本，未改选为其他论坛」，照原样保存，运行在联网前阻断。不给站点（采购、博主等）保持「同连接器第一个录制来源」。
- 新建页默认来源（`_first_recorded_source("forum")`）在 `--replay` 下仍为 `forum-synthetic-replay`。此前同一秒登记、按名称排序时 Electronics 样本排在前面，会把默认悄悄换掉；已修。
- **切换来源的默认关键词**：页面把预填值等于某个可选来源默认词时记为「默认值」（隐藏域 `forum_keywords_rendered_default`，输入框带 `data-default-keywords`，下拉选项带 `data-forum-keywords`）。保存时 `_apply_forum_default_keywords`：提交的关键词与隐藏域逐字相同即视为未手改，换成**最终所选来源**的默认词；手改过的不动；表单值按 `parse_qs` 列表用 `_first` 读取。页面脚本在切换来源时同样只替换未手改的关键词，没有脚本也能得到正确结果。

**真实小窗取样（授权的公开 GET，各 1 个请求）**

| 站点 | 窗口 | 取到 | 命中 | 上游请求 | 额度 | 性质 |
|---|---|---|---|---|---|---|
| electronics | 2026-11-02..2026-12-02T02:32:11Z（30 天） | 50 | **0** | 1 | 291/300 | 真实 |
| engineering | 2026-11-02..2026-12-02T02:32:13Z（30 天） | 15 | **0** | 1 | 290/300 | 真实 |

两站的真实运行均 **0 命中**；样本里出现的 3 条 / 2 条命中全部来自**合成回放**，与真实分开记载。没有用真实运行模拟任何反馈。限流账本 `source_requests` 中两站预览各记 1 次（`data/forum-pilot/f1/live.sqlite`）。收据：`data/forum-pilot/f1/live-receipts.jsonl`。

**真实 Web POST 验证（`--replay` 隔离库，不执行页面脚本 = 禁 JS）**　`python3 data/forum-pilot/f1_web_post.py`，exit 0，记录 `data/forum-pilot/f1/web-post-steps.jsonl`：

| 用例 | 提交 | 结果 |
|---|---|---|
| 新建页 | GET `/scouts/new?path_type=forum` | 默认来源 `forum-synthetic-replay`，预填与隐藏域均为「custom, manufacturer」 |
| A · QA-1 | 预填 Electronics 默认词，改选 `engineering-synthetic-replay`，关键词未动 | 保存为 Engineering 的 6 个默认词；运行成功，`engineering:7001`、`engineering:7003` 两条（原先 0 条） |
| B · 手改 | `engineering-synthetic-replay` + 关键词「slew rate」 | 原样保留，运行成功，0 命中 |
| C | 真实 `electronics-stackexchange-api` | 改选同站样本，关键词换成该站默认词；运行成功，`electronics:7001/7003/7004` |
| C2 | 真实 `engineering-stackexchange-api` | 改选同站样本；`engineering:7001/7003` |
| C3 | 真实 `boardgames-stackexchange-api` | 映射到 `forum-synthetic-replay`（site=synthetic），4 名成员 |
| D | 自定义站点 `arduino`（无同站样本） | 未改选，保存成功，运行在联网前阻断 |
| 全程 | — | `forum-shared/` 下没有任何 `*-live*` 库，零外联 |

**测试**（均 `-W error::ResourceWarning`，无跳过）

| 检查 | 3.14.7 | 3.11.15 |
|---|---|---|
| `unittest tests.test_forum tests.test_forum_workbench` | `Ran 104 tests … OK`，exit 0 | `Ran 104 tests … OK`，exit 0 |
| `tests.test_web` / `test_webviews` / `test_web_integration` / `test_workbench`（只读核对，3.14） | 41 / 18 / 29 / 44 项均 OK | 未跑 |

新增用例：两站回放来源的预览与运行、证据 `ocid` 前缀；同号帖跨站分别保留（标题、版本哈希、池文件、身份库各自独立）；同名 live 与回放互不共用；真实来源只登记不请求；回放映射的显式规则（含自定义站点返回 `None`、无站点连接器不变、默认仍是通用样本）；切换来源只替换未手改的默认关键词（含 `parse_qs` 形状）；表单携带默认词属性与隐藏域。

**最终文件指纹（SHA-256 前 16 位）**　`forum.py 84e5585d84dae2f9`（未变）；`forum_workbench.py 1da52260892c9022`；`web.py d392bc32730f1bf8`；`webviews.py d679df3f8637965b`（含 P1 在途修改）；`app.js d6269334dabca029`；`tests/test_forum.py 02318d4df00ccfff`（未变）；`tests/test_forum_workbench.py bdd14f5d9f4814b6`；`fixtures/forum-synthetic-electronics/`：`manifest 797c70e7da80b773`、`page-1 a9ca9f0d30b292ec`、`page-2 a97d90bf21b11d47`；`fixtures/forum-synthetic-engineering/`：`manifest 7d6822d5a90c480f`、`page-1 e2ecdb5e69fb8328`、`page-2 42e553551e33c3d2`。

**对 QA 观察项的回应**　「engineering 预览未入限流账本」：在本修订的本地库中两站预览各记 1 次，应是旧修订的现象；「排队中的运行页标签显示真实在线接入」属主线运行页，未改。

**初见审查**　(1) 「关键词恰好等于另一个来源的默认词会被当成未手改」——是，这是有意的近似；想保留这组词可以多写一个不同的词。确信度中。(2) 「`boardgames` 的显式映射是写死的站点名」——是，为了不让历史行为依赖排序；再有同类历史来源需同样显式列出。(3) 「JS 分支只在标记层面验证」——真实 POST 验证全程禁用脚本；脚本分支只做了语法解析与标记断言，没有在浏览器里点过。(4) 「两站真实 0 命中」——与选型时的预期一致，验收依据是采集与证据链路；是否放宽关键词留待运营决定。

**剩余项**
- 浏览器内（启用脚本）的切换冒烟未做，仅有禁 JS 的真实 POST 与标记断言。
- `webviews.py` 与 P1 的在途修改同在一个工作区，合并时需按位置核对。

### 最终冻结（P1）

命令：`python -m unittest discover -s tests -p "test_*.py"`（项目根目录）

| 解释器 | 结果 | 退出码 |
|---|---|---|
| 3.14.7 | 587 个用例，失败 5 | 1 |
| 3.11.15 | 587 个用例，失败 3 | 1 |

5 个失败都不在 P1 文件里：`test_forum_workbench` 的 `test_replay_mode_maps_each_live_forum_source_explicitly`（×2，仅 3.14）、`test_webfollow.W4ValidationAndMetricsTests` 的 3 个首页读数用例（两版都失败）。**归因检查**：在进程里清空 `web.WEB_EXTENSIONS` 并把 `webviews.product_sources_ui` 置空后重跑这 5 个用例，W4 的 3 个照样失败 → 与 P1 挂载无关；论坛的 2 个单独跑通过（顺序相关或 F1 正在修改的文件）。它们涉及 `web.py` / `forum_workbench.py` 等他人并行修改中的文件，P1 未改动，留给对应任务处理。

P1 自身：`tests.test_product_sources` 25 通过 / 0 失败 / 0 跳过（3.14.7、3.11.15 各一次）。

资源告警复跑（冻结前最后一次改动）：`product_sources.urllib_fetch` 与 `tests/test_product_sources.py` 的 `WebEntry.get` 在 `except HTTPError` 里读取后未关闭响应，3.14 全量收据出现 `ResourceWarning: Implicitly cleaning up <HTTPError 302/400>`。两处均补 `finally: exc.close()` 后，用 `python -W error::ResourceWarning -m unittest tests.test_product_sources` 在 3.14.7 与 3.11.15 复跑：各 25 通过、退出码 0、stderr 无 `ResourceWarning`。上文全量收据（587 / 失败 5 与 3）是补关闭之前跑的；补关闭后没有重跑全量，只重跑了 P1 专项。下表指纹为补关闭后的版本。

**演示链接**（`python3 -m pigsy_scout web --replay` 后，本机回环，零外联）

- 来源页面板：[数据源](http://127.0.0.1:8765/sources)
- 精确命中 + 相似候选（双平台）：[/product-sources?platform=both&market=US&brand=Acme%20Synth&model=SYN-X1](http://127.0.0.1:8765/product-sources?platform=both&market=US&brand=Acme%20Synth&model=SYN-X1)
- ASIN 精确命中并进 P3：[/product-sources?platform=amazon&market=US&asin=B0SYNTH001](http://127.0.0.1:8765/product-sources?platform=amazon&market=US&asin=B0SYNTH001)
- GTIN 精确命中、报价 403：[/product-sources?platform=amazon&market=US&gtin=0123456789012](http://127.0.0.1:8765/product-sources?platform=amazon&market=US&gtin=0123456789012)
- 限频 / 空结果 / 缺字段：把 `model` 换成 `SYN-RL` / `SYN-NOPE` / `SYN-BROKEN`
- P3：[/amazon-quantities?market=US&asin=B0SYNTH001](http://127.0.0.1:8765/amazon-quantities?market=US&asin=B0SYNTH001)；P2：[/product-quantities?data_class=simulated](http://127.0.0.1:8765/product-quantities?data_class=simulated)

端口默认 8765；上面的页面链接我没有在浏览器里打开核对，内容来自经 `web.open_server` 的 HTTP 断言。

**文件指纹（sha256）**

| 文件 | sha256 |
|---|---|
| `pigsy_scout/product_sources.py` | `ddb6b06c45639f3cb20c53690814565239b07a8b4868f80c1a1c6de2f1a4e929` |
| `pigsy_scout/product_sources_ui.py` | `2e40000410628c4ad36037ac42763bb67191b9145c36e55f5427da17a5b58e82` |
| `pigsy_scout/webviews.py`（含他人改动） | `d679df3f8637965b50a4a7a6179584735ff91942acbd8c305ecd598fdb11019e` |
| `tests/test_product_sources.py` | `82c2f9d0ae1202b8c7ff28864aae94dc667beb23141e4fff8de9dab6ae33b1e0` |
| `fixtures/product-synthetic/p1-amazon.json` | `284eddf0ab770fe6f521c58b32f54e421f1257487868ba58ff968c07bb880108` |
| `fixtures/product-synthetic/p1-shopify.json` | `607dbe093ce568f1713f67b2d4681ba0e87f10c6beeed3b5df4bae8c458c90ea` |
| `fixtures/product-synthetic/README.md` | `f93d052e8724a429f4039d018fba03c400a04f5aee4252bfcb57fdc471d61f22` |
| 真实响应 `data/qa-sources/probe-shopify-example/response-2.body` | `d7711279c24656d104608918ab0ca077d8966f4d3a37adc69d43b50f95c70239` |
| 官方模型 `catalogItems_2022-04-01.json` / `productPricingV0.json` | `1a029b01df1d847d3057740a6e877f89f2ab78104b5b4d8f4b839f8d00f600c2` / `86d65f691a5611f951a4e61df206e518ec663064ecfa8733105f2ca259d4ded6` |

P1 对已有文件的改动只有 `pigsy_scout/webviews.py`（可选导入、`render_sources` 追加面板、候选平台卡片的「商品查询」行）；其余均为新增文件。未改 `web.py`、`workbench.py`、P2 / P3 文件。未 git 提交。

**遗留给复核**：(1) 带真实 LWA 凭据的 Amazon 实时调用未验证；(2) `payload.status` 取值集合无官方枚举；(3) 持久化的 Shopify 候选不提供价格，是对「标题 / 推断字段仅候选」的严格读法，如需对标题恰为型号的商品展示价格需另定规则。

## 回归日期 · W4 指标用例的测试日期漂移 · 定位与修复（ZCode GLM-5.4 / 低；2026-12-02 11:30 CST）

**范围**　只改 `tests/test_webfollow.py`（+18 行，含 1 行 import）。**产品代码零改动**：`pigsy_scout/webfollow.py`、`pigsy_scout/workbench.py` 相对 HEAD `35abb84` 的 diff 为 0 行，未触碰时间过滤。未改 F1 / P1 / P2 的任何文件。未提交。

**现象**　`W4ValidationAndMetricsTests` 的 3 个用例在 UTC 2026-12-02 00:00 之后失败：`test_w4_review_authorization_by_run_purpose_not_policy_only`、`test_w4_review_banned_source_zeroes_homepage_reads`、`test_w4_review_creator_source_banned_and_no_inferred_data_class`。

**定位**　不是产品回归，是测试日期漂移。

- 产品过滤在 `webfollow.overview_metrics`：`from_dt <= _parse_utc(finished_at or observed_at or created_at) <= as_of_dt`（`webfollow.py:1471`）。这条过滤是既有的正确行为。
- 用例把 `as_of` 写死为 `2026-12-02T00:00:00Z`，但造数的运行由 `wb.start_run(...)` 同步执行，`finished_at` / `created_at` 取自 `workbench.utc_now()`，即真实当前时刻。
- UTC 零点前，`finished_at <= as_of` 成立，用例通过；零点后（本地 08:00 之后）新造的运行落在 `as_of` 之后，被正确地过滤掉，于是 `active_scouts` / `discovered` 等读数为 0，断言失败。

**举证（同一测试，只切换时钟）**　2026-12-02 03:00Z 之后，3.11.15：

| 时钟 | authorization_by_run_purpose | banned_source_zeroes_homepage_reads | creator_source_banned |
|---|---|---|---|
| 真实现在 | 失败 | 失败 | 失败 |
| 固定 `2026-12-01T10:00:00Z`（as_of 之前） | 通过 | 通过 | 通过 |
| 固定 `2026-12-02T00:00:01Z`（as_of 之后 1 秒） | 失败 | 失败 | 失败 |

产品代码与 `test_webfollow.py` 在修复前相对 HEAD 均无改动。

**修复**　在 `W4ValidationAndMetricsTests` 增加辅助方法 `_fix_clock()`，用 `mock.patch.object` 把 `workbench.utc_now` 与 `webfollow.utc_now` 固定为 `2026-12-01T10:00:00Z`，经 `addCleanup` 还原；只在上述 3 个用例开头调用。`as_of` 的取值与全部断言原样保留，包括先后顺序（禁用前后 / 恢复后）、授权判定（撤主体、仅撤用途、恢复、同源其他用途）和回放数据性质筛选（`simulated` / `operational` 两面板各自的 `total_scouts`）。没有放宽任何产品时间过滤。

**复验**

| 检查 | 命令 | 结果 |
|---|---|---|
| 目标文件 | `python3 -m unittest tests.test_webfollow`（3.14.7 / 3.11.15） | 均为 Ran 15，**OK** |
| 3 个用例逐项 | `python3 -m unittest -v <三个用例>`（两版） | 均为 Ran 3，**OK**，3 行 `ok` |
| 全量 | `python -m unittest discover -s tests -p "test_*.py"`（两版，后台并行，各约 17 分钟） | 均为 Ran 587；**上述 3 个用例不再失败**；各有 4 个 error，全部在 `test_web.StartupEntry`，见下 |
| 全量里的 4 个 error | `python3 -m unittest tests.test_web.StartupEntry`（单独重跑，两版） | 均为 Ran 7，**OK** |

- 全量里的 4 个 `StartupEntry` error 都是 `subprocess.TimeoutExpired`：被测 Web 子进程在 `stop` 后 10 秒内未退出。栈里没有 `as_of` 或日期逻辑，与日期漂移无关。当时同一台机器上还有另一个会话在跑 F1 的全量套件，负载下子进程退出变慢；单独重跑即过。未做进一步归因，不算本专项的问题，也不据此下结论。
- 全量日志在本机 `data/regress-date/full-3.14.log`、`full-3.11.log`。`data/qa-sources/final/` 期间被其他进程重建，原 `unittest-3.11.log` 已不在，我没有向该目录写入任何文件。

**初见审查**　(1)「固定时钟会不会掩盖产品的时间过滤问题？」——不会。过滤代码未动；第 3 行实验显示时钟在 as_of 之后时读数仍为 0，过滤照样生效。(2)「为什么不在产品里放宽 as_of？」——那会让首页读到未来数据，正是要避免的。(3)「为什么只修这 3 个？」——用户点名且已复现的只有这 3 个；同一文件里其它写死 `as_of` 的用例若将来也漂移，应同样用 `_fix_clock`，不在本次范围内擅改。(4)「全量有 4 个 error 能算通过吗？」——本专项的验收是 3 个用例在两版通过且产品零改动，这一点成立；全量结果如实列出，不包装成全绿。

**遗留与建议（未实现）**

- `tests/` 里其它把 `as_of` 写死为过去时刻、又用真实时钟造数的用例，可能在不同日期先后出现同类漂移。本轮两版全量未再出现此类失败，但未逐一排查。建议后续统一用注入时钟造数。
- `StartupEntry` 在高负载下子进程退出超时，建议其 owner 评估 10 秒等待是否偏紧。
- 本修复与 F1 的并行改动同处 `test_webfollow.py`？不是——F1 改的是 `test_forum_workbench.py`；本文件只有我这 18 行。合并时请注意 `tests/test_webfollow.py` 当前的工作区 diff 仅含本修复。

`tests/test_webfollow.py` 修复后 sha256 `620f1f2e505330db7e91d84c56a861636bb84e6d9bf49555ede3697fe2fed857`（2026-12-02 03:27Z）。

### F1 补记 · 「`pick(find_tender.CONNECTOR)` 得 None」回归排查

**结论**　该失败只出现在 `data/qa-sources/final/round1-red/unittest-3.11.log`（10:50–10:59，测试文件为中间修订 `7cce1e53…`，仅 3.11）。同一棵树随后的 `final/accepted-9c810959/`（测试文件 `bdd14f5d…`，与下方生产文件指纹一致）在 3.11 与 3.14 上都**没有**论坛失败；该轮两版各有 4 个 `test_web.StartupEntry` 错误，是并行时撞上共享的工作台写锁（「已被另一个可写服务占用」），不属论坛。worker 在同一棵树上跑 3.11 完整发现顺序：`Ran 587 tests … OK`（`data/forum-pilot/f1/full-3.11.log`）。

**已核对的生产路径**　`WorkbenchStore._ensure_initialized` 无条件用 `INSERT OR IGNORE` 登记 `default_sources()`（含 `find-tender-replay`，`access_mode=replay_file`）；`source_is_recorded` 按连接器规格的 `recorded_access_modes` 判断；内置连接器在 `workbench` 导入时注册。论坛测试的临时项目目录不影响登记。逐个叠加字母序在前的测试模块（`test_amazon_quantities`、`test_creator_ranking`、`test_deadline_rule`、`test_forum`）均不复现；按 QA 方式设独立 `TMPDIR` 单跑也不复现。在当前树上找不到会产生 `None` 的路径，根因未确证——确信度**中**；该中间修订的测试文件内容已不可得。

**处理**　断言保留，不删。失败时把当时的来源清单（ID、连接器、接入方式、是否判定为录制）与连接器注册表一并放进断言消息，再出现即可直接看出是未登记、未识别为录制还是规格被改。

**受影响组合与专属套件**（`-W error::ResourceWarning`，无跳过）

| 检查 | 3.14.7 | 3.11.15 |
|---|---|---|
| 字母序前置模块 + 两个映射用例 + `test_workbench` + `test_web_integration`（207 项） | OK，exit 0 | OK，exit 0 |
| `unittest tests.test_forum tests.test_forum_workbench` | `Ran 104 tests … OK` | `Ran 104 tests … OK` |
| 完整发现顺序 | 未跑 | `Ran 587 tests … OK` |

**最终指纹（取代上文，仅测试文件变化）**　`tests/test_forum_workbench.py c90d0b43487f0e27`；其余未变：`forum.py 84e5585d84dae2f9`、`forum_workbench.py 1da52260892c9022`、`web.py d392bc32730f1bf8`、`webviews.py d679df3f8637965b`、`app.js d6269334dabca029`、`tests/test_forum.py 02318d4df00ccfff`。

### QA · 最终独立验收（2026-12-02 11:31–11:43 · 冻结树 `41686522848cb7c8…754769` · 待 Codex 复核）

**结论：通过。** 前后清单一致（`pigsy_scout`、`tests`、`fixtures`、`configs` 共 117 个文件，总指纹前后均 `41686522848cb7c823d946bbcaf3e9039c792c301648ad178c4edef430754769`，差异 0 行）。串行 `python -W error::ResourceWarning -m unittest discover -s tests`：**3.11.15 `Ran 587 tests … OK`（exit 0，327 s）；3.14.7 `Ran 587 tests … OK`（exit 0，313 s）**；failures / errors / skipped / ResourceWarning 均为 0。关键文件：49b3abf5273b5d84 pigsy_scout/amazon_quantities.py;1da52260892c9022 pigsy_scout/forum_workbench.py;a31974a89a71ecc9 pigsy_scout/product_quantities.py;ddb6b06c45639f3c pigsy_scout/product_sources.py;2e40000410628c4a pigsy_scout/product_sources_ui.py;d392bc32730f1bf8 pigsy_scout/web.py;ccbe011ed2513a07 tests/test_amazon_quantities.py;c90d0b43487f0e27 tests/test_forum_workbench.py;4d3e9b2ddbce187c tests/test_product_quantities.py;82c2f9d0ae1202b8 tests/test_product_sources.py;a45b6168b099fb39 tests/test_web.py;620f1f2e505330db tests/test_webfollow.py;5dfd265e9b03906b tests/test_webfollow_normal_entry.py;db347476929d7e3c tests/test_webfollow_w5.py;

**QA-1 / QA-5 / QA-6 复验（修复成立）**
- QA-1：`/scouts/new?path_type=forum` 由 electronics 切到 engineering 后，关键词变为 engineering 的六个词；不改任何字段直接保存并运行，命中 `engineering:7003`、`engineering:7001`。
- QA-5：11 行非法样本 → 「导入被拒绝：共 11 处问题，整批零写入」，逐行列出原因，原文保留在文本框；导入前后精确命中 7→7。`--replay` 拒绝 operational 导入页不再带可提交表单。
- QA-6：`POST /scouts` 不再崩溃（`_first(form, …).strip()`），回放服务日志无异常。

**P1 → P3（回放，连接审计 `socket.connect` 0 次）**　精确查询得 Amazon `modelNumber` + 品牌一致命中与 3 个卖家报价；近似型号、品牌冲突只作相似候选且不提供价格（品牌冲突请求现有样本：两条均标品牌不一致）；Shopify 一律相似候选并列商家 / 可售 / 商品页；422 → 无权限、429 → 限频、缺 `items[]` → 出错、空 → 确无结果四者可区分；报价 403 时目录命中仍可见；精确 ASIN 结果带 `/amazon-quantities?market=US&asin=B0SYNTH001`，点入并填固定周期与 `SYNTH-SKU-001` 得 unitCount 64、fulfillableQuantity 21。普通服务无凭据：两平台均「未配置」，0 次外连，页面与日志无凭据值。

**P2 / P3（回放 + 普通）**　同前次结果，全部通过（并列不求和、零与未知分开、角色与覆盖、变体、GTIN、数值原样、幂等、冲突、近似不命中、两视角隔离；P3 有 SKU / 缺 SKU / 无样本组合 / 非法 ASIN / 无凭据）。

**过程中的两轮红色（保留为历史，非最终结论）**
- `final/round1-red/`（树 `1b289687…`）：3.11 `Ran 587` FAILED 5——2 条论坛回放映射 + 3 条 W4 日期用例，已由 F1 / P3 修复，当前树上通过。
- `final/accepted-9c810959/parallel-overload/` 与同目录串行未完成轮：两版各 4 条 `test_web.StartupEntry` 报 `TimeoutExpired`，伴随 `ResourceWarning: subprocess … is still running`。根因是 QA 运行器由非交互 shell 后台启动，SIGINT 被置为忽略并被测试起的 Web 子进程继承，`stop(proc)` 发出的 SIGINT 无效；单独运行该 7 项在内盘与 SD 均通过。处理：QA 运行器入口 `data/qa-sources/qa_test_launcher.py` 恢复 SIGINT 默认处理后再 exec，`TMPDIR` 改用 `/private/tmp` 下各自 `mktemp -d`，两版串行；未改产品。
- QA 侧失误：一次按命令行模式执行的 `pkill -f "unittest discover -s tests"` 可能连带终止了同时段其他 worker 的测试进程；此后只按 PID 逐个确认。另见下方「残留进程」。

**演示服务（已保留）**　PID 见 `data/qa-sources/demo/server.pid`，端口 **8890**，`python3 -m pigsy_scout web --port 8890 --replay --workbench-db data/qa-sources/demo/workbench.sqlite`，代码指纹同最终全量。11 个地址逐一取回均 HTTP 200，收据 `data/qa-sources/final/demo-receipt.json`。未使用任何账号或 Token，仅公开目录 2 次只读请求（QA-3/4）与合成回放。

**残留进程（未处理）**　8 个 `pigsy_scout web --port 0` 服务（PID 62445、62527、62579、62626、62970、63025、63075、63172，11:17–11:19 启动，临时路径在系统目录）。它们的 PID 不在 QA 任何日志中、命令行不含 QA 临时库路径，无法确认属于本任务，按约定未停止；请各自 owner 核对。

## 型号探测 日期漂移修复

- **设置与基线**：`/Volumes/ExternalSD/projects/pigsy-scout`，`main` `6216781`，ZCode GLM-5.4（低）。
- **根因**：`data/model-probe-lm358dr/regress-3.14.log` 中 6 项失败/错误（`test_webfollow_normal_entry` 1 项、`test_webfollow_w5` 5 项）均为 W3 估算创建时调用 `pigsy_scout.webassess._utc_now()` 写入真实 UTC 时间（`2026-12-02T10:58~59Z`），晚于测试写死的实施启动时刻 `2026-12-02T09:00:00Z`，触发 `webfollow_w5.start_implementation` 的严格时间规则。
- **改动**：仅修改 `tests/test_webfollow_normal_entry.py` 与 `tests/test_webfollow_w5.py`，在各自 `setUp` 通过 `unittest.mock.patch("pigsy_scout.webassess._utc_now", return_value="2026-12-02T08:00:00Z")` + `addCleanup` 注入确定性测试时钟；不改产品代码，保留严格时间规则，显式传入 `created_at` 的反向用例不受影响。
- **验证证据（仅受影响用例，未跑全套，模拟/回放测试）**：
  - Python 3.11.15：`/Users/allen/.local/share/uv/python/cpython-3.11-macos-aarch64-none/bin/python3.11 -m unittest tests/test_webfollow_normal_entry.py tests/test_webfollow_w5.py -v` → exit 0，`Ran 9 tests in 3.356s — OK`。
  - Python 3.14.7：`/opt/homebrew/bin/python3.14 -m unittest tests/test_webfollow_normal_entry.py tests/test_webfollow_w5.py -v` → exit 0，`Ran 9 tests in 3.510s — OK`。

### 论坛回放来源次序偶发失败修复

- **现象**：`data/model-probe-lm358dr/final-regress-3.11.log` 中 `tests/test_forum_workbench.py:651` `RoutesOverHttp.test_replay_mode_maps_each_live_forum_source_explicitly` 偶发 `AssertionError: 6 not less than 5`（`order.index("electronics-synthetic-replay") < order.index("forum-synthetic-replay")`）。
- **根因**：`forum_workbench.ensure_sources()` 依次插入 `forum-synthetic-replay` 与 `electronics-synthetic-replay`，而 `workbench.list_sources()` 按 `ORDER BY created_at ASC, source_id ASC` 排序，`created_at` 为秒级精度。同一秒内插入时按 `source_id ASC` 排，`electronics-synthetic-replay` 在前；跨秒边界时 `forum-synthetic-replay` 的 `created_at` 早 1 秒，导致其排在前面。生产代码 `_first_recorded_source("forum")` 已通过 `LEGACY_FORUM_REPLAY` 显式优先，无生产竞态；问题在于测试依赖了未承诺的跨秒插入次序。
- **改动**：仅修改 `tests/test_forum_workbench.py`，在 `test_replay_mode_maps_each_live_forum_source_explicitly` 中通过 `self.wb._conn(write=True)` 将 `electronics-synthetic-replay` 与 `forum-synthetic-replay` 的 `created_at` 统一为 `'2026-12-02T00:00:00Z'`，保证 `list_sources()` 确定性地将 `electronics-synthetic-replay` 排在前面，完整保留“即便 `electronics-synthetic-replay` 排在前面，`_first_recorded_source("forum")` 仍显式返回 `forum-synthetic-replay`”的语义验证；未改产品代码与型号探测模块。
- **验证证据（专项双版本连续 5 轮复跑，未跑全套，模拟/回放测试）**：
  - Python 3.11.15：`ForumWorkbenchCase` + `RoutesOverHttp` 的 `test_replay_mode_maps_each_live_forum_source_explicitly` 连续 5 轮 → exit 0，每轮 `Ran 2 tests — OK`（`PY311_5X_OK`）。
  - Python 3.14.7：同上连续 5 轮 → exit 0，每轮 `Ran 2 tests — OK`（`PY314_5X_OK`）。

## 首期型号探测 · LM358DR · 交付记录（ZCode GLM-5.4 / 低；2026-12-02）

**状态**：已完成实现、全部 Codex 复核修正、双版回归与隔离库正式 Web 入口验收，待 Codex 终审；**未提交、未推送**；保留既有文档、既有 `data/` 运营数据与 8890 服务未动。

**实际设置**
- 项目路径：`/Volumes/ExternalSD/projects/pigsy-scout`
- 分支 / 基线：`main` / `6216781`
- 执行模型与思考强度：ZCode `GLM-5.4`（思考强度低）
- 验证解释器：Python `3.14.7`（`/opt/homebrew/bin/python3.14`）与 Python `3.11.15`（`~/.local/share/uv/python/cpython-3.11-macos-aarch64-none/bin/python3.11`）
- 凭据策略：本机无 Amazon 卖家凭据、无 DigiKey API 密钥、无 Keepa 订阅密钥；未购买套餐、未注册、未假装有密钥。

### 一手官方字段、可得性与用途核实（2026-12-02）

| 来源 | 一手资料与本地快照 | 准入 / 费用 / 用途 | 核实关键字段与口径 | 生产状态 |
|---|---|---|---|---|
| TI 公开料号页 | [TI LM358DR 原页](https://www.ti.com/product/LM358/part-details/LM358DR) 与 OPN 重定向 `/orderable-part-details/legacy/en-us/opn/<OPN>` | 免费公开只读（无密钥，诚实 UA `PigsyScout/1.0` 返回 HTTP 200）；仅用于原厂料号/封装/包装/状态核对 | 301 同主机跳至 `/product/LM358/part-details/LM358DR`（系列名 `LM358` 与不存在料号均 404）；内置 Schema.org JSON-LD（`brand`/`mpn`/`description`/`offers.url`/`price`），表格按 `OPN=LM358DR` 精确锚定 `SOIC (D) \| 8`、`2,500 \| LARGE T&R`、`ACTIVE`、数据手册 `ti.com/lit/gpn/LM358`（防止串读同页 `LM358D` 的 `75 \| TUBE`）。原页不公开登录后实时库存件数。 | **真实公开来源可用**（已实查） |
| DigiKey Product Information v4 | 官方 Swagger 2.0 规范已下载留存：`data/model-probe-lm358dr/docs/digikey-product-v4-oas.json`（sha256 `5820299e…ac5a6`） | 需 `developer.digikey.com` 注册应用（生产需 Organization）；2-legged OAuth2 `client_credentials`（`POST https://api.digikey.com/v1/oauth2/token`），请求头必填 `Authorization: Bearer` + `X-DIGIKEY-Client-Id` + `X-DIGIKEY-Locale-Site/Language/Currency`；标准限流 120 req/min、1000/day；Sandbox 主机 `sandbox-api.digikey.com` | `POST /products/v4/search/keyword` 返回 `ExactMatches[]`、`Products[]`、`SearchLocaleUsed{Site,Language,Currency}`；`Product` 含 `Manufacturer.Name`、`ManufacturerProductNumber`、`BaseProductNumber.Name`、`ProductStatus.Status`、`QuantityAvailable`、`ManufacturerPublicQuantity`、`ProductVariations[]`（含 `DigiKeyProductNumber`、`PackageType.Name`、`QuantityAvailableforPackageType`、`StandardPackage`、`MinimumOrderQuantity`、`StandardPricing[]`、`MarketPlace`、`Supplier.Name`）。**防重复求和**：`Tape & Reel (TR)` / `Cut Tape (CT)` / `Digi-Reel®` 共享同一卷盘库存池，并列展示严禁相加。无凭据时对 `LM358DR` 提供已公开核对的人工核验链接 `https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658`（注明不得将网页历史缓存库存当实时）。 | **待验**（未配置生产凭据；已完成回放、Sandbox 分类校验与本地文件映射） |
| Keepa API | 官方全量文档已下载留存：`data/model-probe-lm358dr/docs/keepa-api-docs-llms-full.txt`（sha256 `286c6265…e9ef3`） | 付费订阅无免费层（按月按 token/min 计费，token 60 分钟过期，禁止转售原始数据）；`key` 查询参数鉴权（全程脱敏）；响应 gzip 压缩；HTTP 402=未订阅/无权限、429=令牌不足、400/405/500=错误 | `GET /search?type=product&domain=1&term=...&stats=90`（10 tokens）与 `GET /product?domain=1&asin=...&stats=90&offers=20`（1 token+）；US `domainId=1`（amazon.com）。字段：`asin`/`brand`/`manufacturer`/`partNumber`/`model`/`eanList`/`upcList`/`packageQuantity`/`numberOfItems`/`lastUpdate`（Keepa 分钟 `(t+21564000)*60` 转 UTC）、`stats`（`current`/`avg30`/`avg90`/`min`/`max` 最小货币单位整数、`-1`/`-2` 均判未知）、`buyBoxPrice`/`buyBoxSellerId`/`buyBoxIsAmazon`/`buyBoxIsFBA`、`salesRanks`/`salesRankReference`（BSR 保留原指标，不折算销量）、`salesRankDrops30/90`（代理信号非实售）、`monthlySold`（Amazon 过去一月**至少购买次数**档位下限，按变体、缺失常见，不作销量点值或总件数，**严禁与包装件数如 10 件装相乘**）。 | **待验**（未配置订阅密钥；已完成回放与本地文件映射） |

### 实际改动与文件指纹（SHA-256 · 最终修订）

仅新增/修改下表文件；**未修改** `web.py`、`webviews.py`、`workbench.py`、`product_quantities.py`、`amazon_quantities.py`、`forum_workbench.py` 及日期专项的 3 份测试文件（`test_webfollow_w5.py`、`test_webfollow_normal_entry.py`、`test_forum_workbench.py` 由另一位 worker 单独负责）。

| 文件 | 变更说明 | SHA-256 |
|---|---|---|
| `pigsy_scout/model_probe.py`（新增） | TI 公开核对（含系列页非 404 报错保护）、DigiKey v4（实时 OAuth2 / Sandbox 沙盒显式 `mode="sandbox"` + `data_class="simulated"` + 生产待验 / 授权文件市场与未知时刻校验 / 共享卷盘池提示 / 公开人工核验路径）、Keepa（gzip / 脱敏 / 授权文件 `domainId` 校验 / `monthlySold` 下限口径 / BSR 原指标）、传输边界按 `(method, host, path)` 记账、幂等独立证据账本（实体表 `product_probe_evidence` + 查询关联表 `product_probe_evidence_queries`，主键纳入 `data_class`） | `59adf4ede63151c8adef03d5a5a464f62e8d56813f7aed3f8c0173e8c75f02c5` |
| `pigsy_scout/product_sources.py`（局部 2 行） | `ReplayFetch.__call__` 兼容返回录制条目自带的 `headers`（支持 TI 301 重定向回放），向后兼容既有样本 | `4a6331ab187110825b25dddd2964045d3e09ac9ddbbda4782682e26cd566e9da` |
| `pigsy_scout/product_sources_ui.py` | 现有 `/product-sources` 与 `/sources` 面板接入 `probe` / `ti` / `digikey` / `keepa` 同页渲染、`LM358DR` 一键示例、P2 同页联动、分 `data_class` 独立证据去重横幅、`http`/`https` 外链方案白名单（非白名单只作文本） | `e6ed41bdcf20bda26443edc62b447c76496f4c955b8bfa1bd61bbbbb940b158e` |
| `tests/test_model_probe.py`（新增） | 19 项零外联测试（精确端口白名单 + `urllib_fetch` 拦截守卫），覆盖全部正常路径、Sandbox 分类、授权文件市场/时刻/`simulated` 声明、TI 非 404 复核、跨性质主键与跨标识查询计数、HTML 方案白名单、传输边界记账与 Web 端到端集成 | `b4e67c8019ca5c42754c779c1c5121ba7e51371a1d5268407acee76d8e0b6967` |
| `fixtures/product-synthetic/p4-ti-lm358dr.json`（新增） | TI 回放样本（301→200 完整 `LM358DR` 含同页 `LM358D` 干扰行、系列页 `LM358`、`LM358D`、404 `LM358NOTREAL`） | `01b84ba412e647c573ca02f8c416a189fce3941ed2ec57282d9397ce1a89fa4e` |
| `fixtures/product-synthetic/p4-digikey-lm358dr.json`（新增） | DigiKey v4 合成回放样本（`LM358DR` 含 TR/CT/Digi-Reel 共享卷盘池 + Marketplace 真实零、不同后缀/制造商/套装候选、`LM358` 系列、403、429、空、缺字段；商品 URL 对齐 `.../LM358DR/276658`） | `1b1d61f5a2f944c2216b439547009231c0ddd4c31fa7b33bcdd2543b5158e3b1` |
| `fixtures/product-synthetic/p4-keepa-lm358dr.json`（新增） | Keepa 合成回放样本（标准 10 位合成 ASIN `B0SLM35801`–`B0SLM35805`；含 `monthlySold` 下限、未知 vs 真实零报价、缺型号依据/不同后缀/模块套装候选、402、429、空、缺字段） | `81aaf6728f7aad68aa61f5309e409993e627a7d73cf3d1356447246eca3d7e47` |
| `fixtures/product-synthetic/authorized-samples/digikey-lm358dr-authorized-sample.json`（新增） | 显式声明 `data_class="simulated"` 的 DigiKey 本地演示样本（复制改名在普通服务下仍标模拟、不计运营） | `e0367d2d961ee7169cdc59e3e3a92399563ad5771439abc427c6517da4af4de1` |
| `fixtures/product-synthetic/authorized-samples/keepa-lm358dr-authorized-sample.json`（新增） | 显式声明 `data_class="simulated"` 的 Keepa 本地演示样本（标准 10 位 ASIN `B0ALM35801`） | `35741b44f427dcb0cc09ed788265f84d242b187a047c7531a44db01983798260` |
| `fixtures/product-synthetic/authorized-samples/lm358dr-quantities.csv`（新增） | 供 P2 `/product-quantities/import` 演示导入的 `LM358DR` 合成数量证据样本 | `bac8a0530853d1cb09334a7cc85fb02bd4b7c0b1401bdab5ad8677c2b59d7037` |
| `fixtures/product-synthetic/README.md` | 补充 `p4-*` 样本与 `authorized-samples/` 显式 `simulated` 口径说明 | `7379617195676c8ab78ebad7f1b98f725ab888403305588b3515bfb0cf7296ef` |

### 验证命令、测试结果与隔离库 Web 验收收据（已验证）

| 检查项 | 对应修订 | 命令 | 返回值与结果 | 数据属性 |
|---|---|---|---|---|
| 最终受影响全集（3.14.7） | 最终修订（含 Sandbox 修正，`model_probe.py` `59adf4ed…`） | `python3 -W error::ResourceWarning -m unittest tests.test_model_probe tests.test_product_sources tests.test_product_quantities tests.test_amazon_quantities tests.test_web tests.test_webviews tests.test_web_integration tests.test_workbench` | exit 0；**`Ran 269 tests in 30.479s — OK`**（0 失败 / 0 错误 / 0 跳过 / 0 ResourceWarning） | 模拟/回放（零外联） |
| 最终受影响全集（3.11.15） | 同上最终修订 | `python3.11 -W error::ResourceWarning -m unittest <同上 8 模块>` | exit 0；**`Ran 269 tests in 30.753s — OK`**（0 失败 / 0 错误 / 0 跳过 / 0 ResourceWarning） | 模拟/回放（零外联） |
| 最终全量回归（3.11.15） | 最终修订 + 论坛专项修复后（`model_probe.py` `59adf4ed…`） | `TMPDIR=<独立临时目录> python3.11 -W error::ResourceWarning -m unittest discover -s tests -p "test_*.py"` | exit 0；**`Ran 606 tests in 330.832s — OK`**（0 失败 / 0 错误 / 0 跳过 / 0 ResourceWarning）；日志 `data/model-probe-lm358dr/final-regress-3.11-green.log` | 模拟/回放（零外联） |
| 前一轮全量回归（3.14.7） | Sandbox 修正前修订（`model_probe.py` `e6f58cdb…`，W5 日期漂移已修复） | `TMPDIR=<独立临时目录> python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_*.py"` | exit 0；**`Ran 605 tests in 309.828s — OK`**（0 失败 / 0 错误 / 0 跳过 / 0 ResourceWarning）；日志 `data/model-probe-lm358dr/final-regress-3.14.log`（Sandbox 修正后已在 3.14.7 复跑受影响 269 项全绿；未在 3.14.7 二次重跑其余未受影响模块的 337 项） | 模拟/回放（零外联） |
| 隔离库正式 Web 入口验收（四场景 + 传输边界审计） | 最终修订（`model_probe.py` `59adf4ed…`） | `python3 data/model-probe-lm358dr/run_acceptance.py` | exit 0；收据 `data/model-probe-lm358dr/web-acceptance-receipt.json`（sha256 `b2345e63…`），详下 | 混合（分项标明） |
| 独立端口回放演示服务（不动 8890） | 最终修订（`model_probe.py` `59adf4ed…`） | `python3 -m pigsy_scout web --port 8892 --replay --workbench-db data/model-probe-lm358dr/replay-demo/workbench.sqlite` | PID **`97995`** 存活；6 个页面路由全部 HTTP 200（含重复查询 `本次新增 0 条`、按 ASIN 查 `B0SLM35801` 计数 `1`）；收据 `data/model-probe-lm358dr/replay-demo/demo-receipt.json`（sha256 `3e02c2a3…`） | 合成回放（零外联） |

**隔离库正式 Web 入口验收明细**（`data/model-probe-lm358dr/web-acceptance-receipt.json`）：
1. **回放模式（`--replay`，模拟）**：`/sources` 与 `/product-sources?platform=probe&market=US&brand=Texas+Instruments&model=LM358DR` 均 HTTP 200；传输边界 `transport_events=[]`、`outbound_urls=[]`、`outbound_sockets=[]`（严格零外联，含本机代理端口）。第 1 次写入 11 条独立证据实体，第 2 次重复查询实体仍 11 条（`本次新增 0 条`），再按 `asin=B0SLM35801` 查同一证据总实体仍 11 条且按 ASIN 查询计数正确为 `1`。9 个负例（系列名 `LM358`、不同后缀 `LM358D`、不同制造商 `onsemi`、查无匹配 `LM358NOTREAL`、DigiKey 403/429、Keepa 402/429/缺 `products[]`）全部区分正确；P2 `lm358dr-quantities.csv` 导入 HTTP 303、重复导入幂等（3 行）并在探测页并列显示。
2. **复制改名后的自带模拟样本（普通服务，模拟）**：将 `authorized-samples/` 两份样本复制改名为 `vendor-digikey-export.json` / `vendor-keepa-export.json` 后挂到普通服务，界面与账本均标 `simulated`（`operational_count=0`, `simulated_count=2`），切到 `market=DE` 时 DigiKey（`Site=US != DE`）与 Keepa（`domainId=1 != 3`）均拒绝报错；零外联。
3. **独立真实形态授权文件（普通服务，本地解析）**：去除 `simulated` 与 `observed_at` 的独立文件加载后归入 `operational`（`operational_count=1`, `simulated_count=0`），观察时间显式显示 `观察时间（UTC）：未知` 而非读取时刻；零外联。
4. **实时无凭据模式（普通服务，TI 真实公开来源 + DigiKey/Keepa 未配置）**：环境变量无任何 API 密钥；传输边界明确记到 `transport_hosts=["www.ti.com"]`（`GET /orderable-part-details/legacy/en-us/opn/LM358DR` → `GET /product/LM358/part-details/LM358DR`，不含任何查询密钥），`digikey_transport_count=0`、`keepa_transport_count=0`。TI 返回真实原厂依据（`Texas Instruments` / `LM358DR` / `SOIC (D) | 8` / `2500 件 / LARGE T&R` / `ACTIVE`）；DigiKey 标明未配置并给出人工核验链接 `https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658`（附「不得将网页历史缓存库存当作实时库存」提示）；Keepa 标明未配置；重复查询实体计数 `1 → 1`（`本次新增 0 条`）。

**独立回放演示入口（隔离库，保留 8890 不动）**
- 进程：`PID 97995`（`data/model-probe-lm358dr/replay-demo/server.pid`），端口 `8892`，隔离库 `data/model-probe-lm358dr/replay-demo/workbench.sqlite`
- [数据源面板](http://127.0.0.1:8892/sources)
- [LM358DR 联合探测（TI + DigiKey + Keepa + P2）](http://127.0.0.1:8892/product-sources?platform=probe&market=US&brand=Texas+Instruments&model=LM358DR)
- [负例：仅基础系列名 LM358](http://127.0.0.1:8892/product-sources?platform=probe&market=US&brand=Texas+Instruments&model=LM358)
- [跨标识查询：Keepa ASIN B0SLM35801](http://127.0.0.1:8892/product-sources?platform=keepa&market=US&brand=Texas+Instruments&asin=B0SLM35801)
- [P2 数量证据（simulated）](http://127.0.0.1:8892/product-quantities?data_class=simulated)

### 初见审查（多疑工程师反驳与回应）

1. **「普通服务下把自带 `authorized-samples` 改名冒充真实授权文件，会不会污染运营账本？」** — 不会。两份自带样本顶层显式声明 `"data_class": "simulated"`，`_load_authorized_json` 强制以文件声明为准，改名后在普通服务下界面仍显示「本地模拟样本（simulated）」且 `operational` 账本计数严格为 `0`（已单测与 Web 验收）。
2. **「如果有人配置了 DigiKey Sandbox 凭据，沙盒假库存会不会混进运营数据？」** — 不会。`digikey_use_sandbox=True` 强制设为 `mode="sandbox"`、`data_class="simulated"`、生产状态标「待验（不计入运营）」，且与零外联 `replay` 区分（已单测 `test_digikey_sandbox_is_marked_simulated_and_distinct_from_replay_and_operational`）。
3. **「本机若开了系统代理（如 `127.0.0.1:10808`），传统只拦截非 `127.0.0.1` socket 的审计会不会漏掉外联？」** — 会，因此本轮同时采用「传输边界按目标 `(method, host, path)` 记账 + `urllib.Request` 审计 + 精确测试端口白名单 `socket.connect` + `urllib_fetch` 拦截」四层核对，确保回放与本地文件严格零外联、实时无凭据模式真实看到 `www.ti.com` 且 DigiKey/Keepa 为 0。
4. **「先用型号 `LM358DR` 查到 `B0SLM35801`，再按 ASIN 查同一证据，计数会重复还是归零？」** — 都不会。实体表 `product_probe_evidence` 按 `(data_class, source_id, dedup_sha256)` 幂等去重（总实体不增），查询关联表 `product_probe_evidence_queries` 维护 `(data_class, market, query_key, evidence_id)` 映射，按 ASIN 查询准确返回 `1`。

### 遗留项与限制

- **DigiKey v4 与 Keepa 实时接口生产状态保持「待验」**：本机无生产 OAuth2 凭据与 Keepa 付费订阅密钥，真实带密钥调用仅经官方 Schema + 桩验证；接入正式凭据后需各做一次美国市场只读联调核对真实响应。
- **TI 公开页 HTML 结构依赖**：TI 解析优先用标准 Schema.org JSON-LD，封装与 `OPN=` 载体表依赖当前 TI HTML 结构；若 TI 改版导致 JSON-LD 缺失会返回 `invalid_response` 报错，不会伪造命中。
- **Python 3.14.7 全量 606 项**：Sandbox 修正后已在 3.14.7 复跑全部 269 项受影响测试（OK）；3.14.7 全套 605 项在 Sandbox 修正前已全绿（`final-regress-3.14.log`），其余 337 项未受影响模块未在 3.14.7 上二次重复跑（3.11.15 已在最终树上跑完全套 606 项全绿）。
- **未提交、未推送**：按约定保留工作树改动待 Codex 复核。

**Codex 复核结论**　本机无卖家凭据的首期型号探测通过约定验收。已核对最终型号探测模块指纹、两类证据隔离、按查询键去重、正式 Web 请求收据与 8892 回放入口。最终修订 Python 3.11 全量 606 项通过，Python 3.14 受影响的 269 项通过。DigiKey 和 Keepa 生产数据联验待各自授权，SP-API 账户对账留到后续。
