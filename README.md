# pigsy-scout

内部商机探测与验证工作台。范围与验收见 [V1-ACCEPTANCE.md](V1-ACCEPTANCE.md)，M1 交付记录见 [M1.md](M1.md)，M2 硬规则与验收见 [M2.md](M2.md)。

## 环境

- Python 3.11 及以上，只用标准库。M1.1、M1.2 实测 Python 3.14.7（SQLite 库 3.53.4）。在线采集用标准库 `zoneinfo` 取伦敦时间，需要系统自带的时区数据。
- 以下命令都在仓库根目录运行，配置里的相对路径按当前工作目录解析。

## 配置

以 `configs/replay-real.json` 为例：

```json
{
  "version": "m1.1-replay-1",
  "source": {
    "connector": "find_tender",
    "replay_file": "fixtures/fts-2026-11-30.json"
  },
  "database": "data/fts-real.sqlite"
}
```

| 字段 | 含义 |
|---|---|
| `version` | 配置版本，随每条证据保存 |
| `source.connector` | 来源标识，入池后是证据键的第一部分。目前只有 `find_tender` |
| `source.replay_file` | 回放输入，一个 OCDS 1.1 release package 文件 |
| `database` | SQLite 文件位置，不存在时自动创建 |

缺字段、多字段、空白值或不支持的来源，都会在读写数据库之前报错。

在线采集的配置以 `configs/online-tender.json` 为例。`source` 里用 `api` 代替 `replay_file`，两者必须恰好提供一个，字段不混用：

```json
{
  "version": "m1.2-online-1",
  "source": {
    "connector": "find_tender",
    "api": {
      "stages": "tender",
      "page_size": 4,
      "initial_from": "2026-11-27T08:00:00",
      "max_window_minutes": 480
    }
  },
  "database": "data/fts-online.sqlite"
}
```

| 字段 | 含义 |
|---|---|
| `source.api.stages` | `planning`、`tender`、`award` 之一。接口一次只接受一个阶段，逗号列表返回 0 条 |
| `source.api.page_size` | 每页条数，1–100 |
| `source.api.initial_from` | 没有进度时的 `updatedFrom`，`YYYY-MM-DDTHH:MM:SS`，伦敦时间 |
| `source.api.max_window_minutes` | 一轮窗口的最大宽度，落后的区间分多轮采 |

## 命令

```bash
python3 -m pigsy_scout run       --config CONFIG [--input FILE] [--observed-at T] [--db FILE]  # 回放：读取来源包并入池
python3 -m pigsy_scout run       --config CONFIG [--db FILE] [--from T --to T]                 # 在线：请求一个更新时间窗并入池
python3 -m pigsy_scout list      --config CONFIG [--db FILE]                                   # 待筛选流程列表
python3 -m pigsy_scout show      --config CONFIG OCID [--db FILE] [--raw]                      # 一条流程的当前状态和全部证据
python3 -m pigsy_scout screen    --config CONFIG [--db FILE] [--at T] [--ocid OCID] [--replay] # 按配置执行截止时间硬规则
python3 -m pigsy_scout tasks     --config CONFIG [--db FILE] [--status open|resolved|all] [--ocid OCID]  # 核实任务队列
python3 -m pigsy_scout decisions --config CONFIG [--db FILE] [--ocid OCID]                     # 可追溯的规则决定历史
python3 -m pigsy_scout rank      --config CONFIG [--db FILE] [--at T] [--inputs FILE] [--ocid OCID] [--json]  # 排序（只读）：A 采购 / B 博主，按配置 ranking.model_id；B 不传 --db
python3 -m pigsy_scout validation open|list|show|record --config CONFIG [--db FILE] …   # 人工验证闭环（M3.1），见下文
python3 -m pigsy_scout metrics --config CONFIG --db FILE --at CUTOFF --observation-hours N --quote-deadline-hours N \
         --pooled-from FROM --pooled-to TO --data-class simulated|operational …            # 核心指标复算（M3.2），见下文
```

`--input` 回放指定文件，代替配置里的 `source.replay_file`，只用于回放配置；`--observed-at` 也只用于回放配置，显式固定入池观察时点（带时区 ISO 8601，如 `2026-11-30T03:00:00Z`），使回放夹具复现独立于本机当前日期，省略时取当前 UTC 时间。`--from`/`--to` 只用于在线采集配置：手动指定一个固定窗口（`YYYY-MM-DDTHH:MM:SS`，伦敦时间，两端含端点），宽度不超过 `max_window_minutes`；只入池，不改动进度。`--db` 指定库文件，代替 `database`。`--raw` 附上每条证据入库时的 release JSON。`--at` 指定带时区的 ISO 8601 评估时点（如 `2026-12-11T12:00:00Z`），省略则取当前 UTC 时间；`--replay` 执行纯只读历史回放，不写决定表、不触碰当前核实任务。

退出码：`0` 成功；`1` 是 `show` 或 `screen --ocid` 找不到流程、`validation show` 找不到任务或 `--open-demo` 打不开文件（未捕获的异常也是 `1`，附 traceback）；`2` 是配置、来源包、文件、数据库、在线采集或验证事件错误，例如 `list`、`show`、`screen`、`tasks`、`decisions` 指向不存在的库，或验证事件与已记录事实冲突。`metrics --from-snapshot` 复算结果与快照所存报告不一致时 exit 1；`metrics --save` / `--write-evidence-list` 目标已存在时 exit 2。只有 `run` 与 `validation open` 会新建库文件。

