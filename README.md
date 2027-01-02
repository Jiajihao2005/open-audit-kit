# 审迹 · Shenji

> 开源 AI 审计底稿引擎 —— 先把账落成模板，代码算，AI 只做需要想的部分。
>
> 曾用名：Open Audit Kit。仓库：<https://github.com/Jiajihao2005/shenji-audit>
>
> **接手的人 / 下一个 AI 先读：[docs/HANDOFF.md](docs/HANDOFF.md)**（现状、决定、下一步都在仓库里）。

## 关于我

我是大学生，正在审计行业实习。这个项目是做来玩的：

- 做成了：能帮审计同行省一点重复劳动、提一点效率；
- 没做成：就当我的作品集。

不是任何事务所的正式产品，也不是中注协 / 财政部模板；请别直接拿它签字或出具报告。

更多：[文档地图](docs/README.md) · [作者](docs/AUTHOR.md) · [差异化](docs/DIFFERENTIATION.md) · [FAQ](docs/FAQ.md)

## 项目状态（2027-01-02）

**整个流程都在这个仓库里**——从想法到代码到决定：
[FLOW](docs/FLOW.md)（流程）· [PRINCIPLES](docs/PRINCIPLES.md)（原则）· [ROADMAP](docs/ROADMAP.md)（做到哪）·
[HANDOFF](docs/HANDOFF.md)（接手先读）· [DECISIONS](docs/DECISIONS.md)（决定）· [DEVLOG](docs/DEVLOG.md)（过程留痕）·
[CHANGELOG](CHANGELOG.md)（版本）。

**还在做。** 现在是 v0.1（101 个测试）；还缺调整层、抽凭、自定义底稿、AI 判断……
接下来做 `mapping-suggest`、`template-import`（见 [ROADMAP](docs/ROADMAP.md)）。

更新节奏随缘——**有人看、有人用、有人提意见，就更；没人看就当作品集。**
觉得有用：给个 star，或者开个 issue 说你想用它做什么。

## 目标

**让一个实习生，用正常的 Excel / 浏览器，就能把「导账 → 找问题 → 抽凭 → 透视」全走完。**

- 原来要人一根根翻的：导账、找问题、抽凭、看数、出底稿 → 机器 + AI 先做。
- AI 负责发现、提出、初步判断；**最终判断和签字是专业的人**（也可以让 AI 来看、给意见）。
- **融入工作流，不当负担**：不重填一遍表、不学命令、不记 prompt；用他本来就在用的 Excel / 浏览器。

## 我们的分工：代码算，AI 认，人签字

**能用代码的，用代码；不能用代码的，才用 AI。**

- **代码算**：读金额、借贷平衡、汇总、试算、断号、勾稽、比对 —— 算得对、可复现。
- **AI 认**：认表头 / 列映射、认业务语义、写草稿 —— 千变万化的表格靠它。
- **人判断**：结论、调整、签字。
- 不让 AI 直接算账：算术和汇总交给代码，不是让 AI 「看着差不多」。

## 30 秒看懂

**客户给两张表（序时账、科目余额表）→ 机器检查、算平、对账 → 出一套审计底稿 → 审计师复核签字。**

```
（序时账 / 余额表的 mapping.json ← mapping-suggest：AI 看表头提一版，人确认后按表头指纹缓存）
序时账.xlsx       → ledger-standard    → 标准分录 / 还原凭证 / 科目汇总 / 问题清单
科目余额表.xlsx   → balance-standard   → 标准余额 / 试算平衡 / 和序时账对账
                          ↓ 账表勾稽 → 闸门（audit-workbench：high 拦住，不出底稿）
                   → worksheet-builder → 默认底稿：全局 10 部分 + 按科目三件套（可开可关）
                          ↓
                   审计师：审计说明 / 结论 / 调整 / 抽凭 / 复核签字
```

> ✅ **闸门是真的了**：`audit-workbench` 上传账表后自动跑完整条线，
> 有 high 问题 → `state=blocked`、**不生成** `audit-workbook.xlsx`；通过才生成。
> 直接调 `worksheet-builder` 仍是只渲染、不检查 issues。
>
> 📌 **适用范围**：v0.1 只在**合成样例**上跑通过，真实数据只单独验证过 `ledger-standard`；
> 现在的规则都是「账内自洽」型，还没接发票 / 凭证包 OCR / 抽样；
> `mapping.json` 可以手写，也可以让 AI 看表头提一版（`mapping-suggest`，人核对确认后才用；未配 AI 时仍手写）。

没接触过审计的人，看 [docs/FLOW.md](docs/FLOW.md)——整个流程、每一步在干什么、现在做到哪，用大白话写了一遍。

