# DEVLOG — 开发过程留痕

> 不是 git log 的替代：git 记「改了什么」，这里记「为什么往这个方向走」。
> 决定细节见 [DECISIONS.md](DECISIONS.md)，当前状态见 [HANDOFF.md](HANDOFF.md)。

## 2026-12-30 — 立项

- 想做一套**全开源**的 AI 审计软件。先从一个个小工具做起，最后攒成审计工作台。
- 把「AI 审计」的范围先定在**财务审计**（不是审计 AI 系统）。
- 讨论出的主线：**模板先行**——先把公司给的账落成固定的表，确定的用代码跑，
  需要思考的才给 AI。
- 选了入口：**序时账 → 还原凭证 → 科目汇总表**，因为这是「拿到账之后」数据审计的第一步。
- 定了第一条工具：**问题清单**是主要交付物，标准表只是数据源。
- 讨论到：AI 只读每家公司不同的表头 → 提 `mapping` 单；代码拿 mapping 跑全表；
  映射按「表头指纹」缓存。
- 定了 v0.1 边界：只做 xlsx 序时账 + mapping → 标准分录 / 还原凭证 / 科目汇总 + 问题清单。

## 2026-12-31 — 第一段流水线落地

### 上午：建仓库 + evidence-lint

- 新建公开仓库 `open-audit-kit`（Apache-2.0）。GitHub 账号 `Jiajihao2005`。
- 写入：README、原则（`docs/PRINCIPLES.md`）、模板先行（`docs/TEMPLATE-FIRST.md`）、Roadmap。
- 第一个工具 **evidence-lint**：回查引文是否在原文（省略号分段、NFKC、min-len）。
  26 个测试。
- **GitHub Actions 的 workflow 文件被拿掉**：当前 token 没有 workflow scope。
  之后有权限再补。

### 上午：ledger-standard

- **ledger-standard v0.1**：序时账 xlsx + mapping → 标准分录行 / 还原凭证 / 科目汇总表 / 问题清单。
  12 条 DQ 规则 + 2 条 GAP 提示；20 个测试。
- 定下「问题清单」的形状：`id / rule / severity / category / title / detail /
  company / period / voucher / location(file,sheet,rows) / evidence`。
- 合成样例（`tools/ledger-standard/examples/`）跑：22 行数据 → 19 条分录 / 10 张凭证 /
  11 个科目；问题 高 6 · 中 4 · 低 2 · 提示 2（故意埋的样例题）。
- 定义标准分录行 schema：`templates/ledger-entry.schema.json`。

### 中午：balance-standard + worksheet-builder

- **balance-standard v0.1**：科目余额表 → 标准余额行（按科目编码最长前缀算层级） /
  试算平衡（只算末级科目） / 与序时账汇总对账；20 个测试。
- **worksheet-builder v0.1**：12 部分默认底稿（封面、目录、试算平衡表、审计调整、未更正错报、
  科目审定表、二级明细表、账表勾稽、抽凭检查表、问题清单、复核记录、使用说明）。
  `--include` / `--exclude` 选部分；14 个测试。
- 合成样例端到端跑通：9 行 → 9 条分录 / 4 张凭证 / 6 个科目；
  试算：期初 125,000 = 125,000；本期 80,000 = 80,000；期末 185,000 = 185,000；
  对账 8 个末级科目，全部一致。样例底稿已提交进仓库。
- 4 个工具加起来 81 个 unittest（晚上 real test 后再 +3 = 84）。

### 下午：文档 + 交接

- **FLOW.md**：给第一次看仓库的人写的大白话流程 + 小词典。
- **HANDOFF.md**：当前状态、下一步顺序、硬约定、坑。
- **DECISIONS.md**：决定记录（D-01 … D-12）。
- **ADJUSTMENTS.md**：未审基线 + 调整层的设计稿（还没实现）：不重传整本账，
  每轮只传调整单，`审定数 = 未审数 + 调整借 − 调整贷`。
- **AGENTS.md**：给下一个 AI / 工程师的开工说明。
- 加了 DEVLOG（本文件）和 CHANGELOG。

### 还没做（下一步按顺序）

1. `adjustment-import` + 调整层
2. `audit-flow`（一条命令 + 闸门）
3. `sample-select`（抽凭）
4. `mapping-suggest`（AI 提 mapping）
5. `ai-review-notes`、`template-import`、`voucher-extract`、`invoice-facts`、`finding-deliver`、`eval-kit`

### 这一天的教训

- 「账没问题」要加定语：只是**数据上机械一致**，不是审计结论。
- 「完整凭证」不能乱叫：序时账里没有附件张数、签章（《会计基础工作规范》第 51 条）。
- 验证陷阱：借贷平 ≠ 映射对（借、贷列对调也能平）→ 必须人确认 + 用余额表对。
- 上下文会没：所有决定必须写进仓库（`HANDOFF.md`）——于是有了这些文档。
- 数据只在本地 / 合成：真实客户数据不进公开仓库。

