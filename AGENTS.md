# AGENTS.md — 给在这个仓库干活的 AI / 工程师

你不是第一个 AI，也不会是最后一个。**上下文会没，仓库不会。**
所有上一轮对话里说过的决定，都应该已经写进仓库；没写的，去补。

## 开工先读（按顺序）

1. `docs/HANDOFF.md` —— 现状、下一步、坑，先读这个
2. `docs/DECISIONS.md` —— 已经拍板的决定，不要做反
3. `docs/FLOW.md` —— 整个流程 + 小词典
4. `docs/ROADMAP.md` —— 做到哪 / 接下来做什么
5. `docs/ADJUSTMENTS.md` —— 还没实现的调整层设计
6. `docs/TEMPLATE-FIRST.md` / `docs/PRINCIPLES.md`

## 干活的约定

- 全开源（Apache-2.0）AI 审计工具箱。**先小工具，后工作台**；一个工具一个目录，
  自带 README + tests + 合成样例。
- **模板先行**：能写规则的用代码跑；AI 只在「需要想」的地方用。
- **AI 不碰数字**。金额用 Decimal / 2 位小数字符串，不用 float。
- **每个 AI 调用独立**：一个任务一个数据包，不给聊天历史；记录 input_hash、prompt 版本、
  模型；输出走固定 JSON schema，代码校验后才用；引文过 evidence-lint。
- **不猜**：读不了的日期 / 金额、缺的字段 → 报问题，不硬填；不许无声丢行。
- **不把数据校验说成审计结论**。通过 = 未发现机械不一致，不是「账没问题」。
- **仓库里不放真实客户数据**。样例必须合成 / 脱敏。
- 改动跑测试：

  ```bash
  PYTHONPATH=tools/<name>/src python3 -m unittest discover -s tools/<name>/tests -v
  ```

- 改了决定 → 更新 `docs/DECISIONS.md`；改了进度 → 更新 `docs/ROADMAP.md` 和 `docs/HANDOFF.md`。

## 现在的下一步

见 `docs/HANDOFF.md` 的「下一步，按这个顺序」：
工作台选表拼接 UI → 调整层（`adjustment-import`）→ `sample-select` → `ai-review-notes` → `template-import`。
（稳定 ID、`audit-workbench` 已于 2026-12-31 完成；底稿按科目重写、`mapping-suggest` + extras 已于 2027-01-02 完成。）
