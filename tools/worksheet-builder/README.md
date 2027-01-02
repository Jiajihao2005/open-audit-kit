# worksheet-builder

> 把 `ledger-standard` + `balance-standard` 的产出，攒成一套**默认审计底稿**（xlsx）。
> 按报表项目分科目（E 资产 / F 负债 / G 权益 / H 损益），每个一级科目三件套：
> **程序表 + 审定表 + 明细表**。全部由代码生成；这一版**不碰 AI**。

## 跑

```bash
worksheet-builder \
  --ledger-out ledger-out --balance-out balance-out \
  --out audit-workbook.xlsx \
  [--balance-prior-out prior-balance-out]     # 可选：上期科目余额表
```

完整样例（合成数据，一条命令链可跑）：

```bash
python3 tools/worksheet-builder/examples/make_example.py

PYTHONPATH=tools/ledger-standard/src python3 -m ledger_standard \
  tools/worksheet-builder/examples/ledger-2026-07.xlsx \
  --mapping tools/worksheet-builder/examples/ledger-mapping.json --out /tmp/ledger-out

PYTHONPATH=tools/balance-standard/src python3 -m balance_standard \
  tools/worksheet-builder/examples/balance-2026-07.xlsx \
  --mapping tools/worksheet-builder/examples/balance-mapping.json \
  --out /tmp/balance-out --ledger-out /tmp/ledger-out

PYTHONPATH=tools/worksheet-builder/src python3 -m worksheet_builder \
  --ledger-out /tmp/ledger-out --balance-out /tmp/balance-out \
  --out /tmp/audit-workbook.xlsx
```

生成出来的样例：[examples/audit-workbook.example.xlsx](examples/audit-workbook.example.xlsx)
（输入是合成数据，不是客户资料）。

## 底稿结构

### 全局部分（10 张 sheet）

| key | 索引 | 工作表 | 内容 | 谁填 |
| --- | --- | --- | --- | --- |
| `cover` | 00 | `00_封面` | 被审计单位、期间、编制 / 复核签署 | 代码 + 手签 |
| `toc` | 01 | `01_目录` | 全部底稿及「已生成 / 未启用」 | 代码 |
| `trial` | 02 | `02_试算平衡表` | 末级科目：期初 / 本期 / 期末 + 余额校验公式 | **代码** |
| `adjust` | 03 | `03_审计调整` | 审计调整分录汇总（空白模板） | 审计人员 |
| `misstatement` | 04 | `04_未更正错报` | 未更正错报汇总（空白模板） | 审计人员 |
| `recon` | 05 | `05_账表勾稽` | 科目余额表 vs 序时账汇总 | **代码** |
| `sample` | 06 | `06_抽凭检查表` | 抽凭检查（空白模板） | 审计人员 |
| `issues` | 07 | `07_问题清单` | ledger / balance 两个工具的问题汇总 | **代码** |
| `review` | 08 | `08_复核记录` | 签署 + 自动检查结果（仅供复核参考） | 代码 + 手签 |
| `notes` | 09 | `09_使用说明` | 来源、边界、重新生成的方法 | 代码 |

### 按科目展开：每个一级科目三张 sheet（`program` / `audit` / `detail`）

科目编码首位决定类别：`1/3/5 → E 资产`、`2 → F 负债`、`4 → G 权益`、`6 → H 损益`。
同一类别内按科目编码排序编号，sheet 名形如 `E01_库存现金_程序表`、`E02_银行存款_审定表`、
`H02_管理费用_明细表`。sheet 顺序：封面 → 目录 → 试算平衡表 → **全部科目三件套** → 03…09 全局 sheet。

| key | 工作表 | 内容 | 谁填 |
| --- | --- | --- | --- |
| `program` | `Xnn_科目_程序表` | 报表项目 / 末级科目、审计目标（认定）、6 条标准实质性程序（执行人 / 日期 / 索引待填） | 代码 + 人 |
| `audit` | `Xnn_科目_审定表` | 上期数(未审) / 账项调整 / 重分类调整 / 上期审定数 · 本期未审数 / 账项调整 / 重分类调整 / 本期审定数 · 变动额 / 变动率 / 原因分析 | 数字代码，调整与原因人填 |
| `detail` | `Xnn_科目_明细表` | 损益类：1–12 月发生额 + 本期未审合计 + 调整 + 审定 + 占比；资产 / 负债 / 权益类：期初 + 本期借 / 贷 + 期末 + 调整 + 审定数 | 数字代码，调整人填 |

