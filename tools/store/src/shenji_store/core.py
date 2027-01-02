"""store 核心：本机 SQLite 账本仓库，版本可回溯。零第三方依赖。"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import urllib.parse
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .schema import DDL, SCHEMA_VERSION

AMOUNT_RE = re.compile(r"^-?[0-9]+\.[0-9]{2}$")

# 单机版一个库一个项目，project_id 固定值（K-08）
DEFAULT_PROJECT_ID = "default"

# 分录必填字段（对齐 ledger-entry.schema.json 的 required，去掉了 account_code/name 二选一）
ENTRY_REQUIRED = (
    "entry_key",
    "company",
    "period",
    "date",
    "voucher",
    "line",
    "summary",
    "debit",
    "credit",
    "src_file",
    "src_sheet",
    "src_row",
)

# 旧 kind（英文）→ 统一大模板 batch_type（中文枚举）
_BATCH_TYPES = ("序时账", "余额表", "凭证包", "发票", "合同", "流水", "其他")
_BATCH_TYPE_MAP = {
    "ledger": "序时账",
    "balance": "余额表",
    "voucher": "凭证包",
    "invoice": "发票",
    "contract": "合同",
    "bank": "流水",
    "other": "其他",
}

# 版本变更类型（what_changed 枚举：合并 / 调整 / 撤销 / 手动）
_WHAT_CHANGED = ("合并", "调整", "撤销", "手动")

# 需要反序列化的 JSON 列（存 TEXT，读回 dict / list）
_JSON_COLUMNS = ("aux", "extras", "source_batches")

# 批次 merge_status 状态机（A3 防呆：received → previewing → merged/blocked/duplicate；reverted 保留）
_MERGE_STATUSES = ("received", "previewing", "blocked", "duplicate", "merged", "reverted")

# update_batch 允许更新的批次字段（白名单，防呆：不许悄悄改 batch_id / project_id / file_sha256）
_BATCH_UPDATE_FIELDS = (
    "detected_company", "detected_tax_id", "period_start", "period_end",
    "row_count", "batch_type", "merge_status", "merged_at", "reverted_at",
    "reverted_by", "note", "scope", "tool", "tool_version",
    "uploaded_by", "file_size",
)


class StoreError(Exception):
    """store 的使用或数据错误。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _batch_type_of(kind: str) -> str:
    """旧英文 kind（或已是中文枚举）→ 统一大模板 batch_type。"""
    if kind in _BATCH_TYPES:
        return kind
    return _BATCH_TYPE_MAP.get(kind, "其他")


def _what_changed_of(kind: str) -> str:
    """旧 kind（baseline/adjustment/… 或已是中文枚举）→ what_changed。"""
    if kind in _WHAT_CHANGED:
        return kind
    return {
        "baseline": "合并",
        "merge": "合并",
        "adjustment": "调整",
        "revert": "撤销",
        "manual": "手动",
    }.get(kind, "手动")


def normalize_amount(value: Any, field: str = "金额") -> str:
    """把金额规范成两位小数字符串。拒绝 float（精度污染）；字符串必须已是两位小数。"""
    if isinstance(value, bool) or value is None:
        raise StoreError("%s 不能为空 / 布尔" % field)
    if isinstance(value, float):
        raise StoreError("%s 不能是 float，金额用字符串或 Decimal：%r" % (field, value))
    if isinstance(value, int):
        return "%d.00" % value
    if isinstance(value, Decimal):
        if value != value:  # NaN
            raise StoreError("%s 不能是 NaN" % field)
        return format(value.quantize(Decimal("0.01")), "f")
    if isinstance(value, str):
        s = value.strip()
        if not AMOUNT_RE.match(s):
            raise StoreError("%s 格式不对，要两位小数如 '12.34'：%r" % (field, value))
        return s
    raise StoreError("%s 类型不支持：%r" % (field, type(value).__name__))


def _to_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise StoreError("%s 不能是布尔" % field)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            raise StoreError("%s 不是整数：%r" % (field, value))
    raise StoreError("%s 类型不支持：%r" % (field, type(value).__name__))


