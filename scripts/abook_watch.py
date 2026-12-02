#!/usr/bin/env python3
"""有知有行异常巡检：只报告「新出现」的异常信号。

信号三类（口径与 abook_audit 一致）：
  mismatch  关联盘点格子的重放余额与盘点金额不一致
  diff      缴存类账户的快照分段差额（疑似结息/未记账入账）
  stale     盘点格子超过阈值天数未更新（首次跨过阈值时报一次）

状态保存在 data/watch_state.json（本地，不入库）：首次运行只建立
基线、不告警；之后仅报告基线之外的新信号，并滚动更新基线。

用法（用项目 .venv 的 python 跑）：
  abook_watch.py [--stale-days 60]
  abook_watch.py --from-backup backups/xxx.json   # 离线自检

输出：BASELINE <n> / NEW <k> + 逐条 / NO_CHANGE / ERROR ...（退出码 2）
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
from abook_audit import replay

STATE_PATH = _ROOT / 'data' / 'watch_state.json'
EPS = 0.005


def compute_signals(inventory_accounts, histories, account_map, stale_days, today,
                    notes=None):
    """返回信号 dict: key -> 人类可读描述（纯函数，可离线测）。

    notes 为对账标注（audit_notes.load_notes()）：已标注的缴存差额
    不再产生 diff 信号。
    """
    signals = {}
    inv_by_cid = {a['cid']: a for a in inventory_accounts}
    for aid, entry in account_map.get('accounts', {}).items():
        cid = entry.get('cell_id')
        recs = histories.get(aid)
        if not cid or recs is None or cid not in inv_by_cid:
            continue
        final, diffs, _u = replay([tuple(r) for r in recs])
        inv_amt = float(inv_by_cid[cid]['amount'].replace(',', ''))
        if abs(final - inv_amt) > EPS:
            signals[f'mismatch:{aid}'] = (
                f"关联格不一致 {entry.get('name') or aid}：重放 {final:,.2f} ≠ 盘点 {inv_amt:,.2f}")
        if entry.get('kind') == 'contribution':
            for d_date, d in diffs:
                if abs(d) >= 0.01 and not audit_notes.is_noted(
                        notes or [], aid, d_date, d):
                    signals[f'diff:{aid}:{d_date}:{d:+.2f}'] = (
                        f"缴存分段差额 {entry.get('name') or aid} {d_date} {d:+,.2f}")
    for a in inventory_accounts:
        try:
            days = (today - date.fromisoformat(a['date'])).days
        except (ValueError, KeyError):
            continue
        if days > stale_days:
            signals[f"stale:{a['cid']}"] = (
                f"久未更新 {a['name']}：{days} 天（{a['date']}，金额 {a['amount']}）")
    return signals


def load_map():
    p = _ROOT / 'data' / 'account_map.json'
    if p.exists():
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            pass
    return {'accounts': {}}


async def fetch_live():
    from abook_backup import full_history
    from abook_scan import list_account_ids

    from yzyx.cli import fetch_inventory
    from yzyx.client import Client
    client = Client()
    try:
        inv = fetch_inventory(client)
        ids = await list_account_ids(client)
    finally:
        client.close()
    sem = asyncio.Semaphore(2)
    results = await asyncio.gather(*[full_history(Client, a, sem) for a in ids])
    histories = {aid: recs for aid, recs in results if isinstance(recs, list)}
    return inv['accounts'], histories


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--stale-days', type=int, default=60)
    ap.add_argument('--from-backup')
    ap.add_argument('--json', action='store_true', help='JSON 输出（MCP 桥用）')
    ap.add_argument('--read-only', action='store_true',
                    help='只读模式：不写状态文件、不种基线，只报告当前信号与（已有基线时的）新信号')
    args = ap.parse_args()

    try:
        if args.from_backup:
            data = json.loads(Path(args.from_backup).read_text(encoding='utf-8'))
            inv_accounts = data['inventory']['accounts']
            histories = {aid: a['records'] for aid, a in data['accounts'].items()
                         if isinstance(a.get('records'), list)}
            today = date.fromisoformat(data['overview']['updated_at'][:10]) \
                if data.get('overview', {}).get('updated_at') else date.today()
        else:
            inv_accounts, histories = asyncio.run(fetch_live())
            today = date.today()
    except Exception as e:  # noqa: BLE001 — 巡检失败要显式报错（含 Cookie 失效）
        if args.json:
            print(json.dumps({'error': 'fetch_failed',
                              'message': f'{type(e).__name__}: {str(e)[:200]}'},
                             ensure_ascii=False))
        else:
            print(f'ERROR {type(e).__name__}: {str(e)[:200]}')
        return 2

    signals = compute_signals(inv_accounts, histories, load_map(), args.stale_days,
                              today, notes=audit_notes.load_notes())
    state = None
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            state = None
    if args.read_only:
        seen = set(state.get('seen', [])) if state else None
        new_keys = sorted(set(signals) - seen) if seen is not None else None
        if args.json:
            print(json.dumps({
                'read_only': True, 'baseline_exists': state is not None,
                'signals': [{'key': k, 'text': signals[k]} for k in sorted(signals)],
                'new': ([{'key': k, 'text': signals[k]} for k in new_keys]
                        if new_keys is not None else None),
            }, ensure_ascii=False, indent=1))
        else:
            print(f'READ_ONLY 当前信号 {len(signals)}'
                  + (f'，其中新信号 {len(new_keys)}' if new_keys is not None
                     else '，无基线可比'))
            for k in new_keys or []:
                print(f'  NEW {signals[k]}')
        return 0
    if state is None:
        STATE_PATH.write_text(json.dumps(
            {'seen': sorted(signals), 'updated_at': date.today().isoformat()},
            ensure_ascii=False, indent=1), encoding='utf-8')
        if args.json:
            print(json.dumps({'baseline_created': True, 'count': len(signals)},
                             ensure_ascii=False))
        else:
            print(f'BASELINE {len(signals)} signals recorded')
        return 0
    seen = set(state.get('seen', []))
    new_keys = sorted(set(signals) - seen)
    resolved = sorted(seen - set(signals))
    STATE_PATH.write_text(json.dumps(
        {'seen': sorted(signals), 'updated_at': date.today().isoformat()},
        ensure_ascii=False, indent=1), encoding='utf-8')
    if args.json:
        print(json.dumps({
            'baseline_created': False,
            'new': [{'key': k, 'text': signals[k]} for k in new_keys],
            'known_count': len(signals), 'resolved': resolved,
        }, ensure_ascii=False, indent=1))
        return 0
    if not new_keys:
        print(f'NO_CHANGE（已知信号 {len(signals)}，已消解 {len(resolved)}）')
        return 0
    print(f'NEW {len(new_keys)}')
    for k in new_keys:
        print(f'  {signals[k]}')
    if resolved:
        print(f'（另有 {len(resolved)} 个旧信号已消解）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
