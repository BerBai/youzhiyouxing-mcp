#!/usr/bin/env python3
"""有知有行：全局记录搜索（跨全部投资账户 + 盘点格子最近记录）。

数据源为全量备份文件（默认取 backups/ 下最新一份；备份之外的新记录
需要先跑 abook_backup.py 刷新）。纯本地检索，不连网。

用法（用项目 .venv 的 python 跑）：
  abook_search.py 关键词 [--amount 100] [--from 2026-01-01] [--to 2026-12-31]
                  [--type 投入|转出|快照] [--from-backup <file>] [--json]

关键词匹配记录行任意字段（渠道/备注/类型）；--amount 按绝对值精确匹配
行末金额；--type 按行内标签粗分：含「投入」→投入、含「转出」→转出、
其余有金额的→快照。
"""
import argparse
import glob
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_audit import _amount


def latest_backup():
    files = sorted(glob.glob(str(_ROOT / 'backups' / 'yzyx-backup-*.json')))
    return files[-1] if files else None


def row_type(row):
    if any('投入' in x for x in row):
        return '投入'
    if any('转出' in x for x in row):
        return '转出'
    return '快照'


def search(data, query='', amount=None, date_from=None, date_to=None,
           rtype=None):
    """在备份数据里检索，返回命中列表（纯函数，可测）。"""
    hits = []
    for aid, acct in (data.get('accounts') or {}).items():
        name = acct.get('name') or aid
        for row in acct.get('records') or []:
            if not row:
                continue
            date = row[0]
            if date_from and date < date_from:
                continue
            if date_to and date > date_to:
                continue
            amt = _amount(row[-1])
            if amount is not None and (amt is None or abs(abs(amt) - amount) > 0.005):
                continue
            t = row_type(row)
            if rtype and t != rtype:
                continue
            if query and not any(query in str(x) for x in row):
                continue
            hits.append({'source': '投资记账', 'account_id': aid,
                         'account': name, 'date': date, 'type': t,
                         'amount': amt, 'row': list(row)})
    for cid, cell in (data.get('cells') or {}).items():
        for rec in cell.get('recent_records') or []:
            date = rec.get('date', '')
            if date_from and date < date_from:
                continue
            if date_to and date > date_to:
                continue
            amt = _amount(rec.get('amount'))
            if amount is not None and (amt is None or abs(abs(amt) - amount) > 0.005):
                continue
            if rtype and rtype != '快照':
                continue
            comment = rec.get('comment', '')
            if query and query not in comment:
                continue
            hits.append({'source': '资产盘点(最近记录)', 'account_id': cid,
                         'account': cid, 'date': date, 'type': '快照',
                         'amount': amt,
                         'row': [date, comment, rec.get('amount', '')]})
    hits.sort(key=lambda h: h['date'], reverse=True)
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('query', nargs='?', default='')
    ap.add_argument('--amount', type=float, default=None)
    ap.add_argument('--from', dest='date_from', default=None)
    ap.add_argument('--to', dest='date_to', default=None)
    ap.add_argument('--type', dest='rtype', default=None,
                    choices=['投入', '转出', '快照'])
    ap.add_argument('--from-backup', default=None)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    path = args.from_backup or latest_backup()
    if not path:
        print('ERROR: 没有备份文件，先跑 abook_backup.py')
        return 2
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    hits = search(data, args.query, args.amount, args.date_from,
                  args.date_to, args.rtype)
    if args.json:
        print(json.dumps({'backup': Path(path).name, 'count': len(hits),
                          'hits': hits}, ensure_ascii=False, indent=1))
        return 0
    print(f'数据源: {Path(path).name} · 命中 {len(hits)} 条')
    for h in hits[:100]:
        print(f"{h['date']} · {h['account']} · {h['type']} · "
              f"{h['amount']:,.2f}" if h['amount'] is not None else
              f"{h['date']} · {h['account']} · {h['type']}")
        print(f"    {' · '.join(str(x) for x in h['row'][1:])}")
    if len(hits) > 100:
        print(f'…… 其余 {len(hits) - 100} 条省略（加过滤条件或用 --json）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
