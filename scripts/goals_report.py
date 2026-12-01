#!/usr/bin/env python3
"""有知有行心理账户只读报表（/goals，服务端渲染）。

每个心理账户：当前金额、本月变动、目标时间、完成进度。
目标的关联账户明细是页面点选后的 LiveView 交互，静态页不给，
本脚本只到列表口径；关联关系可由 abook_config 的 view_ids 与
投资账户分组对应（心理账户与分组同名时）。

用法（用项目 .venv 的 python 跑）：
  goals_report.py [--json]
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

CARD_RE = re.compile(
    r'^(?P<name>.+?)\s+(?:(?P<tag>备用金)\s+)?(?P<amount>[\d,.]+)\s*元\s+'
    r'(?P<month>\d{1,2})月\s+(?P<arrow>↑|↓|→)\s+(?P<delta>[-\d,.]+|无变化)\s*'
    r'(?:目标时间\s+(?P<ty>\d{4})年(?P<tm>\d{2})月\s+)?'
    r'(?:(?P<pct>\d+)%)?')


def _num(s):
    return float(s.replace(',', ''))


def parse_goals(soup):
    """心理账户卡片是 <a class="workspace-card">，逐张解析其文本。"""
    goals = []
    for a in soup.find_all('a'):
        if 'workspace-card' not in (a.get('class') or []):
            continue
        text = a.get_text(' ', strip=True)
        m = CARD_RE.match(text)
        if not m:
            continue
        g = m.groupdict()
        delta = None
        if g['delta'] != '无变化':
            delta = _num(g['delta'])
            if g['arrow'] == '↓' and delta > 0:
                delta = -delta
        goals.append({
            'name': g['name'],
            'amount': _num(g['amount']),
            'month_delta': delta,
            'target': f"{g['ty']}-{g['tm']}" if g['ty'] else None,
            'progress_pct': int(g['pct']) if g['pct'] else None,
        })
    return goals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        html = client.get_html('/goals')
    finally:
        client.close()
    goals = parse_goals(BeautifulSoup(html, 'html.parser'))

    if args.json:
        print(json.dumps(goals, ensure_ascii=False, indent=1))
        return 0
    print(f'心理账户（共 {len(goals)} 个）')
    for g in goals:
        d = g['month_delta']
        d_s = f"本月 {d:+,.2f}" if d else '本月无变化'
        t_s = f"目标 {g['target']}" if g['target'] else '暂无目标时间'
        p_s = f"进度 {g['progress_pct']}%" if g['progress_pct'] is not None else '无进度'
        print(f"  {g['name']}: {g['amount']:,.2f} 元 · {d_s} · {t_s} · {p_s}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
