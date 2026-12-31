"""渠道检测纯逻辑离线测试（不连站点）。"""
from yzyx.channels import (
    compare_cached,
    format_channels,
    refreshed_entry,
    updated_aliases,
)

CACHED = {
    "name": "示例账户",
    "kind": "composition",
    "channels": ["渠道甲", "渠道乙"],
    "currency": "¥",
    "cell_id": "1001",
    "verified_at": "2026-01-01",
}
LIVE = {"kind": "composition",
        "channels": ["渠道甲", "新增渠道", "渠道乙"],
        "currency": "¥"}


def test_compare_detects_new_channel_as_stale():
    r = compare_cached(CACHED, LIVE)
    assert r["stale"] is True
    assert r["diff"]["channels"]["live"] == ["渠道甲", "新增渠道", "渠道乙"]


def test_compare_fresh_when_identical():
    live = {"kind": "composition", "channels": ["渠道甲", "渠道乙"], "currency": "¥"}
    assert compare_cached(CACHED, live) == {"stale": False, "diff": {}}


def test_compare_missing_cache_is_stale():
    r = compare_cached(None, LIVE)
    assert r["stale"] is True
    assert r["diff"] == {"cached": None}


def test_compare_contribution_kind_not_stale():
    cached = {**CACHED, "kind": "contribution", "channels": []}
    live = {"kind": "total", "channels": [], "currency": "¥"}
    assert compare_cached(cached, live)["stale"] is False


def test_refreshed_entry_preserves_name_and_cell():
    e = refreshed_entry(CACHED, LIVE, "2026-12-31")
    assert e["name"] == "示例账户"
    assert e["cell_id"] == "1001"
    assert e["channels"] == LIVE["channels"]
    assert e["verified_at"] == "2026-12-31"


def test_refreshed_entry_keeps_contribution_kind():
    cached = {**CACHED, "kind": "contribution", "channels": []}
    e = refreshed_entry(cached, {"kind": "total", "channels": [],
                                 "currency": "¥"}, "2026-12-31")
    assert e["kind"] == "contribution"


def test_updated_aliases_rebuilds_only_target():
    aliases = {"渠道甲": "1", "旧渠道": "1", "他人渠道": "2"}
    out = updated_aliases(aliases, "1", ["渠道甲", "新增渠道"])
    assert out == {"他人渠道": "2", "渠道甲": "1", "新增渠道": "1"}


def test_format_channels_mentions_stale_and_refresh_hint():
    text = format_channels({
        "account": "1", "name": "示例账户", "kind": "composition",
        "channels": LIVE["channels"], "currency": "¥",
        "cached": {"kind": "composition", "channels": CACHED["channels"],
                   "currency": "¥", "verified_at": "2026-01-01"},
        "stale": True, "refreshed": False,
    })
    assert "已过期" in text
    assert "--refresh" in text
    assert "新增渠道" in text


# ---- 渠道增删纯逻辑 ----
import pytest

from yzyx.channels import (
    composition_fields,
    parse_composition_fields,
    plan_add_channel,
    plan_delete_channel,
)

PAIRS = [("渠道甲", "100.00"), ("渠道乙", "0.00"), ("渠道丙", "50.00")]


def test_parse_and_build_composition_fields_roundtrip():
    fields = composition_fields(PAIRS)
    assert parse_composition_fields(fields) == PAIRS
    assert fields["create_record[composition][1][assets_name]"] == "渠道乙"


def test_plan_delete_zero_channel():
    plan = plan_delete_channel(PAIRS, "渠道乙")
    assert plan["after"] == [("渠道甲", "100.00"), ("渠道丙", "50.00")]
    assert plan["total"] == "150.00"


def test_plan_delete_nonzero_refused():
    with pytest.raises(ValueError, match="非 0"):
        plan_delete_channel(PAIRS, "渠道甲")


def test_plan_delete_missing_refused():
    with pytest.raises(ValueError, match="不存在"):
        plan_delete_channel(PAIRS, "渠道丁")


def test_plan_add_to_composition_sum_must_match():
    plan = plan_add_channel(
        PAIRS, None, "渠道丁",
        [("渠道甲", "90.00"), ("渠道乙", "0.00"),
         ("渠道丙", "50.00"), ("渠道丁", "10.00")])
    assert plan["total"] == "150.00"
    with pytest.raises(ValueError, match="不等"):
        plan_add_channel(
            PAIRS, None, "渠道丁",
            [("渠道甲", "100.00"), ("渠道乙", "0.00"),
             ("渠道丙", "50.00"), ("渠道丁", "10.00")])


def test_plan_add_cannot_drop_existing():
    with pytest.raises(ValueError, match="缺了已有渠道"):
        plan_add_channel(
            PAIRS, None, "渠道丁",
            [("渠道甲", "100.00"), ("渠道丙", "40.00"), ("渠道丁", "10.00")])


def test_plan_add_total_to_composition():
    plan = plan_add_channel(
        [], "1000.00", "新渠道", [("原渠道", "900.00"), ("新渠道", "100.00")])
    assert plan["before_total"] == "1000.00"
    with pytest.raises(ValueError, match="至少需要 2 行"):
        plan_add_channel([], "1000.00", "新渠道", [("新渠道", "1000.00")])


def test_parse_modal_composition_diff_shape():
    from yzyx.channels import parse_modal_composition
    msgs = [{"d": [["渠道甲", "0", ' value="渠道甲"', "0", "0", "0",
                    ' value="100.00"'],
                   ["渠道乙", "1", ' value="渠道乙"', "1", "1", "1",
                    ' value="0.00"']]}]
    assert parse_modal_composition(msgs) == [("渠道甲", "100.00"),
                                             ("渠道乙", "0.00")]
