# acceptance — 承接与计划（E1~E4）命令行

审迹 v0.2「承接与计划」的**承接部分**（E1~E4）命令行工具。实习生一条命令即可：

**建台账 / 填约定书 / 填独立性 / 填前后任 / 看状态 / 查留痕**。

只做「字段 + 数据 + 状态机 + 留痕」，**不画 UI、不自创版式**（版式等老板事务所模板）。
AI 草稿（L2）本次用 stub 占位，先落「字段 + 状态 + 留痕」。

> 设计口径见 `团队/设计/v0.2-承接与计划-先想.md` §3、§6、§7；已拍口径见 `档案/DECISIONS.md`「v0.2 承接与计划口径」表（Q2~Q6）。
> 依赖 store 包（`tools/store/src`）。

## 零依赖

Python ≥ 3.9 + 标准库。需要 `shenji_store` 在 `sys.path` 里（见下）。

## 用法

```bash
# 不用安装，直接跑（store 与 acceptance 两个 src 都要进 PYTHONPATH）
PYTHONPATH=tools/store/src:tools/acceptance/src \
  python3 -m acceptance --help
```

### 1. 建台账（E1）

```bash
PYTHONPATH=tools/store/src:tools/acceptance/src python3 -m acceptance ledger /tmp/demo.sqlite \
  --file examples/ledger.json
```

`ledger.json`：项目基本信息 + E1 承接字段（金额两位小数字符串）：

```json
{
  "project_name": "示例科技有限公司 2026 年报审计",
  "company": "示例科技有限公司",
  "company_code": "91330100MA27XXXXXX",
  "period_start": "2026-01",
  "period_end": "2026-12",
  "engagement_type": "年报审计",
  "acceptance_decision": "承接",
  "acceptance_basis": "连续审计，历史配合良好，账套机械层面对齐",
  "client_risk_rating": "中",
  "partner_in_charge": "张三",
  "manager_in_charge": "李四",
  "fee_amount": "80000.00",
  "fee_basis": "按约定一次性支付",
  "report_deadline": "2027-03-31"
}
```

### 2. 填业务约定书（E2）

```bash
# 建草稿，返回 letter_key
... python3 -m acceptance letter /tmp/demo.sqlite --file examples/letter.json
# 签署（姓名 + 角色 + 日期）→ 回写 projects.agreement_signed=已签 + agreement_date
... python3 -m acceptance letter-sign /tmp/demo.sqlite --key <letter_key> --file examples/letter-sign.json
```

`letter.json`（1111 必备条款结构化字段；`statements_covered` / `expected_communications` 是多选 JSON 数组）：

```json
{
  "firm_name": "某某会计师事务所",
  "firm_code": "11000123",
  "company": "示例科技有限公司",
  "company_code": "91330100MA27XXXXXX",
  "audit_objective": "对财务报表发表审计意见",
  "audit_scope_period": "2026-01 至 2026-12",
  "statements_covered": ["资产负债表", "利润表", "现金流量表", "所有者权益变动表", "附注"],
  "reporting_framework": "企业会计准则",
  "mgmt_responsibility": "编制财务报表、建立健全内控、提供审计所需资料",
  "auditor_responsibility": "按中国注册会计师审计准则实施审计并出具报告",
  "report_form": "标准无保留意见审计报告",
  "report_use_restriction": "仅供约定用途",
  "fee_amount": "80000.00",
  "fee_basis": "按约定一次性支付",
  "expected_communications": ["治理层沟通", "关键审计事项"]
}
```

`letter-sign.json`：

```json
{
  "sign_firm_name": "张三",
  "sign_firm_role": "合伙人",
  "sign_client_name": "王五",
  "sign_client_role": "法定代表人",
  "sign_date": "2027-01-05"
}
```

### 3. 填独立性声明（E3）

```bash
... python3 -m acceptance indep /tmp/demo.sqlite --file examples/indep.json
... python3 -m acceptance indep-sign /tmp/demo.sqlite --key <declaration_key> --file examples/indep-sign.json
```

`indep.json`（逐项自查是/否；`other_impairment` 是 JSON 数组）：

```json
{
  "declarant_name": "李四",
  "declarant_role": "经理",
  "economic_interest": "否",
  "loan_guarantee": "否",
  "family_relationship": "否",
  "concurrent_position": "否",
  "other_impairment": [],
  "self_assessment": "独立"
}
```

`indep-sign.json`：

```json
{
  "sign_date": "2027-01-05",
  "partner_review_name": "张三",
  "partner_review_role": "项目负责人",
  "partner_review_date": "2027-01-05"
}
```

### 4. 填前后任沟通（E4）

```bash
# 首次承接无前任 → 自动标 N/A，回写 projects.predecessor_status=无前任N/A
... python3 -m acceptance predecessor /tmp/demo.sqlite --file examples/predecessor-na.json
# 有前任 → 记录函询与回复，按 inquiry_sent/reply_status 派生状态
... python3 -m acceptance predecessor /tmp/demo.sqlite --file examples/predecessor.json
```

`predecessor-na.json`：

```json
{
  "has_predecessor": "否",
  "conclusion": "首次承接，无前任注册会计师，标 N/A",
  "recorder": "李四",
  "record_date": "2027-01-05"
}
```

### 5. 看状态 / 查留痕

```bash
... python3 -m acceptance status /tmp/demo.sqlite
... python3 -m acceptance log /tmp/demo.sqlite --table projects
... python3 -m acceptance log /tmp/demo.sqlite --action agreement_signed
```

## 口径（铁律）

- 金额两位小数字符串（`^-?[0-9]+\.[0-9]{2}$`），计算用 Decimal，禁 float。
- 稳定 key：`el_`/`id_`/`pc_` + sha1 短哈希，一次生成终身不变。
- 工作流表（projects / 三张底稿）允许状态流转，但每次改动写 `operation_logs` 留痕；事实表仍只追加。
- 读写分离：读走只读连接（`store.query`）。
- 签字只落「姓名 + 角色 + 日期」，不做电子签章（Q5）。

## 测试

```bash
PYTHONPATH=tools/store/src:tools/acceptance/src \
  python3 -m unittest discover -s tools/acceptance/tests -v
```
