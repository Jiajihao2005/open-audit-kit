# Templates

上传的账先落成这里的固定模板（JSON），再由代码跑校验和规则；AI 只处理需要判断的小块。

## 统一大模板（唯一事实源，A1 · v0.1）

16 张核心表 schema，共享定义集中在 [defs.schema.json](defs.schema.json)（金额正则、稳定 key 格式、状态枚举）。金额一律两位小数字符串；金额/key 正则只在 defs 定义一次，各表 `$ref` 复用。

| 文件 | 表 | v0.1 |
| --- | --- | --- |
| [projects.schema.json](projects.schema.json) | 项目表 | ✅ 建 |
| [project-members.schema.json](project-members.schema.json) | 项目成员（权限，砍掉清单） | 先空表 |
| [batches.schema.json](batches.schema.json) | 批次表 | ✅ 建 |
| [period-coverage.schema.json](period-coverage.schema.json) | 期间覆盖表 | ✅ 建 |
| [entries.schema.json](entries.schema.json) | 标准分录表 | ✅ 建 |
| [balances.schema.json](balances.schema.json) | 标准余额表 | ✅ 建 |
| [vouchers.schema.json](vouchers.schema.json) | 凭证表 | ✅ 建 |
| [attachments.schema.json](attachments.schema.json) | 附件索引 | 只留定义 |
| [issues.schema.json](issues.schema.json) | 问题表 | ✅ 建 |
| [adjustments.schema.json](adjustments.schema.json) | 调整表 | 只留定义(v0.7) |
| [adjustment-versions.schema.json](adjustment-versions.schema.json) | 调整版本表 | 只留定义(v0.7) |
| [workpaper-snapshots.schema.json](workpaper-snapshots.schema.json) | 底稿快照表 | 只留定义 |
| [operation-logs.schema.json](operation-logs.schema.json) | 操作留痕表 | ✅ 建 |
| [ai-call-logs.schema.json](ai-call-logs.schema.json) | AI 调用台账 | 只留定义 |
| [versions.schema.json](versions.schema.json) | 版本表 | ✅ 建 |
| [rules.schema.json](rules.schema.json) | 规则库 | ✅ 建(可先常量) |
| [templates.schema.json](templates.schema.json) | 底稿/行业模板 | 只留定义 |
| [mapping-cache.schema.json](mapping-cache.schema.json) | 表头指纹缓存 | ✅ 建 |

自测：[test_schemas.py](test_schemas.py)（标准库自写校验器，`python3 test_schemas.py` 全通过）。

## 交换层（导入/导出契约）

| 文件 | 说明 |
| --- | --- |
| [ledger-entry.schema.json](ledger-entry.schema.json) | 标准分录行（ledger-standard 输出，v0.1，交换层 15 字段） |
| [voucher.schema.json](voucher.schema.json) | 记账凭证模板（v0 草案） |
| [voucher.example.json](voucher.example.json) | 合成样例（不是客户数据） |

分层：交换层 ⊆ 大模板（权威口径）⊆ store DDL（物理层，A2 落地）。
设计说明见 [docs/TEMPLATE-FIRST.md](../docs/TEMPLATE-FIRST.md)。
