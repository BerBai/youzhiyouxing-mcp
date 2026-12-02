"""v1.7 写入面包的表单解析纯函数测试（假 diff，不连网）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import cashflow_write
import goals_write
import insurance_write


def _diff(s: str):
    """把一段近似 Phoenix diff 的 HTML 片段包成消息列表。"""
    return [{"diff": s}]


def test_cashflow_parse_select_and_input():
    s = (
        'name="cell[name]" value="日常花销" '
        'name="cell[category]" <option value="stable_expense">稳定</option>'
        '<option selected value="flexible_expense">弹性</option> '
        'name="cell[amount]" value="1200.00" '
        'name="cell[periodic]" <option selected value="monthly">每月</option> '
        'name="cell[type]" <option selected value="EXPENSE">支出</option> '
        'name="cell[year]" value="2026" phx-target="2"'
    )
    values, cid = cashflow_write.parse_form(_diff(s))
    assert values["cell[name]"] == "日常花销"
    assert values["cell[category]"] == "flexible_expense"
    assert values["cell[amount]"] == "1200.00"
    assert values["cell[periodic]"] == "monthly"
    assert values["cell[type]"] == "EXPENSE"
    assert values["cell[year]"] == "2026"
    assert cid == 2


def test_goals_parse_and_memo():
    s = (
        'name="mental_account[name]" value="父母养老金" '
        'name="mental_account[goal]" <option selected value="custom">自定义</option> '
        'name="mental_account[target_amount]" value="277820.00" '
        'name="mental_account[target_date]" value="2029-01-31" '
        'phx-submit="save_form" phx-target="3"'
    )
    msgs = [{"diff": s,
             "memo": {"6": "\n爸缴纳至 28 年\n妈缴纳至 29 年", "7": "",
                      "s": ["<div", ">", "<textarea"]}}]
    form = goals_write.parse_form(msgs)
    assert form["mental_account[name]"] == "父母养老金"
    assert form["mental_account[goal]"] == "custom"
    assert form["mental_account[target_amount]"] == "277820.00"
    assert form["mental_account[target_date]"] == "2029-01-31"
    assert form["mental_account[memo]"] == "爸缴纳至 28 年\n妈缴纳至 29 年"
    # 表单 cid 必须取 save_form 自己的 target，不是别的组件
    assert form["__cid__"] == "3"


def test_goals_memo_empty():
    msgs = [{"memo": {"6": "\n", "7": "", "s": ["<div", ">", "<textarea"]}}]
    assert goals_write.extract_memo(msgs) == ""


def test_goals_memo_missing_pattern():
    assert goals_write.extract_memo(_diff("nothing here")) is None


def test_insurance_parse_defaults():
    s = (
        'name="insurance[type]" <option selected value="medical">医疗险</option> '
        'name="insurance[periodic]" <option selected value="yearly">年度</option> '
        'name="insurance[coverage_end_type]" <option selected value="unset">未设置</option> '
        'name="insurance[payment_years]" value="10" '
        'phx-submit="create_insurance" phx-target="2"'
    )
    form = insurance_write.parse_form(_diff(s))
    assert form["insurance[type]"] == "medical"
    assert form["insurance[periodic]"] == "yearly"
    assert form["insurance[coverage_end_type]"] == "unset"
    assert form["insurance[payment_years]"] == "10"
    assert form["__cid__"] == "2"
