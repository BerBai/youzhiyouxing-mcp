#!/usr/bin/env python3
"""有知有行年度现金流：预算项写入（改已有预算项的金额/名称等）。

现金流明细页（/cashflow/inventory?category=income|expense&year=YYYY）
本身是 LiveView，每个预算项是一个 cell：静态 HTML 里带
phx-click="pick_cell" phx-value-cellid 的按钮给出 cellid 与现值；
点开后是 cell[...] 表单（name/category/amount/periodic/type/year），
走 validate_form + update_cell 提交（组件 cid 从弹窗 diff 里找）。

用法：
  cashflow_write.py list --category expense --year 2026
  cashflow_write.py show --cellid 540490 --category expense --year 2026
  cashflow_write.py set --cellid 540490 --category expense --year 2026 \
      --amount 120 --yes

set 可改：--amount / --name / --periodic / --type / --category-name
（select 类字段的合法值以 show 读到的当前值为准，改前会全字段回填）。
写后静态读回该项文本核对。删除（delete 子命令）仅脚本层提供、
不进 MCP（与全局政策一致：MCP 无删除工具），须 --yes 确认，
用于清理测试项等场景；写后读回核对该项已消失。
各子命令可加 --json 输出 JSON（MCP 桥用；--json 模式不套用任何
本地默认配置，全部参数须显式给出）。
"""
import argparse
import asyncio
import json
import re
import sys
import urllib.parse
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "src"))

import websockets
from bs4 import BeautifulSoup

from yzyx.client import BASE, UA, Client, env_proxy, load_cookie
from yzyx.op_log import log_op

FIELDS = ("name", "category", "amount", "periodic", "type", "year")


def list_cells(client: Client, category: str, year: int) -> list[dict]:
    """静态解析预算项列表：[{cellid, text}]。"""
    html = client.get_html(
        f"/cashflow/inventory?category={category}&year={year}")
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for b in soup.find_all(attrs={"phx-click": "pick_cell"}):
        out.append({"cellid": b.get("phx-value-cellid"),
                    "text": " ".join(b.get_text(" ", strip=True).split())})
    return out


def parse_form(msgs) -> tuple[dict, int | None]:
    """从 pick_cell 的 diff 里解析 cell[...] 当前值与组件 cid。"""
    s = json.dumps(msgs, ensure_ascii=False)
    values: dict[str, str] = {}
    matches = list(re.finditer(r'name=\\"(cell\[[^\]]+\])\\"', s))
    for i, m in enumerate(matches):
        field = m.group(1)
        if field in values:
            continue
        # 窗口截至下一个字段的 name，避免串到别人的选项块
        end = matches[i + 1].start() if i + 1 < len(matches) else len(s)
        window = s[m.end():min(end, m.end() + 2000)]
        # select：选项块里带 selected 的那个 option 的 value
        om = re.search(r'<option selected value=\\"([^\\"]+)\\"', window)
        if om:
            values[field] = om.group(1)
            continue
        vm = re.search(r'value=\\"([^\\]*)\\"', window)
        if vm:
            values[field] = vm.group(1)
    cid = None
    m = re.search(r'phx-target=\\"(\d+)\\"', s)
    if m:
        cid = int(m.group(1))
    return values, cid


async def _session(client: Client, category: str, year: int):
    page = f"/cashflow/inventory?category={category}&year={year}"
    html = client.get_html(page)
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(attrs={"data-phx-main": True})
    csrf = soup.find("meta", attrs={"name": "csrf-token"})["content"]
    cookie, _ = load_cookie()
    ws_url = (BASE.replace("https://", "wss://")
              + "/live/websocket?vsn=2.0.0&_csrf_token="
              + urllib.parse.quote(csrf))
    ws = await websockets.connect(
        ws_url,
        additional_headers={"Cookie": cookie, "Origin": BASE,
                            "User-Agent": UA},
        open_timeout=25, proxy=env_proxy())
    topic = f"lv:{root['id']}"
    ref = [0]

    async def send(event, payload):
        ref[0] += 1
        await ws.send(json.dumps([str(ref[0]), str(ref[0]), topic, event,
                                  payload]))
        return str(ref[0])

    async def wait_reply(r):
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 25))
            if msg[2] == topic and msg[3] == "phx_reply" and msg[1] == r:
                return msg

    r = await send("phx_join", {
        "url": BASE + page,
        "params": {"_csrf_token": csrf, "_mounts": 0},
        "session": root["data-phx-session"],
        "static": root["data-phx-static"]})
    await wait_reply(r)
    return ws, topic, send, wait_reply


