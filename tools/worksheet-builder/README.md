# worksheet-builder

> 把 `ledger-standard` + `balance-standard` 的产出，攒成一套**默认审计底稿**（xlsx）。
> 全部由代码生成；这一版**不碰 AI**。

## 跑

```bash
worksheet-builder \
  --ledger-out ledger-out --balance-out balance-out \
  --out audit-workbook.xlsx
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

## 默认底稿：12 个部分，全开

| key | 索引 | 工作表 | 内容 | 谁填 |
| --- | --- | --- | --- | --- |
| `cover` | 00 | `00_封面` | 被审计单位、期间、编制 / 复核签署 | 代码 + 手签 |
| `toc` | 01 | `01_目录` | 全部底稿及「已生成 / 未启用」 | 代码 |
| `trial` | 02 | `02_试算平衡表` | 末级科目：期初 / 本期 / 期末 + 余额校验公式 | **代码** |
| `adjust` | 03 | `03_审计调整` | 审计调整分录汇总（空白模板） | 审计人员 |
| `misstatement` | 04 | `04_未更正错报` | 未更正错报汇总（空白模板） | 审计人员 |
| `audit` | 05 | `05_科目审定表` | 期初 → 期末未审 → 调整 → 期末审定；审计说明 / 结论 | 数字代码，文字审计人员 |
| `detail` | 06 | `06_二级明细表` | 序时账全量分录（含辅助核算、源行） | **代码** |
| `recon` | 07 | `07_账表勾稽` | 科目余额表 vs 序时账汇总 | **代码** |
| `sample` | 08 | `08_抽凭检查表` | 抽凭检查（空白模板） | 审计人员 |
| `issues` | 09 | `09_问题清单` | ledger / balance 两个工具的问题汇总 | **代码** |
| `review` | 10 | `10_复核记录` | 签署 + 自动检查结果（仅供复核参考） | 代码 + 手签 |
| `notes` | 11 | `11_使用说明` | 来源、边界、重新生成的方法 | 代码 |

「事无巨细」= 12 个部分全在，**不是每格都填满**。
审计说明、审计结论、审计调整、抽凭、复核签字，都是留给人的。

## 选择 / 隐藏要哪些部分

```bash
worksheet-builder --ledger-out ... --balance-out ... --out ... \
  --list-sections                      # 看全部 key

worksheet-builder ... --exclude adjust,misstatement,sample
worksheet-builder ... --include cover,toc,trial,audit,detail,recon,issues,review,notes
```

`--include` 默认 `all`。也可以用 Excel 直接隐藏工作表。
每次生成还会写一个 `<out>.manifest.json`：启用了哪些 section、行数 / 问题数等。

## 输入契约

- `--ledger-out`：`standard_entries.csv`、`subject_summary.csv`、`issues.json`
- `--balance-out`：`balances.json`、`issues.json`、`reconcile.csv`（要 `balance-standard --ledger-out` 才会有）

`06_二级明细表` 的辅助核算列（往来单位、部门、项目……）是从 `standard_entries.csv` 的 `aux` 自动展开的。

## 设计依据

- 《中国注册会计师审计准则第 1131 号——审计工作底稿》要求的底稿要素：
  被审计单位 / 项目 / 期间、审计过程记录、结论、索引号、编制者 / 复核者及日期等
  （[准则全文](http://www.mof.gov.cn/zhengwuxinxi/zhengcefabu/2006zcfb/200805/t20080519_23097.htm)）。
- 中注协 1131 的附录范例（进一步审计程序表、实质性分析程序、问题备忘录、审计工作完成核对表）
  （[附录](https://www.cicpa.org.cn/news/newsaffix/7741_200694_1.pdf)）。
- 实务常见的三层结构：明细表 → 测试 / 核查表 → 审定表；
  公开参考：按一级科目生成「审定表 / 明细表 / 凭证检查表 / 坏账测算表」的
  [audit-wp-generator](https://github.com/krasus1995/audit-wp-generator)。

> 这是按公开资料重新设计的**我们自己的模板**，不是某家事务所模板的原样照抄。

## 已知边界（v0.1）

- 模板默认按**末级科目**展开；没有按报表项目汇总的「报表项目审定表」。
- 审计调整 / 未更正错报 / 抽凭表是**空白模板**，还没有填数和抽样逻辑。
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
