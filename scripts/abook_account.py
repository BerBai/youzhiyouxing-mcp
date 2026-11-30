#!/usr/bin/env python3
"""有知有行投资记账：单账户明细。

给定账户 id 或名称（按本地账户映射解析），输出：记录数与时间范围、
重放余额、累计投入/转出、快照调整、近 12 个月月度净流量、最近记录。

用法（用项目 .venv 的 python 跑）：
  abook_account.py --name 公积金 [--recent 10] [--json]
  abook_account.py --id 123456

只读操作，不写任何数据。余额口径与 abook_audit 的重放模型一致。
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_audit import classify, replay
from abook_backup import full_history

from yzyx.client import Client


def summarize(stream_rows):
    """stream_rows 为页面流顺序（新→旧）。返回汇总 dict（纯函数，可离线测）。"""
    rows = [tuple(r) for r in stream_rows]
    final, diffs, _unknowns = replay(rows)
    in_sum = 0.0
    out_sum = 0.0
    monthly = {}
    snapshots = 0
    for row in rows:
        kind, amt = classify(row)
        if kind == 'snapshot':
            snapshots += 1
        elif kind == 'flow':
            if any('投入' in x for x in row):
                in_sum += amt
            elif any('转出' in x for x in row):
                out_sum += amt
            ym = row[0][:7]
            monthly[ym] = round(monthly.get(ym, 0.0) + amt, 2)
    dates = [r[0] for r in rows if r]
    return {
        'records': len(rows),
        'date_from': min(dates) if dates else None,
        'date_to': max(dates) if dates else None,
        'balance': final,
        'in_total': round(in_sum, 2),
        'out_total': round(out_sum, 2),
        'snapshots': snapshots,
        'snapshot_adjust_net': round(sum(d for _, d in diffs), 2),
        'monthly_net': dict(sorted(monthly.items())),
        'recent': [list(r) for r in rows[:10]],
    }


def resolve_name(name):
    """按本地账户映射把名称/渠道名解析为账户 id；找不到返回 None。"""
    map_path = _ROOT / 'data' / 'account_map.json'
    if not map_path.exists():
        return None, None
    try:
        m = json.loads(map_path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return None, None
    for aid, e in m.get('accounts', {}).items():
        if e.get('name') == name or name in (e.get('channels') or []):
            return aid, e.get('name')
    return None, None


def name_of(aid):
    map_path = _ROOT / 'data' / 'account_map.json'
    if map_path.exists():
        try:
            m = json.loads(map_path.read_text(encoding='utf-8'))
            e = m.get('accounts', {}).get(aid)
            if e:
                return e.get('name')
        except (json.JSONDecodeError, OSError):
            pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--id')
    ap.add_argument('--name')
    ap.add_argument('--recent', type=int, default=10)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    if args.name:
        aid, label = resolve_name(args.name)
        if not aid:
            print(f'ERROR name not found in local account map: {args.name}')
            return 1
    elif args.id:
        aid, label = args.id, name_of(args.id)
    else:
        print('ERROR either --id or --name is required')
        return 1

    sem = asyncio.Semaphore(1)

    async def get():
        return await full_history(Client, aid, sem)

    _aid, recs = asyncio.run(get())
    if not isinstance(recs, list):
        print(f'ERROR failed to read account {aid}: {recs}')
        return 2
    s = summarize(recs)
    s['recent'] = [list(r) for r in recs[:args.recent]]
    label = label or aid

    if args.json:
        print(json.dumps({'account': aid, 'name': label, **s}, ensure_ascii=False, indent=1))
        return 0
    print(f'账户: {label}（{aid}）')
    print(f"记录: {s['records']} 条 · {s['date_from']} ~ {s['date_to']}")
    print(f"重放余额: {s['balance']:,.2f}")
    print(f"累计投入: {s['in_total']:,.2f} · 累计转出: {s['out_total']:,.2f} · "
          f"快照 {s['snapshots']} 次（调整净额 {s['snapshot_adjust_net']:+,.2f}）")
    months = list(s['monthly_net'].items())[-12:]
    if months:
        print('月度净流量（近 12 个有记录的月份）:')
        for ym, v in months:
            print(f'  {ym}: {v:+,.2f}')
    print(f'最近 {len(s["recent"])} 条:')
    for r in s['recent']:
        print('  ' + ' · '.join(r))
    return 0


if __name__ == '__main__':
    sys.exit(main())
