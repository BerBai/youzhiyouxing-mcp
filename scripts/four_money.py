#!/usr/bin/env python3
"""有知有行四笔钱配置只读报表（/balance/inventory/four_money）。

按四笔钱（活钱/稳健/长期/保险）汇总：每类总计、占比与逐项资产
（名称、成员、币种、金额）。页面为服务端渲染，静态 GET 可读；
未标记的资产不在此页出现（页面有「已标记 N 项」计数一并输出）。

用法（用项目 .venv 的 python 跑）：
  four_money.py [--json]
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

BUCKETS = ('活钱', '稳健', '长期', '保险')
HEAD_RE = re.compile(r'^(活钱|稳健|长期|保险)\s+总计\s+([\d,.]+)\s*元\s+([\d.]+)%')
ITEM_RE = re.compile(r'^(.+?)\s+(我|父亲|母亲|姐姐)\s+(¥|HK\$|\$)\s+([-\d,.]+)$')


def _num(s):
    return float(s.replace(',', ''))


def parse_four_money(soup):
    """解析四笔钱页：{bucket: {total, pct, items:[{name, member, currency, amount}]}}。"""
    out = {}
    for div in soup.find_all('div'):
        classes = div.get('class') or []
        if not ('flex-col' in classes and 'bg-muted' in classes):
            continue
        text = div.get_text(' ', strip=True)
        head = HEAD_RE.match(text)
        if not head:
            continue
        bucket = head.group(1)
        matched = []
        for el in div.find_all('div'):
            m = ITEM_RE.match(el.get_text(' ', strip=True))
            if m:
                matched.append((el, m))
        items = []
        for el, m in matched:
            # 丢弃「祖先元素」匹配：整桶容器文本首尾恰好也像一条记录
            if any(other is not el and el in other.parents for other, _ in matched):
                continue
            items.append({'name': m.group(1), 'member': m.group(2),
                          'currency': m.group(3), 'amount': _num(m.group(4))})
        out[bucket] = {'total': _num(head.group(2)), 'pct': float(head.group(3)),
                       'items': items}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    client = Client()
    try:
        html = client.get_html('/balance/inventory/four_money')
    finally:
        client.close()
    soup = BeautifulSoup(html, 'html.parser')
    data = parse_four_money(soup)
    text = soup.get_text(' ', strip=True)
    m = re.search(r'已标记\s+(\d+)\s*项', text)
    marked = int(m.group(1)) if m else None

    if args.json:
        print(json.dumps({'marked': marked, 'buckets': data},
                         ensure_ascii=False, indent=1))
        return 0
    print(f'四笔钱配置（已标记 {marked} 项）' if marked is not None else '四笔钱配置')
    for bucket in BUCKETS:
        d = data.get(bucket)
        if not d:
            if bucket == '保险':
                print('  保险: 暂无（未添加保险项目）')
            continue
        print(f"  {bucket}: 总计 {d['total']:,.2f} 元 · {d['pct']:.2f}% · {len(d['items'])} 项")
        for i in d['items']:
            print(f"    - {i['name']}（{i['member']}）{i['currency']} {i['amount']:,.2f}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
