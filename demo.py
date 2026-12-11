"""Synthetic fixtures shared by the desktop and panel demos."""
from datetime import date


def panel_sample(today=None):
    today = today or date.today()
    years = range(today.year - 3, today.year + 1)
    rates = (5.6, 12.4, -7.2, 8.3)
    gains = (420, 2860, -1840, 3510)
    contributions = (16000, 22000, 28000, 33879)
    returns = []
    opening = 0
    for index, year in enumerate(years):
        closing = opening + contributions[index] + gains[index]
        returns.append({
            "period": f"{year} YTD" if year == today.year else str(year),
            "end": today.isoformat() if year == today.year else f"{year}-12-31",
            "estimated": True, "mwr": rates[index], "pnl": gains[index], "currency": "USD",
            "beginning_nav": opening, "ending_nav": closing, "net_contributions": contributions[index],
        })
        opening = closing
    return {
        "status": "demo",
        "ratios": {"daily": 0.88, "unrealized": 8.14, "exposure": 93.7, "cash": 6.3, "liquidity": 51.9},
        "holdings_available": True,
        "holdings": [
            {"id": 1, "symbol": "SPY", "type": "STK", "currency": "USD", "quantity": 110,
             "weight": 56.76, "open_pnl": 10.75},
            {"id": 2, "symbol": "MSFT", "type": "STK", "currency": "USD", "quantity": 90,
             "weight": 26.53, "open_pnl": 3.66},
            {"id": 3, "symbol": "AGG", "type": "STK", "currency": "USD", "quantity": 114,
             "weight": 10.44, "open_pnl": 3.34},
        ],
        "inception": {"start": f"{today.year - 3}-01-01", "end": today.isoformat(), "currency": "USD",
                      "mwr": 17.4, "net_deposits": 99879, "pnl": sum(gains), "dividends": 2270,
                      "interest": 145, "fees": -112},
        "returns": returns,
        "movers": {
            "session": today.isoformat(), "coverage": 6, "total": 6,
            "winners": [{"symbol": symbol, "change": change, "funds": ["Sample watchlist"]}
                        for symbol, change in (("NVDA", 3.21), ("AAPL", 1.88), ("MSFT", 0.74))],
            "losers": [{"symbol": symbol, "change": change, "funds": ["Sample watchlist"]}
                       for symbol, change in (("AMZN", -2.31), ("META", -1.05), ("TSLA", -0.62))],
        },
    }
