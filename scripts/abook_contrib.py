#!/usr/bin/env python3
"""有知有行投资记账：给「无渠道字段」的账户记一笔月度缴存（TRANSFER_IN）。

适用：表单只有 record_date / record_type / transfer_amount / comment 的账户
（如公积金、医保个账这类按月缴存的账户）。

用法（用项目 .venv 的 python 跑）：
  abook_contrib.py --account 123456 --date 2026-12-25 --amount 500
  abook_contrib.py --from-config --date 2026-12-25

--from-config 模式：从 data/local_config.json（本地文件，不入库）的
contrib 数组批量记账，每项 {"account": "...", "amount": "...",
"comment": "..."}（comment 可省略）。配合系统定时任务即可实现每月
自动记账；记什么、记多少完全由使用者自己的本地配置决定。

按月去重：同月已有「投入」记录时——金额相同输出 SKIPPED、金额不同输出
CONFLICT 并拒绝写入（防止费率变化时记错）。写后同连接读回验证。
只新增，不提供删除/修改入口。
"""
import argparse
import asyncio
import json
import sys
import urllib.parse
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_record import QUIET, _connect, _drain, _rows_from

from yzyx.client import Client
from yzyx.op_log import log_op


def _norm_amount(s):
    try:
        return float(str(s).replace(',', ''))
    except (TypeError, ValueError):
        return None


def _month_contrib(rows, ym, amount):
    """返回 ('same', amt) / ('diff', amt) / (None, None)：当月已有的投入记录情况。"""
    target = _norm_amount(amount)
    for txt in rows:
        if txt and txt[0].startswith(ym) and '投入' in txt:
            amt = next((x for x in txt if _norm_amount(x) is not None), None)
            return ('same' if _norm_amount(amt) == target else 'diff'), amt
    return None, None


async def contrib_flow(client, aid, date, amount, comment):
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        kind, existing = _month_contrib(_rows_from(msgs), date[:7], amount)
        if kind == 'same':
            return f'SKIPPED already recorded this month amount={existing}'
        if kind == 'diff':
            return f'CONFLICT month already has TRANSFER_IN amount={existing}, refusing to write'
        r = await send(ctopic, 'event', {'type': 'click', 'event': 'show_create_record_modal', 'value': {}})
        await wait_reply(ctopic, r)
        rec = {
            'create_record[record_date]': date,
            'create_record[record_type]': 'TRANSFER_IN',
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
            return 'ERROR add_record reply not ok'
        await _drain(ws, ctopic, msgs,
                     lambda m: any(t and t[0] == date for t in _rows_from(m)),
                     quiet=QUIET, cap=5.0)
        hits = [t for t in _rows_from(msgs) if t and t[0] == date and '投入' in t]
        return f'ADDED verified amount={amount}' if hits else 'ERROR added but not found on re-read'
    finally:
        await ws.close()


def _load_contrib_config():
    path = _ROOT / 'data' / 'local_config.json'
    if not path.exists():
        return None
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return None
    entries = cfg.get('contrib')
    return entries if isinstance(entries, list) and entries else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--account')
    ap.add_argument('--date', required=True)
    ap.add_argument('--amount')
    ap.add_argument('--comment', default='')
    ap.add_argument('--from-config', action='store_true',
                    help='按 data/local_config.json 的 contrib 数组批量记账')
    args = ap.parse_args()

    if args.from_config:
        entries = _load_contrib_config()
        if not entries:
            print('ERROR no contrib entries in data/local_config.json')
            return 1
        jobs = [(str(e['account']), str(e['amount']), e.get('comment', '')) for e in entries]
    elif args.account and args.amount:
        jobs = [(args.account, args.amount, args.comment)]
    else:
        print('ERROR either --from-config or both --account and --amount are required')
        return 1

    client = Client()
    worst = 0
    try:
        for account, amount, comment in jobs:
            try:
                result = asyncio.run(contrib_flow(client, account, args.date, amount, comment))
            except Exception as e:  # noqa: BLE001 — 批量模式下单个账户失败不拖垮其余
                result = f'ERROR {type(e).__name__}: {str(e)[:120]}'
            print(f'{account}: {result}')
            _st = ('ok' if result.startswith('ADDED')
                   else 'skipped' if result.startswith('SKIPPED')
                   else 'error')
            log_op('contrib', target={'id': account},
                   detail={'date': args.date, 'amount': amount,
                           'record_type': 'TRANSFER_IN', 'comment': comment},
                   result={'status': _st, 'summary': result})
            if not result.startswith(('ADDED', 'SKIPPED')):
                worst = 1
    finally:
        client.close()
    return worst


if __name__ == '__main__':
    sys.exit(main())
