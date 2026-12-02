#!/usr/bin/env python3
"""有知有行资产盘点：账户（格子）配置查看与修改。

配置共 5 个字段：name（名称）、category（分类）、four_money（四笔钱
归属）、currency（币种）、family_member_id（家庭成员）。修改时未指定的
字段一律按当前值回填，只改点名的字段；金额与记录不动。

用法（用项目 .venv 的 python 跑）：
  cell_config.py show <cid>
  cell_config.py set <cid> --name 新名字 --yes
  cell_config.py set <cid> --four-money LONG_TERM --yes

通道：盘点页 LiveView 的 pick_cell_config 事件打开配置组件，
validate_form / update_cell 提交。事件护栏：只允许这三个事件，
任何删除类事件直接抛错；本脚本不提供记录删除入口（与全项目一致）。
"""
import argparse
import asyncio
import json
import re
import sys
import urllib.parse
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

import websockets

from yzyx import parsers
from yzyx.cli import fetch_inventory
from yzyx.client import BASE, UA, Client, env_proxy
from yzyx.live import _parse_lv
from yzyx.op_log import log_op

ALLOWED = {'pick_cell_config', 'validate_form', 'update_cell'}
FIELDS = ('name', 'category', 'family_member_id', 'four_money', 'currency')


def _check(event):
    low = event.lower()
    if any(w in low for w in ('delete', 'remove', 'destroy', 'drop')):
        raise RuntimeError(f'禁止的操作：{event}')
    if event not in ALLOWED:
        raise RuntimeError(f'未在白名单内的事件：{event}')


def _field_region(msgs, field):
    """找包含该字段 name 的最小 dict 子树并序列化——避免跨字段串扰。"""
    anchor = f'name="cell_update[{field}]"'
    best = None

    def walk(node):
        nonlocal best
        if isinstance(node, dict):
            s = json.dumps(node, ensure_ascii=False).replace('\\"', '"')
            if anchor in s and (best is None or len(s) < len(best)):
                best = s
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(msgs)
    return best


def _extract(region, field):
    """在字段区域内、锚点之后、下一个字段锚点之前提取当前值。

    select 型字段取 selected option；input 型字段取紧随的 value。
    """
    if region is None:
        return None
    anchor = region.find(f'name="cell_update[{field}]"')
    if anchor < 0:
        return None
    rest = region[anchor:]
    nxt = rest.find('name="cell_update[', 10)
    if nxt > 0:
        rest = rest[:nxt]
    opt_pos = rest.find('<option')
    val_m = re.search(r'value="([^"]*)"', rest)
    if opt_pos >= 0 and (val_m is None or opt_pos < val_m.start()):
        m = re.search(r'<option[^>]*\bselected\b[^>]*>', rest)
        if m:
            v = re.search(r'value="([^"]*)"', m.group(0))
            return v.group(1) if v else None
        return None
    return val_m.group(1) if val_m else None


def _find_component(node):
    """在 diff 结构里找渲染了 cell_update 表单的组件号。"""
    if isinstance(node, dict):
        comps = node.get('c')
        if isinstance(comps, dict):
            for cid, sub in comps.items():
                if 'cell_update' in json.dumps(sub, ensure_ascii=False):
                    return int(cid)
        for v in node.values():
            r = _find_component(v)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _find_component(v)
            if r is not None:
                return r
    return None


def parse_config(msgs):
    """从 pick_cell_config 的回复消息里提取配置表单当前值与组件号。

    返回 (values: dict, component_cid: int | None)。
    """
    t = json.dumps(msgs, ensure_ascii=False).replace('\\"', '"').replace('\\n', '\n')
    values = {}
    for f in FIELDS:
        v = _extract(_field_region(msgs, f), f)
        if v is not None:
            values[f] = v
    cid = _find_component(msgs)
    if cid is None:
        form = re.search(r'<form[^>]*phx-submit="update_cell"[^>]*>', t)
        if form:
            tgt = re.search(r'phx-target="(\d+)"', form.group(0))
            if tgt:
                cid = int(tgt.group(1))
    return values, cid


async def _session(client, cid):
    """连上盘点页 LV，返回 (ws, topic, send, wait_reply, msgs)。"""
    page = f'/balance/inventory?cid={cid}'
    html = client.get_html(page)
    lv = _parse_lv(html)
    ws_url = (BASE.replace('https://', 'wss://') + '/live/websocket?vsn=2.0.0&_csrf_token='
              + urllib.parse.quote(lv['csrf']))
    headers = {'Cookie': client.cookie, 'Origin': BASE, 'User-Agent': UA}
    ws = await websockets.connect(ws_url, additional_headers=headers,
                                  open_timeout=25, proxy=env_proxy())
    topic = f"lv:{lv['lvid']}"
    seq = 0
    msgs = []

    async def send(event, payload):
        nonlocal seq
        seq += 1
        ref = str(seq)
        await ws.send(json.dumps([ref, ref, topic, event, payload]))
        return ref

    async def wait_reply(ref):
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 45))
            msgs.append(msg)
            if msg[2] == topic and msg[3] == 'phx_reply' and msg[1] == ref:
                return msg

    ref = await send('phx_join', {
        'url': BASE + page, 'params': {'_csrf_token': lv['csrf'], '_mounts': 0},
        'session': lv['session'], 'static': lv['static']})
    await wait_reply(ref)
    return ws, send, wait_reply, msgs


