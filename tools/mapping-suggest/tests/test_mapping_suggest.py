"""mapping-suggest 测试：用本地假 AI HTTP 服务器，不联网、不花钱。"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SRC = REPO / "tools" / "mapping-suggest" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mapping_suggest import ai, cache, cli, profile, suggest  # noqa: E402
from mapping_suggest.suggest import SuggestError, remember_mapping, suggest_mapping  # noqa: E402

EXAMPLES = REPO / "tools" / "worksheet-builder" / "examples"
LEDGER = EXAMPLES / "ledger-2026-07.xlsx"
BALANCE = EXAMPLES / "balance-2026-07.xlsx"
LEDGER_MAPPING = json.loads((EXAMPLES / "ledger-mapping.json").read_text(encoding="utf-8"))
BALANCE_MAPPING = json.loads((EXAMPLES / "balance-mapping.json").read_text(encoding="utf-8"))

ENV_KEYS = ("OAK_AI_PROTOCOL", "OAK_AI_BASE_URL", "OAK_AI_MODEL", "OAK_AI_API_KEY",
            "OAK_AI_TIMEOUT", "OAK_AI_CACHE_DIR")


class FakeAI:
    """本地假 AI 端点：按顺序吐出预设回复；记录每次请求（path / headers / body）。"""

    def __init__(self, replies, protocol="openai"):
        self.replies = list(replies)
        self.requests = []
        self.protocol = protocol
        self.last = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.requests.append({
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                })
                if outer.replies:
                    reply = outer.replies.pop(0)
                    outer.last = reply
                elif outer.last is not None:
                    reply = outer.last  # 没预设了：重复最后一个回复（模拟 AI 一直给同样的答案）
                else:
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 200
                if isinstance(reply, tuple):
                    status, reply = reply
                data = reply if isinstance(reply, bytes) else json.dumps(reply, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # 安静
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.port

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def ai_reply(text, protocol="openai"):
    """把一段模型输出的文字包成对应协议的响应体。"""
    if protocol == "anthropic":
        return {"content": [{"type": "text", "text": text}]}
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def ledger_obj(**overrides):
    obj = {
        "sheet": "序时账",
        "data_start_row": 3,
        "company": "示例科技有限公司",
        "scope": "full_ledger",
        "columns": {
            "date": "B", "voucher_type": "C", "voucher": "D", "summary": "E",
            "account_code": "F", "account_name": "G", "debit": "H", "credit": "I",
            "aux": {"往来单位": "J", "部门": "K"},
        },
        "skip_rows_if_contains": ["合计", "本年累计"],
        "uncertain": [],
        "notes": [],
    }
    obj.update(overrides)
    return obj


def balance_obj(**overrides):
    obj = {
        "sheet": "科目余额表",
        "data_start_row": 3,
        "period": "2026-07",
        "company": "示例科技有限公司",
        "columns": {
            "account_code": "A", "account_name": "B",
            "opening_debit": "C", "opening_credit": "D",
            "debit": "E", "credit": "F",
            "ending_debit": "G", "ending_credit": "H",
        },
        "skip_rows_if_contains": ["合计", "总计"],
        "uncertain": [],
        "notes": [],
    }
    obj.update(overrides)
    return obj


class Base(unittest.TestCase):
    def setUp(self):
        self._saved_env = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        self.tmp = Path(tempfile.mkdtemp(prefix="oak-mapping-suggest-"))
        self.cache_dir = self.tmp / "cache"
        os.environ["OAK_AI_CACHE_DIR"] = str(self.cache_dir)
        self._fake = None

    def tearDown(self):
        if self._fake is not None:
            self._fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def start_fake(self, replies, protocol="openai", model="fake-model", api_key="test-key"):
        fake = FakeAI(replies, protocol=protocol)
        self._fake = fake
        os.environ["OAK_AI_PROTOCOL"] = protocol
        os.environ["OAK_AI_BASE_URL"] = fake.base_url + ("/v1" if protocol == "openai" else "")
        os.environ["OAK_AI_MODEL"] = model
        if api_key:
            os.environ["OAK_AI_API_KEY"] = api_key
        return fake

    def start_fake_text(self, texts, protocol="openai", **kwargs):
        return self.start_fake([ai_reply(text, protocol) for text in texts], protocol=protocol, **kwargs)


# ---------------------------------------------------------------------------
# 表头画像 / 指纹
# ---------------------------------------------------------------------------

class ProfileTests(Base):
    def test_profiles_header_and_columns(self):
        prof = profile.profile_workbook(LEDGER)
        self.assertEqual(prof["all_sheet_names"], ["序时账"])
        sheet = prof["sheets"][0]
        self.assertEqual(sheet["width"], 11)
        self.assertEqual(sheet["top_rows"][1]["cells"]["B"], "日期")
        self.assertEqual(sheet["top_rows"][1]["cells"]["H"], "借方金额")
        cols = {c["col"]: c for c in sheet["columns"]}
        self.assertEqual(cols["H"]["numeric"], 4)
        self.assertEqual(cols["H"]["non_empty"], 5)
        self.assertGreater(len(cols["H"]["samples"]), 0)

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            profile.profile_workbook(self.tmp / "nope.xlsx")

    def test_not_xlsx(self):
        path = self.tmp / "a.csv"
        path.write_text("a,b\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            profile.profile_workbook(path)

    def test_bad_xlsx(self):
        path = self.tmp / "bad.xlsx"
        path.write_bytes(b"not really xlsx")
        with self.assertRaises(ValueError):
            profile.profile_workbook(path)

    def test_only_sheet_unknown(self):
        with self.assertRaises(ValueError) as ctx:
            profile.profile_workbook(LEDGER, only_sheet="没有这个")
        self.assertIn("找不到 sheet", str(ctx.exception))

    def test_fingerprint_is_about_header_not_data(self):
        fp1 = profile.header_fingerprint(profile.profile_workbook(LEDGER), "ledger")
        fp2 = profile.header_fingerprint(profile.profile_workbook(LEDGER), "ledger")
        self.assertTrue(fp1.startswith("fp_"))
        self.assertEqual(fp1, fp2)
        # 同表头、不同公司名（数据变了）→ 指纹不变
        import openpyxl
        copy = self.tmp / "copy.xlsx"
        wb = openpyxl.load_workbook(LEDGER)
        wb["序时账"]["A3"] = 999  # 数据区第一格
        wb["序时账"]["E3"] = "改了摘要"
        wb.save(copy)
        fp3 = profile.header_fingerprint(profile.profile_workbook(copy), "ledger")
        self.assertEqual(fp1, fp3)
        # kind 不同 → 指纹不同
        self.assertNotEqual(fp1, profile.header_fingerprint(profile.profile_workbook(LEDGER), "balance"))


# ---------------------------------------------------------------------------
# AI 客户端
# ---------------------------------------------------------------------------

class AIClientTests(Base):
    def test_config_from_env_missing(self):
        with self.assertRaises(ai.AINotConfigured) as ctx:
            ai.config_from_env({})
        self.assertIn("OAK_AI_BASE_URL", str(ctx.exception))
        self.assertIn("OAK_AI_MODEL", str(ctx.exception))

    def test_config_from_env_bad_protocol(self):
        with self.assertRaises(ai.AINotConfigured):
            ai.config_from_env({"OAK_AI_PROTOCOL": "grpc", "OAK_AI_BASE_URL": "http://x", "OAK_AI_MODEL": "m"})

    def test_describe_hides_key(self):
        info = ai.describe({"OAK_AI_BASE_URL": "http://x", "OAK_AI_MODEL": "m", "OAK_AI_API_KEY": "secret"})
        self.assertTrue(info["configured"])
        self.assertNotIn("secret", json.dumps(info))
        not_configured = ai.describe({})
        self.assertFalse(not_configured["configured"])
        self.assertIn("OAK_AI_BASE_URL", not_configured["error"])

    def test_openai_chat_request_and_response(self):
        fake = self.start_fake_text(["hello"], protocol="openai")
        config = ai.config_from_env()
        text = ai.chat(config, "SYS", "USER")
        self.assertEqual(text, "hello")
        req = fake.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["headers"]["authorization"], "Bearer test-key")
        self.assertEqual(req["body"]["model"], "fake-model")
        self.assertEqual([m["role"] for m in req["body"]["messages"]], ["system", "user"])
        self.assertEqual(req["body"]["messages"][1]["content"], "USER")
        self.assertFalse(req["body"]["stream"])

    def test_openai_segmented_content(self):
        fake = self.start_fake([{"choices": [{"message": {"content": [{"text": "a"}, {"text": "b"}]}}]}])
        self.assertEqual(ai.chat(ai.config_from_env(), "s", "u"), "ab")
        self.assertEqual(len(fake.requests), 1)

    def test_anthropic_chat_request_and_response(self):
        fake = self.start_fake_text(["hi"], protocol="anthropic", api_key="ak")
        config = ai.config_from_env()
        self.assertEqual(config.protocol, "anthropic")
        text = ai.chat(config, "SYS", "USER")
        self.assertEqual(text, "hi")
        req = fake.requests[0]
        self.assertEqual(req["path"], "/v1/messages")
        self.assertEqual(req["headers"]["x-api-key"], "ak")
        self.assertEqual(req["body"]["system"], "SYS")
        self.assertEqual(req["body"]["messages"], [{"role": "user", "content": "USER"}])

    def test_http_error_and_non_json(self):
        self.start_fake([(401, b'{"error":"bad key"}')])
        with self.assertRaises(ai.AIError) as ctx:
            ai.chat(ai.config_from_env(), "s", "u")
        self.assertIn("HTTP 401", str(ctx.exception))
        self._fake.close()
        self.start_fake([b"<html>oops</html>"])
        with self.assertRaises(ai.AIError) as ctx2:
            ai.chat(ai.config_from_env(), "s", "u")
        self.assertIn("不是 JSON", str(ctx2.exception))

    def test_unreachable(self):
        os.environ["OAK_AI_BASE_URL"] = "http://127.0.0.1:1/v1"
        os.environ["OAK_AI_MODEL"] = "m"
        with self.assertRaises(ai.AIError):
            ai.chat(ai.config_from_env(), "s", "u")


# ---------------------------------------------------------------------------
# suggest_mapping
# ---------------------------------------------------------------------------

class SuggestLedgerTests(Base):
    def test_ledger_happy_path(self):
        fake = self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.kind, "ledger")
        self.assertEqual(result.mapping["sheet"], "序时账")
        self.assertEqual(result.mapping["data_start_row"], 3)
        self.assertEqual(result.mapping["version"], 1)
        self.assertEqual(result.mapping["columns"]["date"], "B")
        self.assertEqual(result.mapping["columns"]["aux"], {"往来单位": "J", "部门": "K"})
        self.assertEqual(result.mapping["skip_rows_if_contains"], ["合计", "本年累计"])
        self.assertEqual(result.mapping["company"], "示例科技有限公司")
        self.assertNotIn("scope", result.mapping)  # full_ledger 是默认，不写
        self.assertEqual(result.uncertain, [])
        meta = result.meta
        self.assertFalse(meta["cached"])
        self.assertEqual(meta["attempts"], 1)
        self.assertEqual(meta["model"], "fake-model")
        self.assertEqual(meta["protocol"], "openai")
        self.assertEqual(meta["prompt_version"], suggest.PROMPT_VERSION)
        self.assertEqual(len(meta["input_hash"]), 64)
        self.assertEqual(len(meta["calls"]), 1)
        self.assertTrue(meta["fingerprint"].startswith("fp_"))
        # 请求里只有表头画像，没有整表；AI 没被要求输出金额
        self.assertEqual(len(fake.requests), 1)
        body = fake.requests[0]["body"]
        user = body["messages"][1]["content"]
        self.assertIn("借方金额", user)
        self.assertIn("profile", user.lower()) if "profile" in user.lower() else None
        self.assertEqual(body["messages"][0]["content"], suggest.SYSTEM_PROMPT)
        self.assertIn("不要输出任何金额", body["messages"][0]["content"])

    def test_ledger_minimal_columns(self):
        obj = {
            "sheet": "序时账", "data_start_row": 2,
            "columns": {"date": "B", "voucher": "D", "account_code": "F", "debit": "H", "credit": "I"},
            "uncertain": [{"field": "account_code", "reason": "科目编码列的位置不太确定"}],
            "notes": ["摘要列就叫「说明」"],
        }
        self.start_fake_text([json.dumps(obj, ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(set(result.mapping["columns"]), {"date", "voucher", "account_code", "debit", "credit"})
        self.assertEqual(result.uncertain, [{"field": "account_code", "reason": "科目编码列的位置不太确定"}])
        self.assertEqual(result.notes, ["摘要列就叫「说明」"])

    def test_ledger_account_detail_scope(self):
        obj = ledger_obj(scope="account_detail")
        obj["columns"] = {"date": "B", "voucher": "D", "account_name": "G", "debit": "H", "credit": "I"}
        self.start_fake_text([json.dumps(obj, ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.mapping["scope"], "account_detail")

    def test_company_and_period_overrides(self):
        self.start_fake_text([json.dumps(ledger_obj(company="AI 读的公司"), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger", company="人给的公司")
        self.assertEqual(result.mapping["company"], "人给的公司")

    def test_code_fence_and_prose_wrapper(self):
        text = "好的，mapping 如下：\n```json\n" + json.dumps(ledger_obj(), ensure_ascii=False) + "\n```\n请确认。"
        self.start_fake_text([text])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.mapping["columns"]["debit"], "H")

    def test_invalid_then_retry_succeeds(self):
        bad = ledger_obj(columns={"date": "B"})  # 缺 voucher / debit / credit
        fake = self.start_fake_text([json.dumps(bad, ensure_ascii=False), json.dumps(ledger_obj(), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.mapping["columns"]["voucher"], "D")
        self.assertEqual(result.meta["attempts"], 2)
        self.assertEqual(len(fake.requests), 2)
        retry_user = fake.requests[1]["body"]["messages"][1]["content"]
        self.assertIn("没有通过校验", retry_user)
        self.assertNotEqual(result.meta["calls"][0]["input_hash"], result.meta["calls"][1]["input_hash"])
        self.assertEqual(result.meta["input_hash"], result.meta["calls"][0]["input_hash"])

    def test_retry_exhausted(self):
        bad = ledger_obj(columns={"date": "B"})
        self.start_fake_text([json.dumps(bad, ensure_ascii=False), json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("试了 2 次", str(ctx.exception))

    def test_non_json_output(self):
        fake = self.start_fake_text(["我不知道", "我也不知道"])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("不是 JSON", str(ctx.exception))
        self.assertEqual(len(fake.requests), 2)

    def test_sheet_not_in_workbook_rejected(self):
        bad = ledger_obj(sheet="Sheet1")
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("不在这次看过的 sheet 里", str(ctx.exception))

    def test_column_beyond_width_rejected(self):
        bad = ledger_obj()
        bad["columns"]["debit"] = "Z"
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("超出表宽", str(ctx.exception))

    def test_duplicate_column_rejected(self):
        bad = ledger_obj()
        bad["columns"]["credit"] = "H"
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("同一列", str(ctx.exception))

    def test_bad_start_row_rejected(self):
        bad = ledger_obj(data_start_row=1)
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError):
            suggest_mapping(LEDGER, "ledger")

    def test_not_configured(self):
        with self.assertRaises(ai.AINotConfigured) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("OAK_AI_BASE_URL", str(ctx.exception))

    def test_only_sheet_restricts_allowed_sheets(self):
        # 只看「序时账」：AI 选了别的 sheet 不认
        bad = ledger_obj(sheet="Sheet1")
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger", only_sheet="序时账")
        self.assertIn("不在这次看过的 sheet 里", str(ctx.exception))

    def test_non_integer_start_row_rejected(self):
        bad = ledger_obj(data_start_row=3.5)
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError) as ctx:
            suggest_mapping(LEDGER, "ledger")
        self.assertIn("data_start_row", str(ctx.exception))
        self._fake.close()
        bad_bool = ledger_obj(data_start_row=True)
        self.start_fake_text([json.dumps(bad_bool, ensure_ascii=False)])
        with self.assertRaises(SuggestError):
            suggest_mapping(LEDGER, "ledger")

    def test_unknown_kind(self):
        with self.assertRaises(SuggestError):
            suggest_mapping(LEDGER, "journal")

    def test_missing_file_becomes_suggest_error(self):
        with self.assertRaises(SuggestError):
            suggest_mapping(self.tmp / "nope.xlsx", "ledger")

    def test_ai_only_sees_header_profile_not_whole_sheet(self):
        # 序时账有 9 条数据行；画像只取前 12 行，且样例最多 5 个
        prof = profile.profile_workbook(LEDGER)
        self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        suggest_mapping(LEDGER, "ledger")
        user = self._fake.requests[0]["body"]["messages"][1]["content"]
        self.assertIn('"width": 11', user)
        self.assertNotIn('"scanned_rows": 999', user)
        self.assertLessEqual(len(user), 8000)
        self.assertEqual(prof["sheets"][0]["scanned_rows"], 11)


class SuggestBalanceTests(Base):
    def test_balance_happy_path(self):
        self.start_fake_text([json.dumps(balance_obj(), ensure_ascii=False)])
        result = suggest_mapping(BALANCE, "balance")
        self.assertEqual(result.mapping["sheet"], "科目余额表")
        self.assertEqual(result.mapping["period"], "2026-07")
        self.assertEqual(result.mapping["columns"]["ending_credit"], "H")
        self.assertNotIn("aux", result.mapping["columns"])
        self.assertNotIn("scope", result.mapping)
        self.assertEqual(result.meta["kind"], "balance")

    def test_balance_missing_period_retry_with_override(self):
        bad = balance_obj(period=None, uncertain=[{"field": "period", "reason": "标题是「2026年7月」我读不准"}])
        self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        with self.assertRaises(SuggestError):
            suggest_mapping(BALANCE, "balance")  # 没给 period，validate 不过
        self._fake.close()
        fake = self.start_fake_text([json.dumps(bad, ensure_ascii=False)])
        result = suggest_mapping(BALANCE, "balance", period="2026-07")
        self.assertEqual(result.mapping["period"], "2026-07")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(result.uncertain[0]["field"], "period")

    def test_balance_period_override_wins(self):
        self.start_fake_text([json.dumps(balance_obj(period="2026-06"), ensure_ascii=False)])
        result = suggest_mapping(BALANCE, "balance", period="2026-07")
        self.assertEqual(result.mapping["period"], "2026-07")

    def test_balance_aux_dropped(self):
        obj = balance_obj()
        obj["columns"]["aux"] = {"部门": "A"}
        self.start_fake_text([json.dumps(obj, ensure_ascii=False)])
        result = suggest_mapping(BALANCE, "balance")
        self.assertNotIn("aux", result.mapping["columns"])

    def test_anthropic_protocol_end_to_end(self):
        fake = self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)], protocol="anthropic")
        os.environ["OAK_AI_BASE_URL"] = fake.base_url  # 无 /v1，客户端自己补
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.mapping["columns"]["date"], "B")
        self.assertEqual(result.meta["protocol"], "anthropic")
        self.assertEqual(fake.requests[0]["path"], "/v1/messages")


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------

class CacheTests(Base):
    def test_remember_then_cache_hit_without_ai(self):
        remember_mapping(LEDGER, "ledger", LEDGER_MAPPING, source="cli", model="m1",
                         prompt_version=suggest.PROMPT_VERSION, notes=["n"], uncertain=[])
        # 不配 AI 也能命中缓存
        result = suggest_mapping(LEDGER, "ledger")
        self.assertTrue(result.meta["cached"])
        self.assertEqual(result.meta["attempts"], 0)
        self.assertEqual(result.meta["input_hash"], "")
        self.assertEqual(result.mapping["columns"], LEDGER_MAPPING["columns"])
        self.assertEqual(result.notes, ["n"])
        cache_data = json.loads((self.cache_dir / "mapping-cache.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cache_data["entries"]), 1)

    def test_same_header_different_file_hits_cache(self):
        remember_mapping(LEDGER, "ledger", LEDGER_MAPPING)
        import openpyxl
        copy = self.tmp / "另一家公司.xlsx"
        wb = openpyxl.load_workbook(LEDGER)
        wb["序时账"]["A3"] = 1
        wb["序时账"]["E3"] = "完全不同的摘要"
        wb.save(copy)
        result = suggest_mapping(copy, "ledger")
        self.assertTrue(result.meta["cached"])

    def test_no_cache_flag_forces_ai(self):
        remember_mapping(LEDGER, "ledger", LEDGER_MAPPING)
        self.start_fake_text([json.dumps(ledger_obj(company="新公司"), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger", use_cache=False)
        self.assertFalse(result.meta["cached"])
        self.assertEqual(result.mapping["company"], "新公司")

    def test_cache_kind_mismatch_not_used(self):
        remember_mapping(LEDGER, "ledger", LEDGER_MAPPING)
        self.start_fake_text([json.dumps(balance_obj(), ensure_ascii=False)])
        result = suggest_mapping(BALANCE, "balance")
        self.assertFalse(result.meta["cached"])
        self.assertEqual(result.mapping["sheet"], "科目余额表")
        # 同一份余额表按 ledger 提时，也不会误用 balance 的缓存条目
        remember_mapping(BALANCE, "balance", BALANCE_MAPPING)
        as_ledger = ledger_obj(sheet="科目余额表", data_start_row=2, columns={
            "date": "A", "voucher": "B", "account_code": "C", "debit": "E", "credit": "F"})
        self.start_fake_text([json.dumps(as_ledger, ensure_ascii=False)])
        result2 = suggest_mapping(BALANCE, "ledger")
        self.assertFalse(result2.meta["cached"])

    def test_cache_entry_validated_again(self):
        # 缓存里塞一份不合法的 mapping → 不用它，改走 AI
        fp = profile.header_fingerprint(profile.profile_workbook(LEDGER), "ledger")
        cache.remember(fp, "ledger", {"version": 1, "sheet": "序时账", "data_start_row": 3, "columns": {"date": "B"}})
        self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertFalse(result.meta["cached"])
        self.assertEqual(result.mapping["columns"]["voucher"], "D")

    def test_remember_unreadable_file_returns_none(self):
        self.assertIsNone(remember_mapping(self.tmp / "nope.xlsx", "ledger", LEDGER_MAPPING))

    def test_corrupt_cache_file_is_tolerated(self):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "mapping-cache.json").write_text("{not json", encoding="utf-8")
        self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        result = suggest_mapping(LEDGER, "ledger")
        self.assertEqual(result.mapping["columns"]["debit"], "H")

    def test_cache_dir_env_override(self):
        self.assertEqual(cache.cache_dir(), self.cache_dir)
        self.assertEqual(cache.cache_file(), self.cache_dir / "mapping-cache.json")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class CliTests(Base):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cli_writes_mapping_and_suggest_and_remember(self):
        self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        out_path = self.tmp / "out" / "mapping.json"
        code, stdout, stderr = self.run_cli([str(LEDGER), "--kind", "ledger", "--out", str(out_path), "--remember"])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(out_path.exists())
        written = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(written["columns"]["date"], "B")
        self.assertEqual(written["data_start_row"], 3)
        suggest_path = out_path.with_suffix(".suggest.json")
        self.assertTrue(suggest_path.exists())
        doc = json.loads(suggest_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["meta"]["attempts"], 1)
        self.assertEqual(doc["mapping"], written)
        self.assertIn("AI", stdout)
        self.assertIn("已记住", stdout)
        # 第二次（同格式）0 次 AI：假服务器已无回复，若再调就会报错
        out2 = self.tmp / "mapping2.json"
        code2, stdout2, stderr2 = self.run_cli([str(LEDGER), "-k", "ledger", "-o", str(out2)])
        self.assertEqual(code2, 0, stderr2)
        self.assertIn("缓存", stdout2)
        self.assertEqual(json.loads(out2.read_text(encoding="utf-8")), written)

    def test_cli_default_out_path(self):
        self.start_fake_text([json.dumps(balance_obj(), ensure_ascii=False)])
        local_balance = self.tmp / "balance.xlsx"
        shutil.copy(BALANCE, local_balance)
        code, _, stderr = self.run_cli([str(local_balance), "-k", "balance"])
        self.assertEqual(code, 0, stderr)
        out_path = local_balance.with_suffix(".mapping.json")
        self.assertTrue(out_path.exists())
        self.assertTrue(out_path.with_suffix(".suggest.json").exists())

    def test_cli_not_configured_exit_2(self):
        code, _, stderr = self.run_cli([str(LEDGER), "-k", "ledger", "-o", str(self.tmp / "m.json")])
        self.assertEqual(code, 2)
        self.assertIn("OAK_AI_BASE_URL", stderr)

    def test_cli_bad_output_exit_2(self):
        self.start_fake_text(["不是 JSON", "还不是 JSON"])
        code, _, stderr = self.run_cli([str(LEDGER), "-k", "ledger", "-o", str(self.tmp / "m.json")])
        self.assertEqual(code, 2)
        self.assertIn("mapping-suggest:", stderr)

    def test_cli_period_override(self):
        self.start_fake_text([json.dumps(balance_obj(period=None), ensure_ascii=False)])
        out_path = self.tmp / "b.json"
        code, _, stderr = self.run_cli([str(BALANCE), "-k", "balance", "--period", "2026-07", "-o", str(out_path)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(out_path.read_text(encoding="utf-8"))["period"], "2026-07")

    def test_ai_mapping_feeds_ledger_standard_cli(self):
        """端到端：AI 提的 mapping 直接喂给 ledger-standard，能跑通。"""
        sys.path.insert(0, str(REPO / "tools" / "ledger-standard" / "src"))
        from ledger_standard.cli import main as ledger_main
        self.start_fake_text([json.dumps(ledger_obj(), ensure_ascii=False)])
        mapping_path = self.tmp / "mapping.json"
        code, _, stderr = self.run_cli([str(LEDGER), "-k", "ledger", "-o", str(mapping_path)])
        self.assertEqual(code, 0, stderr)
        out_dir = self.tmp / "ledger-out"
        buf = io.StringIO()
        with redirect_stdout(buf):
            lcode = ledger_main([str(LEDGER), "-m", str(mapping_path), "-o", str(out_dir), "--fail-on", "never"])
        self.assertIn(lcode, (0, 1), buf.getvalue())
        self.assertTrue((out_dir / "standard_entries.csv").exists())


if __name__ == "__main__":
    unittest.main()
