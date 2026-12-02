"""v1.5 分析档纯函数离线测试：搜索 / 绩效 / 目标预测 / 汇率折算。"""
import importlib.util
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "src"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


search_mod = _load("abook_search")
perf_mod = _load("abook_performance")
fc_mod = _load("goals_forecast")

SAMPLE = {
    "accounts": {
        "111": {"name": "示例账户", "records": [
            ["2026-11-25", "投入", "示例渠道", "每月定投", "¥", "100.00"],
            ["2026-10-25", "转出", "¥", "-50.00"],
            ["2026-09-25", "¥", "1,000.00"],
        ]},
    },
    "cells": {
        "999": {"recent_records": [
            {"date": "2026-11-01", "amount": "2,000.00", "comment": "定投相关"},
        ]},
    },
}


def test_search_keyword_and_amount():
    hits = search_mod.search(SAMPLE, query="定投")
    assert len(hits) == 2  # 账户 1 条 + 格子 1 条
    hits = search_mod.search(SAMPLE, amount=50)
    assert len(hits) == 1 and hits[0]["type"] == "转出"
    hits = search_mod.search(SAMPLE, rtype="快照")
    assert len(hits) == 2


def test_xirr_known_case():
    # 投入 1000，一年后变 1100 → XIRR ≈ 10%
    flows = [(date(2025, 1, 1), -1000.0), (date(2026, 1, 1), 1100.0)]
    r = perf_mod.xirr(flows)
    assert r is not None and abs(r - 0.10) < 0.005


def test_performance_anchor_not_double_counted():
    # 先流量后快照：快照=流量合计+利息，快照调整只应计利息部分
    rows = [  # 页面流（新→旧）
        ["2026-02-01", "¥", "210.00"],
        ["2026-01-15", "投入", "¥", "100.00"],
        ["2026-01-01", "投入", "¥", "100.00"],
    ]
    p = perf_mod.performance(rows)
    assert p["balance"] == 210.0
    assert p["net_invested"] == 200.0
    assert p["snapshot_adjust"] == 10.0
    assert p["profit"] == 10.0


def test_forecast_required_monthly():
    goal = {"name": "示例", "amount": 50000.0, "month_delta": None,
            "target": "2027-12", "progress_pct": 50}
    out = fc_mod.forecast(goal, today=date(2026, 12, 2))
    assert out["target_amount_est"] == 100000.0
    assert out["required_monthly"] == round(50000.0 / 12, 2)


def test_fx_to_cny():
    from yzyx.fx import to_cny
    rates = {"rates": {"USD": 7.0, "HKD": 0.9}}
    assert to_cny(100, "$", rates) == 700.0
    assert to_cny(100, "HK$", rates) == 90.0
    assert to_cny(100, "¥", rates) == 100
    assert to_cny(100, "€", rates) is None
