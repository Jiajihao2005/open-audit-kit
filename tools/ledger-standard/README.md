# ledger-standard

> 一份序时账 xlsx → 标准分录行 → 还原凭证 → 科目汇总表，加一张「哪里有什么问题」的问题清单。

这是 Open Audit Kit 的数据入口小工具。它只做确定的事：
解析、分组、求和、对平、查断号、列问题。**它不判断业务实质**——那是后面的事。

## 一条命令

```bash
ledger-standard 序时账.xlsx --mapping mapping.json --out ledger-out
```

合成样例（仓库自带，直接可跑）：

```bash
PYTHONPATH=src python3 -m ledger_standard examples/ledger-2026-07.xlsx \
  --mapping examples/mapping.json --out /tmp/ledger-out
```

退出码：`0` 没有达到 `--fail-on` 级别的问题；`1` 有；`2` 输入 / 映射读不了。
默认 `--fail-on high`（有「高」问题就返回 1，输出文件照写）。`--fail-on never` 永不失败。

## 输入

### 1. 序时账 `.xlsx`

一张 sheet，一行一条分录，借方、贷方各一列。本工具**不**猜列——
映射单必须给：手写，或者用 [`mapping-suggest`](../mapping-suggest/) 让 AI 看表头提一版，人核对确认后再用。

### 2. 映射单 `mapping.json`

看 [examples/mapping.json](examples/mapping.json)，字段：

| 字段 | 说明 |
| --- | --- |
| `company` | 公司 / 账套名 |
| `sheet` | sheet 名 |
| `data_start_row` | 第一行数据的 Excel 行号（1 基，含表头也要数） |
| `data_end_row` | 可选，最后一行数据 |
| `columns.date` | 日期列（必填） |
| `columns.voucher` | 凭证列（必填）；可以写 `记-001`，也可以只写号 |
| `columns.voucher_type` | 可选：凭证类型列（`记` / `收` / `付`…） |
| `columns.summary` | 摘要列 |
| `columns.account_code` / `columns.account_name` | 科目编码 / 名称（至少一个） |
| `columns.debit` / `columns.credit` | 借方 / 贷方金额列（必填） |
| `columns.aux` | 可选：辅助核算，`{"往来单位": "J", "部门": "K"}` |
| `columns.company_column` | 可选：**每行一个公司**（如 `单位` 列）。给了它，就逐行取这个值当 `company`，`company` 字段只是兜底 |
| `scope` | 可选：`full_ledger`（默认）或 `account_detail`（见下） |
| `skip_rows_if_contains` | 整行任意单元格含这些词的，跳过。**跳过的行会记进 `excluded_rows.csv`，不是无声丢。** |

**兜底层 `extras`**：既不是上面任何字段、也不在 `aux` 里的列，**不会丢**——
原值按列收进每条分录的 `extras`（JSON 对象）。key 用该列的表头文字（往上找最近的非空表头；
重名加 `[列字母]`；没表头用列字母）；空值不写。`extras` 只是原值存档：不进任何规则、不算数，
以后确认有用再升成 `aux` 或标准字段。

### `scope: account_detail` —— 按科目筛出来的明细

如果手里的表是**按科目导出的多维明细**（不是完整序时账），凭证的对方科目不在这个文件里：
按凭证汇总的借贷一定不平、凭证号也一定是断的（因为你只拿了子集）。
这时 mapping 里写 `"scope": "account_detail"`，会**跳过 DQ-005 借贷平衡、DQ-010 断号、DQ-011 单行凭证**；
别的检查照旧。此时 `vouchers.json` 是**本科目范围内的凭证组**，不是完整凭证。

### 默认约定（v0.1）

- 金额用 `Decimal`，单位元、到分；空 / 横杠 = 0；允许负数（红字）。
  `1,234.56`、`(1,000.00)`、`￥1，234.56` 都能读。
- 日期读 `2026-07-01` / `2026/7/1` / `2026年7月1日` / `20260701`。
- `period` 由日期取 `YYYY-MM`。
- 凭证号统一成 `类型-三位号`：`记-001`、`记012`、`记 12`→ `记-012`。
- **不猜**：读不了的日期 / 金额、空科目 → 记问题 + 该行不进入标准分录（不硬填）。

## 输出

