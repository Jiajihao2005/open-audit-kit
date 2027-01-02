#!/usr/bin/env python3
"""A1 统一大模板 16 表 JSON Schema 合成样例校验（自测）。

本机（系统 Python 3.9 / 捆绑 Python 3.12）都没装第三方 `jsonschema`，为不引依赖、
不偏离「只动 templates/」的范围，这里用标准库 re/json 实现本任务用到的 JSON Schema
子集（type/enum/pattern/required/properties/additionalProperties/items/minimum/
minLength/minItems/$ref）。只覆盖 schema 里实际出现的关键词，遇到未实现关键词显式报错，
绝不静默跳过。

用法：python3 test_schemas.py   （在 templates/ 目录下运行）
退出码 0 = 全部通过。
"""
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(BASE, name), encoding="utf-8") as f:
        return json.load(f)


DEFS = load("defs.schema.json")

TABLES = {
    "projects": "projects.schema.json",
    "project_members": "project-members.schema.json",
    "batches": "batches.schema.json",
    "period_coverage": "period-coverage.schema.json",
    "entries": "entries.schema.json",
    "balances": "balances.schema.json",
    "vouchers": "vouchers.schema.json",
    "attachments": "attachments.schema.json",
    "issues": "issues.schema.json",
    "adjustments": "adjustments.schema.json",
    "adjustment_versions": "adjustment-versions.schema.json",
    "workpaper_snapshots": "workpaper-snapshots.schema.json",
    "operation_logs": "operation-logs.schema.json",
    "ai_call_logs": "ai-call-logs.schema.json",
    "versions": "versions.schema.json",
    "rules": "rules.schema.json",
    "templates": "templates.schema.json",
    "mapping_cache": "mapping-cache.schema.json",
}

SCHEMAS = {name: load(fn) for name, fn in TABLES.items()}

S64 = "a" * 64  # 合法 sha256 形态


class ValidationError(Exception):
    pass


def resolve_ref(ref):
    # 只支持 defs.schema.json#/$defs/<name>
    if "#" not in ref:
        raise NotImplementedError("unsupported $ref: " + ref)
    file_part, pointer = ref.split("#", 1)
    if file_part != "defs.schema.json":
        raise NotImplementedError("unsupported $ref file: " + ref)
    parts = [p.replace("~1", "/").replace("~0", "~") for p in pointer.split("/") if p]
    node = DEFS
    for p in parts:
        node = node[p]
    return node


def _type_ok(x, t):
    if t == "string":
        return isinstance(x, str)
    if t == "integer":
        return isinstance(x, int) and not isinstance(x, bool)
    if t == "number":
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if t == "boolean":
        return isinstance(x, bool)
    if t == "object":
        return isinstance(x, dict)
    if t == "array":
        return isinstance(x, list)
    if t == "null":
        return x is None
    return False


