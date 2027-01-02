"""体检灯六检查 HC-01~HC-06：纯函数，读 store 数据，Decimal 重算。

铁律：
- 金额一律 Decimal，只对 store 里两位小数字符串做加减比较，不信任任何落库合计列。
- 「fail」= 发现机械不一致；「skip」= 数据不足不适用（如缺上期余额表）；「pass」= 未发现不一致。
- 「通过」= 未发现机械不一致，不是「账没问题」。
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Sequence, Tuple

ZERO = Decimal("0.00")
SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}


@dataclass
class CheckResult:
    code: str
    name: str
    status: str                 # pass / fail / skip / warning
    severity: str               # high / medium / ""（fail 时的最高级别）
    summary: str
    issues: List[Dict[str, Any]] = field(default_factory=list)
    gaps: List[str] = field(default_factory=list)


def _dec(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def _fmt(value: Decimal) -> str:
    if value == 0:
        value = ZERO
    return format(value.quantize(Decimal("0.01")), "f")


def _worst_severity(issues: Sequence[Dict[str, Any]]) -> str:
    if not issues:
        return ""
    return max((i["severity"] for i in issues), key=lambda s: SEVERITY_ORDER.get(s, 0))


def health_issue_key(
    rule_code: str,
    company: str,
    period: str,
    voucher: str,
    rows: Sequence[int],
    title: str,
) -> str:
    """稳定 issue key：ik_ + sha1(rule|company|period|voucher|sorted(rows)|title)[:12]。"""
    payload = [
        str(rule_code or ""),
        str(company or ""),
        str(period or ""),
        str(voucher or ""),
        sorted(int(r) for r in (rows or [])),
        str(title or ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "ik_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _issue(
    rule_code: str,
    severity: str,
    category: str,
    title: str,
    detail: str,
    *,
    company: str,
    period: str,
    voucher: str,
    rows: Sequence[int],
    evidence: str,
) -> Dict[str, Any]:
    return {
        "rule_code": rule_code,
        "severity": severity,
        "category": category,
        "title": title,
        "detail": detail,
        "company": company or "",
        "period": period or "",
        "voucher": voucher or "",
        "location": {"file": "", "sheet": "", "rows": [int(r) for r in (rows or [])]},
        "evidence": evidence or "",
        "issue_key": health_issue_key(rule_code, company, period, voucher, rows, title),
    }


def _prev_month(period: str) -> str:
    y, m = (int(part) for part in str(period).split("-"))
    m -= 1
    if m == 0:
        y -= 1
        m = 12
    return "%04d-%02d" % (y, m)


def _months_between(start: str, end: str) -> List[str]:
    y1, m1 = (int(part) for part in str(start).split("-"))
    y2, m2 = (int(part) for part in str(end).split("-"))
    out: List[str] = []
    y, m = y1, m1
    while (y, m) <= (y2, m2):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m == 13:
            y += 1
            m = 1
    return out


def _net_opening(b: Dict[str, Any]) -> Decimal:
    return _dec(b["opening_debit"]) - _dec(b["opening_credit"])


def _net_closing(b: Dict[str, Any]) -> Decimal:
    return _dec(b["closing_debit"]) - _dec(b["closing_credit"])


def _leaf_rows(balances: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """末级科目：没有更长科目编码以其为前缀（与 balance-standard「最长前缀=父级」同算法）。"""
    codes = {b["account_code"] for b in balances if b.get("account_code")}
    return [
        b
        for b in balances
        if b.get("account_code")
        and not any(other != b["account_code"] and other.startswith(b["account_code"]) for other in codes)
    ]


def _continuity(
    prev_map: Dict[str, Dict[str, Any]],
    cur_map: Dict[str, Dict[str, Any]],
    prev_period: str,
    cur_period: str,
    company: str,
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for code in sorted(set(prev_map) | set(cur_map)):
        p = prev_map.get(code)
        c = cur_map.get(code)
        prev_close = _net_closing(p) if p else ZERO
        cur_open = _net_opening(c) if c else ZERO
        if prev_close != cur_open:
            issues.append(
                _issue(
                    "HC-01",
                    "high",
                    "data_quality",
                    "%s 期初衔接不平" % code,
                    "%s 期末净额 %s → %s 期初净额 %s，差 %s"
                    % (prev_period, _fmt(prev_close), cur_period, _fmt(cur_open), _fmt(abs(prev_close - cur_open))),
                    company=company,
                    period=cur_period,
                    voucher="",
                    rows=[],
                    evidence="科目 %s：%s 期末借−贷 %s vs %s 期初借−贷 %s"
                    % (code, prev_period, _fmt(prev_close), cur_period, _fmt(cur_open)),
                )
            )
    return issues


def hc01_opening_continuity(
    balances: Sequence[Dict[str, Any]],
    period_start: str,
    period_end: str,
    company: str,
) -> CheckResult:
    """HC-01 期初衔接：上期期末 = 本期期初（逐科目）。无上期余额表 → skip + 缺口。"""
    if not balances:
        return CheckResult("HC-01", "期初衔接", "skip", "", "无余额表数据", gaps=["缺余额表"])
    if not period_start:
        return CheckResult("HC-01", "期初衔接", "skip", "", "未配置审计期间起点", gaps=["缺审计期间起点"])

    by_period: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    for b in balances:
        by_period[b["period"]][b["account_code"]] = b

    issues: List[Dict[str, Any]] = []
    gaps: List[str] = []
    checked_any = False

    # 上期 → 审计期间首月
    prev = _prev_month(period_start)
    if prev in by_period and period_start in by_period:
        issues += _continuity(by_period[prev], by_period[period_start], prev, period_start, company)
        checked_any = True
    elif period_start in by_period:
        gaps.append("缺上期余额表 %s" % prev)

    # 审计期间内的相邻月对（缺任一侧跳过，覆盖缺失交给 HC-06）
    if period_end:
        months = _months_between(period_start, period_end)
        for i in range(1, len(months)):
            p_prev, p_cur = months[i - 1], months[i]
            if p_prev in by_period and p_cur in by_period:
                issues += _continuity(by_period[p_prev], by_period[p_cur], p_prev, p_cur, company)
                checked_any = True

    if issues:
        return CheckResult("HC-01", "期初衔接", "fail", "high", "%d 个科目期初衔接不平" % len(issues), issues=issues, gaps=gaps)
    if gaps:
        return CheckResult("HC-01", "期初衔接", "skip", "", "待补上期余额表", gaps=gaps)
    if not checked_any:
        return CheckResult("HC-01", "期初衔接", "skip", "", "无相邻月份余额表可衔接", gaps=gaps)
    return CheckResult("HC-01", "期初衔接", "pass", "", "期初衔接一致", gaps=gaps)


def hc02_voucher_balance(entries: Sequence[Dict[str, Any]]) -> CheckResult:
    """HC-02 借贷平衡：读 entries 按凭证分组重算借贷合计。"""
    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for e in entries:
        groups[(e["company"], e["period"], e["voucher"])].append(e)
    issues: List[Dict[str, Any]] = []
    for (company, period, voucher), rows in groups.items():
        debit = sum((_dec(e["debit"]) for e in rows), ZERO)
        credit = sum((_dec(e["credit"]) for e in rows), ZERO)
        if debit != credit:
            issues.append(
                _issue(
                    "HC-02",
                    "high",
                    "data_quality",
                    "%s 借贷不平" % voucher,
                    "借方合计 %s，贷方合计 %s，差额 %s" % (_fmt(debit), _fmt(credit), _fmt(abs(debit - credit))),
                    company=company,
                    period=period,
                    voucher=voucher,
                    rows=sorted(e["src_row"] for e in rows),
                    evidence="借 %s / 贷 %s" % (_fmt(debit), _fmt(credit)),
                )
            )
    status = "fail" if issues else "pass"
    summary = "%d 张凭证借贷不平" % len(issues) if issues else "%d 张凭证均借贷平衡" % len(groups)
    return CheckResult("HC-02", "借贷平衡", status, "high" if issues else "", summary, issues=issues)


def hc03_trial_balance(balances: Sequence[Dict[str, Any]]) -> CheckResult:
    """HC-03 试算平衡：按公司×期间，末级科目期初/本期/期末三对借贷合计分别相等。"""
    if not balances:
        return CheckResult("HC-03", "试算平衡", "skip", "", "无余额表数据", gaps=["缺余额表"])
    leaves = _leaf_rows(balances)
    if not leaves:
        return CheckResult("HC-03", "试算平衡", "skip", "", "无末级科目", gaps=["缺末级科目"])

    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in leaves:
        groups[(r.get("company") or "", r.get("period") or "")].append(r)

    issues: List[Dict[str, Any]] = []
    for (company, period), rows in sorted(groups.items()):
        msgs: List[str] = []
        for d, c in (("opening_debit", "opening_credit"), ("period_debit", "period_credit"), ("closing_debit", "closing_credit")):
            td = sum((_dec(r[d]) for r in rows), ZERO)
            tc = sum((_dec(r[c]) for r in rows), ZERO)
            if td != tc:
                msgs.append("%s %s ≠ %s %s（差 %s）" % (d, _fmt(td), c, _fmt(tc), _fmt(abs(td - tc))))
        if msgs:
            issues.append(
                _issue(
                    "HC-03",
                    "high",
                    "data_quality",
                    "试算不平衡",
                    "按末级科目（%d 个）汇总：%s" % (len(rows), "；".join(msgs)),
                    company=company,
                    period=period,
                    voucher="",
                    rows=[],
                    evidence="；".join(msgs),
                )
            )
    status = "fail" if issues else "pass"
    summary = "试算不平衡" if issues else "%d 个期间试算平衡" % len(groups)
    return CheckResult("HC-03", "试算平衡", status, "high" if issues else "", summary, issues=issues)


def hc04_ledger_balance_reconcile(
    entries: Sequence[Dict[str, Any]], balances: Sequence[Dict[str, Any]]
) -> CheckResult:
    """HC-04 账表勾稽：按公司×期间，序时账科目汇总本期发生额 = 余额表末级本期发生额。"""
    if not entries and not balances:
        return CheckResult("HC-04", "账表勾稽", "skip", "", "无序时账也无余额表", gaps=["缺序时账/余额表"])

    entry_agg: Dict[Tuple[str, str, str], List[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for e in entries:
        key = (str(e.get("company") or ""), str(e.get("period") or ""), str(e.get("account_code") or ""))
        entry_agg[key][0] += _dec(e["debit"])
        entry_agg[key][1] += _dec(e["credit"])

    leaves = _leaf_rows(balances)
    bal_map: Dict[Tuple[str, str, str], Dict[str, Any]] = {
        (str(b.get("company") or ""), str(b.get("period") or ""), str(b.get("account_code") or "")): b
        for b in leaves
    }

    periods = sorted({k[:2] for k in entry_agg} | {k[:2] for k in bal_map})
    issues: List[Dict[str, Any]] = []
    for (company, period) in periods:
        codes = sorted(
            {k[2] for k in entry_agg if k[:2] == (company, period)}
            | {k[2] for k in bal_map if k[:2] == (company, period)}
        )
        for code in codes:
            ld, lc = entry_agg.get((company, period, code), [ZERO, ZERO])
            b = bal_map.get((company, period, code))
            if b is not None:
                bd = _dec(b["period_debit"])
                bc = _dec(b["period_credit"])
                if (company, period, code) in entry_agg:
                    if bd != ld or bc != lc:
                        issues.append(
                            _issue(
                                "HC-04",
                                "high",
                                "reconciliation",
                                "%s 科目余额表与序时账本期发生额不一致" % code,
                                "余额表 借 %s / 贷 %s；序时账 借 %s / 贷 %s；差 借 %s / 贷 %s"
                                % (_fmt(bd), _fmt(bc), _fmt(ld), _fmt(lc), _fmt(bd - ld), _fmt(bc - lc)),
                                company=company,
                                period=period,
                                voucher="",
                                rows=[],
                                evidence="account_code=%s" % code,
                            )
                        )
                elif bd != 0 or bc != 0:
                    issues.append(
                        _issue(
                            "HC-04",
                            "medium",
                            "reconciliation",
                            "%s 余额表有发生额，序时账没有" % code,
                            "余额表 借 %s / 贷 %s，序时账汇总无记录" % (_fmt(bd), _fmt(bc)),
                            company=company,
                            period=period,
                            voucher="",
                            rows=[],
                            evidence="account_code=%s" % code,
                        )
                    )
            elif ld != 0 or lc != 0:
                issues.append(
                    _issue(
                        "HC-04",
                        "high",
                        "reconciliation",
                        "%s 在科目余额表里找不到" % code,
                        "序时账汇总有发生额（借 %s / 贷 %s），但余额表末级科目没有此编码" % (_fmt(ld), _fmt(lc)),
                        company=company,
                        period=period,
                        voucher="",
                        rows=[],
                        evidence="account_code=%s" % code,
                    )
                )

    status = "fail" if issues else "pass"
    summary = "%d 个科目勾稽不一致" % len(issues) if issues else "%d 个期间账表一致" % len(periods)
    return CheckResult("HC-04", "账表勾稽", status, _worst_severity(issues), summary, issues=issues)


def hc05_balance_equation(balances: Sequence[Dict[str, Any]]) -> CheckResult:
    """HC-05 余额勾稽：期初 + 本期借 − 本期贷 = 期末（逐科目，含父级）。"""
    if not balances:
        return CheckResult("HC-05", "余额勾稽", "skip", "", "无余额表数据", gaps=["缺余额表"])
    issues: List[Dict[str, Any]] = []
    for r in balances:
        opening = _net_opening(r)
        movement = _dec(r["period_debit"]) - _dec(r["period_credit"])
        closing = _net_closing(r)
        if opening + movement != closing:
            issues.append(
                _issue(
                    "HC-05",
                    "high",
                    "data_quality",
                    "%s 余额等式不成立" % r["account_code"],
                    "%s：期初 %s + 本期借−贷 %s = %s，但期末借−贷 %s，差 %s"
                    % (
                        r["account_name"] or r["account_code"],
                        _fmt(opening),
                        _fmt(movement),
                        _fmt(opening + movement),
                        _fmt(closing),
                        _fmt(opening + movement - closing),
                    ),
                    company=r.get("company") or "",
                    period=r.get("period") or "",
                    voucher="",
                    rows=[],
                    evidence="科目 %s；期初借 %s 贷 %s；本期借 %s 贷 %s；期末借 %s 贷 %s"
                    % (
                        r["account_code"],
                        r["opening_debit"],
                        r["opening_credit"],
                        r["period_debit"],
                        r["period_credit"],
                        r["closing_debit"],
                        r["closing_credit"],
                    ),
                )
            )
    status = "fail" if issues else "pass"
    summary = "%d 个科目余额等式不成立" % len(issues) if issues else "%d 个科目余额等式成立" % len(balances)
    return CheckResult("HC-05", "余额勾稽", status, "high" if issues else "", summary, issues=issues)


def hc06_coverage(
    period_coverage: Sequence[Dict[str, Any]],
    period_start: str,
    period_end: str,
    company: str,
) -> CheckResult:
    """HC-06 覆盖完整性：审计期间逐月序时账+余额表都覆盖。缺月 → medium。"""
    if not period_start or not period_end:
        return CheckResult("HC-06", "覆盖完整性", "skip", "", "未配置审计期间", gaps=["缺审计期间"])
    months = _months_between(period_start, period_end)
    pcs = [pc for pc in period_coverage if not company or pc.get("company") == company]
    by_period = {pc["period"]: pc for pc in pcs}
    missing_ledger: List[str] = []
    missing_balance: List[str] = []
    for m in months:
        pc = by_period.get(m)
        if not (pc and pc.get("ledger_batch_id")):
            missing_ledger.append(m)
        if not (pc and pc.get("balance_batch_id")):
            missing_balance.append(m)
    issues: List[Dict[str, Any]] = []
    gaps: List[str] = []
    if missing_ledger or missing_balance:
        parts: List[str] = []
        if missing_ledger:
            parts.append("缺序时账：%s" % "、".join(missing_ledger))
        if missing_balance:
            parts.append("缺余额表：%s" % "、".join(missing_balance))
        evidence = "；".join(parts)
        detail = "审计期间 %s~%s 覆盖不完整：%s" % (period_start, period_end, evidence)
        issues.append(
            _issue(
                "HC-06",
                "medium",
                "data_quality",
                "覆盖完整性缺失",
                detail,
                company=company,
                period=period_start,
                voucher="",
                rows=[],
                evidence=evidence,
            )
        )
        gaps.extend("缺序时账 %s" % m for m in missing_ledger)
        gaps.extend("缺余额表 %s" % m for m in missing_balance)
    status = "fail" if issues else "pass"
    summary = "缺 %d 个月份覆盖" % (len(missing_ledger) + len(missing_balance)) if issues else "%d 个月份覆盖完整" % len(months)
    return CheckResult("HC-06", "覆盖完整性", status, "medium" if issues else "", summary, issues=issues, gaps=gaps)
