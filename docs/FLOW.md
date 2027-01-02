# 整个流程：一条线看懂

> 写给第一次看到这个仓库的人。
>
> ✅ **2026-12-31 更新**：闸门有了 —— `audit-workbench` 上传账表后自动跑完整条线，
> high 问题会拦住、不生成底稿。（直接调 `worksheet-builder` 仍是只渲染、不检查。）

## 一句话

**客户给两张表（序时账、科目余额表）→ 机器检查、算平、对账 → 生成一套默认审计底稿 → 审计师填判断、复核、签字。**

我们不替代审计师：机器做重复的、确定的；人做需要判断的。

## 流水线

```
客户给的原始资料
  序时账.xlsx                                科目余额表.xlsx
      │                                          │
      ▼                                          ▼
  ledger-standard                           balance-standard
  ① 落成标准分录行                          ① 落成标准余额行（带层级）
  ② 还原凭证（按 公司+期间+凭证号 分组）      ② 逐行：期初 + 本期 = 期末
  ③ 科目汇总表（按科目汇总借/贷）             ③ 试算平衡（末级科目）
  ④ 问题清单                                 ④ 与序时账汇总对账
      │                                          │
      └────────────────┬─────────────────────────┘
                       ▼
                  账表勾稽 + 闸门（audit-workbench：high 拦住）
         🔴 有阻断问题 → 停，不能出底稿
         🟡 有需确认项 → 必须人确认并留痕
         🟢 全绿 → 可出底稿
                       ▼
              worksheet-builder
              默认审计底稿 xlsx：全局 10 部分 + 按科目三件套，可开可关
                       ▼
        审计师：审计说明 / 审计结论 / 审计调整 / 抽凭 / 复核签字
```

## 每一步在干什么

| 步骤 | 输入 | 做什么 | 留下什么 |
| --- | --- | --- | --- |
| 1 | 序时账 xlsx + `mapping.json` | 把公司的列名对到固定字段；解析日期 / 金额；还原成凭证 | `standard_entries.csv`（标准分录，带源行）、`vouchers.json`、`subject_summary.csv`、`issues.json` |
| 2 | 科目余额表 xlsx + `mapping.json` | 标准余额行；算层级；试算平衡；和序时账汇总对账 | `balances.json`、`issues.json`、`reconcile.csv` |
| 3 | 上面两边 | 生成默认底稿 | `audit-workbook.xlsx`（全局 10 张 + 每个科目 3 张） |
| 4 | 底稿 | 人写审计说明 / 结论、调整、抽凭、复核签字 | 复核后的底稿 |

`mapping.json` 是什么：一张「公司的列 → 我们的字段」翻译表。例：`"date": "B"` 表示日期在第 B 列。
可以手写，也可以让 `mapping-suggest` 的 AI 看表头提一版（人核对确认后才用）；
AI 只看表头与前几行，不碰金额。没被映射到的列不会丢，原样收进 `extras`（只是存档，不算数）。

## 最后出的那本 xlsx 里有什么

**全局部分（10 张）**：

| 索引 | 工作表 | 谁填 |
| --- | --- | --- |
| 00 | 封面 | 代码 + 手签 |
| 01 | 目录 | 代码 |
| 02 | 试算平衡表 | **代码**（带公式） |
| 03 | 审计调整 | 审计人员（空白模板） |
| 04 | 未更正错报 | 审计人员（空白模板） |
| 05 | 账表勾稽 | **代码** |
| 06 | 抽凭检查表 | 审计人员（空白模板） |
| 07 | 问题清单 | **代码**（每个问题带行号和证据） |
| 08 | 复核记录 | 代码 + 手签 |
| 09 | 使用说明 | 代码 |

**按报表项目分科目（E 资产 / F 负债 / G 权益 / H 损益）**：每个一级科目三张，索引号如 `E01`、`H02`：