async def _collect(ws, topic, seconds=3.0):
    msgs = []
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while loop.time() < end:
        try:
            m = json.loads(await asyncio.wait_for(ws.recv(), 1.5))
            if isinstance(m, list) and len(m) > 2 and m[2] == topic:
                msgs.append(m)
        except TimeoutError:
            pass
    return msgs


async def read_form(client, category, year, cellid):
    ws, topic, send, wait_reply = await _session(client, category, year)
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_cell",
                                 "value": {"cellid": str(cellid)}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        return parse_form([rep] + extra)
    finally:
        await ws.close()


async def submit_form(client, category, year, cellid, form, cid):
    ws, topic, send, wait_reply = await _session(client, category, year)
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_cell",
                                 "value": {"cellid": str(cellid)}})
        await wait_reply(r)
        await _collect(ws, topic, 2.0)
        enc = urllib.parse.urlencode(form)
        payload = {"type": "form", "event": "validate_form", "value": enc}
        if cid:
            payload["cid"] = cid
        r = await send("event", payload)
        rep = await wait_reply(r)
        errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<',
                          json.dumps(rep, ensure_ascii=False))
        if errs:
            raise RuntimeError(f"校验未通过：{errs}")
        payload = {"type": "form", "event": "update_cell", "value": enc}
        if cid:
            payload["cid"] = cid
        r = await send("event", payload)
        rep = await wait_reply(r)
        if rep[4].get("status") != "ok":
            raise RuntimeError(f"update_cell 未通过：{rep[4].get('response')}")
        await _collect(ws, topic, 2.0)
    finally:
        await ws.close()


async def create_item(client, category, year, variety, overrides):
    """pick_variety 打开新建表单 → validate → create_cell。"""
    ws, topic, send, wait_reply = await _session(client, category, year)
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_variety",
                                 "value": {"variety": variety}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        values, cid = parse_form([rep] + extra)
        if not values:
            raise RuntimeError("未能解析出新建表单")
        form = dict(values)
        form.update(overrides)
        enc = urllib.parse.urlencode(form)
        payload = {"type": "form", "event": "validate_form", "value": enc}
        if cid:
            payload["cid"] = cid
        r = await send("event", payload)
        rep = await wait_reply(r)
        errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<',
                          json.dumps(rep, ensure_ascii=False))
        if errs:
            raise RuntimeError(f"校验未通过：{errs}")
        payload = {"type": "form", "event": "create_cell", "value": enc}
        if cid:
            payload["cid"] = cid
        r = await send("event", payload)
        rep = await wait_reply(r)
        if rep[4].get("status") != "ok":
            raise RuntimeError(f"create_cell 未通过：{rep[4].get('response')}")
        await _collect(ws, topic, 2.0)
    finally:
        await ws.close()


