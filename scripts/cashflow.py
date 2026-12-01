#!/usr/bin/env python3
"""有知有行年度现金流（预算）只读报表。

数据来自 /cashflow 主页与收入/支出明细页（服务端渲染，静态 GET）。
明细页带 year 参数可读任意年份（2026-12-01 实测：2025 有数据、
2027 为空预算）；主页的年度汇总与预算追踪只渲染当前年，其他年份
的汇总从明细页的「收入预估/支出预估」解析、追踪不提供。

用法（用项目 .venv 的 python 跑）：
  cashflow.py [--json] [--year 2025] [--year 2025,2027]

输出：年度预估（结余/收入/支出/储蓄率）、收入与支出构成（按频率
年化、与预估总额交叉核对）、当前年的支出预算追踪。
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
    return float(s.replace(',', '')) if s is not None else None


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


def _page_text(client, path):
    return BeautifulSoup(client.get_html(path), 'html.parser').get_text(' ', strip=True)


def fetch_year(client, year, main_text=None):
    """读某年的现金流。main_text 仅当前年传入（主页汇总+追踪）。"""
    income_text = _page_text(client, f'/cashflow/inventory?category=income&year={year}')
    expense_text = _page_text(client, f'/cashflow/inventory?category=expense&year={year}')

    def grab(pattern, text):
        m = re.search(pattern, text)
        return m.group(1) if m else None

    if main_text is not None:
        summary = {
            'year': str(year),
            'surplus': _num(grab(r'预估年度结余\s+([\d,]+)\s+元', main_text)),
            'income': _num(grab(r'预计收入\s+([\d,]+)\s+元', main_text)),
            'expense': _num(grab(r'预计支出\s+([\d,]+)\s+元', main_text)),
            'savings_rate': grab(r'储蓄率\s+([\d.]+)%', main_text),
        }
        tracking = [{'name': m.group(1), 'month': int(m.group(2)),
                     'spent': _num(m.group(3)), 'remaining': _num(m.group(4)),
                     'budget': round(_num(m.group(3)) + _num(m.group(4)), 2)}
                    for m in TRACK_RE.finditer(main_text)]
    else:
        income = _num(grab(r'收入预估\s+([\d,]+)\s*元', income_text))
        expense = _num(grab(r'支出预估\s+([\d,]+)\s*元', expense_text))
        surplus = round(income - expense, 2) if income is not None and expense is not None else None
        rate = f'{surplus / income * 100:.1f}' if surplus is not None and income else None
        summary = {'year': str(year), 'surplus': surplus, 'income': income,
                   'expense': expense, 'savings_rate': rate}
        tracking = []

    income_items = parse_items(income_text, with_tag=False)
    expense_items = parse_items(expense_text, with_tag=True)
    check = {
        'income_sum_matches': summary['income'] is not None
        and round(sum(i['annual'] for i in income_items), 2) == summary['income'],
        'expense_sum_matches': summary['expense'] is not None
        and round(sum(i['annual'] for i in expense_items), 2) == summary['expense'],
    }
    return {'summary': summary, 'income_items': income_items,
            'expense_items': expense_items, 'tracking': tracking, 'check': check}


def print_report(rep):
    s = rep['summary']
    print(f"{s['year']} 年现金流（预估口径）")
    if s['income'] is None:
        print('  （该年暂无预算记录）')
        return
    print(f"  预计收入 {s['income']:,.0f} · 预计支出 {s['expense']:,.0f} · "
          f"预估结余 {s['surplus']:,.0f} · 储蓄率 {s['savings_rate']}%")
    print('收入构成:')
    for i in rep['income_items']:
        print(f"  {i['name']}: {i['amount']:,.0f} 元/{i['freq']}（年化 {i['annual']:,.0f}）")
    print('支出构成:')
    for i in rep['expense_items']:
        print(f"  {i['name']}: {i['amount']:,.0f} 元/{i['freq']}（年化 {i['annual']:,.0f}）"
              + (f" · {i['tag']}" if i['tag'] else ''))
    if rep['tracking']:
        print(f"预算追踪（{rep['tracking'][0]['month']} 月）:")
        for t in rep['tracking']:
            print(f"  {t['name']}: 已支出 {t['spent']:,.2f} / 月度预算 {t['budget']:,.2f}"
                  f"（剩余 {t['remaining']:,.2f}）")
    c = rep['check']
    print(f"核对: 收入构成年化合计与预计收入 {'一致' if c['income_sum_matches'] else '不一致'} · "
          f"支出 {'一致' if c['expense_sum_matches'] else '不一致'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--year', help='年份，如 2025；多个年份逗号分隔，如 2025,2026。默认当前年')
    args = ap.parse_args()

    client = Client()
    try:
        main_text = _page_text(client, '/cashflow')
        m = re.search(r'(\d{4})年', main_text)
        current_year = m.group(1) if m else '2026'
        years = [y.strip() for y in args.year.split(',')] if args.year else [current_year]
        reports = [fetch_year(client, y, main_text if y == current_year else None)
                   for y in years]
    finally:
        client.close()

    if args.json:
        print(json.dumps(reports if len(reports) > 1 else reports[0],
                         ensure_ascii=False, indent=1))
        return 0
    for i, rep in enumerate(reports):
        if i:
            print()
        print_report(rep)
    return 0


if __name__ == '__main__':
    sys.exit(main())
