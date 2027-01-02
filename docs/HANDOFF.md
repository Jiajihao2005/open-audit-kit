# HANDOFF — 下一个接手的人（或 AI）先读这个

> **状态在仓库里，不在对话里。** 你看不到之前的聊天——所有需要知道的事都在这里。
> 最后更新：2027-01-02

## 这是什么

全开源的 AI 审计工具箱（中国财务审计实务）。目标：把**「预审结束、调完账之后」到「一套能交的审计底稿」**
之间最重复、最费时间的那段，做成一条流水线。

- 机器做确定的：解析、算平、对账、生成底稿。
- 人做判断的：审计说明、结论、调整、复核签字。
- AI 只在需要「想」的地方用（认格式 → 出 mapping；写说明 / 结论草稿），每个调用独立，没有聊天上下文。

## 先读（按顺序）

1. [README.md](../README.md) —— 30 秒看懂 + 工具表
2. [FLOW.md](FLOW.md) —— 整个流程、术语、现在还缺什么
3. [ROADMAP.md](ROADMAP.md) —— 做到哪了、下一步
4. [DECISIONS.md](DECISIONS.md) —— **已经拍板的决定，不要做反**
5. [ADJUSTMENTS.md](ADJUSTMENTS.md) —— 还没实现的「调整层」设计
6. [TEMPLATE-FIRST.md](TEMPLATE-FIRST.md) / [PRINCIPLES.md](PRINCIPLES.md)
7. [RELATED-WORK.md](RELATED-WORK.md) —— 别人做到哪、我们学什么
8. 每个工具的 `README.md`：输入、输出、规则

## 现在做到哪（2027-01-02）

| 东西 | 状态 |
| --- | --- |
| `tools/evidence-lint` v0.1 | ✅ 回查引文是否在原文（引号片段 / 省略号 / min-len） |
| `tools/ledger-standard` v0.1 | ✅ 序时账 → 标准分录 / 还原凭证 / 科目汇总 / 问题清单；12 条 DQ + 2 条 GAP |
| `tools/balance-standard` v0.1 | ✅ 科目余额表 → 标准余额 / 层级 / 试算平衡 / 与序时账汇总对账 |
| `tools/worksheet-builder` v0.1 | ✅ 默认底稿 xlsx：按报表项目分科目（E/F/G/H），每个一级科目三件套（程序表 / 审定表 / 明细表）+ 全局 10 部分；`--include` / `--exclude`；可选 `--balance-prior-out` 上期对比 |
| `tools/mapping-suggest` v0.1 | ✅ AI 看表头提 mapping（ledger / balance），代码校验、最多重试 1 次；表头指纹缓存（人确认过 → 0 次 AI）；环境变量配模型（OpenAI 兼容 / Anthropic） |
| `tools/audit-workbench` v0.1 | ✅ 本地工作台：上传账表 → 检查 / 闸门 → 出底稿 + 引文回查 + AI 识别格式提 mapping（见下「缝起来」） |
| 兜底层 `extras` | ✅ `ledger-standard` / `balance-standard` 未映射列原样收进 `extras`（不丢、不硬解释） |
| 171 个 unittest | ✅（26 + 29 + 23 + 18 + 51 + 24） |
| 第一次真实数据测试 | ✅ [FIRST-REAL-TEST.md](FIRST-REAL-TEST.md)：8 个科目约 6 万行 + 10 万行分片 |
| 稳定 key | ✅ `entry_key` / `issue_key`（hash；重跑不变） |
| 合成样例 | ✅ `tools/worksheet-builder/examples/`（含成品 xlsx）；**全部是合成数据，不是客户资料** |

**没做的（不要以为有）**：

- `adjustment-import` 调整层 / 版本层（[ADJUSTMENTS.md](ADJUSTMENTS.md)）
- `ai-review-notes`：AI 写审计说明草稿（每次独立调用）
- `template-import`：上传别家底稿（还没开始）
- `voucher-extract` / `invoice-facts` / `finding-deliver` / `eval-kit`（早先的路线，还没动）
- `sample-select` / `sample-test` 抽凭（只有设计稿 [SAMPLING.md](SAMPLING.md)）
- 权限、审计轨迹、上传到别的机器（工作台目前是单机本地、无鉴权）