async def _push(send, wait_reply, event, value, comp_cid=None):
    _check(event)
    payload = {'type': 'form' if event != 'pick_cell_config' else 'click',
               'event': event, 'value': value}
    if comp_cid is not None:
        payload['cid'] = comp_cid
    ref = await send('event', payload)
    return await wait_reply(ref)


async def _drain(ws, msgs, quiet=1.5, cap=25.0):
    """收集消息：首条最多等 15 秒，其后静默 quiet 秒即停（上限 cap 秒）。"""
    loop = asyncio.get_event_loop()
    end = loop.time() + cap
    first = True
    while loop.time() < end:
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 15.0 if first else quiet))
            msgs.append(msg)
            first = False
        except TimeoutError:
            break


async def show_config(client, cid):
    ws, send, _wait_reply, msgs = await _session(client, cid)
    try:
        _check('pick_cell_config')
        await send('event', {'type': 'click', 'event': 'pick_cell_config', 'value': {'cellid': str(cid)}})
        await _drain(ws, msgs)
        values, comp = parse_config(msgs)
        return values, comp
    finally:
        await ws.close()


async def set_config(client, cid, overrides):
    ws, send, wait_reply, msgs = await _session(client, cid)
    try:
        _check('pick_cell_config')
        await send('event', {'type': 'click', 'event': 'pick_cell_config', 'value': {'cellid': str(cid)}})
        await _drain(ws, msgs)
        values, comp = parse_config(msgs)
        if comp is None:
            raise RuntimeError('没有在回复里定位到配置组件号，已中止（未写入）。')
        missing = [f for f in FIELDS if f not in values]
        if missing:
            raise RuntimeError(f'当前值解析不全，缺字段 {missing}，已中止（未写入）。')
        new_values = {**values, **overrides}
        form = {f'cell_update[{f}]': new_values[f] for f in FIELDS}
        rep = await _push(send, wait_reply, 'validate_form', urllib.parse.urlencode(form), comp)
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f'validate_form 未通过：{rep[4].get("response")}')
        rep = await _push(send, wait_reply, 'update_cell', urllib.parse.urlencode(form), comp)
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f'update_cell 未通过：{rep[4].get("response")}')
        return values, new_values
    finally:
        await ws.close()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p_show = sub.add_parser('show')
    p_show.add_argument('cid')
    p_set = sub.add_parser('set')
    p_set.add_argument('cid')
    p_set.add_argument('--name')
    p_set.add_argument('--category')
    p_set.add_argument('--four-money', dest='four_money')
    p_set.add_argument('--currency')
    p_set.add_argument('--member', dest='family_member_id')
    p_set.add_argument('--yes', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        if args.cmd == 'show':
            values, _comp = asyncio.run(show_config(client, args.cid))
            cell = parsers.parse_cell(client.get_html(f'/balance/inventory?cid={args.cid}'))
            print(f"cell {args.cid} · 当前金额 {cell.get('current_amount')}")
            if not values:
                print('未能从回复里解析出配置表单（可能页面结构有变化）。')
                return 1
            for f in FIELDS:
                print(f'  {f}: {values.get(f)}')
            return 0
        overrides = {k: v for k, v in {
            'name': args.name, 'category': args.category,
            'four_money': args.four_money, 'currency': args.currency,
            'family_member_id': args.family_member_id}.items() if v is not None}
        if not overrides:
            print('ERROR 没有指定要改的字段')
            return 1
        if not args.yes:
            print('ERROR 修改需带 --yes 确认')
            return 1
        old, _new = asyncio.run(set_config(client, args.cid, overrides))
        inv = fetch_inventory(client)
        row = next((a for a in inv['accounts'] if a['cid'] == args.cid), None)
        log_op('cell_set_config', target={'id': args.cid},
               detail={'changes': {f: [old.get(f), v] for f, v in overrides.items()}},
               result={'status': 'ok',
                       'summary': f"盘点读回 {row['name'] if row else '（未找到）'}"})
        for f, v in overrides.items():
            print(f'  {f}: {old.get(f)} -> {v}')
        print(f"读回验证: 盘点里该格 = {row['name'] if row else '（未找到）'} · "
              f"金额 {row['amount'] if row else '?'}（金额未动）")
        return 0
    finally:
        client.close()


if __name__ == '__main__':
    sys.exit(main())
