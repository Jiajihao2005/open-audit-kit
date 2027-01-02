import contextlib
import csv
import io
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from worksheet_builder.build import SECTION_KEYS, build_workbook, default_sections
from worksheet_builder.cli import main
from worksheet_builder.data import WorkbookData, leaves, load_data


def _bal(code, name, level, parent, leaf, od, oc, d, c, ed, ec, src):
    return {
        "company": "示例科技有限公司",
        "period": "2026-07",
        "account_code": code,
        "account_name": name,
        "level": level,
        "parent_code": parent,
        "is_leaf": leaf,
        "opening_debit": od,
        "opening_credit": oc,
        "debit": d,
        "credit": c,
        "ending_debit": ed,
        "ending_credit": ec,
        "src_row": src,
    }


BALANCES = [
    _bal("1001", "库存现金", 1, "", True, "5000.00", "0", "0", "0", "5000.00", "0", 2),
    _bal("1002", "银行存款", 1, "", True, "100000.00", "0", "50000.00", "30000.00", "120000.00", "0", 3),
    _bal("1122", "应收账款", 1, "", True, "20000.00", "0", "10000.00", "0", "30000.00", "0", 4),
    _bal("2202", "应付账款", 1, "", True, "0", "25000.00", "0", "10000.00", "0", "35000.00", 5),
    _bal("4001", "实收资本", 1, "", True, "0", "100000.00", "0", "0", "0", "100000.00", 6),
    _bal("6001", "主营业务收入", 1, "", True, "0", "0", "0", "40000.00", "0", "40000.00", 7),
    _bal("6602", "管理费用", 1, "", False, "0", "0", "20000.00", "0", "20000.00", "0", 8),
    _bal("660201", "管理费用—办公费", 2, "6602", True, "0", "0", "12000.00", "0", "12000.00", "0", 9),
    _bal("660202", "管理费用—差旅费", 2, "6602", True, "0", "0", "8000.00", "0", "8000.00", "0", 10),
]


def _entry(eid, code, name, date, voucher, line, summary, debit, credit, aux, src_row):
    return {
        "entry_id": eid,
        "company": "示例科技有限公司",
        "period": "2026-07",
        "date": date,
        "voucher": voucher,
        "line": line,
        "summary": summary,
        "account_code": code,
        "account_name": name,
        "debit": debit,
        "credit": credit,
        "aux": aux,
        "src_file": "序时账.xlsx",
        "src_sheet": "序时账",
        "src_row": src_row,
    }


ENTRIES = [
    _entry("E000001", "1002", "银行存款", "2026-07-02", "记-001", 1, "收到货款", "50000.00", "0.00", {"往来单位": "示例客户"}, 2),
    _entry("E000002", "6001", "主营业务收入", "2026-07-02", "记-001", 2, "收到货款", "0.00", "40000.00", {"往来单位": "示例客户"}, 3),
    _entry("E000003", "660201", "管理费用—办公费", "2026-07-05", "记-002", 1, "购买办公用品", "12000.00", "0.00", {"部门": "行政部"}, 5),
    _entry("E000004", "660202", "管理费用—差旅费", "2026-07-08", "记-003", 1, "差旅费", "8000.00", "0.00", {"部门": "行政部"}, 6),
]


def make_issues():
    return [
        {
            "id": "ISS-0001", "rule": "DQ-005", "severity": "high", "category": "data_quality",
            "title": "记-004 借贷不平", "detail": "借方 100，贷方 90", "company": "示例科技有限公司",
            "period": "2026-07", "voucher": "记-004",
            "location": {"file": "序时账.xlsx", "sheet": "序时账", "rows": [12, 13]},
            "evidence": "借 100.00 / 贷 90.00", "source": "ledger-standard",
        },
        {
            "id": "BISS-0001", "rule": "RC-001", "severity": "medium", "category": "reconciliation",
            "title": "1002 不一致", "detail": "余额表 50000 / 序时账 40000", "company": "示例科技有限公司",
            "period": "2026-07", "voucher": "",
            "location": {"file": "", "sheet": "", "rows": []},
            "evidence": "account_code=1002", "source": "balance-standard",
        },
    ]


