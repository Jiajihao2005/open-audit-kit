"""shenji-recognize：上传批次与识别防呆（A3）。

一条主线：
    xlsx 文件 → sha256/size → 查重 → 建批次 → 识别（公司/税号/期间/行数）
              → 项目绑定校验 → 整包替换预览 → 识别报告

复用（不重造）：
- mapping-suggest 的 profile_workbook（表头画像）/ suggest_mapping（AI 提 mapping，可选）
- ledger-standard 的 parse_date（期间 min/max）
- store 的 create_batch / update_batch / find_duplicate_by_sha256 / current_project

铁律：识别阶段不碰金额、不引入 float；拿不准进 uncertain，不硬猜。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VERSION = "0.1.0"

# 单机版固定项目 id（与 store 的 K-08 一致）
DEFAULT_PROJECT_ID = "default"

_TOOLS_DIR = Path(__file__).resolve().parents[3]  # .../tools

KINDS = ("ledger", "balance")

# 统一社会信用代码：18 位，字符集排除 I/O/S/V/Z
_CREDIT_CODE_RE = re.compile(r"[0-9A-HJ-NPQRTUWXY]{18}")
# 老税号：15 位数字（只在含「税号」标签的文本里找，避免误抓普通 15 位数字）
_TAX_ID_15_RE = re.compile(r"\b\d{15}\b")
_TAX_LABELS = ("统一社会信用代码", "纳税人识别号", "税号", "信用代码", "纳税人")

# 公司名：以 公司 / 有限公司 / 股份有限公司 / 有限责任公司 / 企业 / 事务所 结尾
_COMPANY_SUFFIX = "(?:有限责任公司|股份有限公司|有限公司|公司|企业|事务所)"
_COMPANY_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fa5（）()]{2,}%s" % _COMPANY_SUFFIX)

# 期间字符串：2026年7月 / 2026-07
_PERIOD_CN_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月")
_PERIOD_HYPHEN_RE = re.compile(r"\b(\d{4})-(\d{1,2})\b")

# 表头关键词
_DATE_HEADER_RE = re.compile(r"(记账日期|凭证日期|业务日期|日期)")
_BALANCE_HEADER_RE = re.compile(r"(科目编码|科目名称|account|Account)")

# 数据扫描要跳过的「合计/汇总」行字样
_SKIP_WORDS = ("合计", "本年累计", "本年合计", "累计", "小计", "总计")


class RecognizeError(Exception):
    """识别失败（文件读不了 / 类型不支持）。"""


def _ensure_sibling_src() -> None:
    """仓库里直接跑（没 pip install）时，把同级 tools/*/src 加到 sys.path。"""
    if not _TOOLS_DIR.is_dir():
        return
    for src in sorted(_TOOLS_DIR.glob("*/src")):
        if src.is_dir() and str(src) not in sys.path:
            sys.path.insert(0, str(src))


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return ("%.6f" % value).rstrip("0").rstrip(".")
    return str(value).strip().replace("\n", " ").replace("\r", " ")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_period(text: Any) -> Optional[str]:
    """从文本抽「YYYY-MM」期间；抽不到返回 None。"""
    t = str(text or "").strip()
    m = _PERIOD_CN_RE.search(t)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12:
            return "%04d-%02d" % (year, month)
    m = _PERIOD_HYPHEN_RE.search(t)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12:
            return "%04d-%02d" % (year, month)
    return None


# ---------------------------------------------------------------------------
# 识别报告
# ---------------------------------------------------------------------------


@dataclass
class RecognitionReport:
    batch_id: str = ""
    file_name: str = ""
    file_sha256: str = ""
    file_size: Optional[int] = None
    batch_type: str = ""
    detected: Dict[str, Any] = field(default_factory=dict)
    uncertain: List[Dict[str, Any]] = field(default_factory=list)
    file_name_hints: Dict[str, str] = field(default_factory=dict)
    binding: Dict[str, Any] = field(default_factory=dict)
    duplicate: Dict[str, Any] = field(default_factory=dict)
    replace_preview: Dict[str, Any] = field(default_factory=dict)
    merge_status: str = "received"
    merge_status_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "file_name": self.file_name,
            "file_sha256": self.file_sha256,
            "file_size": self.file_size,
            "batch_type": self.batch_type,
            "detected": self.detected,
            "uncertain": self.uncertain,
            "file_name_hints": self.file_name_hints,
            "binding": self.binding,
            "duplicate": self.duplicate,
            "replace_preview": self.replace_preview,
            "merge_status": self.merge_status,
            "merge_status_reason": self.merge_status_reason,
        }


# ---------------------------------------------------------------------------
# 表头画像（复用 mapping-suggest）
# ---------------------------------------------------------------------------


