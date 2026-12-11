"""Stream a local, percentage-only summary to the GNOME extension."""
import argparse
import asyncio
import json
from time import monotonic
from datetime import date

from ib_async import IB, StartupFetch

from demo import panel_sample
from etf_movers import fetch_movers, load_watchlist
from performance import calendar_returns, inception_summary
from portfolio import History, account_metrics, holding_metrics, number, percent, portfolio_open_pnl


def publish(**payload):
    print(json.dumps(payload, allow_nan=False), flush=True)


async def stream(port, client_id, watchlist):
    history = History()
    account = history.cached_report_account()
    last_snapshot = None
    movers = None
    movers_due = 0.0
    while True:
        broker = IB()
        healthy = True
        movers_task = None
        portfolio_available = True

        def connection_notice(_, code, message, *_args):
            nonlocal healthy, portfolio_available
            if code in {1100, 1101, 2110, 1300}:
                healthy = False
            if code in {2100, 2101}:
                # The details window may select another managed account.
                portfolio_available = False

        broker.errorEvent += connection_notice
        broker.RaiseRequestErrors = True
        try:
            await broker.connectAsync("127.0.0.1", port, clientId=client_id,
                                      readonly=True, fetchFields=StartupFetch(0), timeout=8)
            accounts = broker.managedAccounts()
            if not accounts:
                raise RuntimeError("TWS returned no accounts")
            account = accounts[0]
            await asyncio.wait_for(broker.reqAccountSummaryAsync(), 12)
            try:
                await asyncio.wait_for(broker.reqAccountUpdatesAsync(account), 8)
            except Exception:
                portfolio_available = False
            broker.reqPnL(account)
            while broker.isConnected() and healthy:
                if movers_task is not None and movers_task.done():
                    fetched = movers_task.result()
                    if fetched["coverage"] or movers is None:
                        movers = fetched
                    movers_task = None
                if watchlist and movers_task is None and monotonic() >= movers_due:
                    movers_task = asyncio.create_task(fetch_movers(broker, watchlist))
                    movers_due = monotonic() + 600
                values = await broker.accountSummaryAsync(account)
                account_values = broker.accountValues(account) if portfolio_available else []
                ready = not any(item.tag.lower() == "accountready" and item.value.lower() == "false"
                                for item in account_values)
                currency, metrics = account_metrics(values, next(iter(broker.pnl(account)), None))
                nav = metrics.get("NetLiquidation")
                snapshot = (account, currency, date.today(), nav)
                if ready and nav is not None and snapshot != last_snapshot:
                    history.record(account, currency, nav)
                    last_snapshot = snapshot
                summary = {
                    "daily": percent(metrics.get("dailyPnL"), nav),
                    "cash": percent(metrics.get("TotalCashValue"), nav),
                    "liquidity": percent(metrics.get("ExcessLiquidity"), nav),
                    "exposure": percent(metrics.get("GrossPositionValue"), nav),
                }
                holdings = []
                if ready and portfolio_available:
                    rates = {item.currency: number(item.value) for item in account_values
                             if item.tag == "ExchangeRate" and not item.modelCode}
                    rates[currency] = 1.0
                    positions = broker.portfolio(account)
                    summary["unrealized"] = portfolio_open_pnl(positions, rates)
                    holdings = [holding_metrics(item, nav, rates) for item in positions]
                    holdings.sort(key=lambda item: (-abs(item["weight"] or 0), item["symbol"]))
                returns = calendar_returns(history.db, account)
                publish(status="connected" if ready else "waiting",
                        ratios=summary if ready else {}, holdings=holdings,
                        holdings_available=portfolio_available and ready, movers=movers, watchlist=bool(watchlist),
                        inception=inception_summary(history.db, account),
                        returns=[{key: row[key] for key in ("period", "mwr", "end", "estimated", "partial", "pnl", "currency") if key in row}
                                 for row in returns])
                await asyncio.sleep(4)
        except Exception:
            pass
        finally:
            if movers_task is not None:
                movers_task.cancel()
                await asyncio.gather(movers_task, return_exceptions=True)
            broker.disconnect()
        if not account:
            account = history.cached_report_account()
        returns = calendar_returns(history.db, account)
        publish(status="offline", movers=movers, watchlist=bool(watchlist), inception=inception_summary(history.db, account),
                returns=[{key: row[key] for key in ("period", "mwr", "end", "estimated", "partial", "pnl", "currency") if key in row}
                         for row in returns])
        await asyncio.sleep(15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7496)
    parser.add_argument("--client-id", type=int, default=19512)
    parser.add_argument("--watchlist")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if args.demo:
        import time
        while True:
            publish(**panel_sample())
            time.sleep(4)
    asyncio.run(stream(args.port, args.client_id, load_watchlist(args.watchlist)))
