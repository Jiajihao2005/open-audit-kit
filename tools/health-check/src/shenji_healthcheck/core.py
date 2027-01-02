"""体检灯核心：读 store 跑六检查 → 汇总闸门 → 幂等写 issues → 落闸门状态。"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .checks import (
    CheckResult,
    hc01_opening_continuity,
    hc02_voucher_balance,
    hc03_trial_balance,
    hc04_ledger_balance_reconcile,
    hc05_balance_equation,
    hc06_coverage,
)

GATE_BLOCKED = "blocked"
GATE_NEED_CONFIRM = "need_confirm"
GATE_PASSED = "passed"
GATE_LABELS = {
    GATE_BLOCKED: "🔴 blocked",
    GATE_NEED_CONFIRM: "🟡 need_confirm",
    GATE_PASSED: "🟢 passed",
}


def compute_gate(checks: Sequence[CheckResult]) -> str:
    """§6.1 闸门汇总：有 high fail → blocked；否则有 medium/low fail 或 warning 或 skip → need_confirm；否则 passed。"""
    if any(c.status == "fail" and c.severity == "high" for c in checks):
        return GATE_BLOCKED
    if any(c.status in ("fail", "warning", "skip") for c in checks):
        return GATE_NEED_CONFIRM
    return GATE_PASSED


def run_health_check(store) -> Dict[str, Any]:
    """读 store 当前版本，跑六检查，幂等写 issues，落闸门状态，返回体检报告。"""
    entries = store.entries_at_current()
    balances = store.balances_at_current()
    coverage = store.period_coverage()
    project = store.current_project() or {}
    period_start = str(project.get("period_start") or "")
    period_end = str(project.get("period_end") or "")
    company = str(project.get("company") or "") or _derive_company(entries, balances)

    checks = [
        hc01_opening_continuity(balances, period_start, period_end, company),
        hc02_voucher_balance(entries),
        hc03_trial_balance(balances),
        hc04_ledger_balance_reconcile(entries, balances),
        hc05_balance_equation(balances),
        hc06_coverage(coverage, period_start, period_end, company),
    ]

    issues = [issue for check in checks for issue in check.issues]
    sync = store.sync_health_issues(issues)
    gate = compute_gate(checks)

    gaps = [g for check in checks for g in check.gaps]
    store.set_gate_status(
        gate,
        summary={
            "checks": {c.code: _check_dict(c) for c in checks},
            "gaps": gaps,
            "sync": sync,
        },
    )

    return {
        "gate": gate,
        "gate_label": GATE_LABELS[gate],
        "checks": [_check_dict(c) for c in checks],
        "gaps": gaps,
        "sync": sync,
    }


def _derive_company(entries: Sequence[Dict[str, Any]], balances: Sequence[Dict[str, Any]]) -> str:
    for row in list(entries) + list(balances):
        c = row.get("company") or ""
        if c:
            return c
    return ""


def _check_dict(c: CheckResult) -> Dict[str, Any]:
    return {
        "code": c.code,
        "name": c.name,
        "status": c.status,
        "severity": c.severity,
        "summary": c.summary,
        "issue_keys": [i["issue_key"] for i in c.issues],
        "gaps": list(c.gaps),
    }
