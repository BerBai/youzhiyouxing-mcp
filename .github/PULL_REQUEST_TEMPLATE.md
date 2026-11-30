## 变更说明

<!-- 这次 PR 做了什么、为什么。关联 issue 请写 Fixes #xx -->

## 变更类型

- [ ] fix（修复）
- [ ] feat（新功能）
- [ ] perf（性能）
- [ ] refactor / docs / chore

## 测试

- [ ] 新增或更新了离线测试，且 `pytest -q` 全过
- [ ] `ruff check src tests scripts` 无报错
- [ ] 涉及真实站点的行为已在本地用自己的账号实测（不要在 PR 里贴真实数据）

## 安全检查（必查）

- [ ] 没有引入任何删除/修改入口：写入仍只白名单 `create_cell_record` 与 abooks 新增
- [ ] 没有提交 Cookie、手机号、真实账户 id / 金额等个人数据（示例一律用假数据）
- [ ] 新增的写操作有写后读回验证
