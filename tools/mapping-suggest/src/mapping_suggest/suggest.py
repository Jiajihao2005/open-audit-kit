"""mapping-suggest：让 AI 看表头 + 前几行，提 mapping；代码校验后才算数。

硬约定（和仓库一致）：
- AI 只提「列字母、sheet 名、起始行号、期间 / 公司字符串」——金额一个都不让它输出。
- 每个 AI 调用独立：只给这个任务的表头画像，不给聊天历史；记 input_hash / prompt 版本 / 模型。
- 输出走 JSON，先过 ledger-standard / balance-standard 的 validate_mapping 才返回。
- 校验不过最多重试一次（把校验错误原样告诉 AI，让它修）；仍不过就报错，不硬用。
- 表头指纹缓存：人确认过的 mapping 按表头指纹存（cache.py），同格式下次 0 次 AI。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import ai, cache
from .profile import header_fingerprint, profile_workbook

VERSION = "0.1.0"
PROMPT_VERSION = "mapping-suggest/v1"
KINDS = ("ledger", "balance")

_TOOLS_DIR = Path(__file__).resolve().parents[3]  # .../open-audit-kit/tools


class SuggestError(ValueError):
    """AI 没提出可用的 mapping（文件读不了 / 输出不是 JSON / 校验不过）。"""


def _ensure_sibling_src() -> None:
    """仓库里直接跑（没 pip install）时，把同级 tools/*/src 加到 sys.path。"""
    if _TOOLS_DIR.is_dir():
        for src in sorted(_TOOLS_DIR.glob("*/src")):
            if src.is_dir() and str(src) not in sys.path:
                sys.path.insert(0, str(src))


def _validate(kind: str, mapping: Dict[str, Any]) -> None:
    """用对应工具自己的 validate_mapping 校验（不另写一套规则）。"""
    _ensure_sibling_src()
    if kind == "ledger":
        from ledger_standard.core import MappingError, validate_mapping  # type: ignore
    else:
        from balance_standard.core import MappingError, validate_mapping  # type: ignore
    try:
        validate_mapping(mapping)
    except MappingError as exc:
        raise SuggestError(str(exc)) from exc


# ---------------------------------------------------------------------------
# 提示词
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """你是审计工具箱里的「账表格式识别」助手。你只做一件事：看账表的表头与前几行，判断每一列是什么，提出一份 mapping JSON。

硬性规则：
1. 只输出一个 JSON 对象。不要解释，不要用 markdown 代码块。
2. 只能引用给出的 sheet 名和列字母（A、B、C…）；不要编造不存在的 sheet 或列。
3. 不确定的字段不要猜：不要填它，写进 uncertain，并写明原因。
4. 你只提「列的位置」（列字母）、sheet 名、起始行号、期间 / 公司字符串；不要输出任何金额，不要做加减乘除。
5. data_start_row 是 Excel 行号（从 1 开始），必须是第一条数据所在的行；表头可能占多行。
6. skip_rows_if_contains 是数据区里「出现就跳过」的合计 / 累计行字样。
"""

_LEDGER_GUIDE = """任务：这是一份序时账（或序时账明细），请提出 ledger-standard 用的 mapping。

字段说明：
- sheet：序时账所在的 sheet 名（必须是下面给出的 sheet 之一）
- data_start_row：第一条数据所在的 Excel 行号（整数）
- company：公司名（从标题 / 表头文字里读；读不到填 ""）
- scope："full_ledger"（通常是完整序时账）；如果这是只按单个科目筛出来的明细（没有对方科目、凭证号不全），用 "account_detail"
- columns（值一律是 Excel 列字母）：
  - 必填：date 日期、voucher 凭证号、debit 借方金额、credit 贷方金额
  - 选填：voucher_type 凭证类型（如「记」）、summary 摘要、account_code 科目编码、account_name 科目名称、company_column 公司名列（一行一家公司时）
  - aux：辅助核算列 {"标签": "列字母"}，如 {"往来单位": "J", "部门": "K"}；没有就不写
- skip_rows_if_contains：数据区里出现这些字样就跳过的行（如 ["合计", "本年累计", "期初余额"]）
- uncertain：[{"field": "...", "reason": "..."}]，没有就 []
- notes：["..."]，给审计人员看的提醒，没有就 []

注意：没有映射到任何字段的普通列不用管（由代码原样收进 extras，不会丢）。"""

