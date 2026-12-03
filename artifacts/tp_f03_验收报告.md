# teapile-03 / PILE-景迈03「正式渥堆禁改目标含水工艺档」验收报告

- 任务闸口：tp-f03（PILE-景迈03 已进入正式渥堆，工艺员改目标含水）
- 完成时间：2026-12-03
- 结论：**过关四项全部满足，三红先行、分服务救绿，并发/五页/DOM 演练全 PASS，耗时自检：通过**

## 1. 过关判据逐项对照（只核这四条）

| # | 过关要求 | 结果 | 证据 |
|---|---------|------|------|
| a | 目标含水不被改写（仍 17.5） | ✅ | m1 红后绿 `test_m1_formal_..._field_stays_clean`；m3 库内断言 `target_moisture=17.5`；race 双端后 HTTP 读回 + 直连库均 17.5（`race_tp_moistcfg_03.report.json` db.cfg_rows）；tour/DOM 详情字段 17.5 |
| b | 拒因停在渥堆详情（列表读拒因，详情对工艺档字段） | ✅ | 409 响应带 `refuse_reason`；`GET /api/piles/moistcfg/reconcile` 列表项含 `last_refuse_reason`；`GET /api/gate/snapshot?pile_no=PILE-景迈03` 的 `moistcfg.last_refuse_reason` 锚定拒因；前端 `#moistcfg-detail` 渲染「拒因停在渥堆详情」+ 字段 17.5% + 锁指纹 + `PFL-` 账册号（DOM 13 项中 4 项专核） |
| c | 状态仍「正式渥堆」 | ✅ | 全部演练后 `pile_batch.status='正式渥堆'`（pytest m1/m3、race 检查、tour 第 99–135 行断言、DOM 联读 JSON 断言） |
| d | 同批工艺档不得并出两份 | ✅ | 唯一事实源 `pile_batch` 按 id 原位条件 UPDATE，拒写路径只追加账册不 INSERT 档；m3 并发后 `SELECT COUNT(*) ... pile_no='PILE-景迈03' = 1`；race 落库核对 `cfg_count=1`（自启与外部 13502 两模式均验）；无影子表/旁路账册/双轨 |

## 2. 工程形态择定（按任务指定的正确形态，未采用对照写法）

**落定形态 = 正式渥堆锁指纹压进「渥堆切流账册」并拒回刷；工艺页改读可改集合把进行中剔出；落定后工艺读引用拆开进行中与可改档。**

- 单源工艺档：`pile_batch.target_moisture`（一批一行，按 `id` + `status` 条件原位更新）。
- 新增追加式账册 `pile_flow_ledger`（只增不改）：事件 `MOISTCFG_LOCK`（锁指纹）、`MOISTCFG_WRITE_REFUSED`（拒回刷，含 attempted_value / config_fingerprint / presented_fingerprint / reason / actor）、`MOISTCFG_CHANGED`（试堆合法改档前后值与新指纹）、`STATUS_FLOW`（状态切流）。
- 锁指纹：`sha256("teapile|moistcfg-lock|{pile_no}|{target:.4f}|{status}|{intake_no}")[:32]`，进入正式渥堆时由 `pile_svc.update_status` 当场压账（幂等），`seed.py` 启动/播种后 `backfill_formal_locks` 为景迈03/南糯04 补压。
- 唯一改档写口 `pile_svc.update_target_moisture()`：数值与 12–25 含水带校验后，在同一 `BEGIN IMMEDIATE` 事务内「读批 → policy 判定 → 拒账/条件更新 → 提交」；正式渥堆一律抛 `MoistConfigLocked`（HTTP 409 `code=MOISTCFG_LOCKED`），**拒写事务只插账册，不碰 target_moisture**。
- 策略单点在 `services/policy.py`：`can_change_target_moisture / moistcfg_light / moistcfg_phase / moistcfg_fingerprint`，并经 `/api/policy` 的 `moistcfg_gate` 束下发。灯色：正式渥堆=red/in_progress/locked；试堆=green/changeable/editable；已出堆=grey/closed。
- 联读模型 `services/pile_gate.py`：`moistcfg_ref(pile_no)`（详情引用：灯/相位/理由/当前指纹/账册锁号/最近拒因/最近尝试值）、`moistcfg_reconcile()`（`items` + 互斥三分集 `in_progress / changeable / closed`），`snapshot()` 末尾挂 `moistcfg`，供渥堆详情与五页共用联读。
- 前端 `frontend/piles.html` + `frontend/js/pages/piles.js`：新增「目标含水工艺档 · 对账灯闸口」卡（灯表、批次下拉、数值、隐藏指纹、过闸表单、拒因框）；409 后渲染「闸口拒回刷：…」、刷新灯表并自动联动该批渥堆详情；渥堆联读卡内新增 `#moistcfg-detail` 工艺档字段/锁指纹/账册号/停留拒因。**渥堆批页只拦进行中改含水**：试堆 PILE-班章06 仍在下拉中可改（m1 正控 + m3 可改档并发 + DOM 选项断言）。

