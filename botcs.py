import os
import time
import math
import requests
from typing import Optional, Dict, List

APPID = 730
CURRENCY = 1  # USD
SCAN_DELAY = 10
MIN_PROFIT_USD = 1.00
DETACH_COST_USD = 0.33

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

# В реальном проекте это надо хранить в БД или файле
SEEN = set()

# Примерный справочник цен брелков.
# Лучше наполнять автоматически отдельным модулем,
# который периодически обновляет цены по market_hash_name.
CHARM_PRICES = {
    "Missing Link Charm": 8.50,
    "Hot Howl Charm": 12.20,
    "Lil' SAS Charm": 5.10,
}


def steam_price_to_float(price_text: str) -> Optional[float]:
    """
    '$8.52 USD' -> 8.52
    '8,52€' -> 8.52
    """
    if not price_text:
        return None

    cleaned = (
        price_text.replace("USD", "")
        .replace("$", "")
        .replace("€", "")
        .replace("руб.", "")
        .replace("pуб.", "")
        .replace(" ", "")
        .replace(",", ".")
    )

    number = ""
    for ch in cleaned:
        if ch.isdigit() or ch == ".":
            number += ch

    try:
        return float(number)
    except ValueError:
        return None


def seller_net_after_fee(sale_price: float) -> float:
    """
    Грубая оценка чистого получения продавца после комиссии Steam.
    Для точного расчёта лучше использовать калькулятор комиссий Steam/market endpoints.
    """
    return sale_price * 0.87


def fetch_search_page(start: int = 0, count: int = 100) -> Dict:
    """
    Поиск по CS2 market.
    В q можно подставлять фильтры/ключевые слова.
    """
    url = "https://steamcommunity.com/market/search/render/"
    params = {
        "appid": APPID,
        "norender": 1,
        "count": count,
        "start": start,
        "sort_column": "price",
        "sort_dir": "asc",
        "search_descriptions": 1,
    }
    r = requests.get(url, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.json()


def fetch_listing_page(market_hash_name: str) -> str:
    """
    HTML страницы конкретного предмета на market.
    """
    url = f"https://steamcommunity.com/market/listings/{APPID}/{requests.utils.quote(market_hash_name, safe='')}"
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


def detect_charm_from_text(text: str) -> Optional[str]:
    """
    Заглушка.
    Тут нужна твоя реальная логика распознавания чарма:
    - regex по HTML/JSON на странице листинга
    - inspect link / item description parsing
    - собственная база известных названий чармов
    """
    lower = text.lower()
    for charm_name in CHARM_PRICES.keys():
        if charm_name.lower() in lower:
            return charm_name
    return None


def build_market_url(market_hash_name: str) -> str:
    encoded = requests.utils.quote(market_hash_name, safe="")
    return f"https://steamcommunity.com/market/listings/{APPID}/{encoded}"


def analyze_item(item: Dict) -> Optional[Dict]:
    market_hash_name = item.get("hash_name") or item.get("market_hash_name") or item.get("name")
    sell_price_text = item.get("sell_price_text") or item.get("sale_price_text") or ""

    if not market_hash_name or not sell_price_text:
        return None

    skin_price = steam_price_to_float(sell_price_text)
    if skin_price is None:
        return None

    item_key = f"{market_hash_name}:{skin_price}"
    if item_key in SEEN:
        return None

    try:
        html = fetch_listing_page(market_hash_name)
    except Exception:
        return None

    charm_name = detect_charm_from_text(html)
    if not charm_name:
        SEEN.add(item_key)
        return None

    charm_market_price = CHARM_PRICES.get(charm_name)
    if charm_market_price is None:
        SEEN.add(item_key)
        return None

    net_charm_value = seller_net_after_fee(charm_market_price)
    estimated_profit = net_charm_value - skin_price - DETACH_COST_USD

    SEEN.add(item_key)

    if estimated_profit < MIN_PROFIT_USD:
        return None

    return {
        "market_hash_name": market_hash_name,
        "skin_price": skin_price,
        "charm_name": charm_name,
        "charm_market_price": charm_market_price,
        "net_charm_value": round(net_charm_value, 2),
        "detach_cost": DETACH_COST_USD,
        "estimated_profit": round(estimated_profit, 2),
        "url": build_market_url(market_hash_name),
    }


def scan_once() -> List[Dict]:
    data = fetch_search_page(start=0, count=100)
    results = data.get("results", [])
    found = []

    for item in results:
        analyzed = analyze_item(item)
        if analyzed:
            found.append(analyzed)

    return found


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    requests.post(
        url,
        json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        timeout=15
    ).raise_for_status()


def format_alert(x: Dict) -> str:
    return (
        "Найден потенциально выгодный лот\n\n"
        f"Скин: {x['market_hash_name']}\n"
        f"Цена лота: ${x['skin_price']}\n"
        f"Брелок: {x['charm_name']}\n"
        f"Цена брелка: ${x['charm_market_price']}\n"
        f"Чистая цена брелка после комиссии: ${x['net_charm_value']}\n"
        f"Снятие: ${x['detach_cost']}\n"
        f"Оценка прибыли: ${x['estimated_profit']}\n\n"
        f"{x['url']}"
    )


def main():
    TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
    TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables.")

    while True:
        try:
            found = scan_once()
            for x in found:
                print(x)
                send_telegram_message(
                    TELEGRAM_BOT_TOKEN,
                    TELEGRAM_CHAT_ID,
                    format_alert(x)
                )
        except Exception as e:
            print("ERROR:", e)

        time.sleep(SCAN_DELAY)


if __name__ == "__main__":
    main()