def make_reconcile():
    return [
        {"account_code": "1002", "account_name": "银行存款", "balance_debit": "50000.00",
         "balance_credit": "30000.00", "ledger_debit": "50000.00", "ledger_credit": "30000.00",
         "diff_debit": "0.00", "diff_credit": "0.00", "status": "一致"},
        {"account_code": "660201", "account_name": "管理费用—办公费", "balance_debit": "12000.00",
         "balance_credit": "0.00", "ledger_debit": "10000.00", "ledger_credit": "0.00",
         "diff_debit": "2000.00", "diff_credit": "0.00", "status": "不一致"},
    ]


def make_data():
    return WorkbookData(
        company="示例科技有限公司",
        periods=["2026-07"],
        entries=ENTRIES,
        summary=[],
        balances=BALANCES,
        issues=make_issues(),
        reconcile=make_reconcile(),
    )


class BuildTest(unittest.TestCase):
    def test_default_all_sections(self):
        workbook = build_workbook(make_data())
        self.assertEqual(len(workbook.sheetnames), 31)  # 10 全局 + 7 科目 × 3
        self.assertEqual(workbook.sheetnames[0], "00_封面")
        self.assertEqual(workbook.sheetnames[-1], "09_使用说明")
        self.assertEqual(set(default_sections()), set(SECTION_KEYS))
        self.assertIn("H02_管理费用_审定表", workbook.sheetnames)
        self.assertIn("H02_管理费用_明细表", workbook.sheetnames)
        self.assertIn("E01_库存现金_程序表", workbook.sheetnames)

    def test_subset_sections(self):
        workbook = build_workbook(make_data(), ["cover", "audit"])
        self.assertEqual(workbook.sheetnames[0], "00_封面")
        self.assertEqual(len(workbook.sheetnames), 1 + 7)  # 封面 + 7 张审定表
        self.assertTrue(all(s.endswith("_审定表") for s in workbook.sheetnames[1:]))

    def test_unknown_section(self):
        with self.assertRaises(KeyError):
            build_workbook(make_data(), ["nope"])

    def test_trial_values_and_formulas(self):
        wb = build_workbook(make_data())
        ws = wb["02_试算平衡表"]
        self.assertEqual(ws["A1"].value, "试算平衡表（末级科目）")
        self.assertEqual(ws["B6"].value, "1001")
        self.assertEqual(float(ws["E6"].value), 5000.0)
        self.assertEqual(ws["K6"].value, "=ROUND(I6-J6-(E6-F6+G6-H6),2)")
        self.assertEqual(ws["C14"].value, "合计（末级科目）")
        self.assertTrue(str(ws["E14"].value).startswith("=SUM("))

    def test_account_audit_sheet(self):
        wb = build_workbook(make_data())
        audit = wb["H02_管理费用_审定表"]
        names = [audit.cell(row=r, column=1).value for r in range(6, 9)]
        self.assertIn("管理费用—办公费", names)
        row = 6 + names.index("管理费用—办公费")
        # 损益类：本期未审数 = 借方 − 贷方（列 F）
        self.assertEqual(float(audit.cell(row=row, column=6).value), 12000.0)
        self.assertEqual(audit.cell(row=row, column=9).value, "=ROUND(F%d+G%d+H%d,2)" % (row, row, row))

    def test_balance_audit_uses_ending_balance(self):
        wb = build_workbook(make_data())
        audit = wb["E02_银行存款_审定表"]
        # 银行存款是末级一级科目，只有一行：本期未审数 = 期末余额（借−贷）
        self.assertEqual(float(audit.cell(row=6, column=6).value), 120000.0)

    def test_income_detail_monthly(self):
        wb = build_workbook(make_data())
        ws = wb["H02_管理费用_明细表"]
        self.assertEqual(ws["A6"].value, "管理费用—办公费")
        self.assertEqual(ws["A7"].value, "管理费用—差旅费")
        # 7 月 = 第 8 列（A 项目，B–M 1–12 月）
        self.assertEqual(float(ws["H6"].value), 12000.0)
        self.assertEqual(float(ws["H7"].value), 8000.0)
        headers = [ws.cell(row=5, column=c).value for c in range(1, 19) if ws.cell(row=5, column=c).value]
        self.assertIn("本期未审合计", headers)
        self.assertIn("账项调整", headers)

    def test_balance_detail_sheet(self):
        wb = build_workbook(make_data())
        ws = wb["E02_银行存款_明细表"]
        self.assertEqual(ws["A6"].value, "银行存款")
        self.assertEqual(float(ws["B6"].value), 100000.0)  # 期初
        self.assertEqual(float(ws["E6"].value), 120000.0)  # 期末

    def test_prior_income_comparison(self):
        data = make_data()
        data.prior_balances = [
            {"account_code": "6001", "debit": "0.00", "credit": "30000.00"},
            {"account_code": "660201", "debit": "10000.00", "credit": "0.00"},
            {"account_code": "660202", "debit": "5000.00", "credit": "0.00"},
        ]
        wb = build_workbook(data)
        audit = wb["H02_管理费用_审定表"]
        # 办公费上期数（列 B）= 10000
        self.assertEqual(float(audit.cell(row=6, column=2).value), 10000.0)
        # 变动额（列 J）= 本期审定 − 上期审定 = 12000 − 10000
        self.assertEqual(audit.cell(row=6, column=10).value, "=ROUND(I6-E6,2)")

    def test_issues_sheet(self):
        wb = build_workbook(make_data())
        ws = wb["07_问题清单"]
        headers = [ws.cell(row=5, column=c).value for c in range(1, 14)]
        self.assertEqual(headers[2], "级别")
        self.assertEqual(ws["C6"].value, "高")  # high 排前面
        self.assertIn("共 2 条", ws["A4"].value)

    def test_recon_sheet(self):
        wb = build_workbook(make_data())
        ws = wb["05_账表勾稽"]
        self.assertEqual(ws["J6"].value, "不一致")  # 问题状态排前面
        self.assertEqual(ws["J7"].value, "一致")

    def test_without_reconcile(self):
        data = make_data()
        data.reconcile = []
        wb = build_workbook(data)
        self.assertIn("未提供对账数据", wb["05_账表勾稽"]["A5"].value)

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.xlsx"
            build_workbook(make_data()).save(path)
            loaded = load_workbook(path)
            self.assertIn("07_问题清单", loaded.sheetnames)
            self.assertIn("H02_管理费用_审定表", loaded.sheetnames)
            self.assertEqual(loaded["00_封面"]["A1"].value, "审计工作底稿")