## 入池粒度

- 一个来源加 OCID 是一条采购流程，一个 release ID 是一条公告证据。
- 同一公告重复到达只计一次，保留首次观察时间和当时的配置版本。
- 流程的当前状态取来源时间最新的公告，精确到微秒。重放旧页不会盖掉较新的状态。
- 用旧版本代码生成的库，重新打开时会把“当前状态”的视图定义换成现行规则。定义已经一致时不改库。
- 整批在一个事务内写入，任何一条公告不合规则整批不入池。提交前中断时一行都不留下，重试即重新入池。

## G2 指标回归

在已安装项目 API 依赖的仓库根目录运行 `api/.venv/bin/python tests/g2_gate.py`。需要保存机器可读结果时，追加 `--report` 和一个尚不存在的文件路径。检查使用临时库与合成样例，无需启动工作台或指定运营库。

新版[业务基线](G2-BASELINE.md)覆盖 38 项场景。[联合检查](G2-GATE.md)同时运行指标专项回归。发生差异、缺项、跳过或执行错误时，应先核查业务事实和证据，再决定是否调整预期。历史 12 项差异的判定保留在[原始复核记录](G2-METRIC-REVIEW.md)。

## G3 校准样本人工复核

使用 [G3 复核说明](G3-REVIEW.md) 中的 `summary` 查看本地校准台账的分层进度。交互式 `review` 每次复核一条，独立保存人工判断。样本台账、盲测集和人工结果均不随代码分发。人工复核不会写入商机或买家确认事件。

## 离线回放验收（M1.1）

### 完整真实样本：10 条流程 / 10 条证据

```bash
python3 -m pigsy_scout run --config configs/replay-real.json
python3 -m pigsy_scout run --config configs/replay-real.json     # 原样重跑：新增 0，计数不变
python3 -m pigsy_scout list --config configs/replay-real.json
python3 -m pigsy_scout show --config configs/replay-real.json ocds-h6vhtk-07c5d0
```

### 合成修订与乱序重放：独立测试库

`fixtures/replay/` 里的两批由真实样本派生。第 2 批第 4 位是合成修订 `synthetic-112624-2026-r1`，只用于本节的库。

```bash
rm -f data/fts-synthetic.sqlite                                  # 生成的库文件，删除即从空库开始
python3 -m pigsy_scout run --config configs/replay-synthetic.json                             # 1：9 / 9
python3 -m pigsy_scout run --config configs/replay-synthetic.json --input fixtures/replay/batch-2.json   # 2：10 / 11
python3 -m pigsy_scout show --config configs/replay-synthetic.json ocds-h6vhtk-07c5d0         # 两版金额与证据
python3 -m pigsy_scout run --config configs/replay-synthetic.json --input fixtures/replay/batch-2.json   # 3
python3 -m pigsy_scout run --config configs/replay-synthetic.json --input fixtures/replay/batch-1.json   # 3：10 / 11，金额仍为 181,000
```

### 中断恢复：新库，第 2 批提交前被杀

```bash
rm -f data/fts-synthetic-clean.sqlite data/fts-synthetic-crash.sqlite

# 无中断对照
python3 -m pigsy_scout run --config configs/replay-synthetic.json --db data/fts-synthetic-clean.sqlite
python3 -m pigsy_scout run --config configs/replay-synthetic.json --db data/fts-synthetic-clean.sqlite --input fixtures/replay/batch-2.json

# 第 1 批 → 第 2 批写入后、提交前进程退出（exit=70）→ 仍是 9 / 9 → 重试 → 10 / 11
python3 -m pigsy_scout run --config configs/replay-synthetic.json --db data/fts-synthetic-crash.sqlite
python3 -m tests.crash_on_commit run --config configs/replay-synthetic.json --db data/fts-synthetic-crash.sqlite --input fixtures/replay/batch-2.json; echo "exit=$?"
python3 -m pigsy_scout list --config configs/replay-synthetic.json --db data/fts-synthetic-crash.sqlite | head -n 1
python3 -m pigsy_scout run --config configs/replay-synthetic.json --db data/fts-synthetic-crash.sqlite --input fixtures/replay/batch-2.json

# 两个库逐行对比（不含随钟变化的采集观察时间），输出“一致”即通过
Q="SELECT source,ocid,release_id,release_date,config_version,package_uri,license,buyer_id,buyer_name,tender_id,title,tender_status,amount,currency,tender_period_end,notice_url,raw_json FROM evidence ORDER BY 1,2,3; SELECT source,ocid,release_id,release_date,buyer_name,title,amount,currency,tender_period_end,tender_status,notice_url,evidence_count FROM process_current ORDER BY 1,2;"
diff <(sqlite3 data/fts-synthetic-clean.sqlite "$Q") <(sqlite3 data/fts-synthetic-crash.sqlite "$Q") && echo 一致
```

`tests/crash_on_commit.py` 是合成故障：照常执行命令行，但到提交时进程直接退出。它不是正常运行入口。

## 在线采集（M1.2）

`run` 读到 `source.api` 就请求 Find a Tender 官方接口 `https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages`；解析、入池、列表、详情与回放走同一条路径。

