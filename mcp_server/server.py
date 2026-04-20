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
import json
import logging

# Centralized Logging Configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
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


def calculate_atr(df_hist, period=14):
    try:
        if len(df_hist) < period + 1:
            return None
        trs = []
        closes = df_hist['Close'].tolist()
        highs = df_hist['High'].tolist()
        lows = df_hist['Low'].tolist()
        for i in range(1, len(closes)):
            h, l, pc = highs[i], lows[i], closes[i-1]
            tr = max(h - l, abs(h - pc), abs(l - pc))
            trs.append(tr)
        return round(sum(trs[-period:]) / period, 4)
    except Exception:
        return None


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
    Generate momentum, volume, volatility, and liquidity signals for a specific ASX stock.
    
    Args:
        ticker: The 3-letter ASX stock code (e.g., 'ANZ') without '.AX'.
        
    Returns detailed technical signals including volume surge ratios, bid/ask spreads,
    Average True Range (ATR), and pre-market gaps to automate comprehensive checklist evaluation.
    """
    logger.info(f"Executing tool: get_asx_stock_signals for {ticker}")
    if not validate_ticker(ticker):
        return {"error": "invalid_ticker"}

    t = get_ticker(f"{ticker.upper()}.AX")
    hist = t.history(period="30d")

    closes = hist["Close"].dropna().tolist()
    opens = hist["Open"].dropna().tolist()
    vols = hist["Volume"].dropna().tolist()

    if len(closes) < 5:
        return {"error": "insufficient_data"}

    info = t.info
    fast_info = t.fast_info

    last = safe(fast_info, "last_price", closes[-1])
    prev = safe(fast_info, "previous_close", closes[-2])
    today_open = opens[-1] if opens else last

    gap_pct = pct(today_open, prev)

    avg_vol = safe(fast_info, "three_month_average_volume", 1)
    last_vol = vols[-1] if vols else 0
    vol_ratio = round((last_vol or 0) / (avg_vol or 1), 2)

    wk = pct(closes[-1], closes[-5])
    high = safe(fast_info, "year_high", max(closes))
    dist = pct(closes[-1], high)
    
    atr_14 = calculate_atr(hist, period=14)
    
    bid = safe(info, "bid")
    ask = safe(info, "ask")
    spread_pct = None
    if bid and ask and ask > 0 and (ask - bid) >= 0:
        spread_pct = round(((ask - bid) / ask) * 100, 3)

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
        "gap_pct": gap_pct,
        "atr_14": atr_14,
        "bid_ask_spread_pct": spread_pct,
        "volume_ratio": vol_ratio,
        "signal": signal,
        "liquidity_ok": avg_vol > 500000,
        "timestamp": now(),
    }


@mcp.tool()
def get_risk_parameters(ticker: str) -> dict:
    """
    Calculate strict institutional risk constraints for a given ASX stock.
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


def fetch_asx_announcements(ticker: str, limit: int = 5) -> List[dict]:
    """Fetch raw announcements from the internal MarkitDigital API wrapper used by ASX"""
    try:
        url = f"https://asx.api.markitdigital.com/asx-research/1.0/companies/{ticker.upper()}/announcements?count={limit}&investor_relations=true"
        r = requests.get(url, timeout=5)
        if r.status_code == 200:
            data = r.json().get("data", {})
            items = data.get("items", [])
            results = []
            for item in items:
                date_str = item.get("date", "")
                if date_str:
                    try:
                        dt = datetime.strptime(date_str, "%Y-%m-%dT%H:%M:%S.%fZ")
                        date_str = dt.strftime("%d %b %Y %H:%M")
                    except Exception:
                        pass
                results.append({
                    "title": item.get("headline", ""),
                    "publisher": "ASX Announcements",
                    "date": date_str,
                    "is_price_sensitive": item.get("isPriceSensitive", False),
                    "document_key": item.get("documentKey", "")
                })
            return results
    except Exception as e:
        logger.error(f"Failed to fetch MarkitDigital ASX API for {ticker}: {e}")
    return []


@mcp.tool()
def get_stock_news(ticker: str, limit: int = 10) -> List[dict]:
    """
    Aggregate the latest critical news developments and OFFICIAL ASX announcements for a stock.
    
    Args:
        ticker: The 3-letter ASX stock code.
        limit: Max number of recent articles/announcements to return.
        
    Returns structured Official ASX Announcements (flagged if price-sensitive)
    along with global news syndications for catalyst scoping.
    """
    logger.info(f"Executing tool: get_stock_news for {ticker}")
    if not validate_ticker(ticker):
        return [{"error": "invalid_ticker"}]

    symbol = f"{ticker.upper()}.AX"
    
    # 1. Official ASX Announcements Target
    announcements = fetch_asx_announcements(ticker, limit=5)
    
    # 2. Yahoo Finance General News Target
    t = get_ticker(symbol)
    yahoo_news = t.news or []
    general_news = []

    for n in yahoo_news:
        title = (n.get("title") or "").strip()
        if not title:
            continue
        timestamp = n.get("providerPublishTime")
        date_str = datetime.fromtimestamp(timestamp).strftime("%d %b %Y") if timestamp else "unknown"
        general_news.append({
            "title": title,
            "publisher": n.get("publisher") or "Yahoo Finance",
            "date": date_str,
            "is_price_sensitive": False
        })

    # Merge intelligently prioritizing official ASX drops
    results = announcements + general_news
    
    seen = set()
    cleaned = []
    for r in results:
        key = r["title"].lower().strip()
        if key and key not in seen:
            seen.add(key)
            cleaned.append(r)

    if not cleaned:
        logger.warning(f"No reliable news or announcements found for {ticker}")
        return [{
            "title": f"No news or announcements reported for {ticker.upper()}",
            "publisher": "system",
            "date": now(),
            "is_price_sensitive": False
        }]

    return cleaned[:limit]


@mcp.tool()
def get_trade_setup(ticker: str) -> dict:
    """
    Fetch a full composite suite of technicals, risk parameters, and news.
    """
    logger.info(f"Executing composite tool: get_trade_setup for {ticker}")
    return {
        "signals": get_asx_stock_signals(ticker),
        "risk": get_risk_parameters(ticker),
        "news": get_stock_news(ticker, 5),
        "timestamp": now(),
    }


def main():
    logger.info("🚀 Starting ASX Alpha MCP Server (v3.0 - Level 1 Automation & ASX API)")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()