import contextlib
import csv
import io
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from balance_standard.cli import main
from balance_standard.core import (
    MappingError,
    analyse_balances,
    parse_amount,
    reconcile_with_ledger,
    validate_mapping,
    write_outputs,
)


def make_mapping(**overrides):
    mapping = {
        "version": 1,
        "company": "示例科技有限公司",
        "period": "2026-07",
        "sheet": "科目余额表",
        "data_start_row": 2,
        "columns": {
            "account_code": "A",
            "account_name": "B",
            "opening_debit": "C",
            "opening_credit": "D",
            "debit": "E",
            "credit": "F",
            "ending_debit": "G",
            "ending_credit": "H",
        },
        "skip_rows_if_contains": ["合计"],
    }
    mapping.update(overrides)
    return mapping


def mkrow(code, name, od, oc, debit, credit, ed, ec):
    return [code, name, od, oc, debit, credit, ed, ec]


ROWS = [
    mkrow("1001", "库存现金", "5000.00", "0", "0", "0", "5000.00", "0"),
    mkrow("1002", "银行存款", "100000.00", "0", "50000.00", "30000.00", "120000.00", "0"),
    mkrow("1122", "应收账款", "20000.00", "0", "10000.00", "0", "30000.00", "0"),
    mkrow("2202", "应付账款", "0", "25000.00", "0", "10000.00", "0", "35000.00"),
    mkrow("4001", "实收资本", "0", "100000.00", "0", "0", "0", "100000.00"),
    mkrow("6001", "主营业务收入", "0", "0", "0", "40000.00", "0", "40000.00"),
    mkrow("6602", "管理费用", "0", "0", "20000.00", "0", "20000.00", "0"),
    mkrow("660201", "管理费用—办公费", "0", "0", "12000.00", "0", "12000.00", "0"),
    mkrow("660202", "管理费用—差旅费", "0", "0", "8000.00", "0", "8000.00", "0"),
]


def numbered(rows, start=2):
    return [(start + i, row) for i, row in enumerate(rows)]


class ParseTest(unittest.TestCase):
    def test_amount_variants(self):
        self.assertEqual(parse_amount("1,234.56")[0], Decimal("1234.56"))
        self.assertEqual(parse_amount("(1,000.00)")[0], Decimal("-1000.00"))
        self.assertEqual(parse_amount("￥1，234.56")[0], Decimal("1234.56"))
        self.assertEqual(parse_amount("-")[0], Decimal("0.00"))
        self.assertEqual(parse_amount("")[0], Decimal("0.00"))
        self.assertIsNotNone(parse_amount("abc")[1])


class MappingTest(unittest.TestCase):
    def test_valid(self):
        validate_mapping(make_mapping())

    def test_missing_amount_column(self):
        mapping = make_mapping()
        del mapping["columns"]["ending_credit"]
        with self.assertRaises(MappingError):
            validate_mapping(mapping)

    def test_bad_period(self):
        with self.assertRaises(MappingError):
            validate_mapping(make_mapping(period="2026/07"))

    def test_bad_column_letter(self):
        mapping = make_mapping()
        mapping["columns"]["debit"] = "99"
        with self.assertRaises(MappingError):
            validate_mapping(mapping)