**这个项目公开留痕**：开发过程看 [docs/DEVLOG.md](docs/DEVLOG.md)，
版本看 [CHANGELOG.md](CHANGELOG.md)，决定看 [docs/DECISIONS.md](docs/DECISIONS.md)，
现状和下一步看 [docs/HANDOFF.md](docs/HANDOFF.md)。
同类项目和我们学什么： [docs/RELATED-WORK.md](docs/RELATED-WORK.md)。
第一次真实数据测试： [docs/FIRST-REAL-TEST.md](docs/FIRST-REAL-TEST.md)。

AI 审计最难的从来不是让模型「会说话」，而是让每一句结论都**站得住**：

- **可追溯** —— 能指回原始凭证里的那行字；
- **可复核** —— 人只看证据，就能判断它对不对；
- **可复现** —— 换个模型、换台机器，还能再跑一遍。

这个仓库不打算一上来就做一个大而全的系统。**一次只做好一个小工具**——独立可用、零依赖优先、对模型中立。等它们能在一个真实的审计流程里首尾相接，自然就攒大了。

## 先把账落模板，再让代码算

```
上传的账 → 固定模板（Schema） → 代码校验 / 计算 / 规则 → 需要判断的，才给 AI → 人复核
```

能写规则解决的一律不用模型；AI 只吃「需要思考」的小块，结论必须能过 `evidence-lint`。
详见 [docs/TEMPLATE-FIRST.md](docs/TEMPLATE-FIRST.md)。

## 工具

| 工具 | 一句话 | 状态 |
| --- | --- | --- |
| [evidence-lint](tools/evidence-lint/) · 引文回查 | 每条 finding 的引文，是否真在原文里？ | ✅ v0.1 |
| [ledger-standard](tools/ledger-standard/) · 序时账标准化 | 序时账 → 标准分录 / 还原凭证 / 科目汇总表 / 问题清单 | ✅ v0.1 |
| [balance-standard](tools/balance-standard/) · 科目余额表标准化 | 科目余额表 → 标准余额 / 试算平衡 / 和序时账对账 | ✅ v0.1 |
| [worksheet-builder](tools/worksheet-builder/) · 底稿生成 | 上面两个的产出 → 默认审计底稿：每个科目「程序表 / 审定表 / 明细表」+ 10 个全局部分（可开关） | ✅ v0.1 |
| [mapping-suggest](tools/mapping-suggest/) · 映射建议 | AI 看表头提出 mapping（列 → 字段），代码校验、人确认、表头指纹缓存；**AI 不碰金额** | ✅ v0.1 |
| [audit-workbench](tools/audit-workbench/) · 审计工作台 | 本地工作台：上传账表 → 检查 / 闸门 → 出底稿；带引文回查、AI 识别格式提 mapping | ✅ v0.1 |
| [ledger-entry.schema.json](templates/ledger-entry.schema.json) | 标准分录行的固定模板 | ✅ v0.1 |
| [templates/voucher.schema.json](templates/voucher.schema.json) | 记账凭证的固定模板（草案） | 🚧 draft |
| voucher-extract | 凭证包 → 纯文本语料（PDF / OFD / XLSX / 图片 OCR） | 计划 |
| attachment-count | 「附件 N 件 M 张」与实际件数对账 | 计划 |
| invoice-facts | 发票字段抽取 + 重复发票检测 | 计划 |
| finding-deliver | 问题清单 → Excel + 问题凭证包 | 计划 |
| eval-kit | 脱敏 gold set，量一量检出率 / 误报率 | 计划 |

完整路线见 [docs/ROADMAP.md](docs/ROADMAP.md)，为什么这么定见 [docs/PRINCIPLES.md](docs/PRINCIPLES.md)。

## 一条命令跑起来：audit-workbench

把上面几个小工具缝成一个能用的成品——本地起一个工作台，上传账表，自动跑检查 + 闸门 + 出底稿。

```bash
# 在仓库根目录（先装 openpyxl：python3 -m pip install openpyxl）
PYTHONPATH=tools/audit-workbench/src python3 -m audit_workbench
```

浏览器打开 **http://127.0.0.1:8765/**，上传「序时账 + mapping」（可再给「科目余额表 + mapping」）。
mapping 不必手写：点「AI 识别序时账格式 → 提 mapping」，AI 看表头给一版，人核对（可改）后提交。
有 high 问题会被拦住、不出底稿；通过才生成 `audit-workbook.xlsx`。
AI 要配环境变量（`OAK_AI_BASE_URL` / `OAK_AI_MODEL`，可选 `OAK_AI_API_KEY`、`OAK_AI_PROTOCOL=openai|anthropic`），
详见 [tools/audit-workbench/](tools/audit-workbench/) 与 [tools/mapping-suggest/](tools/mapping-suggest/)。

## 现在能用的：ledger-standard

