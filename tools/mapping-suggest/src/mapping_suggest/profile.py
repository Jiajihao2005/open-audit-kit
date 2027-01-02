"""账表的「表头画像」：给 AI 看的表头 + 前几行 + 每列统计；以及表头指纹（缓存用）。

只看前几百行（read_only + data_only），不看全表；数字只判断「是不是数字」，不做任何计算。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

TOP_ROWS = 12
STATS_ROWS = 200
MAX_SHEETS = 8
MAX_COLS = 80
MAX_CELL = 40

_DATE_LIKE = re.compile(r"^\d{4}[-/.年]\d{1,2}([-/.月]\d{1,2}日?)?$")
_NUMERIC = re.compile(r"^[¥￥$]?\s*\(?-?[\d,]+(\.\d+)?\)?%?$")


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
    text = str(value).strip().replace("\n", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", text)


def _looks_numeric(text: str) -> bool:
    return bool(_NUMERIC.match(str(text).strip()))


def _col_sort_key(letter: str) -> int:
    number = 0
    for char in str(letter).upper():
        number = number * 26 + (ord(char) - 64)
    return number


def _profile_sheet(ws: Any, name: str, get_column_letter) -> Dict[str, Any]:
    rows: List[tuple] = []
    for row_number, values in enumerate(ws.iter_rows(values_only=True), start=1):
        rows.append(tuple(values or ()))
        if row_number >= STATS_ROWS:
            break

    width = 0
    for values in rows:
        for idx, value in enumerate(values, start=1):
            if value is not None and str(value).strip():
                width = max(width, idx)
    width = min(width, MAX_COLS)

    top_rows: List[Dict[str, Any]] = []
    for index in range(min(TOP_ROWS, len(rows))):
        values = rows[index]
        cells: Dict[str, str] = {}
        for col in range(1, width + 1):
            value = values[col - 1] if col - 1 < len(values) else None
            text = _cell_text(value)[:MAX_CELL]
            if text:
                cells[get_column_letter(col)] = text
        if cells:
            top_rows.append({"row": index + 1, "cells": cells})

    columns: List[Dict[str, Any]] = []
    for col in range(1, width + 1):
        non_empty = 0
        numeric = 0
        samples: List[str] = []
        seen = set()
        for values in rows:
            value = values[col - 1] if col - 1 < len(values) else None
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            non_empty += 1
            if isinstance(value, bool):
                pass
            elif isinstance(value, (int, float, Decimal)):
                numeric += 1
            elif _looks_numeric(_cell_text(value)):
                numeric += 1
            text = _cell_text(value)[:MAX_CELL]
            if text and text not in seen and len(samples) < 5:
                seen.add(text)
                samples.append(text)
        if non_empty:
            columns.append({
                "col": get_column_letter(col),
                "non_empty": non_empty,
                "numeric": numeric,
                "samples": samples,
            })

    return {
        "name": name,
        "scanned_rows": len(rows),
        "width": width,
        "top_rows": top_rows,
        "columns": columns,
    }


def profile_workbook(path: Any, only_sheet: Optional[str] = None) -> Dict[str, Any]:
    """读 xlsx 的表头画像：sheet 名、前几行网格、每列统计。读不了抛 ValueError / FileNotFoundError。"""
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise RuntimeError("需要 openpyxl：python3 -m pip install openpyxl") from exc
    from openpyxl.utils import get_column_letter

    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError("找不到输入文件：%s" % path)
    if file_path.suffix.lower() != ".xlsx":
        raise ValueError("目前只支持 .xlsx（拿到的是 %s）" % file_path.suffix)
    try:
        workbook = openpyxl.load_workbook(filename=str(file_path), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("读不了 xlsx 文件 %s：%s（文件可能损坏，或不是真正的 .xlsx）" % (file_path.name, exc)) from exc
    try:
        names = list(workbook.sheetnames)
        if only_sheet is not None:
            if only_sheet not in names:
                raise ValueError("找不到 sheet %r；工作簿里的 sheet 有：%s" % (only_sheet, "、".join(names)))
            selected = [only_sheet]
        else:
            selected = names[:MAX_SHEETS]
        sheets = [_profile_sheet(workbook[name], name, get_column_letter) for name in selected]
        return {"file": file_path.name, "all_sheet_names": names, "sheets": sheets}
    finally:
        workbook.close()


def header_fingerprint(profile: Dict[str, Any], kind: str) -> str:
    """表头指纹：kind + 每个 sheet 名 + 前几行里「最像表头」的一行（文字单元格）。

    数据行里的数字 / 日期不参与；同格式（表头文字相同）的账表会得到同一指纹，缓存才能复用。
    """
    parts = []
    for sheet in profile.get("sheets", []):
        header_cells: List[List[str]] = []
        best_count = 0
        for row in sheet.get("top_rows", [])[:8]:
            cells = []
            for col, text in (row.get("cells") or {}).items():
                value = str(text).strip()
                if not value:
                    continue
                if _looks_numeric(value) or _DATE_LIKE.match(value):
                    continue
                if len(value) > 30:  # 长文本更像数据 / 备注，不像表头
                    continue
                cells.append([col, value])
            if len(cells) > best_count:
                best_count = len(cells)
                header_cells = cells
        header_cells.sort(key=lambda item: _col_sort_key(item[0]))
        parts.append({"sheet": sheet.get("name", ""), "header": header_cells})
    raw = json.dumps({"kind": kind, "sheets": parts}, ensure_ascii=False, separators=(",", ":"))
    return "fp_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
