"""Portfolio data and local account-value history."""
import csv
import math
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path


METRICS = (
    ("Net liquidation", "NetLiquidation"),
    ("Cash balance", "TotalCashValue"),
    ("Buying power", "BuyingPower"),
    ("Excess liquidity", "ExcessLiquidity"),
    ("Daily P&L", "dailyPnL"),
    ("Unrealized P&L", "unrealizedPnL"),
    ("Realized P&L", "realizedPnL"),
)


def number(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and abs(value) < 1e100 else None


def formatted(value, currency="", decimals=2):
    value = number(value)
    return "—" if value is None else f"{value:,.{decimals}f} {currency}".rstrip()


def account_metrics(values, pnl):
    # IB sends the account currency on the main NetLiquidation field.
    net = next((item for item in values if item.tag == "NetLiquidation"
                and item.currency not in {"", "BASE"} and not item.modelCode), None)
    if net is None:
        return "", {}
    metrics = {item.tag: number(item.value) for item in values
               if item.currency == net.currency and not item.modelCode}
    if pnl:
        metrics.update({tag: number(getattr(pnl, tag)) for _, tag in METRICS[-3:]})
    return net.currency, metrics


class History:
    def __init__(self):
        folder = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        folder = folder / "gnome-portfolio-widget"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(folder / "history.sqlite3")
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
                account TEXT, currency TEXT, day TEXT, nav REAL NOT NULL,
                PRIMARY KEY (account, currency, day))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS money_weighted_returns (
                account TEXT, period_start TEXT, period_end TEXT, mwr REAL NOT NULL,
                currency TEXT, beginning_nav REAL, ending_nav REAL, net_contributions REAL,
                PRIMARY KEY (account, period_start, period_end))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS estimated_money_weighted_returns (
                account TEXT, period_start TEXT, period_end TEXT, mwr REAL NOT NULL,
                currency TEXT, beginning_nav REAL, ending_nav REAL, net_contributions REAL,
                PRIMARY KEY (account, period_start, period_end))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS inception_summary (
                account TEXT, period_start TEXT, period_end TEXT, currency TEXT,
                net_deposits REAL NOT NULL, pnl REAL NOT NULL,
                PRIMARY KEY (account, period_start, period_end))""")

            self.db.execute("""CREATE TABLE IF NOT EXISTS inception_mwr (
                account TEXT, period_start TEXT, period_end TEXT, mwr REAL,
                PRIMARY KEY (account, period_start, period_end))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS inception_income (
                account TEXT, period_start TEXT, period_end TEXT, dividends REAL,
                interest REAL, fees REAL, PRIMARY KEY (account, period_start, period_end))""")

    def cached_report_account(self):
        accounts = self.db.execute("SELECT DISTINCT account FROM inception_summary LIMIT 2").fetchall()
        return accounts[0][0] if len(accounts) == 1 else ""

    def record(self, account, currency, nav):
        with self.db:
            self.db.execute("""INSERT INTO snapshots VALUES (?, ?, ?, ?)
                ON CONFLICT(account, currency, day) DO UPDATE SET nav=excluded.nav""",
                (account, currency, datetime.now().date().isoformat(), nav))

    def import_csv(self, path, account, currency):
        rows = {}
        with open(path, newline="", encoding="utf-8-sig") as source:
            reader = csv.DictReader(source)
            if not {"date", "net_liquidation", "currency"} <= set(reader.fieldnames or []):
                raise ValueError("CSV needs date, net_liquidation and currency columns")
            for row in reader:
                try:
                    day = date.fromisoformat(row["date"] or "")
                    value = number(row["net_liquidation"])
                    if value is None or day > date.today() or row["currency"] != currency:
                        raise ValueError()
                except ValueError:
                    raise ValueError(f"Check date, value and {currency} currency on line {reader.line_num}") from None
                if day in rows:
                    raise ValueError(f"Duplicate date on line {reader.line_num}")
                rows[day] = value
        with self.db:
            result = self.db.executemany("INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?)",
                                         [(account, currency, day.isoformat(), nav)
                                          for day, nav in rows.items()])
        return result.rowcount

    def series(self, account, currency):
        return self.db.execute("""SELECT day, nav FROM snapshots
            WHERE account=? AND currency=? ORDER BY day""", (account, currency)).fetchall()


def sample_series(value, days):
    today = datetime.now().date()
    return [((today - timedelta(days=days - index - 1)).isoformat(),
             value * (0.88 + 0.12 * index / (days - 1)
                      + 0.017 * math.sin(index * 0.69) * math.sin(math.pi * index / (days - 1))))
            for index in range(days)]


def percent(numerator, denominator):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return number(100 * numerator / denominator)


def holding_metrics(item, nav=None, fx=None):
    """Express market exposure relative to NAV, with IBKR's account FX rates."""
    cost = number(item.averageCost)
    quantity = number(item.position)
    market = number(item.marketValue)
    unrealized = number(item.unrealizedPNL)
    contract = item.contract
    rate = (fx or {}).get(contract.currency)
    return {
        "id": contract.conId,
        "symbol": contract.localSymbol or contract.symbol,
        "currency": contract.currency,
        "type": contract.secType,
        "quantity": quantity,
        "weight": percent(market * rate if market is not None and rate else None, nav),
        "open_pnl": percent(unrealized, abs(cost * quantity))
        if contract.secType == "STK" and cost and quantity else None,
    }


def portfolio_open_pnl(positions, fx):
    """Cost-weighted unrealized return on the current equity positions."""
    total_cost = total_pnl = 0.0
    for item in positions:
        if item.contract.secType != "STK":
            continue
        rate = fx.get(item.contract.currency)
        cost, quantity, pnl = map(number, (item.averageCost, item.position, item.unrealizedPNL))
        if quantity == 0:
            continue
        if None in (rate, cost, quantity, pnl) or rate <= 0 or cost == 0:
            return None
        total_cost += abs(cost * quantity) * rate
        total_pnl += pnl * rate
    return percent(total_pnl, total_cost)
