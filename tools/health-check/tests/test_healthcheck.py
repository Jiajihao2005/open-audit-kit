import tempfile
import unittest
from pathlib import Path

from shenji_store import Store

from shenji_healthcheck.checks import (
    hc01_opening_continuity,
    hc02_voucher_balance,
    hc03_trial_balance,
    hc04_ledger_balance_reconcile,
    hc05_balance_equation,
    hc06_coverage,
)
from shenji_healthcheck.core import (
    GATE_BLOCKED,
    GATE_NEED_CONFIRM,
    GATE_PASSED,
    run_health_check,
)
from shenji_healthcheck.ingest import create_package_version, ingest_balances, ingest_ledger

COMPANY = "示例科技有限公司"

LEDGER_MAPPING = {
    "version": 1, "company": COMPANY, "sheet": "序时账", "data_start_row": 2,
    "columns": {
        "date": "A", "voucher_type": "B", "voucher": "C", "summary": "D",
        "account_code": "E", "account_name": "F", "debit": "G", "credit": "H",
    },
}

BALANCE_MAPPING = {
    "version": 1, "company": COMPANY, "period": "2026-07", "sheet": "科目余额表", "data_start_row": 2,
    "columns": {
        "account_code": "A", "account_name": "B",
        "opening_debit": "C", "opening_credit": "D",
        "debit": "E", "credit": "F",
        "ending_debit": "G", "ending_credit": "H",
    },
}


def lrow(date, vtype, vno, summary, code, name, debit, credit):
    return [date, vtype, vno, summary, code, name, debit, credit]


def brow(code, name, od, oc, debit, credit, ed, ec):
    return [code, name, od, oc, debit, credit, ed, ec]


def numbered_ledger(rows, start=2):
    return [(start + i, list(r)) for i, r in enumerate(rows)]


def numbered_balance(rows, start=2):
    return [(start + i, list(r)) for i, r in enumerate(rows)]


# 一个干净的 2026-07 序时账：记-001 收货款 5000（1002 借 / 6001 贷），借贷平衡。
CLEAN_LEDGER_ROWS = [
    lrow("2026-07-02", "记", "001", "收到货款", "1002", "银行存款", "5000.00", "0.00"),
    lrow("2026-07-02", "记", "001", "收到货款", "6001", "主营业务收入", "0.00", "5000.00"),
]

# 干净的 2026-06（上期）余额表：无发生额，期初=期末，试算平衡。
CLEAN_BALANCE_ROWS_06 = [
    brow("1001", "库存现金", "1000.00", "0.00", "0.00", "0.00", "1000.00", "0.00"),
    brow("1002", "银行存款", "9000.00", "0.00", "0.00", "0.00", "9000.00", "0.00"),
    brow("4001", "实收资本", "0.00", "10000.00", "0.00", "0.00", "0.00", "10000.00"),
]

# 干净的 2026-07 余额表：期初衔接 06，本期 1002 借 5000 / 6001 贷 5000，等式与试算都平。
CLEAN_BALANCE_ROWS_07 = [
    brow("1001", "库存现金", "1000.00", "0.00", "0.00", "0.00", "1000.00", "0.00"),
    brow("1002", "银行存款", "9000.00", "0.00", "5000.00", "0.00", "14000.00", "0.00"),
    brow("4001", "实收资本", "0.00", "10000.00", "0.00", "0.00", "0.00", "10000.00"),
    brow("6001", "主营业务收入", "0.00", "0.00", "0.00", "5000.00", "0.00", "5000.00"),
]

# 一张借贷不平的凭证（HC-02 fail）。
BAD_LEDGER_ROWS = [
    lrow("2026-07-20", "记", "002", "支付服务费", "6602", "管理费用", "2000.00", "0.00"),
    lrow("2026-07-20", "记", "002", "支付服务费", "1002", "银行存款", "0.00", "1800.00"),
]


def bal(code, name, od, oc, pd_, pc, cd, cc, period="2026-07", company=COMPANY):
    return {
        "company": company, "period": period,
        "account_code": code, "account_name": name,
        "opening_debit": od, "opening_credit": oc,
        "period_debit": pd_, "period_credit": pc,
        "closing_debit": cd, "closing_credit": cc,
    }


