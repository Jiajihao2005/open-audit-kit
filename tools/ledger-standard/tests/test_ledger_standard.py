import contextlib
import csv
import io
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from ledger_standard.cli import main
from ledger_standard.core import (
    MappingError,
    analyse,
    parse_amount,
    parse_date,
    split_voucher,
    validate_mapping,
    write_outputs,
)


def make_mapping(**overrides):
    mapping = {
        "version": 1,
        "company": "示例科技有限公司",
        "sheet": "序时账",
        "data_start_row": 2,
        "columns": {
            "date": "B",
            "voucher": "D",
            "voucher_type": "C",
            "summary": "E",
            "account_code": "F",
            "account_name": "G",
            "debit": "H",
            "credit": "I",
            "aux": {"往来单位": "J", "部门": "K"},
        },
        "skip_rows_if_contains": ["合计", "本年累计"],
    }
    mapping.update(overrides)
    return mapping


def mkrow(date, vtype, vno, summary, code, name, debit, credit, party="", dept=""):
    return ["", date, vtype, vno, summary, code, name, debit, credit, party, dept]


CLEAN_ROWS = [
    (2, mkrow("2026-07-02", "记", "001", "收到货款", "1002", "银行存款", "1000", "0", "示例客户", "")),
    (3, mkrow("2026-07-02", "记", "001", "收到货款", "6001", "主营业务收入", "0", "1000", "示例客户", "")),
    (4, mkrow("2026-07-05", "记", "002", "购买办公用品", "660201", "管理费用—办公费", "200", "0", "示例文具店", "行政部")),
    (5, mkrow("2026-07-05", "记", "002", "购买办公用品", "1002", "银行存款", "0", "200", "示例文具店", "行政部")),
]


class ParseTest(unittest.TestCase):
    def test_amount_variants(self):
        self.assertEqual(parse_amount("1,234.56")[0], Decimal("1234.56"))
        self.assertEqual(parse_amount("(1,000.00)")[0], Decimal("-1000.00"))
        self.assertEqual(parse_amount("￥1，234.56")[0], Decimal("1234.56"))
        self.assertEqual(parse_amount("-")[0], Decimal("0.00"))
        self.assertEqual(parse_amount("")[0], Decimal("0.00"))
        self.assertEqual(parse_amount(None)[0], Decimal("0.00"))
        self.assertEqual(parse_amount("１２３.４５")[0], Decimal("123.45"))
        self.assertIsNotNone(parse_amount("abc")[1])

    def test_date_variants(self):
        self.assertEqual(parse_date("2026-07-31")[0], "2026-07-31")
        self.assertEqual(parse_date("2026/7/1")[0], "2026-07-01")
        self.assertEqual(parse_date("2026年7月1日")[0], "2026-07-01")
        self.assertEqual(parse_date("20260701")[0], "2026-07-01")
        self.assertIsNotNone(parse_date("2026-13-01")[1])
        self.assertIsNotNone(parse_date("")[1])

    def test_voucher_split(self):
        self.assertEqual(split_voucher("记-012"), ("记", 12))
        self.assertEqual(split_voucher("记012"), ("记", 12))
        self.assertEqual(split_voucher("12"), ("", 12))
        self.assertEqual(split_voucher("记", "记"), ("记", None))


class MappingTest(unittest.TestCase):
    def test_clean_mapping_valid(self):
        validate_mapping(make_mapping())

    def test_missing_date_column(self):
        mapping = make_mapping()
        del mapping["columns"]["date"]
        with self.assertRaises(MappingError):
            validate_mapping(mapping)

    def test_missing_account_columns(self):
        mapping = make_mapping()
        del mapping["columns"]["account_code"]
        del mapping["columns"]["account_name"]
        with self.assertRaises(MappingError):
            validate_mapping(mapping)

    def test_bad_column_letter(self):
        mapping = make_mapping()
        mapping["columns"]["debit"] = "999"
        with self.assertRaises(MappingError):
            validate_mapping(mapping)

    def test_bad_scope(self):
        with self.assertRaises(MappingError):
            validate_mapping(make_mapping(scope="whatever"))


