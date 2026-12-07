# UI 2.0 · M0–M2

先读 AGENTS.md、V1-ACCEPTANCE.md、UI2-REVIEW.md。项目 /Volumes/ExternalSD/projects/pigsy-scout，ZCode GLM-5.4 低。各阶段只追加本记录，写明设置、修订指纹、命令、证据、跳过及限制。按 find-docs 核实版本敏感行为，依赖锁定，使用官方包源。只使用隔离库和模拟/录制数据，禁止访问外部业务接口、改运营库或停已有服务。280k 前交接。

## M0 · A1/A2/A3
基线 7fa04b5。核对 data/ui2-b 的 freeze/after、.gitignore 指纹和 3.11、3.14 各 999 项通过。仅提交上轮已验收的 .gitignore、8 个 pigsy_scout 改动、4 个既有测试、tests/offline_guard.py、tests/test_offline_guard.py、tests/test_youtube_shared_rate_limit.py、UI2-REVIEW.md。保留 prototype、WEB-PLAN.md、本文件及运营数据不提交。不推送。后续 M1/M2 不提交。

## M1 · A1/A5/A6
只写 frontend/ 和本记录。React TS strict、Vite、shadcn/ui 源码组件、Tailwind、Lucide、React Router、TanStack Query/Table。保留许可和 lockfile。/app/ 工作概览、/app/opportunities 商机列表，七项可折叠侧栏分核心流转、资产交付、洞察配置，浅灰白底、深绿高亮、小野猪。保留旧工作台入口。其余模块给出原入口或明确未开放。参考 prototype/ui2，首屏优先任务、来源健康、可下钻指标及分支漏斗。紧凑/标准表格、搜索、业务类型及状态筛选、排序、分页、详情抽屉。移动优先任务无横滑。此轮模拟数据统一驱动，明确标识，禁止假实时报表。键盘焦点、加载/空/错误/重试。M2 就绪后 openapi-typescript 从契约生成类型，接通健康和契约样例，服务失败不得静默用样例替代。验证 build/typecheck、Vitest、浏览器深链刷新/下钻/筛选/移动布局/控制台，存截图。

