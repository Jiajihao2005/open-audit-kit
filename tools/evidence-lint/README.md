# evidence-lint

> 回查 AI 审计 finding 里的引文，是否真在原文里。找不到就红。

## 为什么

LLM 写完审计发现，最爱把原文「意译」一下再放进「证据」栏。
在审计里那不是证据，是**转述**。这个工具只做一件事：
把每条 `evidence` 拆成连续片段，逐段在原文语料里找。

它很死板：只忽略空白 / 全半角 / 大小写；**不模糊匹配，不同义词，不改一个字**。

## 安装

零第三方依赖，Python ≥ 3.9。安装需要 pip ≥ 21.3；老 pip 请先 `python3 -m pip install -U pip`。

```bash
python3 -m pip install -e .
# 或者不安装：
PYTHONPATH=src python3 -m evidence_lint --help
```

## 用法

```bash
evidence-lint findings.json --corpus path/to/vouchers/
```

仓库自带合成样例：

```bash
PYTHONPATH=src python3 -m evidence_lint examples/findings.sample.json \
  --corpus examples/corpus --show-pass
```

退出码：`0` 全过 · `1` 有失败 · `2` 输入有问题。

### 选项

| 选项 | 说明 |
| --- | --- |
| `--corpus PATH` / `-c PATH` | 原文语料，文件或目录，可重复。目录里读 `.txt` `.md` `.csv` `.tsv` `.json`。 |
| `--min-len N` | 一段引文最少多少个字（默认 6）；过短判失败——「合计」两个字不叫证据。 |
| `--json` | 输出机器可读 JSON（方便接 CI） |
| `--show-pass` | 同时列出通过的 finding（默认只列失败） |

## findings 的格式

JSON 数组，或带 `findings` 数组的对象。只强制要 `evidence`；`voucher` / `title` 用于显示。

```json
{
  "findings": [
    {
      "voucher": "记-012",
      "severity": "中",
      "category": "科目归集",
      "title": "示例发现",
      "evidence": "发票明细：“A4 打印纸 5 箱、中性笔 2 盒”。",
      "confidence": "高"
    }
  ]
}
```

### `evidence` 的三种写法

1. **字符串**（推荐）：从里面抽 `“…”` `「…」` `『…』` `"…"` 的引号片段来核对；
   如果整段没有引号，就把整段当引文。
2. **字符串数组**：每一项都是一段引文。
3. **`evidence_quotes`: 字符串数组**（显式）：给了它，就只核对它。

### 省略号规则

引文里的 `……`、`…`、`...` 表示省略；**切开的每一段都必须在原文里出现**。
这样「前面照抄、中间编、后面照抄」过不了。

引文首尾包着的引号 / 书名号，若直接找不到，会再试着去掉外层符号找一次。

## 输出

默认（节选）：

```text
✗ #2 记-012 · 把「中性笔」写成「激光笔」（示例·应失败）
    原文中找不到：A4 打印纸 5 箱、激光笔 2 盒

evidence-lint: 2 findings, 1 passed, 1 failed
提示：找不到引文 ≠ 一定有错；先回原文核实，不要改字去凑。
```

`--json` 输出：

```json
{
  "ok": false,
  "findings": 2,
  "passed": 1,
  "failed": 1,
  "results": [
    {
      "index": 0,
      "voucher": "记-012",
      "title": "…",
      "ok": true,
      "problems": [],
      "quotes": [{"text": "…", "ok": true, "files": ["…/voucher-012.txt"], "reason": ""}]
    }
  ]
}
```

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## 已知限制（v0.1）

- 只做逐字回查，不理解语义； paraphrase 过不了是**故意的**。
- 引文里如果含表格抽取造成的大量零散空格，会被空白归一化吸收；
  但换行顺序、OCR 错字对不上，就应当失败，让人回原件看。
- 语料只读文本，不做 PDF/OCR；那是 `voucher-extract` 的事。
