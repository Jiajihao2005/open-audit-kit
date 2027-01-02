"""audit-workbench 的测试：flow 编排 + HTTP 接口 + store 工具。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from audit_workbench import flow
from audit_workbench.server import (
    Handler,
    WorkbenchApp,
    create_server,
    parse_multipart,
    split_parts,
)
from audit_workbench.store import RunStore, safe_filename

REPO = Path(__file__).resolve().parents[3]
EXAMPLES = REPO / "tools" / "worksheet-builder" / "examples"
LEDGER = EXAMPLES / "ledger-2026-07.xlsx"
LEDGER_MAPPING = EXAMPLES / "ledger-mapping.json"
BALANCE = EXAMPLES / "balance-2026-07.xlsx"
BALANCE_MAPPING = EXAMPLES / "balance-mapping.json"


def _broken_ledger(path: Path) -> None:
    wb = load_workbook(LEDGER)
    ws = wb["序时账"]
    for row in ws.iter_rows(min_row=3):
        if str(row[3].value) == "002" and str(row[5].value) == "660201":
            row[7].value = "13000.00"
            break
    wb.save(path)
    wb.close()


class FlowTest(unittest.TestCase):
    def test_clean_example_builds_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            status = flow.run_flow(
                ledger=str(LEDGER), ledger_mapping=str(LEDGER_MAPPING),
                balance=str(BALANCE), balance_mapping=str(BALANCE_MAPPING),
                out_dir=str(out),
            )
            self.assertEqual(status["state"], "built", status)
            self.assertEqual(status["counts"]["high"], 0)
            self.assertTrue((out / "audit-workbook.xlsx").exists())
            self.assertEqual(status["outputs"]["workbook"], "audit-workbook.xlsx")
            self.assertTrue((out / "flow-status.json").exists())
            self.assertTrue(any(a["key"] == "workbook" for a in status["artifacts"]))

    def test_high_issue_blocks_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = root / "ledger-broken.xlsx"
            _broken_ledger(broken)
            out = root / "out"
            status = flow.run_flow(
                ledger=str(broken), ledger_mapping=str(LEDGER_MAPPING),
                balance=str(BALANCE), balance_mapping=str(BALANCE_MAPPING),
                out_dir=str(out),
            )
            self.assertEqual(status["state"], "blocked")
            self.assertGreater(status["counts"]["high"], 0)
            self.assertFalse((out / "audit-workbook.xlsx").exists())
            self.assertTrue(any(i["rule"] == "DQ-005" for i in status["blockers"]))

    def test_missing_balance(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            status = flow.run_flow(
                ledger=str(LEDGER), ledger_mapping=str(LEDGER_MAPPING),
                out_dir=str(out),
            )
            self.assertEqual(status["state"], "missing_balance")
            self.assertTrue((out / "ledger" / "standard_entries.csv").exists())
            self.assertFalse((out / "audit-workbook.xlsx").exists())

    def test_missing_ledger_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            status = flow.run_flow(
                ledger=str(Path(tmp) / "nope.xlsx"), ledger_mapping=str(LEDGER_MAPPING),
                out_dir=str(out),
            )
            self.assertEqual(status["state"], "error")
            self.assertIn("找不到输入文件", status["error"] or "")

    def test_rerun_clears_stale_workbook(self):
        """先跑出底稿，再换坏账重跑：旧的底稿要被清掉，不能留着。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            ok = flow.run_flow(
                ledger=str(LEDGER), ledger_mapping=str(LEDGER_MAPPING),
                balance=str(BALANCE), balance_mapping=str(BALANCE_MAPPING), out_dir=str(out),
            )
            self.assertEqual(ok["state"], "built")
            self.assertTrue((out / "audit-workbook.xlsx").exists())

            broken = root / "broken.xlsx"
            _broken_ledger(broken)
            blocked = flow.run_flow(
                ledger=str(broken), ledger_mapping=str(LEDGER_MAPPING),
                balance=str(BALANCE), balance_mapping=str(BALANCE_MAPPING), out_dir=str(out),
            )
            self.assertEqual(blocked["state"], "blocked")
            self.assertFalse((out / "audit-workbook.xlsx").exists())


