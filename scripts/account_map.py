#!/usr/bin/env python3
"""账户对应关系缓存：名字/渠道名 → 投资记账账户 id 及表单形态。

缓存文件 data/account_map.json 只是索引、不是准绳：
- 命中后仍要在会话里核对指纹（账户名、币种、渠道名都对得上）才允许写入；
- 指纹不符或未命中 → 并发重扫全账户、探明表单形态、回写缓存后再继续。
"""
import asyncio
import json
import re
import sys
from datetime import date as date_cls
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

MAP_PATH = Path(__file__).resolve().parent.parent / 'data' / 'account_map.json'


def load_map():
    if MAP_PATH.exists():
        return json.loads(MAP_PATH.read_text(encoding='utf-8'))
    return {'version': 1, 'accounts': {}, 'aliases': {}}


def save_map(m):
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    MAP_PATH.write_text(json.dumps(m, ensure_ascii=False, indent=1, sort_keys=True), encoding='utf-8')


def resolve(m, name):
    """按账户名或渠道别名解析，返回 (account_id, entry) 或 (None, None)。"""
    for aid, entry in m.get('accounts', {}).items():
        if entry.get('name') == name:
            return aid, entry
    aid = m.get('aliases', {}).get(name)
    if aid and aid in m.get('accounts', {}):
        return aid, m['accounts'][aid]
    return None, None


def fingerprint_ok(payload_text, rows, entry):
    """指纹校验：账户名出现在页面数据里、币种符号出现在记录行里、渠道名齐全。"""
    if entry.get('name') and entry['name'] not in payload_text:
        return False
    cur = entry.get('currency')
    if cur and not any(cur in txt for txt in rows):
        return False
    for ch in entry.get('channels', []):
        if ch not in payload_text:
            return False
    return True


async def probe_form(client, aid):
    """打开新增记录弹窗，探明 TOTAL_ASSETS 的表单形态：total 单金额 / composition 多渠道（带顺序）。"""
    from abook_record import _connect, _drain, _rows_from
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        r = await send(ctopic, 'event', {'type': 'click', 'event': 'show_create_record_modal', 'value': {}})
        reply = await wait_reply(ctopic, r)
        msgs.append(reply)
    finally:
        await ws.close()
    s = json.dumps(msgs, ensure_ascii=False)
    rows = _rows_from(msgs)
    currency = None
    for txt in rows:
        for tok in txt:
            if tok in ('¥', '$', 'HK$'):
                currency = tok
                break
        if currency:
            break
    if 'create_record[total_amount]' in s:
        return {'kind': 'total', 'channels': [], 'currency': currency}, msgs
    pairs = re.findall(r'\["([^"\[\]]{1,20})", "(\d+)", " value=', s)
    channels = [name for name, _ in sorted(pairs, key=lambda p: int(p[1]))]
    return {'kind': 'composition', 'channels': channels, 'currency': currency}, msgs


async def rescan_for_name(name):
    """缓存未命中/失效时：并发扫描全账户，按关键词找到账户并探明形态。返回 (aid, entry) 或 (None, None)。"""
    from abook_scan import list_account_ids, scan_one

    from yzyx.client import Client
    client = Client()
    try:
        ids = await list_account_ids(client)
    finally:
        client.close()
    sem = asyncio.Semaphore(2)
    results = await asyncio.gather(*(scan_one(aid, [name], sem) for aid in ids))
    candidates = [aid for aid, _latest, hits in results if hits]
    if not candidates:
        return None, None
    aid = candidates[0]
    client = Client()
    try:
        form, _msgs = await probe_form(client, aid)
    finally:
        client.close()
    entry = {
        'name': name,
        'kind': form['kind'],
        'channels': form['channels'],
        'currency': form['currency'] or '¥',
        'cell_id': None,
        'verified_at': str(date_cls.today()),
    }
    return aid, entry


def upsert(m, aid, entry):
    m.setdefault('accounts', {})[aid] = entry
    for ch in entry.get('channels', []):
        m.setdefault('aliases', {})[ch] = aid
    save_map(m)
