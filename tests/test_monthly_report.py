"""月度简报纯聚合离线测试（假数据）。"""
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


mr = _load("monthly_report")

ACCOUNTS = {
    "111": [  # 页面流（新→旧）
        ["2026-11-30", "¥", "1,250.00"],
        ["2026-11-10", "投入", "¥", "200.00"],
        ["2026-10-31", "¥", "1,000.00"],
    ],
}
INV = [{"cid": "900001", "name": "示例格子", "amount": "10.00", "date": "2026-08-01"}]


def test_month_window_and_prev_month():
    assert mr.month_window("2026-01")[:2] == ("2025-12-31", "2026-01-31")
    assert mr.prev_month(date(2027, 1, 15)) == "2026-12"
    assert mr.prev_month(date(2026, 12, 2)) == "2026-11"


def test_build_report_identity_and_sections():
    rep = mr.build_report(ACCOUNTS, INV, "2026-11",
                          names={"111": "示例甲"}, state_seen=[])
    t = rep["total"]
    assert t["start"] == 1000.0 and t["end"] == 1250.0
    assert t["delta"] == 250.0 and t["flows"] == 200.0 and t["adjust"] == 50.0
    assert rep["identity_ok"] is True
    assert rep["trend"][-1]["month"] == "2026-11"
    assert rep["performance_top"][0]["name"] == "示例甲"
    assert any(s["key"].startswith("stale:") and s["is_new"] for s in rep["signals"])
    md = mr.render_markdown(rep)
    assert "恒等式校验：成立" in md
    assert "示例甲" in md and "1,250.00" in md
