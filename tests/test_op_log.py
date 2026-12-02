"""统一操作日志 op_log 离线测试（全假值，日志路径注入 tmp）。"""
import json

from yzyx.op_log import log_op


def _read(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_append_fields_complete(tmp_path):
    p = tmp_path / "op_log.jsonl"
    assert log_op("update_assets", target={"id": "111", "name": "示例账户"},
                  detail={"date": "2026-01-01", "total": "100.00"},
                  result={"status": "ok", "summary": "读回一致"},
                  source="test", path=p) is True
    rows = _read(p)
    assert len(rows) == 1
    e = rows[0]
    assert e["action"] == "update_assets"
    assert e["source"] == "test"
    assert e["target"] == {"id": "111", "name": "示例账户"}
    assert e["detail"]["total"] == "100.00"
    assert e["result"]["status"] == "ok"
    assert e["ts"].endswith("+08:00")


def test_append_does_not_overwrite(tmp_path):
    p = tmp_path / "sub" / "op_log.jsonl"
    log_op("a", result={"status": "ok"}, source="test", path=p)
    log_op("b", result={"status": "skipped"}, source="test", path=p)
    rows = _read(p)
    assert [r["action"] for r in rows] == ["a", "b"]


def test_source_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("YZYX_OP_SOURCE", "mcp:yzyx_example")
    p = tmp_path / "op_log.jsonl"
    log_op("add_record", result={"status": "ok"}, path=p)
    assert _read(p)[0]["source"] == "mcp:yzyx_example"


def test_log_failure_never_raises(tmp_path):
    bad = tmp_path / "a_file"
    bad.write_text("x", encoding="utf-8")
    # 父路径是普通文件 → mkdir/open 必失败，应吞异常返回 False
    assert log_op("x", path=bad / "op_log.jsonl") is False
