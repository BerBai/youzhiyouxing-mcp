"""账户删除护栏与按钮解析离线测试（不连站点）。"""
from yzyx.account_delete import (
    has_abook_delete_button,
    parse_cell_delete_target,
    prune_account_map,
    validate_delete,
)


def test_validate_delete_requires_double_confirm():
    err = validate_delete("示例账户", "示例账户", True, False, dry_run=False)
    assert err and "两次人工确认" in err
    err = validate_delete("示例账户", "示例账户", False, False, dry_run=False)
    assert err and "两次人工确认" in err


def test_validate_delete_dry_run_skips_confirm_but_checks_name():
    assert validate_delete("示例账户", "示例账户",
                           False, False, dry_run=True) is None
    err = validate_delete("示例账户", "别的账户",
                          False, False, dry_run=True)
    assert err and "名称不符" in err


def test_validate_delete_name_mismatch_aborts_even_with_confirms():
    err = validate_delete("示例账户", "别的账户",
                          True, True, dry_run=False)
    assert err and "名称不符" in err


def test_validate_delete_unreadable_name_aborts():
    for actual in (None, ""):
        err = validate_delete("示例账户", actual,
                              True, True, dry_run=False)
        assert err and "未能从站点读回" in err


def test_validate_delete_missing_expect_name_aborts():
    err = validate_delete("", "示例账户", True, True, dry_run=False)
    assert err and "expect-name" in err


def test_validate_delete_ok():
    assert validate_delete("示例账户", "示例账户",
                           True, True, dry_run=False) is None


def test_has_abook_delete_button():
    btn = ('<button phx-click="delete_account" '
           'phx-target="1">删除资产</button>')
    msgs = [["x", {"s": [btn]}]]
    assert has_abook_delete_button(msgs) is True
    assert has_abook_delete_button([["x", {"s": ["归档"]}]]) is False
    # 心理账户同名事件在别的页面出现不算——本函数只看设置弹窗消息，
    # 这里只验证字符串匹配本身不误报 archive。
    archive = [["x", {"s": ['<button phx-click="archive_account">']}]]
    assert has_abook_delete_button(archive) is False


def _cell_msgs(cellid, target=3):
    btn = (f'<button phx-click="delete_cell" phx-target="{target}" '
           f'data-confirm="资产项目与全部历史记录将被彻底删除，无法恢复。'
           f'确定继续吗？" phx-value-cellid="{cellid}">彻底删除</button>')
    return [["x", {"c": {"3": {"s": [btn]}}}]]


def test_parse_cell_delete_target_matches_cellid():
    assert parse_cell_delete_target(_cell_msgs("1001"), "1001") == 3
    assert parse_cell_delete_target(_cell_msgs("1001", target=5), 1001) == 5


def test_parse_cell_delete_target_rejects_other_cellid():
    assert parse_cell_delete_target(_cell_msgs("1002"), "1001") is None


def test_parse_cell_delete_target_ignores_record_delete():
    btn = ('<button phx-click="delete_cell_record" phx-target="3" '
           'phx-value-cellid="1001">删记录</button>')
    assert parse_cell_delete_target([["x", {"s": [btn]}]], "1001") is None


def test_parse_cell_delete_target_missing_button():
    assert parse_cell_delete_target([["x", {"s": ["归档"]}]], "1001") is None


def test_prune_account_map_removes_account_and_aliases():
    m = {
        "version": 1,
        "accounts": {"1001": {"name": "示例账户", "channels": ["渠道甲"]},
                     "1002": {"name": "保留账户", "channels": []}},
        "aliases": {"渠道甲": "1001", "渠道乙": "1002"},
    }
    new_m, removed = prune_account_map(m, "1001")
    assert removed == 2
    assert list(new_m["accounts"]) == ["1002"]
    assert new_m["aliases"] == {"渠道乙": "1002"}
    # 不改传入的 dict
    assert "1001" in m["accounts"] and "渠道甲" in m["aliases"]


def test_prune_account_map_noop_when_absent():
    m = {"version": 1, "accounts": {}, "aliases": {}}
    new_m, removed = prune_account_map(m, "1001")
    assert removed == 0
    assert new_m == m
