#!/usr/bin/env python3
"""有知有行：逐账户绩效分析（XIRR / 累计收益 / 时间加权收益曲线）。

数据源为全量备份（默认最新一份）。口径：
- 外部流量：投入（+）/转出（−，行内金额已带符号）；首个快照为开户
  锚点，视作一笔期初投入；后续快照与累计值之差为内部损益（不计流量）。
- XIRR：以投资者视角求年化（投入为负现金流、转出与期末余额为正），
  二分法求解；现金流不足或无解时返回 None 并注明。
- 累计收益 = 期末余额 − 累计净投入；收益率曲线为时间加权（TWR）：
  以快照为分段点，段收益＝(段末余额−段内净流入)/段初余额−1（段内
  流量按段末到达近似），逐段链接；段初余额为 0 的段跳过。
- --benchmark 时拉沪深300（东方财富公开行情）同窗收盘，给出指数
  涨幅与「同额同日投入指数」的对照 XIRR 概要（失败自动跳过）。

用法（用项目 .venv 的 python 跑）：
  abook_performance.py [--account 账户id|--name 名称] [--benchmark]
                       [--from-backup <file>] [--json]
"""
import argparse
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / 'scripts'))
sys.path.insert(0, str(_ROOT / 'src'))

from abook_audit import classify
from abook_search import latest_backup

EPS = 0.005


def _d(s):
    return date.fromisoformat(s)


def xirr(flows):
    """flows: [(date, amount)]（投资者视角：投入为负、回收为正）。

    二分法在 [-0.99, 10] 年化区间求 NPV=0；无解返回 None。
    """
    if len(flows) < 2:
        return None
    t0 = min(d for d, _ in flows)
    pts = [((d - t0).days / 365.0, a) for d, a in flows]
    if pts[-1][0] == 0:
        return None

    def npv(r):
        return sum(a / (1 + r) ** t for t, a in pts)

    lo, hi = -0.99, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-7:
            return mid
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def performance(stream_rows):
    """单账户绩效（纯函数）。stream_rows 为页面流顺序（新→旧）。

    口径：净投入只计记录在案的投入/转出；快照与累计值之差记为
    snapshot_adjust 单列——交易类账户里它就是逐段盈亏，缴存类账户
    里多为未单独记账的入账（结息、单位补缴等），两种含义以该字段
    提示读者自行区分。累计收益 = 期末余额 − 净投入（恒等包含
    snapshot_adjust）。XIRR 用端点法：只含记录流量与期末余额，
    快照调整按收益计入。
    """
    rows = [tuple(r) for r in reversed(stream_rows) if r]  # 旧→新
    flows_inv = []          # 投资者视角现金流
    net_invested = 0.0
    balance = 0.0
    snapshot_adjust = 0.0
    seen_snapshot = False
    # TWR 分段：以快照为界
    seg_start_bal = None
    seg_flows = 0.0
    twr = 1.0
    curve = []
    first_date = rows[0][0] if rows else None
    last_date = rows[-1][0] if rows else None
    for row in rows:
        kind, amt = classify(row)
        d = _d(row[0])
        if kind == 'flow':
            balance += amt
            net_invested += amt
            seg_flows += amt
            flows_inv.append((d, -amt))
        elif kind == 'snapshot':
            diff = amt - balance
            if abs(diff) > EPS:
                snapshot_adjust += diff
            if not seen_snapshot:
                # 首个快照高出已记流量的部分＝期初资本，计入 XIRR 期初投入
                if abs(diff) > EPS:
                    flows_inv.append((d, -diff))
                seg_start_bal = amt
                seg_flows = 0.0
                curve.append((row[0], 0.0))
                seen_snapshot = True
            else:
                if seg_start_bal and abs(seg_start_bal) > EPS:
                    r = (amt - seg_flows) / seg_start_bal - 1
                    twr *= (1 + r)
                    curve.append((row[0], round((twr - 1) * 100, 2)))
                seg_start_bal = amt
                seg_flows = 0.0
            balance = amt
    if last_date:
        flows_inv.append((_d(last_date), balance))
    rate = xirr(flows_inv) if last_date else None
    return {
        'from': first_date, 'to': last_date,
        'balance': round(balance, 2),
        'net_invested': round(net_invested, 2),
        'profit': round(balance - net_invested, 2),
        'snapshot_adjust': round(snapshot_adjust, 2),
        'xirr_pct': round(rate * 100, 2) if rate is not None else None,
        'twr_pct': round((twr - 1) * 100, 2) if seen_snapshot else None,
        'curve': curve,
    }


def fetch_benchmark(date_from, date_to):
    """沪深300日线收盘（腾讯行情公开接口）；失败返回 None。

    返回 [(date, close)]；接口单次条数上限约 800 个交易日。
    """
    url = ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
           f'?param=sh000300,day,{date_from},{date_to},800,qfq')
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        days = data['data']['sh000300']['day']
        pts = [(d[0], float(d[2])) for d in days]
        return pts or None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--account', default=None)
    ap.add_argument('--name', default=None)
    ap.add_argument('--benchmark', action='store_true')
    ap.add_argument('--from-backup', default=None)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    path = args.from_backup or latest_backup()
    if not path:
        print('ERROR: 没有备份文件，先跑 abook_backup.py')
        return 2
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    accounts = data.get('accounts') or {}

    targets = {}
    for aid, acct in accounts.items():
        if args.account and aid != args.account:
            continue
        if args.name and acct.get('name') != args.name:
            continue
        if acct.get('records'):
            targets[aid] = acct
    if not targets:
        print('ERROR: 没有匹配的账户（或备份里无记录）')
        return 1

    results = {}
    for aid, acct in targets.items():
        results[aid] = {'name': acct.get('name') or aid,
                        **performance(acct['records'])}

    bench = None
    if args.benchmark:
        all_from = min(r['from'] for r in results.values() if r['from'])
        all_to = max(r['to'] for r in results.values() if r['to'])
        pts = fetch_benchmark(all_from, all_to)
        if pts:
            bench = {'index': '沪深300', 'from': pts[0][0], 'to': pts[-1][0],
                     'change_pct': round((pts[-1][1] / pts[0][1] - 1) * 100, 2)}
        else:
            bench = {'index': '沪深300', 'error': '行情拉取失败，已跳过'}

    if args.json:
        print(json.dumps({'backup': Path(path).name, 'accounts': results,
                          'benchmark': bench}, ensure_ascii=False, indent=1))
        return 0
    print(f'数据源: {Path(path).name}')
    for aid, r in results.items():
        xi = f"{r['xirr_pct']:+.2f}%" if r['xirr_pct'] is not None else '无解/数据不足'
        tw = f"{r['twr_pct']:+.2f}%" if r['twr_pct'] is not None else '—'
        print(f"{r['name']}（{aid}） {r['from']} ~ {r['to']}")
        print(f"  余额 {r['balance']:,.2f} · 累计净投入 {r['net_invested']:,.2f} · "
              f"累计收益 {r['profit']:+,.2f}（其中快照调整 {r['snapshot_adjust']:+,.2f}） · "
              f"XIRR {xi} · TWR {tw}")
    if bench:
        if 'error' in bench:
            print(f"基准 沪深300：{bench['error']}")
        else:
            print(f"基准 沪深300 {bench['from']} ~ {bench['to']}：{bench['change_pct']:+.2f}%")
    return 0


if __name__ == '__main__':
    sys.exit(main())
