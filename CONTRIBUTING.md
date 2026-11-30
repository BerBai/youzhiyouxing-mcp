# 贡献指南

## 开发环境

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Cookie 按 README 的说明存到 `~/.config/yzyx/cookie.txt`（仅本地使用，
**永远不要提交到仓库**，也不要贴到 issue / PR 里）。

## 提交前检查

```bash
.venv/bin/ruff check src tests scripts
.venv/bin/pytest -q
```

测试是离线测试：解析器、写入守卫、Cookie 逻辑都不连真实站点。
涉及真实站点行为的改动，请先在本地用自己的账号实测再提交，
并在 PR 里说明实测结论（不要贴真实账户数据）。

## 项目硬约束（任何 PR 都不能破）

1. **禁止删除**：写入通道只白名单放行新增类事件；不新增任何删除/修改入口。
2. **写后验证**：任何写操作都要读回核对，不凭提交回包判断成败。
3. **凭证零入库**：Cookie、手机号、真实账户 id / 金额不得出现在代码、
   测试、文档与提交历史里；示例一律使用假数据。

## 提交信息

使用 Conventional Commits：`feat:` / `fix:` / `perf:` / `docs:` / `chore:` /
`refactor:` / `test:`，标题用英文祈使句、一行说清。例如：

```
fix: never absorb empty-value cookie clears
feat: add abooks asset update script with account-map cache
```

## 版本与发布

版本号在 `pyproject.toml` 的 `project.version`，遵循语义化版本：

- `fix` 类变更 → 补丁号 +1（如 0.2.0 → 0.2.1）
- `feat` 类变更 → 次版本号 +1
- 破坏性变更 → 主版本号 +1

发布步骤：

1. 更新 `pyproject.toml` 版本号与 `src/yzyx/__init__.py` 的兜底版本
2. 把 `CHANGELOG.md` 的 `[Unreleased]` 内容落成新版本条目（带日期）
3. 合并到 `main` 后打标签：`git tag vX.Y.Z && git push origin vX.Y.Z`
4. Release 工作流会校验 tag 与 pyproject 版本一致，跑完 lint + 测试后
   自动构建 sdist/wheel 并创建 GitHub Release
