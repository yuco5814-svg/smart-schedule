from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx

from . import database as db

POPULAR_CODES = [
    "CNY", "USD", "JPY", "HKD", "EUR", "GBP", "KRW", "AUD", "CAD", "SGD", "TWD", "CHF", "THB", "MYR", "MOP",
]

CURRENCY_NAMES: Dict[str, str] = {
    "CNY": "人民币",
    "USD": "美元",
    "JPY": "日元",
    "HKD": "港币",
    "EUR": "欧元",
    "GBP": "英镑",
    "KRW": "韩元",
    "AUD": "澳元",
    "CAD": "加元",
    "SGD": "新加坡元",
    "TWD": "新台币",
    "CHF": "瑞士法郎",
    "THB": "泰铢",
    "MYR": "马来西亚林吉特",
    "MOP": "澳门元",
    "NZD": "新西兰元",
    "RUB": "俄罗斯卢布",
    "INR": "印度卢比",
    "VND": "越南盾",
    "IDR": "印尼盾",
    "PHP": "菲律宾比索",
    "AED": "阿联酋迪拉姆",
    "SAR": "沙特里亚尔",
    "TRY": "土耳其里拉",
    "BRL": "巴西雷亚尔",
    "MXN": "墨西哥比索",
    "ZAR": "南非兰特",
    "SEK": "瑞典克朗",
    "NOK": "挪威克朗",
    "DKK": "丹麦克朗",
    "PLN": "波兰兹罗提",
    "CZK": "捷克克朗",
    "HUF": "匈牙利福林",
    "ILS": "以色列新谢克尔",
    "ARS": "阿根廷比索",
    "CLP": "智利比索",
    "COP": "哥伦比亚比索",
    "EGP": "埃及镑",
    "PKR": "巴基斯坦卢比",
    "KZT": "哈萨克斯坦坚戈",
}


async def fetch_live_rates_from_web() -> Dict[str, Any]:
    """Fetch USD-based exchange rates from free HTTPS APIs with automatic fallback."""
    timeout = httpx.Timeout(connect=6.0, read=12.0, write=6.0, pool=5.0)

    # 1. Primary: Open ExchangeRate-API (160+ currencies, daily updates, free, no API key)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get("https://open.er-api.com/v6/latest/USD")
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates")
                if isinstance(rates, dict) and "CNY" in rates:
                    rates["USD"] = 1.0
                    return {
                        "base": "USD",
                        "rates": rates,
                        "provider": "Open ExchangeRate API",
                        "provider_updated": str(data.get("time_last_update_utc", "")),
                    }
    except Exception:
        pass

    # 2. Backup: Frankfurter API (European Central Bank, free, no API key)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get("https://api.frankfurter.app/latest?from=USD")
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates")
                if isinstance(rates, dict) and "CNY" in rates:
                    rates["USD"] = 1.0
                    return {
                        "base": "USD",
                        "rates": rates,
                        "provider": "Frankfurter (ECB)",
                        "provider_updated": str(data.get("date", "")),
                    }
    except Exception:
        pass

    raise RuntimeError("暂时无法连接汇率数据源，请稍后重试")


def _is_cache_fresh(updated_at_iso: str, max_hours: float = 12.0) -> bool:
    try:
        dt = datetime.fromisoformat(updated_at_iso)
        return (datetime.now() - dt) < timedelta(hours=max_hours)
    except Exception:
        return False


def build_currency_list(rates: Dict[str, float]) -> List[Dict[str, Any]]:
    codes = set(rates.keys())
    ordered: List[str] = [c for c in POPULAR_CODES if c in codes]
    ordered += sorted(c for c in codes if c not in ordered)
    return [
        {
            "code": c,
            "name": CURRENCY_NAMES.get(c, c),
            "popular": c in POPULAR_CODES,
        }
        for c in ordered
    ]


async def get_exchange_rates(force_refresh: bool = False) -> Dict[str, Any]:
    cached = db.get_exchange_cache("USD")
    if cached and not force_refresh and _is_cache_fresh(cached["updated_at"], max_hours=12.0):
        return {
            "base": "USD",
            "rates": cached["rates"],
            "currencies": build_currency_list(cached["rates"]),
            "provider": cached["provider"],
            "provider_updated": cached.get("provider_updated", ""),
            "updated_at": cached["updated_at"],
            "from_cache": True,
        }

    try:
        fresh = await fetch_live_rates_from_web()
        saved = db.save_exchange_cache(
            base_currency="USD",
            rates=fresh["rates"],
            provider=fresh["provider"],
            provider_updated=fresh.get("provider_updated", ""),
        )
        return {
            "base": "USD",
            "rates": saved["rates"],
            "currencies": build_currency_list(saved["rates"]),
            "provider": saved["provider"],
            "provider_updated": saved.get("provider_updated", ""),
            "updated_at": saved["updated_at"],
            "from_cache": False,
        }
    except Exception as e:
        if cached:
            return {
                "base": "USD",
                "rates": cached["rates"],
                "currencies": build_currency_list(cached["rates"]),
                "provider": cached["provider"],
                "provider_updated": cached.get("provider_updated", ""),
                "updated_at": cached["updated_at"],
                "from_cache": True,
                "warning": f"实时刷新失败，已显示上次缓存数据（{e}）",
            }
        raise