**明确未做（任务点名的对照错误形态）**：没有「进行中偷改生成影子落入熟茶旁路账册」、没有双写两轨、没有旧轨沉只读归档/现行改绑新轨、没有工艺笺改绑旁层角标。代码中不存在任何旁路/影子表或第二份工艺档。

## 3. TDD：三红须分服务，已先红后绿

时间线（文件 mtime + 红日志）：三个测试文件 12:26 写就 → 红日志 12:26:58–12:27:16 → 实现 12:28–12:37 → 绿与演练 12:37 之后。

| 测试 | 红（实现前，共 9 红） | 分工救绿的服务 | 绿 |
|------|----------------------|---------------|----|
| `tests/test_tp_f03_m1.py`（3 例）甲：正式批偷改→字段脏/拒；试堆正控可改；越带 99 拒 | `3 failed`：`pile_svc` 无 `MoistConfigLocked` / `update_target_moisture`（`artifacts/red/red_m1.log`） | **pile_svc 改档写口**（异常类型 + 原子写口 + 账册） | 3 passed |
| `tests/test_tp_f03_m2.py`（4 例）乙：policy 策略红灯、reconcile 景迈红非绿、ref 对工艺档字段、snapshot 拆开读引用 | `4 failed`：`policy.can_change_target_moisture` 缺失、`pile_gate.moistcfg_reconcile/ref` 缺失、snapshot 无 `moistcfg`（`artifacts/red/red_m2.log`） | **policy 工艺策略** + **pile_gate 联读** 分开核 | 4 passed |
| `tests/test_tp_f03_m3.py`（2 例）丙：双线程并发抢改正式景迈两端皆拒且不并份；试堆并发原位更新仍一行 | `2 failed`：`no such table: pile_flow_ledger` + 写口不存在致两端 AttributeError（`artifacts/red/red_m3.log`） | pile_svc 事务串行化（`BEGIN IMMEDIATE` + busy_timeout） | 2 passed（另重复 3 次稳定） |

最终全量：`.venv/bin/python -m pytest tests/ -v` → **12 passed**（旧 3 例 `test_main_chain`×2 + `test_seed`×1 无回归；新 9 例）。
绿日志：`artifacts/green/full_green.log`、`artifacts/green/full_green_verbose.log`、`artifacts/green/full_green_pristine.log`（后者在 `git checkout` 恢复的 HEAD 干净夹具上跑，12 passed in 19.68s）。

## 4. 真实 HTTP / 并发 / 页面巡回 / DOM 证据

| 演练 | 命令 | 结果 | 报告 |
|------|------|------|------|
| 双会话抢改（自启隔离 Waitress，端口 13510，两名独立工艺员 tp_worker_03a/b，Barrier 同发 16.10 / 19.90） | `.venv/bin/python scripts/race_tp_moistcfg_03.py` | **13/13 PASS**；两端均 409 `MOISTCFG_LOCKED`，无一端成功；字段 17.5、状态正式渥堆；库内 `cfg_count=1`、`MOISTCFG_LOCK≥1`、两条 `MOISTCFG_WRITE_REFUSED` 尝试值恰为 {16.1,19.9}；墙钟 323.1ms、最慢请求 320.4ms | `artifacts/race_tp_moistcfg_03.report.json` |
| 同脚本打真实 `python backend/main.py`（Waitress 端口 13502，含 `--data-dir` 落库核对） | `.venv/bin/python scripts/race_tp_moistcfg_03.py --base-url http://127.0.0.1:13502 --data-dir <server数据目录>` | **13/13 PASS**；墙钟 479.3ms、最慢 478.6ms；落库结论同上 | `artifacts/race_tp_moistcfg_03.http13502.json` |
| 五道页巡回（渥堆批→翻堆记录 TR-02→温湿巡检 CL-03→水分抽检 MS-02→出堆干仓 DS-02，全程盯 PILE-景迈03） | `.venv/bin/python scripts/page_tour_tp_f03.py` | **28/28 PASS**；每页 HTML+列表 API 均读到景迈链路行；piles 页真实 POST 改含水→409；observer 只读账号同口→403；列表拒因与 snapshot 详情拒因双锚定；实测水分 MS-02=0（未测）与工艺档目标 17.5 两字段不混轨；DS-02「待干仓/退堆旁路样例」未被闸口误写；各页 API <36ms | `artifacts/page_tour_tp_f03.report.json` |
| jsdom 真实加载 `/piles.html` + 真实 `common.js`/`pages/piles.js`（注入 token、执行脚本） | `NODE_PATH=/tmp/tp-jsdom/node_modules node scripts/dom_check_piles_f03.js`（服务在 13502） | **13/13 PASS**：对账灯景迈「锁定红/剔出可改集合」+ policy 拒因文案；下拉含景迈；选中回显 17.5 与 32 位指纹；提交 16.2 → 拒因框「闸口拒回刷」；自动联动详情含 17.5%、停留拒因、指纹与 PFL 账册号；手动联读 JSON 字段/状态/拒因；在仓表 17.5；灯表刷新出最近拒回刷含尝试值 16.2 | `artifacts/dom_check_piles_f03.json` |

