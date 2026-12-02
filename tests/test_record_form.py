"""abook_record 表单组装与去重匹配的离线测试。"""
import importlib.util
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rec = _load("abook_record")


def test_form_transfer_in():
    f = rec.build_record_form("2026-12-01", 10, "备注", "示例渠道")
    assert f["create_record[record_type]"] == "TRANSFER_IN"
    assert f["create_record[transfer_amount]"] == "10"
    assert "create_record[transfer_to_id]" not in f


def test_form_transfer_to_defaults_to_amount():
    f = rec.build_record_form("2026-12-01", 100, "备注", "示例渠道",
                              rtype="TRANSFER_TO", to_account="234567")
    assert f["create_record[transfer_to_id]"] == "234567"
    assert f["create_record[transfer_to_amount]"] == "100"


def test_form_transfer_to_fx_amount():
    f = rec.build_record_form("2026-12-01", 100, "备注", "示例渠道",
                              rtype="TRANSFER_TO", to_account="234567",
                              to_amount=92.5)
    assert f["create_record[transfer_to_amount]"] == "92.5"


def test_has_matches_by_label():
    rows = {("2026-12-01", "转出", "示例渠道", "备注", "100.00"),
            ("2026-12-01", "投入", "示例渠道", "备注", "100.00")}
    assert rec._has(rows, "2026-12-01", "备注", "转出") == "100.00"
    assert rec._has(rows, "2026-12-01", "备注", "转到") is None


def test_has_matches_combined_type_cell_and_negative_amount():
    # 实测形状：转出行已落账，_has 却误报未找到。
    # 根因：类型与渠道拼在同一单元格（「转出 · 示例渠道」），精确匹配失效；
    # 转出金额常显负数。
    rows = {("2026-01-15", "转出 · 示例渠道", "拆分至示例账户 9999999",
             "-1,234.56")}
    assert rec._has(rows, "2026-01-15", "拆分至示例账户",
                    "转出") == "-1,234.56"
    # 备注只给前缀（列表截断情形）也能匹配
    assert rec._has(rows, "2026-01-15", "拆分至示例",
                    "转出") == "-1,234.56"


def test_has_still_rejects_wrong_label():
    rows = {("2026-01-15", "转出 · 示例渠道", "拆分至示例账户 9999999",
             "-1,234.56")}
    assert rec._has(rows, "2026-01-15", "拆分至示例账户", "投入") is None
    assert rec._has(rows, "2026-01-16", "拆分至示例账户", "转出") is None
