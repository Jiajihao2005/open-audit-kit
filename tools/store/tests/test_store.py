import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from shenji_store import Store, StoreError, normalize_amount


def make_entry(**over):
    e = {
        "entry_key": "ek_abcdef123456",
        "company": "示例科技",
        "period": "2026-07",
        "date": "2026-07-01",
        "voucher": "记-001",
        "line": 1,
        "summary": "收到现金",
        "account_code": "1001",
        "account_name": "库存现金",
        "debit": "100.00",
        "credit": "0.00",
        "aux": {"往来单位": "A公司"},
        "src_file": "序时账.xlsx",
        "src_sheet": "序时账",
        "src_row": 3,
    }
    e.update(over)
    return e


class AmountTest(unittest.TestCase):
    def test_accepts_valid(self):
        self.assertEqual(normalize_amount("12.34"), "12.34")
        self.assertEqual(normalize_amount(5), "5.00")
        self.assertEqual(normalize_amount(Decimal("7.5")), "7.50")
        self.assertEqual(normalize_amount("-0.50"), "-0.50")

    def test_rejects_float(self):
        with self.assertRaises(StoreError):
            normalize_amount(1.5)

    def test_rejects_bad_string(self):
        with self.assertRaises(StoreError):
            normalize_amount("12.5")


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demo.sqlite"
        self.s = Store.open(self.path)

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def _import(self, period="2026-07", key="ek_abcdef123456", **kw):
        return self.s.import_entries(
            client="示例科技",
            period=period,
            entries=[make_entry(period=period, entry_key=key)],
            source_file="账.xlsx",
            source_sha256="abc",
            **kw,
        )

    def _tables(self):
        return {r["name"] for r in self.s.query("SELECT name FROM sqlite_master WHERE type='table'")}

    def _columns(self, table):
        return {r["name"] for r in self.s.query("PRAGMA table_info(%s)" % table)}

    # ---- schema ----

    def test_open_and_schema(self):
        self.assertTrue(self.path.exists())
        v = self.s.query("SELECT value FROM meta WHERE key = 'schema_version'")
        self.assertEqual(v[0]["value"], "3")

    def test_new_tables_exist(self):
        tables = self._tables()
        for t in (
            "projects", "batches", "period_coverage", "versions", "operation_logs",
            "entries", "balances", "vouchers", "issues", "mapping_cache", "rules",
            "project_members", "meta", "current_version", "pointer_log",
            # v0.2 承接与计划 E2~E4
            "engagement_letter", "independence_declaration", "predecessor_communication",
        ):
            self.assertIn(t, tables)
        # 旧表名已废弃
        self.assertNotIn("source_batch", tables)
        self.assertNotIn("version", tables)

    def test_projects_acceptance_columns(self):
        cols = self._columns("projects")
        for c in (
            "engagement_type", "acceptance_decision", "acceptance_basis",
            "client_risk_rating", "partner_in_charge", "manager_in_charge",
            "agreement_signed", "agreement_date", "independence_declared",
            "predecessor_status", "materiality_confirmed", "plan_approved",
            "fee_amount", "fee_basis", "report_deadline",
        ):
            self.assertIn(c, cols)

    def test_entries_new_columns(self):
        cols = self._columns("entries")
        for c in ("entry_id", "project_id", "extras", "status", "created_at", "updated_at"):
            self.assertIn(c, cols)

    def test_balances_aligned_columns(self):
        cols = self._columns("balances")
        for c in (
            "period_debit", "period_credit", "closing_debit", "closing_credit",
            "account_level", "direction", "project_id", "status", "created_at",
        ):
            self.assertIn(c, cols)
        for c in ("debit", "credit", "ending_debit", "ending_credit"):
            self.assertNotIn(c, cols)

    def test_issues_aligned_columns(self):
        cols = self._columns("issues")
        for c in (
            "rule_code", "location_file", "location_sheet", "location_rows",
            "issue_id", "evidence_check", "status", "handler", "handled_at", "source",
        ):
            self.assertIn(c, cols)
        for c in ("rule", "file", "sheet", "rows"):
            self.assertNotIn(c, cols)

    # ---- 导入 / 版本 ----

    def test_import_and_version(self):
        bid = self._import()
        v0 = self.s.create_version(bid)
        self.assertEqual(self.s.current_version(), v0)
        rows = self.s.entries_at_current()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["debit"], "100.00")
        self.assertEqual(rows[0]["aux"], {"往来单位": "A公司"})

    def test_import_persists_new_fields(self):
        bid = self._import()
        self.s.create_version(bid)
        batches = self.s.list_batches()
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["batch_id"], bid)
        self.assertEqual(batches[0]["batch_type"], "序时账")
        self.assertEqual(batches[0]["merge_status"], "received")
        self.assertEqual(batches[0]["detected_company"], "示例科技")
        row = self.s.entries_at_current()[0]
        self.assertEqual(row["status"], "active")
        self.assertEqual(row["project_id"], "default")

    def test_rollback_keeps_history(self):
        bid0 = self._import()
        v0 = self.s.create_version(bid0)
        bid1 = self._import(period="2026-08", key="ek_000000000001")
        self.s.create_version(bid1)
        self.s.rollback_to(v0, note="回滚")
        self.assertEqual(self.s.current_version(), v0)
        self.assertEqual(len(self.s.entries_at_current()), 1)
        # 历史版本和行都还在
        self.assertEqual(len(self.s.list_versions()), 2)
        self.assertEqual(len(self.s.query("SELECT * FROM entries")), 2)

    def test_reupload_replaces_not_accumulates(self):
        # D-02 整包替换：重传建新版本，当前视图只看最新包，不沿 parent 链累加旧包
        bid0 = self._import(key="ek_000000000001")
        v0 = self.s.create_version(bid0)
        self.assertEqual(len(self.s.entries_at_current()), 1)
        bid1 = self._import(key="ek_000000000002")
        v1 = self.s.create_version(bid1)
        self.assertNotEqual(v0, v1)
        # 当前只看最新包的 1 条，不是累加的 2 条
        self.assertEqual(len(self.s.entries_at_current()), 1)
        self.assertEqual(self.s.entries_at_current()[0]["entry_key"], "ek_000000000002")
        # 历史仍在，回滚可看到旧包
        self.s.rollback_to(v0)
        self.assertEqual(self.s.entries_at_current()[0]["entry_key"], "ek_000000000001")
        # 事实表只追加：两条都还在
        self.assertEqual(len(self.s.query("SELECT * FROM entries")), 2)

    def test_package_version_combines_multiple_batches(self):
        # 整包 = 多 batch 一个 version，source_batches 快照取数
        bid0 = self._import(key="ek_000000000001")
        bid1 = self._import(period="2026-08", key="ek_000000000002")
        v = self.s.create_version(bid0, source_batches=[bid0, bid1])
        self.assertEqual(len(self.s.entries_at_current()), 2)
        row = self.s.query("SELECT source_batches FROM versions WHERE version_id = ?", (v,))[0]
        self.assertEqual(row["source_batches"], [bid0, bid1])

    def test_operation_log_on_rollback(self):
        bid0 = self._import()
        v0 = self.s.create_version(bid0)
        bid1 = self._import(period="2026-08", key="ek_000000000001")
        self.s.create_version(bid1)
        self.s.rollback_to(v0, note="回滚")
        reverts = self.s.query("SELECT * FROM operation_logs WHERE action = 'revert'")
        self.assertEqual(len(reverts), 1)
        # pointer_log 与 operation_logs 并存：三次移指针都留了 pointer_log
        self.assertEqual(len(self.s.pointer_history()), 3)

    # ---- 只读 / 校验 ----

    def test_readonly_query_rejects_write(self):
        self._import()
        with self.assertRaises(sqlite3.OperationalError):
            self.s.query("DELETE FROM entries")

    def test_reject_float_amount(self):
        with self.assertRaises(StoreError):
            self.s.import_entries(
                client="c",
                period="2026-07",
                entries=[make_entry(debit=1.5)],
                source_sha256="x",
            )

    def test_duplicate_entry_key_in_batch(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.s.import_entries(
                client="c",
                period="2026-07",
                entries=[make_entry(), make_entry()],
                source_sha256="x",
            )


if __name__ == "__main__":
    unittest.main()