class AnalyseTest(unittest.TestCase):
    def test_clean_ledger(self):
        result = analyse(CLEAN_ROWS, make_mapping(), source_file="x.xlsx", source_sheet="序时账")
        self.assertEqual(result.stats["entries"], 4)
        self.assertEqual(result.stats["vouchers"], 2)
        self.assertEqual(result.stats["accounts"], 3)
        self.assertEqual({i["rule"] for i in result.issues}, {"GAP-001", "GAP-002"})
        self.assertTrue(all(v["balanced"] for v in result.vouchers))
        self.assertEqual([e["line"] for e in result.entries], [1, 2, 1, 2])

    def test_summary_totals(self):
        result = analyse(CLEAN_ROWS, make_mapping())
        by_code = {row["account_code"]: row for row in result.summary}
        self.assertEqual(by_code["1002"]["debit_total"], "1000.00")
        self.assertEqual(by_code["1002"]["credit_total"], "200.00")
        self.assertEqual(by_code["1002"]["lines"], 2)
        self.assertEqual(by_code["6001"]["credit_total"], "1000.00")
        self.assertEqual(by_code["660201"]["debit_total"], "200.00")

    def test_unbalanced_voucher_and_gap(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-08", "记", "004", "支付咨询费", "660202", "管理费用—咨询费", "500", "0", "示例咨询公司", "")),
            (7, mkrow("2026-07-08", "记", "004", "支付咨询费", "1002", "银行存款", "0", "400", "示例咨询公司", "")),
        ]
        result = analyse(rows, make_mapping())
        rules = [i["rule"] for i in result.issues]
        self.assertIn("DQ-005", rules)
        self.assertIn("DQ-010", rules)
        unbalanced = [v for v in result.vouchers if not v["balanced"]]
        self.assertEqual(len(unbalanced), 1)
        self.assertEqual(unbalanced[0]["voucher"], "记-004")
        self.assertEqual(result.stats["issues"]["high"], 1)
        gap = next(i for i in result.issues if i["rule"] == "DQ-010")
        self.assertIn("3", gap["detail"])

    def test_skip_keyword_row_excluded_not_silent(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-31", "", "", "合计", "", "", "1200", "1200", "", "")),
        ]
        result = analyse(rows, make_mapping())
        self.assertEqual(result.stats["excluded_rows"], 1)
        self.assertEqual(result.excluded[0]["keyword"], "合计")
        self.assertEqual(result.stats["entries"], 4)

    def test_invalid_amount_and_date_flagged(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "003", "坏行", "660202", "管理费用", "abc", "0", "", "")),
            (7, mkrow("2026-13-01", "记", "003", "坏行", "660202", "管理费用", "50", "0", "", "")),
        ]
        result = analyse(rows, make_mapping())
        rules = [i["rule"] for i in result.issues]
        self.assertIn("DQ-002", rules)
        self.assertIn("DQ-001", rules)
        self.assertEqual(result.stats["invalid_rows"], 2)
        self.assertEqual(result.stats["entries"], 4)
        self.assertEqual(len(result.vouchers), 2)
        # 003 有无效行，不能算出一张“平”的凭证
        self.assertNotIn("记-003", [v["voucher"] for v in result.vouchers])

    def test_missing_voucher_and_missing_account(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "", "无凭证号", "660202", "管理费用", "50", "0", "", "")),
        ]
        result = analyse(rows, make_mapping())
        self.assertIn("DQ-003", [i["rule"] for i in result.issues])

        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "003", "无科目", "", "", "50", "0", "", "")),
        ]
        result = analyse(rows, make_mapping())
        self.assertIn("DQ-007", [i["rule"] for i in result.issues])

    def test_both_sides_and_zero_amount(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "003", "两边都填", "660202", "管理费用", "100", "100", "", "")),
            (7, mkrow("2026-07-09", "记", "003", "两边都空", "1002", "银行存款", "0", "0", "", "")),
        ]
        result = analyse(rows, make_mapping())
        rules = [i["rule"] for i in result.issues]
        self.assertIn("DQ-004", rules)
        self.assertIn("DQ-009", rules)

    def test_missing_summary_and_date_mismatch(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "003", "", "660202", "管理费用", "100", "0", "", "")),
            (7, mkrow("2026-07-10", "记", "003", "跨日", "1002", "银行存款", "0", "100", "", "")),
        ]
        result = analyse(rows, make_mapping())
        rules = [i["rule"] for i in result.issues]
        self.assertIn("DQ-008", rules)
        self.assertIn("DQ-006", rules)

    def test_issue_ids_and_stats(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-08", "记", "004", "支付咨询费", "660202", "管理费用—咨询费", "500", "0", "", "")),
            (7, mkrow("2026-07-08", "记", "004", "支付咨询费", "1002", "银行存款", "0", "400", "", "")),
        ]
        result = analyse(rows, make_mapping())
        self.assertTrue(all(issue["id"].startswith("ISS-") for issue in result.issues))
        self.assertEqual(result.stats["issues_total"], len(result.issues))
        self.assertEqual(result.period_summary[0]["period"], "2026-07")
        self.assertGreater(result.period_summary[0]["issues_high"], 0)
        self.assertIn("data_quality", {i["category"] for i in result.issues})

    def test_company_column_splits_companies(self):
        rows = []
        for i, (idx, row) in enumerate(CLEAN_ROWS):
            r = list(row)
            r[0] = "公司甲" if i < 2 else "公司乙"
            rows.append((idx, r))
        mapping = make_mapping()
        mapping["columns"]["company_column"] = "A"
        result = analyse(rows, mapping)
        self.assertEqual({e["company"] for e in result.entries}, {"公司甲", "公司乙"})
        self.assertEqual(len(result.vouchers), 2)
        self.assertEqual(len(result.summary), 4)  # (company, code) 各自一组
        companies_in_summary = {row["company"] for row in result.summary}
        self.assertEqual(companies_in_summary, {"公司甲", "公司乙"})

    def test_account_detail_scope_skips_voucher_checks(self):
        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-08", "记", "004", "支付咨询费", "660202", "管理费用—咨询费", "500", "0", "", "")),
            (7, mkrow("2026-07-08", "记", "004", "支付咨询费", "1002", "银行存款", "0", "400", "", "")),
        ]
        full = analyse(rows, make_mapping())
        self.assertIn("DQ-005", [i["rule"] for i in full.issues])
        self.assertIn("DQ-010", [i["rule"] for i in full.issues])

        detail = analyse(rows, make_mapping(scope="account_detail"))
        rules = [i["rule"] for i in detail.issues]
        self.assertNotIn("DQ-005", rules)
        self.assertNotIn("DQ-010", rules)
        self.assertNotIn("DQ-011", rules)
        self.assertEqual(detail.stats["scope"], "account_detail")

    def test_stable_keys_do_not_change_on_rerun(self):
        a = analyse(CLEAN_ROWS, make_mapping())
        b = analyse(CLEAN_ROWS, make_mapping())
        keys_a = [entry["entry_key"] for entry in a.entries]
        keys_b = [entry["entry_key"] for entry in b.entries]
        self.assertEqual(keys_a, keys_b)
        self.assertTrue(all(k.startswith("ek_") for k in keys_a))
        self.assertEqual(len(keys_a), len(set(keys_a)))
        issue_keys = [issue["issue_key"] for issue in a.issues]
        self.assertEqual(len(issue_keys), len(set(issue_keys)))
        self.assertTrue(all(k.startswith("ik_") for k in issue_keys))

        rows = list(CLEAN_ROWS) + [
            (6, mkrow("2026-07-09", "记", "005", "新增一张", "660202", "管理费用—咨询费", "10", "0", "", "")),
            (7, mkrow("2026-07-09", "记", "005", "新增一张", "1002", "银行存款", "0", "10", "", "")),
        ]
        c = analyse(rows, make_mapping())
        self.assertTrue(set(keys_a) <= {entry["entry_key"] for entry in c.entries})


