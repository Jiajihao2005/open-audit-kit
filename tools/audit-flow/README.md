# audit-flow

> 一条命令把 `ledger-standard` → `balance-standard` → 闸门 → `worksheet-builder` 串起来。

**只做编排，不做新计算。** 它做的全部事：按顺序调这三个工具、把 issue 收拢、
有 high 问题就**拦住不出底稿**、写一个 `flow-status.json`。

## 跑

```bash
audit-flow \
  --ledger 序时账.xlsx --ledger-mapping ledger-mapping.json \
  --balance 科目余额表.xlsx --balance-mapping balance-mapping.json \
  --out flow-out
```

仓库样例（从仓库根目录）：

```bash
PYTHONPATH=tools/audit-flow/src python3 -m audit_flow \
  --ledger tools/worksheet-builder/examples/ledger-2026-07.xlsx \
  --ledger-mapping tools/worksheet-builder/examples/ledger-mapping.json \
  --balance tools/worksheet-builder/examples/balance-2026-07.xlsx \
  --balance-mapping tools/worksheet-builder/examples/balance-mapping.json \
  --out /tmp/flow-out
```

## 状态 / 退出码

| state | 什么意思 | exit |
| --- | --- | ---: |
| `built` | 全过：生成 `audit-workbook.xlsx` | 0 |
| `blocked` | 有 `high` 问题：**不出底稿** | 1 |
| `missing_balance` | 只跑了 ledger，还没给科目余额表 → 还不能出底稿 | 2 |
| `error` | 输入 / mapping 读不了 | 2 |

`high` 就是 ledger / balance 两个工具里的 high（借贷不平、试算不平、对账不一致……）。
**直接调 `worksheet-builder` 仍然不会检查**——闸门只在 `audit-flow` 里。

`medium` / `low` 不会阻止生成，但 `flow-status.json` 里会列出来、`needs_human_confirmation = true`。
**不是**「通过了就能签字」：那只是「没发现机械性的 high 问题」。

## 输出

```
flow-out/
  ledger/                 ledger-standard 的输出
  balance/                balance-standard 的输出
  audit-workbook.xlsx     过闸之后才生成
  audit-workbook.manifest.json
  flow-status.json        state / counts / blockers / warnings / next_actions / steps / 输入 sha256
  logs/                   ledger.log · balance.log · worksheet.log
```

`flow-status.json` 里每条 blocker / warning 带：`source / rule / severity / title / detail /
where（文件、sheet、行号、期间、凭证）/ issue_key`。

## 现在不做的

- 没有 `--allow-blocked`；high 就是拦住。
- 没有界面。一条命令，先跑通。
- 没把 `--include` / `--exclude` 透传给 worksheet-builder（要选 sheet，先直接调它）。
- 没做 `mapping-suggest`：mapping 现在还要手写。
- 缺 balance 时只能停在 `missing_balance`；给了 balance 才能出底稿。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
