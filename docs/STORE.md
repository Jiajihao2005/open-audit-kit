# STORE — 账本数据仓库（设计）

> 状态：设计 + v0.1 实现中（2027-01-02）。接手先读 [HANDOFF.md](HANDOFF.md)。
> 这是 ROADMAP v0.2 第 3 项 `store` 的设计文档；决定钉死后，实现再跟上。

## 一句话

把 `ledger-standard` / `balance-standard` 的产出，按客户存进**本机 SQLite**，
带版本可回溯；工作台统一看，不用再翻「一堆文件夹 + 一堆 v1/v2 文件」。

## 为什么

现在账本数据是「文件 + 文件夹」，要查、要比对、要回溯都靠人肉翻。
store 把它变成「一个客户一个 `.sqlite` 文件 + 版本指针」，任何时点都能重建、能回滚。

## 铁律（先钉死，代码不许违反）

1. **代码进仓库，数据永远不进 git** —— 数据目录本机可配，跟「仓库不放真实客户数据」一条线。
2. **金额两位小数字符串，不用 float** —— 沿用 [ledger-entry.schema.json](../templates/ledger-entry.schema.json)
   的 `amount` 定义（`^-?[0-9]+\.[0-9]{2}$`），入库校验、原样存取。
3. **导入即冻结，只追加不覆盖** —— 每个 batch 的行带 `batch_id`，历史永不 UPDATE / DELETE。
4. **每行可回溯** —— 事实行带 `batch_id` → 能指回「哪个文件 / 哪个 sheet / 哪一行」。
5. **读写分离** —— 写走单写连接 + 事务；读走只读连接（`mode=ro` / `query_only`）。
6. **一客户一库** —— 账多就按目录铺多个 `.sqlite`，不塞一个巨型库。

## 存储引擎

SQLite，用 Python 标准库 `sqlite3`：零安装、零第三方依赖、零运维。
一个 `.sqlite` 文件就是一个完整数据库，拷走文件就是拷走整本账。

## 数据目录

默认 `~/.shenji/store/<client>/<client>.sqlite`（可配置）。**永远不进 git**。

```
~/.shenji/store/
  <client-A>/<client-A>.sqlite
  <client-B>/<client-B>.sqlite
```

## 核心表（v0.1 · A2 已落地 DDL）

| 表 | 作用 | 状态 |
| --- | --- | --- |
| `meta` | schema 版本等元信息（系统表） | ✅ |
| `batches` | 一次导入 = 一个来源批次（冻结，sha256 + 识别字段 + merge_status） | ✅ |
| `versions` | 版本指针链（只追加，`parent_version_id` 串起回溯链） | ✅ |
| `current_version` | 单行指针，指向当前版本（系统表） | ✅ |
| `pointer_log` | 指针变更留痕（系统表，rollback 时与 operation_logs 双写） | ✅ |
| `operation_logs` | 通用操作留痕（谁/何时/目标/改前改后/原因） | ✅ |
| `projects` | 项目档案（单机版单项目，project_id 固定值） | ✅ |
| `period_coverage` | 公司×月份覆盖（HC-06 覆盖完整性） | ✅ |
| `entries` | 标准分录行事实表（对齐统一大模板 entries，+extras/status/时间戳） | ✅ |
| `balances` | 科目余额事实表（period_/closing_ + direction + account_level） | 🚧 只建表，导入后续 |
| `vouchers` | 凭证聚合事实表（由 entries 聚合，HC-02 借贷平衡） | ✅ |
| `issues` | 问题事实表（rule_code/location_*/evidence/evidence_check） | 🚧 只建表，导入后续 |
| `mapping_cache` | 表头指纹 → mapping 缓存（7.6 表头指纹） | ✅ |
| `rules` | 规则库（体检灯参数，可先代码常量） | ✅ |
| `project_members` | 成员（权限砍掉清单，建空表） | 🚧 空表 |
| `adjustments` | 调整层（D-07，叠加不是覆盖） | 预留，`adjustment-import` 实现 |

> 只留 `templates/*.schema.json` 定义、v0.1 不建物理表的：`attachments`、`adjustments`、`adjustment_versions`、`workpaper_snapshots`、`ai_call_logs`、`templates`。

### `entries` 字段（对齐 `ledger-standard` 的 `ENTRY_FIELDS`）

`entry_key`、`company`、`period`、`date`、`voucher`、`line`、`summary`、
`account_code`、`account_name`、`debit`、`credit`、`aux`、`src_file`、`src_sheet`、`src_row`，
外加 `batch_id`。主键用自增 `id`，`UNIQUE(batch_id, entry_key)`：同一批次内分录唯一，
跨批次允许重复（不同版本各自存一份，正是「只追加、冻结」的体现）。

## 版本回溯机制

- `batches` 导入即冻结，永不改。
- `versions` 是一条**只追加的链**：`v0（基线）→ v1 → v2 …`，`parent_version_id` 指上一版。
- `current_version` 是单行指针；**回滚 = 把指针往回移一步 + 写 `pointer_log`（和 `operation_logs`），历史一条不删**。
- 查任意版本 = 沿该版本的 parent 链收集 batch，再取这些 batch 的事实行。
- v0.1 只做 `baseline` 版本；`adjustment` 版本（`审定数 = 未审数 + 调整借 − 调整贷`，见
  [ADJUSTMENTS.md](ADJUSTMENTS.md) / DECISIONS D-07）是 `adjustment-import` 的活，接口先留。

## 范围

**v0.1 做**：
- 打开 / 初始化客户库（建表 + schema 版本）。
- 导入一个 `baseline` batch 的 `entries`（金额校验，冻结）。
- 建版本、设当前指针、追加后续版本、回滚指针（留痕）。
- 按版本取 `entries`、列版本 / 列批次、只读 SQL 查询入口。

**v0.1 不做**（别假装有）：
- 调整层叠加计算（`adjustment-import`）。
- `balances` / `issues` 的完整导入（只建表）。
- 工作台界面接入（第 2 步）、AI 问数（最后）。

## 与「数据三状态」的关系（DECISIONS D-07）

store 是 D-07 的落点：`未审基线 = v0 的 batch`，`调整层 = adjustment 版本`，
`审定 = 当前版本叠加后的视图`。store 只管「存 + 版本 + 回溯」，算账仍是 `ledger-standard` 的事，
AI 不碰数字。
