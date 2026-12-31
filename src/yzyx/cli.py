"""yzyx 命令行（只读）。

用法：
  yzyx status                    检查 Cookie 是否有效
  yzyx overview                  家庭总览（总资产/月度变化/晴雨表/心理账户）
  yzyx inventory                 资产盘点：五大分类小计 + 全部账户（逐分类抓取）
  yzyx inventory -c investment   只看某个分类（liquid_assets/fixed_assets/
                                 investment/receivables/liabilities）
  yzyx cell <cid>                某个盘点账户的当前金额与最近记录
  yzyx groups                    投资记账分组汇总（单个账户详情页面靠
                                 websocket 加载，静态读取到不了，见 groups 输出注脚）
  yzyx update <cid> <金额>       【写】给盘点账户新增一条记录（默认今天，
                                 --date 指定日期，--comment 备注；会先确认，
                                 --yes 跳过确认）。本工具禁止删除，没有删除命令。
  yzyx channels <账户>           渠道检测（只读）：探测投资账户是单金额
                                 还是多渠道、渠道顺序，与本地缓存比对；
                                 <账户> 为账户 id 或本地映射里的账户名/
                                 渠道名。--refresh 把实时结果写回本地缓存。
                                 --delete-channel <名> 删渠道（金额须 0，
                                 真保存须 --confirm --confirm-again）、
                                 --add-channel <名> --channel 名=金额...
                                 加渠道（真保存须 --confirm）；两者都可
                                 先 --dry-run。增删不进 MCP。
                                 经 scripts/abook_channels.py 子进程执行，
                                 需仓库 checkout 在位。
全部命令支持 --json。
"""
from __future__ import annotations

import argparse
import json
import sys

from . import parsers
from .client import AuthError, Client
from .live import WriteError, update_cell_record

CATEGORY_KEYS = [k for k, _ in parsers.CATEGORIES]


def fetch_inventory(c: Client, only: str | None = None) -> dict:
    keys = [only] if only else CATEGORY_KEYS

    def fetch_one(key):
        return key, parsers.parse_inventory(c.get_html(f"/balance/inventory?category={key}"))

    # 五个分类页互相独立：并行拉取（共享同一 httpx 连接池），结果按 key 顺序组装。
    if len(keys) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(3, len(keys))) as ex:
            pages = dict(ex.map(fetch_one, keys))
    else:
        pages = dict([fetch_one(keys[0])])
    categories, accounts = [], []
    for key in keys:
        page = pages[key]
        if not categories:
            categories = page["categories"]
        for a in page["accounts"]:
            a = dict(a)
            a["category"] = key
            accounts.append(a)
    return {"categories": categories, "accounts": accounts, "count": len(accounts)}


def _human(data) -> str:
    if isinstance(data, dict) and "accounts" in data:
        lines = []
        subs = {c["key"]: c for c in data.get("categories", [])}
        for key in CATEGORY_KEYS:
            rows = [a for a in data["accounts"] if a.get("category") == key]
            if not rows and key not in subs:
                continue
            sub = subs.get(key, {})
            lines.append(f"## {sub.get('name', key)} 小计 {sub.get('subtotal') or '无记录'}（{len(rows)} 项）")
            for a in rows:
                lines.append(f"- [{a['cid']}] {a['name']}  {a['amount']}  {a['date'] or ''}")
        return "\n".join(lines)
    if isinstance(data, dict) and "groups" in data:
        lines = [f"共 {data['count']} 个分组汇总"]
        for g in data["groups"]:
            lines.append(f"- [{g['id']}] {g['name']}  总资产 {g['total']}  累计收益 {g['cumulative_return']}  年化 {g['annualized']}")
        lines.append(data.get("note", ""))
        return "\n".join(lines)
    if isinstance(data, dict):
        return "\n".join(f"{k}: {v}" for k, v in data.items())
    return str(data)