- **窗口**　下界是上一轮完成的上界，没有进度时用 `initial_from`；上界取 `min(当前伦敦时间, 下界 + max_window_minutes)`，取定后整轮不变。两端含端点，接口要求上界严格大于下界；下界不早于当前时间时不发请求。
- **翻页**　跟随响应里的 `links.next`，直到某一页没有 `next`；满页不代表还有下一页。`next` 必须是官方 HTTPS 来源上同一接口、带同一组窗口参数、只多一个 `cursor` 的地址，否则整轮报错。重定向也不能离开该来源。
- **进度**　整个窗口的页全部拿到后，入池与推进上界在同一事务里提交。任何一页失败都退出 2、不写库，上界保持上一次的值，下次从同一下界重新采。下界等于上一轮的上界，边界上的记录会再次到达，由主键去重。
- **隔离**　进度存在库里的 `harvest_progress` 表，按来源、接口、阶段各记一行。阶段不同的配置互不推进对方的上界；回放不读不写这张表。

### 小历史窗口实测

2026-11-27 08:00–16:00（伦敦时间，当时与 UTC 相同）的 tender 阶段恰好是[固定回放样本](fixtures/fts-2026-11-30.json)那 10 条，每页 4 条共 3 页。

```bash
C=configs/online-tender.json

# 固定窗口走完 3 页 → 同一窗口重跑：新增 0，已存在 10
rm -f data/fts-online.sqlite
python3 -m pigsy_scout run --config "$C" --db data/fts-online.sqlite --from 2026-11-27T08:00:00 --to 2026-11-27T16:00:00
python3 -m pigsy_scout run --config "$C" --db data/fts-online.sqlite --from 2026-11-27T08:00:00 --to 2026-11-27T16:00:00

# 入池的 10 条与回放样本是同一批：两份 (ocid, release_id) 列表逐行一致
diff <(sqlite3 data/fts-online.sqlite "SELECT ocid||' '||release_id FROM evidence ORDER BY 1") \
     <(python3 -c "import json; print('\n'.join(sorted(r['ocid']+' '+r['id'] for r in json.load(open('fixtures/fts-2026-11-30.json'))['releases'])))") && echo 一致

# 边界重叠：两个窗口共用 12:58:27，公告 112584-2026 两次到达，只计一次 → 10 / 10
rm -f data/fts-online-overlap.sqlite
python3 -m pigsy_scout run --config "$C" --db data/fts-online-overlap.sqlite --from 2026-11-27T08:00:00 --to 2026-11-27T12:58:27
python3 -m pigsy_scout run --config "$C" --db data/fts-online-overlap.sqlite --from 2026-11-27T12:58:27 --to 2026-11-27T16:00:00

# 增量：不指定窗口。第 1 轮 [08:00, 16:00]，上界推进到 16:00；第 2 轮从 16:00 起，再推进 8 小时
rm -f data/fts-online-incremental.sqlite
python3 -m pigsy_scout run --config "$C" --db data/fts-online-incremental.sqlite
python3 -m pigsy_scout run --config "$C" --db data/fts-online-incremental.sqlite
```

### 模拟第 2 页失败与重启

`tests/online_faults.py` 是合成故障与离线供给工具，不是正常运行入口。`--fail-page 2` 让第 2 个请求在发出前直接报 HTTP 503；`--pages FILE` 用准备好的页响应代替网络；`--crash-on-commit` 在提交前退出进程（退出码 70）。

`configs/online-tender-narrow.json` 与上面的配置是同一筛选范围，只是把窗口上限改成 290 分钟，同一天分两轮采：第 1 轮 `[08:00:00, 12:50:00]` 采到 4 条，第 2 轮 `[12:50:00, 17:40:00]` 两页 6 条。让失败落在已有上界的第 2 轮：

```bash
N=configs/online-tender-narrow.json

# 无失败对照：两轮依次完成 → 10 / 10，上界 17:40:00
rm -f data/fts-online-control.sqlite data/fts-online-restart.sqlite
python3 -m pigsy_scout run --config "$N" --db data/fts-online-control.sqlite
python3 -m pigsy_scout run --config "$N" --db data/fts-online-control.sqlite

# 第 1 轮成功：4 条，上界 12:50:00 → 第 2 轮第 2 页失败（exit=2），仍是 4 / 4 → 重启：第 2 轮两页 6 条 → 10 / 10
python3 -m pigsy_scout run --config "$N" --db data/fts-online-restart.sqlite
python3 -m tests.online_faults --fail-page 2 run --config "$N" --db data/fts-online-restart.sqlite; echo "exit=$?"
python3 -m pigsy_scout list --config "$N" --db data/fts-online-restart.sqlite | head -n 1
python3 -m pigsy_scout run --config "$N" --db data/fts-online-restart.sqlite

# 逐行对比（不含随钟变化的采集观察时间与完成时间），两段都输出“一致”即通过
Q="SELECT source,ocid,release_id,release_date,config_version,package_uri,license,buyer_id,buyer_name,tender_id,title,tender_status,amount,currency,tender_period_end,notice_url,raw_json FROM evidence ORDER BY 1,2,3;"
P="SELECT connector,api,stages,updated_to,config_version FROM harvest_progress ORDER BY 1,2,3;"
diff <(sqlite3 data/fts-online-control.sqlite "$Q") <(sqlite3 data/fts-online-restart.sqlite "$Q") && echo 一致
diff <(sqlite3 data/fts-online-control.sqlite "$P") <(sqlite3 data/fts-online-restart.sqlite "$P") && echo 一致
```

