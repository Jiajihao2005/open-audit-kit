"""迁移接线：把 ledger-standard / balance-standard 的核心产出写进 store。

职责（§4）：
- ingest_ledger：调 ledger_standard.analyse → entries/vouchers/issues 写进已有批次。
- ingest_balances：调 balance_standard.analyse_balances + reconcile_with_ledger → balances/issues。
- 落 period_coverage（公司 × 月份），再把批次合并进当前版本（create_version）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from balance_standard.core import analyse_balances as analyse_balance
from balance_standard.core import reconcile_with_ledger
from ledger_standard.core import analyse as analyse_ledger

ZERO = Decimal("0.00")


def _fmt(value: Decimal) -> str:
    if value == 0:
        value = ZERO
    return format(value.quantize(Decimal("0.01")), "f")


def ingest_ledger(
    store,
    rows: Iterable[Tuple[int, Sequence[Any]]],
    mapping: dict,
    batch_id: str,
    *,
    source_file: str = "",
    source_sheet: str = "",
    company: str = "",
) -> Any:
    """跑 ledger-standard.analyse，把 entries/vouchers/issues 写进已有批次，落覆盖，合并进当前版本。"""
    result = analyse_ledger(
        rows, mapping, source_file=source_file, source_sheet=source_sheet, company=company
    )
    store.import_entries_to_batch(batch_id=batch_id, entries=result.entries)
    store.import_vouchers(batch_id=batch_id, vouchers=result.vouchers)
    store.import_issues(batch_id=batch_id, issues=result.issues, source="ledger-standard")
    for comp, period in sorted({(e["company"], e["period"]) for e in result.entries}):
        store.upsert_period_coverage(company=comp, period=period, ledger_batch_id=batch_id)
    store.update_batch(batch_id, merge_status="merged")
    store.create_version(batch_id, what_changed="合并")
    return result


def ingest_balances(
    store,
    rows: Iterable[Tuple[int, Sequence[Any]]],
    mapping: dict,
    batch_id: str,
    *,
    source_file: str = "",
    source_sheet: str = "",
    company: Optional[str] = None,
    ledger_summary_rows: Optional[Sequence[dict]] = None,
) -> Any:
    """跑 balance-standard.analyse_balances + reconcile_with_ledger，写 balances/issues，落覆盖，合并进当前版本。"""
    result = analyse_balance(
        rows, mapping, source_file=source_file, source_sheet=source_sheet, company=company
    )
    if ledger_summary_rows is not None:
        reconcile_with_ledger(result, ledger_summary_rows)
    else:
        current_entries = store.entries_at_current()
        if current_entries:
            reconcile_with_ledger(result, _ledger_summary_from_entries(current_entries, result.balances))
    store.import_balances(batch_id=batch_id, balances=result.balances)
    store.import_issues(batch_id=batch_id, issues=result.issues, source="balance-standard")
    for b in result.balances:
        store.upsert_period_coverage(company=b["company"], period=b["period"], balance_batch_id=batch_id)
    store.update_batch(batch_id, merge_status="merged")
    store.create_version(batch_id, what_changed="合并")
    return result


def _ledger_summary_from_entries(
    entries: Sequence[Dict[str, Any]], balance_rows: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """从 store 当前 entries 汇总出与余额表同公司同期（balance-standard 单期）的 subject_summary。"""
    company = balance_rows[0]["company"] if balance_rows else ""
    period = balance_rows[0]["period"] if balance_rows else ""
    agg: Dict[str, Dict[str, Any]] = {}
    for e in entries:
        if company and e.get("company") != company:
            continue
        if period and e.get("period") != period:
            continue
        code = e.get("account_code") or ""
        if not code:
            continue
        bucket = agg.setdefault(
            code,
            {
                "account_code": code,
                "account_name": e.get("account_name") or "",
                "debit_total": ZERO,
                "credit_total": ZERO,
            },
        )
        bucket["debit_total"] += Decimal(str(e.get("debit") or "0"))
        bucket["credit_total"] += Decimal(str(e.get("credit") or "0"))
    return [
        {
            "account_code": code,
            "account_name": bucket["account_name"],
            "debit_total": _fmt(bucket["debit_total"]),
            "credit_total": _fmt(bucket["credit_total"]),
        }
        for code, bucket in sorted(agg.items())
    ]
