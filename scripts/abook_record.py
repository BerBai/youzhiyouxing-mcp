#!/usr/bin/env python3
"""有知有行投资记账：给指定账户新增「投入」记录 / 检查某日某备注记录是否存在。

用法（用项目 .venv 的 python 跑）：
  abook_record.py check --date 2026-12-01 --comment "示例定投备注"
  abook_record.py add   --date 2026-12-01 --amount 10 --comment "示例定投备注" [--channel 示例渠道]

只做新增（add）与读取（check）；不提供任何删除/修改入口（与项目硬禁一致）。
默认账户从 data/local_config.json 的 default_account 读，可用 --account 覆盖。

性能设计（2026-11-30 优化）：
- 内容感知等待：服务器异步推送数据，收到记录行且静默 0.8 秒即停，不再傻等固定超时。
- 单会话完成：一次连接内做完去重检查 → 写入 → 读回验证，不再反复重连。
- 翻页按需：more_records 只点到目标出现或不再新增为止。
"""
import argparse
import asyncio
import json
import random
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import websockets
from bs4 import BeautifulSoup

from yzyx.client import BASE, UA, Client, env_proxy

PAGE_TMPL = '/abooks/accounts/{aid}'
CHILD_TMPL = 'lv:account-book-account-detail-{aid}'
QUIET = 0.45         # 数据到齐后的静默判定（秒）
CAP = 9.0            # 单次等待硬上限（秒）


async def _connect(client, aid):
    page = PAGE_TMPL.format(aid=aid)
    html = client.get_html(page)
    soup = BeautifulSoup(html, 'html.parser')
    root = soup.find(attrs={'data-phx-main': True})
    csrf_meta = soup.find('meta', attrs={'name': 'csrf-token'})
    csrf = csrf_meta['content'] if csrf_meta else ''
    ws_url = (BASE.replace('https://', 'wss://') + '/live/websocket?vsn=2.0.0&_csrf_token='
              + urllib.parse.quote(csrf))
    headers = {'Cookie': client.cookie, 'Origin': BASE, 'User-Agent': UA}
    ws = await websockets.connect(ws_url, additional_headers=headers, open_timeout=25, proxy=env_proxy())
    ptopic = f"lv:{root['id']}"
    ctopic = CHILD_TMPL.format(aid=aid)
    state = {'ref': 0}

    async def send(topic, event, payload, join=False):
        state['ref'] += 1
        ref = str(state['ref'])
        if join:
            await ws.send(json.dumps([ref, ref, topic, 'phx_join', payload]))
        else:
            await ws.send(json.dumps(['2', ref, topic, 'event', payload]))
        return ref

    async def wait_reply(topic, ref):
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 25))
            if msg[2] == topic and msg[3] == 'phx_reply' and msg[1] == ref:
                return msg

    r = await send(ptopic, 'phx_join', {
        'url': BASE + page, 'params': {'_csrf_token': csrf, '_mounts': 0},
        'session': root['data-phx-session'], 'static': root['data-phx-static']}, join=True)
    parent_reply = await wait_reply(ptopic, r)
    s = json.dumps(parent_reply, ensure_ascii=False)
    m = re.search(rf'account-book-account-detail-{aid}\\" data-phx-session=\\"([^\\"]+)\\"', s)
    if not m:
        raise RuntimeError('child session not found in parent reply')
    r = await send(ctopic, 'phx_join', {
        'url': BASE + page, 'params': {'_csrf_token': csrf, '_mounts': 0},
        'session': m.group(1), 'static': None}, join=True)
    child_reply = await wait_reply(ctopic, r)
    return ws, ctopic, send, wait_reply, child_reply


def _raw_rows(msgs):
    """从 LV 消息里提取记录行，按到达顺序返回去重后的元组列表（页面顺序：新→旧）。"""
    rows = []

    def walk(obj):
        if isinstance(obj, list):
            strs = [x for x in obj if isinstance(x, str)]
            if any(re.fullmatch(r'20\d{2}-\d{2}-\d{2}', x) for x in strs):
                rows.append(obj)
            for x in obj:
                walk(x)
        elif isinstance(obj, dict):
            for v in obj.values():
                walk(v)

    walk(msgs)
    seen, out = set(), []
    for r in rows:
        flat = []

        def collect(o, _flat=flat):
            if isinstance(o, str):
                _flat.append(o)
            elif isinstance(o, list):
                for x in o:
                    collect(x)
            elif isinstance(o, dict):
                for v in o.values():
                    collect(v)

        collect(r)
        txt = tuple(t for t in flat if t.strip() and len(t) < 60 and not t.startswith('<')
                    and 'class' not in t and 'type=' not in t)
        if txt and txt not in seen:
            seen.add(txt)
            out.append(txt)
    return out


def _rows_from(msgs):
    """从 LV 消息里提取记录行，返回 (日期, 类型, 渠道, 备注, 金额) 元组集合。"""
    return set(_raw_rows(msgs))


