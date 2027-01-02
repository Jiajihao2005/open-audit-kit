"""读 xlsx：只做一件事——把一张 sheet 变成 (行号, 值) 序列。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, Sequence, Tuple

from .core import MappingError


def read_sheet_rows(xlsx_path: str, sheet_name: str) -> Iterator[Tuple[int, Sequence[Any]]]:
    """按行号（Excel 的 1 基行号）产出该 sheet 的每一行值。

    read_only + data_only：不建全表对象，读公式结果而不是公式本身。
    """
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise MappingError("需要 openpyxl：python3 -m pip install openpyxl") from exc

    path = Path(xlsx_path)
    if not path.exists():
        raise FileNotFoundError("找不到输入文件：%s" % xlsx_path)
    if path.suffix.lower() != ".xlsx":
        raise MappingError("目前只支持 .xlsx（拿到的是 %s）" % path.suffix)

    try:
        workbook = openpyxl.load_workbook(filename=str(path), read_only=True, data_only=True)
    except Exception as exc:  # 坏文件 / 加密 / 不是真正的 xlsx
        raise MappingError("读不了 xlsx 文件 %s：%s（文件可能损坏，或不是真正的 .xlsx）" % (path.name, exc)) from exc
    try:
        if sheet_name not in workbook.sheetnames:
            raise MappingError(
                "找不到 sheet %r；工作簿里的 sheet 有：%s"
                % (sheet_name, "、".join(workbook.sheetnames))
            )
        sheet = workbook[sheet_name]
        try:
            for row_number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                yield row_number, values
        except Exception as exc:  # 读到一半发现文件内部坏了
            raise MappingError("读取 %s 的 sheet %r 时出错：%s" % (path.name, sheet_name, exc)) from exc
    finally:
        workbook.close()
