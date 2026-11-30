"""解析器离线测试：用最小 HTML 样本校准提取行为。"""
from yzyx.parsers import parse_abooks, parse_cell, parse_inventory

INVENTORY_HTML = """
<html><body>
<button phx-value-category="liquid_assets" aria-pressed="true"><p>流动资金</p><span>¥ 29,963.84</span></button>
<button phx-value-category="investment" aria-pressed="false"><p>投资理财</p><span>¥ 165,432.18</span></button>
<button phx-value-cellid="123456"><p>示例银行</p><span>¥ 1,234.56</span><span>2026-11-30</span></button>
<button phx-value-cellid="234567"><p>示例钱包</p><span>¥ 0.43</span><span>2026-05-25</span></button>
</body></html>
"""

CELL_HTML = """
<html><body>
<input name="record[total_amount]" value="24680.13">
<input name="record[record_date]" value="2026-11-30">
<input name="record[comment]" value="">
<div>最近记录</div>
<div class="row"><span>2026-11-30</span><p class="text-sm">余额更新</p><span>¥ 24,680.13</span>
<button phx-click="delete_cell_record" phx-value-recid="999">删</button></div>
</body></html>
"""

ABOOKS_HTML = """
<html><body>
<div class="group"><a href="/abooks/summary/410527"><span>长期投资</span> 总资产 ¥ 187,654.32</a>
<p>累计收益 ¥ -9,876.54 年化收益率 -3.76%</p></div>
</body></html>
"""


def test_parse_inventory():
    data = parse_inventory(INVENTORY_HTML)
    assert data["count"] == 2
    cats = {c["key"]: c for c in data["categories"]}
    assert cats["liquid_assets"]["subtotal"] == "29,963.84"
    assert cats["liquid_assets"]["active"] is True
    acct = {a["cid"]: a for a in data["accounts"]}
    assert acct["123456"]["name"] == "示例银行"
    assert acct["123456"]["amount"] == "1,234.56"
    assert acct["123456"]["date"] == "2026-11-30"


def test_parse_cell():
    data = parse_cell(CELL_HTML)
    assert data["current_amount"] == "24680.13"
    assert data["form_date"] == "2026-11-30"
    assert data["has_comment_field"] is True
    assert len(data["recent_records"]) == 1
    rec = data["recent_records"][0]
    assert rec["recid"] == "999" and rec["amount"] == "24,680.13" and rec["comment"] == "余额更新"


def test_parse_abooks():
    data = parse_abooks(ABOOKS_HTML)
    assert data["count"] == 1
    g = data["groups"][0]
    assert g["id"] == "410527" and g["name"] == "长期投资"
    assert g["total"] == "187,654.32"
