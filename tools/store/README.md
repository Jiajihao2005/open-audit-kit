# store — 账本数据仓库

把 `ledger-standard` / `balance-standard` 的产出，按客户存进本机 SQLite，带版本可回溯。
工作台统一看，不用翻文件夹。

> 设计、铁律、表结构见 [../../docs/STORE.md](../../docs/STORE.md)。

## 零依赖

只用 Python 标准库 `sqlite3`。Python ≥ 3.9 即可。

## 用法

```bash
# 直接跑（不用安装）
PYTHONPATH=tools/store/src python3 -m shenji_store --help
```

核心是 Python API：

```python
from shenji_store import Store

db = Store.open("~/.shenji/store/示例科技/示例科技.sqlite")
batch_id = db.import_entries(
    client="示例科技", period="2026-07",
    entries=[...], source_file="账.xlsx", source_sha256="...",
)
db.create_version(batch_id, what_changed="合并")
rows = db.entries_at_current()
db.rollback_to("v0", note="回滚：上一版更准")
```

主要 API（完整签名见 `src/shenji_store/core.py` 的 docstring）：

- `db.entries_at(version_id=None)` —— 取某版本（默认当前）的标准分录行
- `db.list_versions()` / `db.list_batches()` / `db.pointer_history()`
- `db.query(sql, params=())` —— 只读 SQL，写操作会被 SQLite 拒绝

## 铁律（违反即 bug）

- 金额两位小数字符串，不用 float。
- 导入即冻结，只追加不覆盖。
- 回滚 = 移指针 + 留痕，不删历史。
- 数据目录不进 git。

## 合成样例

```bash
python3 examples/make_example.py            # 生成 example-import.json（脱敏合成数据）
PYTHONPATH=tools/store/src python3 -m shenji_store import-json /tmp/demo.sqlite --file examples/example-import.json
PYTHONPATH=tools/store/src python3 -m shenji_store versions /tmp/demo.sqlite
```

## 测试

```bash
PYTHONPATH=tools/store/src python3 -m unittest discover -s tools/store/tests -v
```
