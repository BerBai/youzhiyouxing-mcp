#!/usr/bin/env python3
"""心理账户 <-> 现金流推演（只读，永不写账）。

把 goals_forecast（每个心理账户按目标日达标所需月供）与
cashflow_forecast（逐月现金推演）打通，回答三件事：
  1. 全部有目标日的心理账户所需月供合计，月现金流结余够不够；
  2. 叠加一次性事件（如某月大额支出/首付）与定期月支出（如车贷）
     后，哪月现金最低、会不会断档（月末为负）；
  3. 无目标日/无进度的账户还差多少，单列不混入月供合计。

取数（只读）：
  - 心理账户：/goals（goals_report.parse_goals + goals_forecast.forecast）
  - 现金流预算：cashflow.fetch_year（当前年与起始年）
  - 起始现金：盘点流动资金（仅人民币账户）减负债小计；
    外币账户单列提示、不折算混入（可用 --start-cash 覆盖）
  - 月工资：默认取当前年收入追踪已记录月份的实际月均（比预算
    口径更可信）；无记录时回退预算月收入。--salary 可覆盖。
  - 月支出：默认取起始年预算月支出合计；--monthly-expense 覆盖，
    --alt-monthly-expense 再给一个对照场景（如实际日常口径）。

注意：下一年预算若与当年实际差很多（工资/房租跳变），报告会标出，
推演默认不用它，避免拿未确认的预算当事实。

用法：
  goals_cashflow_forecast.py [--months 15] [--start-month 2027-01]
      [--salary 12000] [--monthly-expense 2100]
      [--alt-monthly-expense 6000] [--start-cash 20000]
      [--event 2027-01=24000] [--event 2027-03=10000]
      [--recurring 2027-04=2500] [--json]
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

import cashflow as cf_mod
from bs4 import BeautifulSoup
from cashflow_forecast import forecast as cf_forecast
from cashflow_forecast import parse_pairs
from goals_forecast import forecast as goal_forecast
from goals_report import parse_goals

from yzyx import parsers
from yzyx.client import Client


def _num(s):
    return float(str(s).replace(',', '')) if s not in (None, '') else None


def monthly_budget(year_rep):
    """预算月口径：月频项合计；年频项单列（不摊进月结余）。"""
    inc_m = sum(i['amount'] for i in year_rep['income_items']
                if i['freq'] == '月')
    exp_m = sum(i['amount'] for i in year_rep['expense_items']
                if i['freq'] == '月')
    inc_y = sum(i['amount'] for i in year_rep['income_items']
                if i['freq'] == '年')
    exp_y = sum(i['amount'] for i in year_rep['expense_items']
                if i['freq'] == '年')
    return {'income_monthly': inc_m, 'expense_monthly': exp_m,
            'income_annual_items': inc_y, 'expense_annual_items': exp_y,
            'surplus_monthly': round(inc_m - exp_m, 2)}


def actual_salary_avg(year_rep):
    """收入追踪已记录月份的月均（实际口径），无记录返回 None。"""
    vals = [r['amounts'][0] for r in year_rep.get('income_tracking', [])
            if r['status'] == 'recorded' and r.get('amounts')]
    if not vals:
        return None, 0
    return round(sum(vals) / len(vals), 2), len(vals)


def summarize_goals(results):
    dated = [r for r in results if r.get('required_monthly') is not None]
    undated = [r for r in results if r.get('required_monthly') is None]
    return {
        'dated': dated, 'undated': undated,
        'required_monthly_total': round(
            sum(r['required_monthly'] for r in dated), 2),
    }


def build_report(goal_results, budget_now, budget_start, salary,
                 salary_src, expense, alt_expense, start_cash,
                 start_cash_src, fx_note, start_month, months,
                 events, recurring):
    gs = summarize_goals(goal_results)
    scenarios = []
    for label, exp in [('主场景', expense)] + (
            [('对照场景', alt_expense)] if alt_expense is not None else []):
        surplus = round(salary - exp, 2)
        sim = cf_forecast(start_cash, salary, exp, start_month, months,
                          events, recurring)
        scenarios.append({
            'label': label, 'monthly_expense': exp,
            'monthly_surplus': surplus,
            'required_monthly_total': gs['required_monthly_total'],
            'gap_vs_required': round(surplus - gs['required_monthly_total'], 2),
            'coverage_pct': (round(surplus / gs['required_monthly_total'] * 100, 1)
                             if gs['required_monthly_total'] else None),
            'min_point': sim['min_point'],
            'negative_months': sim['negative_months'],
            'final': sim['final'], 'rows': sim['rows'],
        })
    return {
        'dry_run': True, 'writes': [],
        'start_month': start_month, 'months': months,
        'start_cash': start_cash, 'start_cash_src': start_cash_src,
        'fx_note': fx_note,
        'salary': salary, 'salary_src': salary_src,
        'budget_now': budget_now, 'budget_start_year': budget_start,
        'goals': goal_results,
        'required_monthly_total': gs['required_monthly_total'],
        'undated_goals': [r['name'] for r in gs['undated']],
        'events': events, 'recurring': recurring,
        'scenarios': scenarios,
    }


def fmt(v):
    return f'{float(v):,.2f}' if v is not None else '—'


def render(rep):
    lines = ['【心理账户 ↔ 现金流推演】只读推演，未写任何账。', '']
    lines.append(f"起始现金 {fmt(rep['start_cash'])}（{rep['start_cash_src']}）")
    if rep['fx_note']:
        lines.append(f"  注：{rep['fx_note']}")
    lines.append(f"月工资 {fmt(rep['salary'])}（{rep['salary_src']}）")
    b, bs = rep['budget_now'], rep['budget_start_year']
    lines.append(f"预算月口径（当前年）：收入 {fmt(b['income_monthly'])} · "
                 f"支出 {fmt(b['expense_monthly'])} · 结余 "
                 f"{fmt(b['surplus_monthly'])}"
                 + (f"；年频收入项 {fmt(b['income_annual_items'])} 未摊入月结余"
                    if b['income_annual_items'] else ''))
    if bs != b:
        lines.append(f"⚠ 起始年预算与当前年不同：收入 {fmt(bs['income_monthly'])}/月 · "
                     f"支出 {fmt(bs['expense_monthly'])}/月，未确认前推演不采用，"
                     '请核对是否为占位/预期数。')
    lines += ['', '心理账户所需月供（按目标日达标、不计未来收益，目标金额为进度反推约数）：']
    for g in rep['goals']:
        if g.get('required_monthly') is not None:
            lines.append(f"  · {g['name']}：当前 {fmt(g['amount'])} → 目标约 "
                         f"{fmt(g['target_amount_est'])}（{g['target']}），"
                         f"需月供 {fmt(g['required_monthly'])}")
        else:
            rem = (round(g['target_amount_est'] - g['amount'], 2)
                   if g.get('target_amount_est') else None)
            lines.append(f"  · {g['name']}：当前 {fmt(g['amount'])}"
                         + (f"，距目标约还差 {fmt(rem)}" if rem is not None else '')
                         + f"（无目标日/无进度，不计入月供合计；{g.get('note') or ''}）")
    lines.append(f"  有目标日账户所需月供合计：{fmt(rep['required_monthly_total'])}/月")
    if rep['events'] or rep['recurring']:
        lines += ['', '推演叠加事件：'
                  + '；'.join([f"{k} 一次性支出 {fmt(v)}"
                               for k, v in sorted(rep['events'].items())]
                              + [f"{k} 起每月 {fmt(v)}"
                                 for k, v in sorted(rep['recurring'].items())])]
    for s in rep['scenarios']:
        lines += ['', (f"【{s['label']}】月支出 {fmt(s['monthly_expense'])} → "
                      f"月结余 {fmt(s['monthly_surplus'])}，覆盖所需月供 "
                      f"{s['coverage_pct']}%（差额 {fmt(s['gap_vs_required'])}/月）"),
                  f"  {rep['start_month']} 起 {rep['months']} 个月：最低点 "
                  f"{s['min_point']['month']} 月末 {fmt(s['min_point']['closing'])}；"
                  + ('断档月份：' + '、'.join(s['negative_months'])
                     if s['negative_months'] else '无断档（月末不为负）')
                  + f"；期末 {fmt(s['final'])}"]
        for r in s['rows']:
            mark = ' ← 最低点' if r['month'] == s['min_point']['month'] else ''
            neg = ' ⚠ 为负' if r['closing'] < 0 else ''
            extra = (f"（含一次性 {fmt(r['event'])}）" if r['event'] else '')
            lines.append(f"    {r['month']}: 月末 {fmt(r['closing'])}{extra}{mark}{neg}")
    lines += ['', ('说明：所需月供是「全部目标都按原定日期达成」的总需求；'
                  '结余覆盖不足时需排优先级/延后目标日/调目标金额，'
                  '不是说每个目标都做不到。车贷等定期支出未给参数时未计入。')]
    return '\n'.join(lines)


def fetch_live(start_year):
    today = date.today()
    with Client() as c:
        goals = parse_goals(BeautifulSoup(c.get_html('/goals'), 'html.parser'))
        rep_now = cf_mod.fetch_year(c, today.year)
        rep_start = (rep_now if start_year == today.year
                     else cf_mod.fetch_year(c, start_year))
        liquid = parsers.parse_inventory(
            c.get_html('/balance/inventory?category=liquid_assets'))
        liab = parsers.parse_inventory(
            c.get_html('/balance/inventory?category=liabilities'))
    cny = fx = 0.0
    for a in liquid['accounts']:
        amt = _num(a['amount']) or 0.0
        if 'HK$' in a['text'] or 'US$' in a['text']:
            fx += amt
        else:
            cny += amt
    liab_total = _num(next((x['subtotal'] for x in liab['categories']
                            if x['key'] == 'liabilities'), None)) or 0.0
    start_cash = round(cny - liab_total, 2)
    fx_note = (f'流动资金含外币账户合计约 {fmt(fx)}（原币，未折算、未计入起始现金）；'
               f'人民币流动资金 {fmt(cny)} − 负债 {fmt(liab_total)}'
               if fx else None)
    return goals, rep_now, rep_start, start_cash, fx_note


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--months', type=int, default=15)
    ap.add_argument('--start-month', help='YYYY-MM，默认下月')
    ap.add_argument('--salary', type=float, help='覆盖月工资')
    ap.add_argument('--monthly-expense', type=float, help='覆盖月支出（主场景）')
    ap.add_argument('--alt-monthly-expense', type=float,
                    help='对照场景月支出（如实际日常口径）')
    ap.add_argument('--start-cash', type=float, help='覆盖起始现金')
    ap.add_argument('--event', action='append', default=[],
                    help='一次性支出 YYYY-MM=金额，可多次')
    ap.add_argument('--recurring', action='append', default=[],
                    help='定期月支出 起始月=金额，可多次')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    today = date.today()
    start_month = args.start_month or (
        f'{today.year + (today.month == 12):04d}-'
        f'{(today.month % 12) + 1:02d}')
    try:
        events = parse_pairs(args.event, '--event')
        recurring = parse_pairs(args.recurring, '--recurring')
    except ValueError as e:
        print(f'ERROR: {e}')
        return 2

    goals, rep_now, rep_start, cash_live, fx_note = fetch_live(
        int(start_month[:4]))
    results = [goal_forecast(g, today=today) for g in goals]
    budget_now, budget_start = monthly_budget(rep_now), monthly_budget(rep_start)
    if args.salary is not None:
        salary, salary_src = args.salary, '命令行指定'
    else:
        avg, n = actual_salary_avg(rep_now)
        if avg is not None:
            salary = avg
            salary_src = f'当前年收入追踪已记录 {n} 个月实际月均'
        else:
            salary = budget_now['income_monthly']
            salary_src = '预算月收入（无实际记录回退）'
    expense = (args.monthly_expense if args.monthly_expense is not None
               else budget_now['expense_monthly'])
    start_cash = args.start_cash if args.start_cash is not None else cash_live
    cash_src = ('命令行指定' if args.start_cash is not None
                else '盘点人民币流动资金 − 负债')
    rep = build_report(results, budget_now, budget_start, salary, salary_src,
                       expense, args.alt_monthly_expense, start_cash,
                       cash_src, fx_note, start_month, args.months,
                       events, recurring)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json
          else render(rep))
    return 0


if __name__ == '__main__':
    sys.exit(main())