### 已知坑

- 还没用真实项目数据跑过；全是合成样例。
- issue id / entry id 是按顺序编的，**重跑会变**，不能做跨版本引用（先改这个）。
- `worksheet-builder` 写的是 Excel 公式；openpyxl 不算公式，要看值得用 Excel / LibreOffice 打开。
- 单公司、单期间、借贷两列；「方向 + 金额」、多级表头、合并单元格还没支持。


## 2026-12-31 傍晚 — 抽凭（设计）

- 讨论到「有账了就可以抽凭」：不能凭感觉，也不能凭 AI 的感觉。
- 写入 [SAMPLING.md](SAMPLING.md)：全量规则风险信号 → AI 语义候选（每科独立）→
  高风险特定项目全选 + 固定种子随机选样 → `sampling-request.xlsx` → 人去取凭证 → `08_抽凭检查表`。
- 记住 CSA 1314 的坑：**选取特定项目 ≠ 审计抽样**，前者不能推断总体。
- 更新：DECISIONS D-13、ROADMAP Stage 1.5、HANDOFF 下一步。
- 状态：设计稿。`sample-select` 还没写。

### 晚上 — 看了一圈同行

- 搜了 GitHub 上的 audit-kit / 审计底稿 / 序时账项目，写进 [RELATED-WORK.md](RELATED-WORK.md)。
- 同名的 `bowenthefeng/audit-kit`（Python GUI、无 license，2021）：单点小工具 + 给审计师双击就能用。
- 最有启发的几个：`JackieJam/audit-workbench`（规则先全列再抽样、每张样本说清为什么、大模型失败只标未核验）、
  `Hejunlong27/AIAuditOx`（Skill × Tool × Runtime × Trace Ledger 哈希链）、
  `daijiaoshou-ds/Accounting-Entry-Test`（DSH 插件、置信度 + 复核清单、改判留痕）、
  `leeviswhitman/LW-Audittools`（Excel 入口 + 6 种抽样 + 审计日志）、
  `krasus1995/audit-wp-generator`（科目级工作簿、账龄、MUS）。
- 结论：方向不新、别人也刚起步；我们的区别是模板先行 / 代码算数 / 证据回源 / 调整层 / AI 隔离。
- 学到最该马上用的三句话：**规则命中先全列再抽样；每张样本说清为什么；未核验 ≠ 已确认。**
- 注意：大部分项目没有 license —— **只学思路，不抄代码。**


## 2026-12-31 晚 — 第一次真实数据测试（脱敏）

- 用户给了一批真实的「多维明细」：约 70 个 xlsx / 1.4 GB，按科目拆，一个文件 8 家单位、84/23/18 列不等。
- 跑 `管理费用` (3,557 行)：第一次用 full_ledger 会全报借贷不平（按科目筛的明细，对方科目不在同一文件）
  → `ledger-standard` 加 `scope: account_detail`（跳过 DQ-005/010/011）、`columns.company_column`（`单位` 列）。
- 用 account_detail mode 跑了 8 个小文件（约 6 万行）+ 一个 10 万行分片：高 0 / 中 0 / 低 0 / 提示 2。
  10 万行用了 31 秒、峰值 794 MB。
- 和现成 `H08 管理费用` 底稿对：33 个末级科目逐项到分一致；
  **发现 H08-2 明细表合计 = SUM(14:50) 把 3 个非末级行也加了 → 疑似多算**（差额=3 个父级行之和）。
- 写 [FIRST-REAL-TEST.md](FIRST-REAL-TEST.md)。数据没有上传；只记结构 / 数量 / 结果。
- 下一步：等科目余额表来跑 balance-standard；抽凭还没开始。

## 2026-12-31 深夜 — 缝成一个能用的成品：audit-workbench

- 之前那版 `audit-flow`（纯 CLI 编排）被回退。这次重新缝，方向换成**本地工作台**：
  一个标准库 HTTP 服务 + 一个无依赖 HTML 页面，上传账表就自动跑
  `ledger-standard` → `balance-standard` → 闸门 → `worksheet-builder`；另接一个 `evidence-lint` 引文回查。
- 只做编排 + 界面，不把计算挪进去；每个小工具仍独立可跑、可单测。
- 闸门是真的：high → blocked、不出底稿（重跑会先清掉旧底稿）；缺 balance → missing_balance；全绿 → built。
- 顺手修了一个实测出来的真问题：坏 xlsx（不是 zip / 加密）会让 ledger/balance **直接 traceback**，
  现在两个工具的 `workbook.py` 都改成友好报错、exit 2，并各补一个测试。
- 后端只用 `http.server` + `openpyxl`；multipart 用标准库 email 解析（不依赖已废弃的 cgi）。
  中文文件名、真实上传都过了冒烟测试。