class AnalyseTest(unittest.TestCase):
    def test_clean_trial_balance(self):
        result = analyse_balances(numbered(ROWS), make_mapping())
        self.assertEqual(len(result.balances), 9)
        self.assertEqual(result.stats["leaf_accounts"], 8)
        self.assertEqual(result.issues, [])
        by_code = {row["account_code"]: row for row in result.balances}
        self.assertEqual(by_code["6602"]["level"], 1)
        self.assertEqual(by_code["660201"]["level"], 2)
        self.assertFalse(by_code["6602"]["is_leaf"])
        self.assertTrue(by_code["660201"]["is_leaf"])
        self.assertEqual(by_code["660201"]["parent_code"], "6602")
        self.assertEqual(result.stats["totals"]["debit"], "80000.00")
        self.assertEqual(result.stats["totals"]["credit"], "80000.00")

    def test_balance_equation_issue(self):
        rows = [list(row) for row in ROWS]
        rows[1][6] = "119999.00"  # 1002 期末借方少 1
        result = analyse_balances(numbered(rows), make_mapping())
        rules = [i["rule"] for i in result.issues]
        self.assertIn("BA-004", rules)
        self.assertIn("BA-006", rules)
        issue = next(i for i in result.issues if i["rule"] == "BA-004")
        self.assertEqual(issue["location"]["rows"], [3])
        self.assertTrue(all(i["issue_key"].startswith("ik_") for i in result.issues))
        self.assertEqual(len({i["issue_key"] for i in result.issues}), len(result.issues))

    def test_parent_child_mismatch(self):
        rows = [list(row) for row in ROWS]
        rows[6][4] = "19000.00"  # 6602 借方 19000，而子级 20000
        rows[6][6] = "19000.00"
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertIn("BA-005", [i["rule"] for i in result.issues])
        # 试算按末级科目算，子级没错 → 仍然平
        self.assertNotIn("BA-006", [i["rule"] for i in result.issues])

    def test_trial_balance_not_balanced(self):
        rows = [list(row) for row in ROWS]
        rows[0][2] = "5001.00"  # 库存现金期初借方 +1
        rows[0][6] = "5001.00"
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertIn("BA-006", [i["rule"] for i in result.issues])

    def test_duplicate_code(self):
        rows = [list(row) for row in ROWS] + [mkrow("1001", "库存现金", "0", "0", "0", "0", "0", "0")]
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertIn("BA-003", [i["rule"] for i in result.issues])
        self.assertEqual(result.stats["invalid_rows"], 1)

    def test_bad_amount(self):
        rows = [list(row) for row in ROWS]
        rows[0][4] = "abc"
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertIn("BA-001", [i["rule"] for i in result.issues])
        self.assertEqual(result.stats["invalid_rows"], 1)

    def test_missing_code(self):
        rows = [list(row) for row in ROWS] + [mkrow("", "无编码", "0", "0", "0", "0", "0", "0")]
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertIn("BA-002", [i["rule"] for i in result.issues])

    def test_skip_keyword(self):
        rows = [list(row) for row in ROWS] + [
            ["", "合计", "125000.00", "125000.00", "80000.00", "80000.00", "175000.00", "175000.00"]
        ]
        result = analyse_balances(numbered(rows), make_mapping())
        self.assertEqual(result.stats["excluded_rows"], 1)
        self.assertEqual(result.excluded[0]["keyword"], "合计")
        self.assertEqual(result.issues, [])

    def test_no_data(self):
        result = analyse_balances(numbered([]), make_mapping())
        self.assertIn("BA-008", [i["rule"] for i in result.issues])


class ReconcileTest(unittest.TestCase):
    def _ledger_summary(self):
        return [
            {"account_code": "1002", "account_name": "银行存款", "debit_total": "50000.00", "credit_total": "30000.00"},
            {"account_code": "1122", "account_name": "应收账款", "debit_total": "10000.00", "credit_total": "0.00"},
            {"account_code": "2202", "account_name": "应付账款", "debit_total": "0.00", "credit_total": "10000.00"},
            {"account_code": "4001", "account_name": "实收资本", "debit_total": "0.00", "credit_total": "0.00"},
            {"account_code": "6001", "account_name": "主营业务收入", "debit_total": "0.00", "credit_total": "40000.00"},
            {"account_code": "660201", "account_name": "管理费用—办公费", "debit_total": "12000.00", "credit_total": "0.00"},
            {"account_code": "660202", "account_name": "管理费用—差旅费", "debit_total": "8000.00", "credit_total": "0.00"},
        ]

    def test_all_match(self):
        result = analyse_balances(numbered(ROWS), make_mapping())
        reconcile = reconcile_with_ledger(result, self._ledger_summary())
        statuses = {item["account_code"]: item["status"] for item in reconcile}
        self.assertEqual(statuses["1002"], "一致")
        self.assertEqual(statuses["1001"], "无发生额")  # 有期初、本期无发生额，序时账没这一行不算问题

    def test_reconcile_issues_detected(self):
        rows = [list(row) for row in ROWS]
        rows[1][4] = "50001.00"  # 1002 本期借方差 1；同时破坏余额等式
        rows[1][6] = "120001.00"  # 让等式保持成立：期初 + 本期借 - 本期贷 = 120001
        result = analyse_balances(numbered(rows), make_mapping())
        ledger = [r for r in self._ledger_summary() if r["account_code"] != "1002"]
        ledger.append({"account_code": "1002", "account_name": "银行存款", "debit_total": "50000.00", "credit_total": "30000.00"})
        reconcile_with_ledger(result, ledger)
        rules = [i["rule"] for i in result.issues]
        self.assertIn("RC-001", rules)
        mismatch = [i for i in result.issues if i["rule"] == "RC-001"][0]
        self.assertIn("1002", mismatch["title"])
        self.assertTrue(all(i.get("issue_key", "").startswith("ik_") for i in result.issues))

    def test_missing_accounts(self):
        result = analyse_balances(numbered(ROWS), make_mapping())
        ledger = self._ledger_summary() + [
            {"account_code": "9999", "account_name": "神秘科目", "debit_total": "5.00", "credit_total": "0.00"}
        ]
        ledger = [r for r in ledger if r["account_code"] != "660202"]
        reconcile_with_ledger(result, ledger)
        rules = [i["rule"] for i in result.issues]
        self.assertIn("RC-002", rules)
        self.assertIn("RC-003", rules)


