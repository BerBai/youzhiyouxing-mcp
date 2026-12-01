"""yzyx MCP server（stdio）。

工具：
  yzyx_status()              检查登录态
  yzyx_overview()            家庭总览
  yzyx_inventory(category?)  资产盘点（分类小计+账户；不带参数=全部五类）
  yzyx_cell(cid)             盘点账户当前金额与最近记录
  yzyx_groups()              投资记账分组汇总
  yzyx_update_cell(...)      【写】给盘点账户新增一条金额记录（禁删除）

资源（只读，供其他 Agent 直接引用快照）：
  yzyx://overview            家庭总览
  yzyx://inventory           资产盘点（全部五类）
  yzyx://groups              投资记账分组汇总
  yzyx://cell/{cid}          单个盘点账户当前金额与最近记录

Cookie 读取规则见 client.py（默认 ~/.config/yzyx/cookie.txt）。
单个投资账户的列表/详情由页面 websocket 加载，静态读取到不了，未提供工具。
"""
from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from . import parsers
from .cli import fetch_inventory
from .client import AuthError, Client

mcp = FastMCP("yzyx")


def _run(fn):
    try:
        with Client() as c:
            return json.dumps(fn(c), ensure_ascii=False, indent=2)
    except AuthError as e:
        return json.dumps({"error": "auth", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
def yzyx_status() -> str:
    """检查有知有行网页版登录态（Cookie 是否有效）。"""
    def f(c: Client):
        c.get_html("/dashboard")
        return {"ok": True, "message": "Cookie 有效，已登录。"}
    return _run(f)


@mcp.tool()
def yzyx_overview() -> str:
    """家庭财务总览：总资产、更新日期、月度资产/负债变化、投资年化、今年净投入、本月现金流、财务晴雨表六项比率、心理账户目标。"""
    return _run(lambda c: parsers.parse_overview(c.get_html("/dashboard")))


@mcp.tool()
def yzyx_inventory(category: str = "") -> str:
    """资产盘点：五大分类小计与账户清单（cid、名称、金额、日期）。category 可选 liquid_assets/fixed_assets/investment/receivables/liabilities，空=全部。"""
    return _run(lambda c: fetch_inventory(c, category or None))


@mcp.tool()
def yzyx_cell(cid: str) -> str:
    """某个盘点账户（cid 来自 yzyx_inventory）的当前金额与最近记录。"""
    return _run(lambda c: parsers.parse_cell(c.get_html(f"/balance/inventory?cid={cid}")))


@mcp.tool()
def yzyx_groups() -> str:
    """投资记账分组汇总：每组总资产、累计收益、年化收益率。单个账户详情静态读取到不了（页面 websocket 加载），结果中含注脚。"""
    return _run(lambda c: parsers.parse_abooks(c.get_html("/abooks")))


@mcp.tool()
def yzyx_update_cell(cid: str, amount: str, date: str = "", comment: str = "") -> str:
    """【写操作】给资产盘点账户新增一条金额记录（cid 来自 yzyx_inventory；amount 如 "12345.67"；date 为 YYYY-MM-DD，空=今天；comment 备注可空）。提交后自动读回验证并在结果中标注 verified_by_readback。本工具禁止删除：没有任何删除工具，写入通道在代码层硬禁删除类事件。"""
    import datetime

    from .live import WriteError, update_cell_record
    try:
        with Client() as c:
            result = update_cell_record(c, cid, amount,
                                        date or datetime.date.today().isoformat(), comment)
            return json.dumps(result, ensure_ascii=False, indent=2)
    except AuthError as e:
        return json.dumps({"error": "auth", "message": str(e)}, ensure_ascii=False)
    except WriteError as e:
        return json.dumps({"error": "write", "message": str(e)}, ensure_ascii=False)


@mcp.resource("yzyx://overview", name="财务总览",
              description="家庭财务总览快照（与 yzyx_overview 工具同内容）")
def resource_overview() -> str:
    return _run(lambda c: parsers.parse_overview(c.get_html("/dashboard")))


@mcp.resource("yzyx://inventory", name="资产盘点",
              description="资产盘点全部五类小计与账户清单（与 yzyx_inventory 同内容）")
def resource_inventory() -> str:
    return _run(lambda c: fetch_inventory(c))


@mcp.resource("yzyx://groups", name="投资记账分组",
              description="投资记账分组汇总（与 yzyx_groups 工具同内容）")
def resource_groups() -> str:
    return _run(lambda c: parsers.parse_abooks(c.get_html("/abooks")))


@mcp.resource("yzyx://cell/{cid}", name="盘点账户",
              description="单个盘点账户（cid）的当前金额与最近记录")
def resource_cell(cid: str) -> str:
    return _run(lambda c: parsers.parse_cell(c.get_html(f"/balance/inventory?cid={cid}")))


def main_entry():
    mcp.run()


if __name__ == "__main__":
    main_entry()
