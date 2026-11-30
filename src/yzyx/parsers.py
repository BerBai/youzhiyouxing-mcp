"""页面解析器（按 2026-11-29 真实样本校准）。

页面事实（实测）：
- /dashboard 服务端渲染：总资产卡、晴雨表比率、心理账户目标卡都在静态 HTML。
- /balance/inventory?category=<key> 五个分类页各自渲染本类账户行
  （button[phx-click=pick_cell_record][phx-value-cellid]），分类按钮带小计。
- /balance/inventory?cid=<cellid> 渲染该账户的更新面板与「最近记录」。
- /abooks 静态只含分组汇总（a[href=/abooks/summary/<id>]）；
  单个投资账户列表/详情由 websocket 加载，静态 GET 拿不到，不在本解析器范围。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

AMOUNT = r"-?\d{1,3}(?:,\d{3})*(?:\.\d{2})|-?\d+\.\d{2}"
AMOUNT_RE = re.compile(AMOUNT)
PCT_RE = re.compile(r"-?\d+(?:\.\d+)?%")
DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")
MONEY_RE = re.compile(r"(?:¥|HK\$|US\$)?\s*(" + AMOUNT + r")")

CATEGORIES = [
    ("liquid_assets", "流动资金"),
    ("fixed_assets", "固定资产"),
    ("investment", "投资理财"),
    ("receivables", "应收款"),
    ("liabilities", "负债"),
]


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _text(html: str) -> str:
    return _soup(html).get_text(" ", strip=True)


def _after(text: str, label: str, pattern: re.Pattern, window: int = 80) -> str | None:
    i = text.find(label)
    if i < 0:
        return None
    m = pattern.search(text, i + len(label), i + len(label) + window)
    return m.group(0) if m else None


# ---------------- 总览 ----------------

def parse_overview(html: str) -> dict:
    soup = _soup(html)
    text = soup.get_text(" ", strip=True)
    data: dict = {}
    total = _after(text, "家庭总资产", AMOUNT_RE)
    if total:
        data["total_assets"] = total
    upd = re.search(r"(20\d{2}\.\d{2}\.\d{2})\s*更新", text)
    if upd:
        data["updated"] = upd.group(1)
    # 月摘要变化（资产/负债 增加或减少）
    changes = {}
    for m in re.finditer(r"(资产|负债)(增加|减少)\s*(" + AMOUNT + r")", text):
        changes[m.group(1)] = {"direction": m.group(2), "amount": m.group(3)}
    if changes:
        data["monthly_changes"] = changes
    inv_pct = re.search(r"(-?\d+(?:\.\d+)?%)\s*年化", text)
    if inv_pct:
        data["investment_annualized"] = inv_pct.group(1)
    net_in = _after(text, "今年净投入", AMOUNT_RE)
    if net_in:
        data["investment_net_inflow_this_year"] = net_in
    spend = _after(text, "现金流追踪", AMOUNT_RE)
    if spend:
        data["cashflow_this_month"] = spend
    # 财务晴雨表
    barometer = {}
    for label, key in [("资产负债率", "liability_ratio"), ("预估储蓄率", "savings_rate"),
                       ("投资年化收益率", "investment_return"), ("保费收入比", "insurance_ratio"),
                       ("财务自由度", "financial_freedom"), ("时间自由度", "time_freedom")]:
        v = _after(text, label, re.compile(r"-?\d+(?:\.\d+)?\s*%"), window=40)
        if v:
            barometer[key] = v.replace(" ", "")
    if barometer:
        data["barometer"] = barometer
    # 心理账户（目标卡）：<a class="workspace-card"> 的卡片即目标卡（总览大卡是 div）
    goals = []
    for card in soup.select("a.workspace-card"):
        ct = card.get_text(" ", strip=True)
        amt = AMOUNT_RE.search(ct)
        pct = PCT_RE.search(ct)
        name = ct.split(" ")[0] if ct else ""
        goals.append({"text": ct, "name": name,
                      "amount": amt.group(0) if amt else None,
                      "progress": pct.group(0) if pct else None})
    if goals:
        data["goals"] = goals
    return data


# ---------------- 资产盘点 ----------------

def parse_inventory(html: str) -> dict:
    """单分类页：分类小计 + 本类账户行。"""
    soup = _soup(html)
    categories = []
    for btn in soup.find_all("button", attrs={"phx-value-category": True}):
        name_el = btn.find("p")
        sub = MONEY_RE.search(btn.get_text(" ", strip=True))
        categories.append({
            "key": btn["phx-value-category"],
            "name": name_el.get_text(strip=True) if name_el else btn["phx-value-category"],
            "subtotal": sub.group(1) if sub else None,
            "active": btn.get("aria-pressed") == "true",
        })
    accounts = []
    for btn in soup.find_all("button", attrs={"phx-value-cellid": True}):
        t = btn.get_text(" ", strip=True)
        amt = MONEY_RE.search(t)
        date = DATE_RE.search(t)
        ps = [p.get_text(" ", strip=True) for p in btn.find_all("p")]
        accounts.append({
            "cid": btn["phx-value-cellid"],
            "name": ps[0] if ps else t,
            "amount": amt.group(1) if amt else None,
            "date": date.group(0) if date else None,
            "text": t,
        })
    return {"categories": categories, "accounts": accounts, "count": len(accounts)}


def parse_cell(html: str) -> dict:
    """?cid= 详情：当前金额（表单预填）+ 最近记录。"""
    soup = _soup(html)
    data: dict = {}
    amt_input = soup.find("input", attrs={"name": "record[total_amount]"})
    if amt_input and amt_input.get("value"):
        data["current_amount"] = amt_input["value"]
    date_input = soup.find("input", attrs={"name": "record[record_date]"})
    if date_input and date_input.get("value"):
        data["form_date"] = date_input["value"]
    comment = soup.find("input", attrs={"name": "record[comment]"})
    if comment is not None:
        data["has_comment_field"] = True
    text = soup.get_text(" ", strip=True)
    i = text.find("最近记录")
    records = []
    # 记录行 = 含删除按钮（phx-value-recid）的容器；按行提取日期/金额/备注，
    # 不能用「日期紧跟 ¥」的正则——有备注时备注文本夹在日期和金额之间
    for btn in soup.find_all(attrs={"phx-click": "delete_cell_record"}):
        row = btn.parent
        if row is None:
            continue
        rt = row.get_text(" ", strip=True)
        date = DATE_RE.search(rt)
        amt = MONEY_RE.search(rt)
        if not date or not amt:
            continue
        comment_el = row.find("p", class_="text-sm")
        records.append({
            "recid": btn.get("phx-value-recid"),
            "date": date.group(0),
            "amount": amt.group(1),
            "comment": comment_el.get_text(" ", strip=True) if comment_el else "",
        })
    if not records and i >= 0:  # 兜底：旧正则（无备注行）
        seg = text[i:]
        for m in re.finditer(r"(20\d{2}-\d{2}-\d{2})\s*¥\s*(" + AMOUNT + r")", seg):
            records.append({"date": m.group(1), "amount": m.group(2), "comment": ""})
    data["recent_records"] = records
    return data


# ---------------- 投资记账 ----------------

def parse_abooks(html: str) -> dict:
    """分组汇总列表（静态可达的全部内容）。"""
    soup = _soup(html)
    groups = []
    seen = set()
    for a in soup.find_all("a", href=True):
        m = re.fullmatch(r"/abooks/summary/(\d+)", a["href"].split("?")[0])
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        # 分组块 = 含「累计收益」且只含一个 summary 链接的最小祖先元素；
        # 爬过头会抓到整列分组、把第一组的收益错安到其他组上
        container = a
        node = a
        while node.parent and getattr(node.parent, "find_all", None):
            parent = node.parent
            links = [x for x in parent.find_all("a", href=True)
                     if re.fullmatch(r"/abooks/summary/\d+", x["href"].split("?")[0])]
            if len(links) > 1:
                break
            node = parent
            if "累计收益" in node.get_text():
                container = node
                break
        t = container.get_text(" ", strip=True)
        name_el = a.find("span")
        total = MONEY_RE.search(a.get_text(" ", strip=True))
        ret = re.search(r"累计收益\s*¥\s*(" + AMOUNT + r")", t)
        ann = re.search(r"年化收益率\s*(-?\d+(?:\.\d+)?%)", t)
        groups.append({
            "id": m.group(1),
            "name": name_el.get_text(strip=True) if name_el else "",
            "total": total.group(1) if total else None,
            "cumulative_return": ret.group(1) if ret else None,
            "annualized": ann.group(1) if ann else None,
        })
    return {"groups": groups, "count": len(groups),
            "note": "单个投资账户的列表与详情由页面 websocket 加载，静态读取只能到分组汇总。"}
