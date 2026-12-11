# GNOME Portfolio Widget

[![Checks](https://github.com/gwyacnt/gnome-portfolio-widget/actions/workflows/checks.yml/badge.svg)](https://github.com/gwyacnt/gnome-portfolio-widget/actions/workflows/checks.yml)
[![GNOME Shell 48](https://img.shields.io/badge/GNOME_Shell-48-4A86CF?logo=gnome&logoColor=white)](https://www.gnome.org/)
[![Issues](https://img.shields.io/github/issues/gwyacnt/gnome-portfolio-widget)](https://github.com/gwyacnt/gnome-portfolio-widget/issues)

A read-only Interactive Brokers portfolio widget for the GNOME top bar. See daily and unrealized P&L as percentages at a glance. Open the dropdown for holdings, watchlist movers, and investment performance. The companion window includes price charts and saved account history.

## Demo

The screenshots and demo use synthetic data. Try it without an IBKR account or login.

<img src="docs/demo-panel.png" alt="GNOME top-bar dropdown showing sample annual returns and inception gains" width="370">

| Holdings and live metrics | Performance by year and since inception |
|---|---|
| ![Sample holdings and account metrics in the companion window](docs/demo-holdings.png) | ![Sample annual and inception returns in the companion window](docs/demo-performance.png) |

~~~sh
./launch --demo
~~~

To try the panel dropdown, use `./install-extension --demo` in the setup below.

## What it tracks

| View | Metrics | Source |
|---|---|---|
| Top bar | Unrealized P&L as a percentage of open stock and ETF cost. Daily P&L as a percentage of current net liquidation value. | TWS or IB Gateway |
| Overview | Cash, gross position value and excess liquidity as percentages of account value | TWS or IB Gateway |
| Holdings | Search by symbol, security type or currency. See position exposure, open stock P&L and individual price charts. | TWS or IB Gateway |
| Movers | Three gainers and three losers from an optional USD watchlist. Symbols shared across groups appear once. | TWS historical bars |
| Returns | Calendar-year and inception money-weighted return, P&L in the account currency, deposits and transfers, dividends, interest, and fees | PortfolioAnalyst CSV |
| Account value | Monthly values from the report and snapshots taken while connected | Local history |

## Install

Requires Linux, GNOME Shell 48 for the panel, and Python 3.11 or newer. The companion window uses GTK 3 and X11 or XWayland. On Debian or Ubuntu, install the system packages first:

~~~sh
sudo apt install python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0
git clone https://github.com/gwyacnt/gnome-portfolio-widget.git
cd gnome-portfolio-widget
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
~~~

For the GNOME panel:

~~~sh
./install-extension --demo
~~~

Sign out and back in once if GNOME hasn't discovered the extension, then run:

~~~sh
gnome-extensions enable gnome-portfolio-widget@local
~~~

Use `./install-extension --port 7496` to replace the demo configuration with live data. The port must match your local TWS or IB Gateway socket setting. For TWS, the usual live and paper defaults are `7496` and `7497`. In TWS, enable socket clients in **Global Configuration → API → Settings** and keep **Read-Only API** enabled. An unused positive client ID can be set with `--client-id`. [IBKR socket setup](https://interactivebrokers.github.io/tws-api/initial_setup.html)

To apply a configuration change, toggle the extension:

~~~sh
gnome-extensions disable gnome-portfolio-widget@local &&
gnome-extensions enable gnome-portfolio-widget@local
~~~

Changes to the extension's JavaScript require a fresh GNOME Shell session on Wayland. The companion window can also run by itself with `./launch --connect --port 7496 --client-id 19513`. Keep the clone in its original location or rerun the installer after moving it.

### Optional watchlist

Copy [the example](watchlist.example.json) to `watchlist.json`, replace the example groups and symbols with your own, then run `./install-extension --port 7496 --watchlist watchlist.json`. The app tracks up to 24 unique USD stock symbols. The tab ranks price changes among those symbols and shows quote coverage. An ETF's complete holdings require a separate constituent data source.

## Import performance

In IBKR PortfolioAnalyst, export **Default Reports → Since Inception → Detailed CSV** with monthly periods for the same account. Open **Portfolio Details → Performance → Import Since Inception CSV**. On the first import, connect to confirm the account. Saved performance and repeat imports for the previously imported account work with TWS closed.

The importer checks account identity, ending NAV, and the sum of dated cash flows against the report. It uses the report's NAV and cash-flow dates to calculate a Modified Dietz MWR estimate. P&L in account currency equals ending NAV minus beginning NAV minus net deposits and transfers. Historical price and quote availability depends on your IBKR market-data permissions.

Data stays local under `$XDG_DATA_HOME/gnome-portfolio-widget/`, usually `~/.local/share/gnome-portfolio-widget/`. The demo never connects to TWS or saves snapshots. The live widget reads positions and historical prices through the authenticated local TWS or IB Gateway session. It has no trading controls.

## Project trackers

| Tracker | Where to look |
|---|---|
| Build and demo data checks | [GitHub Actions](https://github.com/gwyacnt/gnome-portfolio-widget/actions/workflows/checks.yml) |
| Bugs and feature requests | [Issues](https://github.com/gwyacnt/gnome-portfolio-widget/issues) |
| Change history | [Commits](https://github.com/gwyacnt/gnome-portfolio-widget/commits/main/) |
