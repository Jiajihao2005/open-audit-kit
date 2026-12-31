# CI（待启用）

`ci/tests.yml` 是 GitHub Actions 的测试 workflow 内容。

它**现在没有启用**：我们当前的 GitHub token 没有 `workflow` scope，直接提交
`.github/workflows/tests.yml` 会被 GitHub 拒（之前试过，API 返回 404）。

启用方法（需要对仓库有 workflow 权限的 token / 网页操作）：

1. 复制 `ci/tests.yml` 到 `.github/workflows/tests.yml`
2. commit + push（或网页上传）

现在本地用 `bash scripts/test_all.sh` 跑测试（一键 4 个工具）。
