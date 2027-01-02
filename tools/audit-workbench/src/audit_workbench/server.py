"""audit-workbench 的 HTTP 服务：只用 Python 标准库（不依赖框架）。

接口（/api/* 都返回 JSON）：
  GET  /                           前端页面（static/index.html）
  GET  /api/health                 各工具是否可用
  GET  /api/runs                   历史运行列表
  GET  /api/runs/<id>              一次运行的状态（flow: out/flow-status.json；lint: result.json）
  GET  /api/runs/<id>/files/<key>  下载产物（key 见 flow.ARTIFACTS；lint 用 key=result）
  POST /api/runs                   上传 序时账 / 余额表 + mapping，开一次流程（multipart/form-data）
  POST /api/runs/example           用仓库里的合成样例开一次流程
  POST /api/mapping/suggest        AI 识别账表格式，提 mapping（multipart：file + kind=ledger|balance）
  POST /api/lint                   引文回查（multipart：findings + corpus…）
  POST /api/lint/example           用 evidence-lint 的合成样例做一次引文回查

以后加新工具：在 flow.py 加一个 stage（结果会自动出现在 steps / 产物下载里）；
需要自己的接口，就在 _route_get / _route_post 里加一条路由。
"""

from __future__ import annotations

import importlib
import json
import shutil
import sys
import tempfile
import threading
import traceback
from email.parser import BytesParser
from email.policy import default as EMAIL_POLICY
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

from . import flow
from .store import RunStore, now_iso, safe_filename, unique_path

STATIC_DIR = Path(__file__).resolve().parent / "static"
TOOLS_DIR = Path(__file__).resolve().parents[3]  # .../open-audit-kit/tools（仓库里）
EXAMPLES_DIR = TOOLS_DIR / "worksheet-builder" / "examples"
LINT_EXAMPLES_DIR = TOOLS_DIR / "evidence-lint" / "examples"

MAX_UPLOAD = 300 * 1024 * 1024  # 单次请求上限 300 MB
CORPUS_SUFFIXES = (".txt", ".md", ".csv", ".tsv", ".json")

MIME = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

FILE_FIELDS = (
    ("ledger", "序时账"),
    ("ledger_mapping", "序时账 mapping"),
    ("balance", "科目余额表"),
    ("balance_mapping", "科目余额表 mapping"),
)


class MultipartError(ValueError):
    """请求体不是合法的 multipart/form-data。"""


def parse_multipart(content_type: str, body: bytes) -> List[Dict[str, Any]]:
    """把 multipart/form-data 解析成 [{name, filename, is_file, data}]。

    用标准库 email 解析（cgi 在 Python 3.13 已经移除，不用它）。
    """
    if "multipart/form-data" not in (content_type or "").lower():
        raise MultipartError("请求必须是 multipart/form-data")
    raw = (
        b"Content-Type: " + content_type.encode("latin-1", "replace")
        + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    try:
        message = BytesParser(policy=EMAIL_POLICY).parsebytes(raw)
    except Exception as exc:
        raise MultipartError("multipart 内容解析失败：%s" % exc)
    if not message.is_multipart():
        raise MultipartError("multipart 内容解析失败（缺少 boundary？）")
    parts: List[Dict[str, Any]] = []
    for part in message.iter_parts():
        params = part.get_params(header="content-disposition") or []
        names = [str(key).lower() for key, _value in params]
        if "name" not in names:
            continue
        data = part.get_payload(decode=True)
        if data is None:
            data = b""
        parts.append({
            "name": str(part.get_param("name", header="content-disposition") or ""),
            "filename": str(part.get_filename() or ""),
            "is_file": "filename" in names,
            "data": data,
        })
    return parts


def split_parts(parts: List[Dict[str, Any]]) -> Tuple[Dict[str, List[dict]], Dict[str, str]]:
    """分成 文件 / 普通字段 两堆。没选文件的空 file input（filename 空、数据空）直接忽略。"""
    files: Dict[str, List[dict]] = {}
    fields: Dict[str, str] = {}
    for part in parts:
        if part["is_file"]:
            if part["filename"] and part["data"]:
                files.setdefault(part["name"], []).append(part)
        else:
            fields[part["name"]] = part["data"].decode("utf-8", "replace").strip()
    return files, fields


def _first(parts: Optional[List[dict]]) -> Optional[dict]:
    return parts[0] if parts else None


def _tool_info(module_name: str) -> Dict[str, Any]:
    try:
        module = importlib.import_module(module_name)
        return {"available": True, "version": str(getattr(module, "__version__", ""))}
    except Exception as exc:
        return {"available": False, "error": "%s: %s" % (type(exc).__name__, exc)}


def _mapping_suggest():
    """import mapping-suggest（仓库里直接跑时把同级 tools/*/src 加到 sys.path）。"""
    flow._ensure_sibling_src()
    import mapping_suggest  # type: ignore
    return mapping_suggest


def _content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").replace('"', "")
    ascii_name = ascii_name or "download"
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, quote(filename, safe=""))


