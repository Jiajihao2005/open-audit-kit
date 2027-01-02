"""读取 ledger-standard / balance-standard 的输出，合成工作簿输入。"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from decimal import Decimal


@dataclass
class WorkbookData:
    company: str = ""
    periods: List[str] = field(default_factory=list)
    entries: List[dict] = field(default_factory=list)
    summary: List[dict] = field(default_factory=list)
    balances: List[dict] = field(default_factory=list)
    issues: List[dict] = field(default_factory=list)  # 已带 source 字段
    reconcile: List[dict] = field(default_factory=list)
    ledger_stats: Dict[str, Any] = field(default_factory=dict)
    balance_stats: Dict[str, Any] = field(default_factory=dict)
    prior_balances: List[dict] = field(default_factory=list)  # 上期科目余额表（可选）


def _read_csv(path: Path) -> List[dict]:
    if not path.exists():
        raise FileNotFoundError("找不到 %s" % path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _read_json(path: Path, default=None):
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError("找不到 %s" % path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_data(ledger_out: str, balance_out: str, balance_prior_out: str | None = None) -> WorkbookData:
    ledger_dir = Path(ledger_out)
    balance_dir = Path(balance_out)

    entries = _read_csv(ledger_dir / "standard_entries.csv")
    for entry in entries:
        entry["line"] = int(entry.get("line") or 0)
        entry["src_row"] = int(entry.get("src_row") or 0)
        raw_aux = entry.get("aux") or ""
        if raw_aux:
            try:
                entry["aux"] = json.loads(raw_aux)
            except json.JSONDecodeError:
                entry["aux"] = {}
        else:
            entry["aux"] = {}

    summary = _read_csv(ledger_dir / "subject_summary.csv")
    ledger_issues = _read_json(ledger_dir / "issues.json", default=[])
    ledger_stats = _read_json(ledger_dir / "run.json", default={}).get("stats", {})

    balances = _read_json(balance_dir / "balances.json")
    balance_issues = _read_json(balance_dir / "issues.json", default=[])
    balance_stats = _read_json(balance_dir / "run.json", default={}).get("stats", {})
    reconcile = _read_csv(balance_dir / "reconcile.csv") if (balance_dir / "reconcile.csv").exists() else []

    prior_balances: List[dict] = []
    if balance_prior_out:
        prior_dir = Path(balance_prior_out)
        prior_balances = _read_json(prior_dir / "balances.json", default=[])

    company = ""
    if balances:
        company = balances[0].get("company", "")
    if not company and entries:
        company = entries[0].get("company", "")

    periods = sorted({row.get("period", "") for row in balances if row.get("period")})
    if not periods:
        periods = sorted({row.get("period", "") for row in entries if row.get("period")})

    issues: List[dict] = []
    for issue in ledger_issues:
        item = dict(issue)
        item["source"] = "ledger-standard"
        issues.append(item)
    for issue in balance_issues:
        item = dict(issue)
        item["source"] = "balance-standard"
        issues.append(item)

    return WorkbookData(
        company=company,
        periods=periods,
        entries=entries,
        summary=summary,
        balances=balances,
        issues=issues,
        reconcile=reconcile,
        ledger_stats=ledger_stats,
        balance_stats=balance_stats,
        prior_balances=prior_balances,
    )


def leaves(data: WorkbookData) -> List[dict]:
    return sorted((b for b in data.balances if b.get("is_leaf")), key=lambda x: x.get("account_code", ""))


def to_decimal(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


# ---------------------------------------------------------------------------
# 报表项目分类（按科目编码首位）与一级科目分组
# ---------------------------------------------------------------------------

CATEGORY_BY_PREFIX = {"1": "E", "2": "F", "3": "E", "4": "G", "5": "E", "6": "H"}
CATEGORY_NAMES = {"E": "资产", "F": "负债", "G": "权益", "H": "损益"}


def account_category(code: Any) -> str:
    """科目编码首位 → 报表项目类别（E 资产 / F 负债 / G 权益 / H 损益）。"""
    return CATEGORY_BY_PREFIX.get(str(code)[:1], "X")


def is_income(code: Any) -> bool:
    """损益类（6 开头）：用「发生额」做审定数；否则用「余额」。"""
    return str(code).startswith("6")


def top_accounts(data: WorkbookData) -> List[dict]:
    """一级科目（level == 1 的余额行），按 类别 + 编码 排序。"""
    return sorted(
        (b for b in data.balances if int(b.get("level") or 0) == 1),
        key=lambda b: (account_category(b.get("account_code", "")), str(b.get("account_code", ""))),
    )


def leaves_of(data: WorkbookData, top_code: str) -> List[dict]:
    """一级科目 top_code 下的末级科目；若一级本身就是末级，返回它自己。"""
    prefix = str(top_code)
    result = [b for b in data.balances if b.get("is_leaf") and str(b.get("account_code", "")).startswith(prefix)]
    if not result:
        top = next((b for b in data.balances if str(b.get("account_code", "")) == prefix), None)
        if top is not None:
            result = [top]
    return sorted(result, key=lambda b: str(b.get("account_code", "")))


def prior_lookup(data: WorkbookData) -> Dict[str, dict]:
    """科目编码 → 上期余额行（给了上期科目余额表才有）。"""
    return {str(row.get("account_code", "")): row for row in data.prior_balances if row.get("account_code")}


def monthly_net(data: WorkbookData, code: Any) -> Dict[int, Decimal]:
    """某科目按 1–12 月的 借−贷 净额（从序时账标准分录汇总）。"""
    result: Dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    target = str(code)
    for entry in data.entries:
        if str(entry.get("account_code", "")) == target:
            month_text = (str(entry.get("date") or "") or "")[5:7]
            if month_text.isdigit():
                result[int(month_text)] += to_decimal(entry.get("debit")) - to_decimal(entry.get("credit"))
    return {month: result[month] for month in range(1, 13)}