| 工作表 | 谁填 |
| --- | --- |
| `Xnn_科目_程序表` | 代码给审计目标、标准程序清单；执行人 / 日期 / 索引人填 |
| `Xnn_科目_审定表` | 数字代码（上期 / 本期 × 未审 / 账项调整 / 重分类调整 / 审定、变动额 / 变动率）；调整与原因分析人填 |
| `Xnn_科目_明细表` | **代码**（损益类 1–12 月发生额；资产 / 负债 / 权益类期初 + 本期 + 期末；含调整列） |

默认全开（「事无巨细」）：全局 10 部分 + 每个科目三件套。`--include` / `--exclude` 选部分
（`program` / `audit` / `detail` 是按科目展开的 key），或者直接在 Excel 里隐藏 sheet。
给了 `--balance-prior-out`（上期科目余额表）就多一列上期数对比。

## 三道闸

> ✅ **已实现（audit-workbench v0.1）**：有 high → `state=blocked`，不出底稿；
> 缺 balance → `missing_balance`；通过才进 `worksheet-builder`。
> 注意：直接调 `worksheet-builder` 仍不检查 issues——闸门只在工作台里。

- 🔴 **阻断（high）**：借贷不平、试算不平、余额表与序时账对不上、金额或日期读不了、
  科目编码为空、缺必填列 → **不能出底稿**。问题里写明哪个文件、哪一行、差多少。
- 🟡 **需确认（medium / low）**：摘要为空、凭证断号、同一凭证日期不一致等 →
  可以出底稿，但要进问题清单、人要确认。
- 🟢 通过 → 才能进 `worksheet-builder`。

> 「通过」只代表**机械上一致**（数字、勾稽、来源都对得上），
> 不代表审计上的「账没问题」。

## 新人照着做（当前版本）

**最省事：直接用工作台。** 在仓库根目录：

```bash
python3 -m pip install openpyxl
PYTHONPATH=tools/audit-workbench/src python3 -m audit_workbench
```

浏览器打开 http://127.0.0.1:8765/，上传样例账表（`tools/worksheet-builder/examples/` 里那 4 个文件）
或直接点「用合成样例试跑」，就能看到检查、闸门和生成的底稿。

**想一步步看每个工具**，照下面三条命令跑：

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

不想跑代码，直接打开仓库里的成品样例：
[`tools/worksheet-builder/examples/audit-workbook.example.xlsx`](../tools/worksheet-builder/examples/audit-workbook.example.xlsx)

## 现在做到哪了

| 东西 | 状态 |
| --- | --- |
| `ledger-standard`（序时账 → 标准分录 / 凭证 / 科目汇总 / 问题） | ✅ v0.1 |
| `balance-standard`（科目余额表 → 试算平衡 / 对账） | ✅ v0.1 |
| `worksheet-builder`（→ 12 部分默认底稿） | ✅ v0.1 |
| `evidence-lint`（AI 写的引文回查原文） | ✅ v0.1 |
| `audit-workbench`（本地工作台：上传账表 → 检查 / 闸门 → 出底稿） | ✅ v0.1 |
| `mapping.json` | ✅ 手写，或 `mapping-suggest`（AI 提 + 人确认 + 表头指纹缓存）；工作台可点按钮 |
| 调整分录接入（未审数 → 调整 → 审定数） | ❌ 未做 |
| AI 写审计说明 / 结论草稿（每次独立调用） | ❌ 未做 |
| 上传别家底稿 / 鉴权 / 审计轨迹 | ❌ 未做 |

## 小词典

- **序时账**：按日期排的全部会计分录流水（一行一条分录）。
- **科目余额表**：每个科目的期初余额、本期借 / 贷发生额、期末余额。
- **科目汇总表**：从序时账按科目汇总出来「本期借 / 贷发生额」——和余额表对本期数用的。
- **勾稽**：两个数应该相等，就把它们对一下（例：期初 + 本期借 − 本期贷 = 期末）。
- **审定表**：每个科目一份的汇总底稿：期初 → 期末未审 → 审计调整 → 期末审定。
- **审计底稿**：审计师做的记录（怎么查的、查到什么、结论、复核签字）。
- **索引号**：给每张底稿编的号，方便互相引用。
