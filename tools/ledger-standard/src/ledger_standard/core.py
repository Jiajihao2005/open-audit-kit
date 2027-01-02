"""ledger-standard 核心逻辑。

一条主线：
    序时账原始行 → 标准分录行 → 还原凭证 → 科目汇总表
                                ↘ 问题清单（哪里有什么问题）

所有金额用 Decimal（单位元，到分）；所有问题都能定位回源文件的行。
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}


class MappingError(ValueError):
    """映射单本身有问题，跑不了。"""



def entry_key(entry: dict) -> str:
    """稳定 key：同一内容重跑不变（展示用的 entry_id 是行序，会变）。"""
    payload = [
        entry.get("company", ""), entry.get("period", ""), entry.get("voucher", ""),
        entry.get("line", 0), entry.get("account_code", ""), entry.get("debit", ""), entry.get("credit", ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "ek_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def issue_key(issue: dict) -> str:
    """稳定 key：规则 + 位置 + 标题；重跑不变。"""
    location = issue.get("location") or {}
    payload = [
        issue.get("rule", ""), issue.get("company", ""), issue.get("period", ""),
        issue.get("voucher", ""), sorted(int(row) for row in (location.get("rows") or [])),
        issue.get("title", ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "ik_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# 解析小工具
# ---------------------------------------------------------------------------


def _col_letter(index: int) -> str:
    """0 起的列序号 → Excel 列字母（0→A，26→AA）。"""
    letters = ""
    number = int(index) + 1
    while number > 0:
        number, rem = divmod(number - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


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


def cell_text(value: Any) -> str:
    """把单元格内容转成用于显示的字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def col_index(letter: Any) -> int:
    """Excel 列字母 → 0 基索引。A→0, Z→25, AA→26。"""
    text = str(letter).strip().upper()
    if not text or not text.isalpha():
        raise MappingError("列字母不合法：%r" % (letter,))
    number = 0
    for char in text:
        number = number * 26 + (ord(char) - 64)
    return number - 1


def fmt_amount(value: Decimal) -> str:
    """金额固定两位小数字符串（不带千分位）。"""
    if value == 0:
        value = ZERO
    return format(value.quantize(CENT), "f")


_DATE_RE_1 = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DATE_RE_2 = re.compile(r"^(\d{4})(\d{2})(\d{2})$")


def parse_date(value: Any) -> Tuple[Optional[str], Optional[str]]:
    """→ (YYYY-MM-DD, 错误信息)。空值或解析不了都返回错误。"""
    if value is None:
        return None, "日期为空"
    if isinstance(value, datetime):
        return value.date().isoformat(), None
    if isinstance(value, date):
        return value.isoformat(), None
    if isinstance(value, bool):
        return None, "无法解析日期：%r" % (value,)
    if isinstance(value, (int, float)):
        number = float(value)
        if 20000 <= number < 80000:  # Excel 序列日期（1954 年 ～ 2119 年）
            try:
                return (date(1899, 12, 30) + timedelta(days=int(number))).isoformat(), None
            except (OverflowError, ValueError):
                pass
        return None, "无法解析日期：%r" % (value,)

    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return None, "日期为空"
    text = text.split()[0]
    text = (
        text.replace("年", "-")
        .replace("月", "-")
        .replace("日", "")
        .replace("/", "-")
        .replace(".", "-")
        .strip("-")
    )
    match = _DATE_RE_1.match(text) or _DATE_RE_2.match(text)
    if not match:
        return None, "无法解析日期：%s" % str(value).strip()
    try:
        year, month, day = (int(part) for part in match.groups())
        return date(year, month, day).isoformat(), None
    except ValueError:
        return None, "无法解析日期：%s" % str(value).strip()


