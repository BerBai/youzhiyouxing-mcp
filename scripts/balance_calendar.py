#!/usr/bin/env python3
"""有知有行资产月历只读报表（/balance/calendar，服务端渲染）。

按分类（流动资产/投资理财/固定资产/应收款/负债）给出当前金额、
更新日期、年度增减与 1-12 月各月金额。静态页固定为「全部成员 +
当前年份」；切换年份/成员是页面 LiveView 交互，本脚本暂不覆盖，
需要分成员口径时用 cell_members.py。

用法（用项目 .venv 的 python 跑）：
  balance_calendar.py [--json]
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

CATEGORIES = ('流动资产', '投资理财', '固定资产', '应收款', '负债')
HEAD_RE = re.compile(
    r'([-\d,.]+)元\s+更新于\s+(\d{4}-\d{2}-\d{2})\s+'
    r'(?:年度(增加|减少)\s+([-\d,.]+)\s*元|(没有变化))')
MONTH_RE = re.compile(r'(\d{1,2})月\s+([-\d,.]+)\s*元')


def _num(s):
    return float(s.replace(',', ''))


def parse_calendar(text):
    """从月历页文本解析 {分类: {amount, updated, change, months{月: 金额}}}。"""
    out = {}
    # 按分类名切块：每块从分类名到下一个分类名之前
    marks = [(m.start(), m.group(0)) for m in
             re.finditer('|'.join(CATEGORIES), text)]
    for i, (pos, name) in enumerate(marks):
        if name in out:
            continue
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        block = text[pos + len(name):end]
        head = HEAD_RE.search(block)
        if not head:
            continue
        change = 0.0
        if head.group(3):
            change = _num(head.group(4)) * (1 if head.group(3) == '增加' else -1)
        months = {}
        for mm in MONTH_RE.finditer(block[head.end():]):
            month = int(mm.group(1))
            if month not in months:  # 每月只取第一处（后面是图表标签区）
                months[month] = _num(mm.group(2))
            if len(months) >= 12:
                break
        out[name] = {'amount': _num(head.group(1)), 'updated': head.group(2),
                     'change': change, 'months': months}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        text = BeautifulSoup(client.get_html('/balance/calendar'),
                             'html.parser').get_text(' ', strip=True)
    finally:
        client.close()

    data = parse_calendar(text)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0
    print('资产月历（全部成员 · 当前年份口径）')
    for name in CATEGORIES:
        d = data.get(name)
        if not d:
            continue
        chg = d['change']
        chg_s = f"{'增加' if chg > 0 else '减少' if chg < 0 else '无变化'} {abs(chg):,.2f}" \
            if chg else '无变化'
        print(f"  {name}: {d['amount']:,.2f} 元（更新于 {d['updated']}，年度{chg_s}）")
        ms = ' · '.join(f"{m}月 {d['months'][m]:,.2f}" for m in sorted(d['months']))
        print(f'    {ms}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
