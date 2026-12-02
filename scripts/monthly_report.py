#!/usr/bin/env python3
"""有知有行：月度财务简报。

把已有原料拼成一页 Markdown 简报（默认上个月）：
- 归因（abook_attribution.attribute）：本月总资产变化拆成
  净流入 + 快照调整 + 期初项，并校验恒等式 Δ = 三者之和；
- 趋势（abook_trend.trend）：截至目标月的近 N 个月月末余额序列；
- 绩效（abook_performance.performance）：本月变动最大的几个账户的
  全期 XIRR / TWR / 累计收益（原料口径，非单月绩效）；
- 预算（cashflow.fetch_year）：目标年的年度预算与构成；预算追踪
  只在目标月为当前月时才有（站点只渲染当前年当前月）；
- 巡检（abook_watch.compute_signals）：纯函数现算信号，只读本地
  状态文件区分新/已知信号，绝不写状态、不种基线。

用法（用项目 .venv 的 python 跑）：
  monthly_report.py [--month 2026-11] [--json]
  monthly_report.py --month 2026-11 --from-backup backups/xxx.json

口径：投资记账账户合计，多币种按账面数值直接相加，未折算（与
abook_trend / abook_attribution 一致）。--from-backup 离线模式下
无预算段（备份不含现金流页数据），简报中会注明。
"""
import argparse
import asyncio
import calendar
import json
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

import audit_notes
from abook_attribution import attribute, load_map_kinds
from abook_performance import performance
from abook_trend import trend
from abook_watch import STATE_PATH, compute_signals, load_map

EPS = 0.005


def month_window(month):
    """'YYYY-MM' -> (上月末 ISO, 本月末 ISO, 本月末 date)。"""
    y, m = int(month[:4]), int(month[5:7])
    end = date(y, m, calendar.monthrange(y, m)[1])
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    prev_end = date(py, pm, calendar.monthrange(py, pm)[1])
    return prev_end.isoformat(), end.isoformat(), end


def prev_month(today=None):
    today = today or date.today()
    y, m = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return f'{y:04d}-{m:02d}'


def build_report(accounts, inv_accounts, month, names=None, kinds=None,
                 cashflow_rep=None, cashflow_note=None, trend_months=6,
                 state_seen=None, today=None):
    """纯聚合：accounts={aid: stream_rows}，返回简报 dict。"""
    names = names or {}
    kinds = kinds or {}
    date_from, date_to, month_end = month_window(month)

    rows = []
    for aid, recs in accounts.items():
        r = attribute(recs, date_from, date_to)
        r['account'] = aid
        r['name'] = names.get(aid) or aid
        r['kind'] = kinds.get(aid) or 'investment'
        rows.append(r)
    rows.sort(key=lambda r: -abs(r['delta']))
    tot = {k: round(sum(r[k] for r in rows), 2)
           for k in ('start', 'end', 'delta', 'flows', 'adjust', 'opening')}
    identity_ok = abs(tot['delta'] - (tot['flows'] + tot['adjust'] + tot['opening'])) < 0.02

    series = trend(accounts, trend_months, today=month_end)

    perf = []
    for r in rows:
        if len(perf) >= 8:
            break
        if r['delta'] == 0 and r['flows'] == 0 and r['adjust'] == 0:
            continue
        p = performance(accounts[r['account']])
        perf.append({'name': r['name'], 'account': r['account'],
                     'month_delta': r['delta'], 'balance': p['balance'],
                     'xirr_pct': p['xirr_pct'], 'twr_pct': p['twr_pct'],
                     'profit': p['profit']})

    signals = {}
    if inv_accounts is not None:
        signals = compute_signals(inv_accounts, accounts, load_map(), 60,
                                  month_end, notes=audit_notes.load_notes())
    seen = set(state_seen or [])
    sig_list = [{'key': k, 'text': v, 'is_new': (k not in seen) if state_seen is not None else None}
                for k, v in sorted(signals.items())]

    return {
        'month': month, 'period': [date_from, date_to],
        'total': tot, 'identity_ok': identity_ok,
        'accounts': [r for r in rows
                     if r['delta'] or r['flows'] or r['adjust'] or r['opening']],
        'trend': series, 'performance_top': perf,
        'cashflow': cashflow_rep, 'cashflow_note': cashflow_note,
        'signals': sig_list,
        'signals_state_known': state_seen is not None,
    }


def _fmt(v):
    return f'{v:+,.2f}'


