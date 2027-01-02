import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from shenji_store import Store
from shenji_recognize import extract_period, recognize_upload

CREDIT_CODE = "91310000MA1FL2AB3C"
COMPANY = "示例科技有限公司"


def build_ledger(path: Path, title_cells, dates):
    """造一份合成序时账：第 1 行是标题（一或多个单元格），第 2 行表头，之后每行一条数据。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "序时账"
    ws.append(list(title_cells))
    ws.append(["序号", "日期", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额"])
    for i, d in enumerate(dates, start=1):
        ws.append([i, d, "记-%03d" % i, "摘要%d" % i, "1002", "银行存款", "100.00", ""])
    wb.save(str(path))


def build_balance(path: Path, title: str, accounts):
    """造一份合成科目余额表。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "科目余额表"
    ws.append([title])
    ws.append(["科目编码", "科目名称", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方"])
    for code, name in accounts:
        ws.append([code, name, "0.00", "0.00", "100.00", "", "100.00", ""])
    wb.save(str(path))


class RecognizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "demo.sqlite"
        self.store = Store.open(self.db)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _ledger(self, name="账.xlsx", title_cells=None, dates=None):
        path = self.dir / name
        build_ledger(
            path,
            title_cells or ["%s 统一社会信用代码：%s 序时账" % (COMPANY, CREDIT_CODE)],
            dates or ["2026-01-05", "2026-02-06", "2026-03-07", "2026-04-08", "2026-05-09", "2026-06-10"],
        )
        return path

    # ---- 主路径 1：正常识别 → previewing ----

    def test_normal_recognition_previewing(self):
        path = self._ledger()
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.merge_status, "previewing")
        self.assertTrue(report.batch_id.startswith("sb_"))
        self.assertEqual(report.detected["company"], COMPANY)
        self.assertEqual(report.detected["tax_id"], CREDIT_CODE)
        self.assertEqual(report.detected["period_start"], "2026-01")
        self.assertEqual(report.detected["period_end"], "2026-06")
        self.assertEqual(report.detected["row_count"], 6)
        self.assertEqual(report.binding["result"], "no_project")
        # 落库：detected_* 与 status 已写进 batches
        batch = self.store.get_batch(report.batch_id)
        self.assertEqual(batch["detected_company"], COMPANY)
        self.assertEqual(batch["detected_tax_id"], CREDIT_CODE)
        self.assertEqual(batch["period_start"], "2026-01")
        self.assertEqual(batch["period_end"], "2026-06")
        self.assertEqual(batch["row_count"], 6)
        self.assertEqual(batch["merge_status"], "previewing")

    # ---- 主路径 2：公司不匹配 → blocked ----

    def test_company_mismatch_blocked(self):
        self.store.ensure_project(company="另一家测试有限公司", company_code="99999999999999999")
        path = self._ledger()
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.merge_status, "blocked")
        self.assertEqual(report.binding["result"], "mismatch")
        self.assertIn("公司不匹配", report.merge_status_reason)
        batch = self.store.get_batch(report.batch_id)
        self.assertEqual(batch["merge_status"], "blocked")
        note = json.loads(batch["note"] or "{}")
        self.assertIn("reason", note)

    # ---- 主路径 3：重复 sha256 → duplicate ----

    def test_duplicate_sha256(self):
        path = self._ledger()
        first = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(first.merge_status, "previewing")
        second = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(second.merge_status, "duplicate")
        self.assertTrue(second.duplicate["is_duplicate"])
        self.assertEqual(second.duplicate["duplicate_of_batch_id"], first.batch_id)
        self.assertEqual(self.store.get_batch(second.batch_id)["merge_status"], "duplicate")

    # ---- 主路径 4：多候选 → uncertain ----

    def test_multiple_company_candidates_uncertain(self):
        path = self._ledger(title_cells=["示例科技有限公司", "另一家测试有限公司"])
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.merge_status, "previewing")
        self.assertEqual(report.detected["company"], "")
        fields = [u["field"] for u in report.uncertain]
        self.assertIn("company", fields)
        batch = self.store.get_batch(report.batch_id)
        self.assertIsNone(batch["detected_company"])
        note = json.loads(batch["note"] or "{}")
        self.assertTrue(any(u["field"] == "company" for u in note.get("uncertain", [])))

    # ---- 税号正则：抓得到 / 抓不到 ----

    def test_tax_id_detected(self):
        path = self._ledger()
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.detected["tax_id"], CREDIT_CODE)

    def test_tax_id_missing_uncertain(self):
        path = self._ledger(title_cells=["%s 序时账" % COMPANY])
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.detected["tax_id"], "")
        self.assertTrue(any(u["field"] == "tax_id" for u in report.uncertain))

    # ---- 余额表期间 ----

    def test_balance_period_from_title(self):
        path = self.dir / "balance.xlsx"
        build_balance(path, "%s 科目余额表（2026年7月）" % COMPANY, [("1002", "银行存款"), ("6001", "主营业务收入")])
        report = recognize_upload(path, self.store, kind="balance")
        self.assertEqual(report.merge_status, "previewing")
        self.assertEqual(report.detected["period_start"], "2026-07")
        self.assertEqual(report.detected["period_end"], "2026-07")
        self.assertEqual(report.detected["row_count"], 2)
        self.assertEqual(report.detected["company"], COMPANY)

    # ---- 文件名 hint ----

    def test_file_name_hints(self):
        path = self._ledger(name="%s-2026年7月.xlsx" % COMPANY)
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.file_name_hints.get("company"), COMPANY)
        self.assertEqual(report.file_name_hints.get("period"), "2026-07")

    # ---- 整包替换预览指向当前版本 ----

    def test_replace_preview_points_to_current_version(self):
        # 先造一个基线版本
        bid = self.store.import_entries(
            client=COMPANY, period="2026-01", entries=[],
            source_file="旧账.xlsx", source_sha256="old", note="",
        )
        v0 = self.store.create_version(bid)
        path = self._ledger()
        report = recognize_upload(path, self.store, kind="ledger")
        self.assertEqual(report.merge_status, "previewing")
        self.assertEqual(report.replace_preview["will_replace_version_id"], v0)
        self.assertIn(bid, report.replace_preview["superseded_batches"])


class PeriodTest(unittest.TestCase):
    def test_extract_period(self):
        self.assertEqual(extract_period("2026年7月"), "2026-07")
        self.assertEqual(extract_period("2026-07"), "2026-07")
        self.assertEqual(extract_period("示例 2026年12月 余额表"), "2026-12")
        self.assertIsNone(extract_period("没有期间"))
        self.assertIsNone(extract_period("2026年13月"))


if __name__ == "__main__":
    unittest.main()
