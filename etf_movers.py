"""Daily share-price changes for an optional USD watchlist."""
import asyncio
import json
import re

from ib_async import Stock
from ib_async.ib import RequestError

from portfolio import number, percent


def load_watchlist(path):
    if path is None:
        return {}
    with open(path, encoding="utf-8") as file:
        watchlist = json.load(file)
    if not isinstance(watchlist, dict) or any(
        not isinstance(name, str) or not name.strip() or not isinstance(symbols, list)
        or any(not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9 .-]{1,12}", symbol)
               for symbol in symbols)
        for name, symbols in watchlist.items()
    ):
        raise ValueError("Watchlist must map group names to arrays of uppercase USD stock symbols")
    if len(set().union(*watchlist.values())) > 24:
        raise ValueError("Use at most 24 unique symbols")
    return watchlist


async def fetch_movers(broker, watchlist):
    symbols = tuple(sorted(set().union(*watchlist.values())))

    async def quote(symbol):
        try:
            bars = await broker.reqHistoricalDataAsync(
                Stock(symbol, "SMART", "USD"), "", "5 D", "1 day", "TRADES", True, timeout=12)
        except (RequestError, ConnectionError):
            return None
        if len(bars) < 2:
            return None
        previous = number(bars[-2].close)
        recent = number(bars[-1].close)
        change = percent(recent - previous, previous) if None not in (recent, previous) else None
        if change is not None:
            return {"symbol": symbol, "change": change, "session": bars[-1].date.isoformat(),
                    "funds": [name for name, members in watchlist.items() if symbol in members]}
        return None

    quotes = [row for row in await asyncio.gather(*(quote(symbol) for symbol in symbols)) if row]
    session = max((row["session"] for row in quotes), default=None)
    comparable = [row for row in quotes if row["session"] == session]
    winners = sorted((row for row in comparable if row["change"] > 0),
                     key=lambda row: (-row["change"], row["symbol"]))[:3]
    losers = sorted((row for row in comparable if row["change"] < 0),
                    key=lambda row: (row["change"], row["symbol"]))[:3]
    return {"session": session, "coverage": len(comparable), "total": len(symbols),
            "winners": winners, "losers": losers}