def voucher_key(company: str, period: str, voucher: str) -> str:
    """凭证稳定 key：vk_ + sha1(company|period|voucher)[:12]。"""
    payload = [str(company or ""), str(period or ""), str(voucher or "")]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "vk_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _balance_direction(closing_debit: str, closing_credit: str) -> str:
    """期末余额方向：由期末净额（借−贷）推导。"""
    net = Decimal(closing_debit) - Decimal(closing_credit)
    if net > 0:
        return "借"
    if net < 0:
        return "贷"
    return "平"


def _coverage_status(ledger_batch_id: Any, balance_batch_id: Any) -> str:
    has_ledger = bool(ledger_batch_id)
    has_balance = bool(balance_batch_id)
    if has_ledger and has_balance:
        return "完整"
    if has_ledger or has_balance:
        return "部分"
    return "缺失"


_ISSUE_INSERT_SQL = """
INSERT INTO issues
    (batch_id, issue_key, issue_id, project_id, rule_code, severity, category, title, detail,
     company, period, voucher, location_file, location_sheet, location_rows, evidence,
     evidence_check, status, handler, handled_at, created_at, source)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class Store:
    """一个客户一个 .sqlite 文件。写走单连接 + 事务；读走只读连接。"""

    def __init__(self, path: Any) -> None:
        self.path = Path(path).expanduser()
        self._conn: Optional[sqlite3.Connection] = None

    # ---- 打开 / 建库 ----

    @classmethod
    def open(cls, path: Any) -> "Store":
        store = cls(path)
        store.path.parent.mkdir(parents=True, exist_ok=True)
        new_db = not store.path.exists()
        conn = sqlite3.connect(str(store.path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        store._conn = conn
        if new_db:
            store._create_schema()
        store._check_schema()
        return store

    def _create_schema(self) -> None:
        with self._conn:
            for stmt in DDL:
                self._conn.execute(stmt)
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
                (SCHEMA_VERSION,),
            )

    def _check_schema(self) -> None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            raise StoreError("库里没有 schema 版本（meta 表缺失或损坏）")
        if row["value"] != SCHEMA_VERSION:
            raise StoreError(
                "schema 版本不匹配：库是 %s，代码要 %s" % (row["value"], SCHEMA_VERSION)
            )

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- 导入（冻结）----

    def import_entries(
        self,
        *,
        client: str,
        period: str,
        entries: Iterable[Dict[str, Any]],
        source_file: str = "",
        source_sha256: str = "",
        scope: str = "full_ledger",
        kind: str = "ledger",
        tool: str = "",
        tool_version: str = "",
        note: str = "",
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> str:
        """导入一个来源批次的标准分录行（自建批次），冻结。返回 batch_id。"""
        entry_list = list(entries)
        imported_at = _now()
        batch_id = self._make_batch_id(source_file, source_sha256, imported_at)
        batch_type = _batch_type_of(kind)

        with self._conn:  # 单事务：要么全进，要么都不进
            self._conn.execute(
                """
                INSERT INTO batches
                    (batch_id, project_id, detected_company, period_start, period_end,
                     batch_type, merge_status, file_name, file_sha256,
                     scope, tool, tool_version, uploaded_at, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    project_id,
                    str(client),
                    str(period),
                    str(period),
                    batch_type,
                    "received",
                    source_file,
                    source_sha256,
                    scope,
                    tool,
                    tool_version,
                    imported_at,
                    note,
                ),
            )
            self._insert_entries(batch_id, entry_list, imported_at, project_id)
        return batch_id

    def import_entries_to_batch(
        self,
        *,
        batch_id: str,
        entries: Iterable[Dict[str, Any]],
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> str:
        """把标准分录行绑定到「已存在」的批次（迁移接线用，不新建批次）。返回 batch_id。"""
        self._ensure_batch(batch_id)
        entry_list = list(entries)
        imported_at = _now()
        with self._conn:
            self._insert_entries(batch_id, entry_list, imported_at, project_id)
        return batch_id

    def _ensure_batch(self, batch_id: str) -> None:
        row = self._conn.execute(
            "SELECT batch_id FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise StoreError("batch 不存在：%s" % batch_id)

    def _insert_entries(
        self,
        batch_id: str,
        entry_list: List[Dict[str, Any]],
        imported_at: str,
        project_id: str,
    ) -> None:
        normalized = [self._normalize_entry(e, imported_at, project_id) for e in entry_list]
        self._conn.executemany(
            """
            INSERT INTO entries
                (batch_id, entry_key, entry_id, project_id, company, period, date,
                 voucher, line, summary, account_code, account_name, debit, credit,
                 aux, extras, src_file, src_sheet, src_row, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(batch_id,) + row for row in normalized],
        )

    def import_balances(
        self,
        *,
        batch_id: str,
        balances: Iterable[Dict[str, Any]],
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> int:
        """把 balance-standard 的标准余额行写进 balances（迁移接线用）。返回行数。

        入参行字段对齐 balance-standard 产出：debit/credit/ending_debit/ending_credit、
        level；store 侧映射为 period_debit/period_credit/closing_debit/closing_credit、
        account_level，direction 由期末净额推导。
        """
        self._ensure_batch(batch_id)
        rows = list(balances)
        imported_at = _now()
        normalized = [self._normalize_balance(b, imported_at, project_id) for b in rows]
        with self._conn:
            self._conn.executemany(
                """
                INSERT INTO balances
                    (batch_id, project_id, company, period, account_code, account_name,
                     account_level, direction, opening_debit, opening_credit,
                     period_debit, period_credit, closing_debit, closing_credit,
                     status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(batch_id,) + row for row in normalized],
            )
        return len(normalized)

    def _normalize_balance(
        self, b: Dict[str, Any], created_at: str, project_id: str
    ) -> tuple:
        def amount(key: str) -> str:
            return normalize_amount(b.get(key), key)

        opening_debit = amount("opening_debit")
        opening_credit = amount("opening_credit")
        period_debit = amount("debit")
        period_credit = amount("credit")
        closing_debit = amount("ending_debit")
        closing_credit = amount("ending_credit")
        level = b.get("level")
        account_level = str(level) if level not in (None, "") else ""
        direction = _balance_direction(closing_debit, closing_credit)
        return (
            str(b.get("project_id") or project_id),
            str(b.get("company") or ""),
            str(b.get("period") or ""),
            str(b.get("account_code") or ""),
            str(b.get("account_name") or ""),
            account_level,
            direction,
            opening_debit,
            opening_credit,
            period_debit,
            period_credit,
            closing_debit,
            closing_credit,
            "active",
            created_at,
        )

    def import_vouchers(
        self,
        *,
        batch_id: str,
        vouchers: Iterable[Dict[str, Any]],
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> int:
        """把 ledger-standard 的凭证聚合行写进 vouchers（迁移接线用）。返回行数。"""
        self._ensure_batch(batch_id)
        rows = list(vouchers)
        with self._conn:
            for v in rows:
                company = str(v.get("company") or "")
                period = str(v.get("period") or "")
                voucher_no = str(v.get("voucher") or "")
                self._conn.execute(
                    """
                    INSERT INTO vouchers
                        (batch_id, voucher_key, project_id, company, period, voucher_no,
                         date, summary, attachments_declared_items,
                         attachments_declared_sheets, debit_total, credit_total,
                         line_count, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        voucher_key(company, period, voucher_no),
                        str(v.get("project_id") or project_id),
                        company,
                        period,
                        voucher_no,
                        str(v.get("date") or "") or None,
                        None,
                        None,
                        None,
                        normalize_amount(v.get("debit_total"), "debit_total"),
                        normalize_amount(v.get("credit_total"), "credit_total"),
                        _to_int(v.get("entry_count"), "entry_count"),
                        "active",
                    ),
                )
        return len(rows)

    def import_issues(
        self,
        *,
        batch_id: str,
        issues: Iterable[Dict[str, Any]],
        source: str,
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> int:
        """把工具产出的问题写进 issues（迁移接线用，导入型带 batch_id）。返回行数。"""
        self._ensure_batch(batch_id)
        rows = list(issues)
        imported_at = _now()
        with self._conn:
            for i in rows:
                self._conn.execute(
                    _ISSUE_INSERT_SQL,
                    self._normalize_issue(i, imported_at, project_id, source, batch_id),
                )
        return len(rows)

    def _normalize_issue(
        self,
        i: Dict[str, Any],
        created_at: str,
        project_id: str,
        source: str,
        batch_id: Any,
    ) -> tuple:
        location = i.get("location") or {}
        rows = location.get("rows") or []
        location_rows = json.dumps([int(r) for r in rows], ensure_ascii=False) if rows else "[]"
        issue_key = str(i.get("issue_key") or "")
        if not issue_key:
            raise StoreError("issue 缺 issue_key")
        return (
            batch_id,
            issue_key,
            str(i.get("id") or "") or None,
            str(i.get("project_id") or project_id),
            str(i.get("rule") or i.get("rule_code") or ""),
            str(i.get("severity") or ""),
            str(i.get("category") or "") or None,
            str(i.get("title") or ""),
            str(i.get("detail") or "") or None,
            str(i.get("company") or "") or None,
            str(i.get("period") or "") or None,
            str(i.get("voucher") or "") or None,
            str(location.get("file") or "") or None,
            str(location.get("sheet") or "") or None,
            location_rows,
            str(i.get("evidence") or "") or None,
            None,
            "open",
            None,
            None,
            created_at,
            source,
        )

    def upsert_period_coverage(
        self,
        *,
        company: str,
        period: str,
        ledger_batch_id: Optional[str] = None,
        balance_batch_id: Optional[str] = None,
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> None:
        """公司×月份覆盖 upsert：只补非空侧，coverage_status 由两侧齐全与否推导。"""
        with self._conn:
            row = self._conn.execute(
                "SELECT * FROM period_coverage WHERE project_id = ? AND company = ? AND period = ?",
                (project_id, company, period),
            ).fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO period_coverage
                        (project_id, company, period, ledger_batch_id, balance_batch_id,
                         coverage_status)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        company,
                        period,
                        ledger_batch_id,
                        balance_batch_id,
                        _coverage_status(ledger_batch_id, balance_batch_id),
                    ),
                )
            else:
                new_ledger = ledger_batch_id if ledger_batch_id is not None else row["ledger_batch_id"]
                new_balance = balance_batch_id if balance_batch_id is not None else row["balance_batch_id"]
                self._conn.execute(
                    """
                    UPDATE period_coverage
                    SET ledger_batch_id = ?, balance_batch_id = ?, coverage_status = ?
                    WHERE id = ?
                    """,
                    (new_ledger, new_balance, _coverage_status(new_ledger, new_balance), row["id"]),
                )

    def _normalize_entry(
        self, e: Dict[str, Any], created_at: str, project_id: str
    ) -> tuple:
        for key in ENTRY_REQUIRED:
            if e.get(key) is None or e.get(key) == "":
                raise StoreError("分录缺必填字段：%s" % key)
        if not (e.get("account_code") or e.get("account_name")):
            raise StoreError("account_code 和 account_name 至少要有一个")

        aux = e.get("aux")
        aux_s = None
        if aux not in (None, ""):
            aux_s = json.dumps(aux, ensure_ascii=False)

        extras = e.get("extras")
        extras_s = None
        if extras not in (None, ""):
            extras_s = json.dumps(extras, ensure_ascii=False)

        entry_id = e.get("entry_id")
        entry_id_s = str(entry_id) if entry_id not in (None, "") else None

        return (
            str(e["entry_key"]),
            entry_id_s,
            str(e.get("project_id") or project_id),
            str(e["company"]),
            str(e["period"]),
            str(e["date"]),
            str(e["voucher"]),
            _to_int(e["line"], "line"),
            str(e["summary"]),
            str(e.get("account_code") or ""),
            str(e.get("account_name") or ""),
            normalize_amount(e["debit"], "debit"),
            normalize_amount(e["credit"], "credit"),
            aux_s,
            extras_s,
            str(e["src_file"]),
            str(e["src_sheet"]),
            _to_int(e["src_row"], "src_row"),
            str(e.get("status") or "active"),
            created_at,
        )

    @staticmethod
    def _make_batch_id(file_name: str, file_sha256: str, uploaded_at: str) -> str:
        """批次 id 只锚定「文件身份 + 时间」，不依赖识别结果（client/period）。"""
        h = hashlib.sha1(
            "|".join(
                [file_sha256, file_name, uploaded_at, secrets.token_hex(2)]
            ).encode("utf-8")
        ).hexdigest()[:12]
        return "sb_" + h

    # ---- 批次（A3 上传入口：创建 / 补写识别结果 / 查重）----

    def create_batch(
        self,
        *,
        file_name: str,
        file_sha256: str,
        file_size: Optional[int] = None,
        batch_type: str = "序时账",
        project_id: str = DEFAULT_PROJECT_ID,
        uploaded_by: str = "local",
        note: str = "",
        scope: str = "",
        tool: str = "",
        tool_version: str = "",
    ) -> str:
        """创建一个上传批次（不含 entries），merge_status=received。返回 batch_id。"""
        uploaded_at = _now()
        batch_id = self._make_batch_id(file_name, file_sha256, uploaded_at)
        batch_type = _batch_type_of(batch_type)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO batches
                    (batch_id, project_id, file_name, file_sha256, file_size,
                     uploaded_by, uploaded_at, batch_type, merge_status,
                     note, scope, tool, tool_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    project_id,
                    file_name,
                    file_sha256,
                    int(file_size) if file_size is not None else None,
                    uploaded_by,
                    uploaded_at,
                    batch_type,
                    "received",
                    note,
                    scope,
                    tool,
                    tool_version,
                ),
            )
            self._log_operation(
                action="create_batch",
                target_table="batches",
                target_key=batch_id,
                before_value=None,
                after_value={"merge_status": "received"},
                reason="",
            )
        return batch_id

    def update_batch(self, batch_id: str, **fields: Any) -> None:
        """更新批次的一批字段（白名单 _BATCH_UPDATE_FIELDS）；merge_status 变化时留 operation_log。"""
        bad = [k for k in fields if k not in _BATCH_UPDATE_FIELDS]
        if bad:
            raise StoreError("不能更新这些批次字段：%s" % "、".join(sorted(bad)))
        if not fields:
            return
        if "merge_status" in fields and fields["merge_status"] not in _MERGE_STATUSES:
            raise StoreError(
                "merge_status 只能是 %s（现在是 %r）"
                % ("/".join(_MERGE_STATUSES), fields["merge_status"])
            )
        row = self._conn.execute(
            "SELECT merge_status FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise StoreError("batch 不存在：%s" % batch_id)
        before_status = row["merge_status"]
        after_status = fields.get("merge_status", before_status)
        assignments = ", ".join("%s = ?" % k for k in fields)
        values = list(fields.values()) + [batch_id]
        with self._conn:
            self._conn.execute(
                "UPDATE batches SET %s WHERE batch_id = ?" % assignments, values
            )
            if before_status != after_status:
                self._log_operation(
                    action="update_batch",
                    target_table="batches",
                    target_key=batch_id,
                    before_value={"merge_status": before_status},
                    after_value={"merge_status": after_status},
                    reason="",
                )

    def find_duplicate_by_sha256(self, file_sha256: str) -> Optional[str]:
        """查重：返回与 file_sha256 相同的已有 batch_id；没有返回 None。"""
        row = self._conn.execute(
            "SELECT batch_id FROM batches WHERE file_sha256 = ? ORDER BY uploaded_at LIMIT 1",
            (file_sha256,),
        ).fetchone()
        return row["batch_id"] if row else None

    def get_batch(self, batch_id: str) -> Optional[Dict[str, Any]]:
        """读一个批次的完整行；没有返回 None。"""
        row = self._conn.execute(
            "SELECT * FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        return self._row_to_dict(row) if row else None

    # ---- 项目（A3 绑定校验读 projects）----

    def get_project(self, project_id: str = DEFAULT_PROJECT_ID) -> Optional[Dict[str, Any]]:
        """读一个项目行；没有返回 None。"""
        row = self._conn.execute(
            "SELECT * FROM projects WHERE project_id = ?", (project_id,)
        ).fetchone()
        return self._row_to_dict(row) if row else None

    def current_project(self) -> Optional[Dict[str, Any]]:
        """单机版：返回默认项目（project_id=DEFAULT_PROJECT_ID）。"""
        return self.get_project(DEFAULT_PROJECT_ID)

    def ensure_project(
        self,
        *,
        project_name: str = "默认项目",
        company: str = "",
        company_code: str = "",
        period_start: str = "",
        period_end: str = "",
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> None:
        """确保默认项目存在：不存在则建；存在则按 company/company_code/期间覆盖（单机版一个项目）。"""
        with self._conn:
            row = self._conn.execute(
                "SELECT project_id FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO projects
                        (project_id, project_name, company, company_code, industry,
                         accounting_standard, period_start, period_end, report_type,
                         priority, status, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id, project_name, company, company_code, None,
                        None, period_start, period_end, None, None, "active",
                        "local", _now(),
                    ),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE projects
                    SET company = ?, company_code = ?, period_start = ?, period_end = ?
                    WHERE project_id = ?
                    """,
                    (company, company_code, period_start, period_end, project_id),
                )

    # ---- 版本 ----

    def current_version(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT version_id FROM current_version WHERE id = 1"
        ).fetchone()
        return row["version_id"] if row else None

    def create_version(
        self,
        batch_id: str,
        *,
        what_changed: str = "合并",
        note: str = "",
        source_batches: Optional[Sequence[str]] = None,
    ) -> str:
        """在当前指针之上新建一个快照版本，并把指针指过去。返回 version_id。

        D-02 整包替换：source_batches 缺省为 [batch_id]；传入时表示该快照包含的
        批次集合（一次整包上传的多个 batch）。parent 链只用于回滚历史，不用于取数
        （取数看 source_batches，见 _batches_for_version）。
        """
        row = self._conn.execute(
            "SELECT batch_id, project_id FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise StoreError("batch 不存在：%s" % batch_id)

        if source_batches is None:
            batches = [str(batch_id)]
        else:
            batches = [str(b) for b in source_batches]
            if not batches:
                raise StoreError("source_batches 不能为空")
            if str(batch_id) not in batches:
                raise StoreError(
                    "batch_id 必须包含在 source_batches 中：%s" % batch_id
                )

        with self._conn:
            seq = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM versions"
            ).fetchone()["n"]
            version_id = "v%d" % seq
            parent = self.current_version()
            self._conn.execute(
                """
                INSERT INTO versions
                    (version_id, seq, parent_version_id, batch_id, project_id,
                     version_no, what_changed, source_batches, created_at, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    seq,
                    parent,
                    batch_id,
                    row["project_id"],
                    version_id,
                    _what_changed_of(what_changed),
                    json.dumps(batches, ensure_ascii=False),
                    _now(),
                    note,
                ),
            )
            self._set_current(version_id, note=note, action="merge")
        return version_id

    def rollback_to(self, version_id: str, *, note: str = "") -> None:
        """把指针移回某版本（留痕），不删任何历史。"""
        row = self._conn.execute(
            "SELECT version_id FROM versions WHERE version_id = ?", (version_id,)
        ).fetchone()
        if row is None:
            raise StoreError("版本不存在：%s" % version_id)
        with self._conn:
            self._set_current(version_id, note=note, action="revert")

    def _set_current(self, version_id: str, *, note: str = "", action: str = "merge") -> None:
        old = self.current_version()
        self._conn.execute("DELETE FROM current_version WHERE id = 1")
        self._conn.execute(
            "INSERT INTO current_version (id, version_id) VALUES (1, ?)", (version_id,)
        )
        self._conn.execute(
            """
            INSERT INTO pointer_log (changed_at, from_version_id, to_version_id, note)
            VALUES (?, ?, ?, ?)
            """,
            (_now(), old, version_id, note),
        )
        self._log_operation(
            action=action,
            target_table="versions",
            target_key=version_id,
            before_value={"version_id": old},
            after_value={"version_id": version_id},
            reason=note,
        )

    def _log_operation(
        self,
        *,
        action: str,
        target_table: str,
        target_key: Any,
        before_value: Any,
        after_value: Any,
        reason: str = "",
    ) -> None:
        log_id = "op_" + hashlib.sha1(
            "|".join([action, target_table, str(target_key), _now(), secrets.token_hex(2)]).encode("utf-8")
        ).hexdigest()[:12]
        self._conn.execute(
            """
            INSERT INTO operation_logs
                (log_id, user, action, target_table, target_key, before_value, after_value, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                log_id,
                "local",
                action,
                target_table,
                str(target_key) if target_key is not None else None,
                json.dumps(before_value, ensure_ascii=False) if before_value is not None else None,
                json.dumps(after_value, ensure_ascii=False) if after_value is not None else None,
                reason or None,
                _now(),
            ),
        )

    def _batches_for_version(self, version_id: str) -> List[str]:
        """返回该版本自己的 batch 快照（source_batches JSON；空则退回 [batch_id]）。

        D-02 整包替换：不再沿 parent 链累加祖先 batch；parent 链只用于回滚历史。
        当前版本 = 最新一次上传的完整快照，重传后只看到最新包、看不到旧包。
        """
        row = self._conn.execute(
            "SELECT batch_id, source_batches FROM versions WHERE version_id = ?",
            (version_id,),
        ).fetchone()
        if row is None:
            return []
        raw = row["source_batches"]
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list) and parsed:
                    return [str(b) for b in parsed]
            except (ValueError, TypeError):
                pass
        bid = row["batch_id"]
        return [bid] if bid else []

    # ---- 读取 ----

    def entries_at(self, version_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """取某版本（默认当前）的标准分录行。"""
        vid = version_id or self.current_version()
        if vid is None:
            return []
        batches = self._batches_for_version(vid)
        if not batches:
            return []
        qmarks = ",".join("?" * len(batches))
        rows = self._conn.execute(
            "SELECT * FROM entries WHERE batch_id IN (%s) ORDER BY id" % qmarks,
            batches,
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def entries_at_current(self) -> List[Dict[str, Any]]:
        return self.entries_at()

    def balances_at(self, version_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """取某版本（默认当前）的标准余额行。"""
        vid = version_id or self.current_version()
        if vid is None:
            return []
        batches = self._batches_for_version(vid)
        if not batches:
            return []
        qmarks = ",".join("?" * len(batches))
        rows = self._conn.execute(
            "SELECT * FROM balances WHERE batch_id IN (%s) ORDER BY id" % qmarks,
            batches,
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def balances_at_current(self) -> List[Dict[str, Any]]:
        return self.balances_at()

    def vouchers_at(self, version_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """取某版本（默认当前）的凭证聚合行。"""
        vid = version_id or self.current_version()
        if vid is None:
            return []
        batches = self._batches_for_version(vid)
        if not batches:
            return []
        qmarks = ",".join("?" * len(batches))
        rows = self._conn.execute(
            "SELECT * FROM vouchers WHERE batch_id IN (%s) ORDER BY id" % qmarks,
            batches,
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def vouchers_at_current(self) -> List[Dict[str, Any]]:
        return self.vouchers_at()

    @staticmethod
    def _row_to_dict(r: sqlite3.Row) -> Dict[str, Any]:
        d = {k: r[k] for k in r.keys()}
        for col in _JSON_COLUMNS:
            if col in d and d[col]:
                try:
                    d[col] = json.loads(d[col])
                except (ValueError, TypeError):
                    pass
        return d

    def list_versions(self) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM versions ORDER BY seq"
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_batches(self) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM batches ORDER BY uploaded_at"
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def pointer_history(self) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM pointer_log ORDER BY id"
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def period_coverage(self, project_id: str = DEFAULT_PROJECT_ID) -> List[Dict[str, Any]]:
        """读期间覆盖（HC-06 用）。"""
        rows = self._conn.execute(
            "SELECT * FROM period_coverage WHERE project_id = ? ORDER BY period",
            (project_id,),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_issues(
        self, source: Optional[str] = None, status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """读 issues（可按 source/status 过滤）。"""
        sql = "SELECT * FROM issues"
        conds: List[str] = []
        params: List[Any] = []
        if source:
            conds.append("source = ?")
            params.append(source)
        if status:
            conds.append("status = ?")
            params.append(status)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY id"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def sync_health_issues(self, issues: Iterable[Dict[str, Any]]) -> Dict[str, int]:
        """体检灯幂等写 issues（source=health-check，batch_id 置空）。

        与既有 health-check 问题 diff：新增 → open；既在且已 resolved → 重开为 open；
        既在且 open/confirmed → 保持；本次消失且非 resolved → 置 resolved（auto）。
        返回 {inserted, kept, reopened, resolved}。
        """
        now = _now()
        with self._conn:
            existing = self._conn.execute(
                "SELECT * FROM issues WHERE source = 'health-check'"
            ).fetchall()
            existing_by_key = {r["issue_key"]: r for r in existing}
            wanted: set = set()
            inserted = kept = reopened = resolved = 0
            for i in issues:
                key = str(i.get("issue_key") or "")
                wanted.add(key)
                row = existing_by_key.get(key)
                if row is None:
                    self._conn.execute(
                        _ISSUE_INSERT_SQL,
                        self._normalize_issue(i, now, DEFAULT_PROJECT_ID, "health-check", None),
                    )
                    inserted += 1
                elif row["status"] != "open":
                    self._conn.execute(
                        "UPDATE issues SET status = 'open', handled_at = NULL WHERE id = ?",
                        (row["id"],),
                    )
                    reopened += 1
                else:
                    kept += 1
            for key, row in existing_by_key.items():
                if key not in wanted and row["status"] != "resolved":
                    self._conn.execute(
                        "UPDATE issues SET status = 'resolved', handler = 'auto', handled_at = ? WHERE id = ?",
                        (now, row["id"]),
                    )
                    resolved += 1
        return {"inserted": inserted, "kept": kept, "reopened": reopened, "resolved": resolved}

    def update_issue_status(
        self,
        issue_key: str,
        status: str,
        *,
        handler: str = "local",
        evidence_check: Optional[str] = None,
    ) -> None:
        """更新体检灯 issue 状态（处理闭环 A5-10：confirmed/resolved），留痕。"""
        if status not in ("confirmed", "resolved", "open"):
            raise StoreError("issue 状态只能是 confirmed/resolved/open：%r" % status)
        with self._conn:
            row = self._conn.execute(
                "SELECT * FROM issues WHERE issue_key = ? AND source = 'health-check' LIMIT 1",
                (issue_key,),
            ).fetchone()
            if row is None:
                raise StoreError("体检灯 issue 不存在：%s" % issue_key)
            old = row["status"]
            self._conn.execute(
                "UPDATE issues SET status = ?, handler = ?, handled_at = ?, evidence_check = ? WHERE id = ?",
                (status, handler, _now(), evidence_check, row["id"]),
            )
            self._log_operation(
                action="update_issue",
                target_table="issues",
                target_key=issue_key,
                before_value={"status": old},
                after_value={"status": status, "evidence_check": evidence_check},
                reason=evidence_check or "",
            )

    def resolve_issue_by_rule(
        self, rule_code: str, *, source: str, handler: str = "auto"
    ) -> int:
        """把某 source 下指定 rule_code 的所有非 resolved 问题置 resolved。返回更新行数。

        用于「缺口补齐后清掉陈旧 info 级提示」：例如余额表已导入、账表可勾稽时，
        ledger-standard 的 GAP-002「未与科目余额表勾稽」不再成立，置 resolved 而非删除
        （事实表只追加，只改状态、不改事实）。
        """
        with self._conn:
            rows = self._conn.execute(
                "SELECT id, status FROM issues WHERE source = ? AND rule_code = ?",
                (source, rule_code),
            ).fetchall()
            now = _now()
            changed = 0
            for row in rows:
                if row["status"] != "resolved":
                    self._conn.execute(
                        "UPDATE issues SET status = 'resolved', handler = ?, handled_at = ? WHERE id = ?",
                        (handler, now, row["id"]),
                    )
                    changed += 1
            return changed

    def set_gate_status(self, status: str, *, summary: Optional[Dict[str, Any]] = None) -> None:
        """持久化闸门状态（存 meta['gate_status'] JSON）。"""
        value = json.dumps(
            {"status": status, "checked_at": _now(), "summary": summary},
            ensure_ascii=False,
        )
        with self._conn:
            row = self._conn.execute(
                "SELECT key FROM meta WHERE key = 'gate_status'"
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('gate_status', ?)", (value,)
                )
            else:
                self._conn.execute(
                    "UPDATE meta SET value = ? WHERE key = 'gate_status'", (value,)
                )

    def get_gate_status(self) -> Optional[Dict[str, Any]]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'gate_status'"
        ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return None

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        """只读 SQL 查询。用只读连接，写操作会被 SQLite 拒绝。"""
        uri = "file:" + urllib.parse.quote(str(self.path)) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()
