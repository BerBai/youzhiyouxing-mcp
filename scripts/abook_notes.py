#!/usr/bin/env python3
"""对账差额标注管理：list 看全部标注，add 加一条。

用法（用项目 .venv 的 python 跑）：
  abook_notes.py list
  abook_notes.py add --account 123456 --date 2026-01-01 --diff 12.34 \
      --reason "年结息" --status explained

status：acknowledged（已知待认领，默认）/ explained（已确认来历）。
标注只影响对账与巡检的报告口径，不改任何账目数据。
"""
import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))

import audit_notes


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    p = sub.add_parser('add')
    p.add_argument('--account', required=True)
    p.add_argument('--date', required=True)
    p.add_argument('--diff', required=True, type=float)
    p.add_argument('--reason', required=True)
    p.add_argument('--status', default='acknowledged',
                   choices=('acknowledged', 'explained'))
    args = ap.parse_args()

    notes = audit_notes.load_notes()
    if args.cmd == 'list':
        if not notes:
            print('（暂无标注）')
            return 0
        for n in notes:
            print(f"  {n.get('account')} {n.get('date')} {float(n.get('diff')):+,.2f}"
                  f" [{n.get('status')}] {n.get('reason')}")
        return 0

    if audit_notes.find_note(notes, args.account, args.date, args.diff):
        print('ERROR: 该差额已有标注，未重复添加')
        return 1
    notes.append({'account': args.account, 'date': args.date,
                  'diff': args.diff, 'status': args.status,
                  'reason': args.reason})
    audit_notes.save_notes(notes)
    print(f'已标注: {args.account} {args.date} {args.diff:+,.2f} '
          f'[{args.status}] {args.reason}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
