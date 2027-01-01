from collections.abc import Mapping
from types import MappingProxyType

TRADER_BASE_URL = "https://trader.degiro.nl"

HEADERS: Mapping[str, str] = MappingProxyType(
    {
        "Accept": "application/json, text/plain, */*",
        # Requests library doesn't support "br" (brotli algorithm)
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": TRADER_BASE_URL,
        "Referer": f"{TRADER_BASE_URL}/trader",
        "Sec-CH-UA": (
            '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"'
        ),
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }
)
