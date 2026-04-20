from mcp.server.fastmcp import FastMCP
import yfinance as yf
import requests
from tenacity import retry, stop_after_attempt, wait_exponential
from datetime import datetime
from zoneinfo import ZoneInfo
from functools import wraps
from typing import Dict, List, Any
import time
import hashlib
import xml.etree.ElementTree as ET
import logging

# Centralized Logging Configuration
# This elevates root server logging to filter out the FastMCP request spam
# while preserving any crucial framework errors.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
# Silence the ultra-verbose FastMCP/Starlette traces
logging.getLogger("mcp").setLevel(logging.WARNING)
logging.getLogger("uvicorn").setLevel(logging.WARNING)
logging.getLogger("starlette").setLevel(logging.WARNING)

logger = logging.getLogger("asx-alpha-server")

mcp = FastMCP("asx-alpha-server", dependencies=["yfinance", "tenacity", "requests"])

AEST = ZoneInfo("Australia/Sydney")
CACHE_TTL = 60
_cache: Dict[Any, Any] = {}


def now():
    return datetime.now(AEST).strftime("%d %b %Y %H:%M %Z")


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    try:
        return round(((a - b) / b) * 100, 2)
    except Exception:
        return None


def safe(obj, key, default=None):
    try:
        val = getattr(obj, key, None)
        return val if val is not None else default
    except Exception:
        return default


def validate_ticker(ticker: str) -> bool:
    return isinstance(ticker, str) and ticker.isalpha()


def cache(ttl: int = CACHE_TTL):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            key = hashlib.md5(
                (fn.__name__ + str(args) + str(kwargs)).encode()
            ).hexdigest()

            t = time.time()
            if key in _cache:
                val, exp = _cache[key]
                if t < exp:
                    return val

            res = fn(*args, **kwargs)
            _cache[key] = (res, t + ttl)
            return res

        return wrapper
    return decorator


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=5))
def get_ticker(symbol: str):
    return yf.Ticker(symbol)


@mcp.tool()
@cache(60)
def get_xjo_conditions() -> dict:
    """
    Fetch and analyze the macro market conditions using the ASX200 (^AXJO) index.
    
    Returns standard pricing, percentage changes across Day/Week/Month, 
    and synthesizes a macro trend verdict (bullish, bearish, or neutral).
    """
    logger.info("Executing tool: get_xjo_conditions")
    t = get_ticker("^AXJO")
    hist = t.history(period="30d")

    closes = hist["Close"].dropna().tolist()
    if len(closes) < 5:
        return {"error": "insufficient_data"}

    info = t.fast_info

    last = safe(info, "last_price", closes[-1])
    prev = safe(info, "previous_close", closes[-2])

    wk = pct(closes[-1], closes[-5])
    mo = pct(closes[-1], closes[-20]) if len(closes) >= 20 else None

    trend = (
        "bullish" if (wk or 0) > 0 and (mo or 0) > 0
        else "bearish" if (wk or 0) < -1.5
        else "neutral"
    )

    return {
        "price": round(last, 2) if last else None,
        "day_pct": pct(last, prev),
        "week_pct": wk,
        "month_pct": mo,
        "trend": trend,
        "timestamp": now(),
    }


@mcp.tool()
def get_asx_stock_signals(ticker: str) -> dict:
    """
    Generate momentum and volume outbreak signals for a specific ASX stock.
    
    Args:
        ticker: The 3-letter ASX stock code (e.g., 'ANZ') without '.AX'.
        
    Returns detailed technical signals including volume surge ratios and price 
    momentum breakouts to identify immediate high-conviction entries.
    """
    logger.info(f"Executing tool: get_asx_stock_signals for {ticker}")
    if not validate_ticker(ticker):
        return {"error": "invalid_ticker"}

    t = get_ticker(f"{ticker.upper()}.AX")
    hist = t.history(period="30d")

    closes = hist["Close"].dropna().tolist()
    vols = hist["Volume"].dropna().tolist()

    if len(closes) < 5:
        return {"error": "insufficient_data"}

    info = t.fast_info

    last = safe(info, "last_price", closes[-1])
    prev = safe(info, "previous_close", closes[-2])

    avg_vol = safe(info, "three_month_average_volume", 1)
    last_vol = vols[-1] if vols else 0

    vol_ratio = round((last_vol or 0) / (avg_vol or 1), 2)

    wk = pct(closes[-1], closes[-5])
    high = safe(info, "year_high", max(closes))
    dist = pct(closes[-1], high)

    signal = (
        "breakout" if dist >= -2 and vol_ratio > 1.3
        else "momentum" if (wk or 0) > 3
        else "range" if abs(wk or 0) < 2
        else "breakdown" if (wk or 0) < -3
        else "none"
    )

    return {
        "ticker": ticker.upper(),
        "price": last,
        "week_pct": wk,
        "volume_ratio": vol_ratio,
        "signal": signal,
        "liquidity_ok": avg_vol > 500000,
        "timestamp": now(),
    }