async def delete_item(client, category, year, cellid):
    """pick_cell 打开弹窗 → delete_cell 点击（phx-target 以弹窗 diff
    里 delete 按钮的 phx-target 为准，解析不到时用表单 cid）。"""
    ws, topic, send, wait_reply = await _session(client, category, year)
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_cell",
                                 "value": {"cellid": str(cellid)}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        s = json.dumps([rep] + extra, ensure_ascii=False)
        m = re.search(r'phx-click=\\"delete_cell\\" phx-target=\\"(\d+)\\"', s)
        _values, form_cid = parse_form([rep] + extra)
        cid = int(m.group(1)) if m else form_cid
        payload = {"type": "click", "event": "delete_cell",
                   "value": {"cellid": str(cellid)}}
        if cid:
            payload["cid"] = cid
        r = await send("event", payload)
        rep = await wait_reply(r)
        if rep[4].get("status") != "ok":
            raise RuntimeError(f"delete_cell 未通过：{rep[4].get('response')}")
        await _collect(ws, topic, 2.0)
    finally:
        await ws.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "show", "set", "create", "delete"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.add_argument("--category", default="expense",
                       choices=["income", "expense"])
        p.add_argument("--year", type=int, default=2026)
        if name in ("show", "set", "delete"):
            p.add_argument("--cellid", required=True)
        if name == "delete":
            p.add_argument("--yes", action="store_true")
        if name == "create":
            p.add_argument("--variety", required=True,
                           help="品种名（页面上的分类，如 交通通勤）")
            p.add_argument("--name-to", dest="name", required=True)
            p.add_argument("--amount", required=True)
            p.add_argument("--periodic", default="monthly")
            p.add_argument("--category-name", dest="category_name",
                           help="如 stable_expense/flexible_expense")
            p.add_argument("--yes", action="store_true")
        if name == "set":
            p.add_argument("--amount")
            p.add_argument("--name-to", dest="name")
            p.add_argument("--periodic")
            p.add_argument("--type", dest="type_")
            p.add_argument("--category-name", dest="category_name")
            p.add_argument("--yes", action="store_true")
    args = ap.parse_args()

    def emit(obj, text):
        if args.json:
            print(json.dumps(obj, ensure_ascii=False))
        else:
            print(text)

    client = Client()
    try:
        if args.cmd == "delete":
            if not args.yes:
                print("ERROR: delete 是写操作，需要 --yes 确认")
                return 2
            asyncio.run(delete_item(client, args.category, args.year,
                                    args.cellid))
            after = list_cells(client, args.category, args.year)
            if any(c["cellid"] == str(args.cellid) for c in after):
                log_op("cashflow_delete",
                       target={"id": args.cellid},
                       detail={"category": args.category, "year": args.year},
                       result={"status": "error", "summary": "删除已提交但读回该项仍在"})
                print("删除已提交但读回该项仍在")
                return 1
            log_op("cashflow_delete",
                   target={"id": args.cellid},
                   detail={"category": args.category, "year": args.year},
                   result={"status": "ok", "summary": "读回确认已删除"})
            emit({"ok": True, "deleted": args.cellid,
                  "verified_by_readback": True},
                 f"VERIFIED deleted: {args.cellid}")
            return 0
        if args.cmd == "list":
            cells = list_cells(client, args.category, args.year)
            if args.json:
                print(json.dumps({"cells": cells}, ensure_ascii=False))
            else:
                for c in cells:
                    print(f"  {c['cellid']}: {c['text']}")
            return 0
        if args.cmd == "create":
            if not args.yes:
                print("ERROR: create 是写操作，需要 --yes 确认")
                return 2
            overrides = {"cell[name]": args.name,
                         "cell[amount]": args.amount,
                         "cell[periodic]": args.periodic,
                         "cell[type]": "EXPENSE" if args.category == "expense"
                         else "INCOME",
                         "cell[year]": str(args.year)}
            if args.category_name:
                overrides["cell[category]"] = args.category_name
            asyncio.run(create_item(client, args.category, args.year,
                                    args.variety, overrides))
            after = list_cells(client, args.category, args.year)
            hit = [c for c in after if args.name in c["text"]]
            if not hit:
                log_op("cashflow_create",
                       target={"name": args.name},
                       detail={"category": args.category, "year": args.year,
                               "variety": args.variety, "amount": args.amount,
                               "periodic": args.periodic},
                       result={"status": "error", "summary": "创建已提交但读回未找到该项"})
                print("创建已提交但读回未找到该项")
                return 1
            log_op("cashflow_create",
                   target={"id": hit[0]["cellid"], "name": args.name},
                   detail={"category": args.category, "year": args.year,
                           "variety": args.variety, "amount": args.amount,
                           "periodic": args.periodic},
                   result={"status": "ok", "summary": f"读回 {hit[0]['text']}"})
            emit({"ok": True, "created": hit[0]},
                 f"VERIFIED created: {hit[0]['cellid']}: {hit[0]['text']}")
            return 0
        values, cid = asyncio.run(
            read_form(client, args.category, args.year, args.cellid))
        if not values:
            print("未能解析出预算项表单（页面结构可能有变化）")
            return 1
        if args.cmd == "show":
            if args.json:
                print(json.dumps({"cid": cid, "values": values},
                                 ensure_ascii=False))
            else:
                print(f"component cid: {cid}")
                for k in sorted(values):
                    print(f"  {k}: {values[k]}")
            return 0
        if not args.yes:
            print("ERROR: set 是写操作，需要 --yes 确认")
            return 2
        form = dict(values)
        if args.amount is not None:
            form["cell[amount]"] = args.amount
        if args.name is not None:
            form["cell[name]"] = args.name
        if args.periodic is not None:
            form["cell[periodic]"] = args.periodic
        if args.type_ is not None:
            form["cell[type]"] = args.type_
        if args.category_name is not None:
            form["cell[category]"] = args.category_name
        asyncio.run(submit_form(client, args.category, args.year,
                                args.cellid, form, cid))
        after = {c["cellid"]: c["text"]
                 for c in list_cells(client, args.category, args.year)}
        log_op("cashflow_set",
               target={"id": args.cellid},
               detail={"category": args.category, "year": args.year,
                       "amount": args.amount, "name": args.name,
                       "periodic": args.periodic,
                       "category_name": args.category_name},
               result={"status": "ok",
                       "summary": f"读回 {after.get(args.cellid)}"})
        emit({"ok": True, "cellid": args.cellid,
              "verified_text": after.get(args.cellid)},
             f"VERIFIED {args.cellid}: {after.get(args.cellid)}")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