def entry(company, period, voucher, code, name, debit, credit, src_row, line=1):
    return {
        "company": company, "period": period, "voucher": voucher,
        "account_code": code, "account_name": name,
        "debit": debit, "credit": credit, "src_row": src_row, "line": line,
    }


class CheckFunctionTest(unittest.TestCase):
    def test_hc01_skip_no_prev(self):
        balances = [bal("1002", "银行存款", "0.00", "0.00", "0.00", "0.00", "1000.00", "0.00")]
        r = hc01_opening_continuity(balances, "2026-07", "2026-07", COMPANY)
        self.assertEqual(r.status, "skip")
        self.assertTrue(any("上期" in g for g in r.gaps))

    def test_hc01_fail_mismatch(self):
        balances = [
            bal("1002", "银行存款", "0.00", "0.00", "0.00", "0.00", "1000.00", "0.00", period="2026-06"),
            bal("1002", "银行存款", "999.00", "0.00", "0.00", "0.00", "999.00", "0.00", period="2026-07"),
        ]
        r = hc01_opening_continuity(balances, "2026-07", "2026-07", COMPANY)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.severity, "high")
        self.assertEqual(r.issues[0]["rule_code"], "HC-01")

    def test_hc02_fail_unbalanced(self):
        entries = [
            entry(COMPANY, "2026-07", "记-001", "1002", "银行存款", "5000.00", "0.00", 2),
            entry(COMPANY, "2026-07", "记-001", "6001", "主营业务收入", "0.00", "4000.00", 3),
        ]
        r = hc02_voucher_balance(entries)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.severity, "high")
        self.assertEqual(r.issues[0]["rule_code"], "HC-02")
        self.assertEqual(r.issues[0]["location"]["rows"], [2, 3])

    def test_hc03_fail_trial_balance(self):
        balances = [
            bal("1001", "库存现金", "1000.00", "0.00", "0.00", "0.00", "1000.00", "0.00"),
            bal("4001", "实收资本", "0.00", "999.00", "0.00", "0.00", "0.00", "999.00"),
        ]
        r = hc03_trial_balance(balances)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.severity, "high")
        self.assertEqual(r.issues[0]["rule_code"], "HC-03")

    def test_hc04_fail_mismatch(self):
        entries = [
            entry(COMPANY, "2026-07", "记-001", "1002", "银行存款", "5000.00", "0.00", 2),
            entry(COMPANY, "2026-07", "记-001", "6001", "主营业务收入", "0.00", "5000.00", 3),
        ]
        balances = [
            bal("1002", "银行存款", "0.00", "0.00", "4999.00", "0.00", "0.00", "0.00"),
            bal("6001", "主营业务收入", "0.00", "0.00", "0.00", "5000.00", "0.00", "0.00"),
        ]
        r = hc04_ledger_balance_reconcile(entries, balances)
        self.assertEqual(r.status, "fail")
        mismatch = [i for i in r.issues if "不一致" in i["title"]]
        self.assertEqual(mismatch[0]["severity"], "high")
        self.assertEqual(mismatch[0]["rule_code"], "HC-04")

    def test_hc05_fail_equation(self):
        balances = [bal("1002", "银行存款", "1000.00", "0.00", "5000.00", "0.00", "6001.00", "0.00")]
        r = hc05_balance_equation(balances)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.severity, "high")
        self.assertEqual(r.issues[0]["rule_code"], "HC-05")

    def test_hc06_fail_missing(self):
        coverage = [
            {"company": COMPANY, "period": "2026-07", "ledger_batch_id": "b1", "balance_batch_id": "b2", "coverage_status": "完整"},
        ]
        r = hc06_coverage(coverage, "2026-07", "2026-08", COMPANY)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.severity, "medium")
        self.assertEqual(r.issues[0]["rule_code"], "HC-06")


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demo.sqlite"
        self.s = Store.open(self.path)

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def _batch(self, fname, sha, btype):
        return self.s.create_batch(file_name=fname, file_sha256=sha, batch_type=btype)

    def test_ingest_writes_store(self):
        self.s.ensure_project(company=COMPANY, period_start="2026-07", period_end="2026-07")
        lb = self._batch("序时账.xlsx", "sha-ledger", "序时账")
        r1 = ingest_ledger(self.s, numbered_ledger(CLEAN_LEDGER_ROWS), LEDGER_MAPPING, lb, source_file="序时账.xlsx")
        self.assertEqual(len(r1.entries), 2)
        self.assertEqual(len(r1.vouchers), 1)

        b06 = self._batch("余额表06.xlsx", "sha-bal06", "余额表")
        ingest_balances(self.s, numbered_balance(CLEAN_BALANCE_ROWS_06), {**BALANCE_MAPPING, "period": "2026-06"}, b06, source_file="余额表06.xlsx", ledger_entries=r1.entries)
        b07 = self._batch("余额表07.xlsx", "sha-bal07", "余额表")
        ingest_balances(self.s, numbered_balance(CLEAN_BALANCE_ROWS_07), BALANCE_MAPPING, b07, source_file="余额表07.xlsx", ledger_entries=r1.entries)

        # D-02：一次整包（ledger + 两月 balance）合成一个快照版本
        create_package_version(self.s, [lb, b06, b07])

        # 事实表落库
        entries = self.s.entries_at_current()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["debit"], "5000.00")
        vouchers = self.s.vouchers_at_current()
        self.assertEqual(len(vouchers), 1)
        self.assertEqual(vouchers[0]["voucher_no"], "记-001")
        self.assertEqual(vouchers[0]["debit_total"], "5000.00")

        balances = self.s.balances_at_current()
        self.assertEqual(len(balances), 7)  # 3 + 4
        by_key = {(b["account_code"], b["period"]): b for b in balances}
        self.assertEqual(by_key[("1002", "2026-07")]["period_debit"], "5000.00")
        self.assertEqual(by_key[("1002", "2026-07")]["closing_debit"], "14000.00")
        # 余额表字段重命名映射：debit→period_debit、ending_debit→closing_debit
        self.assertEqual(by_key[("1001", "2026-06")]["period_debit"], "0.00")

        # issues 落库（ledger 至少带 GAP 缺口 issue）
        sources = {i["source"] for i in self.s.list_issues()}
        self.assertIn("ledger-standard", sources)

        # GAP-002「未与科目余额表勾稽」已随余额表导入被置 resolved（不删事实）
        gap002 = [i for i in self.s.list_issues() if i["rule_code"] == "GAP-002"]
        self.assertTrue(gap002)
        self.assertTrue(all(i["status"] == "resolved" for i in gap002))

        # period_coverage 落库
        coverage = {pc["period"]: pc for pc in self.s.period_coverage()}
        self.assertEqual(coverage["2026-07"]["coverage_status"], "完整")
        self.assertEqual(coverage["2026-06"]["coverage_status"], "部分")

        # 版本指针已建
        self.assertIsNotNone(self.s.current_version())


class HealthCheckIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demo.sqlite"
        self.s = Store.open(self.path)

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def _ingest_package(self, ledger_rows=CLEAN_LEDGER_ROWS, period_start="2026-07", period_end="2026-07", with_prev=True):
        self.s.ensure_project(company=COMPANY, period_start=period_start, period_end=period_end)
        lb = self.s.create_batch(file_name="序时账.xlsx", file_sha256="sha-ledger", batch_type="序时账")
        r1 = ingest_ledger(self.s, numbered_ledger(ledger_rows), LEDGER_MAPPING, lb, source_file="序时账.xlsx")
        batch_ids = [lb]
        if with_prev:
            b06 = self.s.create_batch(file_name="余额表06.xlsx", file_sha256="sha-bal06", batch_type="余额表")
            ingest_balances(self.s, numbered_balance(CLEAN_BALANCE_ROWS_06), {**BALANCE_MAPPING, "period": "2026-06"}, b06, source_file="余额表06.xlsx", ledger_entries=r1.entries)
            batch_ids.append(b06)
        b07 = self.s.create_batch(file_name="余额表07.xlsx", file_sha256="sha-bal07", batch_type="余额表")
        ingest_balances(self.s, numbered_balance(CLEAN_BALANCE_ROWS_07), BALANCE_MAPPING, b07, source_file="余额表07.xlsx", ledger_entries=r1.entries)
        batch_ids.append(b07)
        # D-02：一次整包合成一个快照版本，当前视图只看这一包
        return create_package_version(self.s, batch_ids)

    def test_gate_passed_clean(self):
        self._ingest_package()
        report = run_health_check(self.s)
        self.assertEqual(report["gate"], GATE_PASSED)
        self.assertTrue(all(c["status"] == "pass" for c in report["checks"]))
        self.assertEqual(self.s.get_gate_status()["status"], GATE_PASSED)

    def test_gate_blocked_on_high(self):
        self._ingest_package()
        # D-02：重传整包替换（坏序时账替换好序时账），当前视图只看最新包
        self._ingest_package(ledger_rows=BAD_LEDGER_ROWS)
        report = run_health_check(self.s)
        self.assertEqual(report["gate"], GATE_BLOCKED)
        hc02 = next(c for c in report["checks"] if c["code"] == "HC-02")
        self.assertEqual(hc02["status"], "fail")
        self.assertEqual(self.s.get_gate_status()["status"], GATE_BLOCKED)

    def test_gate_need_confirm_medium_only(self):
        # 审计期延长一个月，08 无覆盖 → 仅 HC-06 medium fail
        self._ingest_package(period_start="2026-07", period_end="2026-08", with_prev=True)
        report = run_health_check(self.s)
        self.assertEqual(report["gate"], GATE_NEED_CONFIRM)
        hc06 = next(c for c in report["checks"] if c["code"] == "HC-06")
        self.assertEqual(hc06["status"], "fail")
        self.assertEqual(hc06["severity"], "medium")
        others = [c for c in report["checks"] if c["code"] != "HC-06"]
        self.assertTrue(all(c["status"] == "pass" for c in others))

    def test_reupload_replaces_not_accumulates(self):
        # D-02 / QA#1：重传修复后，当前视图只看到最新包，不再累加旧包
        self._ingest_package(ledger_rows=BAD_LEDGER_ROWS)
        self.assertEqual(len(self.s.entries_at_current()), 2)  # 坏账 2 条
        self._ingest_package(ledger_rows=CLEAN_LEDGER_ROWS)
        entries = self.s.entries_at_current()
        self.assertEqual(len(entries), 2)  # 只有好账的 2 条，不是 4 条
        balances = self.s.balances_at_current()
        self.assertEqual(len(balances), 7)  # 只有最新一包 7 行，不是 14 行
        report = run_health_check(self.s)
        self.assertEqual(report["gate"], GATE_PASSED)

    def test_idempotent_sync_and_resolve(self):
        self._ingest_package()
        good_version = self.s.current_version()
        # 重传整包：坏序时账替换 → HC 出现 fail
        self._ingest_package(ledger_rows=BAD_LEDGER_ROWS)
        r1 = run_health_check(self.s)
        self.assertEqual(r1["gate"], GATE_BLOCKED)
        n_issues = r1["sync"]["inserted"] + r1["sync"]["kept"] + r1["sync"]["reopened"]
        self.assertGreater(n_issues, 0)
        keys_first = {i["issue_key"] for i in self.s.list_issues(source="health-check")}

        # 同数据重跑 → 不重复
        r2 = run_health_check(self.s)
        self.assertEqual(r2["sync"]["inserted"], 0)
        self.assertEqual(r2["sync"]["kept"], n_issues)
        keys_second = {i["issue_key"] for i in self.s.list_issues(source="health-check")}
        self.assertEqual(keys_first, keys_second)
        self.assertTrue(all(i["status"] == "open" for i in self.s.list_issues(source="health-check")))

        # 回滚到好版本 → 重跑 → 旧 issue 转 resolved
        self.s.rollback_to(good_version, note="撤销坏凭证")
        r3 = run_health_check(self.s)
        self.assertEqual(r3["gate"], GATE_PASSED)
        self.assertGreaterEqual(r3["sync"]["resolved"], 1)
        self.assertTrue(all(i["status"] == "resolved" for i in self.s.list_issues(source="health-check")))


if __name__ == "__main__":
    unittest.main()
