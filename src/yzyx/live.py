"""LiveView 写入通道（仅新增记录，硬禁删除）。

通道事实（2026-11-29 实测）：
- 更新表单在 /balance/inventory?cid=<cellid> 页：phx-submit="create_cell_record"，
  phx-target=<组件 cid>，字段 record[record_date] / record[total_amount] / record[comment]。
- 提交走 Phoenix Channels 协议（wss://yx.youzhiyouxing.cn/live/websocket，vsn 2.0.0 数组消息）：
  先用页面 HTML 里的 data-phx-session / data-phx-static join，
  再推 {"type":"form","event":"create_cell_record","value":<urlencoded 表单串>,"cid":<组件号>}。
  注意 value 必须是 urlencoded 字符串——传 JSON 对象会让服务端通道崩溃（phx_error）。
- 握手 Cookie 必须用 GET 响应刚轮换过的 _weasley_key，旧值 join 会回 stale。

安全边界（设计要求）：
- 只允许 create_cell_record 一个事件；任何含 delete/remove/destroy 的事件名
  在代码层直接抛错，本模块不提供删除入口，CLI/MCP 也没有删除命令/工具。
"""
from __future__ import annotations

import asyncio
import json
import urllib.parse
from decimal import Decimal, InvalidOperation

import websockets
from bs4 import BeautifulSoup

from . import parsers
from .client import BASE, UA, Client, env_proxy
from .op_log import log_op

ALLOWED_EVENTS = {"create_cell_record"}
_FORBIDDEN_WORDS = ("delete", "remove", "destroy", "drop")


class WriteError(RuntimeError):
    pass


def _check_event(event: str) -> None:
    low = event.lower()
    if any(w in low for w in _FORBIDDEN_WORDS):
        raise WriteError(f"禁止的操作：事件 {event} 属于删除类，本工具硬禁删除。")
    if event not in ALLOWED_EVENTS:
        raise WriteError(f"未在白名单内的事件：{event}（只允许 {sorted(ALLOWED_EVENTS)}）。")


def _parse_lv(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(attrs={"data-phx-main": True})
    if root is None:
        raise WriteError("页面里找不到 LiveView 根节点，无法建立写入通道。")
    form = soup.find("form", attrs={"phx-submit": True})
    if form is None:
        raise WriteError("页面里找不到更新表单。")
    csrf_meta = soup.find("meta", attrs={"name": "csrf-token"})
    return {
        "session": root["data-phx-session"],
        "static": root["data-phx-static"],
        "lvid": root["id"],
        "csrf": csrf_meta["content"] if csrf_meta else "",
        "event": form["phx-submit"],
        "cid": int(form.get("phx-target", "0") or 0),
    }


async def _join_and_push(lv: dict, cookie: str, page: str, payload: dict) -> dict:
    ws_url = (BASE.replace("https://", "wss://") + "/live/websocket?vsn=2.0.0&_csrf_token="
              + urllib.parse.quote(lv["csrf"]))
    headers = {"Cookie": cookie, "Origin": BASE, "User-Agent": UA}
    topic = f"lv:{lv['lvid']}"
    async with websockets.connect(ws_url, additional_headers=headers,
                                  open_timeout=25, proxy=env_proxy()) as ws:
        await ws.send(json.dumps(["1", "1", topic, "phx_join", {
            "url": BASE + page,
            "params": {"_csrf_token": lv["csrf"], "_mounts": 0},
            "session": lv["session"], "static": lv["static"],
        }]))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if msg[3] == "phx_reply":
                if msg[4].get("status") != "ok":
                    raise WriteError(f"LiveView join 失败：{msg[4].get('response')}")
                break
            if msg[3] == "phx_error":
                raise WriteError("LiveView join 时通道出错。")
        await ws.send(json.dumps(["1", "2", topic, "event", payload]))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if msg[3] == "phx_error":
                raise WriteError("提交时服务端通道崩溃（phx_error），记录未写入。")
            if msg[3] == "phx_reply" and msg[1] == "2":
                if msg[4].get("status") != "ok":
                    raise WriteError(f"提交被拒绝：{msg[4].get('response')}")
                return msg[4]


def update_cell_record(client: Client, cid: str, amount: str,
                       record_date: str, comment: str = "") -> dict:
    """给盘点账户 cid 新增一条记录（金额快照）。写后自动读回验证。

    结果确定后记统一操作日志（op_log）；金额格式错误也记一条 error。
    source 经环境变量 YZYX_OP_SOURCE 区分（MCP 工具会注入 mcp:<工具名>，
    CLI 直调则回落脚本名）。
    """
    try:
        amt = Decimal(amount.replace(",", ""))
    except InvalidOperation:
        log_op("update_cell", target={"id": cid},
               detail={"date": record_date, "amount": amount, "comment": comment},
               result={"status": "error", "summary": "金额格式不对"})
        raise WriteError(f"金额格式不对：{amount}")
    page = f"/balance/inventory?cid={cid}"
    html = client.get_html(page)
    lv = _parse_lv(html)
    _check_event(lv["event"])
    value = urllib.parse.urlencode({
        "record[record_date]": record_date,
        "record[total_amount]": str(amt),
        "record[comment]": comment,
    })
    payload = {"type": "form", "event": lv["event"], "value": value, "cid": lv["cid"]}
    reply = asyncio.run(_join_and_push(lv, client.cookie, page, payload))
    # 读回验证：最新一条记录应为刚写入的日期+金额
    after = parsers.parse_cell(client.get_html(page))
    verified = any(
        r["date"] == record_date and Decimal(r["amount"].replace(",", "")) == amt
        for r in after.get("recent_records", []))
    result = {
        "cid": cid, "amount": str(amt), "date": record_date, "comment": comment,
        "reply_status": reply.get("status"),
        "verified_by_readback": verified,
        "current_amount": after.get("current_amount"),
    }
    log_op("update_cell", target={"id": cid},
           detail={"date": record_date, "amount": str(amt), "comment": comment},
           result={"status": "ok" if verified else "unverified",
                   "summary": f"current_amount={result['current_amount']} "
                              f"verified_by_readback={verified}"})
    return result
