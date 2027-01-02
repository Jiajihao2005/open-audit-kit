"""迁移接线：把 ledger-standard / balance-standard 的核心产出写进 store。

职责（§4）：
- ingest_ledger：调 ledger_standard.analyse → entries/vouchers/issues 写进已有批次。
- ingest_balances：调 balance_standard.analyse_balances + reconcile_with_ledger → balances/issues。
- 落 period_coverage（公司 × 月份）。
- create_package_version：把一次整包上传的多个 batch 合成一个快照版本（D-02 整包替换）。

注：ingest_* 只写事实（batches/entries/balances/vouchers/issues/period_coverage），
不建版本；「整包」由调用方显式 create_package_version 合成一个 version，
source_batches=[ledger_batch, balance_batch]。重传 = 再建一个新 version，当前视图只看最新包。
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
    """跑 ledger-standard.analyse，把 entries/vouchers/issues 写进已有批次，落覆盖。"""
    result = analyse_ledger(
        rows, mapping, source_file=source_file, source_sheet=source_sheet, company=company
    )
    store.import_entries_to_batch(batch_id=batch_id, entries=result.entries)
    store.import_vouchers(batch_id=batch_id, vouchers=result.vouchers)
    store.import_issues(batch_id=batch_id, issues=result.issues, source="ledger-standard")
    for comp, period in sorted({(e["company"], e["period"]) for e in result.entries}):
        store.upsert_period_coverage(company=comp, period=period, ledger_batch_id=batch_id)
    store.update_batch(batch_id, merge_status="merged")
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
    ledger_entries: Optional[Sequence[dict]] = None,
) -> Any:
    """跑 balance-standard.analyse_balances + reconcile_with_ledger，写 balances/issues，落覆盖。

    ledger_entries / ledger_summary_rows 至少给一个以做账表勾稽；都不给时退回读
    store 当前版本（历史兼容）。余额表导入后，账表可勾稽 → 清掉 ledger-standard 的
    GAP-002 陈旧提示（置 resolved，不删事实）。
    """
    result = analyse_balance(
        rows, mapping, source_file=source_file, source_sheet=source_sheet, company=company
    )
    if ledger_summary_rows is not None:
        reconcile_with_ledger(result, ledger_summary_rows)
    elif ledger_entries is not None:
        reconcile_with_ledger(
            result, _ledger_summary_from_entries(ledger_entries, result.balances)
        )
    else:
        current_entries = store.entries_at_current()
        if current_entries:
            reconcile_with_ledger(
                result, _ledger_summary_from_entries(current_entries, result.balances)
            )
    store.import_balances(batch_id=batch_id, balances=result.balances)
    store.import_issues(batch_id=batch_id, issues=result.issues, source="balance-standard")
    for b in result.balances:
        store.upsert_period_coverage(company=b["company"], period=b["period"], balance_batch_id=batch_id)
    store.update_batch(batch_id, merge_status="merged")
    # 余额表已导入，账表可勾稽：GAP-002「未与科目余额表勾稽」不再成立（D-02/#3）
    store.resolve_issue_by_rule("GAP-002", source="ledger-standard")
    return result


def create_package_version(
    store, batch_ids: Sequence[str], *, what_changed: str = "合并", note: str = ""
) -> str:
    """把一次整包上传的多个 batch 合成一个快照版本并设为当前。返回 version_id。

    D-02：ledger batch + balance batch（或跨多个月的 balance）构成一个整包；
    只建一个 version，source_batches=batch_ids。重传 = 再建一个新 version，旧包留在历史。
    """
    batches = [str(b) for b in batch_ids]
    if not batches:
        raise ValueError("整包至少要有一个 batch")
    return store.create_version(
        batches[0], what_changed=what_changed, note=note, source_batches=batches
    )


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