class WorkbenchApp:
    """运行目录 + 正在跑的流程。"""

    def __init__(self, runs_dir: Any, max_upload: int = MAX_UPLOAD) -> None:
        self.store = RunStore(runs_dir)
        self.max_upload = int(max_upload)
        self._lock = threading.Lock()
        self._threads: Dict[str, threading.Thread] = {}

    # ------------------------------------------------------------------ health
    def health(self) -> Dict[str, Any]:
        flow._ensure_sibling_src()
        tools = {}
        for key, module_name in (
            ("openpyxl", "openpyxl"),
            ("ledger-standard", "ledger_standard"),
            ("balance-standard", "balance_standard"),
            ("worksheet-builder", "worksheet_builder"),
            ("evidence-lint", "evidence_lint"),
            ("mapping-suggest", "mapping_suggest"),
        ):
            tools[key] = _tool_info(module_name)
        ai_info: Dict[str, Any] = {"configured": False, "error": "mapping-suggest 不可用"}
        try:
            ms = _mapping_suggest()
            ai_info = ms.ai.describe()
        except Exception as exc:  # pragma: no cover - 缺包时
            ai_info = {"configured": False, "error": str(exc)}
        return {
            "ok": all(item["available"] for item in tools.values()),
            "tools": tools,
            "ai": ai_info,
            "runs_dir": str(self.store.root),
            "version": flow.VERSION,
        }

    # ------------------------------------------------------------------ runs
    def _decorate(self, meta: Dict[str, Any]) -> Dict[str, Any]:
        meta = dict(meta)
        if meta.get("state") == "running" and meta.get("id") not in self._threads:
            # 服务中途重启：线程没了，状态还停在 running
            meta["state"] = "interrupted"
        return meta

    def list_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        return [self._decorate(meta) for meta in self.store.list_runs(limit)]

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        run_dir = self.store.run_dir(run_id)
        if run_dir is None:
            return None
        meta = self._decorate(self.store.read_meta(run_dir))
        detail: Dict[str, Any] = {"run": meta, "status": None, "result": None}
        if meta.get("kind") == "lint":
            detail["result"] = self.store.read_json(run_dir, "result.json")
        else:
            detail["status"] = self.store.read_json(run_dir, "out/flow-status.json")
        return detail

    def open_artifact(self, run_id: str, key: str) -> Optional[Path]:
        run_dir = self.store.run_dir(run_id)
        if run_dir is None:
            return None
        if key == "result":
            path = run_dir / "result.json"
        elif key in flow.ARTIFACT_PATHS:
            path = run_dir / "out" / flow.ARTIFACT_PATHS[key]
        else:
            return None
        return path if path.is_file() else None

    # ------------------------------------------------------------------ flow run
    def create_flow_run(self, files: Dict[str, List[dict]], fields: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        ledger_part = _first(files.get("ledger"))
        ledger_mapping_part = _first(files.get("ledger_mapping"))
        balance_part = _first(files.get("balance"))
        balance_mapping_part = _first(files.get("balance_mapping"))

        if not ledger_part:
            return 400, {"error": "缺少序时账文件（ledger）"}
        if not ledger_mapping_part:
            return 400, {"error": "缺少序时账的 mapping 文件（ledger_mapping）"}
        if bool(balance_part) != bool(balance_mapping_part):
            return 400, {"error": "科目余额表和它的 mapping 要一起给（要么都给，要么都不给）"}

        company = (fields.get("company") or "").strip()
        run_dir = self.store.create("flow")
        inputs_dir = run_dir / "inputs"
        inputs_dir.mkdir()
        saved: Dict[str, Path] = {}
        defaults = {
            "ledger": "ledger.xlsx",
            "ledger_mapping": "ledger-mapping.json",
            "balance": "balance.xlsx",
            "balance_mapping": "balance-mapping.json",
        }
        for key, part in (("ledger", ledger_part), ("ledger_mapping", ledger_mapping_part),
                          ("balance", balance_part), ("balance_mapping", balance_mapping_part)):
            if not part:
                continue
            name = safe_filename(part["filename"], defaults[key])
            path = unique_path(inputs_dir / name)
            path.write_bytes(part["data"])
            saved[key] = path

        meta = self.store.read_meta(run_dir)
        meta["inputs"] = {key: {"file": path.name, "bytes": path.stat().st_size} for key, path in saved.items()}
        meta["company"] = company
        self.store.write_meta(run_dir, meta)
        self._remember_mappings(saved)
        self._start_flow_thread(run_dir, saved, company)
        return 202, {"run_id": run_dir.name, "state": "running"}

    def _remember_mappings(self, saved: Dict[str, Path]) -> None:
        """人提交的 mapping（可能是 AI 提后改过的）按表头指纹记住：同格式下次 0 次 AI。失败不影响流程。"""
        try:
            ms = _mapping_suggest()
        except Exception:
            return
        for kind, file_key, mapping_key in (("ledger", "ledger", "ledger_mapping"),
                                            ("balance", "balance", "balance_mapping")):
            if file_key not in saved or mapping_key not in saved:
                continue
            try:
                mapping = json.loads(saved[mapping_key].read_text(encoding="utf-8-sig"))
                if not isinstance(mapping, dict):
                    continue
                ms.remember_mapping(str(saved[file_key]), kind, mapping, source="workbench")
            except Exception:
                continue

    def suggest_mapping(self, files: Dict[str, List[dict]], fields: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        """POST /api/mapping/suggest：AI 看账表表头提 mapping（不改任何文件，也不开流程）。"""
        kind = (fields.get("kind") or "").strip()
        if kind not in ("ledger", "balance"):
            return 400, {"error": "kind 只能是 ledger 或 balance"}
        part = _first(files.get("file"))
        if not part:
            return 400, {"error": "缺少账表 .xlsx 文件（file）"}
        name = safe_filename(part["filename"], "ledger.xlsx" if kind == "ledger" else "balance.xlsx")
        if Path(name).suffix.lower() != ".xlsx":
            return 400, {"error": "只支持 .xlsx 文件（拿到的是 %s）" % name}
        try:
            ms = _mapping_suggest()
        except Exception as exc:
            return 500, {"error": "找不到 mapping-suggest：%s" % exc}
        period = (fields.get("period") or "").strip() or None
        company = (fields.get("company") or "").strip() or None
        sheet = (fields.get("sheet") or "").strip() or None
        use_cache = (fields.get("no_cache") or "").lower() not in ("1", "true", "yes")
        try:
            with tempfile.TemporaryDirectory(prefix="oak-suggest-") as tmp:
                temp_path = Path(tmp) / name
                temp_path.write_bytes(part["data"])
                suggestion = ms.suggest_mapping(
                    str(temp_path), kind, period=period, company=company,
                    use_cache=use_cache, only_sheet=sheet,
                )
        except ms.ai.AINotConfigured as exc:
            return 400, {"error": str(exc)}
        except (ms.ai.AIError, ms.SuggestError, ValueError, OSError) as exc:
            return 502, {"error": str(exc)}
        payload = suggestion.to_dict()
        payload["meta"]["file"] = part["filename"] or name
        return 200, payload

    def create_example_run(self) -> Tuple[int, Dict[str, Any]]:
        sources = (
            ("ledger", "ledger-2026-07.xlsx"),
            ("ledger_mapping", "ledger-mapping.json"),
            ("balance", "balance-2026-07.xlsx"),
            ("balance_mapping", "balance-mapping.json"),
        )
        if not EXAMPLES_DIR.is_dir() or not all((EXAMPLES_DIR / name).is_file() for _k, name in sources):
            return 404, {"error": "找不到仓库里的合成样例（%s）" % EXAMPLES_DIR}
        run_dir = self.store.create("flow")
        inputs_dir = run_dir / "inputs"
        inputs_dir.mkdir()
        saved: Dict[str, Path] = {}
        for key, name in sources:
            dst = inputs_dir / name
            shutil.copyfile(str(EXAMPLES_DIR / name), str(dst))
            saved[key] = dst
        meta = self.store.read_meta(run_dir)
        meta["inputs"] = {key: {"file": path.name, "bytes": path.stat().st_size} for key, path in saved.items()}
        meta["company"] = ""
        meta["example"] = True
        self.store.write_meta(run_dir, meta)
        self._start_flow_thread(run_dir, saved, "")
        return 202, {"run_id": run_dir.name, "state": "running"}

    def _start_flow_thread(self, run_dir: Path, saved: Dict[str, Path], company: str) -> None:
        thread = threading.Thread(
            target=self._execute_flow, args=(run_dir, saved, company),
            name="flow-" + run_dir.name, daemon=True,
        )
        with self._lock:
            self._threads[run_dir.name] = thread
        thread.start()

    def _execute_flow(self, run_dir: Path, saved: Dict[str, Path], company: str) -> None:
        meta = self.store.read_meta(run_dir)
        try:
            status = flow.run_flow(
                ledger=str(saved["ledger"]),
                ledger_mapping=str(saved["ledger_mapping"]),
                balance=str(saved["balance"]) if "balance" in saved else None,
                balance_mapping=str(saved["balance_mapping"]) if "balance_mapping" in saved else None,
                company=company or None,
                out_dir=str(run_dir / "out"),
            )
            meta["state"] = str(status.get("state") or "error")
            meta["error"] = status.get("error")
            meta["counts"] = status.get("counts")
        except Exception as exc:  # 兜底：流程里不该抛到这里，抛了也要留下记录
            meta["state"] = "error"
            meta["error"] = "%s: %s" % (type(exc).__name__, exc)
            try:
                (run_dir / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
        finally:
            meta["finished_at"] = now_iso()
            try:
                self.store.write_meta(run_dir, meta)
            finally:
                with self._lock:
                    self._threads.pop(run_dir.name, None)

    def wait_for_run(self, run_id: str, timeout: float = 60.0) -> Optional[Dict[str, Any]]:
        """测试 / 脚本用：等一次运行结束（轮询 run.json）。"""
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            detail = self.get_run(run_id)
            if detail is not None and detail["run"].get("state") != "running":
                return detail
            time.sleep(0.05)
        return None

    # ------------------------------------------------------------------ lint run
    def create_lint_run(self, files: Dict[str, List[dict]], fields: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        findings_part = _first(files.get("findings"))
        corpus_parts = files.get("corpus") or []
        if not findings_part:
            return 400, {"error": "缺少 findings JSON 文件"}
        if not corpus_parts:
            return 400, {"error": "至少上传一个原文语料文件（.txt / .md / .csv / .tsv / .json）"}
        try:
            min_len = int(fields.get("min_len") or 6)
        except ValueError:
            return 400, {"error": "min_len 必须是整数"}
        if min_len < 1:
            return 400, {"error": "min_len 至少是 1"}

        flow._ensure_sibling_src()
        try:
            from evidence_lint.core import Corpus, lint_findings
        except ImportError as exc:
            return 500, {"error": "找不到 evidence-lint：%s" % exc}

        run_dir = self.store.create("lint")
        inputs_dir = run_dir / "inputs"
        corpus_dir = inputs_dir / "corpus"
        corpus_dir.mkdir(parents=True)
        (inputs_dir / "findings.json").write_bytes(findings_part["data"])
        corpus_names: List[str] = []
        for index, part in enumerate(corpus_parts, start=1):
            name = safe_filename(part["filename"], "corpus-%02d.txt" % index)
            if Path(name).suffix.lower() not in CORPUS_SUFFIXES:
                name = name + ".txt"
            path = unique_path(corpus_dir / name)
            path.write_bytes(part["data"])
            corpus_names.append(path.name)

        meta = self.store.read_meta(run_dir)
        meta["inputs"] = {
            "findings": findings_part["filename"] or "findings.json",
            "corpus": corpus_names,
            "min_len": min_len,
        }
        try:
            findings = json.loads(findings_part["data"].decode("utf-8-sig"))
            if isinstance(findings, dict):
                findings = findings.get("findings")
            if not isinstance(findings, list):
                raise ValueError("findings 必须是 JSON 数组，或含 findings 数组的对象")
            corpus = Corpus.from_paths([str(corpus_dir)])
            if len(corpus) == 0:
                raise ValueError("语料里没有可读的文本文件")
            reports = lint_findings(findings, corpus, min_len=min_len)
        except Exception as exc:
            meta.update({"state": "error", "error": str(exc), "finished_at": now_iso()})
            self.store.write_meta(run_dir, meta)
            return 400, {"error": "引文回查失败：%s" % exc, "run_id": run_dir.name}

        failed = sum(1 for report in reports if not report.ok)
        payload = {
            "ok": failed == 0,
            "findings": len(reports),
            "passed": len(reports) - failed,
            "failed": failed,
            "results": [report.to_dict() for report in reports],
        }
        (run_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        meta.update({
            "state": "done",
            "findings": payload["findings"],
            "passed": payload["passed"],
            "failed": payload["failed"],
            "finished_at": now_iso(),
        })
        self.store.write_meta(run_dir, meta)
        return 200, {"run_id": run_dir.name, "run": meta, "result": payload}

    def create_lint_example_run(self) -> Tuple[int, Dict[str, Any]]:
        findings_path = LINT_EXAMPLES_DIR / "findings.sample.json"
        corpus_dir = LINT_EXAMPLES_DIR / "corpus"
        if not findings_path.is_file() or not corpus_dir.is_dir():
            return 404, {"error": "找不到 evidence-lint 的合成样例（%s）" % LINT_EXAMPLES_DIR}
        corpus_parts = [
            {"name": "corpus", "filename": p.name, "is_file": True, "data": p.read_bytes()}
            for p in sorted(corpus_dir.iterdir()) if p.is_file()
        ]
        files = {
            "findings": [{"name": "findings", "filename": findings_path.name, "is_file": True,
                          "data": findings_path.read_bytes()}],
            "corpus": corpus_parts,
        }
        return self.create_lint_run(files, {})


class WorkbenchServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "OpenAuditWorkbench/" + flow.VERSION
    app: WorkbenchApp = None  # type: ignore  # 由 create_server 绑定子类

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[workbench] %s - %s\n" % (self.address_string(), fmt % args))

    # ------------------------------------------------------------------ 发送
    def _send(self, code: int, body: bytes, content_type: str,
              extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, payload: Any) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, code: int, message: str) -> None:
        self._json(code, {"error": message})

    # ------------------------------------------------------------------ 路由
    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as exc:
            traceback.print_exc()
            self._error(500, "服务器内部错误：%s" % exc)

    def do_POST(self) -> None:
        try:
            self._route_post()
        except MultipartError as exc:
            self._error(400, str(exc))
        except Exception as exc:
            traceback.print_exc()
            self._error(500, "服务器内部错误：%s" % exc)

    def _route_get(self) -> None:
        path = urlsplit(self.path).path
        app = self.app
        if path in ("/", "/index.html"):
            page = STATIC_DIR / "index.html"
            if not page.is_file():
                self._error(500, "找不到前端页面：%s" % page)
                return
            self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._json(200, app.health())
            return
        if path == "/api/runs":
            self._json(200, {"runs": app.list_runs()})
            return
        if path.startswith("/api/runs/"):
            segments = [unquote(part) for part in path[len("/api/runs/"):].split("/") if part]
            if len(segments) == 1:
                detail = app.get_run(segments[0])
                if detail is None:
                    self._error(404, "找不到这次运行")
                    return
                self._json(200, detail)
                return
            if len(segments) == 3 and segments[1] == "files":
                file_path = app.open_artifact(segments[0], segments[2])
                if file_path is None:
                    self._error(404, "找不到这个文件")
                    return
                mime = MIME.get(file_path.suffix.lower(), "application/octet-stream")
                self._send(200, file_path.read_bytes(), mime,
                           {"Content-Disposition": _content_disposition(file_path.name)})
                return
        self._error(404, "没有这个地址：%s" % path)

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise MultipartError("Content-Length 不合法")
        if length <= 0:
            raise MultipartError("请求体为空")
        if length > self.app.max_upload:
            raise MultipartError("上传太大（%d 字节，上限 %d 字节）" % (length, self.app.max_upload))
        return self.rfile.read(length)

    def _route_post(self) -> None:
        path = urlsplit(self.path).path
        app = self.app
        if path == "/api/runs":
            body = self._read_body()
            files, fields = split_parts(parse_multipart(self.headers.get("Content-Type", ""), body))
            code, payload = app.create_flow_run(files, fields)
            self._json(code, payload)
            return
        if path == "/api/runs/example":
            code, payload = app.create_example_run()
            self._json(code, payload)
            return
        if path == "/api/mapping/suggest":
            body = self._read_body()
            files, fields = split_parts(parse_multipart(self.headers.get("Content-Type", ""), body))
            code, payload = app.suggest_mapping(files, fields)
            self._json(code, payload)
            return
        if path == "/api/lint":
            body = self._read_body()
            files, fields = split_parts(parse_multipart(self.headers.get("Content-Type", ""), body))
            code, payload = app.create_lint_run(files, fields)
            self._json(code, payload)
            return
        if path == "/api/lint/example":
            code, payload = app.create_lint_example_run()
            self._json(code, payload)
            return
        self._error(404, "没有这个地址：%s" % path)


def create_server(host: str = "127.0.0.1", port: int = 8765, runs_dir: Any = "workbench-runs",
                  max_upload: int = MAX_UPLOAD) -> WorkbenchServer:
    app = WorkbenchApp(runs_dir, max_upload=max_upload)
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = WorkbenchServer((host, port), handler)
    server.app = app  # type: ignore[attr-defined]
    return server