**审定数口径**：

- 损益类（6 开头）用**发生额**（借−贷净额；费用为正、收入为负）。
- 资产 / 负债 / 权益类用**余额**（借−贷净额；正 = 借方、负 = 贷方）。
- 明细表按**末级科目**展开；一级科目本身是末级时就是一行。
- 审定表列：`I = F + G + H`（本期审定数），`J = I − E`（变动额），K 变动率为公式；
  上期数没有（没给 `--balance-prior-out`，或上期表里没这个科目）时，E / J / K 留空。

**上期数（可选）**：`--balance-prior-out` 指向上期 `balance-standard` 的输出目录（要它的
`balances.json`）。给了就填审定表的上期列并计算变动额 / 变动率；损益类取上期发生额，
其余取上期期初借方。不给就只有本期，不影响其它 sheet。

「事无巨细」= 全局 10 部分 + 每个科目三件套全在，**不是每格都填满**。
审计说明、审计结论、审计调整、抽凭、复核签字，都是留给人的。

## 选择 / 隐藏要哪些部分

```bash
worksheet-builder --ledger-out ... --balance-out ... --out ... \
  --list-sections                      # 看全部 key（含按科目展开的 program/audit/detail）

worksheet-builder ... --exclude adjust,misstatement,sample
worksheet-builder ... --include cover,toc,trial,program,audit,detail,issues,review,notes
```

- `program` / `audit` / `detail` 是**按科目展开**的：选了它就为每个一级科目各生成一张；
  可以只选其中一两种（例如只要 `audit,detail`）。
- `--include` 默认 `all`（13 个 key 全开）。也可以用 Excel 直接隐藏工作表。
- 每次生成还会写一个 `<out>.manifest.json`：启用了哪些 section（含每张科目 sheet）、行数 / 问题数等。

## 输入契约

- `--ledger-out`：`standard_entries.csv`、`subject_summary.csv`、`issues.json`
- `--balance-out`：`balances.json`、`issues.json`、`reconcile.csv`（要 `balance-standard --ledger-out` 才会有）
- `--balance-prior-out`（可选）：`balances.json`（上期 `balance-standard` 的输出）

## 设计依据

- 《中国注册会计师审计准则第 1131 号——审计工作底稿》要求的底稿要素：
  被审计单位 / 项目 / 期间、审计过程记录、结论、索引号、编制者 / 复核者及日期等
  （[准则全文](http://www.mof.gov.cn/zhengwuxinxi/zhengcefabu/2006zcfb/200805/t20080519_23097.htm)）。
- 中注协 1131 的附录范例（进一步审计程序表、实质性分析程序、问题备忘录、审计工作完成核对表）
  （[附录](https://www.cicpa.org.cn/news/newsaffix/7741_200694_1.pdf)）。
- 实务常见的按报表项目分科目、每科目「程序表 → 审定表 → 明细表」的三件套结构
  （参考实务底稿：底稿目录、X-0 实质性程序表、X 审定表、X-2 明细表、调整分录汇总、分析表）。
  公开参考：[audit-wp-generator](https://github.com/krasus1995/audit-wp-generator)。

> 这是按公开资料重新设计的**我们自己的模板**，不是某家事务所模板的原样照抄。

## 已知边界（v0.1）

- 按**一级科目**展开三件套；还没有「报表项目汇总表」（报表层面合计）。
- 审计调整 / 未更正错报 / 抽凭表是**空白模板**；审定表的调整列、明细表的调整列也留空待填，
  还没有调整单导入（`adjustment-import`）自动填数和勾稽。
- 科目专属测试表（坏账测算、折旧测算、存货计价测试等）未做，先只做通用三件套。
- 上期数只填审定表的上期列；明细表暂无上期对比。
- 没有复核界面、没有审计轨迹、没有用户权限。
- 所有数字来自被审计单位提供的资料：**未审数，未经审计**。
- 试算平衡 / 借贷平衡只能证明内部一致，不能证明总体完整。
- 不替代审计判断，不自动出具任何结论。
- **openpyxl 不会计算公式**：生成的 xlsx 里写的是公式（如 `=ROUND(...)`），不是缓存值；
  用 `data_only=True` 读会得到 `None`。要做程序化校验，先用 Excel / LibreOffice 打开并保存，
  或另写一份算好的值。
- 底稿是**我们自己设计的默认格式**，不是中注协 / 财政部强制模板；正式项目还是要套自家模板
  （`template-import` 未做）。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
