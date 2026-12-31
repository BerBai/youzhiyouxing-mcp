#!/usr/bin/env python3
"""有知有行投资记账：渠道检测（只读探测，可选刷新本地缓存）。

打开账户的新增记录弹窗，探明资产更新表单形态：
total 单金额 / composition 多渠道（带顺序），并与本地账户
映射缓存 data/account_map.json 比对，标出缓存是否过期。

用法（用项目 .venv 的 python 跑）：
  abook_channels.py <账户id或账户名/渠道名> [--json]
  abook_channels.py --id 123456 [--refresh]
  abook_channels.py --name 示例账户 [--refresh]

默认只读：只探测、不写站点、不改缓存。--refresh 时把实时
结果写回本地缓存（保留 name/cell_id，缴存类 kind 不覆盖，
渠道别名同步重建），写后重读缓存核对。新建缓存条目需要
能确定账户名（--name 或位置参数给名称）；只给未知 id 时
--refresh 会报错而不是写一条无名条目。

渠道增删（2026-12-31 实证机制，脚本/CLI 层，不进 MCP）：
站点无删/加渠道按钮；编辑最新 TOTAL_ASSETS 快照时省略渠道行
保存即删渠道（金额须为 0），带上新渠道行保存预期可加渠道。
  abook_channels.py <账户> --delete-channel 渠道名 --dry-run
  abook_channels.py <账户> --delete-channel 渠道名 --confirm --confirm-again
  abook_channels.py <账户> --add-channel 新渠道 \
      --channel 旧渠道=金额 --channel 新渠道=金额 --dry-run
  abook_channels.py <账户> --add-channel 新渠道 --channel ... --confirm
--dry-run 只定位最新快照、过护栏并走 validate_form，不保存；
validate 通过不等于保存必成（站点 validate 基本不验真）。
真保存后 fresh 重探渠道、刷新本地缓存并写 edit_log/op_log。
"""
import argparse
import asyncio
import json
import re
import sys
import urllib.parse
from datetime import date as date_cls
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from account_map import load_map, probe_form, resolve, save_map

from yzyx.channels import (
    compare_cached,
    composition_fields,
    format_channels,
    parse_composition_fields,
    parse_modal_composition,
    plan_add_channel,
    plan_delete_channel,
    refreshed_entry,
    updated_aliases,
)
from yzyx.client import Client
from yzyx.op_log import log_op as unified_log_op


def resolve_target(m, target, aid_arg, name_arg):
    """解析目标账户，返回 (aid, cached_entry, given_name) 或 (None, None, name)。"""
    if aid_arg:
        return aid_arg, m.get('accounts', {}).get(aid_arg), name_arg
    if name_arg:
        aid, entry = resolve(m, name_arg)
        return aid, entry, name_arg
    if target and target.isdigit():
        return target, m.get('accounts', {}).get(target), None
    if target:
        aid, entry = resolve(m, target)
        return aid, entry, target
    return None, None, None


async def probe(aid):
    client = Client()
    try:
        form, _msgs = await probe_form(client, aid)
    finally:
        client.close()
    return form


EDIT_LOG_PATH = _ROOT / 'data' / 'edit_log.jsonl'


def _log_edit(entry):
    EDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {'ts': datetime.now().astimezone().isoformat(timespec='seconds'),
             **entry}
    with EDIT_LOG_PATH.open('a', encoding='utf-8') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')


async def _latest_snapshot_session(client, aid):
    """连上账户子 LiveView，定位最新 TOTAL_ASSETS 快照并打开其编辑弹窗。

    返回 (ws, ctopic, send, wait_reply, rid, before)；调用方负责关 ws。
    候选 rid 按行日期倒序逐个开弹窗核 record_type，避免把同日
    投入/取出记录误当快照。找不到时抛 ValueError 并已关连接。
    """
    from abook_edit_record import _collect, _modal_values, _rids_from
    from abook_record import _connect, _drain, _rows_from
    ws, ctopic, send, wait_reply, child = await _connect(client, aid)
    msgs = [child]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        rid_by_date = _rids_from(msgs)
        candidates = sorted(rid_by_date, key=lambda r: rid_by_date[r],
                            reverse=True)
        for rid in candidates[:30]:
            r = await send(ctopic, 'event', {
                'type': 'click', 'event': 'show_edit_record_modal',
                'value': {'rid': rid}})
            rep = await wait_reply(ctopic, r)
            extra = await _collect(ws, ctopic, 1.5)
            before = _modal_values([rep] + extra)
            if before.get('create_record[record_type]') == 'TOTAL_ASSETS':
                pairs = parse_modal_composition([rep] + extra)
                if pairs:
                    before.update(composition_fields(pairs))
                return ws, ctopic, send, wait_reply, rid, before
        raise ValueError('最近 30 条记录里没找到 TOTAL_ASSETS 快照')
    except Exception:
        await ws.close()
        raise


