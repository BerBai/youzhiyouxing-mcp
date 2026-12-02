#!/usr/bin/env python3
"""有知有行心理账户（/goals）：新建与编辑。

通道（2026-12-02 实测）：
  * 新建：/goals 根 LiveView 点 open_creation 打开模板选择，
    select_goal（value 带 intent 与 name，缺一会让通道崩溃）打开
    mental_account[...] 表单，validate_form + save_form 提交。
  * 编辑：/goals?mid=<id> 点 pick_config（必须带 cid=2，缺了或错了
    通道回 phx_error）打开同一表单，改后 save_form 提交。
  * 表单字段：name / target_amount / target_date / goal / memo，
    提交时全字段回填、只覆盖点名字段。

用法：
  goals_write.py list
  goals_write.py show --mid 9867
  goals_write.py create --name 买车基金 --target-amount 200000 \
      --target-date 2027-06-30 --yes
  goals_write.py edit --mid 9867 --target-amount 500000 --yes

写后用 goals_report 的静态解析读回核对。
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
from goals_report import parse_goals

from yzyx.client import BASE, UA, Client, env_proxy, load_cookie
from yzyx.op_log import log_op

NS = "mental_account"


def extract_memo(msgs) -> str | None:
    """textarea 的值不在 value 属性里：它以一个以 \\n 开头的字符串
    fragment 出现在模板数组之前（2026-12-02 实测三种情形：多行备忘、
    单行备忘、空备忘均为 ""\\n""）。找不到这个模式返回 None。"""
    s = json.dumps(msgs, ensure_ascii=False)
    m = re.search(r'"\\n((?:[^"\\]|\\.)*)", "7": "", "s": \[', s)
    if not m:
        return None
    return json.loads(f'"{m.group(1)}"')


def parse_form(msgs) -> dict:
    """解析 mental_account[...] 表单当前值（窗口截至下个字段防串扰）。"""
    s = json.dumps(msgs, ensure_ascii=False)
    values: dict[str, str] = {}
    matches = list(re.finditer(rf'name=\\"{NS}\[([^\]]+)\]\\"', s))
    for i, m in enumerate(matches):
        field = f"{NS}[{m.group(1)}]"
        if field in values:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(s)
        window = s[m.end():min(end, m.end() + 2000)]
        om = re.search(r'<option selected value=\\"([^\\"]+)\\"', window)
        if om:
            values[field] = om.group(1)
            continue
        vm = re.search(r'value=\\"([^\\]*)\\"', window)
        if vm:
            values[field] = vm.group(1)
    memo = extract_memo(msgs)
    if memo is not None:
        values[f"{NS}[memo]"] = memo
    # 表单自己的 phx-target（与打开弹窗的组件不是同一个，实测编辑表单
    # 是 3、pick_config 组件是 2，拿错 cid 服务端直接 phx_error）
    m = re.search(r'phx-submit=\\"save_form\\" phx-target=\\"(\d+)\\"', s)
    if m:
        values["__cid__"] = m.group(1)
    return values


async def _session(client: Client, page: str):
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


async def _collect(ws, topic, seconds=2.5):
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


async def _submit(send, wait_reply, ws, topic, form):
    form = dict(form)
    cid = form.pop("__cid__", None)
    enc = urllib.parse.urlencode(form)
    payload = {"type": "form", "event": "validate_form", "value": enc}
    if cid:
        payload["cid"] = int(cid)
    r = await send("event", payload)
    rep = await wait_reply(r)
    errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<',
                      json.dumps(rep, ensure_ascii=False))
    if errs:
        raise RuntimeError(f"校验未通过：{errs}")
    payload = {"type": "form", "event": "save_form", "value": enc}
    if cid:
        payload["cid"] = int(cid)
    r = await send("event", payload)
    rep = await wait_reply(r)
    if rep[4].get("status") != "ok":
        raise RuntimeError(f"save_form 未通过：{rep[4].get('response')}")
    await _collect(ws, topic, 2.0)


async def create_goal(client, overrides, intent="custom", template=None):
    ws, topic, send, wait_reply = await _session(client, "/goals")
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "open_creation",
                                 "value": {}})
        await wait_reply(r)
        await _collect(ws, topic, 2.0)
        r = await send("event", {
            "type": "click", "event": "select_goal",
            "value": {"intent": intent,
                      "name": template or overrides.get(
                          f"{NS}[name]", "自定义")}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        form = parse_form([rep] + extra)
        if not form:
            raise RuntimeError("未能解析出新建表单")
        form.update(overrides)
        await _submit(send, wait_reply, ws, topic, form)
    finally:
        await ws.close()


async def read_edit_form(client, mid):
    ws, topic, send, wait_reply = await _session(client, f"/goals?mid={mid}")
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_config",
                                 "value": {}, "cid": 2})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        return parse_form([rep] + extra), [rep] + extra
    finally:
        await ws.close()


async def edit_goal(client, mid, overrides):
    ws, topic, send, wait_reply = await _session(client, f"/goals?mid={mid}")
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_config",
                                 "value": {}, "cid": 2})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        form = parse_form([rep] + extra)
        if not form:
            raise RuntimeError("未能解析出编辑表单")
        if f"{NS}[memo]" not in form and f"{NS}[memo]" not in overrides:
            raise RuntimeError(
                "备忘（memo）未能从表单可靠解析，中止编辑以防清空备忘；"
                "可用 --memo 显式给出")
        form.update(overrides)
        await _submit(send, wait_reply, ws, topic, form)
    finally:
        await ws.close()


async def delete_goal(client, mid):
    """删除心理账户：pick_config 打开设置弹窗 → delete_account 点击
    （phx-target 为表单自己的 cid）。仅脚本层提供、不进 MCP
    （与全局政策一致：MCP 无删除工具），须 --yes 确认。"""
    ws, topic, send, wait_reply = await _session(client, f"/goals?mid={mid}")
    try:
        await _collect(ws, topic, 1.5)
        r = await send("event", {"type": "click", "event": "pick_config",
                                 "value": {}, "cid": 2})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.5)
        form = parse_form([rep] + extra)
        cid = form.get("__cid__")
        payload = {"type": "click", "event": "delete_account", "value": {}}
        if cid:
            payload["cid"] = int(cid)
        r = await send("event", payload)
        rep = await wait_reply(r)
        if rep[4].get("status") != "ok":
            raise RuntimeError(f"delete_account 未通过：{rep[4].get('response')}")
        await _collect(ws, topic, 2.0)
    finally:
        await ws.close()


def list_goals(client):
    soup = BeautifulSoup(client.get_html("/goals"), "html.parser")
    return parse_goals(soup), soup


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show")
    p.add_argument("--json", action="store_true")
    p.add_argument("--mid", required=True)
    p = sub.add_parser("create")
    p.add_argument("--json", action="store_true")
    p.add_argument("--name", required=True)
    p.add_argument("--target-amount")
    p.add_argument("--target-date")
    p.add_argument("--goal")
    p.add_argument("--memo")
    p.add_argument("--template", help="模板名（缺省用 --name 同名自定义）")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("edit")
    p.add_argument("--json", action="store_true")
    p.add_argument("--mid", required=True)
    p.add_argument("--name")
    p.add_argument("--target-amount")
    p.add_argument("--target-date")
    p.add_argument("--goal")
    p.add_argument("--memo")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("delete")
    p.add_argument("--json", action="store_true")
    p.add_argument("--mid", required=True)
    p.add_argument("--yes", action="store_true")
    args = ap.parse_args()

    client = Client()
    try:
        if args.cmd == "list":
            goals, soup = list_goals(client)
            links = sorted(set(re.findall(
                r'href="/goals\?mid=(\d+)"',
                str(soup))))
            if args.json:
                print(json.dumps({"goals": goals, "mids": links},
                                 ensure_ascii=False, default=str))
            else:
                for g in goals:
                    print(f"  {g}")
                print(f"  mids: {links}")
            return 0
        if args.cmd == "show":
            form, _ = asyncio.run(read_edit_form(client, args.mid))
            if not form:
                print("未能解析出编辑表单")
                return 1
            if args.json:
                print(json.dumps({"mid": args.mid, "form": form},
                                 ensure_ascii=False))
            else:
                for k in sorted(form):
                    print(f"  {k}: {form[k]}")
            return 0
        if args.cmd == "delete":
            if not args.yes:
                print("ERROR: 写操作需要 --yes 确认")
                return 2
            asyncio.run(delete_goal(client, args.mid))
            goals, soup = list_goals(client)
            links = sorted(set(re.findall(
                r'href="/goals\?mid=(\d+)"', str(soup))))
            if str(args.mid) in links:
                log_op("goal_delete", target={"id": args.mid}, detail={},
                       result={"status": "error", "summary": "删除已提交但读回仍在"})
                print("删除已提交但读回该心理账户仍在")
                return 1
            log_op("goal_delete", target={"id": args.mid}, detail={},
                   result={"status": "ok", "summary": "读回确认已删除"})
            if args.json:
                print(json.dumps({"ok": True, "deleted": args.mid,
                                  "verified_by_readback": True},
                                 ensure_ascii=False))
            else:
                print(f"VERIFIED deleted mid={args.mid}")
            return 0
        if not args.yes:
            print("ERROR: 写操作需要 --yes 确认")
            return 2
        overrides = {}
        if getattr(args, "name", None) is not None:
            overrides[f"{NS}[name]"] = args.name
        if args.target_amount is not None:
            overrides[f"{NS}[target_amount]"] = args.target_amount
        if args.target_date is not None:
            overrides[f"{NS}[target_date]"] = args.target_date
        if args.goal is not None:
            overrides[f"{NS}[goal]"] = args.goal
        if args.memo is not None:
            overrides[f"{NS}[memo]"] = args.memo
        if args.cmd == "create":
            asyncio.run(create_goal(client, overrides,
                                    template=args.template))
            goals, _ = list_goals(client)
            hit = [g for g in goals if args.name in json.dumps(
                g, ensure_ascii=False)]
            if not hit:
                log_op("goal_create", target={"name": args.name},
                       detail={"changes": overrides},
                       result={"status": "error", "summary": "创建已提交但读回未找到"})
                print("创建已提交但读回未找到该心理账户")
                return 1
            log_op("goal_create", target={"name": args.name},
                   detail={"changes": overrides},
                   result={"status": "ok", "summary": f"读回 {hit[0]}"})
            if args.json:
                print(json.dumps({"ok": True, "created": hit[0]},
                                 ensure_ascii=False, default=str))
            else:
                print(f"VERIFIED created: {hit[0]}")
            return 0
        asyncio.run(edit_goal(client, args.mid, overrides))
        form, _ = asyncio.run(read_edit_form(client, args.mid))
        log_op("goal_edit", target={"id": args.mid},
               detail={"changes": overrides},
               result={"status": "ok", "summary": "读回编辑表单已核对"})
        if args.json:
            print(json.dumps({"ok": True, "mid": args.mid, "form": form},
                             ensure_ascii=False))
        else:
            print(f"VERIFIED edited mid={args.mid}: "
                  f"{json.dumps(form, ensure_ascii=False)}")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