_BALANCE_GUIDE = """任务：这是一份科目余额表，请提出 balance-standard 用的 mapping。

字段说明：
- sheet：科目余额表所在的 sheet 名（必须是下面给出的 sheet 之一）
- data_start_row：第一条数据所在的 Excel 行号（整数）
- period：会计期间 "YYYY-MM"（从标题 / 表头里读，如「2026年7月」→ "2026-07"）；读不出来就写 null 并放进 uncertain
- company：公司名（读不到填 ""）
- columns（值一律是 Excel 列字母）：
  - 必填：account_code 科目编码、opening_debit 期初借方、opening_credit 期初贷方、debit 本期借方、credit 本期贷方、ending_debit 期末借方、ending_credit 期末贷方
  - 选填：account_name 科目名称
  - 如果表里是「方向 + 余额」两列而不是借方 / 贷方两列，现有格式暂时表达不了——照实填能填的，并在 uncertain 里写明哪一列对不上，不要硬编
- skip_rows_if_contains：数据区里出现这些字样就跳过的行（如 ["合计", "总计"]）
- uncertain：[{"field": "...", "reason": "..."}]，没有就 []
- notes：["..."]，给审计人员看的提醒，没有就 []"""

_OUTPUT_SHAPE: Dict[str, Dict[str, Any]] = {
    "ledger": {
        "sheet": "序时账",
        "data_start_row": 3,
        "company": "示例公司",
        "scope": "full_ledger",
        "columns": {
            "date": "B", "voucher_type": "C", "voucher": "D", "summary": "E",
            "account_code": "F", "account_name": "G", "debit": "H", "credit": "I",
            "aux": {"往来单位": "J"},
        },
        "skip_rows_if_contains": ["合计", "本年累计"],
        "uncertain": [],
        "notes": [],
    },
    "balance": {
        "sheet": "科目余额表",
        "data_start_row": 3,
        "period": "2026-07",
        "company": "示例公司",
        "columns": {
            "account_code": "A", "account_name": "B",
            "opening_debit": "C", "opening_credit": "D",
            "debit": "E", "credit": "F",
            "ending_debit": "G", "ending_credit": "H",
        },
        "skip_rows_if_contains": ["合计", "总计"],
        "uncertain": [],
        "notes": [],
    },
}

_LEDGER_COLUMN_FIELDS = (
    "date", "voucher_type", "voucher", "summary", "account_code", "account_name",
    "debit", "credit", "company_column",
)
_BALANCE_COLUMN_FIELDS = (
    "account_code", "account_name", "opening_debit", "opening_credit",
    "debit", "credit", "ending_debit", "ending_credit",
)


def build_messages(kind: str, profile: Dict[str, Any]) -> Tuple[str, str]:
    """拼 system + user。user 里只有这张表的表头画像 + 字段说明，没有聊天历史。"""
    guide = _LEDGER_GUIDE if kind == "ledger" else _BALANCE_GUIDE
    shape = _OUTPUT_SHAPE[kind]
    user = (
        "文件：%s\n" % profile.get("file", "")
        + "工作簿里的 sheet：%s\n\n" % "、".join(profile.get("all_sheet_names", []))
        + "表头画像（行号是 Excel 行号；列是大写字母；samples 是前几个非空样例）：\n"
        + json.dumps(profile.get("sheets", []), ensure_ascii=False, indent=1)
        + "\n\n" + guide
        + "\n输出 JSON 的形状（只是示例，值要按实际表格填）：\n"
        + json.dumps(shape, ensure_ascii=False, indent=1)
        + "\n\n请只输出 JSON。"
    )
    return SYSTEM_PROMPT, user


# ---------------------------------------------------------------------------
# 解析 / 规范化 / 校验
# ---------------------------------------------------------------------------

def _extract_json(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw).strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise SuggestError("AI 返回的不是 JSON 对象：%s" % raw[:160])
        try:
            obj = json.loads(raw[start:end + 1])
        except json.JSONDecodeError as exc:
            raise SuggestError("AI 返回的 JSON 解析失败：%s" % exc)
    if not isinstance(obj, dict):
        raise SuggestError("AI 返回的 JSON 不是对象")
    return obj


def _col_letter(value: Any) -> str:
    text = str(value or "").strip().upper()
    return text if text.isalpha() else ""


def _col_index(letter: str) -> int:
    number = 0
    for char in letter.upper():
        number = number * 26 + (ord(char) - 64)
    return number - 1


