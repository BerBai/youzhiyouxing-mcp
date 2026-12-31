"""心理账户<->现金流推演纯函数离线测试（全假值）。"""
import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "src"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, _ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


g = _load("goals_cashflow_forecast")

YEAR = {
    "income_items": [{"name": "工资", "amount": 10000.0, "freq": "月"},
                     {"name": "年终", "amount": 12000.0, "freq": "年"}],
    "expense_items": [{"name": "房租", "amount": 1000.0, "freq": "月"},
                      {"name": "日常", "amount": 2000.0, "freq": "月"}],
    "income_tracking": [
        {"month": 1, "status": "recorded", "amounts": [9000.0]},
        {"month": 2, "status": "recorded", "amounts": [11000.0]},
        {"month": 3, "status": "record_now", "amounts": []}],
}
GOALS = [
    {"name": "目标甲", "amount": 1000.0, "target_amount_est": 13000.0,
     "target": "2028-01", "required_monthly": 1000.0, "note": None},
    {"name": "目标乙", "amount": 500.0, "target_amount_est": 6500.0,
     "target": "2028-01", "required_monthly": 500.0, "note": None},
    {"name": "备用金", "amount": 100.0, "target_amount_est": 1000.0,
     "target": None, "required_monthly": None, "note": "无目标日"},
]


def test_monthly_budget_excludes_annual_items():
    b = g.monthly_budget(YEAR)
    assert b == {"income_monthly": 10000.0, "expense_monthly": 3000.0,
                 "income_annual_items": 12000.0,
                 "expense_annual_items": 0.0, "surplus_monthly": 7000.0}


def test_actual_salary_avg():
    assert g.actual_salary_avg(YEAR) == (10000.0, 2)
    assert g.actual_salary_avg({"income_tracking": []}) == (None, 0)


def test_build_report_gap_and_break():
    b = g.monthly_budget(YEAR)
    rep = g.build_report(GOALS, b, b, salary=10000.0, salary_src="假值",
                         expense=3000.0, alt_expense=9000.0,
                         start_cash=2000.0, start_cash_src="假值",
                         fx_note=None, start_month="2027-01", months=3,
                         events={"2027-02": 20000.0}, recurring={})
    assert rep["required_monthly_total"] == 1500.0
    assert rep["undated_goals"] == ["备用金"]
    main, alt = rep["scenarios"]
    assert main["monthly_surplus"] == 7000.0
    assert main["gap_vs_required"] == 5500.0
    assert main["negative_months"] == ["2027-02"]  # 大额事件月断档
    assert main["min_point"]["month"] == "2027-02"
    assert alt["monthly_surplus"] == 1000.0
    assert alt["coverage_pct"] == 66.7
    text = g.render(rep)
    assert "所需月供合计" in text and "断档月份" in text
