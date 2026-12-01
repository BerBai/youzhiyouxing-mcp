"""对账标注匹配的离线测试（纯函数）。"""
import importlib.util
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


audit_notes = _load("audit_notes")

NOTES = [
    {"account": "100008", "date": "2025-03-01", "diff": 1234.56,
     "status": "acknowledged", "reason": "待认领"},
    {"account": "100009", "date": "2026-02-15", "diff": 9.88,
     "status": "explained", "reason": "结息"},
]


def test_find_note_exact():
    n = audit_notes.find_note(NOTES, "100008", "2025-03-01", 1234.56)
    assert n is not None and n["status"] == "acknowledged"


def test_find_note_int_account_and_float_tolerance():
    assert audit_notes.is_noted(NOTES, 100009, "2026-02-15", 9.876)


def test_find_note_miss():
    assert not audit_notes.is_noted(NOTES, "100008", "2025-03-02", 1234.56)
    assert not audit_notes.is_noted(NOTES, "100008", "2025-03-01", 1234.57)
    assert not audit_notes.is_noted([], "100008", "2025-03-01", 1234.56)


def test_load_notes_missing_file(tmp_path):
    assert audit_notes.load_notes(tmp_path / "nope.json") == []


def test_parse_settings_synthetic():
    cfg = _load("abook_config")
    msgs = [{
        "a": ' name="update_account[name]"',
        "b": ' value="示例账户"',
        "c": ' name="update_account[four_money]" <option selected value="LONGTERM">',
        "d": ' name="update_account[currency]" <option selected value="CNY">',
        "e": ' name="update_account[expected_investment_term]" '
             '<option selected value="GT3YEAR">',
        "f": ' name="update_account[expected_annualized_returns]"',
        "g": ' value="10"',
        "h": ' name="update_account[perspective]" <option selected value="INVESTOR">',
        "i": ' name="update_account[memo]" 记录这个资产的用途或计划 '
             'name="update_account[four_money]"',
        "j": ["update_account[view_ids][]", "72575", "x", "72575",
              ' name="update_account[view_ids][]"', ' value="72575"',
              " checked", "", "默认汇总"],
    }]
    v = cfg.parse_settings(msgs)
    assert v["name"] == "示例账户"
    assert v["four_money"] == "LONGTERM"
    assert v["currency"] == "CNY"
    assert v["expected_annualized_returns"] == "10"
    assert v["view_ids"] == ["72575"]
    assert v["memo"] == ""