def _normalize_mapping(kind: str, obj: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    # 只允许 AI 选「画像里看过」的 sheet（超过 8 个 sheet 或指定了 --sheet 时，没看过的不让选）
    sheet_names = [str(item.get("name")) for item in (profile.get("sheets") or [])]
    if not sheet_names:
        sheet_names = list(profile.get("all_sheet_names") or [])
    sheet = str(obj.get("sheet") or "").strip()
    if not sheet:
        if len(sheet_names) == 1:
            sheet = sheet_names[0]
        else:
            raise SuggestError("AI 没给出 sheet")
    if sheet not in sheet_names:
        raise SuggestError(
            "AI 给的 sheet %r 不在这次看过的 sheet 里（看过：%s；工作簿里全部：%s）"
            % (sheet, "、".join(sheet_names), "、".join(profile.get("all_sheet_names") or []))
        )

    raw_columns = obj.get("columns")
    if not isinstance(raw_columns, dict):
        raise SuggestError("AI 给的 columns 不是对象")
    fields = _LEDGER_COLUMN_FIELDS if kind == "ledger" else _BALANCE_COLUMN_FIELDS
    columns: Dict[str, Any] = {}
    for name in fields:
        letter = _col_letter(raw_columns.get(name))
        if letter:
            columns[name] = letter
    aux = raw_columns.get("aux")
    if isinstance(aux, dict) and kind == "ledger":
        cleaned_aux: Dict[str, str] = {}
        for label, value in aux.items():
            letter = _col_letter(value)
            label_text = str(label or "").strip()
            if letter and label_text:
                cleaned_aux[label_text] = letter
        if cleaned_aux:
            columns["aux"] = cleaned_aux

    raw_start = obj.get("data_start_row")
    if isinstance(raw_start, bool) or (isinstance(raw_start, float) and not raw_start.is_integer()):
        raise SuggestError("AI 给的 data_start_row 不是整数：%r" % (raw_start,))
    try:
        data_start_row = int(raw_start)
    except (TypeError, ValueError):
        raise SuggestError("AI 给的 data_start_row 不是整数：%r" % (raw_start,))
    if data_start_row < 2:
        raise SuggestError("data_start_row 至少是 2（第 1 行通常不是数据）：%r" % data_start_row)

    mapping: Dict[str, Any] = {"version": 1, "sheet": sheet, "data_start_row": data_start_row}
    company = str(obj.get("company") or "").strip()
    if company:
        mapping["company"] = company
    if kind == "ledger":
        scope = str(obj.get("scope") or "").strip()
        if scope == "account_detail":
            mapping["scope"] = "account_detail"
    else:
        period = str(obj.get("period") or "").strip()
        if period:
            mapping["period"] = period
    mapping["columns"] = columns
    skip = obj.get("skip_rows_if_contains")
    if isinstance(skip, list):
        words = [str(item).strip() for item in skip if str(item or "").strip()]
        if words:
            mapping["skip_rows_if_contains"] = words
    return mapping


def _apply_overrides(mapping: Dict[str, Any], kind: str, period: Optional[str], company: Optional[str]) -> None:
    if company is not None and str(company).strip():
        mapping["company"] = str(company).strip()
    if kind == "balance" and period is not None and str(period).strip():
        mapping["period"] = str(period).strip()


def _check_against_profile(kind: str, mapping: Dict[str, Any], profile: Dict[str, Any]) -> None:
    sheet = mapping.get("sheet")
    sheet_info = next((s for s in profile.get("sheets", []) if s.get("name") == sheet), None)
    if sheet_info is None:
        return  # 只看了部分 sheet 时不拦（validate 仍会查必填项）
    width = int(sheet_info.get("width") or 0)
    seen: Dict[str, str] = {}
    items: List[Tuple[str, str]] = []
    for name, value in mapping.get("columns", {}).items():
        if name == "aux":
            items.extend(("aux:%s" % label, str(letter)) for label, letter in (value or {}).items())
        else:
            items.append((name, str(value)))
    for name, letter in items:
        if width and _col_index(letter) + 1 > width:
            raise SuggestError("AI 给的列 %s（字段 %s）超出表宽（只到第 %d 列）" % (letter, name, width))
        if letter in seen:
            raise SuggestError("AI 把 %s 和 %s 映到了同一列 %s" % (seen[letter], name, letter))
        seen[letter] = name
    if "aux" in mapping.get("columns", {}) and kind != "ledger":
        raise SuggestError("aux 只用于 ledger")


def _clean_uncertain(value: Any) -> List[Dict[str, str]]:
    result: List[Dict[str, str]] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                field_name = str(item.get("field") or "").strip()
                reason = str(item.get("reason") or "").strip()
                if field_name or reason:
                    result.append({"field": field_name, "reason": reason})
            elif str(item or "").strip():
                result.append({"field": "", "reason": str(item).strip()})
    return result


def _clean_notes(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item or "").strip()]


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 对外的入口
# ---------------------------------------------------------------------------

@dataclass
class Suggestion:
    kind: str
    mapping: Dict[str, Any]
    notes: List[str] = field(default_factory=list)
    uncertain: List[Dict[str, str]] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mapping": self.mapping,
            "notes": self.notes,
            "uncertain": self.uncertain,
            "meta": self.meta,
        }


