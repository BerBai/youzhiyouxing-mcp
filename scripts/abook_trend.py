#!/usr/bin/env python3
"""有知有行投资记账：月度净值趋势。

按月输出投资记账口径的：月末总余额、当月净流入（投入−转出）、
当月快照调整（市值涨跌等）、累计净流入。可选 --income-monthly
给出月收入估算时，附储蓄率 = 当月净流入 / 月收入估算。

用法（用项目 .venv 的 python 跑）：
  abook_trend.py --months 12
  abook_trend.py --from-backup backups/xxx.json --months 12 [--json]

口径：仅投资记账账户合计（多币种按账面数值直接相加，未折算）；
某账户在某月之前尚无记录时按 0 计。
"""
import argparse
import asyncio
import calendar
import json
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_attribution import attribute


def month_ends(months, today=None):
    """返回最近 months 个月的 (月初前一日, 月末日) ISO 日期对列表。"""
    today = today or date.today()
    y, m = today.year, today.month
    pairs = []
    for _ in range(months):
        last = calendar.monthrange(y, m)[1]
        end = date(y, m, last)
        prev_y, prev_m = (y - 1, 12) if m == 1 else (y, m - 1)
        prev_end = date(prev_y, prev_m, calendar.monthrange(prev_y, prev_m)[1])
        pairs.append((prev_end.isoformat(), end.isoformat()))
        y, m = prev_y, prev_m
    return list(reversed(pairs))


def trend(accounts, months, income_monthly=None, today=None):
    """accounts: {aid: stream_rows}。返回月度序列（纯函数）。"""
    out = []
    cum_flows = 0.0
    for start, end in month_ends(months, today):
        tot = {'start': 0.0, 'end': 0.0, 'flows': 0.0, 'adjust': 0.0, 'opening': 0.0}
        for recs in accounts.values():
            r = attribute(recs, start, end)
            for k, v in list(tot.items()):
                tot[k] = round(v + r[k], 2)
        cum_flows = round(cum_flows + tot['flows'], 2)
        row = {'month': end[:7], 'end_balance': tot['end'], 'flows': tot['flows'],
               'adjust': tot['adjust'], 'opening': tot['opening'],
               'cum_flows': cum_flows}
        if income_monthly:
            row['savings_rate'] = round(tot['flows'] / income_monthly * 100, 1)
        out.append(row)
    return out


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
    ap.add_argument('--months', type=int, default=12)
    ap.add_argument('--from-backup')
    ap.add_argument('--income-monthly', type=float, default=None,
                    help='月收入估算（用于储蓄率列），如 13250')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    if args.from_backup:
        data = json.loads(Path(args.from_backup).read_text(encoding='utf-8'))
        accounts = {aid: a['records'] for aid, a in data['accounts'].items()
                    if isinstance(a.get('records'), list)}
    else:
        accounts = asyncio.run(fetch_live())
    rows = trend(accounts, args.months, args.income_monthly)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    header = '月份 · 月末余额 · 净流入 · 快照调整 · 累计净流入'
    if args.income_monthly:
        header += ' · 储蓄率(按月收入估算)'
    print(header)
    for r in rows:
        line = (f"{r['month']} · {r['end_balance']:,.2f} · {r['flows']:+,.2f} · "
                f"{r['adjust']:+,.2f} · {r['cum_flows']:+,.2f}")
        if 'savings_rate' in r:
            line += f" · {r['savings_rate']}%"
        if r['opening']:
            line += f"（含期初项 {r['opening']:+,.2f}）"
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