## 硬规则筛选（M2.1）

在配置顶层增加可选的 `screening` 段启用筛选规则（见 `configs/screen-deadline.json`）；不带 `screening` 的 M1 旧配置可继续用于 `run`、`list`、`show`、`tasks`、`decisions`。

- 规则 `tender_deadline` 按采购轮次（`tender.id`）和标段（`tender.lots[].id`，未分标为整包）独立评估；“截至评估时点已知”严格要求 `observed_at <= evaluated_at` 且 `release_date <= evaluated_at`，当时尚未入池的补录或更正（即便 `release_date` 更早）不会污染历史回放。
- 评估时点早于截止时间为 `pass`（通过）；达到明确截止时刻或已过期为 `reject`（淘汰本轮投标，不关闭其他标段或后续轮次）；日精度或缺少时区落入不确定区间、缺失或被更正删除截止时间、适用范围不明、同时间证据冲突均进入 `verify`（待核实）并幂等派发一条开放核实任务。
- 筛选结果写入 `rule_decisions`（只追加，保留历史决定）并同步 `verification_tasks`（同范围与规则至多一条未关闭任务）。这两张表只在首次非只读筛选写入时创建，不影响 M1 只读命令。
- 历史回放（显式 `--replay`，或评估时点早于库中该流程已有证据的 `observed_at`/`release_date` 或该范围最新现行决定）既不使用未来/未入池证据，也不写入 `rule_decisions`、不覆盖当前核实任务。

```bash
DB=$(mktemp -t pigsy-m2).sqlite
C=configs/screen-deadline.json

python3 -m pigsy_scout run       --config "$C" --db "$DB" --observed-at 2026-11-30T03:00:00Z  # 固定回放观察时点
python3 -m pigsy_scout screen    --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z
python3 -m pigsy_scout screen    --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z           # 重跑：新增 0，不重复派发任务
python3 -m pigsy_scout tasks     --config "$C" --db "$DB"
python3 -m pigsy_scout run       --config "$C" --db "$DB" --input fixtures/m2/simulated-amendment-112512.json --observed-at 2026-12-11T15:00:00Z  # 模拟晚到补录（发布日 12-01，15:00 才入池）
python3 -m pigsy_scout screen    --config "$C" --db "$DB" --at 2026-12-11T15:05:00Z --ocid ocds-h6vhtk-07c58a
python3 -m pigsy_scout decisions --config "$C" --db "$DB" --ocid ocds-h6vhtk-07c58a           # 追溯两次决定
python3 -m pigsy_scout tasks     --config "$C" --db "$DB" --status all                       # 原任务已关闭
python3 -m pigsy_scout screen    --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z --ocid ocds-h6vhtk-07c58a  # 历史回放：排除 15:00 补录，不污染决定与任务
rm -f "$DB"
```

## 采购排序（M2.2，仅路径 A）

配置顶层可选 `ranking` 段（见 `configs/rank-procurement.json`）声明粗排四维权重、供给适配类别映射、粗排阈值与默认输入文件；仍须包含启用的 `tender_deadline` 筛选规则。

- `rank` 是只读命令：对输入文件里每个候选声明的 (OCID, 轮次, 标段)，在评估时点复用 M2.1 截止时间规则重算门禁，只有 `pass` 可进入推荐；过期、待核实、范围不符或库中无证据一律拦下。不写 `rule_decisions`、不触碰核实任务。
- 粗排四维（0–1 分）：需求强度（买家数量已知 0.5 + 买家明确请求 0.5）、付款方可识别性（来自截至评估时点最新的入池证据 buyer 字段：id+name=1.0，仅其一=0.6，缺失=0.0）、国内供给适配（按配置 `supply_fit_scores` 类别映射）、核实成本（`max(0, 1 - 工时/20)`，未知按中性 0.5）。加权分 = Σ w·s / Σ w。
- 净收益模型 `procurement_batch@1.0.0`（整批、同币种）：买家数量只取自 `demand.buyer_quantity`（单一可信来源）；供应方 MOQ 是独立必填输入，未知 MOQ 不得视为已满足（列入待补项）。采购量缺省 `max(买家量, MOQ)`；采购量低于买家量（不足以履约）或低于 MOQ（违反起订约束）时状态为 `infeasible`，不可作为可估算整批候选。可售 = `min(买家量, 采购量)`，未售余量不计收入。成本 = 采购与运费（按采购量）+ 包装（按可售量）+ 税费（按收入）+ 打样 + 人工（工时×时薪）+ 其他固定。净收益区间取售价低/高 × 运费高/低组合；ROI = 净收益 ÷ 峰值现金占用（假设全部现金成本先于回款支付），峰值现金非正时 ROI 无定义，不按 0 参与排序。缺任何关键成本只列待补项；粗排不过阈值的候选不精算。
- 运营输入必须来自显式声明 `data_class` 的输入文件：`simulated`（验收夹具）或 `operational`（运营录入），输出保留原类别。每个节带 `basis`（reported/historical/tentative）与 `source` 出处；`procurement` 可用 `item_basis`/`item_source` 按键覆盖，价、运费、MOQ 等可各有出处。数值键的 null 一律按“待补”处理，例外只有三类：`purchase_quantity`（缺省 = `max(买家量, MOQ)`）；区间端点 `sell_price_low/high`、`freight_low/high`（回退到点估计，区间在该侧退化为点）；`estimated_hours`（未知，核实成本按中性 0.5）。`other_fixed_cost` 显式 null 表示“额外费用未知”，列入待补、不按 0 计；确无此项须显式填 `0`（键完全缺省仍按 0 计）。买家数量只以 `demand.buyer_quantity` 为准，`procurement` 里重复给出且不一致时整个文件报错。非法输入（NaN/无穷、区间反转、0–1 以外的税率、缺 `explicit_request`、`estimated_hours` 错型或负数、`category` 非字符串、配置权重非有限或四维之和溢出、有限输入相乘溢出）一律 exit 2 的结构化错误，无 traceback，不输出 NaN/Inf。可信度按 10 个关键输入逐项 basis 的暂定计数分档（0→高、1–3→中、>3→低）。真实公告预算（`tender.value.amount`）仅作背景，绝不自动充当收入或成本。`--json` 输出含配置版本、输入文件 sha256、评估时点与逐项数字，可从配置、证据与输入复算，且不含墙钟时间（同输入重跑逐字节一致）。