def _print(data, as_json: bool):
    print(json.dumps(data, ensure_ascii=False, indent=2) if as_json else _human(data))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="yzyx", description="有知有行网页版只读工具")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("overview")
    pi = sub.add_parser("inventory")
    pi.add_argument("-c", "--category", choices=CATEGORY_KEYS)
    pc = sub.add_parser("cell")
    pc.add_argument("cid")
    sub.add_parser("groups")
    pu = sub.add_parser("update", help="给盘点账户新增一条记录（写操作，无删除功能）")
    pu.add_argument("cid")
    pu.add_argument("amount")
    pu.add_argument("--date", default=None, help="记录日期 YYYY-MM-DD，默认今天")
    pu.add_argument("--comment", default="")
    pu.add_argument("--yes", action="store_true", help="跳过确认直接写入")
    pch = sub.add_parser("channels", help="渠道检测（只读探测，--refresh 刷新本地缓存）")
    pch.add_argument("account", help="账户 id，或本地映射里的账户名/渠道名")
    pch.add_argument("--refresh", action="store_true",
                     help="把实时探测结果写回本地缓存 data/account_map.json")
    pch.add_argument("--delete-channel", metavar="NAME",
                     help="删除渠道（金额须为 0；真保存须双确认）")
    pch.add_argument("--add-channel", metavar="NAME",
                     help="新增渠道（须用 --channel 给全保存后拆分）")
    pch.add_argument("--channel", action="append", default=[],
                     help="保存后拆分：渠道名=金额，可多次")
    pch.add_argument("--dry-run", action="store_true",
                     help="增删渠道只定位+护栏+validate，不保存")
    pch.add_argument("--confirm", action="store_true", help="一次人工确认")
    pch.add_argument("--confirm-again", action="store_true",
                     help="第二次人工确认（删渠道）")
    args = p.parse_args(argv)

    if args.cmd == "channels":
        # 探测走 websocket 子 LiveView，复用 scripts 层实现（同 MCP 桥）。
        from .script_bridge import run_script_json
        script_args = [args.account, "--json"]
        if args.refresh:
            script_args.append("--refresh")
        if args.delete_channel:
            script_args += ["--delete-channel", args.delete_channel]
        if args.add_channel:
            script_args += ["--add-channel", args.add_channel]
        for kv in args.channel:
            script_args += ["--channel", kv]
        if args.dry_run:
            script_args.append("--dry-run")
        if args.confirm:
            script_args.append("--confirm")
        if args.confirm_again:
            script_args.append("--confirm-again")
        out = run_script_json("abook_channels.py", script_args, timeout=300)
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            print(out, file=sys.stderr)
            return 3
        if isinstance(data, dict) and data.get("error"):
            print(json.dumps(data, ensure_ascii=False, indent=2) if args.json
                  else f"渠道操作失败：{data.get('message', data['error'])}",
                  file=sys.stderr)
            return 3
        if args.json:
            _print(data, True)
        elif data.get("action") in ("delete_channel", "add_channel"):
            verb = "删除" if data["action"] == "delete_channel" else "新增"
            mode = "dry-run（未保存）" if data.get("dry_run") else "已保存并重探确认"
            print(f"{verb}渠道 {data.get('channel')}：{mode}")
            print(f"  账户 {data.get('account')} 最新快照 rid={data.get('rid')} "
                  f"日期 {data.get('record_date')} 合计 {data.get('total')}")
            print(f"  保存前: {data.get('before')}")
            print(f"  保存后: {data.get('after')}")
        else:
            from .channels import format_channels
            print(format_channels(data))
        return 0

    try:
        with Client() as c:
            if args.cmd == "status":
                c.get_html("/dashboard")
                print("OK：Cookie 有效，已登录。")
                return 0
            if args.cmd == "overview":
                _print(parsers.parse_overview(c.get_html("/dashboard")), args.json)
            elif args.cmd == "inventory":
                _print(fetch_inventory(c, args.category), args.json)
            elif args.cmd == "cell":
                _print(parsers.parse_cell(c.get_html(f"/balance/inventory?cid={args.cid}")), args.json)
            elif args.cmd == "groups":
                _print(parsers.parse_abooks(c.get_html("/abooks")), args.json)
            elif args.cmd == "update":
                import datetime
                date = args.date or datetime.date.today().isoformat()
                if not args.yes:
                    ans = input(f"将给账户 {args.cid} 新增记录：日期 {date}，金额 {args.amount}，"
                                f"备注 {args.comment or '（无）'}。确认写入？[y/N] ")
                    if ans.strip().lower() != "y":
                        print("已取消，未写入。")
                        return 1
                result = update_cell_record(c, args.cid, args.amount, date, args.comment)
                _print(result, args.json)
    except WriteError as e:
        print(f"写入失败：{e}", file=sys.stderr)
        return 3
    except AuthError as e:
        print(f"登录态问题：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
