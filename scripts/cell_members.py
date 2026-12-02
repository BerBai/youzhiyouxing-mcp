#!/usr/bin/env python3
"""有知有行资产盘点：分成员报表。

盘点分类页按家庭成员分组渲染（section[data-family-member-group]），
本脚本把每个格子的成员归属与盘点数据 join 后按成员汇总：
各分类小计、负债、人民币净额与格子数；非人民币格子按币种单列。

用法（用项目 .venv 的 python 跑）：
  cell_members.py [--json]

只读操作。口径：仅资产盘点（不含投资记账账户）；人民币净额不做
汇率折算，外币格子单独列示。
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'src'))

from bs4 import BeautifulSoup

from yzyx.cli import CATEGORY_KEYS, fetch_inventory
from yzyx.client import Client


def fetch_member_map(client):
    """cid -> (成员显示名, 分组 id)。分类页并行拉取。"""
    def fetch_one(key):
        soup = BeautifulSoup(client.get_html(f'/balance/inventory?category={key}'),
                             'html.parser')
        out = {}
        for sec in soup.find_all('section', attrs={'data-family-member-group': True}):
            gid = sec['data-family-member-group']
            h3 = sec.find('h3')
            name = h3.get_text(strip=True) if h3 else gid
            for btn in sec.find_all(attrs={'phx-value-cellid': True}):
                out[btn['phx-value-cellid']] = (name, gid)
        return out

    with ThreadPoolExecutor(max_workers=min(3, len(CATEGORY_KEYS))) as ex:
        maps = list(ex.map(fetch_one, CATEGORY_KEYS))
    merged = {}
    for m in maps:
        merged.update(m)
    return merged


def currency_of(text):
    if 'HK$' in text:
        return 'HKD'
    if 'US$' in text or '$' in text:
        return 'USD'
    return 'CNY'


def build_report(member_map, inv):
    """把成员归属与盘点数据 join 成结构化报表（纯函数，可离线测）。"""
    members = {}
    for a in inv['accounts']:
        name, _gid = member_map.get(a['cid'], ('未分组', ''))
        cur = currency_of(a.get('text', ''))
        amt = float(a['amount'].replace(',', ''))
        m = members.setdefault(name, {'cells': 0, 'categories': {}, 'foreign': {},
                                      'liabilities_cny': 0.0, 'assets_cny': 0.0,
                                      'detail': []})
        m['cells'] += 1
        m['detail'].append({'cid': a['cid'], 'name': a['name'], 'category': a['category'],
                            'amount': amt, 'currency': cur, 'date': a['date']})
        if cur != 'CNY':
            m['foreign'][cur] = round(m['foreign'].get(cur, 0.0) + amt, 2)
            continue
        if a['category'] == 'liabilities':
            m['liabilities_cny'] = round(m['liabilities_cny'] + amt, 2)
        else:
            m['assets_cny'] = round(m['assets_cny'] + amt, 2)
            cat = m['categories'].setdefault(a['category'], 0.0)
            m['categories'][a['category']] = round(cat + amt, 2)
    total_net = 0.0
    for m in members.values():
        m['net_cny'] = round(m['assets_cny'] - m['liabilities_cny'], 2)
        total_net += m['net_cny']
    for m in members.values():
        m['share_pct'] = round(m['net_cny'] / total_net * 100, 1) if total_net else 0.0
        m['detail'].sort(key=lambda d: -abs(d['amount']))
    return members


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--detail', action='store_true', help='逐格列出明细并标注久未更新')
    ap.add_argument('--stale-days', type=int, default=90)
    ap.add_argument('--fx', action='store_true',
                    help='外币按公开参考汇率折人民币，给出折算后净额')
    args = ap.parse_args()

    client = Client()
    try:
        member_map = fetch_member_map(client)
        inv = fetch_inventory(client)
    finally:
        client.close()
    members = build_report(member_map, inv)

    if args.fx:
        from yzyx.fx import fetch_rates
        fx = fetch_rates()
        if fx:
            for m in members.values():
                conv = sum(v * fx['rates'].get(cur, 0.0)
                           for cur, v in m['foreign'].items())
                m['foreign_cny'] = round(conv, 2)
                m['net_total_cny'] = round(m['net_cny'] + conv, 2)
            members['_fx'] = fx
        else:
            print('注：汇率拉取失败，外币未折算')

    if args.json:
        print(json.dumps(members, ensure_ascii=False, indent=1))
        return 0
    from datetime import date
    today = date.today()
    if '_fx' in members:
        fx = members['_fx']
        print(f"汇率：USD {fx['rates']['USD']:.4f} · HKD {fx['rates']['HKD']:.4f}"
              f"（{fx['source']}，{fx['date']}）")
    order = sorted(((k, v) for k, v in members.items() if not k.startswith('_')),
                   key=lambda kv: -kv[1]['net_cny'])
    for name, m in order:
        print(f"{name}: 净额 ¥{m['net_cny']:,.2f}（占总净值 {m['share_pct']}% · "
              f"资产 {m['assets_cny']:,.2f} − 负债 {m['liabilities_cny']:,.2f}）· {m['cells']} 个格子")
        for cat, v in sorted(m['categories'].items(), key=lambda kv: -kv[1]):
            print(f'    {cat}: ¥{v:,.2f}')
        for cur, v in m['foreign'].items():
            extra = ''
            if 'foreign_cny' in m:
                extra = "（折人民币计入下方折算净额）"
            print(f'    外币（{cur}）: {v:,.2f}{extra}')
        if 'net_total_cny' in m:
            print(f'    折算后净额：¥{m["net_total_cny"]:,.2f}')
        if args.detail:
            for d in m['detail']:
                stale = ''
                try:
                    days = (today - date.fromisoformat(d['date'])).days
                    if days > args.stale_days:
                        stale = f' · 久未更新 {days} 天'
                except ValueError:
                    pass
                print(f"      - {d['name']}（{d['category']}）{d['currency']} {d['amount']:,.2f} · {d['date']}{stale}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