- 新增 15 个测试：编排的 built / blocked / missing_balance / error / 重跑清旧底稿，
  HTTP 的 health / example / lint / 列表、multipart 解析、文件名清理、真 HTTP 冒烟。
- 测试总数 84 → 101（ledger +1、balance +1、audit-workbench +15）。
- 前端一切从简，先保证功能；风格以后再调。
- 写进 DECISIONS D-16、README、FLOW、ROADMAP、HANDOFF。

## 2027-01-02 — 底稿重写：按科目三件套

- 用户反馈：默认底稿「连现有的都不如」，要求参考桌面上的实务底稿文件夹重写。
- 看实务底稿结构：按报表项目分科目（E 资产 / F 负债 / G 权益 / H 损益），每科目一个工作簿，
  里面有 底稿目录、X-0 实质性程序表、X 审定表（上期/本期 × 未审/账项调整/重分类调整/审定数、
  变动额 / 变动率 / 原因分析）、X-2 明细表（1–12 月发生额 / 本期未审合计 / 调整 / 审定 / 占比）、
  调整分录汇总、分析表及科目专属测试表。
- 用户拍板：**一个 xlsx 按科目分 sheet**；**上期对比做成可选输入**；**先做通用三件套**
  （程序表 + 审定表 + 明细表）。
- 改动：
  - `worksheet-builder` 重构：13 个 section key = 10 个全局 + `program` / `audit` / `detail`（按一级科目展开）。
  - 编码首位 → 类别：`1/3/5 E`、`2 F`、`4 G`、`6 H`；sheet 名 `Xnn_科目_程序表 / 审定表 / 明细表`。
  - 审定表 12 列（上期/本期各四列 + 变动额 / 变动率 / 原因分析）；损益类用发生额净额（费用正、收入负），
    其余用余额净额；上期数来自新的可选 `--balance-prior-out`。
  - 明细表分两种：损益类 1–12 月发生额 + 合计 + 调整 + 审定 + 占比；其余期初/本期/期末 + 调整 + 审定。
  - 科目 sheet 插在 02 试算平衡表 与 03 审计调整 之间；全局 05–09 重新编号。
  - 修一个 bug：`adjust` 被 exclude 时一张科目 sheet 都不生成（改为独立触发）。
  - 测试 101 → 105（worksheet-builder 14 → 18），样例底稿重新生成（31 张 sheet）。
  - 工作台 flow.py 的 next_actions 旧文案 09/10 → 07/08。
- 用户同时提了后续方向（已写进 HANDOFF/ROADMAP）：工作台选表拼接 UI、调整层、
  template-import、模型无关的 AI API 层。


## 2027-01-02 — AI 提 mapping（mapping-suggest）+ 兜底层 extras

- 用户需求：「账映射到模版还是纯代码，改成 AI 判断账的格式再映射」。
- 新增 `tools/mapping-suggest` v0.1：
  - `profile.py` 读表头画像（sheet 名、前 12 行、每列统计）与表头指纹；
  - `ai.py` 模型无关的最小客户端（OpenAI 兼容 / Anthropic，标准库 urllib，环境变量 `OAK_AI_*`）；
  - `suggest.py` 提示词 + JSON 解析 + 规范化 + `validate_mapping` 校验 + 最多重试 1 次 + `meta` 记录；
  - `cache.py` 表头指纹缓存（人确认过的 mapping，同格式 0 次 AI）；`cli.py` 写 mapping 与 `.suggest.json`。
- 工作台：`POST /api/mapping/suggest`；上传区 mapping 改可选，加「AI 识别格式 → 提 mapping」按钮，
  建议展示 `uncertain` / `notes` + 可改 textarea；`/api/health` 加 `ai`；提交成功后自动按指纹记住 mapping。
- 兜底层：`ledger-standard` / `balance-standard` 把未映射列原样收进 `extras`（CSV 列 + JSON），不丢、不硬解释。
- 测试：mapping-suggest 51（本地假 AI HTTP 服务器，不联网）、工作台 15 → 24（含一条走真 HTTP 的 /api/mapping/suggest 冒烟）、ledger 25 → 29、balance 21 → 23；
  总数 105 → 171。新增 DECISIONS D-19。

## 2027-01-02 — 改名：审迹 · Shenji

- 项目改名为「审迹 · Shenji」；GitHub repo `open-audit-kit` → `shenji-audit`（旧链接自动跳转）。
- README 加了「关于我」：大学生、在审计行业实习、做着玩；做成提效、没成当作品集；
  不是事务所产品 / 官方模板，别直接拿去签字。
- 四个工具加中文称呼：引文回查 / 序时账标准化 / 科目余额表标准化 / 底稿生成 / 审计工作台。
- 原因：`Open Audit Kit` 太泛且撞名（安全审计、AI agent 监管都有同名项目）；中文名让人一眼知道是干嘛的。