def _profile(path: Path) -> Dict[str, Any]:
    _ensure_sibling_src()
    try:
        from mapping_suggest.profile import profile_workbook
        return profile_workbook(str(path))
    except Exception as exc:
        raise RecognizeError("读不了 xlsx 表头画像：%s" % exc) from exc


def _header_texts(profile: Dict[str, Any]) -> List[str]:
    """表头区（前 12 行）所有非空单元格文字，去重保序。"""
    texts: List[str] = []
    for sheet in profile.get("sheets") or []:
        for row in sheet.get("top_rows") or []:
            for _col, text in (row.get("cells") or {}).items():
                text = str(text).strip()
                if text and text not in texts:
                    texts.append(text)
    return texts


def _sample_texts(profile: Dict[str, Any]) -> List[str]:
    """表头 + 每列样例文字（税号可能出现在数据样例里）。"""
    texts = _header_texts(profile)
    for sheet in profile.get("sheets") or []:
        for col in sheet.get("columns") or []:
            for sample in col.get("samples") or []:
                sample = str(sample).strip()
                if sample and sample not in texts:
                    texts.append(sample)
    return texts


def _file_name_hints(file_name: str) -> Dict[str, str]:
    """从文件名抽公司/税号/期间 hint（只参考，不覆盖内容识别）。"""
    hints: Dict[str, str] = {}
    base = Path(str(file_name)).stem
    m = _COMPANY_RE.search(base)
    if m:
        hints["company"] = m.group(0).strip(" \t，。；：:（）()【】[]")
    m = _CREDIT_CODE_RE.search(base)
    if m:
        hints["tax_id"] = m.group(0)
    p = extract_period(base)
    if p:
        hints["period"] = p
    return hints


# ---------------------------------------------------------------------------
# 识别子项
# ---------------------------------------------------------------------------


def _recognize_company(profile: Dict[str, Any]) -> Tuple[str, List[str], List[Dict[str, Any]]]:
    """公司名识别：扫表头/标题里的「公司/企业/事务所」字样。多候选 → uncertain。"""
    candidates: List[str] = []
    for text in _header_texts(profile):
        for m in _COMPANY_RE.finditer(text):
            name = m.group(0).strip(" \t，。；：:（）()【】[]")
            if name and name not in candidates:
                candidates.append(name)
    if not candidates:
        return "", [], [{"field": "company", "reason": "表头/前 N 行没读到公司名"}]
    if len(candidates) == 1:
        return candidates[0], candidates, []
    return "", candidates, [
        {"field": "company", "reason": "读到多个候选公司，请人工确认", "candidates": candidates}
    ]


def _recognize_tax_id(profile: Dict[str, Any]) -> Tuple[str, List[str], List[Dict[str, Any]]]:
    """税号识别：18 位信用代码（全表头+样例），15 位老税号（只在含标签文本里）。"""
    codes: List[str] = []
    texts = _sample_texts(profile)
    for text in texts:
        for m in _CREDIT_CODE_RE.finditer(text):
            code = m.group(0)
            if code not in codes:
                codes.append(code)
    if not codes:
        for text in texts:
            if any(label in text for label in _TAX_LABELS):
                for m in _TAX_ID_15_RE.finditer(text):
                    code = m.group(0)
                    if code not in codes:
                        codes.append(code)
    if not codes:
        return "", [], [{"field": "tax_id", "reason": "表头/前 N 行没读到税号或信用代码"}]
    if len(codes) == 1:
        return codes[0], codes, []
    return "", codes, [
        {"field": "tax_id", "reason": "读到多个候选税号，请人工确认", "candidates": codes}
    ]


def _main_sheet_rows(path: Path) -> Tuple[str, List[Tuple[int, Tuple]]]:
    """读主 sheet（v0.1 只认第一个 sheet）全部行到内存。"""
    _ensure_sibling_src()
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RecognizeError("需要 openpyxl") from exc
    try:
        workbook = openpyxl.load_workbook(filename=str(path), read_only=True, data_only=True)
    except Exception as exc:
        raise RecognizeError("读不了 xlsx：%s" % exc) from exc
    try:
        names = list(workbook.sheetnames)
        if not names:
            raise RecognizeError("工作簿里没有 sheet")
        name = names[0]
        ws = workbook[name]
        rows = [
            (i, tuple(values or ()))
            for i, values in enumerate(ws.iter_rows(values_only=True), start=1)
        ]
        return name, rows
    finally:
        workbook.close()


