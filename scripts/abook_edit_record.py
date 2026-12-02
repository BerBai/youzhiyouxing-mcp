#!/usr/bin/env python3
"""编辑 / 删除投资记账里的一条已有记录（站点编辑弹窗同一通道）。

政策（Pai 2026-12-02 定，覆盖此前「禁止删除」的硬禁口径）：
  * 修改：必须带 --confirm（一次人工确认）；
  * 删除：必须同时带 --confirm 与 --confirm-again（两次人工确认）；
  * 每一次修改 / 删除（成功或失败）都追加写入本地操作日志
    data/edit_log.jsonl（gitignore、不进仓库）：时间、账户、rid、
    改前值、改后值、结果。删除前会先把整条记录快照进日志。

机制：记录行上的编辑按钮带 phx-value-rid；show_edit_record_modal 打开
编辑弹窗（表单与新增同构：create_record 命名空间，当前值在弹窗 diff
的 input value 里），改值走 validate_form + add_record(intent=save)，
删除走弹窗内的 delete_record 点击。提交时全字段回填（以弹窗当前值
为准），只覆盖用户指定的字段。

用法：
  python3 scripts/abook_edit_record.py find --account 100010 --date 2026-01-15
  python3 scripts/abook_edit_record.py show --account 100010 --rid 87654321
  python3 scripts/abook_edit_record.py edit --account 100010 --rid 87654321 \
      --total-amount 12345.67 --confirm
  python3 scripts/abook_edit_record.py edit --account 100010 --rid <rid> \
      --comment "2023年利息12.34" --confirm
  python3 scripts/abook_edit_record.py delete --account 100010 --rid <rid> \
      --confirm --confirm-again

可改字段：--comment / --date / --total-amount（总额类）/
--transfer-amount（投入/取出类）/ --field create_record[xxx]=值（任意字段）。
"""
import argparse
import asyncio
import json
import re
import sys
import urllib.parse
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from abook_record import _connect, _drain, _rows_from

from yzyx.client import Client
from yzyx.op_log import log_op as unified_log_op

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "edit_log.jsonl"


def log_op(entry: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"),
             **entry}
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _rids_from(msgs) -> dict:
    """{rid: 行日期}：把每行编辑按钮的 rid 与该行行首日期配对。"""
    s = json.dumps(msgs, ensure_ascii=False)
    out = {}
    for m in re.finditer(
            r'"(\d{4}-\d{2}-\d{2})"(?:(?!"\d{4}-\d{2}-\d{2}").)*?'
            r'phx-value-rid=\\"(\d+)\\"', s):
        out.setdefault(m.group(2), m.group(1))
    return out


def _modal_values(msgs) -> dict:
    """从编辑弹窗 diff 里解析 create_record[...] 的当前值。

    input 的 name 与 value 分处相邻片段：name=\\"create_record[x]\\"
    之后最近的 value=\\"...\\" 即当前值；select 的选中项取带 selected
    的 option value。返回 {字段全名: 值}。
    """
    s = json.dumps(msgs, ensure_ascii=False)
    values: dict[str, str] = {}
    for m in re.finditer(r'name=\\"(create_record\[[^\]]+\])\\"', s):
        field = m.group(1)
        window = s[m.end():m.end() + 400]
        vm = re.search(r'value=\\"([^\\]*)\\"', window)
        if vm and field not in values:
            values[field] = vm.group(1)
    # select 选中项（如 record_type）：option value 后带 selected
    for m in re.finditer(
            r'<option[^>]*value=\\"([A-Z_]+)\\"[^>]*selected', s):
        values.setdefault("create_record[record_type]", m.group(1))
    return values


async def _collect(ws, ctopic, seconds=4.0):
    msgs = []
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while loop.time() < end:
        try:
            m = json.loads(await asyncio.wait_for(ws.recv(), 2.0))
            if m.get("topic") == ctopic or (len(m) > 2 and m[2] == ctopic):
                msgs.append(m)
        except TimeoutError:
            pass
    return msgs


async def _locate_rid(ws, ctopic, send, wait_reply, msgs, *,
                      rid=None, date=None, max_pages=45):
    """翻页直到在 rid↔日期 配对表里找到目标，返回 rid。

    翻页手法与 abook_backup.full_history 一致：more_records 的 reply
    本身带新行 diff，必须并入消息池，再短 drain 等后续推送。
    """
    def _hit():
        rid_by_date = _rids_from(msgs)
        if rid and str(rid) in rid_by_date:
            return str(rid)
        if date and date in rid_by_date.values():
            return next(r for r, d in rid_by_date.items() if d == date)
        return None

    found = _hit()
    prev = -1
    for _ in range(max_pages):
        if found:
            return found
        rows_now = len(_rows_from(msgs))
        if rows_now == prev:
            break
        prev = rows_now
        await asyncio.sleep(0.3)
        r = await send(ctopic, "event", {
            "type": "click", "event": "more_records", "value": {}})
        try:
            rep = await wait_reply(ctopic, r)
            msgs.append(rep)
        except TimeoutError:
            break
        await _drain(ws, ctopic, msgs,
                     lambda m, b=prev: len(_rows_from(m)) > b,
                     quiet=0.4, cap=4.0)
        found = _hit()
    return found


