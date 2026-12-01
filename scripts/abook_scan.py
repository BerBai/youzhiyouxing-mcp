#!/usr/bin/env python3
"""有知有行投资记账：多账户并发扫描。

用法（用项目 .venv 的 python 跑）：
  abook_scan.py --ids 123456,234567 [--grep 示例] [--concurrency 2]
  abook_scan.py --all [--grep 渠道甲]        # --all 时先经 /abooks 导航拿全部账户 id

每账户输出一行：id | 最新记录行 | 关键词命中。并发连接、内容感知等待，
用于定位账户/渠道对应关系，不做任何写入。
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
from abook_record import _connect, _drain, _rows_from
from bs4 import BeautifulSoup

from yzyx.client import BASE, UA, Client, env_proxy


async def list_account_ids(client):
    page = '/abooks'
    html = client.get_html(page)
    soup = BeautifulSoup(html, 'html.parser')
    root = soup.find(attrs={'data-phx-main': True})
    csrf_meta = soup.find('meta', attrs={'name': 'csrf-token'})
    csrf = csrf_meta['content'] if csrf_meta else ''
    ws_url = (BASE.replace('https://', 'wss://') + '/live/websocket?vsn=2.0.0&_csrf_token='
              + urllib.parse.quote(csrf))
    headers = {'Cookie': client.cookie, 'Origin': BASE, 'User-Agent': UA}
    topic = f"lv:{root['id']}"
    async with websockets.connect(ws_url, additional_headers=headers, open_timeout=25, proxy=env_proxy()) as ws:
        await ws.send(json.dumps(['1', '1', topic, 'phx_join', {
            'url': BASE + page, 'params': {'_csrf_token': csrf, '_mounts': 0},
            'session': root['data-phx-session'], 'static': root['data-phx-static']}]))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if msg[3] == 'phx_reply':
                break
        await ws.send(json.dumps(['1', '2', topic, 'event', {
            'type': 'click', 'event': 'account_book_navigation_selected',
            'value': {'type': 'accounts'}}]))
        msgs = []
        try:
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 8))
                msgs.append(msg)
                if msg[3] == 'phx_reply' and msg[1] == '2':
                    break
        except TimeoutError:
            pass
    s = json.dumps(msgs, ensure_ascii=False)
    return sorted(set(re.findall(r'/abooks/accounts/(\d+)', s)))


async def scan_one(aid, greps, sem):
    async with sem:
        client = Client()
        try:
            ws, ctopic, _send, _wait_reply, child_reply = await _connect(client, aid)
            msgs = [child_reply]
            try:
                await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
            finally:
                await ws.close()
            rows = _rows_from(msgs)
            latest = max(rows, key=lambda t: t[0]) if rows else None
            s = json.dumps(msgs, ensure_ascii=False)
            hits = [g for g in greps if g in s]
            return aid, latest, hits
        except Exception as e:  # noqa: BLE001 — 单账户失败不应拖垮整批扫描，降级为 ERROR 行
            return aid, f'ERROR {type(e).__name__}: {str(e)[:60]}', []
        finally:
            client.close()


async def main_async(args):
    greps = args.grep or []
    if args.all:
        client = Client()
        ids = await list_account_ids(client)
        client.close()
    else:
        ids = [x.strip() for x in args.ids.split(',') if x.strip()]
    sem = asyncio.Semaphore(args.concurrency)
    results = await asyncio.gather(*(scan_one(aid, greps, sem) for aid in ids))
    for aid, latest, hits in results:
        print(aid, '| latest:', latest, '| grep hits:', hits)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ids', default=None)
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--grep', action='append', default=[])
    ap.add_argument('--concurrency', type=int, default=2)
    args = ap.parse_args()
    if not args.all and not args.ids:
        print('ERROR: 需要 --ids 或 --all')
        return 2
    asyncio.run(main_async(args))
    return 0


if __name__ == '__main__':
    sys.exit(main())
