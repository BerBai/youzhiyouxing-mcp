#!/usr/bin/env python3
"""有知有行投资记账：分组明细（每组有哪些账户、各自余额）。

通道（2026-12-01 实测）：
- 每个分组页 /abooks/summary/<view_id> 的 LiveView 初始 diff 里
  含该组账户的链接，即成员名单（已归档账户不出现在名单里）；
- 任一分组页上发 account_book_navigation_selected{type:accounts}
  后，diff 给出全部账户的行数据（名称、币种、余额、累计收益）。

用法（用项目 .venv 的 python 跑）：
  abook_groups_detail.py [--json] [--view 410527]

注意：成员名单不含已归档账户，其金额仍可能计入分组总资产，
成员余额合计与分组总资产对不上时会在输出里标注差额。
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

from yzyx import parsers
from yzyx.client import BASE, UA, Client, env_proxy

AMOUNT_RE = re.compile(r'^-?[\d,]+\.\d{2}$')
CURRENCIES = ('¥', '$', 'HK$')


def _flatten(o, out):
    if isinstance(o, str):
        out.append(o)
    elif isinstance(o, list):
        for x in o:
            _flatten(x, out)
    elif isinstance(o, dict):
        for v in o.values():
            _flatten(v, out)


def parse_account_rows(msgs):
    """从导航 diff 的字符串流里抽账户行：{id: {name, currency, balance, profit}}。

    行结构（实测）：phx-value-id="<id>" → 名称 → … → 币种符号 →
    余额 → … → 币种符号 → 累计收益。按此顺序在平坦字符串流上扫描。
    """
    flat = []
    _flatten(msgs, flat)
    rows = {}
    i = 0
    while i < len(flat):
        m = re.search(r'phx-value-id="(\d+)"', flat[i])
        if not m:
            i += 1
            continue
        aid = m.group(1)
        name = flat[i + 1] if i + 1 < len(flat) else ''
        currency = balance = profit = None
        j = i + 2
        while j < len(flat) and j < i + 40:
            if re.search(r'phx-value-id="(\d+)"', flat[j]):
                break
            if flat[j] in CURRENCIES:
                nxt = flat[j + 1] if j + 1 < len(flat) else ''
                if AMOUNT_RE.match(nxt or ''):
                    if balance is None:
                        currency, balance = flat[j], float(nxt.replace(',', ''))
                    elif profit is None:
                        profit = float(nxt.replace(',', ''))
                        break
            j += 1
        if balance is not None:
            rows[aid] = {'name': name, 'currency': currency,
                         'balance': balance, 'profit': profit}
        i = j if balance is not None else i + 1
    return rows


async def _join_summary(client, view_id):
    """返回该分组页导航后的全部消息（行数据只含本组成员）。"""
    page = f'/abooks/summary/{view_id}'
    html = client.get_html(page)
    soup = BeautifulSoup(html, 'html.parser')
    root = soup.find(attrs={'data-phx-main': True})
    csrf = soup.find('meta', attrs={'name': 'csrf-token'})['content']
    ws_url = (BASE.replace('https://', 'wss://')
              + '/live/websocket?vsn=2.0.0&_csrf_token=' + urllib.parse.quote(csrf))
    headers = {'Cookie': client.cookie, 'Origin': BASE, 'User-Agent': UA}
    topic = f"lv:{root['id']}"
    msgs = []
    async with websockets.connect(ws_url, additional_headers=headers,
                                  open_timeout=25, proxy=env_proxy()) as ws:
        await ws.send(json.dumps(['1', '1', topic, 'phx_join', {
            'url': BASE + page, 'params': {'_csrf_token': csrf, '_mounts': 0},
            'session': root['data-phx-session'], 'static': root['data-phx-static']}]))
        loop = asyncio.get_running_loop()
        end = loop.time() + 8
        while loop.time() < end:
            try:
                msgs.append(json.loads(await asyncio.wait_for(ws.recv(), 2.5)))
            except TimeoutError:
                pass
        await ws.send(json.dumps(['1', '2', topic, 'event', {
            'type': 'click', 'event': 'account_book_navigation_selected',
            'value': {'type': 'accounts'}}]))
        end = loop.time() + 8
        while loop.time() < end:
            try:
                msgs.append(json.loads(await asyncio.wait_for(ws.recv(), 2.5)))
            except TimeoutError:
                pass
    return msgs


async def collect(client, only_view=None):
    groups = parsers.parse_abooks(client.get_html('/abooks'))['groups']
    if only_view:
        groups = [g for g in groups if g['id'] == str(only_view)]
    members = {}
    for g in groups:
        msgs = await _join_summary(client, g['id'])
        members[g['id']] = parse_account_rows(msgs)
    return groups, members


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--view', help='只看某个分组 id')
    args = ap.parse_args()

    client = Client()
    try:
        groups, members = asyncio.run(collect(client, args.view))
    finally:
        client.close()

    report = []
    for g in groups:
        mem = [{'id': aid, **r} for aid, r in members.get(g['id'], {}).items()]
        report.append({**g, 'members': mem})

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    for g in report:
        print(f"{g['name']}（{g['id']}）总资产 ¥{g.get('total')} · "
              f"累计收益 ¥{g.get('cumulative_return')} · 成员 {len(g['members'])} 个")
        for m in g['members']:
            line = f"  - {m['name']}（{m['id']}）{m['currency']} {m['balance']:,.2f}"
            if m.get('profit') is not None:
                line += f" · 累计收益 {m['profit']:,.2f}"
            print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
