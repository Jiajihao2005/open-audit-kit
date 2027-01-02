# Roadmap

> 接手先读 [HANDOFF.md](HANDOFF.md) 和 [DECISIONS.md](DECISIONS.md)。

## 现在：Stage 0 — 开工

- [x] 建立仓库，定下原则
- [x] `evidence-lint` v0.1：把「引文是否在原文里」变成一个可退出码的检查
- [x] `ledger-standard` v0.1：序时账 xlsx → 标准分录行 / 还原凭证 / 科目汇总表 / 问题清单
- [x] `balance-standard` v0.1：科目余额表 → 标准余额行 / 试算平衡 / 与序时账汇总对账
- [x] `worksheet-builder` v0.1：默认审计底稿——按科目三件套（程序表 / 审定表 / 明细表）+ 全局 10 部分，可 `--include` / `--exclude`
- [x] `audit-workbench` v0.1：本地工作台，把上面几个缝成一条线 + 闸门 + 引文回查（最小成品）
- [x] `templates/voucher.schema.json`、`templates/ledger-entry.schema.json`
- [x] 合成样例（`tools/evidence-lint/examples/`、`tools/ledger-standard/examples/`）
- [ ] GitHub Actions 跑通（token 缺 workflow scope，回头补）

## 下一步（v0.2，按顺序）

> 范围约定（2027-01-02）：**v0.2 只收完整序时账** —— 同一公司、同一期间、全部科目/凭证都在一份里，
> 再加同期间科目余额表。**不做分片自动拼接**；`account_detail`（科目明细）只出标准数据，不出完整底稿。
> 「完整」也不等于「正确」，借贷平 / 勾稽照查。

- [x] **1. `mapping-suggest`**（**已完成 2027-01-02**）—— AI 看表头画像（不给全表、不碰金额）提 mapping；
  代码校验 + 人确认 + 表头指纹缓存；认不准的写 `uncertain`；提的 mapping 必须过 `validate_mapping`
- [ ] **2. `template-import`** —— 上传自定义底稿 → AI 认版式 → 人确认 → 代码填数（数字不交给 AI）
- [ ] **3. `store`（SQLite）+ 版本**（进行中，v0.1 骨架已落地，见 [STORE.md](STORE.md)）—— `source_batch` / `version` / `current_version`；
  数据浏览器 + 只读 SQL 控制台；调整是「层」不是覆盖；回滚 = 移动指针 + 留痕
- [ ] **4. `sample-select` / `sample-test`** —— 抽凭（见 [SAMPLING.md](SAMPLING.md)）
- [ ] **5. `adjustment-import`** —— 调整层（见 [ADJUSTMENTS.md](ADJUSTMENTS.md)）
- [ ] **6. `ai-review-notes`** —— 每次独立调用，写审计说明草稿，带证据
- [ ] **7. 问数 / 聊天** —— AI 把问题翻成只读查询 → 代码取数 → 带来源回答（最后做）

已完成的在下面 Stage 0 / Stage 1；**不要**再做 `audit-flow` 那类独立 CLI，也不要自动拼接分片。

## Stage 1 — 数据入口：序时账 → 标准表

- [x] **`ledger-standard`** v0.1 —— xlsx + mapping → 标准分录行 / 还原凭证 / 科目汇总表 / 问题清单
  （12 条 DQ 规则 + 2 条缺口提示：借贷不平、断号、摘要为空、金额/日期读不了……）
- [x] **`balance-standard`** v0.1 —— 科目余额表 → 标准余额行 / 层级 / 试算平衡 / 与序时账本期发生额对账
- [x] **`worksheet-builder`** v0.1 —— 默认审计底稿：按报表项目分科目（E/F/G/H），每个一级科目
  程序表 / 审定表 / 明细表三件套 + 全局 10 部分；全部由代码生成（2027-01-02 按实务底稿重写）
- [x] **`mapping-suggest`** —— AI 看表头 + 几行样例，提一份 mapping；人确认；表头指纹缓存；工作台已接（2027-01-02）
  按「表头指纹」存下来，下次同格式 0 次 AI
- [ ] **格式变换** —— 「方向 + 金额」；多级表头 / 合并单元格；多公司 / 多 sheet
- [ ] **`ai-review-notes`** —— 每个 AI 调用独立（无聊天上下文），只写审计说明 / 结论草稿，带证据
- [ ] **`template-import`** —— 上传别家的底稿，用映射单的方式填空（AI 只提 mapping）
- [ ] **`voucher-extract`** —— 输入一个凭证文件夹（记账凭证 + 附件：PDF / OFD / XLSX / 图片），
   输出统一的 `_ALL.txt` + 每个文件的哈希 + 抽取方式与页码；图片 OCR 可插拔，本地优先。
- [ ] **`invoice-facts`** —— 抽取发票号码、日期、购销方、金额、税额、品名；
   做重复发票号、连号检测。
- [ ] **`finding-deliver`** —— findings JSON → Excel + 问题凭证目录，每条都能带着证据回到原件。

每个工具做的最小验收：**给一个文件夹，出一条命令，得到一个能复核的结果。**
规则筛完剩下的「需要思考的」，才交给 AI——见 [TEMPLATE-FIRST.md](TEMPLATE-FIRST.md)。

## Stage 1.5 — 抽凭 / 选样（详见 [SAMPLING.md](SAMPLING.md)）

- [ ] `sample-select` v0.1 —— 全量统计 + 规则风险信号 + 固定种子随机；
  输出 `sampling-plan.json` + `sampling-request.xlsx`
- [ ] `sample-test` —— 把样本填进 `08_抽凭检查表`；上传附件 → 人填检查结果
- [ ] AI 语义风险层 —— 每科目一个独立任务，只出候选和理由
- [ ] 统计抽样（MUS / 样本量）—— 等重要性等参数定下来以后再做

不凭感觉：**高风险项全选（特定项目）和随机选样（审计抽样）分开**；
AI 只多给候选信号，不替审计师定样本。

## Stage 2 — 评测

`eval-kit`：脱敏 gold set + 评分。

- 先 20–50 张凭证起步，目标几百张；
- 指标：检出率 / 误报率 / 漏报；
- 只收有授权、已脱敏的凭证；
- 换模型、改 prompt 必须回归。

## Stage 3 — 工作台

当小工具能首尾相接，再拼成 `audit-workbench`：从凭证包到复核清单，
人逐条 accept / reject，导出底稿。

- 复核界面
- 审计轨迹（谁在什么时候改了什么）
- 可复现记录（模型、prompt、参数、抽取版本）

## 非目标

- 通用聊天框；
- 自动签字，替代审计判断；
- 一上来做全套审计系统或对接所有财务软件；
- 把真实客户数据放进公开仓库。
