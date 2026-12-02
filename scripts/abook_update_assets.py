#!/usr/bin/env python3
"""有知有行投资记账：给账户新增一条「当天资产金额」(TOTAL_ASSETS) 更新记录。

用法（用项目 .venv 的 python 跑）：
  按名（走账户映射缓存，推荐）：abook_update_assets.py --name 示例银行 --total 100.00
                                 abook_update_assets.py --name 示例组合账户 --channel 渠道甲=60.00 --channel 渠道乙=40.00
  按 id：                         abook_update_assets.py --account 123456 --total 100.00
  只解析不写入：加 --dry-run

缓存（data/account_map.json）只是索引：命中后仍核对指纹（账户名/币种/渠道）
才写入；指纹不符或未命中则并发重扫全账户、刷新缓存后再继续。
写后会读回当天记录行打印出来核对。只新增，不提供删除/修改入口。
"""
import argparse
import asyncio
import json
import sys
import urllib.parse
from datetime import date as date_cls
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))
import account_map
from abook_record import QUIET, _connect, _drain, _rows_from

from yzyx.client import Client
from yzyx.op_log import log_op


async def session_update(client, aid, date, fields, entry=None):
    """单会话：读回记录 → （有缓存条目时）指纹校验 → 弹窗 → 校验 → 提交 → 同连接验证。
    返回 (status, today_rows)，status ∈ OK / STALE / ERROR。"""
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        if entry is not None:
            payload = json.dumps(msgs, ensure_ascii=False)
            if not account_map.fingerprint_ok(payload, _rows_from(msgs), entry):
                return 'STALE', []
        r = await send(ctopic, 'event', {'type': 'click', 'event': 'show_create_record_modal', 'value': {}})
        await wait_reply(ctopic, r)
        rec = {
            'create_record[record_date]': date,
            'create_record[record_type]': 'TOTAL_ASSETS',
            'create_record[comment]': '',
            **fields,
        }
        r = await send(ctopic, 'event', {'type': 'form', 'event': 'validate_form',
                                         'value': urllib.parse.urlencode(rec), 'cid': 1})
        await wait_reply(ctopic, r)
        r = await send(ctopic, 'event', {'type': 'form', 'event': 'add_record',
                                         'value': urllib.parse.urlencode({**rec, 'intent': 'save'}), 'cid': 1})
        reply = await wait_reply(ctopic, r)
        if reply[4].get('status') != 'ok':
            return 'ERROR', []
        await _drain(ws, ctopic, msgs, lambda m: any(t and t[0] == date for t in _rows_from(m)),
                     quiet=QUIET, cap=5.0)
        today = [t for t in _rows_from(msgs) if t and t[0] == date]
        return 'OK', today
    finally:
        await ws.close()


def build_fields(entry, total, channel_pairs):
    """按账户形态组装表单字段；缺数据时抛 ValueError 说明缺什么。"""
    if entry is not None and entry.get('kind') == 'composition':
        amounts = {}
        for ch in channel_pairs:
            name, _, amount = ch.partition('=')
            amounts[name] = amount
        fields = {}
        for i, ch_name in enumerate(entry['channels']):
            if ch_name not in amounts:
                raise ValueError(f'缺少渠道 {ch_name} 的金额')
            fields[f'create_record[composition][{i}][assets_name]'] = ch_name
            fields[f'create_record[composition][{i}][assets_amount]'] = amounts[ch_name]
        return fields
    if total is not None:
        return {'create_record[total_amount]': total}
    if channel_pairs:  # 无缓存条目时按传入顺序组装 composition
        fields = {}
        for i, ch in enumerate(channel_pairs):
            name, _, amount = ch.partition('=')
            fields[f'create_record[composition][{i}][assets_name]'] = name
            fields[f'create_record[composition][{i}][assets_amount]'] = amount
        return fields
    raise ValueError('需要 --total 或至少一个 --channel')


async def run_async(args):
    m = account_map.load_map()
    aid, entry = None, None
    info = (lambda *a: print(*a, file=sys.stderr)) if args.json else print
    if args.name:
        aid, entry = account_map.resolve(m, args.name)
        if aid:
            info(f'cache hit: {args.name} -> account {aid} ({entry.get("name")}, {entry.get("kind")})')
    if args.account:
        aid = args.account
        entry = m.get('accounts', {}).get(aid)
    if not aid and not args.name:
        print('ERROR: 需要 --name 或 --account')
        return 2

    fields = build_fields(entry, args.total, args.channel)

    def _log(status, summary, account_id=None):
        log_op('update_assets',
               target={'id': account_id or aid,
                       'name': (entry or {}).get('name') or args.name},
               detail={'date': args.date, 'total': args.total,
                       'channels': args.channel},
               result={'status': status, 'summary': summary})

    if args.dry_run:
        print('dry-run: account =', aid, '| fields =', fields)
        return 0

    client = Client()
    try:
        if aid:
            status, today = await session_update(client, aid, args.date, fields, entry)
            if status == 'STALE':
                info('cache stale: 指纹不符，作废缓存并重扫')
                aid, entry = None, None
            elif status == 'OK':
                _log('ok', f'当日读回 rows={today}')
                if args.json:
                    print(json.dumps({'ok': True, 'account': aid,
                                      'date': args.date, 'rows': today},
                                     ensure_ascii=False))
                else:
                    print('submit ok: True')
                    print('rows on', args.date, ':', today)
                return 0
            else:
                _log('error', 'add_record reply not ok')
                print('ERROR: add_record reply not ok')
                return 1
        if not aid:
            if not args.name:
                print('ERROR: 无法定位账户')
                return 1
            aid, entry = await account_map.rescan_for_name(args.name)
            if not aid:
                print(f'ERROR: 全账户扫描未找到「{args.name}」')
                return 1
            account_map.upsert(m, aid, entry)
            info(f'rescan: {args.name} -> account {aid} ({entry.get("kind")})，缓存已更新')
            fields = build_fields(entry, args.total, args.channel)
            status, today = await session_update(client, aid, args.date, fields, entry=None)
            if status != 'OK':
                _log('error', f'重扫后写入失败 status={status}', account_id=aid)
                print('ERROR: 重扫后写入失败', status)
                return 1
            _log('ok', f'重扫后写入，当日读回 rows={today}', account_id=aid)
            if args.json:
                print(json.dumps({'ok': True, 'account': aid,
                                  'date': args.date, 'rows': today},
                                 ensure_ascii=False))
            else:
                print('submit ok: True')
                print('rows on', args.date, ':', today)
            return 0
    finally:
        client.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--account', default=None)
    ap.add_argument('--name', default=None)
    ap.add_argument('--date', default=str(date_cls.today()))
    ap.add_argument('--total', default=None)
    ap.add_argument('--channel', action='append', default=[], help='渠道名=金额，可多次')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--json', action='store_true',
                    help='JSON 输出（MCP 桥用；过程信息转走 stderr）')
    args = ap.parse_args()
    return asyncio.run(run_async(args))


if __name__ == '__main__':
    sys.exit(main())