```bash
TMP=$(mktemp -d); DB="$TMP/m22.sqlite"; C=configs/rank-procurement.json
python3 -m pigsy_scout run  --config "$C" --db "$DB" --observed-at 2026-11-30T03:00:00Z
python3 -m pigsy_scout rank --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z            # 终端报告
python3 -m pigsy_scout rank --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z --json     # 可复算 JSON
python3 -m pigsy_scout rank --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z --json \
  --inputs fixtures/m2/simulated-procurement-freight-up.json                              # 敏感性：A 运费 4→8，A/B 排序对调
python3 -m pigsy_scout rank --config "$C" --db "$DB" --at 2026-12-11T12:00:00Z --json \
  --inputs fixtures/m2/simulated-procurement-moq-up.json                                  # 敏感性：A 的 MOQ 100→260，出现 60 件未售余量、净收益转负
rm -rf "$TMP"
```

## 博主定制产品排序（M2.3，路径 B）

同一 `rank` 入口按配置 `ranking.model_id` 选模型：`procurement_batch@1.0.0` 为路径 A，`creator_product@1.0.0` 为路径 B（见 `configs/rank-creator.json`，粗排权重、`supply_fit_scores`、`coarse_pass_min` 与 A 共用同一套配置项）。B 的输入文件由运营提供并授权，逐项带 `basis` / `source` / `evidence_ref`；**不读取招标证据库**：`rank` 对 B 不打开数据库，候选也不声明 OCID，传 `--ocid` 会报错。B 配置用**仅供 `rank` 的运营文件来源** `source: {"connector": "operator", "operator_file": "…"}`：该文件即默认输入（`ranking.inputs` 可省略），不声明 `database` 与 `screening`，也没有公告来源。对它执行 `run` / `list` / `show` / `screen` / `tasks` / `decisions`，或给 `rank` 传 `--db`，都明确报错（exit 2）。`operator_file` 只能配 `creator_product` 模型；`procurement_batch` 仍须 `replay_file` 或 `api` 来源与 `database`，A 配置未变。

