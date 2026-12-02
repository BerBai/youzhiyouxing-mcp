"""abook_edit_record 的纯函数与政策门禁测试（假数据）。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

spec = importlib.util.spec_from_file_location(
    "abook_edit_record", ROOT / "scripts" / "abook_edit_record.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _diff(fields: dict) -> list:
    """拼一个近似 Phoenix diff 的消息：name 与 value 相邻片段。"""
    parts = []
    for name, value in fields.items():
        parts.append(f' name="{name}"')
        parts.append(f' value="{value}"')
    return [{"d": parts}]


def test_modal_values_parse():
    msgs = _diff({
        "create_record[record_date]": "2026-01-15",
        "create_record[total_amount]": "12300.000000",
    })
    vals = mod._modal_values(msgs)
    assert vals["create_record[record_date]"] == "2026-01-15"
    assert vals["create_record[total_amount]"] == "12300.000000"


def test_rids_pairing():
    msgs = [{"d": [
        ["2026-01-15", "x phx-value-rid=\"87654321\" y"],
        ["2026-03-25", "x phx-value-rid=\"27894101\" y"],
    ]}]
    pairs = mod._rids_from(msgs)
    assert pairs["87654321"] == "2026-01-15"
    assert pairs["27894101"] == "2026-03-25"


def test_log_op_appends(tmp_path, monkeypatch):
    log = tmp_path / "edit_log.jsonl"
    monkeypatch.setattr(mod, "LOG_PATH", log)
    mod.log_op({"action": "edit", "account": "1", "rid": "2", "ok": True})
    mod.log_op({"action": "delete", "account": "1", "rid": "3", "ok": False})
    lines = log.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["action"] == "edit" and "ts" in first


def test_cli_guards(monkeypatch):
    # 修改缺 --confirm → 退出码 2；删除只带一个确认 → 退出码 2
    monkeypatch.setattr(sys, "argv", [
        "x", "edit", "--account", "1", "--rid", "2",
        "--total-amount", "3"])
    assert mod.main() == 2
    monkeypatch.setattr(sys, "argv", [
        "x", "delete", "--account", "1", "--rid", "2", "--confirm"])
    assert mod.main() == 2
