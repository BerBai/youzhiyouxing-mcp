#!/usr/bin/env python3
"""未来现金流推演（纯本地计算，不连站点）。

给定起始可用现金、月工资、月日常支出，再叠加：
- 一次性事件（--event YYYY-MM=金额，可多次，如某月一笔大额支出）；
- 定期月支出（--recurring YYYY-MM=金额，可多次，从起始月起每月
  计入，如车贷月供；多个可叠加），
逐月推演月初余额 / 收入 / 支出 / 月末余额，并标出最低点月份与
月末余额为负的月份。

用法：
  cashflow_forecast.py --start-cash 10000 --salary 8000 \
      --monthly-expense 3000 --start-month 2027-01 --months 12 \
      --event 2027-03=20000 --recurring 2027-04=2500 [--json]

金额均为支出为正、收入为正的口径：月末 = 月初 + 工资
- 日常 - 当月事件 - 已生效的定期月支出。
"""
import argparse
import json
import sys
from datetime import date


def _month_add(ym, n):
    y, m = int(ym[:4]), int(ym[5:7])
    idx = (y * 12 + (m - 1)) + n
    return f'{idx // 12:04d}-{idx % 12 + 1:02d}'


def parse_pairs(items, flag):
    """['YYYY-MM=金额', ...] -> {YYYY-MM: 金额}（同月多次相加）。"""
    out = {}
    for it in items or []:
        ym, sep, amt = it.partition('=')
        ym = ym.strip()
        if not sep or len(ym) != 7 or ym[4] != '-':
            raise ValueError(f'{flag} 格式应为 YYYY-MM=金额，收到 {it!r}')
        try:
            v = float(amt)
        except ValueError:
            raise ValueError(f'{flag} 金额无法解析：{it!r}') from None
        out[ym] = round(out.get(ym, 0.0) + v, 2)
    return out


def forecast(start_cash, salary, monthly_expense, start_month, months,
             events=None, recurring=None):
    """纯函数推演。events/recurring 为 {YYYY-MM: 金额}。"""
    events = events or {}
    recurring = recurring or {}
    rows = []
    balance = round(float(start_cash), 2)
    for i in range(months):
        ym = _month_add(start_month, i)
        rec = sum(v for start, v in recurring.items() if ym >= start)
        exp = round(monthly_expense + events.get(ym, 0.0) + rec, 2)
        closing = round(balance + salary - exp, 2)
        rows.append({'month': ym, 'opening': balance,
                     'income': round(float(salary), 2), 'expense': exp,
                     'event': round(events.get(ym, 0.0), 2),
                     'recurring': round(rec, 2), 'closing': closing})
        balance = closing
    min_row = min(rows, key=lambda r: r['closing']) if rows else None
    return {
        'start_month': start_month, 'months': months,
        'params': {'start_cash': float(start_cash), 'salary': float(salary),
                   'monthly_expense': float(monthly_expense),
                   'events': events, 'recurring': recurring},
        'rows': rows,
        'min_point': {'month': min_row['month'], 'closing': min_row['closing']}
        if min_row else None,
        'negative_months': [r['month'] for r in rows if r['closing'] < 0],
        'final': rows[-1]['closing'] if rows else round(float(start_cash), 2),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--start-cash', type=float, required=True, help='起始可用现金')
    ap.add_argument('--salary', type=float, required=True, help='月工资（收入）')
    ap.add_argument('--monthly-expense', type=float, required=True, help='月日常支出')
    ap.add_argument('--start-month', default=None,
                    help='起始月 YYYY-MM，默认当前月')
    ap.add_argument('--months', type=int, default=12, help='推演月数，默认 12')
    ap.add_argument('--event', action='append', default=[],
                    help='一次性支出 YYYY-MM=金额，可多次')
    ap.add_argument('--recurring', action='append', default=[],
                    help='定期月支出 起始月=金额（YYYY-MM=金额），可多次')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    start_month = args.start_month or date.today().strftime('%Y-%m')
    try:
        events = parse_pairs(args.event, '--event')
        recurring = parse_pairs(args.recurring, '--recurring')
    except ValueError as e:
        print(f'ERROR: {e}')
        return 2
    rep = forecast(args.start_cash, args.salary, args.monthly_expense,
                   start_month, args.months, events, recurring)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    print(f"推演 {rep['start_month']} 起 {rep['months']} 个月 · 起始现金 {args.start_cash:,.2f}"
          f" · 月工资 {args.salary:,.2f} · 月日常 {args.monthly_expense:,.2f}")
    for r in rep['rows']:
        extra = ''
        if r['event']:
            extra += f"（含一次性 {r['event']:,.2f}）"
        if r['recurring']:
            extra += f"（含定期月支出 {r['recurring']:,.2f}）"
        mark = ' ← 最低点' if rep['min_point'] and r['month'] == rep['min_point']['month'] else ''
        neg = ' ⚠ 月末为负' if r['closing'] < 0 else ''
        print(f"  {r['month']}: 月初 {r['opening']:,.2f} + 收入 {r['income']:,.2f}"
              f" - 支出 {r['expense']:,.2f} = 月末 {r['closing']:,.2f}{extra}{mark}{neg}")
    if rep['min_point']:
        print(f"最低点：{rep['min_point']['month']} 月末 {rep['min_point']['closing']:,.2f}")
    if rep['negative_months']:
        print(f"月末为负的月份：{', '.join(rep['negative_months'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