## 现在（2027-01-02）

**下一件：`template-import`。** 完整顺序见 [ROADMAP.md](ROADMAP.md) 的「下一步（v0.2，按顺序）」：

1. `mapping-suggest`（**已完成 2027-01-02**：AI 看表头提 mapping + 代码校验 + 人确认 + 表头指纹缓存；工作台已接）
2. `template-import`（现在做）
3. `store` SQLite + 版本 + 数据浏览器 + 只读 SQL（进行中，v0.1 骨架已落地，见 [STORE.md](STORE.md)）
4. `sample-select` / `sample-test`
5. `adjustment-import`
6. `ai-review-notes`
7. 问数 / 聊天

范围约定：只收完整序时账（同公司同期间全科目全凭证）+ 同期间科目余额表；
**不做分片自动拼接**；`account_detail` 只出标准数据。新决定见 [DECISIONS.md](DECISIONS.md) D-17 / D-18（AI 提 mapping 的边界见 D-19）。

下面旧编号的「下一步」留作设计参考；按上面这个顺序走。

## 下一步，按这个顺序

### 0. 底稿按科目重写 — ✅ 已完成（2027-01-02）

- 参照实务底稿（报表项目分科目），`worksheet-builder` 改成：
  - 全局 10 部分：`00_封面`、`01_目录`、`02_试算平衡表`、`03_审计调整`、`04_未更正错报`、
    `05_账表勾稽`、`06_抽凭检查表`、`07_问题清单`、`08_复核记录`、`09_使用说明`。
  - 按一级科目展开三件套：`Xnn_科目_程序表` / `Xnn_科目_审定表` / `Xnn_科目_明细表`；
    类别：`1/3/5 → E 资产`、`2 → F 负债`、`4 → G 权益`、`6 → H 损益`。
  - 审定表：上期/本期 × 未审/账项调整/重分类调整/审定数 + 变动额 / 变动率 / 原因分析；
    损益类用发生额（借−贷净额），其余用余额；上期来自可选 `--balance-prior-out`。
  - 明细表：损益类按 1–12 月发生额 + 本期未审合计 + 调整 + 审定 + 占比；
    其余：期初 / 本期借贷 / 期末 / 调整 / 审定数。
  - section key 13 个：10 个全局 + `program` / `audit` / `detail`（按科目展开）。
- 样例底稿已重新生成（31 张 sheet）；测试 101 → 105（worksheet-builder 14 → 18）。
- 还没做：科目专属测试表（坏账测算 / 折旧测算等）、调整列自动填（等调整层）。

### 0.5 工作台「选表拼接」+ AI API（计划，用户已提）

- 工作台里勾选要哪些表（全局 section + 按科目的程序表 / 审定表 / 明细表），
  点一下「组成底稿」→ 下载。需要 `flow.run_flow` 透传 `--include/--exclude`（及可选 `--balance-prior-out`）。
- AI API 层（模型无关：本地模型 + 任意 OpenAI-compatible 端点），给 `mapping-suggest` /
  `ai-review-notes` / `template-import` 共用；仍守「AI 不碰数字、每次独立调用、记 hash / prompt 版本 / 模型」。

### 1. 稳定 ID — ✅ 已完成（2026-12-31）

- 新增 `entry_key`（`ek_...`）与 `issue_key`（`ik_...`），都是内容 hash，重跑不变。
  - `entry_key = sha1(company | period | voucher | line | account_code | debit | credit)[:12]`
  - `issue_key = sha1(rule | company | period | voucher | sorted(rows) | title)[:12]`
- 原展示用 `entry_id = E000001` / `id = ISS-0001` 还在（按顺序编，仅显示用）；
  **跨版本引用请用 key**。
- 已改 `ledger-standard` / `balance-standard` + 两个测试；
  `ledger-entry.schema.json` 已加 `entry_key`。

### 2. 调整层（在 [ADJUSTMENTS.md](ADJUSTMENTS.md) 有完整设计）