def _find_date_column(rows: List[Tuple[int, Tuple]]) -> Tuple[Optional[int], Optional[int]]:
    """找日期列：(列下标, 表头行号)。先看表头文字，兜底按「可解析日期最多」采样。"""
    for i, values in rows[:20]:
        for idx, value in enumerate(values):
            text = _cell_text(value)
            if text and _DATE_HEADER_RE.search(text):
                return idx, i
    # 兜底：前 20 行里能解析成日期的列
    _ensure_sibling_src()
    from ledger_standard.core import parse_date
    width = max((len(values) for _i, values in rows[:20]), default=0)
    best_idx, best_count = None, 0
    for idx in range(width):
        count = 0
        for _i, values in rows[:20]:
            if idx < len(values):
                _iso, err = parse_date(values[idx])
                if err is None:
                    count += 1
        if count > best_count:
            best_count, best_idx = count, idx
    return best_idx, (None if best_idx is None else None)


def _find_header_row(rows: List[Tuple[int, Tuple]], pattern: "re.Pattern") -> Optional[int]:
    for i, values in rows[:20]:
        for value in values:
            text = _cell_text(value)
            if text and pattern.search(text):
                return i
    return None


def _scan(path: Path, kind: str) -> Dict[str, Any]:
    """数据扫描：找日期列/表头，算 min/max 期间 + 数据行数。不 parse 金额。"""
    _name, rows = _main_sheet_rows(path)
    _ensure_sibling_src()
    from ledger_standard.core import parse_date

    if kind == "ledger":
        date_col, header_row = _find_date_column(rows)
        min_iso: Optional[str] = None
        max_iso: Optional[str] = None
        count = 0
        for i, values in rows:
            if header_row is not None and i <= header_row:
                continue
            text = " ".join(_cell_text(v) for v in values if _cell_text(v))
            if not text.strip():
                continue
            if any(word in text for word in _SKIP_WORDS):
                continue
            if date_col is None or date_col >= len(values):
                continue
            iso, err = parse_date(values[date_col])
            if err is not None:
                continue
            count += 1
            if min_iso is None or iso < min_iso:
                min_iso = iso
            if max_iso is None or iso > max_iso:
                max_iso = iso
        return {"row_count": count, "min_date": min_iso, "max_date": max_iso}
    # balance：期间来自标题/表头，这里只数数据行
    header_row = _find_header_row(rows, _BALANCE_HEADER_RE)
    count = 0
    for i, values in rows:
        if header_row is not None and i <= header_row:
            continue
        text = " ".join(_cell_text(v) for v in values if _cell_text(v))
        if not text.strip():
            continue
        if "合计" in text or "总计" in text:
            continue
        count += 1
    return {"row_count": count, "min_date": None, "max_date": None}


def _recognize_period_and_rows(
    path: Path, kind: str, profile: Dict[str, Any]
) -> Tuple[str, str, int, List[Dict[str, Any]]]:
    """期间 + 行数。balance 用标题/表头期间；ledger 用日期列 min/max。"""
    if kind == "balance":
        for text in _header_texts(profile):
            p = extract_period(text)
            if p:
                scan = _scan(path, kind)
                return p, p, scan["row_count"], []
        scan = _scan(path, kind)
        return "", "", scan["row_count"], [
            {"field": "period", "reason": "标题/表头没读到期间（如 2026年7月）"}
        ]
    scan = _scan(path, kind)
    if scan["min_date"] is None:
        return "", "", scan["row_count"], [
            {"field": "period", "reason": "没找到日期列或日期都解析不了"}
        ]
    return scan["min_date"][:7], scan["max_date"][:7], scan["row_count"], []


