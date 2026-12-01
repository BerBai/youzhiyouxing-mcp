#!/usr/bin/env python3
"""对账差额标注：本地标注文件 data/audit_notes.json（不入库）。

有些缴存类分段差额是已知的（结息、未单独记账的入账等），逐次对账
重复报只会淹没真信号。标注按 (账户 id, 日期, 差额) 三元组匹配，
状态两类：
  acknowledged  已知、待认领/待解释——对账单列展示，不计硬信号
  explained     已确认来历——同上，reason 写明来历

文件格式：
{"notes": [{"account": "123456", "date": "2026-01-01", "diff": 12.34,
            "status": "acknowledged", "reason": "……"}]}

用 scripts/abook_notes.py 管理（list / add）。
"""
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
NOTES_PATH = _ROOT / 'data' / 'audit_notes.json'
EPS = 0.005


def load_notes(path=None):
    p = Path(path) if path else NOTES_PATH
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return []
    return data.get('notes', []) if isinstance(data, dict) else []


def save_notes(notes, path=None):
    p = Path(path) if path else NOTES_PATH
    p.write_text(json.dumps({'notes': notes}, ensure_ascii=False, indent=1),
                 encoding='utf-8')


def find_note(notes, aid, date, diff):
    """按三元组找标注；差额容差 EPS。找不到返回 None。"""
    for n in notes:
        try:
            if str(n.get('account')) == str(aid) and n.get('date') == date \
                    and abs(float(n.get('diff')) - float(diff)) <= EPS:
                return n
        except (TypeError, ValueError):
            continue
    return None


def is_noted(notes, aid, date, diff):
    return find_note(notes, aid, date, diff) is not None
