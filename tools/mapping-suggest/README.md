# mapping-suggest

> 让 AI 看账表的**表头与前几行**，判断「哪一列是什么」，提出一份 `mapping.json`；代码校验，人确认后再用。

这是 Open Audit Kit 里「账 → 模板」的翻译层。以前 `mapping.json` 要手写；
现在 AI 先提一版，人核对（可改）后提交。**AI 只提列的位置，不碰金额。**

## 为什么不是「AI 直接读账」

- 读账、算数、写结果：全是代码（ledger-standard / balance-standard），金额用 Decimal。
- AI 只做一件事：看表头画像（sheet 名、前 12 行、每列统计），说「B 列是日期，H 列是借方」。
- AI 的输出先过 `ledger-standard` / `balance-standard` 自己的 `validate_mapping`，
  不过就带着错误信息重试一次；还不过就报错，**不硬用**。
- 不确定的字段让 AI 写进 `uncertain`，不猜。

## 配置（环境变量）

任何 OpenAI 兼容接口 / Anthropic 接口都行，只走标准库 `urllib`：

| 变量 | 说明 |
| --- | --- |
| `OAK_AI_PROTOCOL` | `openai`（默认，兼容 OpenAI Chat Completions）或 `anthropic` |
| `OAK_AI_BASE_URL` | 端点根地址。Ollama：`http://127.0.0.1:11434/v1`；DeepSeek：`https://api.deepseek.com/v1`；Anthropic：`https://api.anthropic.com` |
| `OAK_AI_MODEL` | 模型名，如 `qwen2.5:7b` / `deepseek-chat` / `claude-sonnet-5-5` |
| `OAK_AI_API_KEY` | API key（本地模型可空） |
| `OAK_AI_TIMEOUT` | 超时秒数（默认 60） |
| `OAK_AI_CACHE_DIR` | 缓存目录（默认 macOS `~/Library/Caches/open-audit-kit`，其它 `$XDG_CACHE_HOME` 或 `~/.cache/open-audit-kit`） |

没配 `OAK_AI_BASE_URL` / `OAK_AI_MODEL` 时，命令会提示缺什么（退出码 2）。

## 用法

```bash
# 序时账
PYTHONPATH=src python3 -m mapping_suggest 序时账.xlsx --kind ledger --out mapping.json

# 科目余额表（period 从表头读不出时用 --period 给）
PYTHONPATH=src python3 -m mapping_suggest 科目余额表.xlsx --kind balance --period 2026-07 --out balance-mapping.json

# 人核对过 mapping 之后：按表头指纹记住，同格式下次 0 次 AI
PYTHONPATH=src python3 -m mapping_suggest 序时账.xlsx --kind ledger --out mapping.json --remember

# 再用（人确认过的 mapping）跑标准工具
PYTHONPATH=../ledger-standard/src python3 -m ledger_standard 序时账.xlsx --mapping mapping.json --out ledger-out
```

仓库自带合成样例：

```bash
PYTHONPATH=src python3 -m mapping_suggest ../worksheet-builder/examples/ledger-2026-07.xlsx \
  --kind ledger --out /tmp/mapping.json
```

退出码：`0` 提出了可用的 mapping（看 `uncertain` / `notes`）· `2` 输入读不了 / AI 没配 / AI 输出校验不过。

### 选项

| 选项 | 说明 |
| --- | --- |
| `--kind` / `-k` | `ledger`（序时账）或 `balance`（科目余额表），必填 |
| `--out` / `-o` | output mapping 路径（默认 `<input>.mapping.json`） |
| `--sheet` | 只看这个 sheet（可选） |
| `--period` | 覆盖期间 `YYYY-MM`（balance 用） |
| `--company` | 覆盖公司名 |
| `--no-cache` | 不用缓存，强制调 AI |
| `--remember` | 把这次结果按表头指纹存进缓存（人确认过再用） |

## 产出

- `<out>`：`mapping.json`（给 ledger-standard / balance-standard 用）
- `<out>.suggest.json`（即 `mapping.suggest.json`）：`mapping` + `notes` + `uncertain` + `meta`

`meta` 记录：`model`、`protocol`、`prompt_version`（`mapping-suggest/v1`）、
`input_hash`（sha256 of system + user）、`calls`（每次尝试的 input_hash）、`attempts`、
`fingerprint`（表头指纹）、`cached`、`created_at`、`file`。

## 边界（写清楚，别当它能自动审）

- **只发画像，不发整表**：sheet 名、前 12 行、每列前 200 行的非空/数字计数与前 5 个样例；
  单元格文本截到 40 字。超过 8 个 sheet 只看前 8 个（可 `--sheet` 指定）。
- **AI 不输出金额**：只输出 sheet 名、列字母、起始行、期间 / 公司字符串。
- **每次调用独立**：只带这个任务的表头画像，不带聊天历史。
- **校验用工具自己的规则**：ledger 查必填列（date/voucher/debit/credit + 科目至少一个）、
  scope；balance 查必填金额列和 period 格式；另外检查列不超表宽、不重复用同一列。
- **缓存只存人确认过的**：`--remember`（CLI）或工作台提交成功后自动记；命中缓存仍会再校验一次。
- **表头指纹**：kind + sheet 名 + 前 8 行里「最像表头」的那一行文字；
  数据变了、同格式仍命中；表头改了就重提。
- **「方向 + 余额」两列的余额表**现有格式表达不了：AI 会如实写进 `uncertain`，不硬编。
- **没映射到的列不会丢**：ledger-standard / balance-standard 会把它们原样收进 `extras`（兜底层）。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

测试用本地假 AI HTTP 服务器（标准库 `http.server`），不联网、不花钱；缓存目录用临时目录隔离。
