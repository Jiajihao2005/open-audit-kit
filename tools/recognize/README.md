# shenji-recognize（A3 上传批次与识别防呆）

把一份序时账 / 科目余额表 xlsx 识别成 store 里的一个批次，并在入库前做防呆：

```
xlsx → sha256/size → 查重 → 建批次(received) → 识别(公司/税号/期间/行数)
     → 项目绑定校验 → blocked / previewing（整包替换预览）
```

## 复用（不重造）

- 表头画像：`mapping-suggest` 的 `profile_workbook`
- 期间解析：`ledger-standard` 的 `parse_date`
- 批次落库：`shenji-store` 的 `create_batch` / `update_batch` / `find_duplicate_by_sha256` / `current_project`

## 状态机

```
received → duplicate（sha256 重复）
        → blocked（公司/税号明确不匹配）
        → previewing（等人工确认；merged 由后续确认动作触发）
```

识别拿不准（多候选/读不到）→ 进 `uncertain`，写 `batches.note`，不硬猜；未确认禁止 merged。

## 跑测试

```
cd /Users/abr/Public/审迹
PYTHONPATH=tools/recognize/src:tools/store/src python3 -m unittest discover -s tools/recognize/tests -v
```
