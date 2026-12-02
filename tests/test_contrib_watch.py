"""abook_contrib_watch 的按月覆盖判断测试（假数据）。"""
import importlib.util
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

spec = importlib.util.spec_from_file_location(
    "abook_contrib_watch", ROOT / "scripts" / "abook_contrib_watch.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _flow(month: str, day: str = "25"):
    return [f"{month}-{day}", "投入", "", "¥", "637.25"]


def _snap(month: str, day: str = "25"):
    return [f"{month}-{day}", "", "¥", "10,000.00"]


def test_gap_month_detected():
    rows = [_flow("2026-01"), _flow("2026-02"), _flow("2026-04")]
    miss = mod.missing_months(rows, today=date(2026, 5, 10), months=None)
    assert miss == ["2026-03"]


def test_snapshot_counts_as_covered():
    rows = [_flow("2026-01"), _snap("2026-02"), _flow("2026-03")]
    miss = mod.missing_months(rows, today=date(2026, 4, 10), months=None)
    assert miss == []


def test_current_month_not_due_before_25th():
    rows = [_flow("2026-01"), _flow("2026-02")]
    # 3 月 10 号：当月未到缴存日，只查到 2 月，无漏记
    assert mod.missing_months(rows, today=date(2026, 3, 10),
                              months=None) == []
    # 3 月 26 号：当月已过缴存日，3 月未记 → 漏记
    assert mod.missing_months(rows, today=date(2026, 3, 26),
                              months=None) == ["2026-03"]


def test_window_limits_lookback():
    rows = [_flow("2024-01"), _flow("2026-01"), _flow("2026-02")]
    miss = mod.missing_months(rows, today=date(2026, 3, 10), months=2)
    assert miss == []  # 只看最近 2 个月（2026-01、2026-02）
    miss_full = mod.missing_months(rows, today=date(2026, 3, 10),
                                   months=None)
    assert "2025-06" in miss_full


def test_month_range_year_wrap():
    assert mod.month_range("2025-11", "2026-02") == [
        "2025-11", "2025-12", "2026-01", "2026-02"]
