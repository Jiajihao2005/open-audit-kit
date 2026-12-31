"""读取 ledger-standard / balance-standard 的输出，合成工作簿输入。"""

from __future__ import annotations

import csv
import json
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


def load_data(ledger_out: str, balance_out: str) -> WorkbookData:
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
    )


def leaves(data: WorkbookData) -> List[dict]:
    return sorted((b for b in data.balances if b.get("is_leaf")), key=lambda x: x.get("account_code", ""))


def to_decimal(value: Any) -> Decimal:
    return Decimal(str(value or "0"))
