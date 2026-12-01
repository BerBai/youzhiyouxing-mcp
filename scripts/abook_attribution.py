#!/usr/bin/env python3
"""有知有行投资记账：资产归因分析。

把一段时间内每个投资账户的余额变化拆成三块：
  Δ余额 = 净流入（投入−转出，你主动存/取的钱）
        + 快照调整（新快照与流水推算的差：投资账户≈市值涨跌与未记账
          盈亏；缴存类账户≈结息或未单独记账的入账）
        + 期初项（区间内新开户的首个快照等，正常应为 0）

用法（用项目 .venv 的 python 跑）：
  abook_attribution.py --from 2026-11-01 --to 2026-11-30
  abook_attribution.py --from-backup backups/yzyx-backup-YYYYMMDD-HHMMSS.json \
      --from 2026-11-01 --to 2026-11-30 [--json]

--from-backup 为离线模式：直接分析一份备份文件，不连服务器。
口径说明：只覆盖投资记账的账户（不含盘点里的银行/负债等格子）；
多币种账户（如美元账户）按账面数值直接汇总，未做汇率折算。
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

EPS = 0.005


def balance_at(stream_rows, date):
    """重放 date（含）之前的记录得到的余额；无记录为 0。"""
    sub = [r for r in stream_rows if r and r[0] <= date]
    if not sub:
        return 0.0
    final, _diffs, _u = replay(sub)
    return final


def attribute(stream_rows, date_from, date_to):
    """返回单账户在 (date_from, date_to] 区间的归因 dict（纯函数）。"""
    rows = [tuple(r) for r in stream_rows]
    start = balance_at(rows, date_from)
    end = balance_at(rows, date_to)
    flows = 0.0
    for row in rows:
        if not row or not (date_from < row[0] <= date_to):
            continue
        kind, amt = classify(row)
        if kind == 'flow':
            flows += amt
    _final, diffs, _u = replay(rows)
    adj = sum(d for d_date, d in diffs if date_from < d_date <= date_to)
    delta = round(end - start, 2)
    opening = round(delta - flows - adj, 2)
    return {
        'start': start, 'end': end, 'delta': delta,
        'flows': round(flows, 2), 'adjust': round(adj, 2),
        'opening': opening if abs(opening) >= EPS else 0.0,
    }


def load_map_kinds():
    kinds, names = {}, {}
    map_path = _ROOT / 'data' / 'account_map.json'
    if map_path.exists():
        try:
            m = json.loads(map_path.read_text(encoding='utf-8'))
            for aid, e in m.get('accounts', {}).items():
                kinds[aid] = e.get('kind')
                names[aid] = e.get('name')
        except (json.JSONDecodeError, OSError):
            pass
    return kinds, names


async def fetch_live():
    from abook_backup import full_history
    from abook_scan import list_account_ids

    from yzyx.client import Client
    client = Client()
    try:
        ids = await list_account_ids(client)
    finally:
        client.close()
    sem = asyncio.Semaphore(5)
    results = await asyncio.gather(*[full_history(Client, a, sem) for a in ids])
    return {aid: recs for aid, recs in results if isinstance(recs, list)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='date_from', required=True)
    ap.add_argument('--to', dest='date_to', required=True)
    ap.add_argument('--from-backup', help='离线分析指定备份 JSON，不连服务器')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    if args.from_backup:
        data = json.loads(Path(args.from_backup).read_text(encoding='utf-8'))
        accounts = {aid: a['records'] for aid, a in data['accounts'].items()
                    if isinstance(a.get('records'), list)}
        label = {aid: a.get('name') for aid, a in data['accounts'].items()}
    else:
        accounts = asyncio.run(fetch_live())
        label = {}
    kinds, map_names = load_map_kinds()
    label.update({k: v for k, v in map_names.items() if v})

    rows = []
    for aid, recs in accounts.items():
        r = attribute(recs, args.date_from, args.date_to)
        r['account'] = aid
        r['name'] = label.get(aid) or aid
        r['kind'] = kinds.get(aid) or 'investment'
        rows.append(r)
    rows.sort(key=lambda r: -abs(r['delta']))
    tot = {k: round(sum(r[k] for r in rows), 2) for k in ('start', 'end', 'delta', 'flows', 'adjust', 'opening')}

    if args.json:
        print(json.dumps({'period': [args.date_from, args.date_to], 'total': tot,
                          'accounts': rows}, ensure_ascii=False, indent=1))
        return 0
    print(f'归因区间: {args.date_from} 之后 ~ {args.date_to}（含）· 投资记账口径')
    print(f"总余额: {tot['start']:,.2f} → {tot['end']:,.2f}（Δ {tot['delta']:+,.2f}）")
    print(f"  其中 净流入 {tot['flows']:+,.2f} · 快照调整 {tot['adjust']:+,.2f} · 期初项 {tot['opening']:+,.2f}")
    print('分账户（按 |Δ| 排序）:')
    for r in rows:
        if r['delta'] == 0 and r['flows'] == 0 and r['adjust'] == 0 and r['opening'] == 0:
            continue
        tag = '缴存类·调整多为结息/未记账入账' if r['kind'] == 'contribution' else '投资类·调整多为市值涨跌'
        print(f"  {r['name']}: {r['start']:,.2f} → {r['end']:,.2f}（Δ {r['delta']:+,.2f}）"
              f" = 流入 {r['flows']:+,.2f} + 调整 {r['adjust']:+,.2f}"
              + (f" + 期初 {r['opening']:+,.2f}" if r['opening'] else '')
              + f"  [{tag}]")
    return 0


if __name__ == '__main__':
    sys.exit(main())