def parse_amount(value: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """→ (Decimal 到分, 错误信息)。空 / 横杠 = 0；负数（红字）允许。"""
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


def split_voucher(raw: Any, explicit_type: Any = None) -> Tuple[str, Optional[int]]:
    """从凭证字段里拆出（凭证类型, 数字号）。例：记-012 → ('记', 12)。

    拆不出来（没有数字）时返回 (原文/类型, None)。
    """
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return (str(explicit_type).strip() if explicit_type else ""), None
    match = re.search(r"(\d+)\s*$", text)
    if not match:
        return (str(explicit_type).strip() if explicit_type else text), None
    number = int(match.group(1))
    prefix = text[: match.start()].strip(" \t-—－_/（）()")
    voucher_type = str(explicit_type).strip() if explicit_type else prefix
    return voucher_type, number


# ---------------------------------------------------------------------------
# 映射单校验
# ---------------------------------------------------------------------------


REQUIRED_COLUMN_FIELDS = ("date", "voucher", "debit", "credit")
OPTIONAL_COLUMN_FIELDS = (
    "voucher_type",
    "summary",
    "account_code",
    "account_name",
    "aux",
    "company_column",
)

SCOPES = ("full_ledger", "account_detail")


def validate_mapping(mapping: dict) -> None:
    """映射单缺东西就直接 MappingError，不带着病跑。"""
    if not isinstance(mapping, dict):
        raise MappingError("映射单必须是一个 JSON 对象")

    columns = mapping.get("columns")
    if not isinstance(columns, dict):
        raise MappingError("映射单缺少 columns 对象")

    for name in REQUIRED_COLUMN_FIELDS:
        if not columns.get(name):
            raise MappingError("columns 缺少必填字段：%s" % name)

    if not (columns.get("account_code") or columns.get("account_name")):
        raise MappingError("columns.account_code 和 account_name 至少要有一个")

    if not mapping.get("sheet"):
        raise MappingError("映射单缺少 sheet")
    if not mapping.get("data_start_row"):
        raise MappingError("映射单缺少 data_start_row（第一行数据是 Excel 第几行）")
    try:
        int(mapping["data_start_row"])
    except (TypeError, ValueError):
        raise MappingError("data_start_row 必须是整数")

    scope = mapping.get("scope", "full_ledger")
    if scope not in SCOPES:
        raise MappingError("scope 只能是 %s（现在是 %r）" % (" / ".join(SCOPES), scope))

    for name in REQUIRED_COLUMN_FIELDS:
        col_index(columns[name])
    for name in OPTIONAL_COLUMN_FIELDS:
        if name == "aux":
            aux = columns.get("aux") or {}
            if not isinstance(aux, dict):
                raise MappingError("columns.aux 必须是 {标签: 列字母} 的对象")
            for label, letter in aux.items():
                col_index(letter)
        elif columns.get(name):
            col_index(columns[name])


# ---------------------------------------------------------------------------
# 分析结果
# ---------------------------------------------------------------------------


@dataclass
class AnalyseResult:
    entries: List[dict] = field(default_factory=list)
    vouchers: List[dict] = field(default_factory=list)
    summary: List[dict] = field(default_factory=list)
    issues: List[dict] = field(default_factory=list)
    excluded: List[dict] = field(default_factory=list)
    period_summary: List[dict] = field(default_factory=list)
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
    voucher: str,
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
        "voucher": voucher,
        "location": {"file": file, "sheet": sheet, "rows": list(rows)},
        "evidence": evidence,
    }


def _row_evidence(raw: Dict[str, Any]) -> str:
    """把一行里读到的原值拼成能给人看的证据串。"""
    parts = []
    for label, keys in (
        ("日期", ("date",)),
        ("凭证", ("voucher",)),
        ("摘要", ("summary",)),
        ("科目", ("account_name", "account_code")),
        ("借方", ("debit",)),
        ("贷方", ("credit",)),
    ):
        value = ""
        for key in keys:
            value = cell_text(raw.get(key))
            if value:
                break
        if value:
            parts.append("%s=%s" % (label, value))
    return "；".join(parts)[:500]