async def _drain(ws, ctopic, msgs, ready, quiet=QUIET, cap=CAP):
    """内容感知等待：持续收消息，直到 ready(msgs) 成立且静默 quiet 秒，或到 cap 上限。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + cap
    while loop.time() < deadline:
        timeout = min(quiet, deadline - loop.time())
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        except TimeoutError:
            if ready(msgs):
                return
            continue
        if msg[2] == ctopic:
            msgs.append(msg)


def _has(rows, date, comment):
    for txt in rows:
        if date in txt and comment in txt and '投入' in txt:
            return next((x for x in txt if re.fullmatch(r'[\d,]+\.\d{2}', x)), None)
    return None


async def fetch_recent_rows(client, aid, pages=6, want=None):
    """读最近记录；want=(date, comment) 给定时，找到即停。"""
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        def ready(m):
            rows = _rows_from(m)
            if not rows:
                return False
            return want is None or _has(rows, want[0], want[1]) is not None
        await _drain(ws, ctopic, msgs, ready)
        for _ in range(pages):
            if want is not None and _has(_rows_from(msgs), want[0], want[1]) is not None:
                break
            before = len(_rows_from(msgs))
            await asyncio.sleep(random.uniform(0.2, 0.6))
            r = await send(ctopic, 'event', {'type': 'click', 'event': 'more_records', 'value': {}})
            try:
                reply = await wait_reply(ctopic, r)
                msgs.append(reply)
            except TimeoutError:
                break
            await _drain(ws, ctopic, msgs, lambda m, b=before: len(_rows_from(m)) > b, quiet=0.4, cap=4.0)
            if len(_rows_from(msgs)) <= before:
                break
    finally:
        await ws.close()
    return _rows_from(msgs)


async def add_record_flow(client, aid, date, amount, comment, channel):
    """单会话：去重检查 → 弹窗 → 校验 → 提交 → 同连接读回验证。"""
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        if _has(_rows_from(msgs), date, comment) is not None:
            return 'SKIPPED'
        r = await send(ctopic, 'event', {'type': 'click', 'event': 'show_create_record_modal', 'value': {}})
        await wait_reply(ctopic, r)
        rec = {
            'create_record[record_date]': date,
            'create_record[record_type]': 'TRANSFER_IN',
            'create_record[transfer_channel]': channel,
            'create_record[transfer_amount]': str(amount),
            'create_record[comment]': comment,
        }
        r = await send(ctopic, 'event', {'type': 'form', 'event': 'validate_form',
                                         'value': urllib.parse.urlencode(rec), 'cid': 1})
        await wait_reply(ctopic, r)
        r = await send(ctopic, 'event', {'type': 'form', 'event': 'add_record',
                                         'value': urllib.parse.urlencode({**rec, 'intent': 'save'}), 'cid': 1})
        reply = await wait_reply(ctopic, r)
        if reply[4].get('status') != 'ok':
            return 'ERROR'
        # 提交后列表推送在同一连接上到达，短等收集后验证
        await _drain(ws, ctopic, msgs,
                     lambda m: _has(_rows_from(m), date, comment) is not None,
                     quiet=QUIET, cap=5.0)
        amt = _has(_rows_from(msgs), date, comment)
        return f'VERIFIED {amt}' if amt else 'UNVERIFIED'
    finally:
        await ws.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['check', 'add'])
    ap.add_argument('--date', required=True)
    ap.add_argument('--comment', required=True)
    ap.add_argument('--amount', default=None)
    ap.add_argument('--channel', default=None)
    ap.add_argument('--account', default=None)
    args = ap.parse_args()

    cfg_path = Path(__file__).resolve().parent.parent / 'data' / 'local_config.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.exists() else {}
    if args.account is None:
        args.account = cfg.get('default_account')
        if not args.account:
            print('ERROR: 未指定 --account 且 data/local_config.json 无 default_account')
            return 2
    if args.channel is None:
        args.channel = cfg.get('default_channel')
        if not args.channel:
            print('ERROR: 未指定 --channel 且 data/local_config.json 无 default_channel')
            return 2

    client = Client()
    try:
        if args.cmd == 'check':
            rows = asyncio.run(fetch_recent_rows(client, args.account, want=(args.date, args.comment)))
            amt = _has(rows, args.date, args.comment)
            print('EXISTS amount=' + amt if amt else 'ABSENT')
        else:
            if args.amount is None:
                print('ERROR: --amount required for add')
                return 2
            result = asyncio.run(add_record_flow(client, args.account, args.date,
                                                 args.amount, args.comment, args.channel))
            if result == 'SKIPPED':
                print('SKIPPED already exists')
            elif result.startswith('VERIFIED'):
                print('ADDED verified amount=' + result.split()[1])
            elif result == 'UNVERIFIED':
                # 兜底：新开一次读确认
                rows = asyncio.run(fetch_recent_rows(client, args.account, want=(args.date, args.comment)))
                amt = _has(rows, args.date, args.comment)
                print('ADDED verified amount=' + amt if amt else 'ERROR: added but not found on re-read')
                return 0 if amt else 1
            else:
                print('ERROR: add_record reply not ok')
                return 1
    finally:
        client.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