- 门禁（`creator_signal_authorization@1.0.0`，只读）看 `authorization`：`signal_collection_usage`（能否采集使用该博主的受众信号）或 `commercial_use`（能否用于本次商业评估）任一 `forbidden` → **禁止，阻断**，不精算、不进任何推荐组；任一 `unknown`，或授权依据 `basis` 为 `tentative` → **待核实**；两者都 `allowed` 且依据非暂定才通过。门禁未通过时 `stage` 为 `blocked` / `verify`，`next_step` 只写停止或核实（不做 Demo、不询价），不精算。
- 需求证据：截至评估时点**既没有已观察到的受众信号、也没有博主确认（暂定记录不算）**的候选，即使仅凭身份与供给适配过了粗排线，也不精算、不估算、不建议做 Demo：`no_demand_evidence: true`、`stage: no_demand`，`next_step` 提示补信号，终端归入“未进入推荐”。有非暂定博主确认时零信号也可估算并走询价。
- 阶段：`commitment.spec_confirmed` 与 `purchase_intent_confirmed` 都为真、且 `commitment.basis` 不是 `tentative`（暂定记录不能称为博主已确认）→ `inquiry`（博主已明确规格与采购意愿，可进入询价）；否则 → `demo`（待验证：估算只作为“是否制作 Demo”的参考，下一步是生成展示方案或效果图任务并留存反馈）。阶段不改变数字与排序。
- 信号时间边界：每条受众信号必须带 `observed_at`（带时区的 ISO 8601 时间或 `YYYY-MM-DD`，日精度按当天 23:59:59Z 最晚时刻计），只计入不晚于 `--at` 评估时点的条目；晚于评估时点的列入 `signals_not_counted`，不进信号数与需求强度。时间无法解析或无时区是 exit 2 的输入错误。结果顶部 `signal_time_boundary` 记录该快照适用边界。
- 首批模型 `creator_product@1.0.0`（同币种）：**收入 = 交付量 × `creator_price_per_unit`（我们向博主销售的单价）**，`product` 节拒绝一切未知键，粉丝零售价无法混入。首批数量 `creator_quantity` 与 `supplier_moq` 分开声明，生产量缺省 `max(首批数量, MOQ)`，低于首批数量或 MOQ 为 `infeasible`，余量不计收入。成本 = 生产 × `unit_production_cost` + 交付 × `fulfillment_per_unit`（包装与物流履约）+ 税（按收入）+ `design_cost` + `sampling_cost` + 人工（`ops_labor_hours` × `labor_hourly_rate`）+ `other_fixed_cost`。净收益区间取博主价低/高 × 履约高/低；ROI = 净收益 ÷ 首批峰值现金（假设全部现金成本先于回款），峰值现金非正时 ROI 无定义、不按 0 参与排序。回款假设取 `payment`（`collection_days` 交付后回款天数、`terms` 条件原文），只随结果输出，不改变峰值现金。缺任何关键成本只列待补项（`other_fixed_cost` 缺省或 null 都是待补，确无此项须显式填 0）；粗排不过阈值不精算。
- 补货是独立可选情景 `restock`：`enabled` 为真时净收益 = 收入 −（单件生产 + 包装物流履约 + 税费 + 跟单人工），**不重复设计、打样等一次性成本**，数量低于 MOQ 为 `infeasible`；补货的税费（`tax_rate` 按补货收入）、包装物流履约与跟单人工（`ops_labor_hours` × `labor_hourly_rate`）在补货批仍会发生，必须一并给出（可用 `item_basis` / `item_source` 键级覆盖），缺任一项补货 `pending_inputs`，不影响首批数字与排序。合并口径（`with_restock`）是保守假设：补货资金单独占用，合并峰值 = 首批峰值 + 补货变动成本。排序只用首批 ROI。
- 可信度按 12 个关键输入（11 个 `product` 键 + `payment.collection_days`）逐项 basis 的暂定计数分档（0→高、1–3→中、>3→低）。非法输入（NaN/无穷、负数或零的首批数量/价格、区间反转、0–1 以外的税率、非正整数信号数、缺失或无法解析的信号 `observed_at`、负的回款天数、未知键、未知 `model_id`、把 A 夹具喂给 B 或反之）一律 exit 2 的结构化错误，无 traceback。

```bash
C=configs/rank-creator.json                                      # operator_file 配置：没有数据库
python3 -m pigsy_scout run  --config "$C"                         # exit 2：说明该配置只供 rank 使用
python3 -m pigsy_scout rank --config "$C" --at 2026-12-11T12:00:00Z            # 终端报告（-no-signal-f 提示补信号）
python3 -m pigsy_scout rank --config "$C" --at 2026-12-11T12:00:00Z --json     # 可复算 JSON
python3 -m pigsy_scout rank --config "$C" --at 2026-12-11T12:00:00Z --json \
  --inputs fixtures/m2/simulated-creator-fulfillment-up.json       # 敏感性：A 履约 4→8，A/B 排序对调
python3 -m pigsy_scout rank --config "$C" --at 2026-12-11T12:00:00Z --json \
  --inputs fixtures/m2/simulated-creator-quantity-up.json           # 敏感性：A 首批 300→600
python3 -m pigsy_scout rank --config "$C" --at 2026-12-11T12:00:00Z --json \
  --inputs fixtures/m2/simulated-creator-restock.json               # 补货开启：首批数字与排序不变
```

`fixtures/m2/simulated-creator-*.json` 全部标明 `simulated`：博主、受众信号、授权记录与成本均为构造的验收夹具，不对应真实博主或供应商。

## 人工验证闭环（M3.1）

入口是 `validation` 子命令，配置需带 `validation` 段（`quote_deadline_hours`：报价时限，从买家确认时刻起算）并以 `ranking` 段为前提。两份配置：`configs/validate-procurement.json`（路径 A）与 `configs/validate-creator.json`（路径 B；自 M3.1 起 operator_file 配置**只有在声明 `validation` 段时**才允许带 `database`，否则仍须用 `--db` 指定）。

```bash
C=configs/validate-procurement.json; DB=/tmp/m3.sqlite
python3 -m pigsy_scout run --config $C --db "$DB" --observed-at 2026-11-30T03:00:00Z
python3 -m pigsy_scout validation open   --config $C --db "$DB" --candidate sim-road-marking-a \
         --owner 张三 --question "供应商能否报出覆盖 200 件的有效价" --due 2026-12-20T12:00:00Z --at 2026-12-11T12:00:00Z
python3 -m pigsy_scout validation record --config $C --db "$DB" --task 1 --file fixtures/m3/a1-confirm.json
python3 -m pigsy_scout validation record --config $C --db "$DB" --task 1 --file fixtures/m3/a1-quote.json
python3 -m pigsy_scout validation list   --config $C --db "$DB" --status all --at 2026-12-21T00:00:00Z
python3 -m pigsy_scout validation show   --config $C --db "$DB" --task 1 [--open-demo] [--json]
```

