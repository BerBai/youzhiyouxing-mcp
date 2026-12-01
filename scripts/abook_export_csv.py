#!/usr/bin/env python3
"""有知有行投资记账：记录 CSV 导出。

把投资账户的历史记录导出为 CSV（UTF-8 BOM，Excel 可直接打开），
一行一条记录，按页面流顺序（新→旧）或时间顺序。快照行输出其总额
与各渠道金额（渠道列拼接），流水行输出带符号金额。

用法（用项目 .venv 的 python 跑）：
  abook_export_csv.py --all --out exports/
  abook_export_csv.py --name 公积金 --out exports/
  abook_export_csv.py --id 123456 --from-backup backups/xxx.json --out exports/

列：account_id, account_name, date, kind, channel, comment, currency, amount
kind ∈ 投入/转出/金额快照/转入（按原始记录文本归类）。
"""
import argparse
import asyncio
import csv
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_audit import classify

HEADER = ['account_id', 'account_name', 'date', 'kind', 'channel',
          'comment', 'currency', 'amount']


def row_to_csv(aid, name, row):
    """把一条原始记录行转成 CSV dict（纯函数）。"""
    kind, total = classify(row)
    date = row[0] if row else ''
    if kind == 'flow':
        label = next((x for x in row if x in ('投入', '转出', '转入')), '流水')
        # 流水行形态: (日期, 类型, 渠道, 备注?, 币种, 金额)；无渠道账户
        # 没有渠道元素，row[2] 直接是币种
        currency = next((x for x in row if x in ('¥', '$', 'HK$')), '')
        channel = '' if (len(row) > 2 and row[2] == currency) else (row[2] if len(row) > 2 else '')
        comment = ''
        if len(row) >= 6:
            comment = row[3] if row[3] != currency else ''
        return {'account_id': aid, 'account_name': name or '', 'date': date,
                'kind': label, 'channel': channel, 'comment': comment,
                'currency': currency, 'amount': f'{total:.2f}'}
    # 快照行: (日期, 渠道, 金额, ..., 币种, 总额) 或 (日期, 币种, 金额)
    currency = next((x for x in row if x in ('¥', '$', 'HK$')), '')
    parts = []
    if len(row) >= 5:
        channels = row[1:-2:2]
        amounts = row[2:-1:2]
        parts = [f'{c}:{a}' for c, a in zip(channels, amounts)]
    return {'account_id': aid, 'account_name': name or '', 'date': date,
            'kind': '金额快照', 'channel': '; '.join(parts), 'comment': '',
            'currency': currency, 'amount': f'{total:.2f}'}


def write_csv(path, aid, name, records):
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for row in records:
            w.writerow(row_to_csv(aid, name, tuple(row)))
    return len(records)


async def fetch_live(ids):
    from abook_backup import full_history

    from yzyx.client import Client
    sem = asyncio.Semaphore(5)
    results = await asyncio.gather(*[full_history(Client, a, sem) for a in ids])
    return {aid: recs for aid, recs in results if isinstance(recs, list)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--id')
    ap.add_argument('--name', help='按本地账户映射解析名称')
    ap.add_argument('--from-backup', help='离线导出指定备份 JSON')
    ap.add_argument('--out', default='exports')
    args = ap.parse_args()

    names = {}
    if args.from_backup:
        data = json.loads(Path(args.from_backup).read_text(encoding='utf-8'))
        accounts = {aid: a['records'] for aid, a in data['accounts'].items()
                    if isinstance(a.get('records'), list)}
        names = {aid: a.get('name') for aid, a in data['accounts'].items()}
    else:
        from abook_account import name_of, resolve_name
        if args.all:
            from abook_scan import list_account_ids

            from yzyx.client import Client

            async def get_ids():
                client = Client()
                try:
                    return await list_account_ids(client)
                finally:
                    client.close()
            ids = asyncio.run(get_ids())
        elif args.name:
            aid, _label = resolve_name(args.name)
            if not aid:
                print(f'ERROR name not in local account map: {args.name}')
                return 1
            ids = [aid]
        elif args.id:
            ids = [args.id]
        else:
            print('ERROR one of --all/--id/--name is required')
            return 1
        accounts = asyncio.run(fetch_live(ids))
        names = {aid: name_of(aid) for aid in ids}

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    for aid, recs in sorted(accounts.items()):
        label = names.get(aid) or aid
        path = out_dir / f'{label}-{aid}.csv'
        n = write_csv(path, aid, names.get(aid), recs)
        total += n
        print(f'{path} · {n} 条')
    print(f'共导出 {len(accounts)} 个账户、{total} 条记录 → {out_dir}/')
    return 0


if __name__ == '__main__':
    sys.exit(main())