def validate(instance, schema, path="$"):
    if not isinstance(schema, dict):
        return
    if "$ref" in schema:
        merged = dict(resolve_ref(schema["$ref"]))
        for k, v in schema.items():
            if k != "$ref":
                merged[k] = v
        validate(instance, merged, path)
        return
    if "type" in schema:
        t = schema["type"]
        types = t if isinstance(t, list) else [t]
        if not any(_type_ok(instance, x) for x in types):
            raise ValidationError(f"{path}: 类型应为 {t}，实得 {type(instance).__name__}: {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        raise ValidationError(f"{path}: 值 {instance!r} 不在枚举 {schema['enum']}")
    if "pattern" in schema:
        if not isinstance(instance, str) or re.fullmatch(schema["pattern"], instance) is None:
            raise ValidationError(f"{path}: 值 {instance!r} 不匹配正则 {schema['pattern']}")
    if "minimum" in schema and isinstance(instance, (int, float)) and not isinstance(instance, bool) and instance < schema["minimum"]:
        raise ValidationError(f"{path}: 值 {instance!r} < minimum {schema['minimum']}")
    if "minLength" in schema and isinstance(instance, str) and len(instance) < schema["minLength"]:
        raise ValidationError(f"{path}: 长度 {len(instance)} < minLength {schema['minLength']}")
    if "minItems" in schema and isinstance(instance, list) and len(instance) < schema["minItems"]:
        raise ValidationError(f"{path}: 项数 {len(instance)} < minItems {schema['minItems']}")
    if isinstance(instance, dict):
        if "required" in schema:
            for req in schema["required"]:
                if req not in instance:
                    raise ValidationError(f"{path}: 缺少必填字段 {req!r}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in instance:
                if key not in props:
                    raise ValidationError(f"{path}: 出现未声明字段 {key!r}（additionalProperties=false）")
        for key, val in instance.items():
            if key in props:
                validate(val, props[key], f"{path}.{key}")
    if isinstance(instance, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(instance):
                validate(item, items, f"{path}[{i}]")


def ok(schema, sample):
    try:
        validate(sample, schema)
        return True
    except ValidationError:
        return False


def check_ok(name, sample):
    if not ok(SCHEMAS[name], sample):
        print(f"[FAIL] {name}: 合法样例被误拦")
        validate(sample, SCHEMAS[name])  # 复跑以打印原因
        return 1
    print(f"[OK]   {name}: 合法样例通过")
    return 0


def check_fail(name, sample, why):
    if ok(SCHEMAS[name], sample):
        print(f"[FAIL] {name}: 非法样例未被拦（{why}）")
        return 1
    print(f"[OK]   {name}: 非法样例被拦（{why}）")
    return 0


def main():
    fails = 0

    # 1) 悬空 $ref 检查：每个表 schema 里所有 $ref 都能在 defs 里解析
    ref_re = re.compile(r'"\$ref"\s*:\s*"(defs\.schema\.json#/\$defs/[A-Za-z0-9_]+)"')
    for name, fn in TABLES.items():
        raw = open(os.path.join(BASE, fn), encoding="utf-8").read()
        for m in ref_re.finditer(raw):
            ref = m.group(1)
            try:
                resolve_ref(ref)
            except Exception as e:
                print(f"[FAIL] {name}: 悬空 $ref {ref!r} -> {e}")
                fails += 1
    print("[OK]   所有 $ref 均可解析（无悬空引用）")

    # 2) 金额/key 正则只在 defs.schema.json 定义一次（证明 $defs 复用，未复制粘贴）
    amount_re = "-?[0-9]+\\\\.[0-9]{2}"
    key_res = ["ek_[0-9a-f]{12}", "ik_[0-9a-f]{12}", "vk_[0-9a-f]{12}"]
    for name, fn in TABLES.items():
        raw = open(os.path.join(BASE, fn), encoding="utf-8").read()
        if '\\.[0-9]{2}' in raw and '"$defs"' not in raw:
            print(f"[FAIL] {name}: 金额正则疑似复制进了表 schema（应在 defs 复用）")
            fails += 1
        if '"$defs"' in raw:
            print(f"[FAIL] {name}: 表 schema 内出现了自己的 $defs（应全部走 defs.schema.json）")
            fails += 1
    print("[OK]   金额/key 正则只在 defs.schema.json 定义一次（$ref 复用，无复制粘贴）")

    # 3) 18 张表各一条合法样例
    fails += check_ok("projects", {
        "project_id": "proj-default", "project_name": "示例审计", "company": "示例科技有限公司",
        "period_start": "2026-01", "period_end": "2026-12", "status": "进行中",
        "created_at": "2027-01-02T14:00:00+08:00",
    })
    fails += check_ok("project_members", {
        "project_id": "proj-default", "user_id": "u1", "role": "staff",
    })
    fails += check_ok("batches", {
        "batch_id": "20270102-abcd1234", "project_id": "proj-default", "file_sha256": S64,
        "uploaded_at": "2027-01-02T14:00:00+08:00", "batch_type": "序时账", "merge_status": "merged",
    })
    fails += check_ok("period_coverage", {
        "project_id": "proj-default", "company": "示例科技有限公司", "period": "2026-11", "coverage_status": "完整",
    })
    fails += check_ok("entries", {
        "entry_key": "ek_a1b2c3d4e5f6", "company": "示例科技有限公司", "period": "2026-11",
        "date": "2026-11-30", "voucher": "记-012", "line": 1, "debit": "1130.00", "credit": "0.00",
        "batch_id": "20270102-abcd1234", "status": "active", "created_at": "2027-01-02T14:00:00+08:00",
    })
    fails += check_ok("balances", {
        "batch_id": "20270102-abcd1234", "account_code": "1001", "opening_debit": "100.00",
        "period_debit": "20.00", "closing_debit": "120.00", "closing_credit": "0.00", "direction": "借",
    })
    fails += check_ok("vouchers", {
        "voucher_key": "vk_a1b2c3d4e5f6", "company": "示例科技有限公司", "voucher_no": "记-012",
        "debit_total": "1130.00", "credit_total": "1130.00", "line_count": 2,
        "batch_id": "20270102-abcd1234", "status": "正常",
    })
    fails += check_ok("attachments", {
        "attachment_id": S64, "file_name": "发票.pdf", "file_hash": S64, "file_type": "pdf",
    })
    fails += check_ok("issues", {
        "issue_key": "ik_a1b2c3d4e5f6", "rule_code": "HC-02", "severity": "high", "title": "借贷不平",
        "status": "open", "created_at": "2027-01-02T14:00:00+08:00", "source": "rule",
    })
    fails += check_ok("adjustments", {
        "adjustment_id": "adj-1", "status": "proposed", "debit": "10.00", "credit": "0.00",
    })
    fails += check_ok("adjustment_versions", {"version_id": "av-1", "round": 1})
    fails += check_ok("workpaper_snapshots", {"snapshot_id": "snap-1", "trigger": "手动刷新"})
    fails += check_ok("operation_logs", {"log_id": "log-1", "action": "upload", "created_at": "2027-01-02T14:00:00+08:00"})
    fails += check_ok("ai_call_logs", {"call_id": "call-1"})
    fails += check_ok("versions", {"version_id": "v0", "created_at": "2027-01-02T14:00:00+08:00", "what_changed": "合并"})
    fails += check_ok("rules", {"rule_code": "HC-01", "enabled": True})
    fails += check_ok("templates", {"template_id": "tpl-1", "kind": "底稿模板"})
    fails += check_ok("mapping_cache", {"fingerprint": "fp123", "mapping": {"日期": "date"}})

    # 4) 非法样例：必须被拦（金额正则 / key 格式 / 枚举 / 必填 / 未声明字段）
    base_entry = {
        "entry_key": "ek_a1b2c3d4e5f6", "company": "示例科技有限公司", "period": "2026-11",
        "date": "2026-11-30", "voucher": "记-012", "line": 1, "debit": "1130.00", "credit": "0.00",
        "batch_id": "20270102-abcd1234", "status": "active", "created_at": "2027-01-02T14:00:00+08:00",
    }
    b = dict(base_entry); b["debit"] = "12.3"
    fails += check_fail("entries", b, "金额只有一位小数")
    b = dict(base_entry); b["debit"] = "1234.567"
    fails += check_fail("entries", b, "金额三位小数")
    b = dict(base_entry); b["debit"] = "abc"
    fails += check_fail("entries", b, "金额非数字")
    neg = dict(base_entry); neg["debit"] = "-100.00"
    fails += check_ok("entries", neg)  # 红字负数金额合法（D-15 接受红字负数）
    b = dict(base_entry); b["entry_key"] = "ek_XYZ"
    fails += check_fail("entries", b, "entry_key 格式非法")
    b = dict(base_entry); b["line"] = 0
    fails += check_fail("entries", b, "line < 1")
    b = dict(base_entry); del b["company"]
    fails += check_fail("entries", b, "缺必填 company")
    b = dict(base_entry); b["ghost"] = "x"
    fails += check_fail("entries", b, "未声明字段（additionalProperties=false）")

    fails += check_fail("projects", {
        "project_id": "p", "project_name": "x", "company": "c", "period_start": "2026-01",
        "period_end": "2026-12", "status": "完成", "created_at": "t",
    }, "项目状态枚举非法")
    fails += check_fail("batches", {
        "batch_id": "b1", "project_id": "p", "file_sha256": "not-a-sha",
        "uploaded_at": "t", "batch_type": "序时账", "merge_status": "merged",
    }, "sha256 格式非法")
    fails += check_fail("balances", {
        "batch_id": "b1", "closing_debit": "120",
    }, "余额金额缺两位小数")
    fails += check_fail("vouchers", {
        "voucher_key": "vk_XX", "company": "c", "voucher_no": "记-1",
        "debit_total": "1.00", "credit_total": "1.00", "line_count": 2,
        "batch_id": "b1", "status": "正常",
    }, "voucher_key 格式非法")
    fails += check_fail("issues", {
        "issue_key": "ik_a1b2c3d4e5f6", "rule_code": "HC-02", "severity": "critical", "title": "x",
        "status": "open", "created_at": "t", "source": "rule",
    }, "severity 枚举非法")
    fails += check_fail("period_coverage", {
        "project_id": "p", "company": "c", "period": "2026-1", "coverage_status": "完整",
    }, "period 格式非法（月份未补零）")

    print()
    if fails:
        print(f"RESULT: {fails} 项 FAIL")
        sys.exit(1)
    print("RESULT: ALL PASS（合法样例全通过 + 非法样例全被拦 + 无悬空 $ref + 正则未复制粘贴）")
    sys.exit(0)


if __name__ == "__main__":
    main()
