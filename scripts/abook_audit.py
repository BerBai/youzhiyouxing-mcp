#!/usr/bin/env python3
"""有知有行对账：只读校验，硬信号与参考信息分开报。

重放模型（已按真实数据校准）：记录按页面流顺序（新→旧）取回，逆序即
创建时间顺序；同日多笔的先后以此为准。「金额更新」快照是时点余额锚点：
- 单金额快照行 (日期, 币种, 金额)；
- 多渠道快照行 (日期, 渠道, 金额, ..., 币种, 总额)，总额在末位；
- 投入/转出行金额在末位、自带符号。
快照与重放累计之差：对投资账户是未单独记账的盈亏/估值变动（参考信息）；
对缴存类账户（公积金、医保）没有市场盈亏，差额即疑似漏记（硬信号）。

校验项：
1. 关联格交叉核对（硬）：已登记映射的账户，重放余额应与盘点格子一致。
2. 缴存类分段校验（硬）：每个快照分段的差额逐个列出。
3. 全部账户重放一览（参考）：余额、快照调整净额、未识别行。
4. 久未更新清单（参考）：超过 --days 天没动的盘点格子与投资账户。

用法（用项目 .venv 的 python 跑）：
  abook_audit.py [--days 45]

退出码：0 = 硬信号全部通过；1 = 有硬不一致；2 = 读取失败。
只读操作，不写任何数据。
"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

import audit_notes
from abook_backup import full_history
from abook_scan import list_account_ids

from yzyx.cli import fetch_inventory
from yzyx.client import Client

EPS = 0.005
CURRENCIES = ('¥', '$', 'HK$')


def _amount(s):
    try:
        return float(str(s).replace(',', '').replace('¥', '').replace('$', ''))
    except (TypeError, ValueError):
        return None


def classify(row):
    """行分类：('flow', 金额) / ('snapshot', 总额) / ('unknown', None)。"""
    if not row:
        return 'unknown', None
    amt = _amount(row[-1])
    if amt is None:
        return 'unknown', None
    if any('投入' in x or '转出' in x for x in row):
        return 'flow', amt
    if len(row) == 3 or any(x in CURRENCIES for x in row):
        return 'snapshot', amt
    return 'unknown', None


def replay(stream_rows):
    """stream_rows 为页面流顺序（新→旧）；逆序重放。

    返回 (final, diffs, unknowns)：diffs = [(date, diff)] 为每个快照处
    快照值与累计值之差（首个快照是开户锚点，其差额不计）；unknowns 为
    未识别行样本。
    """
    running = 0.0
    diffs = []
    unknowns = []
    seen_snapshot = False
    for row in reversed([tuple(r) for r in stream_rows]):
        kind, amt = classify(row)
        if kind == 'flow':
            running += amt
        elif kind == 'snapshot':
            if seen_snapshot and abs(amt - running) > EPS:
                diffs.append((row[0], round(amt - running, 2)))
            running = amt
            seen_snapshot = True
        elif len(unknowns) < 3:
            unknowns.append(row)
    return round(running, 2), diffs, unknowns


async def collect_histories(account_ids):
    sem = asyncio.Semaphore(2)
    return await asyncio.gather(*(full_history(Client, aid, sem) for aid in account_ids))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=45)
    args = ap.parse_args()
    today = date.today()

    client = Client()
    try:
        inventory = fetch_inventory(client)
        account_ids = asyncio.run(list_account_ids(client))
    finally:
        client.close()
    histories = dict(asyncio.run(collect_histories(account_ids)))

    names, kinds, links = {}, {}, {}
    map_path = _ROOT / 'data' / 'account_map.json'
    if map_path.exists():
        try:
            m = json.loads(map_path.read_text(encoding='utf-8'))
            for aid, e in m.get('accounts', {}).items():
                names[aid] = e.get('name')
                kinds[aid] = e.get('kind')
                if e.get('cell_id'):
                    links[aid] = str(e['cell_id'])
        except (json.JSONDecodeError, OSError):
            pass
    cell_amount = {a['cid']: a for a in inventory['accounts']}

    results = {}
    read_errors = 0
    for aid in account_ids:
        recs = histories.get(aid)
        if not isinstance(recs, list):
            read_errors += 1
            continue
        results[aid] = (len(recs), *replay(recs))

    hard = 0
    print('== 关联格交叉核对（记账重放 vs 资产盘点） ==')
    for aid, cid in links.items():
        cell = cell_amount.get(cid)
        if cell is None or aid not in results:
            continue
        final = results[aid][1]
        cell_amt = _amount(cell['amount'])
        diff = round(final - cell_amt, 2) if cell_amt is not None else None
        ok = diff is not None and abs(diff) <= EPS
        hard += 0 if ok else 1
        print(f"  [{names.get(aid) or aid}] 记账 {final} vs 盘点 {cell['amount']} · "
              f"{'一致' if ok else f'差 {diff}'}")

    print('== 缴存类账户分段校验（差额 = 疑似漏记） ==')
    notes = audit_notes.load_notes()
    noted = 0
    contrib = [aid for aid in account_ids if kinds.get(aid) == 'contribution']
    if not contrib:
        print('  （账户映射里没有缴存类账户）')
    for aid in contrib:
        if aid not in results:
            print(f'  [{names.get(aid) or aid}] 读取失败')
            hard += 1
            continue
        _, final, diffs, _ = results[aid]
        fresh = []
        for d, df in diffs:
            note = audit_notes.find_note(notes, aid, d, df)
            if note:
                noted += 1
                print(f"  [{names.get(aid) or aid}] {d} 快照差额 {df} · 已标注"
                      f"（{note.get('status')}：{note.get('reason')}）")
            else:
                fresh.append((d, df))
        if fresh:
            hard += len(fresh)
            for d, df in fresh:
                print(f'  [{names.get(aid) or aid}] {d} 快照差额 {df}')
        elif not diffs:
            print(f'  [{names.get(aid) or aid}] 全部分段一致 · 余额 {final}')

    print('== 全部账户重放一览 ==')
    for aid in account_ids:
        label = names.get(aid) or aid
        if aid not in results:
            print(f'  [{label}] 读取失败: {histories.get(aid)}')
            continue
        n, final, diffs, unknowns = results[aid]
        adj = round(sum(df for _, df in diffs), 2)
        extra = f' · 快照调整净额 {adj}' if diffs else ''
        if unknowns:
            extra += f' · 未识别行 {len(unknowns)} 例: {unknowns[0]}'
        print(f'  [{label}] {n} 条 · 重放余额 {final}{extra}')

    print(f'== 久未更新（>{args.days} 天） ==')
    stale = []
    for a in inventory['accounts']:
        if a.get('date'):
            d = date.fromisoformat(a['date'])
            if (today - d).days > args.days:
                stale.append(((today - d).days, f"盘点 {a['name']}", a['amount'], a['date']))
    for aid in account_ids:
        recs = histories.get(aid)
        if isinstance(recs, list) and recs:
            last = max(r[0] for r in recs if r)
            d = date.fromisoformat(last)
            if (today - d).days > args.days:
                stale.append(((today - d).days, f"记账 {names.get(aid) or aid}",
                               str(results.get(aid, ('', ''))[1]), last))
    for days, label, amt, last in sorted(stale, reverse=True):
        print(f'  {label} · {amt} · 最后更新 {last}（{days} 天前）')
    if not stale:
        print('  无')

    if read_errors:
        print(f'结论: {read_errors} 个账户读取失败')
        return 2
    print(f"结论: {'发现 ' + str(hard) + ' 处硬不一致' if hard else '硬信号全部通过'}"
          f"{f'（另有 {noted} 处差额已标注，不计硬信号）' if noted else ''}")
    return 1 if hard else 0


if __name__ == '__main__':
    sys.exit(main())