async def _run(args) -> int:
    client = Client()
    try:
        ws, ctopic, send, wait_reply, child = await _connect(
            client, args.account)
        msgs = [child]
        try:
            await _drain(ws, ctopic, msgs,
                         lambda m: len(_rows_from(m)) > 0)
            rid = await _locate_rid(ws, ctopic, send, wait_reply, msgs,
                                    rid=args.rid, date=args.date)
            if not rid:
                print("未找到目标记录（rid/日期均未命中）", file=sys.stderr)
                return 1
            # 打开编辑弹窗，读当前值（改前快照，删除也靠它留档）
            r = await send(ctopic, "event", {
                "type": "click", "event": "show_edit_record_modal",
                "value": {"rid": rid}})
            rep = await wait_reply(ctopic, r)
            extra = await _collect(ws, ctopic, 3.0)
            before = _modal_values([rep] + extra)
            print(f"rid={rid} 当前值: {json.dumps(before, ensure_ascii=False)}")
            if args.cmd in ("find", "show"):
                return 0
            if not before:
                print("弹窗当前值解析为空，中止", file=sys.stderr)
                return 1

            if args.cmd == "delete":
                r = await send(ctopic, "event", {
                    "type": "click", "event": "delete_record", "value": {},
                    "cid": 1})
                rep = await wait_reply(ctopic, r)
                ok = len(rep) > 4 and rep[4].get("status") == "ok"
                log_op({"action": "delete", "account": args.account,
                        "rid": rid, "before": before, "after": None,
                        "ok": ok})
                unified_log_op(
                    "edit_record_delete", target={"id": args.account},
                    detail={"rid": rid, "before": before},
                    result={"status": "ok" if ok else "error",
                            "summary": "细账见 data/edit_log.jsonl"})
                print("删除结果:", "已提交" if ok else rep)
                return 0 if ok else 1

            overrides = {}
            if args.comment is not None:
                overrides["comment"] = args.comment
            if args.date is not None:
                overrides["record_date"] = args.date
            if args.total_amount is not None:
                overrides["total_amount"] = args.total_amount
            if args.transfer_amount is not None:
                overrides["transfer_amount"] = args.transfer_amount
            for kv in args.field or []:
                k, _, v = kv.partition("=")
                overrides[k] = v
            if not overrides:
                print("没有指定任何要改的字段", file=sys.stderr)
                return 2
            # 与新增同一线格式：扁平 create_record[...] 键 + urlencode 串
            flat = dict(before)
            for k, v in overrides.items():
                flat[f"create_record[{k}]"] = v
            flat.setdefault("create_record[comment]", "")
            r = await send(ctopic, "event", {
                "type": "form", "event": "validate_form",
                "value": urllib.parse.urlencode(flat), "cid": 1})
            rep = await wait_reply(ctopic, r)
            errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<',
                              json.dumps(rep, ensure_ascii=False))
            if errs:
                log_op({"action": "edit", "account": args.account,
                        "rid": rid, "before": before,
                        "after": overrides, "ok": False, "error": errs})
                unified_log_op(
                    "edit_record_edit", target={"id": args.account},
                    detail={"rid": rid, "changes": overrides},
                    result={"status": "error",
                            "summary": f"校验未通过 {errs}；细账见 data/edit_log.jsonl"})
                print("校验未通过:", errs, file=sys.stderr)
                return 1
            r = await send(ctopic, "event", {
                "type": "form", "event": "add_record",
                "value": urllib.parse.urlencode({**flat, "intent": "save"}),
                "cid": 1})
            rep = await wait_reply(ctopic, r)
            ok = len(rep) > 4 and rep[4].get("status") == "ok"
            log_op({"action": "edit", "account": args.account, "rid": rid,
                    "before": before,
                    "after": {**before, **{
                        f"create_record[{k}]": v
                        for k, v in overrides.items()}},
                    "ok": ok})
            unified_log_op(
                "edit_record_edit", target={"id": args.account},
                detail={"rid": rid, "changes": overrides},
                result={"status": "ok" if ok else "error",
                        "summary": "细账见 data/edit_log.jsonl"})
            print("修改结果:", "已提交" if ok else rep)
            return 0 if ok else 1
        finally:
            await ws.close()
    finally:
        client.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("find", "show", "edit", "delete"):
        p = sub.add_parser(name)
        p.add_argument("--account", required=True)
        p.add_argument("--rid")
        p.add_argument("--date", help="按日期定位（与 --rid 二选一）")
        if name == "edit":
            p.add_argument("--comment")
            p.add_argument("--total-amount")
            p.add_argument("--transfer-amount")
            p.add_argument("--field", action="append",
                           help="任意字段：内部名=值，可多次")
            p.add_argument("--confirm", action="store_true",
                           help="一次人工确认（必需）")
        if name == "delete":
            p.add_argument("--confirm", action="store_true",
                           help="第一次人工确认（必需）")
            p.add_argument("--confirm-again", action="store_true",
                           help="第二次人工确认（必需）")
    args = ap.parse_args()
    if args.cmd == "edit" and not args.confirm:
        print("拒绝：修改需要一次人工确认，请带 --confirm", file=sys.stderr)
        return 2
    if args.cmd == "delete" and not (args.confirm and args.confirm_again):
        print("拒绝：删除需要两次人工确认，请带 --confirm --confirm-again",
              file=sys.stderr)
        return 2
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
