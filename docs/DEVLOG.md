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
- 4 个工具加起来 80 个 unittest。

### 下午：文档 + 交接

- **FLOW.md**：给第一次看仓库的人写的大白话流程 + 小词典。
- **HANDOFF.md**：当前状态、下一步顺序、硬约定、坑。
- **DECISIONS.md**：决定记录（D-01 … D-12）。
- **ADJUSTMENTS.md**：未审基线 + 调整层的设计稿（还没实现）：不重传整本账，
  每轮只传调整单，`审定数 = 未审数 + 调整借 − 调整贷`。
- **AGENTS.md**：给下一个 AI / 工程师的开工说明。
- 加了 DEVLOG（本文件）和 CHANGELOG。

### 还没做（下一步按顺序）

1. 稳定 ID（`issue_key` / `entry_key` 用 hash，重跑不变）
2. `adjustment-import` + 调整层
3. `audit-flow`（一条命令 + 闸门）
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
