# balance-standard

> 科目余额表 xlsx → 标准余额行（带层级 / 末级标记）+ 试算平衡检查 + 与序时账汇总对账。

`ledger-standard` 管**发生额**，`balance-standard` 管**余额**。两份都对上，后面的审定表才有底。

## 跑

```bash
balance-standard 科目余额表.xlsx --mapping balance-mapping.json --out balance-out
```

顺手和 `ledger-standard` 的序时账汇总对账（推荐一起跑）：

```bash
balance-standard 科目余额表.xlsx --mapping balance-mapping.json --out balance-out \
  --ledger-out ledger-out
```

完整可跑的合成样例见 [`../worksheet-builder/examples/`](../worksheet-builder/examples/)：

```bash
python3 ../worksheet-builder/examples/make_example.py
balance-standard ../worksheet-builder/examples/balance-2026-07.xlsx \
  --mapping ../worksheet-builder/examples/balance-mapping.json \
  --out /tmp/balance-out --ledger-out /tmp/ledger-out
```

退出码：`0` 没有达到 `--fail-on` 级别的问题；`1` 有；`2` 输入 / 映射读不了。
默认 `--fail-on high`。`--fail-on never` 永不失败。

## 输入：`mapping.json`

| 字段 | 说明 |
| --- | --- |
| `company` | 公司 / 账套名 |
| `period` | 会计期间 `YYYY-MM`（必填） |
| `sheet` | sheet 名 |
| `data_start_row` / `data_end_row` | 第一行 / 最后一行数据的 Excel 行号（1 基） |
| `columns.account_code` | 科目编码（必填） |
| `columns.account_name` | 科目名称 |
| `columns.opening_debit` / `opening_credit` | 期初余额 借 / 贷（必填） |
| `columns.debit` / `credit` | 本期发生额 借 / 贷（必填） |
| `columns.ending_debit` / `ending_credit` | 期末余额 借 / 贷（必填） |
| `skip_rows_if_contains` | 任意单元格含这些词的行跳过；跳过的行记进 `excluded_rows.csv` |

映射单可手写，也可用 [`mapping-suggest`](../mapping-suggest/) 让 AI 看表头提一版（`--kind balance`），人确认后再用。

**兜底层 `extras`**：没被任何字段映射到的列，原值按列收进每行的 `extras`（JSON 对象）——不丢、不硬解释。
key 用该列的表头文字（重名加 `[列字母]`；没表头用列字母）；空值不写。`extras` 不进任何规则、不算数。

金额口径与 `ledger-standard` 一致：`Decimal`，元，到分；空 / 横杠 = 0；允许负数。
期初 / 期末是 **借、贷两列**（不是「方向 + 金额」）；`方向 + 金额` 的格式下一版支持。

## 层级怎么来的

不用猜：**在表里出现过的科目编码中，最长的前缀就是父级。**
例：`660201` → 父级 `6602` → level 2。
`is_leaf` = 没有子科目的科目；**试算平衡只汇总末级科目**（不然一、二级会重复计）。

## 输出

| 文件 | 是什么 |
| --- | --- |
| `balances.csv` / `balances.json` | 标准余额行：编码 / 名称 / level / parent_code / is_leaf / 六个金额 / extras（未映射列原值，JSON）/ src_row |
| `issues.csv` / `issues.json` | 检查结果（BA-* 与 RC-* 规则），带稳定 `issue_key` |
| `reconcile.csv` | 按科目：余额表借方 / 贷方 vs 序时账汇总借方 / 贷方，差多少，状态 |
| `excluded_rows.csv` | 跳过的行 |
| `run.json` | 统计、试算合计、边界声明 |

## v0.1 的规则

| 规则 | 级别 | 报什么 |
| --- | --- | --- |
| `BA-001` | high | 金额无法解析 |
| `BA-002` | high | 科目编码为空 |
| `BA-003` | high | 科目编码重复 |
| `BA-004` | high | 余额等式不成立：`期初(借−贷) + 本期(借−贷) = 期末(借−贷)` |
| `BA-005` | medium | 上级科目 ≠ 直接下级之和 |
| `BA-006` | high | 试算不平衡（仅末级科目）：期初 / 本期 / 期末三对借贷至少一对不等 |
| `BA-008` | high | 没读到任何数据行 |
| `RC-001` | high | 科目余额表 vs 序时账本期发生额不一致 |
| `RC-002` | high | 序时账有发生额的科目，余额表里找不到 |
| `RC-003` | medium | 余额表有发生额，序时账里没有 |

> 每条 issue 有 `issue_key`（`ik_...`，内容 hash，重跑不变）；`id` 只是展示顺序号。
> `BA-006` 用的是**末级科目**；`BA-005` 用的是直接下级。
> `BA-007` 这个号**没有使用**（保留号，早期草稿留下，别再分配出去）——编号缺口不代表漏了检查。
> 对账比较的是 `ledger-standard` 的 `subject_summary.csv`（按科目编码汇总的 debit_total / credit_total）。

## 已知边界（v0.1）

- 只支持一张 sheet、一个公司、一个期间（period 来自映射单）。
- 只支持借贷两列格式；不处理「方向 + 金额」、多级表头、合并单元格。
- 没有和总账、财务报表交叉核对。
- 对账只覆盖**本期发生额**，不覆盖期初、期末。
- 这仍是数据质量检查，不是审计结论。
