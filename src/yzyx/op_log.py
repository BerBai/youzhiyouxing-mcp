"""统一本地操作日志：所有写操作在最终结果确定后追一条到 data/op_log.jsonl。

设计口径（2026-12-02 Pai 拍板）：
- append-only JSONL，一行一条；与 abook_edit_record 的细账
  data/edit_log.jsonl 并存（本日志是跨脚本总账，细账保留不动）。
- 字段：ts（ISO 8601，带 +08:00 时区）、source（脚本名；经 MCP 桥
  调用时为 mcp:<工具名>，由 script_bridge 以环境变量 YZYX_OP_SOURCE
  注入）、action、target（{id, name}）、detail（该操作关键参数）、
  result（{status: ok/skipped/error/..., summary: 读回摘要}）。
- 日志只落本地 data/（已 gitignore），绝不进仓库。
- 写日志失败绝不能拖垮主操作：吞掉全部异常，只往 stderr 提示。
- 日志路径可用环境变量 YZYX_OP_LOG_PATH 覆盖（测试注入 tmp 用）。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TZ = timezone(timedelta(hours=8))
_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "op_log.jsonl"


def op_log_path() -> Path:
    override = os.environ.get("YZYX_OP_LOG_PATH")
    return Path(override) if override else _DEFAULT_PATH


def default_source() -> str:
    """来源：环境变量优先（MCP 桥注入 mcp:<工具名>），否则用 argv[0] 的脚本名。"""
    env = os.environ.get("YZYX_OP_SOURCE")
    if env:
        return env
    argv0 = Path(sys.argv[0]).stem if sys.argv and sys.argv[0] else ""
    return argv0 or "unknown"


def log_op(action: str, target: dict | None = None, detail: dict | None = None,
           result: dict | None = None, source: str | None = None,
           path: Path | None = None) -> bool:
    """追一条操作日志。成功返回 True；失败返回 False（仅 stderr 提示，永不抛）。"""
    try:
        entry = {
            "ts": datetime.now(_TZ).isoformat(timespec="seconds"),
            "source": source or default_source(),
            "action": action,
            "target": target or {},
            "detail": detail or {},
            "result": result or {},
        }
        p = path or op_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception as e:  # noqa: BLE001 — 日志失败不能影响主操作
        print(f"WARN: op_log 写入失败（不影响主操作）：{e}", file=sys.stderr)
        return False