class OutputTest(unittest.TestCase):
    def test_write_outputs(self):
        result = analyse(CLEAN_ROWS, make_mapping(), source_file="x.xlsx", source_sheet="序时账")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            write_outputs(result, out, source_file="x.xlsx")
            for name in (
                "standard_entries.csv",
                "vouchers.json",
                "subject_summary.csv",
                "issues.csv",
                "issues.json",
                "period_summary.csv",
                "excluded_rows.csv",
                "run.json",
            ):
                self.assertTrue((out / name).exists(), name)

            with (out / "standard_entries.csv").open(encoding="utf-8-sig") as handle:
                entries = list(csv.DictReader(handle))
            self.assertEqual(len(entries), 4)
            self.assertEqual(entries[0]["entry_id"], "E000001")
            self.assertTrue(entries[0]["entry_key"].startswith("ek_"))
            self.assertEqual(entries[0]["src_row"], "2")
            self.assertEqual(entries[0]["aux"], json.dumps({"往来单位": "示例客户"}, ensure_ascii=False))

            issues = json.loads((out / "issues.json").read_text(encoding="utf-8"))
            self.assertEqual(issues[0]["location"]["sheet"], "序时账")
            self.assertIn("row", json.dumps(issues).lower())


class ExtrasTest(unittest.TestCase):
    """兜底层 extras：没映射到的列原样存进 extras，不丢、不硬解释。"""

    def test_unmapped_columns_go_to_extras(self):
        rows = [
            (1, ["示例科技有限公司 序时账"]),
            (2, ["序号", "日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额",
                 "往来单位", "部门", "备注", "项目"]),
            (3, ["1", "2026-07-02", "记", "001", "收到货款", "1002", "银行存款", "1000", "0", "示例客户", "",
                 "银行回单", "A项目"]),
            (4, ["2", "2026-07-02", "记", "001", "收到货款", "6001", "主营业务收入", "0", "1000", "示例客户", "", "", ""]),
        ]
        result = analyse(rows, make_mapping(data_start_row=3))
        first, second = result.entries
        self.assertEqual(first["extras"], {"序号": "1", "备注": "银行回单", "项目": "A项目"})
        self.assertEqual(second["extras"], {"序号": "2"})
        # 已映射的列（含 aux）不进 extras
        self.assertNotIn("往来单位", first["extras"])
        # vouchers.json 里的分录也带着 extras
        self.assertEqual(result.vouchers[0]["entries"][0]["extras"]["备注"], "银行回单")

    def test_duplicate_header_and_headerless_column(self):
        rows = [
            (1, ["备注", "日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额",
                 "往来单位", "部门", "备注"]),
            (2, ["甲", "2026-07-02", "记", "001", "收款", "1002", "银行存款", "1000", "0", "客户", "", "乙"]),
        ]
        result = analyse(rows, make_mapping(data_start_row=2))
        self.assertEqual(result.entries[0]["extras"], {"备注 [A]": "甲", "备注 [L]": "乙"})
        # 表头是空的、但映射外有数据 → key 用列字母
        rows2 = [
            (1, ["", "日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额",
                 "往来单位", "部门", ""]),
            (2, ["无表头", "2026-07-02", "记", "001", "收款", "1002", "银行存款", "1000", "0", "客户", "", "备注值"]),
        ]
        result2 = analyse(rows2, make_mapping(data_start_row=2))
        self.assertEqual(result2.entries[0]["extras"], {"A": "无表头", "L": "备注值"})

    def test_extras_written_to_csv_and_json(self):
        rows = [
            (1, ["序号", "日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额",
                 "往来单位", "部门", "备注"]),
            (2, ["7", "2026-07-02", "记", "001", "收款", "1002", "银行存款", "1000", "0", "客户", "", "回单号 123"]),
        ]
        result = analyse(rows, make_mapping(data_start_row=2), source_file="x.xlsx", source_sheet="序时账")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            write_outputs(result, out, source_file="x.xlsx")
            with (out / "standard_entries.csv").open(encoding="utf-8-sig") as handle:
                entries = list(csv.DictReader(handle))
            self.assertEqual(json.loads(entries[0]["extras"]), {"序号": "7", "备注": "回单号 123"})
            vouchers = json.loads((out / "vouchers.json").read_text(encoding="utf-8"))
            self.assertEqual(vouchers[0]["entries"][0]["extras"], {"序号": "7", "备注": "回单号 123"})

    def test_no_unmapped_columns_means_empty_extras(self):
        rows = [
            (1, ["日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额"]),
            (2, ["2026-07-02", "记", "001", "收款", "1002", "银行存款", "1000", "0"]),
        ]
        mapping = {
            "version": 1, "sheet": "序时账", "data_start_row": 2,
            "columns": {"date": "A", "voucher_type": "B", "voucher": "C", "summary": "D",
                        "account_code": "E", "account_name": "F", "debit": "G", "credit": "H"},
        }
        result = analyse(rows, mapping)
        self.assertEqual(result.entries[0]["extras"], {})


