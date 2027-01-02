# Changelog

格式参照 [Keep a Changelog](https://keepachangelog.com/)；日期 ISO（Asia/Shanghai）。

## [Unreleased]

### Added

- 稳定 key：`entry_key`（`ek_...`）与 `issue_key`（`ik_...`），内容 hash，重跑不变；跨版本引用用它
- `ledger-standard`：`columns.company_column`（一行一个公司）；`scope: account_detail`（按科目筛的明细：跳过 DQ-005/010/011）
- 第一次真实数据测试记录：[docs/FIRST-REAL-TEST.md](docs/FIRST-REAL-TEST.md)（8 个科目约 6 万行 + 一个 10 万行分片）
- `scripts/test_all.sh` 本地一键跑测试
- `tools/audit-workbench` v0.1 —— 本地工作台：上传账表 → 检查 / 闸门 → 出底稿，另接 `evidence-lint` 引文回查（见 [DECISIONS D-16](docs/DECISIONS.md)）
- `ledger-standard` / `balance-standard`：坏 xlsx（非 zip / 加密）友好报错、exit 2，不再 traceback


### 名字

- 项目改名：**审迹 · Shenji**（曾用名 Open Audit Kit）；GitHub 仓库 `Jiajihao2005/shenji-audit`（旧链接自动跳转）。
- README 加了「关于我」：大学生、审计行业实习、做着玩——做成提效，没成当作品集；不是事务所产品/官方模板。
- 四个工具加中文称呼：引文回查 / 序时账标准化 / 科目余额表标准化 / 底稿生成 / 审计工作台。

### Planned（按顺序）

- `adjustment-import` + 调整层（未审 baseline + 调整单）
- `mapping-suggest`（AI 提 mapping，人确认，表头指纹缓存）
- `sample-select` / `sample-test` 抽凭选样（见 docs/SAMPLING.md）
- `ai-review-notes`（每次独立调用）、`template-import`
- `voucher-extract`、`invoice-facts`、`finding-deliver`、`eval-kit`

## [0.1.0] — 2026-12-31

第一段流水线：序时账 + 科目余额表 → 默认审计底稿。

### Added

- `tools/evidence-lint` v0.1 —— 回查引文是否在原文（省略号 / min-len / NFKC）
- `tools/ledger-standard` v0.1 —— 序时账 → 标准分录 / 还原凭证 / 科目汇总 / 问题清单
- `tools/balance-standard` v0.1 —— 科目余额表 → 标准余额 / 层级 / 试算平衡 / 与序时账对账
- `tools/worksheet-builder` v0.1 —— 12 部分默认审计底稿；`--include` / `--exclude`
- `templates/ledger-entry.schema.json`、`templates/voucher.schema.json`
- 合成样例与成品底稿（`tools/worksheet-builder/examples/audit-workbook.example.xlsx`）
- 文档：`docs/FLOW.md`、`docs/HANDOFF.md`、`docs/DECISIONS.md`、
  `docs/ADJUSTMENTS.md`、`docs/DEVLOG.md`、`AGENTS.md`
- 80 个 unittest（26 + 20 + 20 + 14）

### Known limitations

- 未用真实项目数据验证；全部是合成样例
- 编号不是稳定 key，重跑会变
- 调整层、`audit-flow`、AI mapping、AI 说明都还没做
- 单公司、单期间、只支持「借方列 + 贷方列」的布局
- GitHub Actions 暂缺（token 没有 workflow scope）