def render_markdown(rep):
    t = rep['total']
    lines = [f"# 月度财务简报 · {rep['month']}", '']
    lines.append(f"区间：{rep['period'][0]} 之后 ~ {rep['period'][1]}（含）· 投资记账口径，多币种未折算")
    lines.append('')
    lines.append('## 总资产变化')
    lines.append(f"- 余额：{t['start']:,.2f} → {t['end']:,.2f}（Δ {_fmt(t['delta'])}）")
    lines.append(f"- 拆解：净流入 {_fmt(t['flows'])} + 快照调整 {_fmt(t['adjust'])}"
                 + (f" + 期初项 {_fmt(t['opening'])}" if t['opening'] else ''))
    lines.append(f"- 恒等式校验：{'成立' if rep['identity_ok'] else '不成立（口径异常，需排查）'}"
                 f"（Δ 应等于净流入+快照调整+期初项）")
    lines.append('')
    lines.append('## 主要账户变动（按 |Δ| 排序）')
    if rep['accounts']:
        for r in rep['accounts'][:10]:
            lines.append(f"- {r['name']}：{r['start']:,.2f} → {r['end']:,.2f}（Δ {_fmt(r['delta'])}）"
                         f" = 流入 {_fmt(r['flows'])} + 调整 {_fmt(r['adjust'])}"
                         + (f" + 期初 {_fmt(r['opening'])}" if r['opening'] else ''))
    else:
        lines.append('- 本月无变动')
    lines.append('')
    lines.append('## 近月趋势（月末余额 · 净流入 · 快照调整）')
    for r in rep['trend']:
        lines.append(f"- {r['month']}：{r['end_balance']:,.2f} · {_fmt(r['flows'])} · {_fmt(r['adjust'])}")
    lines.append('')
    lines.append('## 绩效参考（变动最大账户，全期口径）')
    if rep['performance_top']:
        for p in rep['performance_top']:
            xi = f"{p['xirr_pct']:+.2f}%" if p['xirr_pct'] is not None else '无解/数据不足'
            tw = f"{p['twr_pct']:+.2f}%" if p['twr_pct'] is not None else '—'
            lines.append(f"- {p['name']}：余额 {p['balance']:,.2f} · 累计收益 {_fmt(p['profit'])}"
                         f" · XIRR {xi} · TWR {tw}")
    else:
        lines.append('- 无')
    lines.append('')
    lines.append('## 预算执行')
    cf = rep['cashflow']
    if cf and cf.get('summary', {}).get('income') is not None:
        s = cf['summary']
        lines.append(f"- {s['year']} 年预算：收入 {s['income']:,.0f} · 支出 {s['expense']:,.0f}"
                     f" · 结余 {s['surplus']:,.0f} · 储蓄率 {s['savings_rate']}%")
        for i in cf.get('expense_items', []):
            lines.append(f"- 支出项 {i['name']}：{i['amount']:,.0f} 元/{i['freq']}（年化 {i['annual']:,.0f}）")
        if cf.get('tracking'):
            lines.append(f"- 当月追踪（{cf['tracking'][0]['month']} 月）：")
            for tr in cf['tracking']:
                lines.append(f"  - {tr['name']}：已支出 {tr['spent']:,.2f} / 预算 {tr['budget']:,.2f}"
                             f"（剩余 {tr['remaining']:,.2f}）")
        else:
            lines.append('- （预算追踪站点只提供当前月，目标月非当前月时不提供）')
    else:
        lines.append(f"- {rep['cashflow_note'] or '该年暂无预算记录'}")
    lines.append('')
    lines.append('## 异常信号')
    if rep['signals']:
        for s in rep['signals']:
            tag = ''
            if rep['signals_state_known']:
                tag = '（新）' if s['is_new'] else '（已知）'
            lines.append(f"- {s['text']}{tag}")
    else:
        lines.append('- 无异常信号')
    return '\n'.join(lines)


def _read_state_seen():
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding='utf-8')).get('seen', [])
        except (json.JSONDecodeError, OSError):
            return None
    return None


def _fetch_cashflow(month):
    """目标年的预算报表；失败返回 (None, 说明)。"""
    try:
        from cashflow import _page_text, fetch_year

        from yzyx.client import Client
        client = Client()
        try:
            main_text = _page_text(client, '/cashflow')
            import re
            m = re.search(r'(\d{4})年', main_text)
            current_year = m.group(1) if m else str(date.today().year)
            year = month[:4]
            return fetch_year(client, year, main_text if year == current_year else None), None
        finally:
            client.close()
    except Exception as e:  # noqa: BLE001 — 预算段失败不拖垮整份简报
        return None, f'预算段读取失败：{type(e).__name__}: {str(e)[:120]}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--month', default=None, help='YYYY-MM，默认上个月')
    ap.add_argument('--trend-months', type=int, default=6)
    ap.add_argument('--from-backup', help='离线模式：分析指定备份 JSON，不连服务器')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    month = args.month or prev_month()

    if args.from_backup:
        data = json.loads(Path(args.from_backup).read_text(encoding='utf-8'))
        accounts = {aid: a['records'] for aid, a in data['accounts'].items()
                    if isinstance(a.get('records'), list)}
        names = {aid: a.get('name') for aid, a in data['accounts'].items()}
        inv_accounts = data.get('inventory', {}).get('accounts')
        cashflow_rep, cashflow_note = None, '离线备份模式不含现金流预算数据，预算段跳过'
    else:
        from abook_watch import fetch_live
        inv_accounts, accounts = asyncio.run(fetch_live())
        names = {}
        cashflow_rep, cashflow_note = _fetch_cashflow(month)
    kinds, map_names = load_map_kinds()
    names.update({k: v for k, v in map_names.items() if v})

    rep = build_report(accounts, inv_accounts, month, names=names, kinds=kinds,
                       cashflow_rep=cashflow_rep, cashflow_note=cashflow_note,
                       trend_months=args.trend_months,
                       state_seen=_read_state_seen())
    rep['markdown'] = render_markdown(rep)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print(rep['markdown'])
    return 0 if rep['identity_ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
