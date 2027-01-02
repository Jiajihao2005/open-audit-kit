"""默认审计底稿工作簿：全部由代码生成，AI 暂时不参与。"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Iterable, List, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from .data import (
    CATEGORY_NAMES,
    WorkbookData,
    account_category,
    is_income,
    leaves,
    leaves_of,
    monthly_net,
    prior_lookup,
    to_decimal,
    top_accounts,
)

# 全局（固定一张 sheet）的部分，按生成顺序
GLOBAL_SECTION_SPECS = [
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
    {"key": "recon", "index": "05", "sheet": "05_账表勾稽", "title": "账表勾稽",
     "desc": "科目余额表 vs 序时账汇总"},
    {"key": "sample", "index": "06", "sheet": "06_抽凭检查表", "title": "抽凭检查表",
     "desc": "抽凭检查模板（待填）"},
    {"key": "issues", "index": "07", "sheet": "07_问题清单", "title": "问题清单",
     "desc": "ledger-standard 与 balance-standard 的问题汇总"},
    {"key": "review", "index": "08", "sheet": "08_复核记录", "title": "复核记录",
     "desc": "编制 / 复核签署与自动检查结果"},
    {"key": "notes", "index": "09", "sheet": "09_使用说明", "title": "使用说明",
     "desc": "边界、来源与重新生成的方法"},
]

# 按科目（报表项目）展开的部分：每个一级科目生成一张
ACCOUNT_SECTION_SPECS = [
    {"key": "program", "title": "程序表", "desc": "实质性程序：审计目标与审计过程"},
    {"key": "audit", "title": "审定表", "desc": "上期/本期、未审/账项调整/重分类/审定、变动分析"},
    {"key": "detail", "title": "明细表", "desc": "明细科目：发生额/余额，含调整列"},
]

SECTION_SPECS = GLOBAL_SECTION_SPECS + ACCOUNT_SECTION_SPECS


def default_sections() -> List[str]:
    return [spec["key"] for spec in SECTION_SPECS]


SECTION_KEYS = [spec["key"] for spec in SECTION_SPECS]


def spec_for(key: str) -> dict:
    for spec in SECTION_SPECS:
        if spec["key"] == key:
            return spec
    raise KeyError(key)


def _safe_sheet_name(name: Any) -> str:
    text = str(name or "").strip()
    for char in "[]:*?/\\":
        text = text.replace(char, "_")
    return text[:24] or "科目"


def account_sheet_name(category: str, seq: int, top: dict, key: str) -> str:
    suffix = {"program": "程序表", "audit": "审定表", "detail": "明细表"}[key]
    name = _safe_sheet_name(top.get("account_name") or top.get("account_code"))
    return "%s%02d_%s_%s" % (category, seq, name, suffix)


def account_sheets(data: WorkbookData, enabled_keys: set) -> List[dict]:
    """按科目展开的 sheet 清单（按生成顺序：每个一级科目 程序表→审定表→明细表）。"""
    result: List[dict] = []
    seq_by_category: dict = {}
    for top in top_accounts(data):
        category = account_category(top.get("account_code", ""))
        seq_by_category[category] = seq_by_category.get(category, 0) + 1
        seq = seq_by_category[category]
        for spec in ACCOUNT_SECTION_SPECS:
            if spec["key"] not in enabled_keys:
                continue
            result.append({
                "key": spec["key"],
                "sheet": account_sheet_name(category, seq, top, spec["key"]),
                "top": top,
                "category": category,
                "index": "%s%02d" % (category, seq),
            })
    return result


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
            value="本工作簿启用 %d 个部分（用 --include / --exclude 选择；也可以在 Excel 里隐藏工作表）"
            % len(enabled)).font = SUB_FONT
    headers = ["索引号", "工作表", "内容", "状态"]
    _header(ws, 4, headers, [10, 34, 46, 12])
    row = 5
    for spec in GLOBAL_SECTION_SPECS:
        ws.cell(row=row, column=1, value=spec["index"])
        ws.cell(row=row, column=2, value=spec["sheet"])
        ws.cell(row=row, column=3, value=spec["desc"])
        ws.cell(row=row, column=4, value="已生成" if spec["key"] in enabled else "未启用")
        _border_row(ws, row, 4)
        row += 1
    # 按科目展开的 sheet
    for item in account_sheets(data, enabled):
        ws.cell(row=row, column=1, value=item["index"])
        ws.cell(row=row, column=2, value=item["sheet"])
        ws.cell(row=row, column=3, value="%s %s" % (item["top"].get("account_name") or "", spec_for(item["key"])["desc"]))
        ws.cell(row=row, column=4, value="已生成")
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


def _leaf_amounts(leaf: dict, data: WorkbookData, prior: dict):
    """返回 (上期数, 本期未审数)。损益类用发生额，其余用余额。上期没数据返回 None。"""
    code = str(leaf.get("account_code", ""))
    if is_income(code):
        current = to_decimal(leaf.get("debit")) - to_decimal(leaf.get("credit"))
        prior_row = prior.get(code)
        prior_net = (to_decimal(prior_row.get("debit")) - to_decimal(prior_row.get("credit"))) if prior_row else None
        return prior_net, current
    opening = to_decimal(leaf.get("opening_debit")) - to_decimal(leaf.get("opening_credit"))
    ending = to_decimal(leaf.get("ending_debit")) - to_decimal(leaf.get("ending_credit"))
    return opening, ending


def _build_program(ws, data: WorkbookData, enabled: set, ctx: dict) -> None:
    """实质性程序表（按科目）。"""
    top = ctx["top"]
    name = top.get("account_name") or top.get("account_code")
    ws.sheet_view.showGridLines = False
    ws["A1"] = "%s 实质性程序表" % name
    ws["A1"].font = TITLE_FONT
    ws.cell(row=2, column=1,
            value="被审计单位：%s    会计期间：%s    索引号：%s    报表项目：%s"
            % (data.company, "、".join(data.periods), ctx["index"], CATEGORY_NAMES.get(ctx["category"], ""))).font = SUB_FONT
    ws.cell(row=4, column=1, value="一、本循环涉及的报表账户").font = Font(bold=True)
    ws.cell(row=5, column=1, value=name).font = Font(bold=True)
    kids = leaves_of(data, str(top.get("account_code", "")))
    if kids:
        ws.cell(row=6, column=1,
                value="末级科目：" + "、".join("%s %s" % (k.get("account_code"), k.get("account_name")) for k in kids)).font = SUB_FONT
    ws.cell(row=8, column=1, value="二、审计目标（财务报表认定）").font = Font(bold=True)
    ws.cell(row=9, column=1,
            value="对与本项目相关的认定（发生/存在、完整性、准确性、截止、分类、列报）获取充分、适当的审计证据。").font = SUB_FONT
    ws.cell(row=11, column=1, value="三、审计程序").font = Font(bold=True)
    programs = [
        "获取或编制 %s 明细表，与总账、报表核对一致" % name,
        "实施分析性程序：本期较上期（或较期初）变动的合理性分析",
        "抽查记账凭证，核对原始凭证与记账凭证是否一致、审批是否齐全",
        "实施截止测试，检查临近资产负债表日的业务是否计入正确期间",
        "检查期后事项，评价其对期末 %s 的影响" % name,
        "与相关科目 / 报表项目勾稽（如应付职工薪酬、折旧、摊销等）",
    ]
    headers = ["序号", "审计程序", "执行人", "执行日期", "工作底稿索引"]
    _header(ws, 13, headers, [6, 80, 12, 12, 14])
    row = 14
    for number, prog in enumerate(programs, start=1):
        ws.cell(row=row, column=1, value=number)
        ws.cell(row=row, column=2, value=prog)
        _border_row(ws, row, 5)
        row += 1
    ws.cell(row=row + 1, column=1, value="审计结论（由审计人员填写）：").font = Font(bold=True)


def _build_account_audit(ws, data: WorkbookData, enabled: set, ctx: dict) -> None:
    """审定表（按科目）：上期/本期 × 未审/账项调整/重分类/审定 + 变动额/率。"""
    top = ctx["top"]
    name = top.get("account_name") or top.get("account_code")
    _title(ws, "%s 审定表" % name, data, 12)
    ws.cell(row=3, column=1,
            value="索引号：%s · 报表项目：%s" % (ctx["index"], CATEGORY_NAMES.get(ctx["category"], ""))).font = SUB_FONT
    headers = ["项目", "上期数\n(未审)", "账项调整", "重分类调整", "上期审定数",
               "本期未审数", "账项调整", "重分类调整", "本期审定数", "变动额", "变动率", "原因分析"]
    _header(ws, 5, headers, [22, 14, 12, 12, 14, 14, 12, 12, 14, 14, 12, 26])
    kids = leaves_of(data, str(top.get("account_code", "")))
    prior = prior_lookup(data)
    row = 6
    for kid in kids:
        prior_net, current = _leaf_amounts(kid, data, prior)
        ws.cell(row=row, column=1, value=kid.get("account_name") or kid.get("account_code"))
        ws.cell(row=row, column=2, value=(prior_net if prior_net is not None else ""))
        _money(ws.cell(row=row, column=2))
        _money(ws.cell(row=row, column=3))  # 上期账项调整（待填）
        _money(ws.cell(row=row, column=4))  # 上期重分类调整（待填）
        if prior_net is not None:
            ws.cell(row=row, column=5, value="=ROUND(B%d+C%d+D%d,2)" % (row, row, row))
        _money(ws.cell(row=row, column=5))
        ws.cell(row=row, column=6, value=current)
        _money(ws.cell(row=row, column=6))
        _money(ws.cell(row=row, column=7))  # 本期账项调整（待填）
        _money(ws.cell(row=row, column=8))  # 本期重分类调整（待填）
        ws.cell(row=row, column=9, value="=ROUND(F%d+G%d+H%d,2)" % (row, row, row))
        _money(ws.cell(row=row, column=9))
        if prior_net is not None:
            ws.cell(row=row, column=10, value="=ROUND(I%d-E%d,2)" % (row, row))
            ws.cell(row=row, column=11,
                    value='=IF(AND(E%d=0,I%d=0),0,IF(AND(E%d=0,I%d>0),1,J%d/E%d))' % (row, row, row, row, row, row))
        _money(ws.cell(row=row, column=10))
        ws.cell(row=row, column=12, value="")
        _border_row(ws, row, 12)
        row += 1
    last = row - 1
    total_row = row
    ws.cell(row=total_row, column=1, value="合计").font = Font(bold=True)
    for col in (2, 5, 6, 9, 10):
        letter = ws.cell(row=total_row, column=col).column_letter
        cell = ws.cell(row=total_row, column=col, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    for col in range(1, 13):
        ws.cell(row=total_row, column=col).fill = TOTAL_FILL
        ws.cell(row=total_row, column=col).border = BORDER
    ws.freeze_panes = "A6"
    ws.cell(row=total_row + 2, column=1,
            value="损益类：未审数 = 本期发生额（借−贷净额，费用为正、收入为负）；"
                  "资产/负债/权益类：未审数 = 期末余额（借−贷净额，正=借方、负=贷方）。"
                  "账项调整 / 重分类调整由审计人员填写；审定数、变动额、变动率自动计算。").font = SUB_FONT


def _build_account_detail(ws, data: WorkbookData, enabled: set, ctx: dict) -> None:
    top = ctx["top"]
    name = top.get("account_name") or top.get("account_code")
    kids = leaves_of(data, str(top.get("account_code", "")))
    if is_income(top.get("account_code", "")):
        _build_income_detail(ws, data, ctx, name, kids)
    else:
        _build_balance_detail(ws, data, ctx, name, kids)


def _build_income_detail(ws, data: WorkbookData, ctx: dict, name: str, kids: List[dict]) -> None:
    """损益类明细表：按 1–12 月发生额 + 调整 + 审定 + 占比。"""
    _title(ws, "%s 明细表" % name, data, 18)
    ws.cell(row=3, column=1, value="索引号：%s · 发生额按 1–12 月（借−贷净额）" % ctx["index"]).font = SUB_FONT
    month_headers = ["%d月" % m for m in range(1, 13)]
    headers = ["项目"] + month_headers + ["本期未审合计", "账项调整", "重分类调整", "本期审定", "占比"]
    widths = [22] + [9] * 12 + [14, 12, 12, 14, 9]
    _header(ws, 5, headers, widths)
    row = 6
    for kid in kids:
        code = str(kid.get("account_code", ""))
        monthly = monthly_net(data, code)
        ws.cell(row=row, column=1, value=kid.get("account_name") or code)
        for m in range(1, 13):
            cell = ws.cell(row=row, column=1 + m, value=monthly[m])
            _money(cell)
        ws.cell(row=row, column=14, value="=SUM(B%d:M%d)" % (row, row))  # N 本期未审合计
        _money(ws.cell(row=row, column=14))
        _money(ws.cell(row=row, column=15))  # O 账项调整（待填）
        _money(ws.cell(row=row, column=16))  # P 重分类调整（待填）
        ws.cell(row=row, column=17, value="=ROUND(N%d+O%d+P%d,2)" % (row, row, row))  # Q 本期审定
        _money(ws.cell(row=row, column=17))
        _border_row(ws, row, 18)
        row += 1
    last = row - 1
    total_row = row
    ws.cell(row=total_row, column=1, value="合计").font = Font(bold=True)
    for col in range(2, 18):
        letter = ws.cell(row=total_row, column=col).column_letter
        cell = ws.cell(row=total_row, column=col, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    for col in range(1, 19):
        ws.cell(row=total_row, column=col).fill = TOTAL_FILL
        ws.cell(row=total_row, column=col).border = BORDER
    # 占比（R 列）：本期审定 / 合计
    for r in range(6, total_row):
        ws.cell(row=r, column=18,
                value='=IF($Q$%d=0,0,Q%d/$Q$%d)' % (total_row, r, total_row))
        ws.cell(row=r, column=18).number_format = "0.00%"
    ws.freeze_panes = "B6"


def _build_balance_detail(ws, data: WorkbookData, ctx: dict, name: str, kids: List[dict]) -> None:
    """资产/负债/权益类明细表：期初 + 本期发生 + 期末 + 调整 + 审定。"""
    _title(ws, "%s 明细表" % name, data, 10)
    ws.cell(row=3, column=1, value="索引号：%s · 余额为借−贷净额（正=借方、负=贷方）" % ctx["index"]).font = SUB_FONT
    headers = ["项目", "期初余额", "本期借方", "本期贷方", "期末余额", "账项调整", "重分类调整", "审定数"]
    _header(ws, 5, headers, [22, 14, 14, 14, 14, 12, 12, 14])
    row = 6
    for kid in kids:
        opening = to_decimal(kid.get("opening_debit")) - to_decimal(kid.get("opening_credit"))
        ending = to_decimal(kid.get("ending_debit")) - to_decimal(kid.get("ending_credit"))
        ws.cell(row=row, column=1, value=kid.get("account_name") or kid.get("account_code"))
        for col, value in ((2, opening), (3, to_decimal(kid.get("debit"))), (4, to_decimal(kid.get("credit"))), (5, ending)):
            cell = ws.cell(row=row, column=col, value=value)
            _money(cell)
        _money(ws.cell(row=row, column=6))  # 账项调整（待填）
        _money(ws.cell(row=row, column=7))  # 重分类调整（待填）
        ws.cell(row=row, column=8, value="=ROUND(E%d+F%d+G%d,2)" % (row, row, row))  # 审定数
        _money(ws.cell(row=row, column=8))
        _border_row(ws, row, 8)
        row += 1
    last = row - 1
    total_row = row
    ws.cell(row=total_row, column=1, value="合计").font = Font(bold=True)
    for col in (2, 3, 4, 5, 8):
        letter = ws.cell(row=total_row, column=col).column_letter
        cell = ws.cell(row=total_row, column=col, value="=SUM(%s6:%s%d)" % (letter, letter, last))
        _money(cell)
    for col in range(1, 9):
        ws.cell(row=total_row, column=col).fill = TOTAL_FILL
        ws.cell(row=total_row, column=col).border = BORDER
    ws.freeze_panes = "B6"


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
        ("抽凭检查", "待审计人员执行（06_抽凭检查表）"),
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
        "  · 上期 balance-standard 的输出（可选，--balance-prior-out；填损益类审定表的上期数）",
        "",
        "本工作簿启用的部分：%s" % "、".join(enabled),
        "未启用的部分：%s" % ("、".join(key for key in SECTION_KEYS if key not in enabled) or "（无）"),
        "",
        "数字怎么来的：",
        "  · 试算平衡表           <— 科目余额表（期初、本期借/贷、期末，按末级科目）",
        "  · 各科目 审定表/明细表  <— 科目余额表 + 序时账（损益类按 1–12 月发生额）",
        "  · 各科目 实质性程序表   <— 标准程序清单（待执行、待签字）",
        "  · 账表勾稽             <— balance-standard --ledger-out 的对账结果",
        "  · 问题清单             <— ledger-standard / balance-standard 的 issues.json",
        "",
        "边界：",
        "  · 数字来自被审计单位提供的序时账和科目余额表，未经审计。",
        "  · 借贷平衡、试算平衡、断号只能证明内部一致，不能证明总体完整。",
        "  · 账项调整 / 重分类调整、审计结论、抽凭检查等留白，由审计人员填写。",
        "  · 本工具不替代审计判断。",
        "",
        "重新生成 / 只选部分：",
        "  worksheet-builder --ledger-out ledger-out --balance-out balance-out --out 底稿.xlsx \\",
        "      --include cover,toc,trial,program,audit,detail,issues,review,notes",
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
    "program": _build_program,
    "audit": _build_account_audit,
    "detail": _build_account_detail,
    "recon": _build_recon,
    "sample": _build_sample,
    "issues": _build_issues,
    "review": _build_review,
    "notes": _build_notes,
}


def build_workbook(data: WorkbookData, enabled: Sequence[str] | None = None) -> Workbook:
    """只生成 enabled 里的 section。默认全部（事无巨细）。

    全局 section 一张 sheet；program / audit / detail 按一级科目展开成多张 sheet。
    """
    selected = list(enabled) if enabled is not None else default_sections()
    unknown = [key for key in selected if key not in _BUILDERS]
    if unknown:
        raise KeyError("未知 section：%s（可选：%s）" % (", ".join(unknown), ", ".join(SECTION_KEYS)))
    enabled_set = set(selected)

    workbook = Workbook()
    workbook.remove(workbook.active)

    # 1. 全局 sheet；科目 sheet 插在 trial 之后、adjust 之前（核心底稿在中间）
    account_emitted = False
    for spec in GLOBAL_SECTION_SPECS:
        if not account_emitted and spec["key"] == "adjust":
            for item in account_sheets(data, enabled_set):
                ws = workbook.create_sheet(item["sheet"])
                _BUILDERS[item["key"]](ws, data, enabled_set, item)
            account_emitted = True
        if spec["key"] not in enabled_set:
            continue
        ws = workbook.create_sheet(spec["sheet"])
        _BUILDERS[spec["key"]](ws, data, enabled_set)

    workbook.properties.title = "审计工作底稿 - %s" % data.company
    workbook.properties.creator = "Open Audit Kit / worksheet-builder"
    return workbook


def section_manifest(data: WorkbookData, enabled: Sequence[str]) -> list:
    enabled_set = set(enabled)
    manifest = [
        {"key": spec["key"], "index": spec["index"], "sheet": spec["sheet"],
         "title": spec["title"], "enabled": spec["key"] in enabled_set}
        for spec in GLOBAL_SECTION_SPECS
    ]
    for item in account_sheets(data, enabled_set):
        manifest.append({
            "key": item["key"], "index": item["index"], "sheet": item["sheet"],
            "title": "%s %s" % (item["top"].get("account_name") or item["top"].get("account_code"),
                                spec_for(item["key"])["title"]),
            "enabled": True,
        })
    return manifest
