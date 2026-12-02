#!/usr/bin/env python3
"""缴存类账户漏记检测：按月节奏判断，缺一个月单独报。

背景：社保-江苏曾漏记半年才被发现；通用巡检的「久未更新」信号有十几
条、太吵等于没报。本脚本只盯本地配置（data/local_config.json 的
contrib 数组）里的缴存账户，按「月」为单位判断记账覆盖：

  * 某月有「投入」记录或「金额快照」任一 → 该月已记；
  * 既无投入又无快照 → 该月漏记，单独成一条信号；
  * 检查范围：账户首条记录所在月 → 上一个完整月（含当月需已过
    缴存日 25 号才查当月），默认只看最近 12 个月（--months 调整，
    --full 看全程）；
  * 状态文件 data/contrib_watch_state.json（gitignore）记住已报过的
    漏记（账户+月份），同一漏记只在首次发现时算 NEW，补记后自动
    从在报列表消失。定时任务只需转发 NEW 部分。

用法：
  python3 scripts/abook_contrib_watch.py [--json] [--months 12] [--full]
退出码：有 NEW 漏记时为 3，无新漏记为 0（方便定时任务判读）。
"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import abook_backup
from abook_audit import classify

from yzyx.client import Client

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "data" / "local_config.json"
ACCOUNT_MAP_PATH = ROOT / "data" / "account_map.json"
STATE_PATH = ROOT / "data" / "contrib_watch_state.json"
CONTRIB_DAY = 25  # 每月缴存自动记账日


def month_range(start: str, end: str) -> list[str]:
    """'YYYY-MM' 闭区间月份列表。"""
    y, m = int(start[:4]), int(start[5:7])
    ey, em = int(end[:4]), int(end[5:7])
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def covered_months(rows) -> set[str]:
    """有投入（flow）或快照（snapshot）的月份集合。"""
    out = set()
    for row in rows:
        if not row:
            continue
        kind, _ = classify(tuple(row))
        if kind in ("flow", "snapshot"):
            out.add(str(row[0])[:7])
    return out


def missing_months(rows, *, today: date, months: int | None) -> list[str]:
    """给定账户历史行，算出应记未记的月份列表。"""
    covered = covered_months(rows)
    if not covered:
        return []
    first = min(covered)
    # 截止月：上一个完整月；当月已过缴存日则含当月
    if today.day > CONTRIB_DAY:
        last = f"{today.year:04d}-{today.month:02d}"
    else:
        y, m = today.year, today.month - 1
        if m == 0:
            y, m = y - 1, 12
        last = f"{y:04d}-{m:02d}"
    expected = month_range(first, last)
    if months is not None and len(expected) > months:
        expected = expected[-months:]
    return [m for m in expected if m not in covered]


async def _check(accounts: list[dict], months: int | None,
                 today: date) -> list[dict]:
    sem = asyncio.Semaphore(2)

    async def one(acc):
        aid, rows = await abook_backup.full_history(Client, acc["account"],
                                                     sem)
        if isinstance(rows, dict):  # {'error': ...}
            return {"account": aid, "amount": acc.get("amount"),
                    "error": rows.get("error", "fetch failed")}
        miss = missing_months(rows, today=today, months=months)
        return {"account": aid, "amount": acc.get("amount"),
                "missing": miss}

    return await asyncio.gather(*(one(a) for a in accounts))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--months", type=int, default=12,
                    help="只看最近 N 个月（默认 12）")
    ap.add_argument("--full", action="store_true", help="看全程")
    ap.add_argument("--no-state", action="store_true",
                    help="不读/不写已报状态（全部漏记都算 NEW）")
    args = ap.parse_args()

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    accounts = config.get("contrib", [])
    if not accounts:
        print("本地配置里没有 contrib 账户", file=sys.stderr)
        return 1
    today = date.today()
    results = asyncio.run(_check(
        accounts, None if args.full else args.months, today))

    state = {"reported": []}
    if not args.no_state and STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    reported = set(state.get("reported", []))
    new_keys: list[str] = []
    current_keys: list[str] = []
    for r in results:
        for m in r.get("missing", []):
            key = f"{r['account']}:{m}"
            current_keys.append(key)
            if key not in reported:
                new_keys.append(key)
    if not args.no_state:
        STATE_PATH.write_text(json.dumps(
            {"reported": sorted(set(current_keys)),
             "updated": today.isoformat()},
            ensure_ascii=False, indent=1), encoding="utf-8")

    if args.json:
        print(json.dumps({
            "results": results,
            "new_missing": new_keys,
            "still_missing": current_keys,
        }, ensure_ascii=False))
    else:
        names = {}
        if ACCOUNT_MAP_PATH.exists():
            try:
                amap = json.loads(ACCOUNT_MAP_PATH.read_text(encoding="utf-8"))
                names = {aid: info.get("name", aid)
                         for aid, info in amap.get("accounts", {}).items()}
            except (ValueError, OSError):
                names = {}
        for r in results:
            label = names.get(r["account"], r["account"])
            if "error" in r:
                print(f"[ERROR] {label}: {r['error']}")
            elif r["missing"]:
                fresh = [m for m in r["missing"]
                         if f"{r['account']}:{m}" in new_keys]
                tag = "NEW " if fresh else ""
                print(f"[{tag}漏记] {label}（应记 ¥{r['amount']}/月）"
                      f"缺 {len(r['missing'])} 个月: "
                      f"{', '.join(r['missing'])}")
            else:
                scope = "全程" if args.full else f"近 {args.months} 个月"
                print(f"[OK] {label}：{scope}无漏记")
    return 3 if new_keys else 0


if __name__ == "__main__":
    raise SystemExit(main())