- 第一次上传的序时账 / 科目余额表冻结为「未审基线 v0」。
- 之后每一轮**只传调整单**（小表），不重传整本账。
- `v0 + R1 = v1`，`v1 + R2 = v2`……
- `审定数 = 未审数 + 调整借 − 调整贷`。
- 被采纳的进 `03_审计调整` / 05 的调整列；没采纳的进 `04_未更正错报`。
- 要补的：读调整单（`adjustment-import`）、校验、按科目累加、填 05、状态、版本。
- 验收：同一 baseline 多轮调整可重算、可撤（把一轮标 void 再算一遍），不用重新上传。

### 3. 缝起来：`audit-workbench` —— ✅ 已完成（2026-12-31）

- 没做回退前的 `audit-flow`（CLI），改做一个**本地工作台** `tools/audit-workbench`：
  上传「序时账 + mapping」（可选「科目余额表 + mapping」）→ 顺序跑
  `ledger-standard` → `balance-standard` → 闸门 → `worksheet-builder`，另加一个 `evidence-lint` 引文回查入口。
- 闸门是真的：🔴 high → `state=blocked`、**不出底稿**（旧的底稿会先清掉）；🟡 中/低 → 出底稿但列「需确认」；
  🟢 全绿 → `built` 出 `audit-workbook.xlsx`；只给序时账 → `missing_balance`。
- 写 `flow-status.json`：state / counts / blockers / warnings / notices / next_actions / steps / 输入 sha256。
- 后端只用标准库（`http.server`）+ `openpyxl`；前端一个无依赖 HTML（风格从简）。数据只在本机。
- 每次运行一个目录（`workbench-runs/<id>/`）；输入文件按原文件名（清理后）存 `inputs/`。
- 以后加新工具：在 `flow.py` 加一个 stage（结果自动进 steps / 下载产物）。
- 验收（已通过）：clean 样例全绿出底稿；坏一行 → 拦住、指出规则；重跑清旧底稿；真实 multipart 上传中文文件名可用。

### 4. 抽凭：`sample-select`（见 [SAMPLING.md](SAMPLING.md)）

- 全量规则风险信号 + 固定种子随机选样；`specific_item`（高风险全选）和 `random` 分开。
- 输出 `sampling-plan.json` + `sampling-request.xlsx` → 填进 `08_抽凭检查表`。
- AI 语义风险层：每个科目一个独立任务，只出候选 + 理由。
- 不做统计推断（MUS / 样本量）等重要性参数定了以后再说。

### 5. `mapping-suggest`（AI）— ✅ 已完成（2027-01-02）

- 输入：表头画像（sheet 名、前 12 行、每列统计与前 5 个样例；不给全表）。
- 输出：mapping JSON + `uncertain` + `notes`，过对应工具的 `validate_mapping`（不过最多重试 1 次，把错误反馈回 AI）。
- **人确认**后才用：CLI `--remember` 或工作台提交成功后，按表头指纹存进缓存；同格式下次 0 次 AI。
- 每次调用独立：只带这张表的画像，记 `model` / `protocol` / `prompt_version` / `input_hash` / `calls`。
- 模型走环境变量 `OAK_AI_*`（默认 OpenAI 兼容；`OAK_AI_PROTOCOL=anthropic` 走 Messages API）；未配时工作台仍可手写 mapping。
- 同时补上兜底层：`ledger-standard` / `balance-standard` 未映射列原样收进 `extras`（不丢、不硬解释）。

### 6. `ai-review-notes` / `template-import` / 其他

见 ROADMAP。所有 AI 输出都要：
`input_hash` + prompt 版本 + 模型 + JSON 校验；引文过 `evidence-lint`；**AI 不碰数字**。

## 硬约定（会直接影响代码的）

- **金额用 `Decimal` / 字符串（2 位小数），不要 float。**
- **AI 不碰数字**；AI 只提 mapping / 写文字草稿。输出走固定 schema，代码校验后才用。
- **每个 AI 调用独立**：无聊天历史，只给这个任务的数据包；`input_hash`、prompt 版本都要记。
- **证据要能回源**：每条 finding 要有 `location.file / sheet / rows` + `evidence`；引文交给 evidence-lint。
- **不猜**：读不了的日期 / 金额、空科目 → 报问题，不硬填。
- **不无声丢行**：跳过的行（含关键字或无效）要写 `excluded_rows.csv` 和 issues。
- **默认事无巨细**：全局 10 部分 + 每个科目程序表 / 审定表 / 明细表全开；`--include` / `--exclude` 或 Excel 隐藏。
- **两条模式分开**：默认底稿（我们定义）先做；上传别家底稿（template-import）以后做。
- **原始未审数不改**：调整是「层」，不是改 base。
- 仓库里**不放真实客户数据**：样例必须合成 / 脱敏。
- **不把「校验通过」说成「审计结论」**：只能叫「未发现机械不一致」。