async def mutate_channel(aid, action, target, new_pairs, dry_run):
    """删/加渠道：定位最新快照 -> 护栏计划 -> validate ->（非 dry-run）保存。

    返回结果 dict；护栏不通过抛 ValueError（未做任何保存）。
    保存后 fresh 重探确认渠道名单真的变了，并刷新本地缓存。
    """
    client = Client()
    try:
        ws, ctopic, send, wait_reply, rid, before = \
            await _latest_snapshot_session(client, aid)
        try:
            pairs = parse_composition_fields(before)
            total = before.get('create_record[total_amount]')
            if action == 'delete':
                plan = plan_delete_channel(pairs, target)
            else:
                plan = plan_add_channel(pairs, total, target, new_pairs)
            flat = {
                'create_record[record_date]':
                    before.get('create_record[record_date]', ''),
                'create_record[record_type]': 'TOTAL_ASSETS',
                'create_record[comment]':
                    before.get('create_record[comment]', ''),
                **composition_fields(plan['after']),
            }
            r = await send(ctopic, 'event', {
                'type': 'form', 'event': 'validate_form',
                'value': urllib.parse.urlencode(flat), 'cid': 1})
            rep = await wait_reply(ctopic, r)
            rep_s = json.dumps(rep, ensure_ascii=False)
            errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<', rep_s)
            result = {
                'account': aid, 'action': f'{action}_channel',
                'channel': target, 'rid': rid,
                'record_date': flat['create_record[record_date]'],
                'before': [list(p) for p in plan['before']],
                'after': [list(p) for p in plan['after']],
                'total': plan['total'], 'dry_run': dry_run,
                'validate_errors': errs,
                'validate_echo_has_target': target in rep_s,
                'saved': False,
            }
            if errs:
                raise ValueError(f'validate 未通过: {errs}')
            if dry_run:
                return result
            r = await send(ctopic, 'event', {
                'type': 'form', 'event': 'add_record',
                'value': urllib.parse.urlencode({**flat, 'intent': 'save'}),
                'cid': 1})
            rep = await wait_reply(ctopic, r)
            ok = len(rep) > 4 and rep[4].get('status') == 'ok'
            result['saved'] = bool(ok)
            _log_edit({'action': f'{action}_channel', 'account': aid,
                       'rid': rid, 'before': before, 'after': flat,
                       'ok': bool(ok)})
            unified_log_op(
                f'channel_{action}', target={'id': aid},
                detail={'rid': rid, 'channel': target,
                        'after': result['after']},
                result={'status': 'ok' if ok else 'error',
                        'summary': '细账见 data/edit_log.jsonl'})
            if not ok:
                raise ValueError(f'保存未成功: {rep!r:.300}')
        finally:
            await ws.close()
        # 保存后 fresh 重探：渠道名单必须真的变了才算成
        live, _msgs = await probe_form(client, aid)
        result['live_after'] = live
        names = live.get('channels') or []
        if action == 'delete' and target in names:
            raise ValueError(f'已保存但重探渠道仍含 {target}: {names}')
        if action == 'add' and target not in names:
            raise ValueError(f'已保存但重探渠道仍无 {target}: {names}')
        m = load_map()
        cached = m.get('accounts', {}).get(aid)
        if cached:
            entry = refreshed_entry(cached, live, str(date_cls.today()))
            m['accounts'][aid] = entry
            m['aliases'] = updated_aliases(m.get('aliases'), aid,
                                           entry['channels'])
            save_map(m)
            result['cache_refreshed'] = True
        return result
    finally:
        client.close()