| 文件 | 是什么 |
| --- | --- |
| `standard_entries.csv` | **标准分录行**：一行一条最细的分录，带源行号（母表） |
| `vouchers.json` | **还原凭证**：按 `公司 + 期间 + 凭证号` 分组；含合计、是否平、每条分录 |
| `subject_summary.csv` | **科目汇总表**：`期间 × 科目` 的借方合计、贷方合计、行数、凭证数 |
| `issues.csv` / `issues.json` | **问题清单**：哪里、什么问题、多严重、证据是什么 |
| `period_summary.csv` | 按期间：分录数、凭证数、借/贷合计、各级问题数 |
| `excluded_rows.csv` | 被跳过的行（命中 `skip_rows_if_contains`）及原因 |
| `run.json` | 统计数字、覆盖边界声明 |

`standard_entries.csv` 的列：

```
entry_id, entry_key, company, period, date, voucher, line, summary,
account_code, account_name, debit, credit, aux, extras,
src_file, src_sheet, src_row
```

`aux` 是映射单里明确点名的辅助核算（`{"往来单位": "示例客户"}`）；
`extras` 是兜底层——没映射到的列的原值（JSON 对象字符串），不丢、不硬解释。
两者都为空时写空串。`vouchers.json` 里每条分录也带着 `aux` / `extras`。

`line` 是同一张凭证里按原始行序的重排号（从 1 开始）。
`src_row` 是它在 Excel 里的行号——任何一条都能回原表。

**稳定 key**：`entry_id`（`E000001`）、`id`（`ISS-0001`）只是按顺序的展示号，重跑会变；
跨版本引用用 `entry_key`（`ek_` + 12 位 hex）和 `issue_key`（`ik_` + 12 位 hex）——内容 hash，重跑不变。

## 问题清单

每条问题都长这样（`issues.json`）：

```json
{
  "id": "ISS-0008",
  "issue_key": "ik_5f2a1c9d4e3b",
  "rule": "DQ-005",
  "severity": "high",
  "category": "data_quality",
  "title": "记-007 借贷不平",
  "detail": "借方合计 2000.00，贷方合计 1800.00，差额 200.00。",
  "company": "示例科技有限公司",
  "period": "2026-07",
  "voucher": "记-007",
  "location": {"file": "ledger-2026-07.xlsx", "sheet": "序时账", "rows": [15, 16]},
  "evidence": "E000013：管理费用—服务费 借 2000.00 / 贷 0.00；…"
}
```

- `severity`: `high` / `medium` / `low` / `info`（高 / 中 / 低 / 提示）
- `location.rows`: 能回去的 Excel 行号（1 基）
- `rule`: 规则编号，可以拿来筛
- `evidence`: 这一条问题所依据的原值（不是模型的转述）

### v0.1 的规则

| 规则 | 级别 | 报什么 |
| --- | --- | --- |
| `DQ-001` | high | 日期无法解析 |
| `DQ-002` | high | 金额无法解析 |
| `DQ-003` | high | 凭证号为空 |
| `DQ-004` | high | 同一行借贷同时有金额 |
| `DQ-005` | high | 凭证借贷不平（按凭证汇总） |
| `DQ-006` | medium | 同一凭证日期不一致 |
| `DQ-007` | high | 科目编码和名称都为空 |
| `DQ-008` | medium | 摘要为空 |
| `DQ-009` | low | 借贷都为 0 |
| `DQ-010` | medium | 凭证断号（按 期间 × 凭证类型） |
| `DQ-011` | low | 一张凭证只有一条分录 |
| `DQ-012` | high | 从 `data_start_row` 起没读到任何数据行 |
| `GAP-001` | info | 序时账缺《会计基础工作规范》第 51 条要求的要素（附件张数、签章等） |
| `GAP-002` | info | 未与科目余额表勾稽，总体完整性未验证 |

没有报「审计疑点」类的业务判断（比如期末大额、整数、异常摘要）——那是
`evidence` + AI 之后的活；v0.1 只把确定性的账先算对、把缺口亮出来。

## 已知边界（v0.1）

- 只支持 `.xlsx`、一个 sheet、一个公司（`company` 来自映射单）。
- 只支持**借方列 + 贷方列**这种布局；「方向 + 金额」两列的还没做。
- 不猜列：映射单可手写，也可用 `mapping-suggest` 让 AI 看表头提一版（代码校验 + 人确认后才用）。
- 只做内部一致性校验：借贷平、断号、日期……**不等于总体完整**；
  没有科目余额表、总账、报表的勾稽。
- 本工具不替代审计判断。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

测试需要 `openpyxl`（读 xlsx）。