@mcp.tool()
def get_risk_parameters(ticker: str) -> dict:
    """
    Calculate strict institutional risk constraints for a given ASX stock.
    
    Args:
        ticker: The 3-letter ASX stock code.
        
    Defines hard stops at 8% trail, targets at 25%, and computes 
    Risk/Reward symmetry, returning a definitive GO / NO_TRADE verdict.
    """
    logger.info(f"Executing tool: get_risk_parameters for {ticker}")
    if not validate_ticker(ticker):
        return {"error": "invalid_ticker"}

    t = get_ticker(f"{ticker.upper()}.AX")
    info = t.fast_info

    price = safe(info, "last_price")
    if not price:
        return {"error": "no_price"}

    stop = round(price * 0.92, 4)
    target = round(price * 1.25, 4)

    risk = pct(price, stop)
    reward = pct(target, price)

    rr = round((reward or 0) / (abs(risk) or 1e-9), 3)

    return {
        "ticker": ticker.upper(),
        "price": price,
        "stop": stop,
        "target": target,
        "rr_ratio": rr,
        "verdict": "proceed" if rr >= 3 else "no_trade",
        "timestamp": now(),
    }


def fetch_google_news_rss(query: str) -> List[dict]:
    try:
        url = f"https://news.google.com/rss/search?q={query}+stock&hl=en-AU&gl=AU&ceid=AU:en"
        r = requests.get(url, timeout=5)
        root = ET.fromstring(r.content)

        items = []
        for item in root.findall(".//item")[:10]:
            title = item.find("title").text if item.find("title") is not None else ""
            link = item.find("link").text if item.find("link") is not None else ""

            if title:
                items.append({
                    "title": title,
                    "publisher": "Google News",
                    "date": now(),
                    "url": link
                })

        return items
    except Exception as e:
        logger.error(f"Failed to fetch Google RSS for {query}: {e}")
        return []


@mcp.tool()
def get_stock_news(ticker: str, limit: int = 10) -> List[dict]:
    """
    Aggregate the latest critical news developments and press releases for a stock.
    
    Args:
        ticker: The 3-letter ASX stock code.
        limit: Max number of recent articles to return (up to 10).
        
    Returns highly structured deduplicated news entries combining 
    Yahoo Finance and Google News feeds for catalyst scoping.
    """
    logger.info(f"Executing tool: get_stock_news for {ticker}")
    if not validate_ticker(ticker):
        return [{"error": "invalid_ticker"}]

    symbol = f"{ticker.upper()}.AX"
    t = get_ticker(symbol)

    yahoo_news = t.news or []
    results = []

    for n in yahoo_news:
        title = (n.get("title") or "").strip()
        if not title:
            continue

        timestamp = n.get("providerPublishTime")
        date_str = datetime.fromtimestamp(timestamp).strftime("%d %b %Y") if timestamp else "unknown"

        results.append({
            "title": title,
            "publisher": n.get("publisher") or "Yahoo Finance",
            "date": date_str,
            "url": n.get("link") or ""
        })

    if len(results) < 5:
        results.extend(fetch_google_news_rss(ticker))

    seen = set()
    cleaned = []

    for r in results:
        key = r["title"].lower().strip()
        if key and key not in seen:
            seen.add(key)
            cleaned.append(r)

    if not cleaned:
        logger.warning(f"No reliable news found for {ticker}")
        return [{
            "title": f"No reliable news found for {ticker.upper()}",
            "publisher": "system",
            "date": now(),
            "url": ""
        }]

    return cleaned[:limit]


@mcp.tool()
def get_trade_setup(ticker: str) -> dict:
    """
    Fetch a full composite suite of technicals, risk parameters, and news.
    
    Args:
        ticker: The 3-letter ASX stock code.
        
    Acts as a comprehensive convenience wrapper for a single payload ingestion.
    """
    logger.info(f"Executing composite tool: get_trade_setup for {ticker}")
    return {
        "signals": get_asx_stock_signals(ticker),
        "risk": get_risk_parameters(ticker),
        "news": get_stock_news(ticker, 5),
        "timestamp": now(),
    }


def main():
    # Only the initial server-start gets logged directly to stdout/stderr.
    logger.info("🚀 Starting ASX Alpha MCP Server (v2.1 FastMCP Managed Component)")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()