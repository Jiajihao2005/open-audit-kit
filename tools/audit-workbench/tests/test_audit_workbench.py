"""audit-workbench 的测试：flow 编排 + HTTP 接口 + store 工具。"""

from __future__ import annotations

import json
import os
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



class _FakeAI:
    """本地假 AI 端点（OpenAI 兼容）：记录请求，按顺序吐出回复。"""

    def __init__(self, replies):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.replies = list(replies)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append({
                    "path": self.path,
                    "body": json.loads(self.rfile.read(length).decode("utf-8")),
                })
                text = outer.replies.pop(0) if outer.replies else "{}"
                data = json.dumps({"choices": [{"message": {"content": text}}]},
                                  ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d/v1" % self.port

    def close(self):
        self.server.shutdown()
        self.server.server_close()


_AI_ENV_KEYS = ("OAK_AI_PROTOCOL", "OAK_AI_BASE_URL", "OAK_AI_MODEL", "OAK_AI_API_KEY",
                "OAK_AI_TIMEOUT", "OAK_AI_CACHE_DIR")

_LEDGER_SUGGEST_JSON = json.dumps({
    "sheet": "序时账", "data_start_row": 3, "company": "示例科技有限公司",
    "columns": {"date": "B", "voucher_type": "C", "voucher": "D", "summary": "E",
                "account_code": "F", "account_name": "G", "debit": "H", "credit": "I",
                "aux": {"往来单位": "J", "部门": "K"}},
    "skip_rows_if_contains": ["合计", "本年累计"], "uncertain": [], "notes": [],
}, ensure_ascii=False)


class MappingSuggestTest(unittest.TestCase):
    """工作台集成 AI 提 mapping（假 AI，不联网；缓存目录用临时目录隔离）。"""

    def setUp(self):
        import os
        self._saved = {k: os.environ.get(k) for k in _AI_ENV_KEYS}
        for k in _AI_ENV_KEYS:
            os.environ.pop(k, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        os.environ["OAK_AI_CACHE_DIR"] = str(self.tmp / "cache")
        self._fake = None

    def tearDown(self):
        import os
        if self._fake is not None:
            self._fake.close()
        self._tmp.cleanup()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _start_fake(self, replies):
        self._fake = _FakeAI(replies)
        os.environ["OAK_AI_BASE_URL"] = self._fake.base_url
        os.environ["OAK_AI_MODEL"] = "fake-model"
        return self._fake

    def _part(self, name, filename, path):
        return {"name": name, "filename": filename, "is_file": True, "data": Path(path).read_bytes()}

    def test_health_reports_ai_not_configured(self):
        app = WorkbenchApp(self.tmp / "runs")
        health = app.health()
        self.assertIn("mapping-suggest", health["tools"])
        self.assertTrue(health["tools"]["mapping-suggest"]["available"])
        self.assertIn("ai", health)
        self.assertFalse(health["ai"]["configured"])
        self.assertIn("OAK_AI_BASE_URL", health["ai"]["error"])

    def test_health_reports_ai_configured_without_key(self):
        self._start_fake([])
        import os
        os.environ["OAK_AI_API_KEY"] = "super-secret"
        app = WorkbenchApp(self.tmp / "runs")
        ai_info = app.health()["ai"]
        self.assertTrue(ai_info["configured"])
        self.assertEqual(ai_info["model"], "fake-model")
        self.assertNotIn("super-secret", json.dumps(ai_info))

    def test_bad_kind_and_missing_file(self):
        app = WorkbenchApp(self.tmp / "runs")
        files = {"file": [self._part("file", LEDGER.name, LEDGER)]}
        code, payload = app.suggest_mapping(files, {"kind": "journal"})
        self.assertEqual(code, 400)
        self.assertIn("kind", payload["error"])
        code, payload = app.suggest_mapping({}, {"kind": "ledger"})
        self.assertEqual(code, 400)
        self.assertIn("缺少", payload["error"])
        files = {"file": [self._part("file", "a.csv", BALANCE_MAPPING)]}
        code, payload = app.suggest_mapping(files, {"kind": "ledger"})
        self.assertEqual(code, 400)
        self.assertIn("xlsx", payload["error"])

    def test_not_configured_returns_400(self):
        app = WorkbenchApp(self.tmp / "runs")
        files = {"file": [self._part("file", LEDGER.name, LEDGER)]}
        code, payload = app.suggest_mapping(files, {"kind": "ledger"})
        self.assertEqual(code, 400)
        self.assertIn("OAK_AI_BASE_URL", payload["error"])

    def test_suggest_returns_mapping_and_meta(self):
        self._start_fake([_LEDGER_SUGGEST_JSON])
        app = WorkbenchApp(self.tmp / "runs")
        files = {"file": [self._part("file", "my-ledger.xlsx", LEDGER)]}
        code, payload = app.suggest_mapping(files, {"kind": "ledger", "company": "用户给的公司"})
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["mapping"]["columns"]["debit"], "H")
        self.assertEqual(payload["mapping"]["company"], "用户给的公司")
        self.assertEqual(payload["meta"]["file"], "my-ledger.xlsx")
        self.assertEqual(payload["meta"]["model"], "fake-model")
        self.assertFalse(payload["meta"]["cached"])
        self.assertEqual(len(self._fake.requests), 1)
        # 提建议不会开流程 / 写缓存
        self.assertEqual(app.list_runs(), [])

    def test_suggest_ai_failure_returns_502(self):
        self._start_fake(["不知道", "还是不知道"])
        app = WorkbenchApp(self.tmp / "runs")
        files = {"file": [self._part("file", LEDGER.name, LEDGER)]}
        code, payload = app.suggest_mapping(files, {"kind": "ledger"})
        self.assertEqual(code, 502)
        self.assertIn("error", payload)

    def test_submitted_mapping_is_remembered_for_next_time(self):
        self._start_fake([_LEDGER_SUGGEST_JSON])
        app = WorkbenchApp(self.tmp / "runs")
        mapping_part = self._part("ledger_mapping", "ledger-mapping.json", LEDGER_MAPPING)
        files = {"ledger": [self._part("ledger", LEDGER.name, LEDGER)], "ledger_mapping": [mapping_part]}
        code, payload = app.create_flow_run(files, {})
        self.assertEqual(code, 202, payload)
        self.assertIsNotNone(app.wait_for_run(payload["run_id"], timeout=30))
        # 人提交的 mapping 已按表头指纹记住：再识别同格式，0 次 AI
        files = {"file": [self._part("file", "same-format.xlsx", LEDGER)]}
        code, suggestion = app.suggest_mapping(files, {"kind": "ledger"})
        self.assertEqual(code, 200, suggestion)
        self.assertTrue(suggestion["meta"]["cached"])
        self.assertEqual(suggestion["meta"]["attempts"], 0)
        self.assertEqual(len(self._fake.requests), 0)

    def test_suggest_over_http(self):
        import threading
        import urllib.request
        self._start_fake([_LEDGER_SUGGEST_JSON])
        server = create_server("127.0.0.1", 0, self.tmp / "runs")
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            body = (
                b"--B\r\n"
                b'Content-Disposition: form-data; name="file"; filename="ledger.xlsx"\r\n'
                b"Content-Type: application/octet-stream\r\n\r\n" + LEDGER.read_bytes() + b"\r\n"
                b"--B\r\n"
                b'Content-Disposition: form-data; name="kind"\r\n\r\nledger\r\n'
                b"--B--\r\n"
            )
            request = urllib.request.Request(
                "http://127.0.0.1:%d/api/mapping/suggest" % port, data=body, method="POST",
                headers={"Content-Type": "multipart/form-data; boundary=B"},
            )
            with urllib.request.urlopen(request, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["mapping"]["columns"]["debit"], "H")
            self.assertEqual(data["meta"]["file"], "ledger.xlsx")
            with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=10) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(health["ai"]["configured"])
            self.assertNotIn("super-secret", json.dumps(health))
        finally:
            server.shutdown()
            server.server_close()

    def test_example_run_does_not_fill_cache(self):
        app = WorkbenchApp(self.tmp / "runs")
        _code, payload = app.create_example_run()
        self.assertIsNotNone(app.wait_for_run(payload["run_id"], timeout=30))
        cache_file = self.tmp / "cache" / "mapping-cache.json"
        self.assertFalse(cache_file.exists())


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
