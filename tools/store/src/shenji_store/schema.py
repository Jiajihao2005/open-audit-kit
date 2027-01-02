"""建表 DDL。金额一律 TEXT 存两位小数字符串，不用 float。

对齐统一大模板（A1 的 16 张表）：
- v0.1 建 11 张物理表：projects、batches、period_coverage、entries、balances、
  vouchers、issues、versions、operation_logs、mapping_cache、rules；
- project_members 建空表（权限砍掉清单）；
- 只留定义的 6 张（attachments / adjustments / adjustment_versions /
  workpaper_snapshots / ai_call_logs / templates）不建；
- 系统表 meta / current_version / pointer_log 保留（不在 16 表内）。
"""

SCHEMA_VERSION = "3"

# 顺序重要：先父表后子表。全部 IF NOT EXISTS，可安全重跑。
DDL: list[str] = [
    # 元信息（schema 版本）
    """
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    # 项目（单机版一个库一个项目，project_id 固定值）
    """
    CREATE TABLE IF NOT EXISTS projects (
        project_id          TEXT PRIMARY KEY,
        project_name        TEXT NOT NULL,
        company             TEXT NOT NULL,
        company_code        TEXT,
        industry            TEXT,
        accounting_standard TEXT,
        period_start        TEXT NOT NULL,
        period_end          TEXT NOT NULL,
        report_type         TEXT,
        priority            TEXT,
        status              TEXT NOT NULL,
        created_by          TEXT,
        created_at          TEXT NOT NULL,
        updated_by          TEXT,
        updated_at          TEXT,
        -- v0.2 承接与计划（E1 项目台账扩展列，只追加不迁改；金额两位小数字符串）
        engagement_type        TEXT,
        acceptance_decision    TEXT,
        acceptance_basis       TEXT,
        client_risk_rating     TEXT,
        partner_in_charge      TEXT,
        manager_in_charge      TEXT,
        agreement_signed       TEXT,
        agreement_date         TEXT,
        independence_declared  TEXT,
        predecessor_status     TEXT,
        materiality_confirmed  TEXT,
        plan_approved          TEXT,
        fee_amount             TEXT,
        fee_basis              TEXT,
        report_deadline        TEXT
    )
    """,
    # 来源批次：一次上传 = 一个批次，导入即冻结
    """
    CREATE TABLE IF NOT EXISTS batches (
        batch_id         TEXT PRIMARY KEY,
        project_id       TEXT NOT NULL,
        file_name        TEXT,
        file_sha256      TEXT NOT NULL,
        file_size        INTEGER,
        uploaded_by      TEXT,
        uploaded_at      TEXT NOT NULL,
        detected_company TEXT,
        detected_tax_id  TEXT,
        period_start     TEXT,
        period_end       TEXT,
        row_count        INTEGER,
        batch_type       TEXT NOT NULL,
        merge_status     TEXT NOT NULL,
        merged_at        TEXT,
        reverted_at      TEXT,
        reverted_by      TEXT,
        note             TEXT,
        scope            TEXT,
        tool             TEXT,
        tool_version     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_batches_project ON batches(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_batches_sha256 ON batches(file_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_batches_type ON batches(batch_type)",
    "CREATE INDEX IF NOT EXISTS idx_batches_merge ON batches(merge_status)",
    # 期间覆盖：公司 × 月份（供 HC-06 覆盖完整性）
    """
    CREATE TABLE IF NOT EXISTS period_coverage (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id        TEXT NOT NULL,
        company           TEXT NOT NULL,
        period            TEXT NOT NULL,
        ledger_batch_id   TEXT,
        balance_batch_id  TEXT,
        coverage_status   TEXT NOT NULL,
        last_check_result TEXT,
        UNIQUE(project_id, company, period)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_coverage_company_period ON period_coverage(company, period)",
    # 版本链（只追加；parent_version_id 串起回溯链）
    """
    CREATE TABLE IF NOT EXISTS versions (
        version_id        TEXT PRIMARY KEY,
        seq               INTEGER NOT NULL UNIQUE,
        parent_version_id TEXT,
        batch_id          TEXT NOT NULL REFERENCES batches(batch_id),
        project_id        TEXT,
        version_no        TEXT,
        what_changed      TEXT,
        source_batches    TEXT,
        created_at        TEXT NOT NULL,
        note              TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_versions_parent ON versions(parent_version_id)",
    # 单行指针：指向当前版本
    """
    CREATE TABLE IF NOT EXISTS current_version (
        id         INTEGER PRIMARY KEY CHECK (id = 1),
        version_id TEXT NOT NULL
    )
    """,
    # 指针变更留痕（回滚 = 移指针 + 写这里）
    """
    CREATE TABLE IF NOT EXISTS pointer_log (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        changed_at      TEXT NOT NULL,
        from_version_id TEXT,
        to_version_id   TEXT NOT NULL,
        note            TEXT
    )
    """,
    # 操作留痕（谁 / 何时 / 做了什么 / 前后值；金标准 4「传错 / 改过可查」）
    """
    CREATE TABLE IF NOT EXISTS operation_logs (
        log_id       TEXT PRIMARY KEY,
        project_id   TEXT,
        user         TEXT,
        action       TEXT NOT NULL,
        target_table TEXT,
        target_key   TEXT,
        before_value TEXT,
        after_value  TEXT,
        reason       TEXT,
        created_at   TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_operation_logs_target ON operation_logs(target_table, target_key)",
    "CREATE INDEX IF NOT EXISTS idx_operation_logs_created ON operation_logs(created_at)",
    # 标准分录行事实表（对齐统一大模板 entries + batch_id）
    """
    CREATE TABLE IF NOT EXISTS entries (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id     TEXT NOT NULL REFERENCES batches(batch_id),
        entry_key    TEXT NOT NULL,
        entry_id     TEXT,
        project_id   TEXT,
        company      TEXT NOT NULL,
        period       TEXT NOT NULL,
        date         TEXT NOT NULL,
        voucher      TEXT NOT NULL,
        line         INTEGER NOT NULL,
        summary      TEXT NOT NULL,
        account_code TEXT,
        account_name TEXT,
        debit        TEXT NOT NULL,
        credit       TEXT NOT NULL,
        aux          TEXT,
        extras       TEXT,
        src_file     TEXT,
        src_sheet    TEXT,
        src_row      INTEGER,
        status       TEXT NOT NULL DEFAULT 'active',
        created_at   TEXT NOT NULL,
        updated_at   TEXT,
        UNIQUE(batch_id, entry_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_entries_batch ON entries(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_entries_account ON entries(account_code)",
    "CREATE INDEX IF NOT EXISTS idx_entries_company_period ON entries(company, period)",
    "CREATE INDEX IF NOT EXISTS idx_entries_voucher ON entries(company, period, voucher)",
    # 科目余额事实表（对齐统一大模板 balances；v0.1 只建表，导入后续做）
    """
    CREATE TABLE IF NOT EXISTS balances (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id       TEXT NOT NULL REFERENCES batches(batch_id),
        project_id     TEXT,
        company        TEXT,
        period         TEXT,
        account_code   TEXT,
        account_name   TEXT,
        account_level  TEXT,
        direction      TEXT,
        opening_debit  TEXT,
        opening_credit TEXT,
        period_debit   TEXT,
        period_credit  TEXT,
        closing_debit  TEXT,
        closing_credit TEXT,
        status         TEXT,
        created_at     TEXT,
        UNIQUE(batch_id, account_code, account_level)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_balances_batch ON balances(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_balances_company_period ON balances(company, period)",
    "CREATE INDEX IF NOT EXISTS idx_balances_account ON balances(account_code)",
    "CREATE INDEX IF NOT EXISTS idx_balances_level ON balances(account_level)",
    # 凭证聚合事实表（HC-02 借贷平衡按凭证分组）
    """
    CREATE TABLE IF NOT EXISTS vouchers (
        id                          INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id                    TEXT NOT NULL REFERENCES batches(batch_id),
        voucher_key                 TEXT NOT NULL,
        project_id                  TEXT,
        company                     TEXT NOT NULL,
        period                      TEXT,
        voucher_no                  TEXT NOT NULL,
        date                        TEXT,
        summary                     TEXT,
        attachments_declared_items  INTEGER,
        attachments_declared_sheets INTEGER,
        debit_total                 TEXT NOT NULL,
        credit_total                TEXT NOT NULL,
        line_count                  INTEGER NOT NULL,
        status                      TEXT NOT NULL,
        UNIQUE(batch_id, voucher_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_vouchers_batch ON vouchers(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_vouchers_company_period ON vouchers(company, period)",
    "CREATE INDEX IF NOT EXISTS idx_vouchers_no ON vouchers(voucher_no)",
    # 问题事实表（对齐统一大模板 issues；体检灯 9.5 结果落点；v0.1 只建表，导入后续做）
    """
    CREATE TABLE IF NOT EXISTS issues (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id       TEXT REFERENCES batches(batch_id),
        issue_key      TEXT NOT NULL,
        issue_id       TEXT,
        project_id     TEXT,
        rule_code      TEXT NOT NULL,
        severity       TEXT NOT NULL,
        category       TEXT,
        title          TEXT NOT NULL,
        detail         TEXT,
        company        TEXT,
        period         TEXT,
        voucher        TEXT,
        location_file  TEXT,
        location_sheet TEXT,
        location_rows  TEXT,
        evidence       TEXT,
        evidence_check TEXT,
        status         TEXT NOT NULL,
        handler        TEXT,
        handled_at     TEXT,
        created_at     TEXT NOT NULL,
        source         TEXT NOT NULL,
        UNIQUE(batch_id, issue_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_issues_rule ON issues(rule_code)",
    "CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status)",
    "CREATE INDEX IF NOT EXISTS idx_issues_company_period ON issues(company, period)",
    # 映射缓存：表头指纹 → mapping（7.6 确认过的 mapping 下次同格式 0 次 AI）
    """
    CREATE TABLE IF NOT EXISTS mapping_cache (
        fingerprint  TEXT PRIMARY KEY,
        mapping      TEXT NOT NULL,
        company      TEXT,
        kind         TEXT,
        confirmed_at TEXT,
        hit_count    INTEGER DEFAULT 0
    )
    """,
    # 规则库（体检灯 6 项检查参数；v0.1 可先内嵌常量，建表留位）
    """
    CREATE TABLE IF NOT EXISTS rules (
        rule_code           TEXT PRIMARY KEY,
        version             TEXT,
        enabled             INTEGER,
        applicable_accounts TEXT,
        threshold_params    TEXT
    )
    """,
    # 项目成员（权限砍掉清单，v0.1 空表不动）
    """
    CREATE TABLE IF NOT EXISTS project_members (
        project_id             TEXT NOT NULL,
        user_id                TEXT NOT NULL,
        role                   TEXT NOT NULL,
        assigned_account_scope TEXT,
        assigned_task_scope    TEXT,
        status                 TEXT,
        UNIQUE(project_id, user_id)
    )
    """,
    # ===== v0.2 承接与计划 E2~E4 三张底稿表（工作流表：允许状态流转，每次改动留痕）=====
    # E2 业务约定书（1111 必备条款结构化字段；版式等老板模板）
    """
    CREATE TABLE IF NOT EXISTS engagement_letter (
        id                      INTEGER PRIMARY KEY AUTOINCREMENT,
        letter_key              TEXT NOT NULL UNIQUE,
        project_id              TEXT NOT NULL,
        firm_name               TEXT,
        firm_code               TEXT,
        company                 TEXT,
        company_code            TEXT,
        audit_objective         TEXT,
        audit_scope_period      TEXT,
        statements_covered      TEXT,
        reporting_framework     TEXT,
        mgmt_responsibility     TEXT,
        auditor_responsibility  TEXT,
        report_form             TEXT,
        report_use_restriction  TEXT,
        fee_amount              TEXT,
        fee_basis               TEXT,
        expected_communications TEXT,
        sign_firm_name          TEXT,
        sign_firm_role          TEXT,
        sign_client_name        TEXT,
        sign_client_role        TEXT,
        sign_date               TEXT,
        status                  TEXT NOT NULL,
        created_at              TEXT NOT NULL,
        updated_at              TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_engagement_letter_project ON engagement_letter(project_id)",
    # E3 独立性声明（1111/1121 + 职业道德守则第 4 号；签字落姓名+角色+日期）
    """
    CREATE TABLE IF NOT EXISTS independence_declaration (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        declaration_key     TEXT NOT NULL UNIQUE,
        project_id          TEXT NOT NULL,
        declarant_name      TEXT,
        declarant_role      TEXT,
        economic_interest   TEXT,
        loan_guarantee      TEXT,
        family_relationship TEXT,
        concurrent_position TEXT,
        other_impairment    TEXT,
        self_assessment     TEXT,
        mitigation_note     TEXT,
        sign_date           TEXT,
        partner_review_name TEXT,
        partner_review_role TEXT,
        partner_review_date TEXT,
        status              TEXT NOT NULL,
        created_at          TEXT NOT NULL,
        updated_at          TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_independence_project ON independence_declaration(project_id)",
    # E4 前后任沟通记录（1153 四类函询；无前任标 N/A）
    """
    CREATE TABLE IF NOT EXISTS predecessor_communication (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        comm_key          TEXT NOT NULL UNIQUE,
        project_id        TEXT NOT NULL,
        has_predecessor   TEXT,
        predecessor_firm  TEXT,
        predecessor_cpa   TEXT,
        client_consent    TEXT,
        inquiry_sent      TEXT,
        sent_date         TEXT,
        inquiry_method    TEXT,
        q_change_reason   TEXT,
        q_integrity       TEXT,
        q_disagreement    TEXT,
        q_fraud_ic        TEXT,
        reply_content     TEXT,
        reply_status      TEXT,
        no_reply_handling TEXT,
        conclusion        TEXT,
        recorder          TEXT,
        record_date       TEXT,
        status            TEXT NOT NULL,
        created_at        TEXT NOT NULL,
        updated_at        TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_predecessor_project ON predecessor_communication(project_id)",
]
