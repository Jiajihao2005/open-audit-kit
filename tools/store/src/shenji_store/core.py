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
        """导入一个来源批次的标准分录行，冻结。返回 batch_id。"""
        entry_list = list(entries)
        batch_id = self._make_batch_id(client, period, source_file, source_sha256)
        imported_at = _now()
        normalized = [self._normalize_entry(e, imported_at, project_id) for e in entry_list]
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
        return batch_id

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
    def _make_batch_id(
        client: str, period: str, source_file: str, source_sha256: str
    ) -> str:
        h = hashlib.sha1(
            "|".join(
                [client, period, source_file, source_sha256, _now(), secrets.token_hex(2)]
            ).encode("utf-8")
        ).hexdigest()[:12]
        return "sb_" + h

    # ---- 版本 ----

    def current_version(self) -> Optional[str]:
        row = self._conn.execute(
            "SELECT version_id FROM current_version WHERE id = 1"
        ).fetchone()
        return row["version_id"] if row else None

    def create_version(
        self, batch_id: str, *, what_changed: str = "合并", note: str = ""
    ) -> str:
        """在当前指针之上新建一个版本，并把指针指过去。返回 version_id。"""
        row = self._conn.execute(
            "SELECT batch_id, project_id FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise StoreError("batch 不存在：%s" % batch_id)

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
                    json.dumps([batch_id], ensure_ascii=False),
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
        """沿 parent 链收集 batch_id（baseline 一个；adjustment 版本会多个，框架先立好）。"""
        batches: List[str] = []
        cur: Optional[str] = version_id
        seen: set = set()
        while cur and cur not in seen:
            seen.add(cur)
            row = self._conn.execute(
                "SELECT batch_id, parent_version_id FROM versions WHERE version_id = ?",
                (cur,),
            ).fetchone()
            if row is None:
                break
            batches.append(row["batch_id"])
            cur = row["parent_version_id"]
        return batches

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