def suggest_mapping(
    file_path: Any,
    kind: str,
    *,
    period: Optional[str] = None,
    company: Optional[str] = None,
    use_cache: bool = True,
    only_sheet: Optional[str] = None,
    settings: Optional[ai.AIConfig] = None,
    max_attempts: int = 2,
    cache_path: Optional[Path] = None,
) -> Suggestion:
    """让 AI 看表头提 mapping。返回前已经过 validate_mapping 校验。

    缓存命中（人确认过的同表头格式）时不调 AI。
    没配 AI 抛 ai.AINotConfigured；调用失败抛 ai.AIError；输出不可用抛 SuggestError。
    """
    if kind not in KINDS:
        raise SuggestError("kind 只能是 %s（拿到 %r）" % (" / ".join(KINDS), kind))
    try:
        profile = profile_workbook(file_path, only_sheet=only_sheet)
    except (FileNotFoundError, ValueError) as exc:
        raise SuggestError(str(exc)) from exc
    fingerprint = header_fingerprint(profile, kind)

    if use_cache:
        entry = cache.lookup(fingerprint, kind, path=cache_path)
        if entry is not None:
            mapping = json.loads(json.dumps(entry["mapping"]))
            _apply_overrides(mapping, kind, period, company)
            try:
                _validate(kind, mapping)
            except SuggestError:
                entry = None  # 缓存坏了（比如旧版本写的），不用它，改走 AI
            if entry is not None:
                meta = {
                    "tool": "mapping-suggest", "version": VERSION, "kind": kind,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "cached": True, "fingerprint": fingerprint,
                    "model": entry.get("model") or "", "prompt_version": entry.get("prompt_version") or "",
                    "input_hash": "", "attempts": 0, "file": profile.get("file", ""),
                }
                return Suggestion(
                    kind=kind, mapping=mapping,
                    notes=list(entry.get("notes") or []),
                    uncertain=list(entry.get("uncertain") or []),
                    meta=meta,
                )

    config = settings or ai.config_from_env()
    system, base_user = build_messages(kind, profile)
    calls: List[Dict[str, Any]] = []
    user = base_user
    mapping: Optional[Dict[str, Any]] = None
    obj: Optional[Dict[str, Any]] = None
    last_error: Optional[SuggestError] = None
    attempts = max(int(max_attempts), 1)
    for attempt in range(1, attempts + 1):
        input_hash = _hash_text(system + "\n\n" + user)
        text = ai.chat(config, system, user)
        calls.append({
            "attempt": attempt, "input_hash": input_hash, "model": config.model,
            "prompt_version": PROMPT_VERSION, "output_chars": len(text),
        })
        try:
            obj = _extract_json(text)
            mapping = _normalize_mapping(kind, obj, profile)
            _apply_overrides(mapping, kind, period, company)
            _check_against_profile(kind, mapping, profile)
            _validate(kind, mapping)
            break
        except SuggestError as exc:
            last_error = exc
            mapping = None
            if attempt >= attempts:
                raise SuggestError("AI 提出的 mapping 没有通过校验（试了 %d 次）：%s" % (attempt, exc)) from exc
            user = base_user + "\n\n上一次的输出没有通过校验：" + str(exc) + "\n请修正后，只输出修正后的 JSON。"
    if mapping is None or obj is None:  # pragma: no cover - 循环里已经抛了
        raise SuggestError(str(last_error or "AI 没有给出 mapping"))

    notes = _clean_notes(obj.get("notes"))
    uncertain = _clean_uncertain(obj.get("uncertain"))
    meta = {
        "tool": "mapping-suggest", "version": VERSION, "kind": kind,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "cached": False, "fingerprint": fingerprint,
        "model": config.model, "protocol": config.protocol,
        "prompt_version": PROMPT_VERSION,
        "input_hash": calls[0]["input_hash"], "attempts": len(calls), "calls": calls,
        "file": profile.get("file", ""),
    }
    return Suggestion(kind=kind, mapping=mapping, notes=notes, uncertain=uncertain, meta=meta)


def remember_mapping(
    file_path: Any,
    kind: str,
    mapping: Dict[str, Any],
    *,
    source: str = "cli",
    model: str = "",
    prompt_version: str = "",
    notes: Optional[Sequence[str]] = None,
    uncertain: Optional[Sequence[Dict[str, str]]] = None,
    only_sheet: Optional[str] = None,
    cache_path: Optional[Path] = None,
) -> Optional[str]:
    """把人确认过的 mapping 按表头指纹存进缓存；返回指纹（文件读不了返回 None）。"""
    try:
        profile = profile_workbook(file_path, only_sheet=only_sheet)
    except (FileNotFoundError, ValueError):
        return None
    fingerprint = header_fingerprint(profile, kind)
    cache.remember(
        fingerprint, kind, mapping, source=source, model=model, prompt_version=prompt_version,
        notes=list(notes or []), uncertain=list(uncertain or []), path=cache_path,
    )
    return fingerprint
