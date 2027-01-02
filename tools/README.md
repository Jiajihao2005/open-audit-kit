# Tools

每个目录 = 一个能单独用的东西。

| 目录 | 状态 |
| --- | --- |
| [evidence-lint](evidence-lint/) | ✅ v0.1 |
| [ledger-standard](ledger-standard/) | ✅ v0.1 |
| [balance-standard](balance-standard/) | ✅ v0.1 |
| [worksheet-builder](worksheet-builder/) | ✅ v0.1 |
| [mapping-suggest](mapping-suggest/) | ✅ v0.1（AI 看表头提 mapping；人确认后按表头指纹缓存） |
| [audit-workbench](audit-workbench/) | ✅ v0.1（本地工作台：上传账表 → 检查 / 闸门 → 出底稿） |

约定：一个工具只做一件事；README 里写清输入、输出、怎么算对；测试用标准库 `unittest`。