## M2 · A1/A2/A3/A6
只写 Python、API 依赖与测试、api/openapi.json 和本记录。可选 FastAPI + Pydantic，独立本地入口仅监听回环，原 python -m pigsy_scout web 保持可用。新入口同源提供 frontend/dist 的 /app/* 深链，静态缺失、路径穿越与 API 404 不回退 HTML。旧版链接指向配置的本机旧入口，不另启第二写库。只读，无真实采集、无密钥输出。导出可重复 OpenAPI，先落契约通知前端。使用独立依赖环境，不改变旧入口依赖。M3 再接真实指标。
- GET /api/v1/health 返回 {status:"ok",version:"v1",legacy_url:string}。
- GET /api/v1/overview 和 /api/v1/opportunities 必须显式 mode=demo，仅合成数据。成功 {data:...,meta:{mode:"demo",as_of:UTC ISO字符串}}。overview.data 为 {active_scouts,total_scouts,active_count,new_today,pending_count,sources:[{name,status}],tasks:[{id,title,due_date,status}],funnel:{entered,passed,pending,rejected,verified}}，task.id 对应商机 id。
- opportunities.data 为 {items:[{id,title,path_type:"procurement"|"creator",status:"pending"|"passed"|"rejected"|"verified",created_at,summary}],total,page,page_size}。q、path_type、status、today_only、active_only 可选，page 从1开始，page_size 1–100 默认20，sort=created_at|title，order=asc|desc，稳定次排序 id。active 排除 rejected，passed 漏斗含 verified，today 按北京时间。至少 24 条共用样例。错误 {error:{code,message,request_id}}，含 404/422。验收越界、未知枚举、排序分页、汇总一致、未授权模式、静态隔离、原 Web 并存、离线全量回归。前端生成类型和真实 HTTP 联调验证由 M1 负责。

### M0 · 交付记录（ZCode，2026-12-07）

**设置**　路径 `/Volumes/ExternalSD/projects/pigsy-scout`，分支 `main`，基线 `7fa04b5`。ZCode GLM-5.4，思考强度低（会话内无法读取核实，确信度：中）。未推送。

**提交前核对（引用上轮证据，本轮未重跑测试）**
- `cmp data/ui2-b/fingerprint-freeze.txt data/ui2-b/fingerprint-after.txt`：exit 0，逐字节相同。
- `shasum -a 256 -c data/ui2-b/fingerprint-freeze.txt --quiet`（对当前工作区）：exit 0，170 个文件与冻结修订一致。
- `.gitignore`：`shasum -a 256 -c data/ui2-b/gitignore-fingerprint.txt --quiet` exit 0，指纹 `964248b685e0a7e2`，与 B 记录一致。
- 全量日志：`full-3.14.log` 为 `Ran 999 tests in 637.968s` / `OK`，`full-3.11.log` 为 `Ran 999 tests in 679.246s` / `OK`，两个 `.exit` 文件均为 0。
- 提交范围内的文件与冻结清单的关系：`pigsy_scout/`、`tests/`、`configs/`、`fixtures/` 下工作区差异恰为交付单所列文件，无清单外改动，因此提交内容等于已验收修订。`UI2-REVIEW.md` 不在指纹清单内，只核对了它是当前工作区版本（确信度：中）。

**实际改动**　本地提交 `a9670d7`，17 个文件（`.gitignore` 1、`pigsy_scout` 8、既有测试 4、新增测试与保护 3、`UI2-REVIEW.md` 1），`git show --stat HEAD` 为 `17 files changed, 892 insertions(+), 33 deletions(-)`。

**保留未提交**　`WEB-PLAN.md`、`UI2-MIGRATION.md`、`prototype/`、`design/*.png`、`manifest-now.txt` 及 `data/` 下运营数据。`git diff --cached --name-only | wc -l` 为 0。

**验证命令与返回值**
- `git diff --cached --name-status`：与交付单路径逐一对应，无多无少。
- `git status -sb`：`## main...origin/main [ahead 2]`，即基线 `7fa04b5` 与本次 `a9670d7` 均未推送（基线本就未推送，本次未改变）。

**跳过**　未重跑 999 项全量。理由：交付单要求的是核对 freeze/after 指纹，当前工作区与冻结修订逐文件一致，属同一修订。

**初见审查**　*「指纹清单不含 `UI2-REVIEW.md`，怎么保证提交的是验收过的那份？」* 该文件是记录本身，Codex 终审写在其末尾；提交版本含终审段落。无哈希可比对，确信度中，请复核 `git show HEAD:UI2-REVIEW.md` 末节。

**遗留**　B 记录第 8 节的 6 项剩余风险未变。M1 / M2 按交付单不提交。

### Codex 复核 · M0 通过，M1/M2 已启动

核对 a9670d7 的 17 个路径和提交内 UI2-REVIEW.md 终审段，范围一致，沿用冻结修订的双版本测试证据，未推送。M1、M2 已分别在上述项目的 ZCode GLM-5.4 低强度会话启动，待核对同版 OpenAPI、生成类型、HTTP 联调和离线回归证据。

### M2 交付记录 · ZCode GLM-5.4 · 只读 API（未提交、未推送）

**设置**。项目 `/Volumes/ExternalSD/projects/pigsy-scout`，ZCode，模型 GLM-5.4，思考强度低。开工时 HEAD 为 `7fa04b5`，等 M0 提交为 `a9670d7` 后才写 Python。只新增 `api/` 目录和本段；已跟踪文件零改动（`WEB-PLAN.md` 的修改在本阶段之前已存在）。未提交、未推送，`origin/main` 仍在 `c1403cf`。

**完成标准**。`api/openapi.json` 连续导出逐字节一致且与服务返回一致；三个契约接口的成功、422/404 响应符合 M2 段；API 测试与旧入口离线全量回归 exit 0；本机回环地址可联调。

**本机联调地址**（保留运行，PID 81233，只监听 127.0.0.1）
- 启动：`uv run --frozen --project api python -m api --port 8802 [--legacy-url http://127.0.0.1:8800]`，环境变量 `PIGSY_UI2_LEGACY_URL` 可覆盖旧入口地址。启动日志 `data/ui2-m2/server-8802.log`。
- 页面入口 `http://127.0.0.1:8802/app`；接口 `/api/v1/health`、`/api/v1/overview?mode=demo`、`/api/v1/opportunities?mode=demo`；契约 `GET /openapi.json`。
- 契约文件 [api/openapi.json](api/openapi.json)：15562 字节，sha256 `b042a56e6e957b772e0479ab29ac57121b0655b3c29141d732f66ed4724939c9`，OpenAPI 3.1.0，3 个路径。重新导出 `python -m api.export_openapi`，只比对加 `--check`（不一致退出 1）。

**实际改动**（`api/`，共 15 个文件，逐文件 sha256 见 `data/ui2-m2/fingerprint-final.txt`，清单总指纹 `8c89f2a7aef25626375441be40ecac946dd45f87ae1295d8a4b3bd518ba16e91`）
- `pyproject.toml`、`uv.lock`、`.python-version`、`.gitignore`：独立 uv 环境，Python 3.11.15，仅官方 PyPI（锁内 registry 全为 `https://pypi.org/simple`）。直接依赖锁定 fastapi 0.165.2、pydantic 2.14.4、starlette 1.10.0、uvicorn 0.55.0，传递依赖 10 个。旧入口依赖未变。`.venv/` 与 `__pycache__/` 已排除。
- `demo.py`：30 条人工构造样例、5 个流程、3 个来源，纯函数查询与汇总。不读任何数据库、配置或外部来源；`api/*.py` 中无 sqlite、无网络客户端。
- `app.py`：FastAPI 应用、错误形状、静态路由。`__main__.py`：本地入口与旧入口地址校验。`export_openapi.py`：契约导出。
- `tests/`：`test_demo.py`、`test_app.py`、`test_openapi.py` 与 `support.py`（线程内真实 uvicorn + 标准库原始 HTTP）。

**契约口径**（Codex 已同意：422、冻结日、状态值）
- `mode` 缺失或非 `demo` → 422 `invalid_parameter`；契约中 `mode`、`status`、`version` 为常量，枚举参数带 `enum`。
- `as_of` 冻结为 `2026-12-07T02:00:00Z`，`today` 指其所在北京自然日（UTC 16:00 分界）。
- `sources.status`：ok / degraded / error。`tasks.status`：open / in_progress / done，由商机派生，淘汰的商机不派任务。
- 主排序键相同时一律按 id 升序（样例 019、020 入池时间与标题都相同，用于核对）。越界页返回空 items，total 与 page 原样回显。
- 静态规则（前端 base=/app/）：`/app/<文件>` 对应 `dist/<文件>`；`/app/assets/` 下不存在的路径、以及带扩展名却不存在的路径返回 JSON 404；其余 `/app/<路径>` 作为深链返回 index.html。`dist` 内文件不在 `/app/` 以外提供。dist 缺失时 `/app/*` 返回 404 `static_missing`。`..`、空字节、指向 dist 外的符号链接一律 404。
- 旧入口地址必须是 `http(s)://<回环 IP 字面量>:<端口>`，否则启动即退出码 2；`127.example.org`、`localhost`、无端口、端口 0 或 70000 均被拒。

**验证**（全部为最终修订上执行；数据源仅合成数据、录制回放样本）
| 检查 | 命令 | 结果 |
|---|---|---|
| API 测试（离线保护） | `uv run --frozen --project api python -W error::ResourceWarning tests/offline_guard.py discover -s api/tests -t .` | 52 项通过，exit 0，无外联拦截；日志 `data/ui2-m2/api-tests.log` |
| 契约可重复 | `… python -m api.export_openapi` 两次，再 `--check` | 逐字节一致，sha256 同上 |
| 真实进程 HTTP | `bash data/ui2-m2/http-verify.sh http://127.0.0.1:8871` | 35 项通过，exit 0；`http-verify.txt` |
| 真实进程静态 | `bash data/ui2-m2/http-verify-dist.sh http://127.0.0.1:8803`（临时实例，`--dist` 指向仿 Vite 产物） | 18 项通过，exit 0；`http-verify-dist.txt` |
| 坏地址拒绝 | `… python -m api --port 8899 --legacy-url http://127.example.org:8800` | 参数错误，退出 2，未监听 |
| 旧入口并存 | `python3.15 -m pigsy_scout web --port 8871 --replay --workbench-db data/ui2-m2/legacy-coexist-8871.sqlite` 与 8802 同时运行 | 两边 200，新入口不提供 `/scouts`；验证后 8871 已停 |
| 旧入口回归 3.11.15 | `python3.11 -W error::ResourceWarning tests/offline_guard.py discover -s tests` | 999 项通过，exit 0，03:42:26Z–03:52:39Z；`legacy-3.11.log` |
| 旧入口回归 3.14.7 | 同上 | 999 项通过，exit 0，03:52:39Z–04:02:49Z；`legacy-3.14.log` |

**跳过与限制**
- 旧入口回归启动于 Codex 退回修正之前，运行期间 `api/` 文件有后续改动。该套件不导入 `api/`，已跟踪文件全程未变，所以结果对旧入口仍有效；`api/` 的最终修订由其后重跑的 52 项 API 测试与两份真实进程脚本覆盖。
- `frontend/dist` 尚未构建，8802 上 `/app/*` 目前返回 404 `static_missing`。带产物的行为只在临时实例 8803 用仿 Vite 目录验证过，未对 M1 的真实构建产物验证——受限于 M1 进度，**受阻**。
- 浏览器深链刷新未验证（属 M1）。
- 畸形 HTTP 请求由 uvicorn 直接应答，不走契约错误形状。
- 本机 Python 类型表给 `.js` 的是 `text/javascript`。
- 过程中我的两次脚本失误曾让 8802 短暂下线、证据文件写入失败结果，均已在同一轮内重跑覆盖；上表为重跑后的结果。

**初见审查**
1. *「回归是在修正前启动的，凭什么算最终修订的证据？」* 旧套件只覆盖已跟踪文件，这些文件自 `a9670d7` 起零改动；修正只落在 `api/`，由修正后重跑的三项检查覆盖。确信度高。
2. *「怎么证明没有另开写库、没有外联？」* `api/*.py` 不含 sqlite 或网络客户端，入口不接收任何库路径；两套测试都在 `offline_guard` 下运行且无拦截记录。确信度高。
3. *「带扩展名的深链会不会被误判成缺失资源？」* 会：`/app/opportunities/report.pdf` 这类无扩展名规则之外的路由会被拒。目前路由均无扩展名，若 M1 新增此类路由需改为显式资源清单。确信度中。
4. *「`::1` 为何放行？」* 它是回环 IP 字面量，符合「回环 IP」要求；服务本身只绑 `127.0.0.1`。确信度高。

**建议（未实现）**
- M1 构建出 `frontend/dist` 后，在 8802 上重跑 `http-verify-dist.sh http://127.0.0.1:8802`。
- `.js` 类型随系统类型表变化，若需固定可在 `FileResponse` 指定 media_type。

### M2 更正 · 真实构建产物复测（ZCode，2026-12-07 12:06 CST）

**更正上文「跳过与限制」**：此前记为**受阻**的「未对 M1 的真实构建产物验证」已解除。8802 未重启（仍是 11:50:28 CST 启动的 PID 81233），静态目录按请求读取，`frontend/dist` 就绪后直接生效。产品代码未改，`api/` 指纹仍为 `8c89f2a7…16e91`，`api/openapi.json` 仍为 `b042a56e…99c9`。

**本次 bundle**：`frontend/dist` 构建于 12:04 CST，Vite 8.4.1、React 19.3.1、base `/app/`，共 5 个文件。
| 文件 | sha256 |
|---|---|
| `index.html`（引用 JS、CSS 各 1 个） | `b8aa28413551a764b224241ba11eb6cffe217256388324370f411d40adf80d63` |
| `assets/index-BT4jUJjY.js` | `55d566e2ccaf6592f0060f81e06f2524d3e00955096a7368d6f5fa4333b41fcc` |
| `assets/index-byfyOfq7.css` | `6584e026045d15bc11d9bbd40e5686d08454fa0bd8b880db58efbb28eaa9b261` |
| `assets/boar-Be2jxIXl.png` | `dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7` |
| `icons.svg` | `b45fa506195cfcdef406ba9f0c77b36ddc1a7c224040926ec70abc2fdea7b93a` |

5 个文件的清单总指纹 `e706e12491dd8f19e0ad17f47b43aa7dbe09e8f45c06e69f1554cd5a76ceee27`。文件名带哈希，M1 重新构建后本段即过时，需重跑脚本。

**验证**：`bash data/ui2-m2/http-verify-real-dist.sh`，42 项通过，exit 0，执行于 04:05:54Z–04:06:22Z；输出 `data/ui2-m2/http-verify-real-dist.txt`。
- index.html 实际引用的 `/app/assets/index-BT4jUJjY.js`（MIME `text/javascript`）与 `/app/assets/index-byfyOfq7.css`（`text/css`）：200，字节与 dist 文件逐个 sha256 一致。
- 未入 index 的 `/app/assets/boar-Be2jxIXl.png`（`image/png`）、`/app/icons.svg`（`image/svg+xml`）：200，字节一致。
- 深链 `/app`、`/app/`、`/app/opportunities`、`/app/scouts`、`/app/opportunities/demo-opp-001`、`/app/settings/team`：200 `text/html`，内容与 dist 的 index.html 一致。
- 缺失资源 `/app/assets/missing`、`missing.js`、`index-BT4jUJjY.js.map`、`/app/favicon.ico`、`/app/assets/`、`/app/assets/nested/x`：404 JSON，形状 `{code,message,request_id}`。
- base 外 `/assets/index-BT4jUJjY.js`、`/index.html`、`/icons.svg`、`/`：404 JSON。
- 服务返回的 `/openapi.json` 规范化（键排序、缩进 2）后指纹等于 `api/openapi.json` 的 `b042a56e6e957b772e0479ab29ac57121b0655b3c29141d732f66ed4724939c9`；`export_openapi --check` exit 0。

**仍未验证**：浏览器内页面渲染、深链刷新与控制台（属 M1）；本次只做了 HTTP 层核对。

### M1 · 交付记录 · frontend 正式页面 A1/A5/A6 · 2026-12-07 · 待 Codex 复核

**设置**　项目 `/Volumes/ExternalSD/projects/pigsy-scout`，`main`，HEAD `a9670d7`（M0 已提交），未提交未推送。ZCode GLM-5.4，思考强度低（会话内无法读取核实，确信度：中）。只写 `frontend/` 与本记录。浏览器 ego-browser，任务空间 18 与末次拍照空间均已 `finish`。未停改任何已有服务；联调使用 M2 已在运行的 `127.0.0.1:8802`（只读、合成样例）。

**完成标准**　① typecheck / build / vitest 均 exit 0；② 8802 同源下深链刷新、下钻、筛选排序分页、抽屉、390px 无整页横溢、控制台 0 异常；③ 缩小版截图留档；④ 只新增 `frontend/` 并追加本记录。

**技术栈与锁定**　React 19.3.1、TypeScript 5.9.3（strict、noUncheckedIndexedAccess）、Vite 8.4.1、Tailwind 4.3.5、shadcn CLI 4.24.1（`base-nova` 预置，源码组件落在 `src/components/ui/`，底层 Base UI 1.9.0）、Lucide 1.88.0、React Router 8.5.3、TanStack Query 5.108.6、Table 9.3.1、openapi-typescript 7.13.0、Vitest 5.1.2。全部精确版本写入 `package.json`，`package-lock.json` 356 条 `resolved` 均为 `registry.npmjs.org`，npmmirror 0 条（本机 npm 默认源是 npmmirror，安装时逐条显式指定官方源）。
- **偏离脚手架**：Vite 模板带的 TypeScript 7.0.2 与 `openapi-typescript@7.13.0` 的 peer（^5.x）冲突，未用 `--legacy-peer-deps` 绕过，改为固定 TS 5.9.3。模板 `tsconfig.app.json` 默认未开 `strict`，已开启。
- **按 find-docs 核实**（均为已安装包的一手材料）：TanStack Table 9 的 `useTable`/`tableFeatures`/手动分页排序取自包内 `skills/`；Base UI Select 的 `items`、Button 的 `nativeButton` 取自包内类型定义；shadcn 手动安装页确认 `@` 别名与样式写法。Tailwind 官方 Vite 指南页返回 404，改用 `@tailwindcss/vite` 包内 README。
- **第三方许可**（读取各包 `package.json`）：MIT——react、react-dom、react-router、@tanstack/*、@base-ui/react、tailwindcss、@tailwindcss/vite、shadcn、cn、tw-animate-css、vite、@vitejs/plugin-react、vitest、jsdom、openapi-typescript、@testing-library/*、@types/react、oxlint；ISC——lucide-react；Apache-2.0——typescript、class-variance-authority。未发现强 copyleft 依赖。依赖包自带的 LICENSE 文件保留在 `node_modules`（不入库）。

**数据来源与契约**　`npm run gen:api` 由 `api/openapi.json` 生成 `src/api/schema.d.ts`，契约 SHA-256 `b042a56e6e957b772e0479ab29ac57121b0655b3c29141d732f66ed4724939c9`。默认构建走同源 `/api/v1`（显式 `mode=demo`）；只有设置 `VITE_DATA_MODE=mock` 才用内置样例，Vitest 显式用 mock。响应到达时按契约校验（枚举、必填字段），不符即抛 `contract_mismatch`。live 下任何失败只显示错误码、`request_id` 与重试，**不回退到样例**。页头 live 标识为「模拟数据 · API mode=demo · 截至 … 北京时间」，手机端换行不截断；mock 为「示例数据 · 模拟」。
- **漏斗口径（已与你确认）**：`entered` 含已淘汰（线上 30 = 16+9+5），`passed` 含 `verified`（9 = 7+2），`active_count` 排除淘汰（25）。契约只有一个 `status` 参数，表达不了「passed 或 verified」，因此「筛选通过 9」行下钻拆为「验证中 7」「已确认 2」两个链接，合计等于行上数字；「入池线索」下钻到未筛选列表并标注「含已淘汰 5」。mock 引擎同口径。
- **范围说明**：契约任务没有「要消除的疑问」、商机没有证据/验证记录，未凭空补造；live 抽屉只显示契约字段并标明「证据与验证记录尚未开放」。mock 抽屉的扩展内容标明为模拟扩展。核心指标显示「暂无数据」，未展示任何估算报表。

**实际改动（`frontend/`，40 个源文件 + 配置）**
- `src/api/`：`schema.d.ts`（生成）、`contract.ts`（领域类型、运行时校验、`ApiError`）、`live.ts`（同源客户端）、`mock.ts` + `mock-data.ts`（26 条样例，入池时间按「北京时间几天前」换算，换日仍成立）、`index.ts`（数据源选择）。
- `src/components/`：`app-shell.tsx`（七项入口分核心流转/资产交付/洞察配置三个可折叠分组、小野猪、旧工作台入口、手机导航抽屉、页头标识、错误边界）、`badges.tsx`、`data-state.tsx`（加载/空/错误/重试）；`ui/` 为 shadcn 生成的 16 个组件。
- `src/routes/`：`overview.tsx`、`opportunities.tsx`（TanStack Table 手动分页排序，筛选/排序/页码/选中项全部在 URL）、`opportunity-drawer.tsx`、`not-open.tsx`。
- 旧入口：live 取 `GET /api/v1/health` 的 `legacy_url`；health 失败时显示「无法获取地址」并给重试，不回退。

**验证（均在最终修订上执行）**
| 命令 | 结果 |
|---|---|
| `npm run typecheck`（`tsc -b`） | exit 0 |
| `npx vitest run` | `Ran 28 tests`：3 个文件全部通过，0 失败 0 跳过 |
| `npm run build` | exit 0，产物 `index-B6-DXkGP.js`（553 kB，gzip 181 kB）、`index-C54CzkXi.css` |
| `npm ls` | exit 0（无缺失/多余依赖） |
| `npm run lint`（oxlint） | 0 错误，10 条非阻断警告（Fast Refresh 导出约定、effect 内 setState、初始化读 localStorage），未处理 |

Vitest 覆盖：mock 的筛选/排序/分页/越界 422、概览与列表一致（漏斗五个数都能由列表查询复算）、北京自然日边界；live 客户端的请求参数、契约错误体、非 JSON 404、网络失败、`contract_mismatch`；界面的指标与下钻、排序切换、搜索、深链还原、分页、抽屉开合、空状态、**服务失败不回退样例**、未开放页与未知路由。

**浏览器同源联调（ego-browser，真实点击与输入，数据为 M2 的合成样例 `mode=demo`，不是录制样本也不是真实数据源）**
- 桌面 1440×900 共 22 项全部通过：页面五个指标逐一等于 API 值；漏斗四行数字等于 API `funnel`，且 `entered`=未筛选总数、`passed`=列表 passed+verified、`pending`/`rejected`/`verified`=对应状态总数、`active_count`=仅活跃总数、`new_today`=今日总数；下钻「验证中」→ 列表 7 条、状态列全为验证中；深链刷新保留筛选；状态筛选、叠加今日、清除；默认序、入池时间升/降、标题升序的首行均等于 API 对应查询首条；翻到最后一页 10 行且「下一页」禁用；搜索回第 1 页；空状态；紧凑 45px / 标准 57px；抽屉（448px 宽，URL 带 `selected`，Esc 关闭并清除）；带 `selected` 的深链刷新后仍打开；无整页横溢（1440/1440）。
- 手机 390×844 共 19 项 + 标识专项 6 项全部通过：概览与列表 `scrollWidth == clientWidth == 390`，无元素超出视口；优先处理为列表（6 条）而非表格；菜单含 3 个可折叠分组 7 项，可折叠，焦点进入菜单，导航后关闭；列表为 20 张卡片且桌面表格隐藏；抽屉全宽（left 0 / right 390）；任务行打开对应商机；Tab 焦点环可见；未开放页指向 `health.legacy_url`；未知路由；标识以「模拟数据 · API」开头、含截至时间、未截断（两行显示）。
- 错误态：用 CDP 屏蔽 `/api/v1/overview*` 后，页面显示「工作概览加载失败 / 无法连接服务 / code=network / 重试」，指标块 0 个；解除屏蔽点重试后恢复 3 个列表下钻块。
- 平板 1024：概览与列表无整页横溢，表格在容器内横向滚动（1025/766）。
- 控制台：两次采集均为 0 条异常。
- 另用 curl 核对静态隔离：`/app/`、`/app/opportunities`、`/app/assets/*` 200，`/api/v1/nope` 返回 JSON 404（不回退 HTML）。

**联调中发现并修复的缺陷**（均在修复后重跑受影响检查）：① 内部链接写成 `/app/opportunities`，在 basename 下解析成 `/app/app/…` 落到未找到页；② 未开放页按完整路径查表落空；③ 「入池时间」表头没渲染排序按钮；④ 紧凑/标准表格用了动态拼接类名，Tailwind 未生成样式；⑤ 手机页头标识不换行，把页面撑到 396px；⑥ 手机抽屉只占 3/4 宽；⑦ 用 `render={<Link/>}` 渲染按钮丢失原生按钮语义（Base UI 警告）；⑧ 渲染函数内定义带状态子组件；⑨ `entered` 曾按活跃数实现，下钻与数字不一致；⑩ Scout/来源指标块的读屏标签误写成「打开商机列表」。

**截图**（`frontend/screenshots/`，JPEG，长边 1000，共约 0.7 MB，原尺寸未留档）：`01-desktop-overview`、`02-desktop-list-filtered`、`03-desktop-drawer`、`04-desktop-list`、`05-mobile-overview`、`06-mobile-menu`、`07-mobile-list`、`08-mobile-drawer`、`09-mobile-service-error`、`10-tablet-list`。除 01 为最后一张（改了一句副标题）外，其余摄于同一最终代码的上一分钟构建，二者仅差该句文案。

**指纹**　`src/` 40 个文件加 `package.json`、`package-lock.json`、`index.html`、`vite.config.ts`、`tsconfig*.json`、`components.json` 的 SHA-256 清单，总指纹 `2080a5c0ac0ab19d`；`package-lock.json` `5b2b5956e0d36c0a`；构建产物 js `18d5b4d304d6e43a`、css `266e35a19b0a14e3`（均为 SHA-256 前 16 位，2026-12-07T04:08Z）。

**初见审查**
- *「默认连不上 API 时用户看到什么？」* 加载骨架后变为错误卡（原因、`code`、`request_id`、重试），页头显示「模拟数据 · API 读取中」，没有任何样例数字。
- *「有没有把估算或假实时数字混进去？」* 没有。核心指标卡片写「暂无数据」；漏斗、指标块、任务表全部来自同一份响应。
- *「下钻数字对得上吗？」* 对得上，且由两种方式各验一次：页面文本对 API `funnel`，API `funnel` 对列表查询总数。
- *「mock 和真实服务会不会表现不同？」* 排序、筛选、`q`（只匹配标题摘要）、分页、entered/passed 口径、422 边界均按 `api/demo.py` 对齐并有测试；差异只在 mock 多出抽屉扩展详情（已标注）。
- *「bundle 553 kB 算问题吗？」* 未做代码分割，Vite 给了 >500 kB 的提示。未处理，见下。

**遗留与限制**
1. 契约没有单条商机接口：live 下 `?selected=<id>` 只有当该商机在当前列表结果内才能打开，否则抽屉显示「无法加载该商机」并说明原因。建议 M2 增加 `GET /api/v1/opportunities/{id}`。
2. 契约没有「粗排候选」「验证中」等阶段字段，漏斗比原型少两个连续阶段；也没有来源筛选，来源健康不可下钻。
3. `boar.png` 535 kB 原样进入产物，是最大的单文件；未压缩（属既有资源，未改）。
4. 未做代码分割与包体优化；10 条 lint 警告未处理。
5. 未在真机或 Safari 上验证，仅 Chromium 模拟 390/1024/1440。
6. 8802 提供的是 M2 会话的进程，其代码与本记录的契约指纹是否同一修订，需 Codex 在 M2 记录里对账。

### M2 终版 bundle 复测（ZCode，2026-12-07 12:12 CST）

**本次 bundle**：M1 冻结版，`frontend/dist/index.html` 构建于 12:08 CST，index 引用 `index-B6-DXkGP.js` 与 `index-C54CzkXi.css`。共 5 个文件，清单总指纹 `9fb94c630c40b0a41b00c23e89cb5bfc643fa081cdbc3c587a513055200d0629`。
| 文件 | sha256 |
|---|---|
| `index.html` | `1c463ffe539a6deb89d17c6b4b0d530ca62c86e8d67f3af28e889aced1846d67` |
| `assets/index-B6-DXkGP.js` | `18d5b4d304d6e43a83b72e5353e90f0e4cc5d73bd092d3f970bbe185f658e6bc` |
| `assets/index-C54CzkXi.css` | `266e35a19b0a14e30d2931fcdfa419573260bbc5b7b872db411065c37c56eb63` |
| `assets/boar-Be2jxIXl.png` | `dbc7f1253c7139fdf1880463cc3c4d53b0bd7c28a08b14a4df0323eef3114aa7` |
| `icons.svg` | `b45fa506195cfcdef406ba9f0c77b36ddc1a7c224040926ec70abc2fdea7b93a` |

**验证脚本更正**。上一版 `http-verify-real-dist.sh` 写死了 `index-BT4jUJjY.js` 与 `boar-Be2jxIXl.png`。本次重写：引用路径取自 index.html，其余文件取自 dist 目录，脚本内不含任何 bundle 文件名。仅改验证脚本，产品代码未动：`api/` 指纹仍为 `8c89f2a7…16e91`，`api/openapi.json` 仍为 `b042a56e…99c9`。

**结果**：`bash data/ui2-m2/http-verify-real-dist.sh`，43 项通过，exit 0，执行于 04:12:22Z；输出 `data/ui2-m2/http-verify-real-dist.txt`。8802 未重启（PID 81233，11:50:28 CST 启动）。
- JS：200，`text/javascript`；CSS：200，`text/css`；两者字节与 dist 一致。
- index 未引用的 boar png（200，`image/png`）与 `icons.svg`（200，`image/svg+xml`）：字节与 dist 一致。
- 深链 6 条：200 `text/html`，内容等于 dist 的 index.html。
- 缺失资源 6 条（含 `index-B6-DXkGP.js.map`、无扩展名的 `/app/assets/missing`）：404 JSON，形状正确。base 外 4 条：404 JSON。
- OpenAPI：服务返回的 `/openapi.json` 规范化后指纹等于 `api/openapi.json` 的 `b042a56e6e957b772e0479ab29ac57121b0655b3c29141d732f66ed4724939c9`；`export_openapi --check` exit 0。

**旧入口实际地址——需要决定**
- 8802 进程未设置 `PIGSY_UI2_LEGACY_URL`，也未传 `--legacy-url`，所以 `health.legacy_url` 返回默认值 `http://127.0.0.1:8800`。
- **8800 上没有任何进程监听**，`GET /scouts` 连接失败。本机实际的旧入口实例在 8943、8944（运营库）、8945、8946（回放），四个都返回 200。因此当前前端拿到的「旧版链接」是打不开的。
- 这是你先前选定的默认值 8800，我没有改。要让链接可用，二选一：启动一个旧入口在 8800；或用 `--legacy-url http://127.0.0.1:8943`（及环境变量）重启 8802。未执行，等指令。

**过程说明**：本轮脚本补丁连续失败多次（字符串匹配未命中、比较时路径前缀多加或少加），其中两轮曾带着旧 bundle 文件名「通过」，均已作废并以重写后的脚本重跑；上表只采用最终一轮。

**仍未验证**：浏览器内渲染、深链刷新与控制台（属 M1）。

### M2 旧入口链接更正（ZCode，2026-12-07 12:14 CST）

**处理**：仅重启我自己的 8802，改为 `uv run --frozen --project api python -m api --port 8802 --legacy-url http://127.0.0.1:8945`。新进程 PID 93499，12:13:48 CST 启动，仍只监听 127.0.0.1。产品代码未改。此后的启动命令需带该参数，否则回到默认 8800（无进程监听）。

**重启前对 8945 的确认**（只读，未触碰）
- 进程 PID 55204，12 月 6 日 22:38:36 启动，参数含 `--replay`，库为 `data/p0-analysis/final/state/replay/workbench.sqlite`。
- `/` 返回 303 到 `/scouts`；`/scouts`、`/batches` 均 200；`/scouts` 页面含徽标「演示 / 模拟数据」。
- 库文件修改时间为 12 月 6 日 22:45，本次前后一致（mtime 1796568355），没有新写入。
- 8943、8944、8945、8946 四个旧实例 PID 与启动时间前后一致，未重启、未访问写接口；未新开任何库。

**结果**
- `GET /api/v1/health` 返回 `{"status":"ok","version":"v1","legacy_url":"http://127.0.0.1:8945"}`。
- 链接落地：`legacy_url` 根路径 303 到 `/scouts`，`/scouts` 200，标题「探测流程 · Pigsy Scout」，页面为回放（演示 / 模拟数据）。
- 终版静态脚本重跑：45 项通过，exit 0（原 43 项，加上旧入口地址与落地的 3 项；脚本里的 health 预期同步改为 8945）。bundle 仍是 `index-B6-DXkGP.js` / `index-C54CzkXi.css`；JS、CSS 的 MIME 与字节、深链、缺失资源 404、OpenAPI 指纹 `b042a56e…99c9` 均通过。输出 `data/ui2-m2/http-verify-real-dist.txt`，日志 `data/ui2-m2/server-8802.log`。

### Codex 终审 · 2026-12-07 · M1、M2 通过（只读模拟范围）

已复核路由、请求和错误处理、筛选分页、静态边界、回环校验、概览及列表截图。前端 2080a5c0ac0ab19d、API 8c89f2a7…16e91 共用契约 b042a56e…99c9。采用最终 B6-DXkGP / C54CzkXi 以及 8945 回放配置的 45 项报告，取代早期构建和脚本误报。28 项前端、52 项 API、35 项 HTTP、两版各 999 项旧版回归通过。浏览器交互由 M1 覆盖，重配后旧入口经 HTTP 落地确认。漏斗入池含淘汰，筛选通过按验证中和已确认分别下钻。M3 跟进跨页详情、来源下钻和真实指标，另跟进包体、lint、Safari。此结论不代表 V1 全业务验收。未提交或推送 M1/M2。
