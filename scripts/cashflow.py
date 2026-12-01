#!/usr/bin/env python3
"""有知有行年度现金流（预算）只读报表。

数据来自 /cashflow 主页与收入/支出明细页（服务端渲染，静态 GET）：
年度预估（结余/收入/支出/储蓄率）、收入与支出构成（按频率年化、
与预估总额交叉核对）、支出预算追踪（本月实际 vs 月度预算）。

用法（用项目 .venv 的 python 跑）：
  cashflow.py [--json]

说明：主页静态渲染只给当前年份；历史年份需走 year_selected 的
LiveView diff 通道，本脚本暂只覆盖当前年。
"""
import argparse
import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'src'))

from bs4 import BeautifulSoup

from yzyx.client import Client

ITEM_RE = re.compile(r'([^\s]+?)(?:\s+(稳定支出|弹性支出))?\s+([\d,]+)\s*元/(月|年)')
TRACK_RE = re.compile(r'(\S+)\s+月度\s+(\d+)月支出\s+([\d,.]+)\s+元\s+月度预算剩余\s+([-\d,.]+)\s+元')


def _num(s):
    return float(s.replace(',', ''))


def parse_items(text, with_tag):
    items = []
    seen = set()
    for m in ITEM_RE.finditer(text):
        name, tag, amount, freq = m.group(1), m.group(2), _num(m.group(3)), m.group(4)
        if name in seen or name.endswith('元'):
            continue
        seen.add(name)
        annual = amount * 12 if freq == '月' else amount
        items.append({'name': name, 'tag': tag if with_tag else None,
                      'amount': amount, 'freq': freq, 'annual': annual})
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        main_text = BeautifulSoup(client.get_html('/cashflow'), 'html.parser').get_text(' ', strip=True)
        year_m = re.search(r'(\d{4})年', main_text)
        year = year_m.group(1) if year_m else '2026'
        income_text = BeautifulSoup(client.get_html(f'/cashflow/inventory?category=income&year={year}'),
                                     'html.parser').get_text(' ', strip=True)
        expense_text = BeautifulSoup(client.get_html(f'/cashflow/inventory?category=expense&year={year}'),
                                      'html.parser').get_text(' ', strip=True)
    finally:
        client.close()

    def grab(pattern, text=main_text):
        m = re.search(pattern, text)
        return m.group(1) if m else None

    summary = {
        'year': year,
        'surplus': _num(grab(r'预估年度结余\s+([\d,]+)\s+元')),
        'income': _num(grab(r'预计收入\s+([\d,]+)\s+元')),
        'expense': _num(grab(r'预计支出\s+([\d,]+)\s+元')),
        'savings_rate': grab(r'储蓄率\s+([\d.]+)%'),
    }
    income_items = parse_items(income_text, with_tag=False)
    expense_items = parse_items(expense_text, with_tag=True)
    tracking = [{'name': m.group(1), 'month': int(m.group(2)),
                 'spent': _num(m.group(3)), 'remaining': _num(m.group(4)),
                 'budget': round(_num(m.group(3)) + _num(m.group(4)), 2)}
                for m in TRACK_RE.finditer(main_text)]
    check = {
        'income_sum_matches': round(sum(i['annual'] for i in income_items), 2) == summary['income'],
        'expense_sum_matches': round(sum(i['annual'] for i in expense_items), 2) == summary['expense'],
    }

    if args.json:
        print(json.dumps({'summary': summary, 'income_items': income_items,
                          'expense_items': expense_items, 'tracking': tracking,
                          'check': check}, ensure_ascii=False, indent=1))
        return 0
    print(f"{summary['year']} 年现金流（预估口径）")
    print(f"  预计收入 {summary['income']:,.0f} · 预计支出 {summary['expense']:,.0f} · "
          f"预估结余 {summary['surplus']:,.0f} · 储蓄率 {summary['savings_rate']}%")
    print('收入构成:')
    for i in income_items:
        print(f"  {i['name']}: {i['amount']:,.0f} 元/{i['freq']}（年化 {i['annual']:,.0f}）")
    print('支出构成:')
    for i in expense_items:
        print(f"  {i['name']}: {i['amount']:,.0f} 元/{i['freq']}（年化 {i['annual']:,.0f}）"
              + (f" · {i['tag']}" if i['tag'] else ''))
    if tracking:
        print(f"预算追踪（{tracking[0]['month']} 月）:")
        for t in tracking:
            print(f"  {t['name']}: 已支出 {t['spent']:,.2f} / 月度预算 {t['budget']:,.2f}"
                  f"（剩余 {t['remaining']:,.2f}）")
    print(f"核对: 收入构成年化合计与预计收入 {'一致' if check['income_sum_matches'] else '不一致'} · "
          f"支出 {'一致' if check['expense_sum_matches'] else '不一致'}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