## 文件地图

```
README.md                 30 秒看懂 + 工具表
docs/FLOW.md              全流程 + 词典
docs/ROADMAP.md           做到哪 / 下一步
docs/DECISIONS.md         决定记录（重要）
docs/ADJUSTMENTS.md       调整层设计稿（未实现）
docs/FIRST-REAL-TEST.md    第一次真实数据测试（脱敏）
docs/HANDOFF.md           ← 你在这
docs/RELATED-WORK.md      同类项目 & 学什么
docs/TEMPLATE-FIRST.md    模板先行、AI 只在需要判断处
docs/PRINCIPLES.md        6 条原则
tools/<name>/             一个工具一个目录，带 README + tests + examples
tools/audit-workbench/    本地工作台（缝起来的成品：编排 + 闸门 + 界面）
templates/                标准分录行 / 记账凭证 schema（草案）
```

## 怎么跑测试

最快：`bash scripts/test_all.sh`（自动跑下面六个）。需要 Python ≥ 3.9 + `openpyxl`（read xlsx）。
CI（GitHub Actions）还缺：当前 token 没有 workflow scope。本机可以用 bundle 的 Python：

```bash
PYTHONPATH=tools/evidence-lint/src    python3 -m unittest discover -s tools/evidence-lint/tests
PYTHONPATH=tools/ledger-standard/src  python3 -m unittest discover -s tools/ledger-standard/tests
PYTHONPATH=tools/balance-standard/src python3 -m unittest discover -s tools/balance-standard/tests
PYTHONPATH=tools/worksheet-builder/src python3 -m unittest discover -s tools/worksheet-builder/tests
PYTHONPATH=tools/mapping-suggest/src  python3 -m unittest discover -s tools/mapping-suggest/tests
PYTHONPATH=tools/audit-workbench/src  python3 -m unittest discover -s tools/audit-workbench/tests
```

端到端样例（三命令）在 [FLOW.md](FLOW.md) 的「新人照着做」。

## 坑（已经踩过 / 必须知道）

- `worksheet-builder` **不写公式的缓存值**。openpyxl 不会算公式；要用 Excel / LibreOffice 打开才会计算。
  以后做自动校验要先 recalc（或另写一份算好的值），别看 `data_only` 读出来是 None 就以为有问题。
- `E000001` / `ISS-0001` 是按顺序的**展示号**，不稳定；**跨版本引用用 `entry_key` / `issue_key`**。
- `balance-standard` 只按**末级科目**做试算平衡（父级会重复）；
  父级另有 `BA-005` 检查：上级 = 直接下级之和。
- `ledger-standard` 的 `subject_summary.csv` 是「从序时账算出来的科目汇总」，
  不是让用户上传的表；它和 `科目余额表` 对本期发生额。
- 我们这里的 `high` 是**数据质量阻断**（比如借贷不平），不是「审计风险高」。
- 金额正负：`ledger-standard` 接受红字负数；`balance-standard` 用「借 − 贷」净额表示余额方向
  （正=借方，负=贷方）。
- 只做过第一次真实数据测试（[FIRST-REAL-TEST.md](FIRST-REAL-TEST.md)）；还不是完整项目验收，其余是合成样例 + unittest。

## 提交约定

- 一个改动一个 commit；改完跑相应 tests。
- 改了决定 → 更新 `docs/DECISIONS.md`；改了进度 → 更新 `docs/ROADMAP.md` / 本文件状态。
- 这个环境里 GitHub 的 `git push` 可能被网络（HTTP/2）挡住；之前是通过 GitHub API 提交的。
  在正常环境里普通 `git push` 即可。