class LoadDataTest(unittest.TestCase):
    def test_load_from_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger"
            balance = root / "balance"
            ledger.mkdir()
            balance.mkdir()
            # standard_entries.csv
            with (ledger / "standard_entries.csv").open("w", newline="", encoding="utf-8-sig") as handle:
                fields = ["entry_id", "company", "period", "date", "voucher", "line", "summary",
                          "account_code", "account_name", "debit", "credit", "aux",
                          "src_file", "src_sheet", "src_row"]
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for entry in ENTRIES:
                    row = dict(entry)
                    row["aux"] = json.dumps(row["aux"], ensure_ascii=False)
                    writer.writerow(row)
            with (ledger / "subject_summary.csv").open("w", newline="", encoding="utf-8-sig") as handle:
                fieldnames = ["company", "period", "account_code", "account_name", "debit_total",
                              "credit_total", "lines", "voucher_count"]
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
            (ledger / "issues.json").write_text(json.dumps(make_issues()[:1], ensure_ascii=False), encoding="utf-8")
            (ledger / "run.json").write_text('{"stats": {"entries": 4}}', encoding="utf-8")

            (balance / "balances.json").write_text(json.dumps(BALANCES, ensure_ascii=False), encoding="utf-8")
            (balance / "issues.json").write_text(json.dumps(make_issues()[1:], ensure_ascii=False), encoding="utf-8")
            (balance / "run.json").write_text('{"stats": {}}', encoding="utf-8")
            with (balance / "reconcile.csv").open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(make_reconcile()[0]))
                writer.writeheader()
                writer.writerows(make_reconcile())

            data = load_data(str(ledger), str(balance))
            self.assertEqual(data.company, "示例科技有限公司")
            self.assertEqual(data.periods, ["2026-07"])
            self.assertEqual(data.entries[0]["line"], 1)
            self.assertEqual(data.entries[0]["aux"], {"往来单位": "示例客户"})
            self.assertEqual(len(data.issues), 2)
            self.assertEqual(data.issues[0]["source"], "ledger-standard")
            self.assertEqual(len(data.reconcile), 2)
            self.assertEqual(len(leaves(data)), 8)