- **谁能开任务**：`open` 复用 `rank` 的门禁与粗排，只对门禁 `pass` 且粗排通过的候选建任务；A 的硬规则淘汰/待核实、B 的授权禁止/待核实/无需求证据一律 exit 2。缺供应商报价（成本待补）的候选允许先询价。分支沿用 M2：A 为询价，B 按 `stage` 取 Demo 或询价。任务保存候选来源、输入文件 sha256、配置/规则/模型版本、门禁证据、负责人、关键疑问、期限和数据性质。去重键是（数据性质, 候选范围, 分支），范围键是逐项转义的 JSON 数组：A 为 `["tender", connector, ocid, 轮次, 标段]`（与候选 ID 写法无关），B 为 `["creator", platform, creator_id, candidate_id]`（同一博主的不同需求是不同候选）；同一键已有未关闭任务时重复 `open` 返回它，已有办结任务时 exit 2，**不悄悄再建**。
- **事件**（`record --file`，JSON；每个事件带唯一 `event_id`、`data_class`、`at`、`by`、`role`、`evidence_ref`）：`buyer_confirmation`（买家/采购负责人；组织、规格、数量。`organization` 须与候选的付款方/博主身份一致——A 取自入池证据的 `buyer.name` / `buyer.id`，B 取输入文件的 handle / `creator_id`，去空白、不区分大小写；确认前的 `reject` 同样核对）、`quote`（供应商；规格、数量或范围、单价、币种、交付条款；缺项照记但判无效。固定单量须**等于**确认量，明确给出范围的须覆盖确认量——数量更大的整批报价不算有效）；`moq` 高于确认量、或 `valid_until`（须带时区且晚于报价时刻）在推进时刻已过的报价同样无效，缺省不判、`advance`（买家针对**本任务内有效报价**索样/试单/合同讨论）、`reply`（任何角色，永不计确认或推进；运营发给买家的外联记为 `role=operator` 且带 `recipient`，买家侧回复可带 `organization`，两者都须是该候选的付款方/博主——M3.2 据此判断“已联系”）、`reject`、`expire`（须到期限）、`withdraw`（运营淘汰）、`demo`（B：Demo 文件引用，记录时算 sha256，`show --open-demo` 可打开并校验）。
- **状态由事件推导**，终端与 JSON 都可区分：未确认 / 已确认·尚无报价 / 已确认·报价不足 / 仅报价（买家未推进）/ 买家愿推进 / 买家拒绝 / 超时 / 运营淘汰。供应商报价不会自动成为确认或推进，粉丝兴趣只能记 `reply`；按时与超期的报价、推进分别标注。报价时限小时数在建任务时随任务保存（`quote_deadline_hours`），首次确认时用它算出并冻结 `quote_deadline_at`，之后改配置或换一份配置记录确认都不影响本任务；时刻一律按 UTC 时间比较。原始 RFQ 的确认时刻可以早于建任务时刻。
- **拒绝的录入**（exit 2）：角色不符、事件 `data_class` 与任务不一致（模拟与运营不混用）、买家组织与确认方不一致、报价引用不属于本任务或报价无效、推进早于确认或报价、未到期记超时、同 `event_id` 内容不同、任务关闭后再记非 `reply` 事件、重复确认。记事件与关闭任务在同一事务内，提交前中断一行不留。

完整复现脚本、反例清单与结果见 [M3.md](M3.md)。`fixtures/m3/` 下的全部事件与 Demo 文件均为标明 `simulated` 的夹具。

## 核心指标复算（M3.2）

`metrics` 只读地按**入池批次**复算 V1-ACCEPTANCE.md 的两项指标。批次由命令行参数固定，标识是这些参数的指纹；同一库、同一参数重跑结果逐行一致（输出不含墙钟）。

```bash
# 路径 A：批次 = 首次入池在 2026-11-30 当天的线索；观察期 336h；报价时限 72h；报告截止 2026-12-21
python3 -m pigsy_scout metrics --config configs/validate-procurement.json --db /tmp/m3.sqlite \
  --at 2026-12-21T00:00:00Z --observation-hours 336 --quote-deadline-hours 72 \
  --pooled-from 2026-11-30T00:00:00Z --pooled-to 2026-11-30T23:59:59Z --data-class simulated
# 同一条命令加 --json 输出机器 JSON（含逐条线索明细：所属任务、联系/确认事件、每条链的理由）
# 路径 B：线索来自运营文件；批次范围须包含 --pooled-at（文件入池时点），且它不晚于截止
python3 -m pigsy_scout metrics --config configs/validate-creator.json --db /tmp/m3-creator.sqlite \
  --at 2026-12-21T00:00:00Z --observation-hours 72 --quote-deadline-hours 72 \
  --pooled-from 2026-12-10T00:00:00Z --pooled-to 2026-12-10T23:59:59Z --data-class simulated \
  --pooled-at 2026-12-10T00:00:00Z
```

