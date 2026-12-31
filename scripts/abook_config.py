#!/usr/bin/env python3
"""有知有行投资记账：账户设置查看与修改（2026-12-01 实测打通）。

通道：账户页子 LiveView 的 show_account_settings 打开设置弹窗，
表单 phx-submit="update_account"（cid=1），字段共 8 个：
name / memo / four_money / currency / expected_investment_term /
expected_annualized_returns / view_ids[] / perspective。

两个实测坑（都验过）：
1. 先 validate_form 再 update_account，改名不生效；直接提交
   update_account 才行。本脚本不发 validate_form。
2. 部分提交会把 view_ids 清空（标量字段会保留，分组不会）——
   所以 set 必须全字段回填：先读当前值，只覆盖点名字段，
   其余原样提交。任何字段解析不全（memo 无法确认是空的也算）
   一律中止、不写入。

用法（用项目 .venv 的 python 跑）：
  abook_config.py show --name 示例账户
  abook_config.py show --id 123456
  abook_config.py set --name 示例账户 --name-to 新名字 --yes
  abook_config.py set --id 123456 --four-money LONGTERM --yes
  abook_config.py archive --id 123456 --yes
  abook_config.py unarchive --id 123456 --yes
  abook_config.py delete --id 123456 --expect-name 示例账户 --dry-run
  abook_config.py delete --id 123456 --expect-name 示例账户 \
      --confirm --confirm-again

set 可改：--name-to / --memo / --four-money / --currency /
--term / --returns / --perspective / --view-ids 72575,410527
写后会新开会话读回设置逐字段核对。

归档/取消归档（2026-12-02 实测）：设置弹窗内另有 archive_account /
unarchive_account 两个点击事件（cid=1），与 update_account 表单无关；
归档态读账户页 join diff 里的「已归档」徽标判断。

删除（2026-12-31 一次性测试账户实测，含空账户与有余额+多条记录
两种）：设置弹窗内 delete_account 点击（cid=1、不带 value，删哪个
由当前账户页上下文决定）；回复 status=ok 后服务器 live_redirect
跳回 /abooks。站点有余额/有记录都不拦截、不要求先清零或归档，
删除连历史一起清且不可恢复。护栏：双确认 + --expect-name 与删前
读回名称逐字核对（对不上中止）+ 删后读回确认消失 + 同步清理本地
data/account_map.json 缓存条目与别名 + 写 op_log。--dry-run 只读回
核对名称与删除按钮、不发送删除。删除仅脚本层，不进 MCP（MCP 的
yzyx_abook_config 只放行 show/set/archive/unarchive）。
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

from abook_record import _connect, _drain, _rows_from

from yzyx.account_delete import (
    has_abook_delete_button,
    prune_account_map,
    validate_delete,
)
from yzyx.client import Client
from yzyx.op_log import log_op

FIELDS = ('name', 'memo', 'four_money', 'currency', 'expected_investment_term',
          'expected_annualized_returns', 'view_ids', 'perspective')
_INPUT_FIELDS = ('name', 'expected_annualized_returns')
_SELECT_FIELDS = ('four_money', 'currency', 'expected_investment_term', 'perspective')
_MEMO_NOISE = ('update_account[memo]', 'update_account_memo', 'border-zinc-300',
               'focus:border-zinc-400', '记录这个资产的用途或计划', 'rows=', 'id=', 'name=')


def parse_settings(msgs):
    """从 show_account_settings 的消息流里解析设置表单当前值（纯函数）。

    返回 dict；解析不到的字段不出现在 dict 里（调用方据此中止写入）。
    memo 仅在能确认内容时给出：区域内除已知属性噪声外还有别的
    文本时，认为 memo 非空且无法可靠解析，不返回 memo 键。
    """
    s = json.dumps(msgs, ensure_ascii=False).replace('\\"', '"')
    values = {}
    for f in _INPUT_FIELDS:
        idx = s.find(f'name="update_account[{f}]"')
        if idx < 0:
            continue
        m = re.search(r'value="([^"]*)"', s[idx:idx + 900])
        if m:
            values[f] = m.group(1)
    for f in _SELECT_FIELDS:
        idx = s.find(f'name="update_account[{f}]"')
        if idx < 0:
            continue
        m = re.search(r'<option selected value="([^"]+)"', s[idx:idx + 1500])
        if m:
            values[f] = m.group(1)
    # view_ids：动态行 [name, id, name, id, ..., ' checked', '', 分组名]
    checked = []

    def walk(o):
        if isinstance(o, list):
            if o and isinstance(o[0], str) and 'view_ids' in o[0] \
                    and any(isinstance(x, str) and x.strip() == 'checked' for x in o):
                checked.append(o[1])
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)

    walk(msgs)
    if 'update_account[view_ids][]' in s:
        values['view_ids'] = checked
    # memo：取 memo 锚点到 four_money 锚点之间的区域，剔除噪声后应为空
    i1 = s.find('name="update_account[memo]"')
    i2 = s.find('name="update_account[four_money]"', i1 + 1 if i1 >= 0 else 0)
    if i1 >= 0 and i2 > i1:
        region = s[i1:i2]
        texts = re.findall(r'"([^"<>]{1,200})"', region)
        rest = []
        for t in texts:
            t = t.strip()
            if len(t) < 2 or not re.search(r'[一-鿿A-Za-z]{2,}', t):
                continue
            if 'update_account' in t or any(n in t for n in _MEMO_NOISE):
                continue
            if any(k in t for k in ('block', 'rounded', 'phx-', 'focus:', 'border-',
                                    'text-zinc', 'leading-', 'font-semibold',
                                    'min-h-', 'mt-2', 'w-full')):
                continue
            rest.append(t)
        if not rest:
            values['memo'] = ''
    return values


async def _collect(ws, msgs, secs=7.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + secs
    while loop.time() < end:
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 2.0))
            msgs.append(msg)
        except TimeoutError:
            pass


async def read_settings(client, aid):
    ws, ctopic, send, _wait, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        await send(ctopic, 'event', {'type': 'click', 'event': 'show_account_settings',
                                     'value': {}})
        await _collect(ws, msgs)
        return parse_settings(msgs)
    finally:
        await ws.close()


async def submit_settings(client, aid, values):
    """全字段提交 update_account（不先 validate，见文件头坑 1）。"""
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    try:
        await _drain(ws, ctopic, [child_reply], lambda m: len(_rows_from(m)) > 0)
        await send(ctopic, 'event', {'type': 'click', 'event': 'show_account_settings',
                                     'value': {}})
        await _collect(ws, [], secs=4.0)
        form = {
            'update_account[name]': values['name'],
            'update_account[memo]': values['memo'],
            'update_account[four_money]': values['four_money'],
            'update_account[currency]': values['currency'],
            'update_account[expected_investment_term]':
                values['expected_investment_term'],
            'update_account[expected_annualized_returns]':
                values['expected_annualized_returns'],
            'update_account[view_ids][]': values['view_ids'],
            'update_account[perspective]': values['perspective'],
        }
        enc = urllib.parse.urlencode(form, doseq=True)
        r = await send(ctopic, 'event', {'type': 'form', 'event': 'update_account',
                                         'value': enc, 'cid': 1})
        rep = await wait_reply(ctopic, r)
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f"update_account 未通过：{rep[4].get('response')}")
        await _collect(ws, [], secs=3.0)
    finally:
        await ws.close()


async def read_archive_state(client, aid):
    """读账户归档态：账户页 join diff 里有「已归档」徽标即为已归档。"""
    ws, ctopic, _send, _wait, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        return '已归档' in json.dumps(msgs, ensure_ascii=False)
    finally:
        await ws.close()


async def set_archive(client, aid, archive: bool):
    """归档 / 取消归档：设置弹窗内的 archive_account / unarchive_account
    点击（cid=1，2026-12-02 实测）。写后新开会话读回归档态核对。"""
    event = 'archive_account' if archive else 'unarchive_account'
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    try:
        await _drain(ws, ctopic, [child_reply],
                     lambda m: len(_rows_from(m)) > 0)
        await send(ctopic, 'event', {'type': 'click',
                                     'event': 'show_account_settings',
                                     'value': {}})
        await _collect(ws, [], secs=4.0)
        r = await send(ctopic, 'event', {'type': 'click', 'event': event,
                                         'value': {}, 'cid': 1})
        rep = await wait_reply(ctopic, r)
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f"{event} 未通过：{rep[4].get('response')}")
        await _collect(ws, [], secs=3.0)
    finally:
        await ws.close()
    state = await read_archive_state(client, aid)
    if state != archive:
        raise RuntimeError(f"归档态读回不一致：期望 {archive}，实际 {state}")
    return state


async def delete_account_flow(client, aid, expect_name, dry_run=False):
    """删投资记账资产：单会话内读回名称核对 → 确认删除按钮在场 →
    （非 dry-run）发 delete_account。名称不符/按钮缺失抛错且未删除。
    返回删前读回的账户名称。"""
    ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
    msgs = [child_reply]
    try:
        await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
        await send(ctopic, 'event', {'type': 'click',
                                     'event': 'show_account_settings',
                                     'value': {}})
        await _collect(ws, msgs)
        actual = parse_settings(msgs).get('name')
        err = validate_delete(expect_name, actual, True, True, dry_run)
        if err:
            raise RuntimeError(err)
        if not has_abook_delete_button(msgs):
            raise RuntimeError('设置弹窗里没找到 delete_account 删除按钮，'
                               '已中止（未删除）')
        if dry_run:
            return actual
        r = await send(ctopic, 'event', {'type': 'click',
                                         'event': 'delete_account',
                                         'value': {}, 'cid': 1})
        rep = await wait_reply(ctopic, r)
        if rep[4].get('status') != 'ok':
            raise RuntimeError(f"delete_account 未通过：{rep[4].get('response')}")
        await _collect(ws, [], secs=3.0)
        return actual
    finally:
        await ws.close()


async def verify_account_gone(client, aid, name):
    """删后读回：账户页 HTML 无该名称且设置解析不到该名称才算消失。"""
    html = client.get_html(f'/abooks/accounts/{aid}')
    if name in html:
        return False
    try:
        values = await read_settings(client, aid)
    except Exception:  # noqa: BLE001 — 删后账户页可能已不存在，读不到设置即视为消失
        values = {}
    return values.get('name') != name


def prune_local_cache(aid):
    """删除成功后清理本地 account_map 缓存，返回移除条数（无缓存为 0）。"""
    p = _ROOT / 'data' / 'account_map.json'
    if not p.exists():
        return 0
    try:
        m = json.loads(p.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return 0
    new_m, removed = prune_account_map(m, aid)
    if removed:
        p.write_text(json.dumps(new_m, ensure_ascii=False, indent=1,
                                sort_keys=True), encoding='utf-8')
        reread = json.loads(p.read_text(encoding='utf-8'))
        if str(aid) in (reread.get('accounts') or {}):
            raise RuntimeError('本地缓存清理后读回仍有该账户条目')
    return removed


def resolve_name(name):
    p = _ROOT / 'data' / 'account_map.json'
    if not p.exists():
        return None
    try:
        m = json.loads(p.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return None
    for aid, e in m.get('accounts', {}).items():
        if e.get('name') == name or name in (e.get('channels') or []):
            return aid
    return None


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    for cmd in ('show', 'set', 'archive', 'unarchive', 'delete'):
        p = sub.add_parser(cmd)
        p.add_argument('--json', action='store_true',
                       help='JSON 输出（MCP 桥用；不套用本地默认配置）')
        p.add_argument('--id')
        p.add_argument('--name')
        if cmd in ('archive', 'unarchive'):
            p.add_argument('--yes', action='store_true')
        if cmd == 'delete':
            p.add_argument('--expect-name', required=True,
                           help='要删账户的名称，须与删前读回逐字一致')
            p.add_argument('--dry-run', action='store_true',
                           help='只读回核对名称与删除按钮，不发送删除')
            p.add_argument('--confirm', action='store_true',
                           help='第一次人工确认（真删除必需）')
            p.add_argument('--confirm-again', action='store_true',
                           help='第二次人工确认（真删除必需）')
        if cmd == 'set':
            p.add_argument('--loc', help='按现名定位账户（与 --id 二选一）')
            p.add_argument('--name-to', dest='name')
            p.add_argument('--memo')
            p.add_argument('--four-money', dest='four_money')
            p.add_argument('--currency')
            p.add_argument('--term', dest='expected_investment_term')
            p.add_argument('--returns', dest='expected_annualized_returns')
            p.add_argument('--perspective')
            p.add_argument('--view-ids', dest='view_ids')
            p.add_argument('--yes', action='store_true')
    args = ap.parse_args()

    # show 用 --name 定位；set 的 --name 被新名占用，定位用 --id 或 --loc。
    aid = args.id
    if args.cmd in ('show', 'archive', 'unarchive', 'delete') \
            and not aid and args.name:
        aid = resolve_name(args.name)
    if args.cmd == 'set':
        loc = getattr(args, 'loc', None)
        if not aid and loc:
            aid = resolve_name(loc)
    if not aid:
        print('ERROR: 需要 --id，或 show 时用 --name、set 时用 --loc <现名> 定位')
        return 2

    client = Client()
    try:
        if args.cmd == 'delete':
            # 双确认先于连站点校验：没确认连读都不读，直接拒绝。
            if not args.dry_run and not (args.confirm
                                         and args.confirm_again):
                print('拒绝：删除不可恢复，需要两次人工确认，'
                      '请带 --confirm --confirm-again（或先 --dry-run）')
                return 2
            try:
                actual = asyncio.run(delete_account_flow(
                    client, aid, args.expect_name, dry_run=args.dry_run))
            except RuntimeError as e:
                log_op('abook_delete', target={'id': aid},
                       detail={'expect_name': args.expect_name,
                               'dry_run': args.dry_run},
                       result={'status': 'error', 'summary': str(e)})
                print(f'ERROR: {e}')
                return 1
            if args.dry_run:
                if args.json:
                    print(json.dumps({'ok': True, 'account': aid,
                                      'name': actual, 'dry_run': True,
                                      'deleted': False},
                                     ensure_ascii=False))
                else:
                    print(f'dry-run 通过：账户 {aid}「{actual}」名称核对一致、'
                          '删除按钮在场，未发送删除。')
                    print('真删除请带 --confirm --confirm-again 重跑。')
                return 0
            gone = asyncio.run(verify_account_gone(client, aid, actual))
            if not gone:
                log_op('abook_delete', target={'id': aid, 'name': actual},
                       detail={'expect_name': args.expect_name},
                       result={'status': 'error',
                               'summary': '删除事件已发但读回仍能看到该账户'})
                print('ERROR: 删除事件已发，但读回仍能看到该账户，'
                      '请在网页端核对。')
                return 1
            removed = prune_local_cache(aid)
            log_op('abook_delete', target={'id': aid, 'name': actual},
                   detail={'expect_name': args.expect_name,
                           'cache_entries_removed': removed},
                   result={'status': 'ok',
                           'summary': '已删除并读回确认消失'})
            if args.json:
                print(json.dumps({'ok': True, 'account': aid, 'name': actual,
                                  'deleted': True,
                                  'verified_by_readback': True,
                                  'cache_entries_removed': removed},
                                 ensure_ascii=False))
            else:
                print(f'已删除投资记账资产 {aid}「{actual}」，'
                      '读回确认消失。')
                if removed:
                    print(f'本地 account_map 缓存已清理 {removed} 条。')
            return 0
        if args.cmd in ('archive', 'unarchive'):
            if not args.yes:
                print('ERROR: 归档/取消归档是写操作，需要 --yes 确认')
                return 2
            want = args.cmd == 'archive'
            before = asyncio.run(read_archive_state(client, aid))
            if before == want:
                log_op(args.cmd, target={'id': aid},
                       detail={'archived': want},
                       result={'status': 'skipped',
                               'summary': f'已是{"归档" if want else "未归档"}态'})
                if args.json:
                    print(json.dumps({'ok': True, 'account': aid,
                                      'archived': before, 'changed': False},
                                     ensure_ascii=False))
                else:
                    print(f'账户已是{"归档" if want else "未归档"}态，无需操作')
                return 0
            asyncio.run(set_archive(client, aid, want))
            log_op(args.cmd, target={'id': aid},
                   detail={'archived': want},
                   result={'status': 'ok',
                           'summary': f'归档态 {before} -> {want}（读回验证）'})
            if args.json:
                print(json.dumps({'ok': True, 'account': aid,
                                  'archived': want, 'changed': True,
                                  'verified_by_readback': True},
                                 ensure_ascii=False))
            else:
                print(f'VERIFIED 归档态: {before} -> {want}')
            return 0
        values = asyncio.run(read_settings(client, aid))
        if args.cmd == 'show':
            if not values:
                print('未能解析出设置表单（页面结构可能有变化）')
                return 1
            if args.json:
                print(json.dumps({'account': aid, 'settings': values},
                                 ensure_ascii=False))
            else:
                for f in FIELDS:
                    print(f'  {f}: {values.get(f)}')
            return 0

        overrides = {}
        if args.name is not None:
            overrides['name'] = args.name
        if args.memo is not None:
            overrides['memo'] = args.memo
        if args.four_money is not None:
            overrides['four_money'] = args.four_money
        if args.currency is not None:
            overrides['currency'] = args.currency
        if args.expected_investment_term is not None:
            overrides['expected_investment_term'] = args.expected_investment_term
        if args.expected_annualized_returns is not None:
            overrides['expected_annualized_returns'] = \
                args.expected_annualized_returns
        if args.perspective is not None:
            overrides['perspective'] = args.perspective
        if args.view_ids is not None:
            overrides['view_ids'] = [v.strip() for v in args.view_ids.split(',')
                                     if v.strip()]
        if not overrides:
            print('ERROR: 没有指定要改的字段')
            return 2
        if not args.yes:
            print('ERROR: 修改需带 --yes 确认')
            return 2
        missing = [f for f in FIELDS if f not in values]
        if missing:
            log_op('set_config', target={'id': aid}, detail={'changes': overrides},
                   result={'status': 'error',
                           'summary': f'当前值解析不全缺字段 {missing}，已中止未写入'})
            print(f'ERROR: 当前值解析不全，缺字段 {missing}，已中止（未写入）。'
                  '（memo 非空且无法可靠解析时也会中止）')
            return 1
        new_values = {**values, **overrides}
        asyncio.run(submit_settings(client, aid, new_values))
        after = asyncio.run(read_settings(client, aid))
        bad = [f for f in FIELDS if str(after.get(f)) != str(new_values.get(f))]
        if bad:
            log_op('set_config', target={'id': aid}, detail={'changes': overrides},
                   result={'status': 'error',
                           'summary': f'读回核对不一致字段 {bad}'})
            print(f'ERROR: 读回核对不一致字段 {bad}：{ {f: after.get(f) for f in bad} }')
            return 1
        log_op('set_config', target={'id': aid}, detail={'changes': overrides},
               result={'status': 'ok', 'summary': '读回验证全部字段一致'})
        if args.json:
            print(json.dumps({'ok': True, 'account': aid,
                              'changed': {f: [values.get(f), v]
                                          for f, v in overrides.items()},
                              'verified_by_readback': True},
                             ensure_ascii=False))
        else:
            for f, v in overrides.items():
                print(f'  {f}: {values.get(f)} -> {v}')
            print('读回验证: 全部字段一致')
        return 0
    finally:
        client.close()


if __name__ == '__main__':
    sys.exit(main())
