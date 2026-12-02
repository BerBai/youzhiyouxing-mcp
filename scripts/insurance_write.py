#!/usr/bin/env python3
"""有知有行保单（/insurances）：新增保单。

通道（2026-12-02 实测）：/insurances 根 LiveView 点
open_asset_creation 打开 insurance[...] 表单（cid=2），
validate_form 校验、create_insurance 提交。字段：
name / company / type(medical|accident|critical_illness|life|other) /
policy_holder / beneficiary / family_member_ids / insured_amount /
premium / payment_years / periodic(monthly|quarterly|yearly) /
effective_at / renewal_at / coverage_end_type(unset|lifetime|date) /
premium_cleared / remarks。提交时以表单当前值为底、全字段回填，
只覆盖命令行点名的字段。

用法：
  insurance_write.py form          # 打印表单当前默认值（只读）
  insurance_write.py create --name 重疾险A --company 某保险 \
      --type critical_illness --insured-amount 500000 --premium 8000 \
      --payment-years 20 --periodic yearly --effective-at 2026-01-01 \
      --validate-only              # 只校验不提交
  insurance_write.py create ... --yes   # 真提交（写后读回保单列表核对）
"""
import argparse
import asyncio
import json
import re
import sys
import urllib.parse
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "src"))

from bs4 import BeautifulSoup
from goals_write import _collect, _session
from insurances import parse_insurances

from yzyx.client import Client
from yzyx.op_log import log_op

NS = "insurance"


def parse_form(msgs) -> dict:
    s = json.dumps(msgs, ensure_ascii=False)
    values: dict[str, str] = {}
    matches = list(re.finditer(rf'name=\\"{NS}\[([^\]]+)\]\\"', s))
    for i, m in enumerate(matches):
        field = f"{NS}[{m.group(1)}]"
        if field in values:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(s)
        window = s[m.end():min(end, m.end() + 2000)]
        om = re.search(r'<option selected value=\\"([^\\"]+)\\"', window)
        if om:
            values[field] = om.group(1)
            continue
        vm = re.search(r'value=\\"([^\\]*)\\"', window)
        if vm:
            values[field] = vm.group(1)
    m = re.search(r'phx-submit=\\"create_insurance\\" '
                  r'phx-target=\\"(\d+)\\"', s)
    if m:
        values["__cid__"] = m.group(1)
    return values


async def open_form(client):
    ws, topic, send, wait_reply = await _session(client, "/insurances")
    try:
        await _collect(ws, topic, 1.2)
        r = await send("event", {"type": "click",
                                 "event": "open_asset_creation",
                                 "value": {}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.0)
        return parse_form([rep] + extra)
    finally:
        await ws.close()


async def create_insurance(client, overrides, validate_only):
    ws, topic, send, wait_reply = await _session(client, "/insurances")
    try:
        await _collect(ws, topic, 1.2)
        r = await send("event", {"type": "click",
                                 "event": "open_asset_creation",
                                 "value": {}})
        rep = await wait_reply(r)
        extra = await _collect(ws, topic, 2.0)
        form = parse_form([rep] + extra)
        if not form:
            raise RuntimeError("未能解析出保单表单")
        cid = form.pop("__cid__", None)
        form.update(overrides)
        enc = urllib.parse.urlencode(form, doseq=True)
        payload = {"type": "form", "event": "validate_form", "value": enc}
        if cid:
            payload["cid"] = int(cid)
        r = await send("event", payload)
        rep = await wait_reply(r)
        errs = re.findall(r'text-red-600[^>]*>([^<]{2,60})<',
                          json.dumps(rep, ensure_ascii=False))
        if errs:
            raise RuntimeError(f"校验未通过：{errs}")
        if validate_only:
            return "validated"
        payload = {"type": "form", "event": "create_insurance",
                   "value": enc}
        if cid:
            payload["cid"] = int(cid)
        r = await send("event", payload)
        rep = await wait_reply(r)
        if rep[4].get("status") != "ok":
            raise RuntimeError(
                f"create_insurance 未通过：{rep[4].get('response')}")
        await _collect(ws, topic, 2.0)
        return "created"
    finally:
        await ws.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("form")
    p = sub.add_parser("create")
    p.add_argument("--name", required=True)
    p.add_argument("--company")
    p.add_argument("--type", dest="type_")
    p.add_argument("--policy-holder")
    p.add_argument("--beneficiary")
    p.add_argument("--insured-amount")
    p.add_argument("--premium")
    p.add_argument("--payment-years")
    p.add_argument("--periodic")
    p.add_argument("--effective-at")
    p.add_argument("--renewal-at")
    p.add_argument("--coverage-end-type")
    p.add_argument("--remarks")
    p.add_argument("--validate-only", action="store_true")
    p.add_argument("--yes", action="store_true")
    args = ap.parse_args()

    client = Client()
    try:
        if args.cmd == "form":
            form = asyncio.run(open_form(client))
            for k in sorted(form):
                print(f"  {k}: {form[k]}")
            return 0
        overrides = {f"{NS}[name]": args.name}
        for cli, field in (("company", "company"), ("type_", "type"),
                           ("policy_holder", "policy_holder"),
                           ("beneficiary", "beneficiary"),
                           ("insured_amount", "insured_amount"),
                           ("premium", "premium"),
                           ("payment_years", "payment_years"),
                           ("periodic", "periodic"),
                           ("effective_at", "effective_at"),
                           ("renewal_at", "renewal_at"),
                           ("coverage_end_type", "coverage_end_type"),
                           ("remarks", "remarks")):
            v = getattr(args, cli)
            if v is not None:
                overrides[f"{NS}[{field}]"] = v
        if not args.validate_only and not args.yes:
            print("ERROR: 真提交需要 --yes（或用 --validate-only 只校验）")
            return 2
        result = asyncio.run(create_insurance(client, overrides,
                                              args.validate_only))
        if result == "validated":
            log_op("insurance_create", target={"name": args.name},
                   detail={"fields": overrides, "validate_only": True},
                   result={"status": "validated",
                           "summary": "校验通过，未提交（validate-only）"})
            print("VALIDATED 校验通过（未提交）")
            return 0
        soup = BeautifulSoup(client.get_html("/insurances"),
                              "html.parser")
        policies = parse_insurances(soup)
        hit = [i for i in policies["items"] if args.name in i]
        if not hit:
            log_op("insurance_create", target={"name": args.name},
                   detail={"fields": overrides},
                   result={"status": "error", "summary": "创建已提交但读回未找到该保单"})
            print("创建已提交但读回未找到该保单")
            return 1
        log_op("insurance_create", target={"name": args.name},
               detail={"fields": overrides},
               result={"status": "ok", "summary": f"读回 {hit[0]}"})
        print(f"VERIFIED created: {hit[0]}")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