def _check_binding(
    company: Optional[str], tax_id: Optional[str], project: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """项目绑定校验：只有「识别出确定值且与项目明确不匹配」才 mismatch。"""
    if not project:
        return {"result": "no_project", "reason": "未配置项目，跳过绑定校验"}
    p_company = str(project.get("company") or "").strip()
    p_code = str(project.get("company_code") or "").strip()
    reasons = []
    if company and p_company and company != p_company:
        reasons.append("公司不匹配：识别 %s，项目 %s" % (company, p_company))
    if tax_id and p_code and tax_id != p_code:
        reasons.append("税号不匹配：识别 %s，项目 %s" % (tax_id, p_code))
    if reasons:
        return {"result": "mismatch", "reason": "；".join(reasons)}
    return {"result": "ok", "reason": None}


def _replace_preview(store: Any) -> Dict[str, Any]:
    """整包替换预览：当前版本 + 它会被取代的批次集合（复用 store 版本链）。"""
    cur = store.current_version()
    if cur is None:
        return {
            "will_replace_version_id": None,
            "will_replace_version_no": None,
            "superseded_batches": [],
            "note": "尚无基线版本，本次为首次入库",
        }
    return {
        "will_replace_version_id": cur,
        "will_replace_version_no": cur,
        "superseded_batches": store._batches_for_version(cur),
    }


def _ai_suggest(path: Path, kind: str) -> Tuple[str, str, List[Dict[str, str]]]:
    """可选：mapping-suggest AI 提 mapping，拿 company/period。失败返回空，不阻断。"""
    try:
        _ensure_sibling_src()
        from mapping_suggest.suggest import suggest_mapping
        s = suggest_mapping(str(path), kind, use_cache=True)
        company = str(s.mapping.get("company") or "").strip()
        period = str(s.mapping.get("period") or "").strip() if kind == "balance" else ""
        uncertain = [
            {"field": str(u.get("field") or ""), "reason": str(u.get("reason") or "")}
            for u in s.uncertain
        ]
        return company, period, uncertain
    except Exception:
        return "", "", []


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def recognize_upload(
    file_path: Any,
    store: Any,
    *,
    kind: str,
    uploaded_by: str = "local",
    project_id: str = DEFAULT_PROJECT_ID,
    use_ai: bool = False,
    tool_version: str = VERSION,
) -> RecognitionReport:
    """识别一份上传文件，写 batches 一行，返回识别报告。

    状态机：received → duplicate / blocked / previewing（merged 由后续确认动作触发）。
    """
    if kind not in KINDS:
        raise RecognizeError("kind 只能是 %s（拿到 %r）" % (" / ".join(KINDS), kind))
    path = Path(file_path)
    if not path.is_file():
        raise RecognizeError("找不到文件：%s" % path)
    if path.suffix.lower() != ".xlsx":
        raise RecognizeError("目前只支持 .xlsx（拿到 %s）" % path.suffix)

    file_name = path.name
    file_sha256 = _sha256_file(path)
    file_size = path.stat().st_size
    batch_type = "序时账" if kind == "ledger" else "余额表"

    report = RecognitionReport(
        file_name=file_name,
        file_sha256=file_sha256,
        file_size=file_size,
        batch_type=batch_type,
    )

    # 1. 查重（最便宜，先做）
    duplicate_of = store.find_duplicate_by_sha256(file_sha256)

    # 2. 上传即落 received（batch_id 只锚定文件身份 + 时间）
    batch_id = store.create_batch(
        file_name=file_name,
        file_sha256=file_sha256,
        file_size=file_size,
        batch_type=batch_type,
        project_id=project_id,
        uploaded_by=uploaded_by,
        tool="shenji-recognize",
        tool_version=tool_version,
    )
    report.batch_id = batch_id

    if duplicate_of:
        report.merge_status = "duplicate"
        report.duplicate = {"is_duplicate": True, "duplicate_of_batch_id": duplicate_of}
        store.update_batch(
            batch_id,
            merge_status="duplicate",
            note=json.dumps({"duplicate_of": duplicate_of}, ensure_ascii=False),
        )
        return report

    # 3. 识别
    profile = _profile(path)
    file_hints = _file_name_hints(file_name)
    report.file_name_hints = file_hints

    company, company_candidates, company_uncertain = _recognize_company(profile)
    tax_id, _tax_candidates, tax_uncertain = _recognize_tax_id(profile)
    period_start, period_end, row_count, period_uncertain = _recognize_period_and_rows(path, kind, profile)

    uncertain: List[Dict[str, Any]] = []
    uncertain.extend(company_uncertain)
    uncertain.extend(tax_uncertain)
    uncertain.extend(period_uncertain)

    detected: Dict[str, Any] = {
        "company": company,
        "tax_id": tax_id,
        "period_start": period_start,
        "period_end": period_end,
        "row_count": row_count,
    }

    # AI 增强（可选）：确定性没读到、AI 读到才补；失败静默降级
    if use_ai:
        ai_company, ai_period, ai_uncertain = _ai_suggest(path, kind)
        if not company and ai_company:
            detected["company"] = ai_company
            company = ai_company
        if kind == "balance" and not period_start and ai_period:
            detected["period_start"] = detected["period_end"] = ai_period
            period_start = period_end = ai_period
        uncertain.extend(ai_uncertain)

    # 4. 项目绑定校验
    project = store.current_project()
    binding = _check_binding(company or None, tax_id or None, project)

    # 5. 定状态 + 一次写库
    if binding["result"] == "mismatch":
        status = "blocked"
        note_obj: Optional[Dict[str, Any]] = {"reason": binding["reason"], "uncertain": uncertain}
    else:
        status = "previewing"
        note_obj = {"uncertain": uncertain} if uncertain else None
    note = json.dumps(note_obj, ensure_ascii=False) if note_obj else ""

    store.update_batch(
        batch_id,
        detected_company=company or None,
        detected_tax_id=tax_id or None,
        period_start=period_start or None,
        period_end=period_end or None,
        row_count=row_count,
        merge_status=status,
        note=note,
    )

    report.detected = detected
    report.uncertain = uncertain
    report.binding = binding
    report.merge_status = status
    report.merge_status_reason = binding.get("reason") or ""
    if status == "previewing":
        report.replace_preview = _replace_preview(store)

    return report