- **线索**＝去重后的“一个潜在买家的一项需求”。A 取入池证据：同一 OCID 跨来源自动归并，不同来源用不同键指向同一需求时用 `--merge FILE`（`[["来源:键", "来源:键"], …]`）显式映射；来源归属跟随最早看到的证据。候选的 `round_id` 与证据的 `tender.id`（采购/轮次号）一致、且 `lot_id` 出现在该公告原文的 `tender.lots[].id`，才算一条标段线索（键 `(OCID, 轮次, 标段)`，首次入池取该标段最早出现的证据），对不上或为 `*` 的并入整包线索 `(OCID, *)`——**错 lot 不会凭空多出分母，不同轮次的同名标段不串线**；已有核对过的标段时，拼错的候选被排除。修订前冻结的快照证据行只有 8 列（按 `tender.id` 认标段、不校验轮次），原样按旧口径复算，结果不变。无人跟进的线索留在分母里。B 的线索是运营文件里的候选。
- **指标一**＝观察期内取得确认的线索 ÷ 观察期已满的线索（观察期自首次入池起算，确认含入池前的原始 RFQ）。另列**已联系中的确认率**。**已联系**＝买家/采购负责人角色的事件，或运营发给买家的外联：`reply` 且 `role=operator` 且带 `recipient`（须是该候选的付款方/博主，记录时核对）；买家侧的普通 `reply` 须带 `organization` 且是付款方才算联系。开任务、供应商报价、粉丝回复、普通 reply 都不算。
- **指标二**与观察期无关：每项需求只有**一个总报价期限**＝首次可见的合格确认 + 批次冻结的小时数，重复确认或新任务不推迟分母、不重启期限。每条任务各自成链（本任务的确认→报价→推进），不借用别的任务；另一任务的完整合格链落在原期限内同样算成功。分桶：限时有效报价且推进 / 超期推进（单列）/ 只有报价 / 无有效报价（无报价、报价无效或不足、报价超期）。时限未满的线索单列，不进分母。
- **截止同时看两种时刻**：事件 `at` 与 `recorded_at`、证据 `release_date` 与 `observed_at` 任一晚于截止就不进入本批；截止之后才打开的验证任务也不属于本批。
- **数据性质不混算**：任务与事件按 `--data-class` 过滤，输入文件的 `data_class` 须一致。入池证据没有数据性质列：`simulated` 批次把可见证据整批当作模拟材料；`operational` 批次必须提供 `--evidence-list FILE`（`{"data_class", "evidence": [{"source","ocid","release_id","raw_sha256"}]}`，逐条与库内公告原文核对，不符即拒绝）。`--write-evidence-list FILE` 可写出草稿供操作人核对、删改。
- **冻结与复算**：`--save FILE` 把清单（证据、任务、事件、候选）、批次参数与报告冻结为快照，只用新建、不覆盖（目标已存在 exit 2）；之后晚补数据、改输入文件或改配置，`--from-snapshot FILE` 都只用快照内容复算，与所存报告不一致时 exit 1。
- `--source` / `--config-version` 只统计归属到该来源 / 首次入池时配置版本为此的线索；报表按来源与配置版本分组。

```bash
# 冻结批次快照（目标已存在则拒绝，不会截断数据库、输入文件或旧快照）；之后只用快照复算，不读库
python3 -m pigsy_scout metrics --config configs/validate-procurement.json --db /tmp/m3.sqlite \
  --at 2026-12-21T00:00:00Z --observation-hours 336 --quote-deadline-hours 72 \
  --pooled-from 2026-11-30T00:00:00Z --pooled-to 2026-11-30T23:59:59Z --data-class simulated \
  --save /tmp/m3-batch-2026-11-30.json
python3 -m pigsy_scout metrics --config configs/validate-procurement.json \
  --from-snapshot /tmp/m3-batch-2026-11-30.json
# 运营批次：先写白名单草稿（操作人核对、删改并把 data_class 改为 operational），再逐条核对后复算
python3 -m pigsy_scout metrics --config configs/validate-procurement.json --db /tmp/m3.sqlite \
  --at 2026-12-21T00:00:00Z --observation-hours 336 --quote-deadline-hours 72 \
  --pooled-from 2026-11-30T00:00:00Z --pooled-to 2026-11-30T23:59:59Z --data-class simulated \
  --write-evidence-list /tmp/ops-evidence-draft.json
python3 -m pigsy_scout metrics --config configs/validate-procurement.json --db /tmp/m3.sqlite \
  --at 2026-12-21T00:00:00Z --observation-hours 336 --quote-deadline-hours 72 \
  --pooled-from 2026-11-30T00:00:00Z --pooled-to 2026-11-30T23:59:59Z --data-class operational \
  --inputs /tmp/ops-inputs.json --evidence-list /tmp/ops-evidence.json
```

## 自动测试

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

覆盖 M1.1、M1.2、M2.1、M2.2、M2.3、M3.1 与 M3.2 的上述步骤。M3.2（`tests/test_metrics.py`）经正常 CLI 在临时库复算 100/10/5/2 样例，并覆盖：观察期未满与零分母、指标二独立于观察期、唯一总报价期限下的多任务链（不漏计、不借用）、多次报价只计一次、确认/报价/推进恰好落在端点、晚记录与未来时刻事件、真实时钟下冻结后晚补事件不改报告、截止后打开的任务、标段首次出现时刻与拼错 lot（与候选顺序无关）、入池时间窗口筛选、跨来源自动归并与 `--merge` 显式映射及稳定归属、运营任务不混入模拟批次、`operational` 批次必须提供逐条核对的白名单（hash 不符或条目不在库中被拒）、快照冻结后晚补数据/改输入文件/改配置仍可复算、已有文件不被覆盖、坏快照 exit 2、只读不建表、B 路径的 `--pooled-at` 规则。数据库建在临时目录；在线用例把录制样本切成页响应代替网络，不访问来源。