class ServerTest(unittest.TestCase):
    def _app(self, tmp: str) -> WorkbenchApp:
        return WorkbenchApp(Path(tmp) / "runs")

    def test_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            health = app.health()
            self.assertIn("ledger-standard", health["tools"])
            self.assertTrue(health["tools"]["ledger-standard"]["available"])

    def test_example_run_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            code, payload = app.create_example_run()
            self.assertEqual(code, 202)
            run_id = payload["run_id"]
            detail = app.wait_for_run(run_id, timeout=30)
            self.assertIsNotNone(detail)
            self.assertEqual(detail["run"]["state"], "built", detail)
            self.assertEqual(detail["status"]["state"], "built")
            path = app.open_artifact(run_id, "workbook")
            self.assertIsNotNone(path)
            self.assertTrue(path.is_file())
            self.assertIsNone(app.open_artifact(run_id, "nope"))

    def test_lint_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            code, payload = app.create_lint_example_run()
            self.assertEqual(code, 200, payload)
            self.assertEqual(payload["run"]["state"], "done")
            self.assertEqual(payload["result"]["findings"], 2)
            self.assertEqual(payload["result"]["passed"], 1)
            self.assertEqual(payload["result"]["failed"], 1)

    def test_list_runs_and_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            _code, payload = app.create_example_run()
            self.assertIsNotNone(app.wait_for_run(payload["run_id"], timeout=30))
            runs = app.list_runs()
            self.assertEqual(len(runs), 1)
            detail = app.get_run(runs[0]["id"])
            self.assertIsNotNone(detail)
            self.assertIsNone(app.get_run("20200101-000000-0000"))

    def test_create_flow_run_missing_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app(tmp)
            code, payload = app.create_flow_run({}, {})
            self.assertEqual(code, 400)
            self.assertIn("序时账", payload["error"])


class MultipartTest(unittest.TestCase):
    def _body(self, field_name: str, filename: str, data: bytes, extra: bytes = b"") -> bytes:
        return (
            b"--B\r\n"
            b'Content-Disposition: form-data; name="' + field_name.encode() + b'"; filename="'
            + filename.encode() + b'"\r\n'
            b"Content-Type: application/octet-stream\r\n\r\n" + data + b"\r\n"
            + extra + b"--B--\r\n"
        )

    def test_parse_file_and_field(self):
        raw = (b"--B\r\n"
               b'Content-Disposition: form-data; name="ledger"; filename="\xe5\xba\x8f\xe6\x97\xb6\xe8\xb4\xa6.xlsx"\r\n'
               b"Content-Type: application/octet-stream\r\n\r\n" + b"\x00\x01\x02" + b"\r\n"
               b"--B\r\n"
               b'Content-Disposition: form-data; name="company"\r\n\r\n'
               + "\u793a\u4f8b\u516c\u53f8".encode("utf-8") + b"\r\n"
               b"--B--\r\n")
        ctype = "multipart/form-data; boundary=B"
        parts = parse_multipart(ctype, raw)
        self.assertEqual(len(parts), 2)
        files, fields = split_parts(parts)
        self.assertEqual(files["ledger"][0]["filename"], "序时账.xlsx")
        self.assertEqual(files["ledger"][0]["data"], b"\x00\x01\x02")
        self.assertEqual(fields["company"], "示例公司")

    def test_empty_file_input_ignored(self):
        raw = (b"--B\r\n"
               b'Content-Disposition: form-data; name="balance"; filename=""\r\n'
               b"Content-Type: application/octet-stream\r\n\r\n\r\n"
               b"--B--\r\n")
        parts = parse_multipart("multipart/form-data; boundary=B", raw)
        files, _fields = split_parts(parts)
        self.assertEqual(files.get("balance"), None)


class StoreTest(unittest.TestCase):
    def test_safe_filename(self):
        self.assertEqual(safe_filename("../../etc/passwd", "x"), "passwd")
        self.assertEqual(safe_filename("a/b\\c:d.txt", "x"), "c_d.txt")
        self.assertEqual(safe_filename("", "ledger.xlsx"), "ledger.xlsx")
        self.assertEqual(safe_filename("..", "x"), "x")

    def test_run_store_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(Path(tmp) / "runs")
            run_dir = store.create("flow")
            meta = store.read_meta(run_dir)
            self.assertEqual(meta["state"], "running")
            self.assertTrue(store.run_dir(run_dir.name).is_dir())
            self.assertIsNone(store.run_dir("../evil"))
            runs = store.list_runs()
            self.assertEqual(len(runs), 1)


class ServerSmokeTest(unittest.TestCase):
    """起一个真的 HTTP 服务，打一个接口，确认整条链路能通。"""

    def test_health_over_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = create_server("127.0.0.1", 0, Path(tmp) / "runs")  # 端口 0 = 系统分配
            port = server.server_address[1]
            import threading

            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                import urllib.request
                with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("version", data)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
