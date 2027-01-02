import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from shenji_store import Store, StoreError

from acceptance.cli import main

# 仓库根：tools/acceptance/tests -> tools/acceptance -> tools -> 审迹
ROOT = Path(__file__).resolve().parents[3]
STORE_SRC = ROOT / "tools" / "store" / "src"
ACCEPT_SRC = ROOT / "tools" / "acceptance" / "src"
EXAMPLES = ROOT / "tools" / "acceptance" / "examples"


class AcceptanceStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demo.sqlite"
        self.s = Store.open(self.path)

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def _project(self):
        self.s.ensure_project(
            project_name="示例科技 2026 年报审计",
            company="示例科技有限公司",
            company_code="91330100MA27XXXXXX",
            period_start="2026-01",
            period_end="2026-12",
        )

    def test_e1_build_ledger_persists_fields(self):
        # 建台账 → 状态流转
        self._project()
        self.s.update_project(
            engagement_type="年报审计",
            acceptance_decision="承接",
            acceptance_basis="连续审计",
            client_risk_rating="中",
            partner_in_charge="张三",
            manager_in_charge="李四",
            fee_amount="80000.00",
            fee_basis="按约定一次性支付",
            report_deadline="2027-03-31",
        )
        p = self.s.get_project()
        self.assertEqual(p["engagement_type"], "年报审计")
        self.assertEqual(p["acceptance_decision"], "承接")
        self.assertEqual(p["client_risk_rating"], "中")
        self.assertEqual(p["fee_amount"], "80000.00")
        self.assertEqual(p["report_deadline"], "2027-03-31")

    def test_e1_fee_amount_accepts_int_and_rejects_float(self):
        self._project()
        self.s.update_project(fee_amount=80000)
        self.assertEqual(self.s.get_project()["fee_amount"], "80000.00")
        with self.assertRaises(StoreError):
            self.s.update_project(fee_amount=80000.0)
        with self.assertRaises(StoreError):
            self.s.update_project(fee_amount="80000.0")

    def test_e2_sign_writes_back_agreement_signed(self):
        self._project()
        key = self.s.create_engagement_letter(
            firm_name="某某会计师事务所",
            company="示例科技有限公司",
            fee_amount="80000.00",
            statements_covered=["资产负债表", "利润表"],
        )
        self.assertEqual(self.s.get_engagement_letter(key)["status"], "草稿")
        self.s.sign_engagement_letter(
            key,
            sign_firm_name="张三",
            sign_firm_role="合伙人",
            sign_client_name="王五",
            sign_client_role="法定代表人",
            sign_date="2027-01-05",
        )
        letter = self.s.get_engagement_letter(key)
        self.assertEqual(letter["status"], "已签")
        self.assertEqual(letter["sign_date"], "2027-01-05")
        # 回写 projects 台账
        p = self.s.get_project()
        self.assertEqual(p["agreement_signed"], "已签")
        self.assertEqual(p["agreement_date"], "2027-01-05")
        # 多选列 JSON 往返
        self.assertEqual(letter["statements_covered"], ["资产负债表", "利润表"])

    def test_e3_sign_writes_back_independence_declared(self):
        self._project()
        key = self.s.create_independence_declaration(
            declarant_name="李四",
            declarant_role="经理",
            economic_interest="否",
            loan_guarantee="否",
            family_relationship="否",
            concurrent_position="否",
            other_impairment=[],
            self_assessment="独立",
        )
        self.assertEqual(self.s.get_independence_declaration(key)["status"], "未签")
        self.s.sign_independence_declaration(
            key,
            sign_date="2027-01-05",
            partner_review_name="张三",
            partner_review_role="项目负责人",
            partner_review_date="2027-01-05",
        )
        d = self.s.get_independence_declaration(key)
        self.assertEqual(d["status"], "已签")
        self.assertEqual(d["partner_review_name"], "张三")
        self.assertEqual(self.s.get_project()["independence_declared"], "已签")

    def test_e4_no_predecessor_marks_na(self):
        self._project()
        key = self.s.create_predecessor_communication(
            has_predecessor="否",
            conclusion="首次承接，无前任注册会计师，标 N/A",
            recorder="李四",
            record_date="2027-01-05",
        )
        comm = self.s.get_predecessor_communication(key)
        self.assertEqual(comm["status"], "无前任N/A")
        self.assertEqual(self.s.get_project()["predecessor_status"], "无前任N/A")

    def test_e4_with_predecessor_derives_replied(self):
        self._project()
        key = self.s.create_predecessor_communication(
            has_predecessor="是",
            client_consent="是",
            inquiry_sent="是",
            sent_date="2027-01-03",
            inquiry_method="函件",
            reply_status="已回复",
            reply_content="已复函，无保留事项",
            recorder="李四",
            record_date="2027-01-06",
        )
        self.assertEqual(self.s.get_predecessor_communication(key)["status"], "已回复")
        self.assertEqual(self.s.get_project()["predecessor_status"], "已回复")

    def test_audit_trail_queryable(self):
        # 留痕可查
        self._project()
        key = self.s.create_predecessor_communication(has_predecessor="否", recorder="李四")
        logs = self.s.query(
            "SELECT * FROM operation_logs WHERE action = 'predecessor_status'"
        )
        self.assertEqual(len(logs), 1)
        after = json.loads(logs[0]["after_value"])
        self.assertEqual(after["predecessor_status"], "无前任N/A")
        # 建台账与建记录也都留痕
        all_logs = self.s.query("SELECT * FROM operation_logs ORDER BY created_at")
        self.assertGreaterEqual(len(all_logs), 2)

    def test_sign_requires_sign_date(self):
        self._project()
        key = self.s.create_engagement_letter(company="示例科技")
        with self.assertRaises(StoreError):
            self.s.sign_engagement_letter(key, sign_firm_name="张三")


class AcceptanceCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demo.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *argv):
        env = {
            "PYTHONPATH": "%s:%s" % (STORE_SRC, ACCEPT_SRC),
            "PATH": "/usr/bin:/bin:/usr/local/bin",
        }
        proc = subprocess.run(
            ["python3", "-m", "acceptance", *argv],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        return proc

    def test_cli_end_to_end_smoke(self):
        # 建台账
        r = self._run("ledger", str(self.path), "--file", str(EXAMPLES / "ledger.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("80000.00", r.stdout)

        # 建约定书 → 签
        r = self._run("letter", str(self.path), "--file", str(EXAMPLES / "letter.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        letter_key = json.loads(r.stdout)["letter_key"]
        r = self._run(
            "letter-sign", str(self.path), "--key", letter_key,
            "--file", str(EXAMPLES / "letter-sign.json"),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("已签", r.stdout)

        # 建独立性 → 签
        r = self._run("indep", str(self.path), "--file", str(EXAMPLES / "indep.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        decl_key = json.loads(r.stdout)["declaration_key"]
        r = self._run(
            "indep-sign", str(self.path), "--key", decl_key,
            "--file", str(EXAMPLES / "indep-sign.json"),
        )
        self.assertEqual(r.returncode, 0, r.stderr)

        # 填前后任（无前任 → N/A）
        r = self._run(
            "predecessor", str(self.path), "--file", str(EXAMPLES / "predecessor-na.json")
        )
        self.assertEqual(r.returncode, 0, r.stderr)

        # 看状态
        r = self._run("status", str(self.path))
        self.assertEqual(r.returncode, 0, r.stderr)
        status = json.loads(r.stdout)
        self.assertEqual(status["summary"]["agreement_signed"], "已签")
        self.assertEqual(status["summary"]["independence_declared"], "已签")
        self.assertEqual(status["summary"]["predecessor_status"], "无前任N/A")

        # 查留痕
        r = self._run("log", str(self.path), "--action", "agreement_signed")
        self.assertEqual(r.returncode, 0, r.stderr)
        logs = json.loads(r.stdout)
        self.assertGreaterEqual(len(logs), 1)


if __name__ == "__main__":
    unittest.main()
