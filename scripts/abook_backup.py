#!/usr/bin/env python3
"""有知有行全量备份：把总览、资产盘点（含每格最近记录）、投资记账分组与
全部账户的完整历史记录导出为一个 JSON 文件。

用法（用项目 .venv 的 python 跑）：
  abook_backup.py [--out backups/]

输出：<out>/yzyx-backup-YYYYMMDD-HHMMSS.json
备份含完整财务数据，backups/ 已 gitignore，不要提交、不要外传。
只读操作，不写任何数据。
"""
import argparse
import asyncio
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_record import _connect, _drain, _raw_rows, _rows_from
from abook_scan import list_account_ids

from yzyx import parsers
from yzyx.cli import fetch_inventory
from yzyx.client import Client


async def full_history(client_factory, aid, sem, max_pages=80):
    async with sem:
        client = client_factory()
        try:
            ws, ctopic, send, wait_reply, child_reply = await _connect(client, aid)
            msgs = [child_reply]
            try:
                await _drain(ws, ctopic, msgs, lambda m: len(_rows_from(m)) > 0)
                prev = -1
                for _ in range(max_pages):
                    rows = _rows_from(msgs)
                    if len(rows) == prev:
                        break
                    prev = len(rows)
                    # 翻页间隔加随机抖动，避免机器匀速请求曲线（收敛项）
                    await asyncio.sleep(random.uniform(0.3, 0.9))
                    r = await send(ctopic, 'event', {'type': 'click', 'event': 'more_records', 'value': {}})
                    try:
                        rep = await wait_reply(ctopic, r)
                        msgs.append(rep)
                    except TimeoutError:
                        break
                    await _drain(ws, ctopic, msgs, lambda m, b=prev: len(_rows_from(m)) > b,
                                 quiet=0.4, cap=4.0)
                # 保持页面流顺序（新→旧），同日多笔的先后关系不丢失
                return aid, [list(r) for r in _raw_rows(msgs)]
            finally:
                await ws.close()
        except Exception as e:  # noqa: BLE001 — 单账户失败不拖垮整份备份，记为错误条目
            return aid, {'error': f'{type(e).__name__}: {str(e)[:120]}'}
        finally:
            client.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(_ROOT / 'backups'))
    args = ap.parse_args()

    client = Client()
    try:
        overview = parsers.parse_overview(client.get_html('/dashboard'))
        inventory = fetch_inventory(client)
        groups = parsers.parse_abooks(client.get_html('/abooks'))
        # 每格最近记录（页面渲染范围）：3 路并发（已收敛）
        cids = [a['cid'] for a in inventory['accounts']]

        def cell_detail(cid):
            try:
                return cid, parsers.parse_cell(client.get_html(f'/balance/inventory?cid={cid}'))
            except Exception as e:  # noqa: BLE001
                return cid, {'error': str(e)[:120]}

        with ThreadPoolExecutor(max_workers=3) as ex:
            cells = dict(ex.map(cell_detail, cids))
        account_ids = asyncio.run(list_account_ids(client))
    finally:
        client.close()

    names = {}
    map_path = _ROOT / 'data' / 'account_map.json'
    if map_path.exists():
        try:
            m = json.loads(map_path.read_text(encoding='utf-8'))
            names = {aid: e.get('name') for aid, e in m.get('accounts', {}).items()}
        except (json.JSONDecodeError, OSError):
            pass

    sem = asyncio.Semaphore(2)

    async def collect():
        return await asyncio.gather(*(full_history(Client, aid, sem) for aid in account_ids))

    histories = asyncio.run(collect())
    accounts = {}
    total_records = 0
    for aid, recs in histories:
        entry = {'name': names.get(aid), 'records': recs}
        accounts[aid] = entry
        if isinstance(recs, list):
            total_records += len(recs)

    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    data = {
        'meta': {
            'tool': 'yzyx abook_backup',
            'exported_at': datetime.now().isoformat(timespec='seconds'),
            'inventory_cells': len(inventory['accounts']),
            'abooks_accounts': len(accounts),
            'abooks_records': total_records,
            'note': '盘点每格的记录为页面渲染的最近记录；投资记账为完整历史，按页面顺序（新→旧）保存。',
        },
        'overview': overview,
        'inventory': inventory,
        'cells': cells,
        'groups': groups,
        'accounts': accounts,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f'yzyx-backup-{stamp}.json'
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'backup written: {path}')
    print(f"cells: {len(cells)} | abooks accounts: {len(accounts)} | abooks records: {total_records} "
          f"| size: {path.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == '__main__':
    sys.exit(main())
