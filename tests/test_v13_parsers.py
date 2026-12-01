"""v1.3 只读报表解析器的离线测试（合成样本）。"""
import importlib.util
import sys
from pathlib import Path

from bs4 import BeautifulSoup

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parse_calendar():
    cal = _load("balance_calendar")
    text = ("流动资产 100.50元 更新于 2026-12-01 年度减少 9.50 元 "
            "1月 90.00 元 2月 100.50 元 1月 2月 "
            "负债 -20.00元 更新于 2026-11-30 没有变化 1月 -20.00 元")
    data = cal.parse_calendar(text)
    assert data["流动资产"]["amount"] == 100.50
    assert data["流动资产"]["change"] == -9.50
    assert data["流动资产"]["months"] == {1: 90.00, 2: 100.50}
    assert data["负债"]["amount"] == -20.00
    assert data["负债"]["change"] == 0.0


def test_parse_goals():
    goals = _load("goals_report")
    html = """
    <a class="workspace-card flex">示例目标 1,234.56 元 12月 ↑ 106.93 目标时间 2038年06月 3% 💪</a>
    <a class="workspace-card">备用金示例 备用金 500.00 元 12月 → 无变化 36% 💪</a>
    <a class="other">忽略我 9.99 元</a>
    """
    out = goals.parse_goals(BeautifulSoup(html, "html.parser"))
    assert len(out) == 2
    assert out[0]["name"] == "示例目标"
    assert out[0]["month_delta"] == 106.93
    assert out[0]["target"] == "2038-06"
    assert out[0]["progress_pct"] == 3
    assert out[1]["name"] == "备用金示例"
    assert out[1]["month_delta"] is None
    assert out[1]["progress_pct"] == 36


def test_parse_four_money():
    fm = _load("four_money")
    html = """
    <div class="flex-col space-y-2 rounded-md bg-muted p-1">
      <div class="flex items-center justify-between px-3 py-1">活钱 总计 100.00 元 50.00%</div>
      <div class="flex items-center justify-between">示例银行 我 ¥ 60.00</div>
      <div class="flex items-center justify-between">示例钱包 我 ¥ 40.00</div>
    </div>
    """
    out = fm.parse_four_money(BeautifulSoup(html, "html.parser"))
    assert out["活钱"]["total"] == 100.00
    assert [i["name"] for i in out["活钱"]["items"]] == ["示例银行", "示例钱包"]


def test_parse_account_rows():
    gd = _load("abook_groups_detail")
    msgs = [{"d": [
        ' phx-value-id="100001"', "示例账户", "text-gray-500", "1天前",
        "¥", "1,234.56", "", "¥", "-78.90",
        ' phx-value-id="100002"', "另一账户", "text-gray-500", "3天前",
        "HK$", "88.00", "", "HK$", "1.00",
    ]}]
    rows = gd.parse_account_rows(msgs)
    assert rows["100001"] == {"name": "示例账户", "currency": "¥",
                              "balance": 1234.56, "profit": -78.90}
    assert rows["100002"]["balance"] == 88.00
