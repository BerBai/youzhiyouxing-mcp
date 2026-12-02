"""外币折人民币汇率（公开参考汇率，仅用于报表折算展示）。

主源：Frankfurter（欧洲央行参考汇率，每日更新）；备源：open.er-api.com。
返回 {'rates': {'USD': 6.66, 'HKD': 0.85}, 'date': 'YYYY-MM-DD',
'source': '...'}；两源都失败返回 None（调用方降级为未折算展示）。
"""
from __future__ import annotations

import json
import urllib.request

_UA = {'User-Agent': 'Mozilla/5.0'}


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _try(fn):
    try:
        return fn()
    except (OSError, ValueError, KeyError, TypeError):
        return None


def fetch_rates():
    """USD、HKD 对人民币汇率；两源都失败返回 None。"""
    def primary():
        usd = _get('https://api.frankfurter.app/latest?from=USD&to=CNY')
        hkd = _get('https://api.frankfurter.app/latest?from=HKD&to=CNY')
        return {'rates': {'USD': float(usd['rates']['CNY']),
                          'HKD': float(hkd['rates']['CNY'])},
                'date': usd.get('date'),
                'source': 'Frankfurter（欧洲央行参考汇率）'}

    def fallback():
        usd = _get('https://open.er-api.com/v6/latest/USD')
        hkd = _get('https://open.er-api.com/v6/latest/HKD')
        return {'rates': {'USD': float(usd['rates']['CNY']),
                          'HKD': float(hkd['rates']['CNY'])},
                'date': (usd.get('time_last_update_utc') or '')[:16],
                'source': 'exchangerate-api（open.er-api.com）'}

    return _try(primary) or _try(fallback)


# 币种符号 → ISO 代码
SYMBOL_TO_ISO = {'$': 'USD', 'HK$': 'HKD', '¥': 'CNY'}


def to_cny(amount, currency_symbol, rates):
    """按 ISO 汇率折算；人民币原样返回；未知币种返回 None。"""
    iso = SYMBOL_TO_ISO.get(currency_symbol)
    if iso == 'CNY':
        return amount
    if iso is None or not rates or iso not in rates['rates']:
        return None
    return round(amount * rates['rates'][iso], 2)
