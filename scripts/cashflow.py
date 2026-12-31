#!/usr/bin/env python3
"""有知有行年度现金流（预算）只读报表。

数据来自 /cashflow 主页与收入/支出明细页（服务端渲染，静态 GET）。
明细页带 year 参数可读任意年份（2026-12-01 实测：2025 有数据、
2027 为空预算）；年度汇总与两类追踪在带 year 参数的主页
（/cashflow?year=YYYY）上按年渲染（2026-12-06 实测），任意年份可读。

用法（用项目 .venv 的 python 跑）：
  cashflow.py [--json] [--year 2025] [--year 2025,2027]

输出：年度预估（结余/收入/支出/储蓄率）、收入与支出构成（按频率
年化、与预估总额交叉核对）、支出预算追踪、收入追踪（按月实际
收入记录状态；写入侧探明：主页 open_income_month 打开弹窗表单，
amounts[<收入项 cellid>] 逐项填、phx-submit=save 提交，本脚本只读）。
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


def parse_income_tracking(soup):
    """解析主页「收入追踪」版块的 12 个月卡（2026-12-06 实测结构）。

    每张卡含月份与状态文案：暂无记录（no_record）/ 记录本月收入
    （record_now，本月待记录）/ 进入当月后记录（future）；已记录
    月份的卡面文案格式未知（尚无样本），归入 recorded 并保留
    原文与其中出现的金额，避免丢信息。
    """
    out = []
    h2 = next((h for h in soup.find_all('h2')
               if h.get_text(strip=True) == '收入追踪'), None)
    if h2 is None:
        return out
    section = h2.find_parent('section')
    if section is None:
        return out
    cards = section.find_all(attrs={'class': re.compile(r'h-\[104px\]')})
    for card in cards:
        text = ' '.join(card.get_text(' ', strip=True).split())
        m = re.match(r'(\d{1,2})月\s*(.*)', text)
        if not m:
            continue
        rest = m.group(2)
        if '暂无记录' in rest:
            status = 'no_record'
        elif '记录本月收入' in rest:
            status = 'record_now'
        elif '进入当月后记录' in rest:
            status = 'future'
        else:
            status = 'recorded'
        amounts = [_num(x) for x in
                   re.findall(r'([\d,]+(?:\.\d+)?)\s*元', rest)]
        out.append({'month': int(m.group(1)), 'status': status,
                    'text': rest, 'amounts': amounts})
    out.sort(key=lambda r: r['month'])
    return out


def fetch_year(client, year):
    """读某年的现金流：汇总与两类追踪取该年主页，构成取明细页。"""
    income_text = _page_text(client, f'/cashflow/inventory?category=income&year={year}')
    expense_text = _page_text(client, f'/cashflow/inventory?category=expense&year={year}')
    year_html = client.get_html(f'/cashflow?year={year}')
    year_soup = BeautifulSoup(year_html, 'html.parser')
    year_text = year_soup.get_text(' ', strip=True)

    def grab(pattern, text):
        m = re.search(pattern, text)
        return m.group(1) if m else None

    summary = {
        'year': str(year),
        'surplus': _num(grab(r'预估年度结余\s+([\d,]+)\s+元', year_text)),
        'income': _num(grab(r'预计收入\s+([\d,]+)\s+元', year_text)),
        'expense': _num(grab(r'预计支出\s+([\d,]+)\s+元', year_text)),
        'savings_rate': grab(r'储蓄率\s+([\d.]+)%', year_text),
    }
    if summary['income'] is None:
        # 该年主页无汇总（无预算计划）时回退到明细页预估口径
        income = _num(grab(r'收入预估\s+([\d,]+)\s*元', income_text))
        expense = _num(grab(r'支出预估\s+([\d,]+)\s*元', expense_text))
        surplus = round(income - expense, 2) if income is not None and expense is not None else None
        rate = f'{surplus / income * 100:.1f}' if surplus is not None and income else None
        summary = {'year': str(year), 'surplus': surplus, 'income': income,
                   'expense': expense, 'savings_rate': rate}
    tracking = [{'name': m.group(1), 'month': int(m.group(2)),
                 'spent': _num(m.group(3)), 'remaining': _num(m.group(4)),
                 'budget': round(_num(m.group(3)) + _num(m.group(4)), 2)}
                for m in TRACK_RE.finditer(year_text)]
    income_tracking = parse_income_tracking(year_soup)

    income_items = parse_items(income_text, with_tag=False)
    expense_items = parse_items(expense_text, with_tag=True)
    check = {
        'income_sum_matches': summary['income'] is not None
        and round(sum(i['annual'] for i in income_items), 2) == summary['income'],
        'expense_sum_matches': summary['expense'] is not None
        and round(sum(i['annual'] for i in expense_items), 2) == summary['expense'],
    }
    return {'summary': summary, 'income_items': income_items,
            'expense_items': expense_items, 'tracking': tracking,
            'income_tracking': income_tracking, 'check': check}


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
    it = rep.get('income_tracking') or []
    if it:
        recorded = [r for r in it if r['status'] == 'recorded']
        pending = [r for r in it if r['status'] == 'record_now']
        norec = [r['month'] for r in it if r['status'] == 'no_record']
        print(f"收入追踪: 已记录 {len(recorded)} 个月"
              + (f"（{', '.join(str(r['month']) + '月' for r in recorded)}）" if recorded else '')
              + (f" · {pending[0]['month']} 月待记录" if pending else '')
              + (f" · 未记录 {len(norec)} 个月" if norec else ''))
        for r in recorded:
            print(f"  {r['month']}月: {r['text']}")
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
        reports = [fetch_year(client, y) for y in years]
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
