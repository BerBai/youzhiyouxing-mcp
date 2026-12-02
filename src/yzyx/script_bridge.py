"""MCP 工具到 scripts/ 脚本的桥：以子进程运行脚本的 --json 模式。

为什么走子进程而不是直接 import：脚本各自管理 Client 连接、锁与
并发口径，子进程能原样复用全部行为（含 Cookie 串行锁），且脚本
崩溃不会拖垮 MCP server。代价是每次调用多一次进程启动（可接受）。

脚本目录按仓库布局定位：<root>/scripts，root 为包的上两级。
若脚本不存在（例如只装了 wheel 而没有仓库 checkout），返回
明确的 error JSON，而不是抛异常。

环境要求与进程内工具相同：server 进程的环境里需带代理变量
（http_proxy/https_proxy 等，Client 显式读取），子进程会继承。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def run_script_json(script: str, args: list[str], timeout: int = 300,
                    source: str | None = None) -> str:
    """运行 scripts/<script> 并原样返回其 stdout（应为 JSON 文本）。

    失败时返回 {"error": ..., "message": ...} 的 JSON 字符串。
    source 非空时以环境变量 YZYX_OP_SOURCE 传给子进程，脚本侧统一
    操作日志（op_log）据此把来源标成 mcp:<工具名>，不在本层重复记账。
    """
    path = SCRIPTS / script
    if not path.exists():
        return json.dumps(
            {"error": "unavailable",
             "message": f"脚本 {script} 不在 {SCRIPTS}（MCP 桥需要仓库 checkout）"},
            ensure_ascii=False)
    env = None
    if source:
        env = {**os.environ, "YZYX_OP_SOURCE": source}
    try:
        proc = subprocess.run(
            [sys.executable, str(path), *args],
            cwd=str(ROOT), capture_output=True, text=True, timeout=timeout,
            check=False, env=env)
    except subprocess.TimeoutExpired:
        return json.dumps({"error": "timeout",
                           "message": f"{script} 超过 {timeout}s 未完成"},
                          ensure_ascii=False)
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        msg = out or (proc.stderr or "").strip()[-500:]
        if "Cookie" in msg or "登录" in msg:
            return json.dumps({"error": "auth", "message": msg[:300]},
                              ensure_ascii=False)
        return json.dumps({"error": "script_failed",
                           "message": f"{script} 退出码 {proc.returncode}: {msg[:300]}"},
                          ensure_ascii=False)
    return out
