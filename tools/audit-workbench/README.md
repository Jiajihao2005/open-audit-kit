# audit-workbench

> 本地审计工作台：把 `ledger-standard` → `balance-standard` → 闸门 → `worksheet-builder` 缝成一个能用的成品，
> 再加一个 `evidence-lint` 的引文回查入口。**数据只在本机，不联网。**

只做编排和界面，不做新计算。前端一切从简（一个无依赖的 HTML 页面），
后端只用 Python 标准库（`http.server`），唯一第三方依赖是 `openpyxl`。

## 一条命令跑起来

```bash
# 在仓库根目录
PYTHONPATH=tools/audit-workbench/src python3 -m audit_workbench
# 或装了的话：
audit-workbench
```

然后浏览器打开 **http://127.0.0.1:8765/**（加 `--open` 会自动打开）。

- `--host 127.0.0.1`（默认，只本机可访问）
- `--port 8765`
- `--runs workbench-runs`（运行目录，输入 / 输出 / 状态都放这里）
- `--max-upload`（默认 300 MB）

> 用 `python3 -m pip install openpyxl` 装好唯一依赖。

## 能干什么

**账表 → 底稿**：上传「序时账 + mapping」（mapping 可上传，也可点「AI 识别序时账格式 → 提 mapping」），
可选「科目余额表 + mapping」，点一下，后台按顺序跑 `ledger-standard` → `balance-standard` → 闸门 → `worksheet-builder`：

- 🔴 有 high 问题 → **拦住，不出底稿**（state=blocked）；
- 🟡 有中/低问题 → 出底稿，但列进「需确认」；
- 🟢 全绿 → 出 `audit-workbook.xlsx`；
- 只给了序时账 → state=missing_balance（还出不了底稿）。

页面会显示每一步的结果、问题清单（阻断 / 需确认 / 提示）、下一步该干嘛，并可下载所有产物
（底稿、`standard_entries.csv`、`issues.csv`、`reconcile.csv`、日志等）。

**AI 识别格式 → 提 mapping**：选好账表后点按钮，后端调 `mapping-suggest`（AI 只看 sheet 名、前 12 行和每列统计，
不传整表、不碰金额），把建议的 mapping、`uncertain`（AI 不确定的地方）、`notes` 显示出来；
mapping 放在可改的文本框里，提交时用这一份。提交成功后按「表头指纹」记住，同格式下次 0 次 AI。
AI 端点用环境变量配置（在启动工作台之前设）：

| 变量 | 说明 |
| --- | --- |
| `OAK_AI_PROTOCOL` | `openai`（默认，OpenAI 兼容）或 `anthropic` |
| `OAK_AI_BASE_URL` | 如 `http://127.0.0.1:11434/v1`（Ollama）、`https://api.deepseek.com/v1`、`https://api.anthropic.com` |
| `OAK_AI_MODEL` | 模型名 |
| `OAK_AI_API_KEY` | API key（本地模型可空） |
| `OAK_AI_TIMEOUT` | 超时秒数（默认 60） |
| `OAK_AI_CACHE_DIR` | 缓存目录（默认用户缓存目录下的 `open-audit-kit`） |

没配 AI 也能用：mapping 仍然可以上传 / 手写；页面顶部会提示「AI 未配置」。

**引文回查**：上传 findings JSON + 原文语料，跑 `evidence-lint`，逐条标出引文是否真在原文里。

**历史运行**：每次运行一个目录（`workbench-runs/<id>/`），重启服务后记录仍在；
进行中的会被标成 interrupted。

## 输出结构

```
workbench-runs/<run_id>/
  run.json              元信息：id、状态、输入文件名、时间
  inputs/               上传的文件（原文件名，经过清理）
  out/
    flow-status.json    状态：state / steps / blockers / warnings / notices / next_actions / artifacts
    audit-workbook.xlsx 过闸之后才生成
    ledger/             ledger-standard 的输出
    balance/            balance-standard 的输出
    logs/               ledger.log · balance.log · worksheet.log
```

## 接口（/api/*）

| 方法 | 地址 | 干什么 |
| --- | --- | --- |
| GET | `/api/health` | 各工具 / openpyxl 是否可用；`ai` 字段报告 AI 配没配好（不返回 key） |
| GET | `/api/runs` | 历史运行列表 |
| GET | `/api/runs/<id>` | 一次运行的状态（flow 读 out/flow-status.json；lint 读 result.json） |
| GET | `/api/runs/<id>/files/<key>` | 下载产物 |
| POST | `/api/runs` | 上传账表 + mapping，开一次流程（multipart） |
| POST | `/api/runs/example` | 用仓库里的合成样例试跑 |
| POST | `/api/mapping/suggest` | AI 识别格式提 mapping（multipart：`file` + `kind=ledger|balance`，可选 `period` / `company` / `sheet` / `no_cache`）；只提建议，不开流程 |
| POST | `/api/lint` | 引文回查 |
| POST | `/api/lint/example` | 用 evidence-lint 的合成样例回查 |

## 边界 / 设计

- **闸门是真的**：high 问题拦住、不生成底稿；旧的底稿在重跑时会被清掉。
- 直接调 `worksheet-builder` 仍然不检查 issues——闸门只在这个工作台（以及将来重做的 `audit-flow`）里。
- **不是审计结论**：state=built 只代表「没发现机械不一致」，仍需人复核、签字。
- 前端样式从简，先保证功能；风格以后再调。
- 加新工具：在 `flow.py` 里加一个 stage 函数、放到合适位置，界面会自己显示；
  要新接口就在 `server.py` 的 `_route_get` / `_route_post` 里加一条路由。
- **AI 只提 mapping**：`/api/mapping/suggest` 只读表头画像，临时文件在 `TemporaryDirectory` 里处理完即删；
  AI 没配返回 400、AI 调用失败或输出校验不过返回 502。提交的 mapping 不合法时由下游工具照常报错。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

（24 个：编排的 built / blocked / missing_balance / error / 重跑清旧底稿，
HTTP 的 health / example / lint / 列表、multipart 解析、文件名清理、真 HTTP 冒烟；
AI 提 mapping 的 9 条：health 报 AI 状态（不泄露 key）、kind / 文件校验、未配置 400、成功 200、失败 502、
提交后按指纹记住 mapping、样例试跑不写缓存、真 HTTP multipart 冒烟——用本地假 AI HTTP 服务器，不联网。）
