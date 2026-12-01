#!/usr/bin/env python3
"""有知有行保单管理只读报表（/insurances，服务端渲染）。

输出保单份数、年保费合计与保单清单（页面列表项原文）。当前账户
暂无保单时明确输出空状态。保单详情是点选后的 LiveView 交互，
本脚本只到列表口径。

用法（用项目 .venv 的 python 跑）：
  insurances.py [--json]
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

HEAD_RE = re.compile(r'共\s+(\d+)\s*份保单，每年保费\s+([\d,.]+)\s*元')


def parse_insurances(soup):
    text = soup.get_text(' ', strip=True)
    m = HEAD_RE.search(text)
    count = int(m.group(1)) if m else 0
    premium = float(m.group(2).replace(',', '')) if m else 0.0
    items = []
    if count:
        # 列表项：带 workspace-card 类的卡片（与心理账户同款列表组件）
        for a in soup.find_all('a'):
            if 'workspace-card' in (a.get('class') or []):
                items.append(a.get_text(' ', strip=True))
    return {'count': count, 'annual_premium': premium, 'items': items,
            'empty': '暂时没有添加保单' in text}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        html = client.get_html('/insurances')
    finally:
        client.close()
    data = parse_insurances(BeautifulSoup(html, 'html.parser'))

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0
    print(f"保单管理：共 {data['count']} 份保单 · 每年保费 {data['annual_premium']:,.2f} 元")
    if data['count'] == 0:
        print('  （暂无保单记录）')
    for it in data['items']:
        print(f'  - {it}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