class OutputTest(unittest.TestCase):
    def test_write_outputs(self):
        result = analyse_balances(numbered(ROWS), make_mapping(), source_file="x.xlsx", source_sheet="科目余额表")
        reconcile_with_ledger(result, [])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            write_outputs(result, out, source_file="x.xlsx")
            for name in ("balances.csv", "balances.json", "issues.csv", "issues.json", "reconcile.csv", "run.json"):
                self.assertTrue((out / name).exists(), name)
            rows = json.loads((out / "balances.json").read_text(encoding="utf-8"))
            self.assertEqual(len(rows), 9)
            self.assertTrue(rows[0]["is_leaf"] in (True, False))
            with (out / "balances.csv").open(encoding="utf-8-sig") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 9)


class ExtrasTest(unittest.TestCase):
    """兜底层 extras：没映射到的列原样存进 extras。"""

    def test_unmapped_columns_go_to_extras(self):
        rows = [
            (1, ["科目编码", "科目名称", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方",
                 "备注", "辅助核算"]),
            (2, ["1001", "库存现金", "5000.00", "0", "0", "0", "5000.00", "0", "现金盘点", "部门=财务部"]),
            (3, ["1002", "银行存款", "100000.00", "0", "50000.00", "30000.00", "120000.00", "0", "", ""]),
        ]
        result = analyse_balances(rows, make_mapping(), source_sheet="科目余额表")
        first, second = result.balances
        self.assertEqual(first["extras"], {"备注": "现金盘点", "辅助核算": "部门=财务部"})
        self.assertEqual(second["extras"], {})
        # 金额列 / 已映射列不进 extras
        self.assertNotIn("期初借方", first["extras"])

    def test_duplicate_header_and_csv_output(self):
        rows = [
            (1, ["科目编码", "科目名称", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方",
                 "备注", "备注"]),
            (2, ["1001", "库存现金", "5000.00", "0", "0", "0", "5000.00", "0", "甲", "乙"]),
        ]
        result = analyse_balances(rows, make_mapping())
        self.assertEqual(result.balances[0]["extras"], {"备注 [I]": "甲", "备注 [J]": "乙"})
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            write_outputs(result, out, source_file="x.xlsx")
            with (out / "balances.csv").open(encoding="utf-8-sig") as handle:
                csv_rows = list(csv.DictReader(handle))
            self.assertEqual(json.loads(csv_rows[0]["extras"]), {"备注 [I]": "甲", "备注 [J]": "乙"})
            rows_json = json.loads((out / "balances.json").read_text(encoding="utf-8"))
            self.assertEqual(rows_json[0]["extras"], {"备注 [I]": "甲", "备注 [J]": "乙"})


class CliTest(unittest.TestCase):
    def _write_xlsx(self, path, rows):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "科目余额表"
        ws.append(["示例科技有限公司 2026年7月 科目余额表"])
        ws.append(["科目编码", "科目名称", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方"])
        for row in rows:
            ws.append(row)
        wb.save(path)

    def test_clean_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "科目余额表.xlsx"
            self._write_xlsx(xlsx, ROWS)
            mapping = make_mapping(data_start_row=3)
            mp = root / "mapping.json"
            mp.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            out = root / "balance-out"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main([str(xlsx), "--mapping", str(mp), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertIn("balance-standard:", buf.getvalue())
            self.assertTrue((out / "balances.csv").exists())

    def test_reconcile_requires_ledger_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "科目余额表.xlsx"
            self._write_xlsx(xlsx, ROWS)
            mapping = make_mapping(data_start_row=3)
            mp = root / "mapping.json"
            mp.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main([str(xlsx), "--mapping", str(mp), "--out", str(root / "out"), "--ledger-out", str(root / "nope")])
            self.assertEqual(code, 2)
            self.assertIn("subject_summary.csv", err.getvalue())

    def test_corrupt_xlsx_exit_two(self):
        """坏文件（不是 zip / 不是真 xlsx）要友好报错退出 2，不能 traceback。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "坏文件.xlsx"
            xlsx.write_bytes(b"this is not a zip file")
            mp = root / "mapping.json"
            mp.write_text(json.dumps(make_mapping(data_start_row=3), ensure_ascii=False), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main([str(xlsx), "--mapping", str(mp), "--out", str(root / "out")])
            self.assertEqual(code, 2)
            self.assertIn("读不了 xlsx 文件", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