def main():
    ap = argparse.ArgumentParser(description='渠道检测：探测账户表单形态并与本地缓存比对')
    ap.add_argument('target', nargs='?', help='账户 id，或本地映射里的账户名/渠道名')
    ap.add_argument('--id', dest='aid', help='账户 id')
    ap.add_argument('--name', help='账户名/渠道名（按本地映射解析）')
    ap.add_argument('--refresh', action='store_true',
                    help='把实时探测结果写回本地缓存 data/account_map.json')
    ap.add_argument('--delete-channel', metavar='NAME',
                    help='删除渠道（编辑最新快照省略该行；金额须为 0）')
    ap.add_argument('--add-channel', metavar='NAME',
                    help='新增渠道（须同时用 --channel 给全保存后拆分）')
    ap.add_argument('--channel', action='append', default=[],
                    help='保存后拆分：渠道名=金额，可多次（加渠道用）')
    ap.add_argument('--dry-run', action='store_true',
                    help='增删渠道只定位+护栏+validate，不保存')
    ap.add_argument('--confirm', action='store_true',
                    help='一次人工确认（真保存必需）')
    ap.add_argument('--confirm-again', action='store_true',
                    help='第二次人工确认（删渠道真保存必需）')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    m = load_map()
    aid, cached, given_name = resolve_target(m, args.target, args.aid, args.name)
    if not aid:
        msg = ('ERROR 未能定位账户：请给账户 id，或本地映射里已有的账户名/渠道名'
               f'（收到 target={args.target!r} name={args.name!r}）')
        print(json.dumps({'error': 'not_found', 'message': msg}, ensure_ascii=False)
              if args.json else msg)
        return 1

    if args.delete_channel or args.add_channel:
        action = 'delete' if args.delete_channel else 'add'
        target = args.delete_channel or args.add_channel
        if args.delete_channel and args.add_channel:
            print('ERROR --delete-channel 与 --add-channel 不能同用')
            return 2
        if not args.dry_run:
            if action == 'delete' and not (args.confirm and args.confirm_again):
                print('拒绝：删渠道需要两次人工确认，'
                      '请带 --confirm --confirm-again（或先 --dry-run）')
                return 2
            if action == 'add' and not args.confirm:
                print('拒绝：加渠道需要一次人工确认，请带 --confirm（或先 --dry-run）')
                return 2
        new_pairs = []
        for kv in args.channel:
            name, _, amount = kv.partition('=')
            new_pairs.append((name, amount))
        try:
            result = asyncio.run(mutate_channel(
                aid, action, target, new_pairs, args.dry_run))
        except ValueError as e:
            msg = f'ERROR {e}'
            print(json.dumps({'error': 'channel_mutate_failed',
                              'message': msg}, ensure_ascii=False)
                  if args.json else msg)
            return 1
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            verb = '删除' if action == 'delete' else '新增'
            mode = 'dry-run（未保存）' if args.dry_run else '已保存并重探确认'
            print(f"{verb}渠道 {target}：{mode}")
            print(f"  账户 {aid} 最新快照 rid={result['rid']} "
                  f"日期 {result['record_date']} 合计 {result['total']}")
            print(f"  保存前: {result['before']}")
            print(f"  保存后: {result['after']}")
            if args.dry_run:
                print('  validate 已走（通过不等于保存必成，站点 validate 基本不验真）')
        return 0

    live = asyncio.run(probe(aid))
    cmp = compare_cached(cached, live)
    result = {
        'account': aid,
        'name': (cached or {}).get('name') or given_name,
        'kind': live['kind'],
        'channels': live['channels'],
        'currency': live['currency'],
        'cached': ({k: cached.get(k) for k in
                    ('kind', 'channels', 'currency', 'verified_at')}
                   if cached else None),
        'stale': cmp['stale'],
        'diff': cmp['diff'],
        'refreshed': False,
    }

    if args.refresh:
        if not cached and not given_name:
            msg = ('ERROR 缓存里没有这个账户且未给名称，无法新建条目；'
                   '请用 --name <账户名> 再加 --refresh')
            print(json.dumps({'error': 'bad_args', 'message': msg, **result},
                             ensure_ascii=False) if args.json else msg)
            return 1
        entry = refreshed_entry(cached, live, str(date_cls.today()), name=given_name)
        m.setdefault('accounts', {})[aid] = entry
        m['aliases'] = updated_aliases(m.get('aliases'), aid, entry['channels'])
        save_map(m)
        # 写后重读核对
        reread = load_map().get('accounts', {}).get(aid, {})
        if (reread.get('kind') != entry['kind']
                or list(reread.get('channels') or []) != entry['channels']):
            msg = f'ERROR 缓存写后读回不一致：写入 {entry}，读回 {reread}'
            print(json.dumps({'error': 'verify_failed', 'message': msg, **result},
                             ensure_ascii=False) if args.json else msg)
            return 2
        result['refreshed'] = True
        result['name'] = entry['name']
        result['cached_after_refresh'] = {
            k: entry.get(k) for k in ('kind', 'channels', 'currency', 'verified_at')}

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(format_channels(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
