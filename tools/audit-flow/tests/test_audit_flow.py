import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from audit_flow.cli import main

REPO = Path(__file__).resolve().parents[3]
EXAMPLES = REPO / "tools" / "worksheet-builder" / "examples"
LEDGER = EXAMPLES / "ledger-2026-07.xlsx"
LEDGER_MAPPING = EXAMPLES / "ledger-mapping.json"
BALANCE = EXAMPLES / "balance-2026-07.xlsx"
BALANCE_MAPPING = EXAMPLES / "balance-mapping.json"


def run_flow(args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(args)
    return code, out.getvalue()


class AuditFlowTest(unittest.TestCase):
    def test_clean_example_builds_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "flow-out"
            code, text = run_flow([
                "--ledger", str(LEDGER), "--ledger-mapping", str(LEDGER_MAPPING),
                "--balance", str(BALANCE), "--balance-mapping", str(BALANCE_MAPPING),
                "--out", str(out_dir),
            ])
            self.assertEqual(code, 0, text)
            self.assertIn("state=built", text)
            status = json.loads((out_dir / "flow-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "built")
            self.assertEqual(status["counts"]["high"], 0)
            self.assertTrue((out_dir / "audit-workbook.xlsx").exists())
            self.assertEqual(status["outputs"]["workbook"], str(out_dir / "audit-workbook.xlsx"))
            self.assertEqual([step["name"] for step in status["steps"]],
                             ["ledger-standard", "balance-standard", "gate", "worksheet-builder"])
            self.assertEqual(len(status["inputs"]["ledger"]["sha256"]), 64)

    def test_high_issue_blocks_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger-broken.xlsx"
            workbook = load_workbook(LEDGER)
            sheet = workbook["序时账"]
            changed = False
            for row in sheet.iter_rows(min_row=3):
                if str(row[3].value) == "002" and str(row[5].value) == "660201":
                    row[7].value = "13000.00"
                    changed = True
                    break
            self.assertTrue(changed)
            workbook.save(ledger)
            workbook.close()

            out_dir = root / "flow-out"
            code, text = run_flow([
                "--ledger", str(ledger), "--ledger-mapping", str(LEDGER_MAPPING),
                "--balance", str(BALANCE), "--balance-mapping", str(BALANCE_MAPPING),
                "--out", str(out_dir),
            ])
            self.assertEqual(code, 1, text)
            status = json.loads((out_dir / "flow-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "blocked")
            self.assertGreater(status["counts"]["high"], 0)
            self.assertTrue(any(issue["rule"] == "DQ-005" for issue in status["blockers"]))
            self.assertFalse((out_dir / "audit-workbook.xlsx").exists())
            self.assertIsNone(status["outputs"]["workbook"])
            self.assertNotIn("worksheet-builder", [s["name"] for s in status["steps"]])

    def test_missing_balance_stops_at_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "flow-out"
            code, text = run_flow([
                "--ledger", str(LEDGER), "--ledger-mapping", str(LEDGER_MAPPING),
                "--out", str(out_dir),
            ])
            self.assertEqual(code, 2, text)
            status = json.loads((out_dir / "flow-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "missing_balance")
            self.assertTrue((out_dir / "ledger" / "standard_entries.csv").exists())
            self.assertFalse((out_dir / "audit-workbook.xlsx").exists())
            self.assertIn("科目余额表", " ".join(status["next_actions"]))

    def test_missing_ledger_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "flow-out"
            code, text = run_flow([
                "--ledger", str(Path(tmp) / "nope.xlsx"), "--ledger-mapping", str(LEDGER_MAPPING),
                "--out", str(out_dir),
            ])
            self.assertEqual(code, 2, text)
            status = json.loads((out_dir / "flow-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "error")

    def test_balance_without_mapping_is_usage_error(self):
        code, text = run_flow([
            "--ledger", str(LEDGER), "--ledger-mapping", str(LEDGER_MAPPING),
            "--balance", str(BALANCE),
        ])
        self.assertEqual(code, 2)
        self.assertIn("--balance", text)


if __name__ == "__main__":
    unittest.main()