**序时账 xlsx 进 → 标准分录行、还原凭证、科目汇总表、问题清单出。**
给一张 `mapping.json`（列到字段的翻译），全部由代码跑。

```bash
ledger-standard 序时账.xlsx --mapping mapping.json --out ledger-out
```

输出里有一张 **`issues.csv`**：每条都写着「哪个期间、哪张凭证、Excel 哪几行、什么问题、多严重、证据是什么」。
这是最重要的交付物——标准表只是数据源。详见 [tools/ledger-standard/](tools/ledger-standard/)。

## 再往上一层：科目余额表 → 默认审计底稿

```bash
# 1) 科目余额表：标准余额 + 试算平衡 + 和序时账汇总对账
balance-standard 科目余额表.xlsx --mapping balance-mapping.json \
  --out balance-out --ledger-out ledger-out

# 2) 拼成一套默认审计底稿
worksheet-builder --ledger-out ledger-out --balance-out balance-out \
  --out audit-workbook.xlsx
#    可选：--balance-prior-out prior-balance-out 给上期科目余额表，审定表多一列上期对比
```

底稿**按报表项目分科目**（E 资产 / F 负债 / G 权益 / H 损益）：每个一级科目三张——
**程序表、审定表、明细表**；外加 10 个全局部分：封面、目录、试算平衡表、审计调整、未更正错报、
账表勾稽、抽凭检查表、问题清单、复核记录、使用说明。用 `--include` / `--exclude` 挑，
或者直接在 Excel 里隐藏。**数字全是代码填的；审计说明、结论、调整、抽凭留给审计人员。**
详见 [tools/worksheet-builder/](tools/worksheet-builder/)。

## evidence-lint：引文回查

AI 写审计发现时最爱干的事：把原文「意译」成一句更好看的话，然后放进「证据」一栏。
在审计里，那不是证据，那是转述。

`evidence-lint` 只做一件事：**把 findings 里的引文回查原文语料，逐段核对；找不到就红。**

```bash
git clone https://github.com/Jiajihao2005/shenji-audit.git
cd shenji-audit

# 零第三方依赖，可直接安装
python3 -m pip install -e tools/evidence-lint

evidence-lint findings.json --corpus path/to/texts/
```

不安装也能跑：

```bash
PYTHONPATH=tools/evidence-lint/src python3 -m evidence_lint findings.json --corpus path/to/texts/
```

仓库里带了一份合成样例，可以直接试：

```bash
cd tools/evidence-lint
PYTHONPATH=src python3 -m evidence_lint examples/findings.sample.json --corpus examples/corpus --show-pass
```

### 它认的 findings

关键字段是 `evidence`（[最小样例](tools/evidence-lint/examples/findings.sample.json)）：

```json
{
  "findings": [
    {
      "voucher": "记-012",
      "severity": "中",
      "category": "虚假引文示例",
      "title": "把「中性笔」写成「激光笔」",
      "evidence": "发票明细：“A4 打印纸 5 箱、激光笔 2 盒”。"
    }
  ]
}
```

核对规则：

| 规则 | 说明 |
| --- | --- |
| 引文来源 | `evidence` 是数组 → 逐项当引文；是字符串 → 优先取中文引号 `“…”` 内的片段，没有引号才把全段当引文。也可用 `evidence_quotes` 显式给数组。 |
| 省略号 | `……` / `…` / `...` 切开后**每一段**都要在原文找到——不能拿两头真、中间编的句子混过去。 |
| 归一化 | 只忽略空白、全半角差异（NFKC）和大小写。**不改一个字，不做模糊匹配，不做同义词。** |
| 长度 | 单段少于 `--min-len`（默认 6 字）判为「引文过短，不足以核对」。 |
| 输出 | 默认只列失败项 + 汇总；`--json` 给机器读；退出码 0 全过、1 有失败、2 输入有误。 |

输出示例（节选）：

```text
✗ #2 记-012 · 把「中性笔」写成「激光笔」（示例·应失败）
    原文中找不到：A4 打印纸 5 箱、激光笔 2 盒

evidence-lint: 2 findings, 1 passed, 1 failed
提示：找不到引文 ≠ 一定有错；先回原文核实，不要改字去凑。
```

## 边界

- **不**做「和账本聊天的通用 AI 助手」；
- **不**替代审计师判断和签字——工具只负责把「证据站不站得住」先筛一遍；
- **不**往仓库里放真实客户数据；
- **不**绑定某一家模型。

## 跑测试

```bash
bash scripts/test_all.sh
```

（需要 `python3` + `openpyxl`；可用 `PYTHON=/path/to/python bash scripts/test_all.sh` 指定解释器。）

## 参与

一个工具一个目录（`tools/<name>/`），自带 README 和测试。想加工具，先开 issue 说清楚：**输入是什么、输出是什么、怎么算对**。
详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## License

[Apache-2.0](LICENSE)
