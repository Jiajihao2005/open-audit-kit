"""balance-standard 核心：把一份科目余额表落成标准余额行，并检查、勾稽。"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}

AMOUNT_FIELDS = (
    "opening_debit",
    "opening_credit",
    "debit",
    "credit",
    "ending_debit",
    "ending_credit",
)


class MappingError(ValueError):
    """映射单 / 输入有问题，跑不了。"""


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _col_letter(index: int) -> str:
    """0 起的列序号 → Excel 列字母（0→A，26→AA）。"""
    letters = ""
    number = int(index) + 1
    while number > 0:
        number, rem = divmod(number - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _extras_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _extras_labels(header_rows: Sequence[Sequence[str]], indices: Sequence[int]) -> Dict[int, str]:
    """兜底层 extras 的 key：该列最近的非空表头文字；没有就用列字母；重名加 [列字母]。"""
    labels: Dict[int, str] = {}
    counts: Dict[str, int] = {}
    for index in indices:
        label = ""
        for values in reversed(list(header_rows)):
            if index < len(values) and str(values[index]).strip():
                label = str(values[index]).strip()
                break
        if not label:
            label = _col_letter(index)
        labels[index] = label
        counts[label] = counts.get(label, 0) + 1
    return {
        index: (label if counts[label] == 1 else "%s [%s]" % (label, _col_letter(index)))
        for index, label in labels.items()
    }


def col_index(letter: Any) -> int:
    text = str(letter).strip().upper()
    if not text or not text.isalpha():
        raise MappingError("列字母不合法：%r" % (letter,))
    number = 0
    for char in text:
        number = number * 26 + (ord(char) - 64)
    return number - 1


def fmt_amount(value: Decimal) -> str:
    if value == 0:
        value = ZERO
    return format(value.quantize(CENT), "f")


def parse_amount(value: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """空 / 横杠 = 0；允许负数。与 ledger-standard 同一口径。"""
    if value is None:
        return ZERO, None
    if isinstance(value, bool):
        return None, "无法解析金额：%r" % (value,)
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return None, "无法解析金额：%r" % (value,)
        if not number.is_finite():
            return None, "无法解析金额：%r" % (value,)
        return number.quantize(CENT, rounding=ROUND_HALF_UP), None

    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return ZERO, None
    if text in {"-", "—", "－", "/", "\\", "N/A", "n/a", "无"}:
        return ZERO, None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    if text.endswith("-"):
        negative = True
        text = text[:-1].strip()
    for symbol in ("¥", "￥", "$", "元", ",", " "):
        text = text.replace(symbol, "")
    if text.startswith("+"):
        text = text[1:]
    if not text:
        return None, "无法解析金额：%r" % (value,)
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None, "无法解析金额：%s" % str(value).strip()
    if not number.is_finite():
        return None, "无法解析金额：%s" % str(value).strip()
    if negative:
        number = -number
    return number.quantize(CENT, rounding=ROUND_HALF_UP), None


REQUIRED_COLUMN_FIELDS = ("account_code",) + AMOUNT_FIELDS


def validate_mapping(mapping: dict) -> None:
    if not isinstance(mapping, dict):
        raise MappingError("映射单必须是一个 JSON 对象")
    columns = mapping.get("columns")
    if not isinstance(columns, dict):
        raise MappingError("映射单缺少 columns 对象")
    for name in REQUIRED_COLUMN_FIELDS:
        if not columns.get(name):
            raise MappingError("columns 缺少必填字段：%s" % name)
    for name in REQUIRED_COLUMN_FIELDS + ("account_name",):
        if columns.get(name):
            col_index(columns[name])
    if not mapping.get("sheet"):
        raise MappingError("映射单缺少 sheet")
    if not mapping.get("data_start_row"):
        raise MappingError("映射单缺少 data_start_row")
    try:
        int(mapping["data_start_row"])
    except (TypeError, ValueError):
        raise MappingError("data_start_row 必须是整数")
    if not mapping.get("period"):
        raise MappingError("映射单缺少 period（如 2026-07）")
    if not re.fullmatch(r"\d{4}-\d{2}", str(mapping["period"])):
        raise MappingError("period 必须是 YYYY-MM")



def issue_key(issue: dict) -> str:
    """稳定 key：规则 + 位置 + 标题；重跑不变（id 是顺序号，会变）。"""
    location = issue.get("location") or {}
    payload = [
        issue.get("rule", ""), issue.get("company", ""), issue.get("period", ""),
        issue.get("voucher", ""), sorted(int(row) for row in (location.get("rows") or [])),
        issue.get("title", ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "ik_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


@dataclass
class BalanceResult:
    balances: List[dict] = field(default_factory=list)
    issues: List[dict] = field(default_factory=list)
    excluded: List[dict] = field(default_factory=list)
    reconcile: List[dict] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)


def _new_issue(
    rule: str,
    severity: str,
    category: str,
    title: str,
    detail: str,
    *,
    company: str,
    period: str,
    file: str,
    sheet: str,
    rows: Sequence[int],
    evidence: str,
) -> dict:
    return {
        "id": "",
        "rule": rule,
        "severity": severity,
        "category": category,
        "title": title,
        "detail": detail,
        "company": company,
        "period": period,
        "voucher": "",
        "location": {"file": file, "sheet": sheet, "rows": list(rows)},
        "evidence": evidence,
    }


def _row_text(values: Sequence[Any]) -> str:
    return " ".join(cell_text(value) for value in values if cell_text(value))


def analyse_balances(
    rows: Iterable[Tuple[int, Sequence[Any]]],
    mapping: dict,
    *,
    source_file: str = "",
    source_sheet: str = "",
    company: Optional[str] = None,
) -> BalanceResult:
    """把科目余额表的行读成标准余额行；做等式、层级、试算平衡检查。"""
    validate_mapping(mapping)
    columns = mapping["columns"]
    company = company if company is not None else str(mapping.get("company") or "")
    period = str(mapping["period"])
    sheet_name = source_sheet or str(mapping.get("sheet") or "")

    indices = {
        name: col_index(letter)
        for name, letter in columns.items()
        if letter and name != "aux"
    }
    skip_words = [str(word) for word in (mapping.get("skip_rows_if_contains") or []) if str(word)]
    data_start = int(mapping["data_start_row"])
    data_end = mapping.get("data_end_row")
    data_end = int(data_end) if data_end else None
    # 兜底层 extras：没被任何字段映射到的列，原样存进 extras，不丢、不硬解释
    mapped_indices = set(indices.values())
    header_rows: List[List[str]] = []
    unmapped_seen: set = set()

    result = BalanceResult()
    data_rows = 0
    invalid_rows = 0
    seen_codes: Dict[str, int] = {}

    def add_issue(*args, **kwargs):
        result.issues.append(_new_issue(*args, **kwargs))

    for row_number, values in rows:
        if row_number < data_start:
            header_rows.append([_extras_text(value) for value in values])
            continue
        if data_end is not None and row_number > data_end:
            break
        values = list(values)
        text = _row_text(values)
        if not text:
            continue
        matched = next((word for word in skip_words if word in text), None)
        if matched:
            result.excluded.append(
                {"src_row": row_number, "reason": "skip_keyword", "keyword": matched, "text": text[:200]}
            )
            continue

        data_rows += 1

        def cell(name: str) -> Any:
            index = indices.get(name)
            if index is None or index >= len(values):
                return None
            return values[index]

        account_code = cell_text(cell("account_code"))
        account_name = cell_text(cell("account_name"))
        if not account_code:
            add_issue(
                "BA-002", "high", "data_quality", "科目编码为空",
                "第 %d 行没有科目编码。" % row_number,
                company=company, period=period, file=source_file, sheet=sheet_name,
                rows=[row_number], evidence=text[:300],
            )
            invalid_rows += 1
            continue

        if account_code in seen_codes:
            add_issue(
                "BA-003", "high", "data_quality", "科目编码重复：%s" % account_code,
                "第 %d 行与第 %d 行科目编码相同，无法确定取哪一行。"
                % (row_number, seen_codes[account_code]),
                company=company, period=period, file=source_file, sheet=sheet_name,
                rows=[seen_codes[account_code], row_number], evidence=text[:300],
            )
            invalid_rows += 1
            continue

        amounts: Dict[str, Decimal] = {}
        bad = False
        for name in AMOUNT_FIELDS:
            amount, error = parse_amount(cell(name))
            if error:
                add_issue(
                    "BA-001", "high", "data_quality", "金额无法解析：%s" % name,
                    "第 %d 行（%s）：%s" % (row_number, account_code, error),
                    company=company, period=period, file=source_file, sheet=sheet_name,
                    rows=[row_number], evidence=text[:300],
                )
                bad = True
            else:
                amounts[name] = amount  # type: ignore[assignment]
        if bad:
            invalid_rows += 1
            continue

        extras_raw: Dict[int, str] = {}
        for index, value in enumerate(values):
            if index in mapped_indices:
                continue
            extra_text = _extras_text(value)
            if extra_text:
                extras_raw[index] = extra_text
                unmapped_seen.add(index)

        row = {
            "company": company,
            "period": period,
            "account_code": account_code,
            "account_name": account_name,
            "level": 0,
            "parent_code": "",
            "is_leaf": True,
            "extras": extras_raw,
            "src_row": row_number,
        }
        row.update({name: fmt_amount(amount) for name, amount in amounts.items()})
        result.balances.append(row)
        seen_codes[account_code] = row_number

    # ---- 兜底层 extras：列序号 → 表头文字（重名加 [列字母]） ------------
    extras_labels = _extras_labels(header_rows, sorted(unmapped_seen))
    for row in result.balances:
        raw_extras = row.get("extras") or {}
        row["extras"] = {extras_labels[index]: raw_extras[index] for index in sorted(raw_extras)}

    # ---- 层级：最长前缀就是父级 ------------------------------------------
    codes = {row["account_code"] for row in result.balances}
    by_code = {row["account_code"]: row for row in result.balances}

    for row in result.balances:
        code = row["account_code"]
        parent = ""
        for index in range(1, len(code)):
            prefix = code[:index]
            if prefix in codes:
                parent = prefix
        row["parent_code"] = parent

    for row in sorted(result.balances, key=lambda r: len(r["account_code"])):
        parent = row["parent_code"]
        row["level"] = (by_code[parent]["level"] + 1) if parent else 1

    parents = set(row["parent_code"] for row in result.balances if row["parent_code"])
    for row in result.balances:
        row["is_leaf"] = row["account_code"] not in parents

    # ---- 每行：期初 + 本期 = 期末 ---------------------------------------
    for row in result.balances:
        opening = Decimal(row["opening_debit"]) - Decimal(row["opening_credit"])
        movement = Decimal(row["debit"]) - Decimal(row["credit"])
        ending = Decimal(row["ending_debit"]) - Decimal(row["ending_credit"])
        difference = opening + movement - ending
        if difference != 0:
            add_issue(
                "BA-004", "high", "data_quality", "%s 余额等式不成立" % row["account_code"],
                "%s：期初（借−贷）%s + 本期（借−贷）%s = %s，但期末（借−贷）为 %s，差 %s。"
                % (
                    row["account_name"] or row["account_code"],
                    fmt_amount(opening), fmt_amount(movement),
                    fmt_amount(opening + movement), fmt_amount(ending), fmt_amount(difference),
                ),
                company=company, period=period, file=source_file, sheet=sheet_name,
                rows=[row["src_row"]], evidence="科目 %s；期初借 %s 贷 %s；本期借 %s 贷 %s；期末借 %s 贷 %s"
                % (row["account_code"], row["opening_debit"], row["opening_credit"], row["debit"], row["credit"], row["ending_debit"], row["ending_credit"]),
            )

    # ---- 上级 = 下级直接之和 ----------------------------------------------
    children: Dict[str, List[dict]] = defaultdict(list)
    for row in result.balances:
        if row["parent_code"]:
            children[row["parent_code"]].append(row)

    for parent_code in sorted(children):
        parent = by_code[parent_code]
        kids = children[parent_code]
        bad_fields = []
        for name in AMOUNT_FIELDS:
            parent_amount = Decimal(parent[name])
            children_amount = sum((Decimal(kid[name]) for kid in kids), ZERO)
            if parent_amount != children_amount:
                bad_fields.append((name, parent_amount, children_amount))
        if bad_fields:
            name, pv, cv = bad_fields[0]
            add_issue(
                "BA-005", "medium", "data_quality", "%s 上级科目与下级合计不符" % parent_code,
                "%s（%s）：%s 上级 %s，下级合计 %s（直接下级 %d 个）。"
                % (parent_code, parent.get("account_name", ""), name, fmt_amount(pv), fmt_amount(cv), len(kids)),
                company=company, period=period, file=source_file, sheet=sheet_name,
                rows=[parent["src_row"]] + [kid["src_row"] for kid in kids],
                evidence="不符字段：%s" % "、".join(field_name for field_name, _, _ in bad_fields),
            )

    # ---- 试算平衡（只用最末级科目合计） ----------------------------------
    leaves = [row for row in result.balances if row["is_leaf"]]
    totals: Dict[str, Decimal] = {}
    for name in AMOUNT_FIELDS:
        totals[name] = sum((Decimal(row[name]) for row in leaves), ZERO)

    pairs = (("opening_debit", "opening_credit"), ("debit", "credit"), ("ending_debit", "ending_credit"))
    messages = []
    for left, right in pairs:
        if totals[left] != totals[right]:
            messages.append(
                "%s %s ≠ %s %s（差 %s）"
                % (left, fmt_amount(totals[left]), right, fmt_amount(totals[right]), fmt_amount(abs(totals[left] - totals[right])))
            )
    if messages:
        add_issue(
            "BA-006", "high", "data_quality", "试算不平衡",
            "按末级科目（%d 个）汇总：" % len(leaves) + "；".join(messages) + "。",
            company=company, period=period, file=source_file, sheet=sheet_name,
            rows=[], evidence="；".join(messages),
        )

    if data_rows == 0:
        add_issue(
            "BA-008", "high", "data_quality", "没有读到任何数据行",
            "从 data_start_row=%d 起没有找到非空行。" % data_start,
            company=company, period=period, file=source_file, sheet=sheet_name,
            rows=[], evidence="",
        )

    result.stats = {
        "data_rows": data_rows,
        "invalid_rows": invalid_rows,
        "excluded_rows": len(result.excluded),
        "accounts": len(result.balances),
        "leaf_accounts": len(leaves),
        "totals": {name: fmt_amount(value) for name, value in totals.items()},
        "issues": {
            severity: sum(1 for issue in result.issues if issue["severity"] == severity)
            for severity in ("high", "medium", "low", "info")
        },
        "issues_total": len(result.issues),
    }

    for number, issue in enumerate(result.issues, start=1):
        issue["id"] = "BISS-%04d" % number
        issue["issue_key"] = issue_key(issue)

    return result


def reconcile_with_ledger(
    result: BalanceResult,
    ledger_summary_rows: Sequence[dict],
) -> List[dict]:
    """把科目余额表的 本期借/贷 跟 ledger-standard 的 subject_summary 对账。"""
    ledger: Dict[str, dict] = {}
    for row in ledger_summary_rows:
        code = str(row.get("account_code") or "")
        if not code:
            continue
        bucket = ledger.setdefault(code, {"debit": ZERO, "credit": ZERO, "name": ""})
        bucket["debit"] += Decimal(str(row.get("debit_total") or "0"))
        bucket["credit"] += Decimal(str(row.get("credit_total") or "0"))
        bucket["name"] = bucket["name"] or str(row.get("account_name") or "")

    leaves = {row["account_code"]: row for row in result.balances if row["is_leaf"]}
    all_codes = sorted(set(leaves) | set(ledger))
    reconcile: List[dict] = []
    company = ""
    period = ""

    for code in all_codes:
        balance = leaves.get(code)
        led = ledger.get(code)
        bd = Decimal(balance["debit"]) if balance else ZERO
        bc = Decimal(balance["credit"]) if balance else ZERO
        ld = led["debit"] if led else ZERO
        lc = led["credit"] if led else ZERO
        diff_d = bd - ld
        diff_c = bc - lc
        if balance:
            company = company or balance["company"]
            period = period or balance["period"]

        if balance is None:
            status = "序时账有，余额表无"
        elif led is None:
            status = "余额表有，序时账无" if (bd != 0 or bc != 0) else "无发生额"
        elif diff_d != 0 or diff_c != 0:
            status = "不一致"
        else:
            status = "一致"

        name = (balance["account_name"] if balance else "") or (led["name"] if led else "")
        reconcile.append(
            {
                "account_code": code,
                "account_name": name,
                "balance_debit": fmt_amount(bd),
                "balance_credit": fmt_amount(bc),
                "ledger_debit": fmt_amount(ld),
                "ledger_credit": fmt_amount(lc),
                "diff_debit": fmt_amount(diff_d),
                "diff_credit": fmt_amount(diff_c),
                "status": status,
            }
        )

    for number, item in enumerate(reconcile, start=10001):
        if item["status"] == "一致" or item["status"] == "无发生额":
            continue
        if item["status"] == "不一致":
            rule, severity = "RC-001", "high"
            title = "%s 科目余额表与序时账本期发生额不一致" % item["account_code"]
            detail = "余额表 借 %s / 贷 %s；序时账汇总 借 %s / 贷 %s；差 借 %s / 贷 %s。" % (
                item["balance_debit"], item["balance_credit"], item["ledger_debit"], item["ledger_credit"],
                item["diff_debit"], item["diff_credit"],
            )
        elif item["status"] == "序时账有，余额表无":
            rule, severity = "RC-002", "high"
            title = "%s 在科目余额表里找不到" % item["account_code"]
            detail = "序时账汇总有发生额（借 %s / 贷 %s），但余额表末级科目里没有这个编码。" % (
                item["ledger_debit"], item["ledger_credit"],
            )
        else:
            rule, severity = "RC-003", "medium"
            title = "%s 余额表有发生额，序时账没有" % item["account_code"]
            detail = "余额表 借 %s / 贷 %s，序时账汇总无记录；可能是期间不一致、科目编码不一致，或序时账漏了。" % (
                item["balance_debit"], item["balance_credit"],
            )
        result.issues.append(
            _new_issue(
                rule, severity, "reconciliation", title, detail,
                company=company, period=period, file="", sheet="",
                rows=[], evidence="account_code=%s" % item["account_code"],
            )
        )

    for number, issue in enumerate(result.issues, start=1):
        issue["id"] = "BISS-%04d" % number
        issue["issue_key"] = issue_key(issue)

    result.reconcile = reconcile
    result.stats["reconcile"] = {
        "compared": len(reconcile),
        "不一致": sum(1 for item in reconcile if item["status"] == "不一致"),
        "序时账有，余额表无": sum(1 for item in reconcile if item["status"] == "序时账有，余额表无"),
        "余额表有，序时账无": sum(1 for item in reconcile if item["status"] == "余额表有，序时账无"),
    }
    result.stats["issues"] = {
        severity: sum(1 for issue in result.issues if issue["severity"] == severity)
        for severity in ("high", "medium", "low", "info")
    }
    result.stats["issues_total"] = len(result.issues)
    return reconcile


def _write_csv(path: Path, rows: Sequence[dict], fieldnames: Sequence[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


BALANCE_FIELDS = [
    "company", "period", "account_code", "account_name", "level", "parent_code", "is_leaf",
    "opening_debit", "opening_credit", "debit", "credit", "ending_debit", "ending_credit", "extras", "src_row",
]
ISSUE_FIELDS = [
    "id", "rule", "severity", "category", "title", "detail", "company", "period",
    "voucher", "file", "sheet", "rows", "evidence",
]
RECONCILE_FIELDS = [
    "account_code", "account_name", "balance_debit", "balance_credit", "ledger_debit",
    "ledger_credit", "diff_debit", "diff_credit", "status",
]


def write_outputs(result: BalanceResult, out_dir: Path, *, source_file: str = "") -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_rows = []
    for row in result.balances:
        csv_row = dict(row)
        csv_row["extras"] = json.dumps(row.get("extras") or {}, ensure_ascii=False) if row.get("extras") else ""
        csv_rows.append(csv_row)
    _write_csv(out_dir / "balances.csv", csv_rows, BALANCE_FIELDS)
    (out_dir / "balances.json").write_text(
        json.dumps(result.balances, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_csv(out_dir / "reconcile.csv", result.reconcile, RECONCILE_FIELDS)
    _write_csv(out_dir / "excluded_rows.csv", result.excluded, ["src_row", "reason", "keyword", "text"])

    flat_issues = []
    for issue in result.issues:
        location = issue.get("location") or {}
        flat_issues.append(
            {
                **issue,
                "file": location.get("file", ""),
                "sheet": location.get("sheet", ""),
                "rows": ";".join(str(row) for row in location.get("rows", [])),
            }
        )
    _write_csv(out_dir / "issues.csv", flat_issues, ISSUE_FIELDS)
    (out_dir / "issues.json").write_text(
        json.dumps(result.issues, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    meta = {
        "tool": "balance-standard",
        "version": "0.1.0",
        "input_file": Path(source_file).name if source_file else "",
        "stats": result.stats,
        "coverage_notes": [
            "期初、期末余额来自被审计单位提供的科目余额表，未经审计。",
            "只与 ledger-standard 的序时账汇总做了本期借、贷发生额的对账；没有总账、报表等其他来源。",
        ],
    }
    (out_dir / "run.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
