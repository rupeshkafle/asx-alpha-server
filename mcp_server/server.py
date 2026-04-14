from mcp.server.fastmcp import FastMCP
import yfinance as yf
import requests
from tenacity import retry, stop_after_attempt, wait_exponential
from datetime import datetime
from zoneinfo import ZoneInfo
import time

mcp = FastMCP("asx-alpha-server")

AEST = ZoneInfo("Australia/Sydney")
CACHE_TTL = 60
_cache = {}


def now():
    return datetime.now(AEST).strftime("%d %b %Y %H:%M %Z")


def pct(a, b):
    try:
        return round((a - b) / (b if b else 1e-9) * 100, 2)
    except Exception:
        return None


def validate_ticker(ticker: str):
    if not ticker or not ticker.isalpha():
        return False
    return True


def safe(obj, key, default=None):
    return getattr(obj, key, default) or default


def cache(key):
    def decorator(fn):
        def wrapper(*args, **kwargs):
            t = time.time()
            if key in _cache:
                val, exp = _cache[key]
                if t < exp:
                    return val
            res = fn(*args, **kwargs)
            _cache[key] = (res, t + CACHE_TTL)
            return res

        return wrapper

    return decorator


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=5))
def get_ticker(symbol: str):
    return yf.Ticker(symbol)


@mcp.tool()
@cache("xjo")
def get_xjo_conditions() -> dict:
    try:
        t = get_ticker("^AXJO")
        hist = t.history(period="25d")

        closes = hist["Close"].dropna().tolist()
        if not closes:
            return {"error": "no_data"}

        info = t.fast_info
        last = safe(info, "last_price", closes[-1])
        prev = safe(info, "previous_close", last)

        wk = pct(closes[-1], closes[-5]) if len(closes) >= 5 else None
        mo = pct(closes[-1], closes[-20]) if len(closes) >= 20 else None

        trend = (
            "bullish"
            if (wk or 0) > 0 and (mo or 0) > 0
            else "bearish" if (wk or 0) < -1.5 else "neutral"
        )

        return {
            "price": round(last, 2),
            "day_pct": pct(last, prev),
            "week_pct": wk,
            "month_pct": mo,
            "high_52w": safe(info, "year_high"),
            "low_52w": safe(info, "year_low"),
            "trend": trend,
            "timestamp": now(),
        }

    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_asx_stock_signals(ticker: str) -> dict:
    try:
        if not validate_ticker(ticker):
            return {"error": "invalid_ticker"}

        symbol = f"{ticker.upper()}.AX"
        t = get_ticker(symbol)

        hist = t.history(period="25d")
        closes = hist["Close"].dropna().tolist()
        vols = hist["Volume"].dropna().tolist()

        if not closes:
            return {"error": "no_data"}

        info = t.fast_info

        last = safe(info, "last_price", closes[-1])
        prev = safe(info, "previous_close", last)

        avg_vol = safe(info, "three_month_average_volume", 1)
        last_vol = int(vols[-1]) if vols else 0

        vol_ratio = round(last_vol / (avg_vol or 1), 2)

        wk = pct(closes[-1], closes[-5]) if len(closes) >= 5 else None
        mo = pct(closes[-1], closes[-20]) if len(closes) >= 20 else None

        high = safe(info, "year_high", closes[-1])
        dist = pct(closes[-1], high)

        if dist >= -2 and vol_ratio > 1.3:
            signal = "breakout"
        elif (wk or 0) > 3:
            signal = "momentum"
        elif abs(wk or 0) < 2:
            signal = "range"
        elif (wk or 0) < -3:
            signal = "breakdown"
        else:
            signal = "none"

        return {
            "ticker": ticker.upper(),
            "price": last,
            "day_pct": pct(last, prev),
            "week_pct": wk,
            "month_pct": mo,
            "volume_ratio": vol_ratio,
            "volume_state": (
                "high" if vol_ratio > 1.3 else "low" if vol_ratio < 0.7 else "normal"
            ),
            "distance_52w_high": dist,
            "signal": signal,
            "liquidity_ok": avg_vol > 500000,
            "timestamp": now(),
        }

    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_risk_parameters(ticker: str) -> dict:
    try:
        if not validate_ticker(ticker):
            return {"error": "invalid_ticker"}

        t = get_ticker(f"{ticker.upper()}.AX")
        info = t.fast_info

        price = float(safe(info, "last_price"))
        if not price:
            return {"error": "no_price"}

        stop = round(price * 0.92, 4)
        target = round(price * 1.25, 4)

        risk = pct(price, stop)
        reward = pct(target, price)

        rr = round((reward or 0) / (risk or 1e-9), 3)

        return {
            "ticker": ticker.upper(),
            "price": price,
            "stop": stop,
            "target": target,
            "risk_pct": risk,
            "reward_pct": reward,
            "rr_ratio": rr,
            "verdict": "proceed" if rr >= 3 else "no_trade",
        }

    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_stock_news(ticker: str, limit: int = 10) -> list:
    try:
        if not validate_ticker(ticker):
            return [{"error": "invalid_ticker"}]

        t = get_ticker(f"{ticker.upper()}.AX")

        return [
            {
                "title": n.get("title", ""),
                "publisher": n.get("publisher", ""),
                "date": (
                    datetime.fromtimestamp(n.get("providerPublishTime", 0)).strftime(
                        "%d %b %Y"
                    )
                    if n.get("providerPublishTime")
                    else "unknown"
                ),
                "url": n.get("link", ""),
            }
            for n in (t.news or [])[:limit]
        ]

    except Exception as e:
        return [{"error": str(e)}]


@mcp.tool()
def get_trade_setup(ticker: str) -> dict:
    return {
        "signals": get_asx_stock_signals(ticker),
        "risk": get_risk_parameters(ticker),
        "news": get_stock_news(ticker, 5),
    }


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
