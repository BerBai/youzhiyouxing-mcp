#!/usr/bin/env python3
"""有知有行：心理账户达成预测。

数据来自 goals_report（当前金额/本月变动/目标时间/进度）。口径与限制：
- 目标金额由进度反推（进度为整数百分比，目标金额为约数，输出时
  标注误差）；无进度或无目标时间的账户只给现状。
- 预计达成日按「本月变动」线性外推——本月变动含市场涨跌、单月
  噪声大，只作粗略参考；可用 --monthly 名称=金额 指定更可信的
  月均净投入覆盖某账户的推算速度。
- 达标所需月供 =（目标 − 当前）/ 距目标月数，不计未来收益。

用法（用项目 .venv 的 python 跑）：
  goals_forecast.py [--monthly 买房首付=3000] [--json]
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from bs4 import BeautifulSoup
from goals_report import parse_goals

from yzyx.client import Client


def months_between(a, b):
    """a、b 为 (year, month)，返回 b - a 的月数。"""
    return (b[0] - a[0]) * 12 + (b[1] - a[1])


def add_months(ym, n):
    y, m = ym
    total = (y * 12 + (m - 1)) + n
    return total // 12, total % 12 + 1


def forecast(goal, today=None, monthly_override=None):
    """单目标预测（纯函数）。goal 为 goals_report 的 dict。"""
    today = today or date.today()
    cur = (today.year, today.month)
    amount = goal['amount']
    pct = goal.get('progress_pct')
    target_amount = None
    if pct:
        target_amount = amount / (pct / 100.0)
    rate = monthly_override if monthly_override is not None \
        else goal.get('month_delta')
    out = {'name': goal['name'], 'amount': amount,
           'target_amount_est': round(target_amount, 2) if target_amount else None,
           'target': goal.get('target'), 'monthly_rate_used': rate,
           'eta': None, 'required_monthly': None, 'note': None}
    if target_amount is None:
        out['note'] = '无进度数据，无法反推目标金额'
        return out
    remaining = target_amount - amount
    if remaining <= 0:
        out['eta'] = f'{cur[0]:04d}-{cur[1]:02d}'
        out['note'] = '已达标'
        return out
    if goal.get('target'):
        ty, tm = (int(x) for x in goal['target'].split('-'))
        left = months_between(cur, (ty, tm))
        if left > 0:
            out['required_monthly'] = round(remaining / left, 2)
    if rate and rate > 0:
        import math
        eta = add_months(cur, math.ceil(remaining / rate))
        out['eta'] = f'{eta[0]:04d}-{eta[1]:02d}'
    elif rate is None:
        out['note'] = '本月变动未知，无法外推达成日（可用 --monthly 指定月均净投入）'
    else:
        out['note'] = '按当前月变动（≤0）无法达成，需正向净投入'
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--monthly', action='append', default=[],
                    help='名称=月均净投入，覆盖该账户的推算速度，可多次')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    overrides = {}
    for item in args.monthly:
        name, _, val = item.partition('=')
        overrides[name] = float(val)

    with Client() as c:
        soup = BeautifulSoup(c.get_html('/goals'), 'html.parser')
    goals = parse_goals(soup)
    results = [forecast(g, monthly_override=overrides.get(g['name']))
               for g in goals]

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0
    for r in results:
        print(f"{r['name']}：当前 {r['amount']:,.2f}", end='')
        if r['target_amount_est']:
            print(f" · 目标约 {r['target_amount_est']:,.0f}", end='')
        if r['target']:
            print(f" · 目标时间 {r['target']}", end='')
        print()
        if r['required_monthly'] is not None:
            print(f"  按目标日达标需月供约 {r['required_monthly']:,.0f}")
        if r['eta']:
            print(f"  按当前速度预计达成 {r['eta']}")
        if r['note']:
            print(f"  注：{r['note']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
