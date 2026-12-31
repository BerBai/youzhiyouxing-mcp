"""账户删除的纯逻辑护栏与按钮解析（不连站点，可离线测）。

删除通道（2026-12-31 一次性测试账户实测）：
- 投资记账资产：设置弹窗内 ``delete_account`` 点击（cid=1、不带
  value，删哪个由当前账户页上下文决定）。
- 资产盘点格子：配置弹窗内 ``delete_cell`` 点击（带
  ``phx-value-cellid``，phx-target 是弹窗组件号、须从 diff 解析）。

站点对有余额 / 有多条记录的账户都不拦截、不要求先清零或归档，
删除即连历史一起清且不可恢复——护栏只能靠本工具：双确认
（``--confirm --confirm-again``）+ 删前读回名称与 ``--expect-name``
逐字核对 + 删后读回确认消失。删除只在脚本层，不进 MCP。
"""
import json
import re


def validate_delete(expect_name, actual_name, confirm, confirm_again,
                    dry_run):
    """删除前护栏校验，返回错误信息字符串；通过返回 None。

    actual_name 为删前从站点读回的名称；读不到（None/空）一律中止，
    不凭 id 直接删。dry_run 时不要求双确认，但名称仍须对得上。
    """
    if not expect_name:
        return '缺少 --expect-name（须逐字写出要删账户的名称）'
    if not actual_name:
        return '未能从站点读回账户名称，已中止（未删除）'
    if actual_name != expect_name:
        return (f'名称不符：站点读回「{actual_name}」，'
                f'--expect-name 为「{expect_name}」，已中止（未删除）')
    if not dry_run and not (confirm and confirm_again):
        return ('删除不可恢复，需要两次人工确认：'
                '请带 --confirm --confirm-again（或先 --dry-run 预演）')
    return None


def _flatten(msgs):
    return json.dumps(msgs, ensure_ascii=False).replace('\\"', '"')


def has_abook_delete_button(msgs):
    """设置弹窗消息里是否有 delete_account 删除按钮。"""
    return 'phx-click="delete_account"' in _flatten(msgs)


def parse_cell_delete_target(msgs, cid):
    """从配置弹窗 diff 里解析 delete_cell 按钮的组件号（phx-target）。

    只认 phx-value-cellid 与目标 cid 一致的按钮（防删错格子），
    且不把 delete_cell_record（删单条记录）误认成删格子。
    解析不到返回 None，调用方须中止。
    """
    s = _flatten(msgs)
    for m in re.finditer(r'phx-click="delete_cell"(?![\w-])', s):
        seg = s[max(0, m.start() - 200):m.start() + 500]
        vm = re.search(r'phx-value-cellid="([^"]+)"', seg)
        if not vm or vm.group(1) != str(cid):
            continue
        tm = re.search(r'phx-target="(\d+)"', seg)
        if tm:
            return int(tm.group(1))
    return None


def prune_account_map(m, aid):
    """从本地账户映射缓存里移除已删账户及其别名，返回移除条数。

    纯函数：不改传入的 dict（浅拷贝 accounts/aliases 后再删）。
    """
    accounts = dict(m.get('accounts') or {})
    aliases = dict(m.get('aliases') or {})
    removed = 0
    if str(aid) in accounts:
        del accounts[str(aid)]
        removed += 1
    for alias in [a for a, target in aliases.items()
                  if str(target) == str(aid)]:
        del aliases[alias]
        removed += 1
    return {**m, 'accounts': accounts, 'aliases': aliases}, removed