耗时自检（任务末句要求）：pytest 全量 19.7–25.2s（含每个新库约 2s 建表，环境磁盘较慢）；race 并发墙钟 ≤0.5s、单请求 ≤0.48s（阈值 30s/10s）；巡回页面 HTML/API 全部 <5s（实测最大 35.9ms）；DOM 等待条件均在超时内。**耗时自检：通过。**

## 5. 过程中修复的一个真实平台缺陷

Bottle 0.13.2 把 query 百分号编码字节固定按 latin-1 还原（`bottle.py` 中 `urlunquote = partial(urlunquote, encoding='latin1')`），中文批号 `PILE-景迈03` 经 `?pile_no=` 传入会变乱码，导致 HTTP 联读查不到批（直连服务的 Python str 测试不受影响，故 pytest 先绿、HTTP 演练才暴露）。修复：`backend/app_factory.py` 新增 `query_param_utf8()`，对原始 `QUERY_STRING` 用 `parse_qs(encoding="utf-8")` 解析，`/api/gate/snapshot` 改用之。修复后 race/tour/DOM 的中文批号联读全部通过。

## 6. 改动文件清单（语义差异经 `git diff --ignore-cr-at-eol` 复核，仅下列 8 个既有文件 + 4 个新增）

既有文件（+666/-10 语义行）：
- `backend/db.py`：新增 `pile_flow_ledger` 表与索引；连接 `timeout=10` + `PRAGMA busy_timeout=8000`。
- `backend/services/policy.py`：闸口策略/指纹/灯色/相位 + `policy_bundle().moistcfg_gate`。
- `backend/services/pile_svc.py`：`MoistConfigError/MoistConfigLocked`、账册写入、`update_target_moisture` 唯一写口、`press_config_lock/backfill_formal_locks`、`update_status` 切流账与锁压。
- `backend/services/pile_gate.py`：`_moistcfg_ref_from_row/moistcfg_ref/moistcfg_reconcile`，`snapshot` 挂 `moistcfg`。
- `backend/seed.py`：两条播种/早返回路径均补压正式渥堆锁。
- `backend/app_factory.py`：UTF-8 query 修复；`GET /api/piles/moistcfg/reconcile`；`POST /api/piles/<id:int>/target-moisture`（409/400 映射）。
- `frontend/piles.html`：闸口卡 + `#moistcfg-detail` 锚点 + 副标题范围声明。
- `frontend/js/pages/piles.js`：对账灯/表单/409 拒因/详情联动。

新增：
- `tests/test_tp_f03_m1.py`、`tests/test_tp_f03_m2.py`、`tests/test_tp_f03_m3.py`（任务指定红测）。
- `scripts/tp_f03_harness.py`（隔离 Waitress + 双会话登录 + 报告落盘）、`scripts/race_tp_moistcfg_03.py`、`scripts/page_tour_tp_f03.py`、`scripts/dom_check_piles_f03.js`。
- `.gitignore`（`.venv/ .runtime/ __pycache__/ .pytest_cache/ node_modules/`）。
- `artifacts/`：红日志 3 份、绿日志 3 份、四份演练 JSON 报告、本报告。

未改动任何需求范围外的业务表/页面语义；工作区中其余 `M` 文件（auth/main/common.js 等）经 `git diff --ignore-cr-at-eol` 核验仅为仓库既有的 CRLF/LF 行尾噪声，本次未触碰。被测试运行改写过的跟踪夹具 `.testdata2/teapile.sqlite3` 已两次 `git checkout` 恢复到 HEAD 干净态（最终 `git status` 对该文件无 M）。未执行 git commit（用户未要求）。

## 7. 复跑方式

```bash
cd /workspace
.venv/bin/python -m pytest tests/test_tp_f03_m1.py tests/test_tp_f03_m2.py tests/test_tp_f03_m3.py -v
.venv/bin/python -m pytest tests/ -q                      # 12 passed
.venv/bin/python scripts/race_tp_moistcfg_03.py           # 自启隔离服务，13 项
.venv/bin/python scripts/page_tour_tp_f03.py              # 五页巡回，28 项
# DOM 演练需先起真实服务：
TEAPILE_PORT=13502 .venv/bin/python backend/main.py &     # 或带 TEAPILE_DATA
NODE_PATH=/tmp/tp-jsdom/node_modules node scripts/dom_check_piles_f03.js http://127.0.0.1:13502
```

环境注记：系统 Python 无 pytest/bottle/waitress/requests 且 PEP 668 受限，依赖装在 `/workspace/.venv`；jsdom 24 装在 `/tmp/tp-jsdom`（npm 缓存 `/tmp/tp-npm-cache`），若 `/tmp` 被清需重装 `npm i jsdom@24 --cache /tmp/tp-npm-cache`。