class CliTest(unittest.TestCase):
    def _write_xlsx(self, path, rows):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "序时账"
        sheet.append(["示例科技有限公司 2026年7月 序时账"])
        sheet.append(["序号", "日期", "凭证类型", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额", "往来单位", "部门"])
        for row in rows:
            sheet.append(row)
        workbook.save(path)

    def test_end_to_end_with_problems(self):
        rows = [list(r) for _, r in CLEAN_ROWS] + [
            mkrow("2026-07-08", "记", "004", "支付咨询费", "660202", "管理费用—咨询费", "500", "0", "", ""),
            mkrow("2026-07-08", "记", "004", "支付咨询费", "1002", "银行存款", "0", "400", "", ""),
            mkrow("2026-07-31", "", "", "合计", "", "", "1700", "1600", "", ""),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "序时账.xlsx"
            self._write_xlsx(xlsx, rows)
            mapping = make_mapping(data_start_row=3)
            mapping_path = root / "mapping.json"
            mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            out = root / "out"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main([str(xlsx), "--mapping", str(mapping_path), "--out", str(out)])
            self.assertEqual(code, 1)
            self.assertIn("ledger-standard:", buf.getvalue())
            issues = json.loads((out / "issues.json").read_text(encoding="utf-8"))
            rules = [issue["rule"] for issue in issues]
            self.assertIn("DQ-005", rules)
            self.assertIn("DQ-010", rules)
            # 合计行被跳过但留了记录
            with (out / "excluded_rows.csv").open(encoding="utf-8-sig") as handle:
                excluded = list(csv.DictReader(handle))
            self.assertEqual(excluded[0]["keyword"], "合计")

    def test_clean_exit_code_zero(self):
        rows = [list(r) for _, r in CLEAN_ROWS]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "序时账.xlsx"
            self._write_xlsx(xlsx, rows)
            mapping = make_mapping(data_start_row=3)
            mapping_path = root / "mapping.json"
            mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main([str(xlsx), "--mapping", str(mapping_path), "--out", str(root / "out")])
            self.assertEqual(code, 0)

    def test_missing_sheet_exit_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "序时账.xlsx"
            self._write_xlsx(xlsx, [list(r) for _, r in CLEAN_ROWS])
            mapping = make_mapping(data_start_row=3, sheet="不存在的sheet")
            mapping_path = root / "mapping.json"
            mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main([str(xlsx), "--mapping", str(mapping_path), "--out", str(root / "out")])
            self.assertEqual(code, 2)
            self.assertIn("找不到 sheet", err.getvalue())

    def test_corrupt_xlsx_exit_two(self):
        """坏文件（不是 zip / 不是真 xlsx）要友好报错退出 2，不能 traceback。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "坏文件.xlsx"
            xlsx.write_bytes(b"this is not a zip file")
            mapping_path = root / "mapping.json"
            mapping_path.write_text(json.dumps(make_mapping(), ensure_ascii=False), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main([str(xlsx), "--mapping", str(mapping_path), "--out", str(root / "out")])
            self.assertEqual(code, 2)
            self.assertIn("读不了 xlsx 文件", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