class CliTest(unittest.TestCase):
    def _make_dirs(self, root: Path):
        ledger = root / "ledger"
        balance = root / "balance"
        ledger.mkdir()
        balance.mkdir()
        # 最小可用文件
        with (ledger / "standard_entries.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            fields = ["entry_id", "company", "period", "date", "voucher", "line", "summary",
                      "account_code", "account_name", "debit", "credit", "aux",
                      "src_file", "src_sheet", "src_row"]
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for entry in ENTRIES:
                row = dict(entry)
                row["aux"] = json.dumps(row["aux"], ensure_ascii=False)
                writer.writerow(row)
        (ledger / "subject_summary.csv").write_text("company,period,account_code,account_name,debit_total,credit_total,lines,voucher_count\n", encoding="utf-8")
        (ledger / "issues.json").write_text("[]", encoding="utf-8")
        (ledger / "run.json").write_text('{"stats": {}}', encoding="utf-8")
        (balance / "balances.json").write_text(json.dumps(BALANCES, ensure_ascii=False), encoding="utf-8")
        (balance / "issues.json").write_text("[]", encoding="utf-8")
        (balance / "run.json").write_text('{"stats": {}}', encoding="utf-8")
        return ledger, balance

    def test_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger, balance = self._make_dirs(root)
            out = root / "底稿.xlsx"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(["--ledger-out", str(ledger), "--balance-out", str(balance), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())
            self.assertTrue((root / "底稿.manifest.json").exists())
            wb = load_workbook(out)
            self.assertEqual(len(wb.sheetnames), 31)
            manifest = json.loads((root / "底稿.manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["sections"]), 31)

    def test_exclude(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger, balance = self._make_dirs(root)
            out = root / "small.xlsx"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(["--ledger-out", str(ledger), "--balance-out", str(balance), "--out", str(out),
                             "--exclude", "adjust,misstatement,sample"])
            self.assertEqual(code, 0)
            wb = load_workbook(out)
            self.assertNotIn("03_审计调整", wb.sheetnames)
            self.assertNotIn("06_抽凭检查表", wb.sheetnames)
            self.assertEqual(len(wb.sheetnames), 28)

    def test_unknown_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger, balance = self._make_dirs(root)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main(["--ledger-out", str(ledger), "--balance-out", str(balance), "--out", str(root / "x.xlsx"),
                             "--include", "nope"])
            self.assertEqual(code, 2)
            self.assertIn("未知 section", err.getvalue())

    def test_list_sections(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["--ledger-out", "x", "--balance-out", "y", "--list-sections"])
        self.assertEqual(code, 0)
        self.assertIn("trial", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