def analyse(
    rows: Iterable[Tuple[int, Sequence[Any]]],
    mapping: dict,
    *,
    source_file: str = "",
    source_sheet: str = "",
    company: str = "",
) -> AnalyseResult:
    """跑完整条流水线。

    rows: (Excel 行号(从 1 起), 该行的值序列) 的迭代器，按行号升序。
    mapping: validate_mapping 过的映射单。
    company: 不传就用 mapping["company"]。
    """
    validate_mapping(mapping)
    columns = mapping["columns"]
    company = company or str(mapping.get("company") or "")
    sheet_name = source_sheet or str(mapping.get("sheet") or "")
    scope = str(mapping.get("scope") or "full_ledger")

    indices: Dict[str, int] = {}
    for name in ("date", "voucher", "summary", "account_code", "account_name", "debit", "credit",
                 "voucher_type", "company_column"):
        letter = columns.get(name)
        if letter:
            indices[name] = col_index(letter)
    aux_indices = {str(label): col_index(letter) for label, letter in (columns.get("aux") or {}).items()}
    skip_words = [str(word) for word in (mapping.get("skip_rows_if_contains") or []) if str(word)]
    data_start = int(mapping["data_start_row"])
    data_end = mapping.get("data_end_row")
    data_end = int(data_end) if data_end else None
    # 兜底层 extras：没被任何字段（含 aux）映射到的列，原样存进 extras，不丢、不硬解释
    mapped_indices = set(indices.values()) | set(aux_indices.values())
    header_rows: List[List[str]] = []
    unmapped_seen: set = set()

    result = AnalyseResult()
    invalid_rows = 0
    data_rows = 0

    def add_issue(*args, **kwargs):
        result.issues.append(_new_issue(*args, **kwargs))

    def get(values: Sequence[Any], name: str) -> Any:
        index = indices.get(name)
        if index is None or index >= len(values):
            return None
        return values[index]

    for row_number, values in rows:
        if row_number < data_start:
            header_rows.append([cell_text(value) for value in values])
            continue
        if data_end is not None and row_number > data_end:
            break

        values = list(values)
        row_text = " ".join(cell_text(value) for value in values if cell_text(value))
        if not row_text.strip():
            continue

        matched = next((word for word in skip_words if word in row_text), None)
        if matched:
            result.excluded.append(
                {
                    "src_row": row_number,
                    "reason": "skip_keyword",
                    "keyword": matched,
                    "text": row_text[:200],
                }
            )
            continue

        data_rows += 1
        raw = {name: get(values, name) for name in indices}
        row_company = cell_text(raw.get("company_column")) or company
        aux = {label: cell_text(values[index]) if index < len(values) else "" for label, index in aux_indices.items()}
        aux = {label: value for label, value in aux.items() if value}
        # 兜底层：未映射列按列序号暂存（循环结束后再换成表头文字当 key）
        extras_raw: Dict[int, str] = {}
        for index, value in enumerate(values):
            if index in mapped_indices:
                continue
            extra_text = cell_text(value)
            if extra_text:
                extras_raw[index] = extra_text
                unmapped_seen.add(index)

        problems = False
        date_iso, date_error = parse_date(raw.get("date"))
        if date_error:
            add_issue(
                "DQ-001",
                "high",
                "data_quality",
                "日期无法解析",
                "第 %d 行：%s" % (row_number, date_error),
                company=row_company,
                period="",
                voucher=cell_text(raw.get("voucher")),
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )
            problems = True

        voucher_text = cell_text(raw.get("voucher"))
        if not voucher_text:
            add_issue(
                "DQ-003",
                "high",
                "data_quality",
                "凭证号为空",
                "第 %d 行没有凭证号，无法把它归进任何一张凭证。" % row_number,
                company=row_company,
                period="",
                voucher="",
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )
            problems = True

        debit, debit_error = parse_amount(raw.get("debit"))
        credit, credit_error = parse_amount(raw.get("credit"))
        if debit_error:
            add_issue(
                "DQ-002",
                "high",
                "data_quality",
                "借方金额无法解析",
                "第 %d 行：%s" % (row_number, debit_error),
                company=row_company,
                period=date_iso[:7] if date_iso else "",
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )
            problems = True
        if credit_error:
            add_issue(
                "DQ-002",
                "high",
                "data_quality",
                "贷方金额无法解析",
                "第 %d 行：%s" % (row_number, credit_error),
                company=row_company,
                period=date_iso[:7] if date_iso else "",
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )
            problems = True

        if problems:
            invalid_rows += 1
            continue

        assert debit is not None and credit is not None and date_iso is not None
        period = date_iso[:7]
        account_code = cell_text(raw.get("account_code"))
        account_name = cell_text(raw.get("account_name"))
        summary = cell_text(raw.get("summary"))
        voucher_type, voucher_number = split_voucher(voucher_text, cell_text(raw.get("voucher_type")) or None)
        if voucher_number is not None:
            voucher_text = (
                "%s-%03d" % (voucher_type, voucher_number) if voucher_type else "%03d" % voucher_number
            )

        if not account_code and not account_name:
            add_issue(
                "DQ-007",
                "high",
                "data_quality",
                "科目为空",
                "第 %d 行科目编码和科目名称都为空。" % row_number,
                company=row_company,
                period=period,
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )
            invalid_rows += 1
            continue

        if not summary:
            add_issue(
                "DQ-008",
                "medium",
                "data_quality",
                "摘要为空",
                "第 %d 行摘要为空，无法从摘要判断业务实质。" % row_number,
                company=row_company,
                period=period,
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )

        if debit > 0 and credit > 0:
            add_issue(
                "DQ-004",
                "high",
                "data_quality",
                "同一行借贷同时有金额",
                "第 %d 行借方 %s、贷方 %s 同时大于 0；一行分录通常只应记一边。"
                % (row_number, fmt_amount(debit), fmt_amount(credit)),
                company=row_company,
                period=period,
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )

        if debit == 0 and credit == 0:
            add_issue(
                "DQ-009",
                "low",
                "data_quality",
                "借贷都为 0",
                "第 %d 行借方和贷方都是 0。" % row_number,
                company=row_company,
                period=period,
                voucher=voucher_text,
                file=source_file,
                sheet=sheet_name,
                rows=[row_number],
                evidence=_row_evidence(raw),
            )

        result.entries.append(
            {
                "entry_id": "",
                "company": row_company,
                "period": period,
                "date": date_iso,
                "voucher": voucher_text,
                "voucher_type": voucher_type,
                "voucher_number": voucher_number,
                "line": 0,
                "summary": summary,
                "account_code": account_code,
                "account_name": account_name,
                "debit": fmt_amount(debit),
                "credit": fmt_amount(credit),
                "aux": aux,
                "extras": extras_raw,
                "src_file": source_file,
                "src_sheet": sheet_name,
                "src_row": row_number,
            }
        )

    # ---- 兜底层 extras：列序号 → 表头文字（重名加 [列字母]） ------------
    extras_labels = _extras_labels(header_rows, sorted(unmapped_seen))
    for entry in result.entries:
        raw_extras = entry.get("extras") or {}
        entry["extras"] = {extras_labels[index]: raw_extras[index] for index in sorted(raw_extras)}

    # ---- 给分录铺上行号（同一凭证里按原始行序 1..n） --------------------
    groups: Dict[Tuple[str, str, str], List[dict]] = defaultdict(list)
    for entry in result.entries:
        groups[(entry["company"], entry["period"], entry["voucher"])].append(entry)

    for items in groups.values():
        items.sort(key=lambda item: item["src_row"])
        for number, item in enumerate(items, start=1):
            item["line"] = number

    for number, entry in enumerate(result.entries, start=1):
        entry["entry_id"] = "E%06d" % number
        entry["entry_key"] = entry_key(entry)

    # ---- 还原凭证 + 凭证级检查 -----------------------------------------
    vouchers: List[dict] = []
    for key, items in groups.items():
        c_company, c_period, c_voucher = key
        debit_total = sum((Decimal(item["debit"]) for item in items), ZERO)
        credit_total = sum((Decimal(item["credit"]) for item in items), ZERO)
        balanced = debit_total == credit_total
        dates = sorted({item["date"] for item in items})
        voucher_type = items[0]["voucher_type"]
        voucher_number = items[0]["voucher_number"]
        rows_ = [item["src_row"] for item in items]

        if not balanced and scope != "account_detail":
            difference = debit_total - credit_total
            add_issue(
                "DQ-005",
                "high",
                "data_quality",
                "%s 借贷不平" % c_voucher,
                "借方合计 %s，贷方合计 %s，差额 %s。"
                % (fmt_amount(debit_total), fmt_amount(credit_total), fmt_amount(abs(difference))),
                company=c_company,
                period=c_period,
                voucher=c_voucher,
                file=source_file,
                sheet=sheet_name,
                rows=rows_,
                evidence="；".join(
                    "%s：%s 借 %s / 贷 %s"
                    % (
                        item["entry_id"],
                        item["account_name"] or item["account_code"],
                        item["debit"],
                        item["credit"],
                    )
                    for item in items
                )[:800],
            )

        if len(dates) > 1:
            add_issue(
                "DQ-006",
                "medium",
                "data_quality",
                "%s 同一凭证日期不一致" % c_voucher,
                "同一张凭证里出现了多个日期：%s。" % "、".join(dates),
                company=c_company,
                period=c_period,
                voucher=c_voucher,
                file=source_file,
                sheet=sheet_name,
                rows=rows_,
                evidence="；".join("%s → %s" % (item["entry_id"], item["date"]) for item in items)[:500],
            )

        if len(items) == 1 and scope != "account_detail":
            add_issue(
                "DQ-011",
                "low",
                "audit_suspicion",
                "%s 只有一条分录" % c_voucher,
                "一张凭证只有一条分录，通常是结转或调整分录；建议看一眼原始凭证。",
                company=c_company,
                period=c_period,
                voucher=c_voucher,
                file=source_file,
                sheet=sheet_name,
                rows=rows_,
                evidence=_row_evidence(items[0]),
            )

        vouchers.append(
            {
                "company": c_company,
                "period": c_period,
                "voucher": c_voucher,
                "voucher_type": voucher_type,
                "voucher_number": voucher_number,
                "date": dates[0] if dates else "",
                "entry_count": len(items),
                "debit_total": fmt_amount(debit_total),
                "credit_total": fmt_amount(credit_total),
                "balanced": balanced,
                "entries": [
                    {
                        "entry_id": item["entry_id"],
                        "line": item["line"],
                        "date": item["date"],
                        "summary": item["summary"],
                        "account_code": item["account_code"],
                        "account_name": item["account_name"],
                        "debit": item["debit"],
                        "credit": item["credit"],
                        "aux": item["aux"],
                        "extras": item["extras"],
                        "src_row": item["src_row"],
                    }
                    for item in items
                ],
            }
        )

    vouchers.sort(key=lambda item: (item["company"], item["period"], item["voucher_type"], item["voucher_number"] or 0))
    result.vouchers = vouchers

    # ---- 凭证断号检查（按 期间 × 凭证类型） -----------------------------
    by_series: Dict[Tuple[str, str, str], List[int]] = defaultdict(list)
    for voucher in vouchers:
        if voucher["voucher_number"] is not None:
            by_series[(voucher["company"], voucher["period"], voucher["voucher_type"])].append(voucher["voucher_number"])

    if scope != "account_detail":
        for (c_company, c_period, c_type), numbers in by_series.items():
            distinct = sorted(set(numbers))
            if len(distinct) < 2:
                continue
            expected = set(range(distinct[0], distinct[-1] + 1))
            missing = sorted(expected - set(distinct))
            if missing:
                preview = "、".join(str(number) for number in missing[:20])
                if len(missing) > 20:
                    preview += " 等"
                add_issue(
                    "DQ-010",
                    "medium",
                    "data_quality",
                    "%s %s字凭证断号 %d 个" % (c_period, c_type or "(无类型)", len(missing)),
                    "凭证号 %d–%d 之间缺 %d 个号：%s。先确认是采集缺失，还是账上本来就没有。"
                    % (distinct[0], distinct[-1], len(missing), preview),
                    company=c_company,
                    period=c_period,
                    voucher="",
                    file=source_file,
                    sheet=sheet_name,
                    rows=[],
                    evidence="现存号：%s" % "、".join(str(number) for number in distinct[:30]),
                )

    # ---- 科目汇总表 -----------------------------------------------------
    sums: Dict[Tuple[str, str, str, str], dict] = {}
    for entry in result.entries:
        key = (entry["company"], entry["period"], entry["account_code"], entry["account_name"])
        bucket = sums.get(key)
        if bucket is None:
            bucket = sums[key] = {
                "company": entry["company"],
                "period": entry["period"],
                "account_code": entry["account_code"],
                "account_name": entry["account_name"],
                "debit_total": ZERO,
                "credit_total": ZERO,
                "lines": 0,
                "vouchers": set(),
            }
        bucket["debit_total"] += Decimal(entry["debit"])
        bucket["credit_total"] += Decimal(entry["credit"])
        bucket["lines"] += 1
        bucket["vouchers"].add((entry["period"], entry["voucher"]))

    summary = []
    for bucket in sums.values():
        summary.append(
            {
                "company": bucket["company"],
                "period": bucket["period"],
                "account_code": bucket["account_code"],
                "account_name": bucket["account_name"],
                "debit_total": fmt_amount(bucket["debit_total"]),
                "credit_total": fmt_amount(bucket["credit_total"]),
                "lines": bucket["lines"],
                "voucher_count": len(bucket["vouchers"]),
            }
        )
    summary.sort(key=lambda item: (item["company"], item["period"], item["account_code"], item["account_name"]))
    result.summary = summary

    # ---- 期间概览 --------------------------------------------------------
    period_agg: Dict[str, dict] = {}
    for entry in result.entries:
        bucket = period_agg.setdefault(
            entry["period"],
            {"period": entry["period"], "entries": 0, "vouchers": set(), "debit_total": ZERO, "credit_total": ZERO},
        )
        bucket["entries"] += 1
        bucket["vouchers"].add(entry["voucher"])
        bucket["debit_total"] += Decimal(entry["debit"])
        bucket["credit_total"] += Decimal(entry["credit"])

    # issue 还没分配 id，按 severity 统计各期间
    for issue in result.issues:
        if issue["period"] and issue["period"] in period_agg:
            bucket = period_agg[issue["period"]]
            for severity in SEVERITY_ORDER:
                bucket.setdefault("issues_" + severity, 0)
            bucket["issues_" + issue["severity"]] = bucket.get("issues_" + issue["severity"], 0) + 1

    period_summary = []
    for period in sorted(period_agg):
        bucket = period_agg[period]
        item = {
            "period": period,
            "entries": bucket["entries"],
            "vouchers": len(bucket["vouchers"]),
            "debit_total": fmt_amount(bucket["debit_total"]),
            "credit_total": fmt_amount(bucket["credit_total"]),
        }
        for severity in ("high", "medium", "low", "info"):
            item["issues_" + severity] = bucket.get("issues_" + severity, 0)
        period_summary.append(item)
    result.period_summary = period_summary

    # ---- 固定缺口：序时账不能证明的事 ------------------------------------
    if result.entries:
        add_issue(
            "GAP-001",
            "info",
            "missing_info",
            "序时账缺《会计基础工作规范》第 51 条要求的凭证要素",
            "序时账通常没有：所附原始凭证张数、制单/稽核/记账/会计机构负责人/会计主管签章"
            "（收付款凭证还有出纳签章）。这些只能回原始凭证核对，不能从序时账推断。",
            company=company,
            period="",
            voucher="",
            file=source_file,
            sheet=sheet_name,
            rows=[],
            evidence="",
        )
        add_issue(
            "GAP-002",
            "info",
            "missing_info",
            "未与科目余额表勾稽，总体完整性未验证",
            "本次只输入了序时账：借贷平衡与断号只能证明内部一致，"
            "不能证明这是完整的总体。请再用科目余额表核对期初、发生额、期末。",
            company=company,
            period="",
            voucher="",
            file=source_file,
            sheet=sheet_name,
            rows=[],
            evidence="",
        )

    if data_rows == 0:
        add_issue(
            "DQ-012",
            "high",
            "data_quality",
            "没有读到任何数据行",
            "从 data_start_row=%d 起没有找到非空行；请检查 sheet 和 data_start_row。" % data_start,
            company=company,
            period="",
            voucher="",
            file=source_file,
            sheet=sheet_name,
            rows=[],
            evidence="",
        )

    # ---- 编 issue id + 统计 ---------------------------------------------
    for number, issue in enumerate(result.issues, start=1):
        issue["id"] = "ISS-%04d" % number
        issue["issue_key"] = issue_key(issue)

    severity_counts = {severity: 0 for severity in SEVERITY_ORDER}
    for issue in result.issues:
        severity_counts[issue["severity"]] = severity_counts.get(issue["severity"], 0) + 1

    result.stats = {
        "scope": scope,
        "data_rows": data_rows,
        "excluded_rows": len(result.excluded),
        "invalid_rows": invalid_rows,
        "entries": len(result.entries),
        "vouchers": len(result.vouchers),
        "accounts": len(result.summary),
        "debit_total": fmt_amount(sum((Decimal(e["debit"]) for e in result.entries), ZERO)),
        "credit_total": fmt_amount(sum((Decimal(e["credit"]) for e in result.entries), ZERO)),
        "issues": {severity: severity_counts[severity] for severity in ("high", "medium", "low", "info")},
        "issues_total": len(result.issues),
    }
    return result


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def _write_csv(path: Path, rows: Sequence[dict], fieldnames: Sequence[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


ENTRY_FIELDS = [
    "entry_id",
    "entry_key",
    "company",
    "period",
    "date",
    "voucher",
    "line",
    "summary",
    "account_code",
    "account_name",
    "debit",
    "credit",
    "aux",
    "extras",
    "src_file",
    "src_sheet",
    "src_row",
]
ISSUE_FIELDS = [
    "id",
    "rule",
    "severity",
    "category",
    "title",
    "detail",
    "company",
    "period",
    "voucher",
    "file",
    "sheet",
    "rows",
    "evidence",
]
SUMMARY_FIELDS = [
    "company",
    "period",
    "account_code",
    "account_name",
    "debit_total",
    "credit_total",
    "lines",
    "voucher_count",
]
EXCLUDED_FIELDS = ["src_row", "reason", "keyword", "text"]
PERIOD_FIELDS = [
    "period",
    "entries",
    "vouchers",
    "debit_total",
    "credit_total",
    "issues_high",
    "issues_medium",
    "issues_low",
    "issues_info",
]


def write_outputs(result: AnalyseResult, out_dir: Path, *, source_file: str = "") -> None:
    """把结果写到 out_dir；CSV 全部 utf-8-sig，双击能开。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # --- standard_entries ---
    entry_rows = []
    for entry in result.entries:
        row = dict(entry)
        row["aux"] = json.dumps(entry["aux"], ensure_ascii=False) if entry["aux"] else ""
        row["extras"] = json.dumps(entry["extras"], ensure_ascii=False) if entry["extras"] else ""
        entry_rows.append(row)
    _write_csv(out_dir / "standard_entries.csv", entry_rows, ENTRY_FIELDS)

    # --- vouchers ---
    (out_dir / "vouchers.json").write_text(
        json.dumps(result.vouchers, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # --- subject summary ---
    _write_csv(out_dir / "subject_summary.csv", result.summary, SUMMARY_FIELDS)

    # --- issues ---
    issue_rows = []
    flat_issues = []
    for issue in result.issues:
        location = issue.get("location") or {}
        flat = {
            **issue,
            "file": location.get("file", ""),
            "sheet": location.get("sheet", ""),
            "rows": ";".join(str(row) for row in location.get("rows", [])),
        }
        flat_issues.append(flat)
        issue_rows.append(flat)
    _write_csv(out_dir / "issues.csv", issue_rows, ISSUE_FIELDS)
    (out_dir / "issues.json").write_text(
        json.dumps(result.issues, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # --- period summary ---
    _write_csv(out_dir / "period_summary.csv", result.period_summary, PERIOD_FIELDS)

    # --- excluded rows ---
    _write_csv(out_dir / "excluded_rows.csv", result.excluded, EXCLUDED_FIELDS)

    # --- run.json ---
    meta = {
        "tool": "ledger-standard",
        "version": "0.1.0",
        "input_file": Path(source_file).name if source_file else "",
        "stats": result.stats,
        "coverage_notes": [
            "只输入了序时账；未用科目余额表、总账、财务报表做勾稽。",
            "借贷平衡与凭证号连续只能证明内部一致，不能证明总体完整。",
            "本工具不替代审计判断。",
        ],
    }
    (out_dir / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
