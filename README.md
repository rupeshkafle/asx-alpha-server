# ASX Alpha Server

> MCP server delivering decision-ready ASX trading signals, risk metrics, and market intelligence for AI agents.

<p align="center">
  <img src="assets/logo.svg" width="140" />
</p>

---

## ⚡ Overview

ASX Alpha Server is a Model Context Protocol (MCP) server that provides structured, pre-computed market intelligence for Australian equities.

Instead of raw data, it returns **decision-ready outputs**:
- trading signals
- risk/reward profiles
- market regime context
- news and official announcements

Designed for LLM agents (GPT, Claude, etc.) and systematic workflows.

---

## 🚀 Features

- 📊 ASX 200 (XJO) market regime detection
- 📈 Stock signal engine (breakout, momentum, range, breakdown)
- ⚖️ Risk engine with R:R and trade verdicts
- 📰 News + catalyst headlines
- 🏛 ASX official announcements
- 🧠 Server-side computation (no client math errors)
- 🔁 Retry + fault tolerance
- ⚡ Lightweight caching

---

## 🧰 Tools

### Market Conditions
get_xjo_conditions()

### Stock Signals
get_asx_stock_signals("TLX")

### Risk Engine
get_risk_parameters("TLX")

### News
get_stock_news("TLX")

### ASX Announcements
get_asx_announcements("TLX")

### Full Trade Setup (recommended)
get_trade_setup("TLX")

Returns combined:
- signals
- risk
- news

---

## 🏗 Installation

git clone https://github.com/<your-username>/asx-alpha-server
cd asx-alpha-server

pip install -r requirements.txt

---

## ▶️ Run

python -m mcp_server.server

---

## 🔌 MCP Configuration

{
  "mcpServers": {
    "asx-alpha": {
      "command": "python",
      "args": ["-m", "mcp_server.server"]
    }
  }
}

---

## 🧪 Example Output

{
  "ticker": "TLX",
  "signal": "breakout",
  "confidence": 0.82,
  "rr": 3.1,
  "verdict": "proceed"
}

---

## ⚠️ Disclaimer

This project is for research and educational purposes only.
It does not constitute financial advice.

---

## 🧭 Roadmap

- ATR / volatility-based signals
- multi-timeframe trend model
- Redis caching
- multi-agent orchestration

---

## 🧑‍💻 Author

Built for MCP-native trading systems.