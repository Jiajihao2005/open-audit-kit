"""默认审计底稿工作簿：全部由代码生成，AI 暂时不参与。"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Iterable, List, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from .data import WorkbookData, leaves, to_decimal

SECTION_SPECS = [
    {"key": "cover", "index": "00", "sheet": "00_封面", "title": "封面",
     "desc": "被审计单位、会计期间、编制 / 复核签署"},
    {"key": "toc", "index": "01", "sheet": "01_目录", "title": "目录与索引",
     "desc": "本工作簿的全部底稿及启用状态"},
    {"key": "trial", "index": "02", "sheet": "02_试算平衡表", "title": "试算平衡表",
     "desc": "末级科目：期初 / 本期 / 期末，借贷平衡"},
    {"key": "adjust", "index": "03", "sheet": "03_审计调整", "title": "审计调整分录汇总",
     "desc": "审计调整分录模板（待填）"},
    {"key": "misstatement", "index": "04", "sheet": "04_未更正错报", "title": "未更正错报汇总",
     "desc": "未更正错报模板（待填）"},
    {"key": "audit", "index": "05", "sheet": "05_科目审定表", "title": "科目审定表",
     "desc": "末级科目：期初 → 期末未审 → 审计调整 → 期末审定"},
    {"key": "detail", "index": "06", "sheet": "06_二级明细表", "title": "二级科目明细表",
     "desc": "序时账全量分录，按科目展开"},
    {"key": "recon", "index": "07", "sheet": "07_账表勾稽", "title": "账表勾稽",
     "desc": "科目余额表 vs 序时账汇总"},
    {"key": "sample", "index": "08", "sheet": "08_抽凭检查表", "title": "抽凭检查表",
     "desc": "抽凭检查模板（待填）"},
    {"key": "issues", "index": "09", "sheet": "09_问题清单", "title": "问题清单",
     "desc": "ledger-standard 与 balance-standard 的问题汇总"},
    {"key": "review", "index": "10", "sheet": "10_复核记录", "title": "复核记录",
     "desc": "编制 / 复核签署与自动检查结果"},
    {"key": "notes", "index": "11", "sheet": "11_使用说明", "title": "使用说明",
     "desc": "边界、来源与重新生成的方法"},
]


def default_sections() -> List[str]:
    return [spec["key"] for spec in SECTION_SPECS]


SECTION_KEYS = [spec["key"] for spec in SECTION_SPECS]


def spec_for(key: str) -> dict:
    for spec in SECTION_SPECS:
        if spec["key"] == key:
            return spec
    raise KeyError(key)


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------

THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(color="FFFFFF", bold=True)
TITLE_FONT = Font(size=16, bold=True)
SUB_FONT = Font(size=10, color="666666")
TOTAL_FILL = PatternFill("solid", fgColor="E7EEF7")
HIGH_FILL = PatternFill("solid", fgColor="FCE4D6")
MED_FILL = PatternFill("solid", fgColor="FFF2CC")
LOW_FILL = PatternFill("solid", fgColor="E2EFDA")
INFO_FILL = PatternFill("solid", fgColor="EDEDED")
SEVERITY_LABEL = {"high": "高", "medium": "中", "low": "低", "info": "提示"}
SEVERITY_FILL = {"high": HIGH_FILL, "medium": MED_FILL, "low": LOW_FILL, "info": INFO_FILL}
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _title(ws, text: str, data: WorkbookData, span: int = 10) -> None:
    ws.cell(row=1, column=1, value=text).font = TITLE_FONT
    ws.cell(row=2, column=1,
            value="被审计单位：%s    会计期间：%s" % (data.company, "、".join(data.periods))).font = SUB_FONT
    ws.cell(row=3, column=1, value="金额单位：人民币元").font = SUB_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=span)


def _header(ws, row: int, headers: Sequence[str], widths: Sequence[int] | None = None) -> None:
    for column, value in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=column, value=value)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    ws.row_dimensions[row].height = 30
    if widths:
        for column, width in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=row, column=column).column_letter].width = width


def _border_row(ws, row: int, columns: int) -> None:
    for column in range(1, columns + 1):
        ws.cell(row=row, column=column).border = BORDER


def _money(cell) -> None:
    cell.number_format = "#,##0.00"


def _counts(data: WorkbookData) -> Counter:
    return Counter(issue.get("rule", "") for issue in data.issues)


# ---------------------------------------------------------------------------
# 各个 sheet
# ---------------------------------------------------------------------------


def _build_cover(ws, data: WorkbookData, enabled: set) -> None:
    ws.sheet_view.showGridLines = False
    ws["A1"] = "审计工作底稿"
    ws["A1"].font = Font(size=28, bold=True)
    ws.merge_cells("A1:F1")
    fields = [
        ("被审计单位", data.company),
        ("会计期间", "、".join(data.periods)),
        ("编制人", ""),
        ("编制日期", ""),
        ("复核人", ""),
        ("复核日期", ""),
    ]
    row = 4
    for label, value in fields:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        ws.cell(row=row, column=2, value=value)
        if not value:
            ws.cell(row=row, column=2).border = Border(bottom=THIN)
        row += 1
    ws.cell(row=12, column=1, value="编制依据：中国注册会计师审计准则第 1131 号——审计工作底稿")
    ws.cell(row=13, column=1, value="模板：Open Audit Kit / worksheet-builder v0.1（默认底稿）")
    ws.cell(row=14, column=1,
            value="声明：本工作簿的数字来自被审计单位提供的序时账、科目余额表，未经审计；须经注册会计师复核并签署。")
    ws.cell(row=14, column=1).font = SUB_FONT


def _build_toc(ws, data: WorkbookData, enabled: set) -> None:
    ws["A1"] = "目录与索引"
    ws["A1"].font = TITLE_FONT
    ws.cell(row=2, column=1,
            value="本工作簿启用 %d / %d 个部分（用 --include / --exclude 选择；也可以在 Excel 里隐藏工作表）"
            % (len(enabled), len(SECTION_SPECS))).font = SUB_FONT
    headers = ["索引号", "工作表", "内容", "状态"]
    _header(ws, 4, headers, [8, 24, 46, 12])
    row = 5
    for spec in SECTION_SPECS:
        ws.cell(row=row, column=1, value=spec["index"])
        ws.cell(row=row, column=2, value=spec["sheet"])
        ws.cell(row=row, column=3, value=spec["desc"])
        ws.cell(row=row, column=4, value="已生成" if spec["key"] in enabled else "未启用")
        _border_row(ws, row, 4)
        row += 1
    ws.freeze_panes = "A5"


def _build_trial(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "试算平衡表（末级科目）", data, 11)
    headers = ["序号", "科目编码", "科目名称", "级次", "期初借方", "期初贷方",
               "本期借方", "本期贷方", "期末借方", "期末贷方", "余额校验"]
    _header(ws, 5, headers, [6, 16, 26, 6, 14, 14, 14, 14, 14, 14, 14])
    leaf_rows = leaves(data)
    row = 6
    for number, item in enumerate(leaf_rows, start=1):
        ws.cell(row=row, column=1, value=number)
        ws.cell(row=row, column=2, value=item.get("account_code", ""))
        ws.cell(row=row, column=3, value=item.get("account_name", ""))
        ws.cell(row=row, column=4, value=int(item.get("level") or 0))
        for column, field in ((5, "opening_debit"), (6, "opening_credit"), (7, "debit"),
                              (8, "credit"), (9, "ending_debit"), (10, "ending_credit")):
            cell = ws.cell(row=row, column=column, value=to_decimal(item.get(field)))
            _money(cell)
        ws.cell(row=row, column=11,
                value="=ROUND(I%d-J%d-(E%d-F%d+G%d-H%d),2)" % (row, row, row, row, row, row))
        _money(ws.cell(row=row, column=11))
        _border_row(ws, row, 11)
        row += 1
    last = row - 1
    total_row = row
    ws.cell(row=total_row, column=3, value="合计（末级科目）").font = Font(bold=True)
    for column in (5, 6, 7, 8, 9, 10):
        letter = ws.cell(row=total_row, column=column).column_letter
        cell = ws.cell(row=total_row, column=column, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    ws.cell(row=total_row, column=11,
            value="=ROUND(I%d-J%d-(E%d-F%d+G%d-H%d),2)" % (total_row, total_row, total_row, total_row, total_row, total_row))
    _money(ws.cell(row=total_row, column=11))
    for column in range(1, 12):
        ws.cell(row=total_row, column=column).fill = TOTAL_FILL
        ws.cell(row=total_row, column=column).border = BORDER

    check_row = total_row + 2
    ws.cell(row=check_row, column=3, value="试算平衡检查").font = Font(bold=True)
    checks = [
        ("期初：借 − 贷", "=ROUND(E%d-F%d,2)" % (total_row, total_row)),
        ("本期：借 − 贷", "=ROUND(G%d-H%d,2)" % (total_row, total_row)),
        ("期末：借 − 贷", "=ROUND(I%d-J%d,2)" % (total_row, total_row)),
    ]
    for i, (label, formula) in enumerate(checks, start=1):
        ws.cell(row=check_row + i, column=3, value=label)
        ws.cell(row=check_row + i, column=5, value=formula)
        _money(ws.cell(row=check_row + i, column=5))

    # 把不平的差异格标红（生成时就标，不依赖 Excel 颜色）
    totals = {name: sum((to_decimal(item.get(name)) for item in leaf_rows), Decimal("0")) for name in
              ("opening_debit", "opening_credit", "debit", "credit", "ending_debit", "ending_credit")}
    for i, (left, right) in enumerate((("opening_debit", "opening_credit"), ("debit", "credit"),
                                       ("ending_debit", "ending_credit")), start=1):
        if totals[left] != totals[right]:
            ws.cell(row=check_row + i, column=5).fill = HIGH_FILL
    ws.freeze_panes = "A6"
    if leaf_rows:
        ws.auto_filter.ref = "A5:K%d" % last
    ws.cell(row=check_row + 5, column=1,
            value="说明：本表按末级科目汇总；余额校验列应为 0。正数=借方，负数=贷方。").font = SUB_FONT


def _col(ws, row: int, column: int, value: Any):
    cell = ws.cell(row=row, column=column, value=value)
    return cell


def _build_audit(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "科目审定表（末级科目）", data, 13)
    headers = ["序号", "科目编码", "科目名称", "级次", "期初余额\n(借−贷)", "本期借方", "本期贷方",
               "期末未审数\n(借−贷)", "调整借方", "调整贷方", "期末审定数", "审计说明", "审计结论"]
    _header(ws, 5, headers, [6, 16, 24, 6, 15, 14, 14, 15, 12, 12, 15, 36, 16])
    leaf_rows = leaves(data)
    row = 6
    for number, item in enumerate(leaf_rows, start=1):
        ws.cell(row=row, column=1, value=number)
        ws.cell(row=row, column=2, value=item.get("account_code", ""))
        ws.cell(row=row, column=3, value=item.get("account_name", ""))
        ws.cell(row=row, column=4, value=int(item.get("level") or 0))
        opening = to_decimal(item.get("opening_debit")) - to_decimal(item.get("opening_credit"))
        ending = to_decimal(item.get("ending_debit")) - to_decimal(item.get("ending_credit"))
        for column, value in ((5, opening), (6, to_decimal(item.get("debit"))),
                              (7, to_decimal(item.get("credit"))), (8, ending),
                              (9, Decimal("0")), (10, Decimal("0"))):
            cell = ws.cell(row=row, column=column, value=value)
            _money(cell)
        ws.cell(row=row, column=11, value="=ROUND(H%d+I%d-J%d,2)" % (row, row, row))
        _money(ws.cell(row=row, column=11))
        ws.cell(row=row, column=12, value="")
        ws.cell(row=row, column=13, value="")
        ws.cell(row=row, column=13).alignment = CENTER
        _border_row(ws, row, 13)
        row += 1
    last = row - 1
    if leaf_rows:
        dv = DataValidation(type="list", formula1='"无异常,需调整,存疑,无法执行程序"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add("M6:M%d" % last)
    total_row = row
    ws.cell(row=total_row, column=3, value="合计").font = Font(bold=True)
    for column in (5, 6, 7, 8):
        letter = ws.cell(row=total_row, column=column).column_letter
        cell = ws.cell(row=total_row, column=column, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    for column in range(1, 14):
        ws.cell(row=total_row, column=column).fill = TOTAL_FILL
        ws.cell(row=total_row, column=column).border = BORDER
    ws.freeze_panes = "A6"
    if leaf_rows:
        ws.auto_filter.ref = "A5:M%d" % last
    ws.cell(row=total_row + 2, column=1,
            value="余额方向：期初 / 期末为「借−贷」净额——正数=借方余额，负数=贷方余额。"
                  "「期末审定数 = 期末未审数 + 调整借方 − 调整贷方」。"
                  "审计说明与审计结论由审计人员填写。").font = SUB_FONT


def _build_detail(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "二级科目明细表", data, 16)
    aux_keys: List[str] = []
    for entry in data.entries:
        for key in (entry.get("aux") or {}):
            if key not in aux_keys:
                aux_keys.append(key)
    headers = ["序号", "分录ID", "科目编码", "科目名称", "期间", "日期", "凭证号", "行",
               "摘要", "借方", "贷方"] + aux_keys + ["源行"]
    _header(ws, 5, headers, [6, 12, 16, 24, 10, 12, 12, 5, 30, 14, 14] + [14] * len(aux_keys) + [8])
    rows_set = sorted(
        data.entries,
        key=lambda item: (item.get("period", ""), item.get("account_code", ""),
                          item.get("date", ""), item.get("voucher", ""), item.get("line", 0)),
    )
    row = 6
    for number, entry in enumerate(rows_set, start=1):
        ws.cell(row=row, column=1, value=number)
        ws.cell(row=row, column=2, value=entry.get("entry_id", ""))
        ws.cell(row=row, column=3, value=entry.get("account_code", ""))
        ws.cell(row=row, column=4, value=entry.get("account_name", ""))
        ws.cell(row=row, column=5, value=entry.get("period", ""))
        ws.cell(row=row, column=6, value=entry.get("date", ""))
        ws.cell(row=row, column=7, value=entry.get("voucher", ""))
        ws.cell(row=row, column=8, value=int(entry.get("line") or 0))
        ws.cell(row=row, column=9, value=entry.get("summary", ""))
        cell = ws.cell(row=row, column=10, value=to_decimal(entry.get("debit")))
        _money(cell)
        cell = ws.cell(row=row, column=11, value=to_decimal(entry.get("credit")))
        _money(cell)
        for offset, key in enumerate(aux_keys, start=12):
            ws.cell(row=row, column=offset, value=(entry.get("aux") or {}).get(key, ""))
        ws.cell(row=row, column=12 + len(aux_keys), value=int(entry.get("src_row") or 0))
        _border_row(ws, row, 12 + len(aux_keys))
        row += 1
    last = row - 1
    WS_TOTAL = row
    ws.cell(row=WS_TOTAL, column=9, value="合计").font = Font(bold=True)
    for column in (10, 11):
        letter = ws.cell(row=WS_TOTAL, column=column).column_letter
        cell = ws.cell(row=WS_TOTAL, column=column, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    for column in range(1, 13 + len(aux_keys)):
        ws.cell(row=WS_TOTAL, column=column).fill = TOTAL_FILL
        ws.cell(row=WS_TOTAL, column=column).border = BORDER
    ws.freeze_panes = "A6"
    if rows_set:
        ws.auto_filter.ref = "A5:%s%d" % (ws.cell(row=5, column=12 + len(aux_keys)).column_letter, last)


def _build_recon(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "账表勾稽：科目余额表 vs 序时账汇总", data, 10)
    if not data.reconcile:
        ws.cell(row=5, column=1,
                value="未提供对账数据：运行 balance-standard 时加 --ledger-out，就会自动和序时账汇总勾稽。")
        return
    headers = ["序号", "科目编码", "科目名称", "余额表借方", "余额表贷方",
               "序时账借方", "序时账贷方", "借方差", "贷方差", "状态"]
    _header(ws, 5, headers, [6, 16, 24, 14, 14, 14, 14, 14, 14, 22])
    priority = {"不一致": 0, "序时账有，余额表无": 1, "余额表有，序时账无": 2, "一致": 3, "无发生额": 4}
    rows_set = sorted(data.reconcile, key=lambda x: (priority.get(x.get("status", ""), 9), x.get("account_code", "")))
    row = 6
    for number, item in enumerate(rows_set, start=1):
        ws.cell(row=row, column=1, value=number)
        ws.cell(row=row, column=2, value=item.get("account_code", ""))
        ws.cell(row=row, column=3, value=item.get("account_name", ""))
        for column, field in ((4, "balance_debit"), (5, "balance_credit"), (6, "ledger_debit"),
                              (7, "ledger_credit"), (8, "diff_debit"), (9, "diff_credit")):
            cell = ws.cell(row=row, column=column, value=to_decimal(item.get(field)))
            _money(cell)
        status = item.get("status", "")
        cell = ws.cell(row=row, column=10, value=status)
        if status == "不一致":
            cell.fill = HIGH_FILL
        elif status in ("序时账有，余额表无", "余额表有，序时账无"):
            cell.fill = MED_FILL
        _border_row(ws, row, 10)
        row += 1
    ws.freeze_panes = "A6"
    ws.auto_filter.ref = "A5:J%d" % (row - 1)
    ws.cell(row=row + 1, column=1, value="状态含义：一致 = 本期借、贷发生额相符；"
            "不一致 = 余额表与序时账汇总有差额；两种「有无」 = 一边找不到该科目。")


def _build_issues(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "问题清单（哪里有什么问题）", data, 13)
    counts = Counter(issue.get("severity", "") for issue in data.issues)
    ws.cell(row=4, column=1,
            value="共 %d 条：高 %d · 中 %d · 低 %d · 提示 %d"
            % (len(data.issues), counts.get("high", 0), counts.get("medium", 0),
               counts.get("low", 0), counts.get("info", 0))).font = Font(bold=True)
    headers = ["序号", "来源", "级别", "规则", "类别", "期间", "凭证", "标题", "详情",
               "文件", "表", "行号", "证据"]
    _header(ws, 5, headers, [6, 16, 6, 9, 14, 10, 12, 30, 50, 20, 12, 10, 50])
    rows_set = sorted(data.issues, key=lambda x: (SEVERITY_RANK.get(x.get("severity", ""), 9),
                                                    x.get("rule", ""), x.get("id", "")))
    row = 6
    for number, issue in enumerate(rows_set, start=1):
        location = issue.get("location") or {}
        values = [
            number,
            issue.get("source", ""),
            SEVERITY_LABEL.get(issue.get("severity", ""), issue.get("severity", "")),
            issue.get("rule", ""),
            issue.get("category", ""),
            issue.get("period", ""),
            issue.get("voucher", ""),
            issue.get("title", ""),
            issue.get("detail", ""),
            location.get("file", ""),
            location.get("sheet", ""),
            ";".join(str(x) for x in location.get("rows", [])),
            issue.get("evidence", ""),
        ]
        for column, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=column, value=value)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        fill = SEVERITY_FILL.get(issue.get("severity", ""))
        if fill:
            ws.cell(row=row, column=3).fill = fill
        _border_row(ws, row, 13)
        row += 1
    ws.freeze_panes = "A6"
    if rows_set:
        ws.auto_filter.ref = "A5:M%d" % (row - 1)


def _build_adjust(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "审计调整分录汇总（空白模板）", data, 11)
    ws.cell(row=4, column=1,
            value="待填：由审计人员录入审计调整分录，不由程序自动生成。").font = SUB_FONT
    headers = ["序号", "日期", "凭证字号", "调整事项", "科目编码", "科目名称",
               "借方金额", "贷方金额", "涉及报表项目", "索引号", "备注"]
    _header(ws, 5, headers, [6, 12, 12, 36, 14, 24, 14, 14, 18, 10, 20])
    for row in range(6, 26):
        for column in (7, 8):
            _money(ws.cell(row=row, column=column))
        _border_row(ws, row, 11)
    ws.cell(row=27, column=4, value="合计")
    ws.cell(row=27, column=7, value="=SUM(G6:G25)")
    ws.cell(row=27, column=8, value="=SUM(H6:H25)")
    for column in (7, 8):
        _money(ws.cell(row=27, column=column))
    ws.freeze_panes = "A6"


def _build_misstatement(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "未更正错报汇总（空白模板）", data, 12)
    ws.cell(row=4, column=1, value="待填：由审计人员汇总未更正的错报及影响。").font = SUB_FONT
    headers = ["序号", "事项", "错报说明", "资产影响", "负债影响", "权益影响",
               "收入影响", "费用影响", "利润影响", "是否已更正", "索引号", "备注"]
    _header(ws, 5, headers, [6, 22, 36, 12, 12, 12, 12, 12, 12, 12, 10, 20])
    for row in range(6, 22):
        for column in range(4, 10):
            _money(ws.cell(row=row, column=column))
        _border_row(ws, row, 12)
    ws.freeze_panes = "A6"


def _build_sample(ws, data: WorkbookData, enabled: set) -> None:
    _title(ws, "抽凭检查表（空白模板）", data, 14)
    ws.cell(row=4, column=1,
            value="待填：样本、抽样理由与检查结果。抽样与检查由审计人员执行并复核。").font = SUB_FONT
    headers = ["序号", "凭证号", "记账日期", "科目编码", "科目名称", "摘要", "金额",
               "抽样方法", "抽样理由", "检查程序", "检查结果", "索引号", "检查人", "检查日期"]
    _header(ws, 5, headers,
            [6, 12, 12, 14, 24, 30, 14, 12, 20, 28, 12, 10, 10, 12])
    for row in range(6, 36):
        _money(ws.cell(row=row, column=7))
        _border_row(ws, row, 14)
    ws.freeze_panes = "A6"


def _build_review(ws, data: WorkbookData, enabled: set) -> None:
    ws["A1"] = "复核记录"
    ws["A1"].font = TITLE_FONT
    ws.cell(row=2, column=1, value="被审计单位：%s    会计期间：%s"
            % (data.company, "、".join(data.periods))).font = SUB_FONT

    rows = [
        ("编制人", "", "编制日期", ""),
        ("复核人", "", "复核日期", ""),
    ]
    for i, (a, b, c, d) in enumerate(rows, start=4):
        ws.cell(row=i, column=1, value=a).font = Font(bold=True)
        ws.cell(row=i, column=2, value=b).border = Border(bottom=THIN)
        ws.cell(row=i, column=4, value=c).font = Font(bold=True)
        ws.cell(row=i, column=5, value=d).border = Border(bottom=THIN)

    ws.cell(row=7, column=1, value="自动检查结果（程序生成，仅供复核参考）").font = Font(bold=True)
    headers = ["复核事项", "自动检查结果", "复核结论", "复核人", "日期"]
    _header(ws, 8, headers, [34, 30, 20, 12, 12])

    rule_counts = _counts(data)
    recon = Counter(item.get("status", "") for item in data.reconcile)
    checks = [
        ("试算平衡（末级科目）", "通过" if not rule_counts.get("BA-006") else "有差异（BA-006）"),
        ("序时账按凭证借贷平衡", "通过" if not rule_counts.get("DQ-005") else "%d 张不平（DQ-005）" % rule_counts["DQ-005"]),
        ("凭证号连续", "通过" if not rule_counts.get("DQ-010") else "%d 个断号（DQ-010）" % rule_counts["DQ-010"]),
        ("科目余额表 vs 序时账本期发生额",
         "未做（无勾稽数据）" if not data.reconcile else
         "一致 %d / 不一致 %d / 一边无 %d / 无发生额 %d" % (
             recon.get("一致", 0), recon.get("不一致", 0),
             recon.get("序时账有，余额表无", 0) + recon.get("余额表有，序时账无", 0),
             recon.get("无发生额", 0))),
        ("问题清单", "高 %d · 中 %d · 低 %d · 提示 %d" % (
            sum(1 for i in data.issues if i.get("severity") == "high"),
            sum(1 for i in data.issues if i.get("severity") == "medium"),
            sum(1 for i in data.issues if i.get("severity") == "low"),
            sum(1 for i in data.issues if i.get("severity") == "info"))),
        ("审计调整分录", "待审计人员填写（03_审计调整）"),
        ("未更正错报", "待审计人员填写（04_未更正错报）"),
        ("抽凭检查", "待审计人员执行（08_抽凭检查表）"),
    ]
    row = 9
    for name, result in checks:
        ws.cell(row=row, column=1, value=name)
        ws.cell(row=row, column=2, value=result)
        _border_row(ws, row, 5)
        row += 1
    ws.cell(row=row + 1, column=1,
            value="复核结论与签字由注册会计师填写；自动检查结果不是审计结论。").font = SUB_FONT


def _build_notes(ws, data: WorkbookData, enabled: set) -> None:
    ws.column_dimensions["A"].width = 110
    ws["A1"] = "使用说明"
    ws["A1"].font = TITLE_FONT
    lines = [
        "",
        "本工作簿由 Open Audit Kit / worksheet-builder v0.1 自动生成。",
        "",
        "输入：",
        "  · ledger-standard 的输出（standard_entries / subject_summary / issues）",
        "  · balance-standard 的输出（balances / issues / reconcile）",
        "",
        "本工作簿启用的部分：%s" % "、".join(enabled),
        "未启用的部分：%s" % ("、".join(key for key in SECTION_KEYS if key not in enabled) or "（无）"),
        "",
        "数字怎么来的：",
        "  · 试算平衡表、科目审定表  <— 科目余额表（期初、本期借/贷、期末）",
        "  · 二级明细表             <— 序时账标准分录",
        "  · 账表勾稽               <— balance-standard --ledger-out 的对账结果",
        "  · 问题清单               <— ledger-standard / balance-standard 的 issues.json",
        "",
        "边界：",
        "  · 数字来自被审计单位提供的序时账和科目余额表，未经审计。",
        "  · 借贷平衡、试算平衡、断号只能证明内部一致，不能证明总体完整。",
        "  · 审计说明、审计结论、审计调整、抽凭检查等留白，由审计人员填写。",
        "  · 本工具不替代审计判断。",
        "",
        "重新生成 / 只选部分：",
        "  worksheet-builder --ledger-out ledger-out --balance-out balance-out --out 底稿.xlsx \\",
        "      --include cover,toc,trial,audit,detail,issues,review,notes",
        "  也可以在 Excel 里直接隐藏工作表。",
    ]
    for offset, line in enumerate(lines, start=2):
        ws.cell(row=offset, column=1, value=line)


_BUILDERS = {
    "cover": _build_cover,
    "toc": _build_toc,
    "trial": _build_trial,
    "adjust": _build_adjust,
    "misstatement": _build_misstatement,
    "audit": _build_audit,
    "detail": _build_detail,
    "recon": _build_recon,
    "sample": _build_sample,
    "issues": _build_issues,
    "review": _build_review,
    "notes": _build_notes,
}


def build_workbook(data: WorkbookData, enabled: Sequence[str] | None = None) -> Workbook:
    """只生成 enabled 里的 section。默认全部（事无巨细）。"""
    selected = list(enabled) if enabled is not None else default_sections()
    unknown = [key for key in selected if key not in _BUILDERS]
    if unknown:
        raise KeyError("未知 section：%s（可选：%s）" % (", ".join(unknown), ", ".join(SECTION_KEYS)))
    enabled_set = set(selected)

    workbook = Workbook()
    workbook.remove(workbook.active)
    for spec in SECTION_SPECS:
        if spec["key"] not in enabled_set:
            continue
        ws = workbook.create_sheet(spec["sheet"])
        _BUILDERS[spec["key"]](ws, data, enabled_set)
    workbook.properties.title = "审计工作底稿 - %s" % data.company
    workbook.properties.creator = "Open Audit Kit / worksheet-builder"
    return workbook


def section_manifest(enabled: Sequence[str]) -> list:
    enabled_set = set(enabled)
    return [
        {"key": spec["key"], "index": spec["index"], "sheet": spec["sheet"],
         "title": spec["title"], "enabled": spec["key"] in enabled_set}
        for spec in SECTION_SPECS
    ]
