"""现金流推演纯函数离线测试（全假值）。"""
import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fc = _load("cashflow_forecast")


def test_plain_months():
    rep = fc.forecast(1000, 500, 300, "2027-01", 3)
    assert [r["closing"] for r in rep["rows"]] == [1200.0, 1400.0, 1600.0]
    assert rep["min_point"] == {"month": "2027-01", "closing": 1200.0}
    assert rep["negative_months"] == []


def test_event_and_recurring_and_negative():
    rep = fc.forecast(1000, 500, 300, "2027-01", 4,
                      events={"2027-02": 2000.0},
                      recurring={"2027-03": 400.0})
    rows = {r["month"]: r for r in rep["rows"]}
    assert rows["2027-01"]["closing"] == 1200.0
    assert rows["2027-02"]["closing"] == -600.0  # 事件月
    assert rows["2027-03"]["expense"] == 700.0   # 日常 300 + 月供 400
    assert rows["2027-03"]["closing"] == -800.0
    assert rows["2027-04"]["closing"] == -1000.0  # 定期支出持续生效
    assert rep["negative_months"] == ["2027-02", "2027-03", "2027-04"]
    assert rep["min_point"]["month"] == "2027-04"


def test_parse_pairs_sums_same_month_and_rejects_bad():
    assert fc.parse_pairs(["2027-01=100", "2027-01=50.5"], "--event") == \
        {"2027-01": 150.5}
    for bad in ("2027-01", "202701=100", "2027-01=abc"):
        try:
            fc.parse_pairs([bad], "--event")
        except ValueError:
            pass
        else:
            raise AssertionError(f"应拒绝 {bad}")
