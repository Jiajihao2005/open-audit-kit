# Changelog

格式参照 [Keep a Changelog](https://keepachangelog.com/)；日期 ISO（Asia/Shanghai）。

## [Unreleased]

### Planned（按顺序）

- 稳定 ID：`issue_key` / `entry_key` 用 hash，重跑不变
- `adjustment-import` + 调整层（未审 baseline + 调整单）
- `audit-flow`：一条命令 + 红黄绿闸门 + `flow-status.json`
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
