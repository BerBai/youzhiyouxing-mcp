# 安全说明

## 凭证模型

本工具靠浏览器登录的 session Cookie 工作。Cookie（`_weasley_key` 与
`_weasley_web_user_remember_me`）**等同于账号登录凭证**：

- 只存本地文件（默认 `~/.config/yzyx/cookie.txt`，权限应设为 600）
- 不要粘贴到聊天、issue、PR、截图或日志里
- 在网页端点「退出」会立刻让现有 Cookie 作废；怀疑泄露时请先退出再重新登录

## 报告安全问题

请通过 GitHub 的私密渠道报告（仓库 Security → Report a vulnerability），
不要公开提 issue。尤其是以下几类：

- 任何可能绕过「禁止删除」硬约束的路径
- Cookie 被写入日志、仓库或其他非预期位置的问题
- 写入操作可能落到非目标账户的问题

## 支持的版本

只维护最新发布版本；安全修复只回补到最新版本。
