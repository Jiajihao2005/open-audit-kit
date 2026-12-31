# 参与 Open Audit Kit

1. 一个工具一个目录：`tools/<name>/`，自带 `README.md`、`pyproject.toml`、`tests/`。
2. 工具要能单独安装、单独运行；测试用 `unittest` 跑得通；尽量只用标准库。
3. 不提交任何真实客户数据：发票、凭证、姓名、税号一概不行。示例必须合成或脱敏。
4. 改工具时顺手更新它的 README：输入 / 输出 / 怎么算对。
5. 新工具先开 issue，一句话说清楚：**输入是什么、输出是什么、怎么算对**。

## 本地测试

最快：`bash scripts/test_all.sh`（跑完 4 个工具的 unittest）。

```bash
PYTHONPATH=tools/evidence-lint/src python3 -m unittest discover -s tools/evidence-lint/tests -v
```

```bash
PYTHONPATH=tools/ledger-standard/src python3 -m unittest discover -s tools/ledger-standard/tests -v
```

```bash
PYTHONPATH=tools/balance-standard/src python3 -m unittest discover -s tools/balance-standard/tests -v
PYTHONPATH=tools/worksheet-builder/src python3 -m unittest discover -s tools/worksheet-builder/tests -v
```
