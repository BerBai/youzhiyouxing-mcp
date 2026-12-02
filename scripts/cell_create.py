#!/usr/bin/env python3
"""有知有行资产盘点：新建账户（格子）。

流程（2026-12-01 实测）：盘点页点「添加」(open_asset_creation) →
选品类 (pick_variety，含预设品类与「自定义」__other__) → 表单
validate_form / create_cell 提交。字段：cell[type]（默认 ASSETS）、
cell[category]、cell[family_member_id]、cell[name]、cell[total_amount]
（初始金额）、cell[currency]、cell[four_money]。

用法（用项目 .venv 的 python 跑）：
  cell_create.py --name 我的新账户 --category liquid_assets --amount 100 --yes
  cell_create.py --name 测试 --dry-run        # 只走到 validate_form，不提交

只允许新增；不提供任何删除入口（与全项目一致）。新建后请在盘点里
读回核对；如需删除测试账户，请在网页端手动操作。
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
from bs4 import BeautifulSoup

from yzyx.cli import fetch_inventory
from yzyx.client import BASE, UA, Client, env_proxy
from yzyx.op_log import log_op

ALLOWED = {'open_asset_creation', 'pick_variety', 'validate_form', 'create_cell'}
FIELDS = ('type', 'category', 'family_member_id', 'name', 'total_amount',
          'currency', 'four_money')
CATEGORIES = ('liquid_assets', 'fixed_assets', 'investment', 'receivables', 'liabilities')


def _check(event):
    low = event.lower()
    if any(w in low for w in ('delete', 'remove', 'destroy', 'drop')):
        raise RuntimeError(f'禁止的操作：{event}')
    if event not in ALLOWED:
        raise RuntimeError(f'未在白名单内的事件：{event}')


def _field_region(msgs, field):
    anchor = f'name="cell[{field}]"'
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
    if region is None:
        return None
    anchor = region.find(f'name="cell[{field}]"')
    if anchor < 0:
        return None
    rest = region[anchor:]
    nxt = rest.find('name="cell[', 10)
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


def parse_create_form(msgs):
    """提取创建表单的当前值与组件号。"""
    values = {}
    for f in FIELDS:
        v = _extract(_field_region(msgs, f), f)
        if v is not None:
            values[f] = v
    t = json.dumps(msgs, ensure_ascii=False).replace('\\"', '"')
    m = re.search(r'phx-submit="create_cell"\s+phx-target="(\d+)"', t)
    comp = int(m.group(1)) if m else None
    return values, comp


async def create_flow(client, opts, dry_run):
    page = '/balance/inventory'
    html = client.get_html(page)
    soup = BeautifulSoup(html, 'html.parser')
    root = soup.find(attrs={'data-phx-main': True})
    csrf = soup.find('meta', attrs={'name': 'csrf-token'})['content']
    ws_url = (BASE.replace('https://', 'wss://') + '/live/websocket?vsn=2.0.0&_csrf_token='
              + urllib.parse.quote(csrf))
    headers = {'Cookie': client.cookie, 'Origin': BASE, 'User-Agent': UA}
    msgs = []
    async with websockets.connect(ws_url, additional_headers=headers,
                                  open_timeout=25, proxy=env_proxy()) as ws:
        topic = f"lv:{root['id']}"
        seq = 0

        async def push(payload, want_reply=True):
            nonlocal seq
            seq += 1
            ref = str(seq)
            await ws.send(json.dumps([ref, ref, topic, 'event', payload]))
            if not want_reply:
                return None
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 30))
                msgs.append(msg)
                if msg[3] == 'phx_reply' and msg[1] == ref:
                    return msg

        await ws.send(json.dumps(['1', '1', topic, 'phx_join', {
            'url': BASE + page, 'params': {'_csrf_token': csrf, '_mounts': 0},
            'session': root['data-phx-session'], 'static': root['data-phx-static']}]))
        seq = 1
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 30))
            msgs.append(msg)
            if msg[3] == 'phx_reply':
                break
        _check('open_asset_creation')
        await push({'type': 'click', 'event': 'open_asset_creation', 'value': {}})
        _check('pick_variety')
        await push({'type': 'click', 'event': 'pick_variety',
                    'value': {'category': opts['category'], 'variety': opts['variety']}})
        values, comp = parse_create_form(msgs)
        if comp is None:
            raise RuntimeError('没有定位到创建表单组件，已中止（未创建）。')
        missing = [f for f in ('type', 'category', 'family_member_id') if f not in values]
        if missing:
            raise RuntimeError(f'表单默认值解析不全 {missing}，已中止（未创建）。')
        form = {
            'cell[type]': values['type'],
            'cell[category]': opts['category'],
            'cell[family_member_id]': values['family_member_id'],
            'cell[name]': opts['name'],
            'cell[total_amount]': opts['amount'],
            'cell[currency]': opts['currency'] or values.get('currency', 'CNY'),
            'cell[four_money]': opts['four_money'] if opts['four_money'] is not None
                                 else values.get('four_money', ''),
        }
        encoded = urllib.parse.urlencode(form)
        _check('validate_form')
        rep = await push({'type': 'form', 'event': 'validate_form', 'value': encoded, 'cid': comp})
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f'validate_form 未通过：{rep[4].get("response")}')
        if dry_run:
            return {'dry_run': True, 'form': form}
        _check('create_cell')
        rep = await push({'type': 'form', 'event': 'create_cell', 'value': encoded, 'cid': comp})
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f'create_cell 未通过：{rep[4].get("response")}')
        return {'dry_run': False, 'form': form}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--name', required=True)
    ap.add_argument('--category', default='liquid_assets', choices=CATEGORIES)
    ap.add_argument('--variety', default='__other__', help='预设品类名或 __other__（自定义）')
    ap.add_argument('--amount', default='0', help='初始金额')
    ap.add_argument('--currency', default='')
    ap.add_argument('--four-money', dest='four_money', default=None,
                    help='SPARE/STEADY/LONGTERM，缺省用表单默认')
    ap.add_argument('--dry-run', action='store_true', help='只验证表单、不提交创建')
    ap.add_argument('--yes', action='store_true')
    args = ap.parse_args()
    if not args.dry_run and not args.yes:
        print('ERROR 创建需带 --yes 确认（或先用 --dry-run 验证表单）')
        return 1

    opts = {'name': args.name, 'category': args.category, 'variety': args.variety,
            'amount': args.amount, 'currency': args.currency, 'four_money': args.four_money}
    client = Client()
    try:
        result = asyncio.run(create_flow(client, opts, args.dry_run))
        if result['dry_run']:
            print('DRY-RUN OK：表单验证通过，未创建。表单值：')
            for k, v in result['form'].items():
                print(f'  {k}: {v}')
            return 0
        inv = fetch_inventory(client)
        row = next((a for a in inv['accounts']
                    if a['name'] == args.name and a['category'] == args.category), None)
        if row:
            log_op('cell_create',
                   target={'id': row['cid'], 'name': row['name']},
                   detail={'category': args.category, 'variety': args.variety,
                           'amount': args.amount, 'currency': args.currency,
                           'four_money': args.four_money},
                   result={'status': 'ok',
                           'summary': f"盘点读回 金额 {row['amount']} 日期 {row['date']}"})
            print(f"CREATED cid={row['cid']} · {row['name']} · {row['category']} · "
                  f"金额 {row['amount']} · 日期 {row['date']}")
            return 0
        log_op('cell_create', target={'name': args.name},
               detail={'category': args.category, 'variety': args.variety,
                       'amount': args.amount},
               result={'status': 'unverified',
                       'summary': '提交成功但盘点里暂未找到该账户'})
        print('WARN 提交成功但盘点里暂未找到该账户，可能有延迟，请稍后核对。')
        return 0
    finally:
        client.close()


if __name__ == '__main__':
    sys.exit(main())
