#!/usr/bin/env python3
"""Read-only GTK portfolio monitor for Interactive Brokers TWS."""
import argparse
import asyncio
import copy
import sqlite3
from datetime import date, datetime

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk
from ib_async import IB, StartupFetch

from demo import panel_sample
from performance import AMOUNTS, calendar_returns, import_portfolioanalyst, inception_summary
from portfolio import History, METRICS, account_metrics, formatted, holding_metrics, number, sample_series


CSS = b"""
window, notebook > stack { background: #111827; color: #e5ecf6; }
.header { font-size: 24px; font-weight: bold; color: #f1f5f9; }
.subtle { color: #aab9cf; }
.card { background: #1d293c; border-radius: 8px; padding: 9px; }
.metric { font-size: 15px; font-weight: bold; color: #f1f5f9; }
.positive { color: #67e8ac; }
.negative { color: #ff9a9a; }
treeview.view { background-color: #182336; color: #e5ecf6; }
treeview.view:selected { background-color: #245c76; color: #fff; }
notebook > header { background: #1d293c; color: #e5ecf6; }
notebook tab label { color: #b6c8e0; }
notebook tab:checked { box-shadow: inset 0 -3px #69e3cb; }
notebook tab:checked label { color: #f1f5f9; }
treeview header button { background: #24334a; color: #d7e5f7; border-color: #34445b; }
treeview header button label { color: #d7e5f7; }
"""


def button(label, callback):
    widget = Gtk.Button(label=label)
    widget.connect("clicked", callback)
    return widget


def label(text="", style=""):
    widget = Gtk.Label(label=text, xalign=0)
    if style:
        widget.get_style_context().add_class(style)
    return widget


class Chart(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.points = []
        self.currency = ""
        self.empty = ""
        self.set_size_request(280, 172)
        self.connect("draw", self.draw_chart)

    def update(self, points=(), currency="", empty=""):
        self.points, self.currency, self.empty = list(points), currency, empty
        self.queue_draw()

    def draw_chart(self, _, cr):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(.094, .137, .212)
        cr.paint()
        cr.set_font_size(11)
        cr.set_source_rgb(.67, .73, .81)
        if not self.points:
            cr.move_to(16, 28)
            cr.show_text(self.empty)
            return
        values = [value for _, value in self.points]
        dates = [date.fromisoformat(day).toordinal() for day, _ in self.points]
        low, high = min(values), max(values)
        padding = max(abs(high) * .002, .01) if high == low else (high - low) * .12
        low, high = low - padding, high + padding
        left = max(cr.text_extents(formatted(value, self.currency)).width
                   for value in (low, high)) + 26
        right, top, bottom = max(left + 1, width - 18), 20, height - 31
        for line in range(4):
            y = top + (bottom - top) * line / 3
            cr.set_source_rgb(.23, .29, .38)
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            cr.set_source_rgb(.67, .73, .81)
            cr.move_to(9, y + 4)
            cr.show_text(formatted(high - (high - low) * line / 3, self.currency))
        span = dates[-1] - dates[0]
        cr.set_source_rgb(.41, .89, .80)
        cr.set_line_width(2)
        for index, (day, value) in enumerate(zip(dates, values)):
            x = left + (right - left) * ((day - dates[0]) / span if span else .5)
            y = bottom - (bottom - top) * (value - low) / (high - low)
            if index:
                cr.line_to(x, y)
            else:
                cr.move_to(x, y)
        cr.stroke()
        cr.arc(x, y, 3, 0, 6.2832)
        cr.fill()
        cr.set_source_rgb(.67, .73, .81)
        start, end = self.points[0][0], self.points[-1][0]
        cr.move_to(left, height - 10)
        cr.show_text(start)
        if span:
            cr.move_to(right - cr.text_extents(end).width, height - 10)
            cr.show_text(end)


class PortfolioWidget(Gtk.Window):
    def __init__(self, args):
        super().__init__(title="IBKR Portfolio")
        self.desktop = args.desktop
        self.expanded = not self.desktop
        self.autoconnect = self.desktop
        self.retry_at = 0
        self.set_default_size(485 if self.desktop else 850, 265 if self.desktop else 620)
        self.set_role("ibkr-portfolio-widget")
        self.connect("destroy", self.close)
        self.args = args
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ib = None
        self.account = ""
        self.ready = self.demo = False
        self.connection_task = self.price_task = None
        self.last_rows = []
        self.contracts = {}
        self.last_snapshot = None
        self.updating_accounts = False
        self.history = None if args.no_record or args.demo else History()

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=11)
        root.set_border_width(14)
        self.add(root)
        header = Gtk.Box(spacing=10)
        header.pack_start(label("IBKR Portfolio", "header"), True, True, 0)
        pin = Gtk.CheckButton(label="Pin")
        pin.connect("toggled", self.pin_window)
        pin.set_active(self.desktop)
        header.pack_start(pin, False, False, 0)
        self.details_button = button("Compact" if self.expanded else "Details", self.toggle_details)
        header.pack_start(self.details_button, False, False, 0)
        root.pack_start(header, False, False, 0)

        controls = Gtk.Box(spacing=8)
        controls.pack_start(label("TWS port"), False, False, 0)
        self.port = Gtk.SpinButton.new_with_range(1, 65535, 1)
        self.port.set_value(args.port)
        controls.pack_start(self.port, False, False, 0)
        self.connect_button = button("Connect", self.toggle_connection)
        controls.pack_start(self.connect_button, False, False, 0)
        self.demo_button = button("Demo", self.show_demo)
        controls.pack_start(self.demo_button, False, False, 0)
        self.accounts = Gtk.ComboBoxText()
        self.accounts.connect("changed", self.change_account)
        controls.pack_end(self.accounts, False, False, 0)
        root.pack_start(controls, False, False, 0)
        self.status = label("Disconnected · Connect to a running TWS session", "subtle")
        self.status.set_ellipsize(3)
        root.pack_start(self.status, False, False, 0)

        metrics = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        self.metric_labels = {}
        for index, (title, key) in enumerate(METRICS):
            tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            tile.get_style_context().add_class("card")
            tile.pack_start(label(title, "subtle"), False, False, 0)
            metric = label("—", "metric")
            tile.pack_start(metric, False, False, 0)
            metrics.attach(tile, index % 4, index // 4, 1, 1)
            self.metric_labels[key] = metric
        root.pack_start(metrics, False, False, 0)

        self.tabs = Gtk.Notebook()
        self.tabs.set_no_show_all(not self.expanded)
        root.pack_start(self.tabs, True, True, 0)
        self.store = Gtk.ListStore(int, str, str, str, str, str, str, str, str)
        self.table = Gtk.TreeView(model=self.store)
        for index, title in enumerate(("Holding", "Type / CCY", "Quantity", "Avg cost",
                                       "Price", "Market value", "Unrealized P&L", "Open P&L %"), 1):
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
            column.set_resizable(True)
            self.table.append_column(column)
        self.table.get_selection().connect("changed", self.selection_changed)
        self.table.connect("row-activated", self.open_holding)
        scroller = Gtk.ScrolledWindow()
        scroller.add(self.table)
        self.tabs.append_page(scroller, Gtk.Label(label="Holdings"))

        prices = self.tab_panel("Holding history")
        price_controls = Gtk.Box(spacing=8)
        self.securities = Gtk.ComboBoxText()
        self.securities.connect("changed", self.selection_changed)
        price_controls.pack_start(self.securities, True, True, 0)
        self.periods = Gtk.ComboBoxText()
        for duration in ("1 M", "3 M", "6 M", "1 Y"):
            self.periods.append_text(duration)
        self.periods.set_active(1)
        price_controls.pack_start(self.periods, False, False, 0)
        self.load_button = button("Load prices", self.load_prices)
        price_controls.pack_start(self.load_button, False, False, 0)
        prices.pack_start(price_controls, False, False, 0)
        self.price_chart = Chart()
        prices.pack_start(self.price_chart, True, True, 0)
        self.price_status = label("Daily prices for the selected holding", "subtle")
        self.price_status.set_line_wrap(True)
        prices.pack_start(self.price_status, False, False, 0)

        history = self.tab_panel("Account value")
        self.nav_chart = Chart()
        history.pack_start(self.nav_chart, True, True, 0)
        self.nav_status = label("Daily net liquidation snapshots · Includes deposits and withdrawals", "subtle")
        history.pack_start(self.nav_status, False, False, 0)
        performance = self.tab_panel("Performance")
        self.return_grid = Gtk.Grid(row_spacing=9, column_spacing=22)
        returns_scroll = Gtk.ScrolledWindow()
        returns_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        returns_scroll.set_min_content_height(145)
        returns_scroll.add(self.return_grid)
        performance.pack_start(label("Calendar-year returns", "subtle"), False, False, 0)
        performance.pack_start(returns_scroll, True, True, 0)
        self.inception_heading = label("Since inception", "subtle")
        performance.pack_start(self.inception_heading, False, False, 0)
        self.inception_grid = Gtk.Grid(column_spacing=22, row_spacing=6)
        self.inception_values = {}
        for index, (key, title) in enumerate((
            ("mwr", "Inception MWR"), ("net_deposits", "Net deposits & transfers"),
            ("pnl", "Inception P&L"), ("dividends", "Dividends"),
            ("interest", "Interest"), ("fees", "Fees & commissions"),
        )):
            column, row = index % 3, 2 * (index // 3)
            self.inception_grid.attach(label(title, "subtle"), column, row, 1, 1)
            value = label("—", "metric")
            self.inception_grid.attach(value, column, row + 1, 1, 1)
            self.inception_values[key] = value
        performance.pack_start(self.inception_grid, False, False, 0)
        self.returns_button = button("Import Since Inception CSV", self.import_performance)
        performance.pack_start(self.returns_button, False, False, 0)
        self.returns_status = label("PortfolioAnalyst · Select the same account in the report", "subtle")
        self.returns_status.set_line_wrap(True)
        performance.pack_start(self.returns_status, False, False, 0)
        self.reset_views()
        GLib.timeout_add(25, self.poll_io)
        GLib.timeout_add_seconds(2, self.refresh)
        if args.demo:
            self.show_demo()
        elif args.connect:
            self.start_connection()

    def pin_window(self, item):
        active = item.get_active()
        self.set_keep_above(active)
        if active:
            self.stick()
        else:
            self.unstick()

    def toggle_details(self, *_):
        self.expanded = not self.expanded
        self.tabs.set_no_show_all(not self.expanded)
        if self.expanded:
            self.tabs.show_all()
            self.resize(850, 620)
        else:
            self.tabs.hide()
            self.resize(485, 265)
        self.details_button.set_label("Compact" if self.expanded else "Details")

    def tab_panel(self, name):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.set_border_width(10)
        self.tabs.append_page(panel, Gtk.Label(label=name))
        return panel

    def poll_io(self):
        self.loop.call_soon(self.loop.stop)
        self.loop.run_forever()
        return True

    def toggle_connection(self, *_):
        if self.ib is not None or self.connection_task and not self.connection_task.done():
            self.autoconnect = False
            self.stop_connection()
            self.status.set_text("Disconnected")
            return
        self.autoconnect = self.desktop
        self.start_connection()

    def start_connection(self, account=""):
        self.stop_connection()
        self.retry_at = GLib.get_monotonic_time() + 30_000_000
        self.demo = False
        self.port.set_sensitive(False)
        self.demo_button.set_sensitive(False)
        self.connect_button.set_label("Disconnect")
        port = self.port.get_value_as_int()
        self.status.set_text(f"Connecting to localhost:{port}…")
        self.connection_task = self.loop.create_task(self.connect_tws(port, account))

    async def connect_tws(self, port, account):
        ib = self.ib = IB()
        ib.RaiseRequestErrors = True
        try:
            await ib.connectAsync("127.0.0.1", port, clientId=self.args.client_id,
                                  timeout=8, readonly=True, fetchFields=StartupFetch(0))
            accounts = ib.managedAccounts()
            if not accounts:
                raise RuntimeError("TWS returned no managed accounts")
            self.account = account if account in accounts else accounts[0]
            self.populate_accounts(accounts, self.account)
            self.status.set_text("TWS connected · Downloading account and portfolio…")
            await asyncio.wait_for(ib.reqAccountUpdatesAsync(self.account), 12)
            ib.reqPnL(self.account)
        except Exception as error:
            if self.ib is ib:
                self.stop_connection(cancel_setup=False)
                detail = str(error) or "The connection or account download timed out."
                self.status.set_text(f"Connection failed · {detail}")
            return
        ib.disconnectedEvent += self.connection_lost
        ib.errorEvent += self.broker_message
        self.ready = True
        self.returns_button.set_sensitive(self.history is not None)
        self.render_performance()
        self.status.set_text(f"Connected read-only · localhost:{port}")
        self.refresh()
        if self.args.holding is not None:
            if self.securities.set_active_id(str(self.args.holding)):
                self.tabs.set_current_page(1)
                self.load_prices()
            else:
                self.status.set_text("Connected read-only · This holding is no longer available")

    def populate_accounts(self, accounts, active):
        self.updating_accounts = True
        self.accounts.remove_all()
        for account in accounts:
            self.accounts.append(account, account)
        self.accounts.set_active_id(active)
        self.updating_accounts = False

    def change_account(self, combo):
        account = combo.get_active_id()
        if not self.updating_accounts and self.ready and account and account != self.account:
            self.start_connection(account)

    def connection_lost(self):
        self.stop_connection()
        self.status.set_text("TWS disconnected · Click Connect to resume")

    def broker_message(self, request_id, code, message, *_):
        if code in {1100, 2110}:
            self.ready = False
            self.status.set_text("TWS lost its connection to IBKR · Values may be stale")
        elif code in {1101, 1300, 2100, 2101}:
            self.connection_lost()
        elif code == 1102:
            self.ready = True
            self.status.set_text("IBKR connection restored")

    def stop_connection(self, cancel_setup=True):
        self.ready = False
        if cancel_setup and self.connection_task and not self.connection_task.done():
            self.connection_task.cancel()
        if self.price_task and not self.price_task.done():
            self.price_task.cancel()
        if self.ib is not None:
            ib, self.ib = self.ib, None
            if ib.disconnectedEvent:
                ib.disconnectedEvent -= self.connection_lost
            ib.disconnect()
        self.port.set_sensitive(True)
        self.demo_button.set_sensitive(True)
        self.connect_button.set_label("Connect")
        self.account = ""
        self.populate_accounts([], "")
        self.reset_views()

    def report_account(self):
        return self.account or (self.history.cached_report_account() if self.history else "")

    def render_saved_nav(self):
        account = self.report_account()
        saved = inception_summary(self.history.db, account) if self.history and account else None
        if saved:
            currency = saved["currency"]
            points = self.history.series(account, currency)
            self.nav_chart.update(points, currency)
            self.nav_status.set_text(f"{len(points)} saved account values · Includes deposits and withdrawals")
            return
        self.nav_chart.update(empty="Account snapshots will appear here")
        self.nav_status.set_text("Daily net liquidation snapshots · Includes deposits and withdrawals")

    def render_performance(self):
        account = self.report_account()
        sample = panel_sample() if self.demo else None
        inception = (sample["inception"] if sample else
            inception_summary(self.history.db, account) if self.history and account else None) or {}
        title = f"Since inception · {inception['start']} to {inception['end']}" if inception else "Since inception"
        self.inception_heading.set_text(title)
        mwr = inception.get("mwr")
        self.inception_values["mwr"].set_text("—" if mwr is None else f"≈ {mwr:+.2f}%")
        self.inception_values["mwr"].set_tooltip_text("Modified Dietz return for the full period")
        for key in ("net_deposits", "pnl", "dividends", "interest", "fees"):
            self.inception_values[key].set_text(formatted(inception.get(key), inception.get("currency", "")))
        points = sample["returns"] if sample else calendar_returns(self.history.db, account) if self.history else [
            {"period": str(year) if year != date.today().year else f"{year} YTD"}
            for year in range(date.today().year - 3, date.today().year + 1)
        ]
        for child in self.return_grid.get_children():
            self.return_grid.remove(child)
        for column, heading in enumerate(("Period", "MWR", "P&L", "Beginning NAV", "Ending NAV", "Net contributions")):
            self.return_grid.attach(label(heading, "subtle"), column, 0, 1, 1)
        for index, point in enumerate(points, 1):
            title = point["period"]
            period = label(title + (" (partial)" if point.get("partial") else ""))
            end = point.get("end")
            period.set_tooltip_text(f"Through {end}" if title.endswith("YTD") and end else None)
            amount = point.get("mwr")
            marker = "≈ " if point.get("estimated") else ""
            mwr_cell = label("—" if amount is None else f"{marker}{amount:+.2f}%")
            if marker:
                mwr_cell.set_tooltip_text("Modified Dietz estimate")
            cells = [period, mwr_cell, label(formatted(point.get("pnl"), point.get("currency", "")))]
            cells.extend(label(formatted(point.get(key), point.get("currency", ""))) for key in AMOUNTS)
            for column, cell in enumerate(cells):
                self.return_grid.attach(cell, column, index, 1, 1)
        self.return_grid.show_all()

    def import_performance(self, *_):
        account = self.report_account()
        if not account or not self.history:
            return
        chooser = Gtk.FileChooserDialog(title=f"Import PortfolioAnalyst Since Inception CSV into {account}",
                                        transient_for=self, action=Gtk.FileChooserAction.OPEN)
        chooser.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Import", Gtk.ResponseType.ACCEPT)
        response = chooser.run()
        path = chooser.get_filename()
        chooser.destroy()
        if response == Gtk.ResponseType.ACCEPT and path:
            try:
                _, months = import_portfolioanalyst(self.history.db, path, account)
                message = f"Updated returns, inception totals and {months} monthly NAV points"
                self.last_snapshot = None
            except (OSError, sqlite3.Error, ValueError) as error:
                self.returns_status.set_text(str(error))
            else:
                self.returns_status.set_text(message)
                self.render_performance()
                self.render_saved_nav()

    def reset_views(self):
        self.returns_button.set_sensitive(bool(self.report_account()) and self.history is not None)
        self.render_performance()
        self.last_snapshot = None
        self.render_metrics("", {})
        self.render_holdings([])
        self.price_chart.update(empty="Select a holding and load its prices")
        self.price_status.set_text("Daily prices for the selected holding")
        self.render_saved_nav()

    def render_metrics(self, currency, metrics):
        for key, widget in self.metric_labels.items():
            value = metrics.get(key)
            widget.set_text(formatted(value, currency))
            style = widget.get_style_context()
            style.remove_class("positive")
            style.remove_class("negative")
            if key.endswith("PnL") and value:
                style.add_class("positive" if value > 0 else "negative")

    def render_holdings(self, rows):
        if rows == self.last_rows:
            return
        selected = self.securities.get_active_id()
        old_ids = list(self.contracts)
        self.last_rows = rows
        self.contracts = {key: contract for key, contract, _ in rows}
        self.store.clear()
        for key, _, fields in rows:
            self.store.append([key, *fields])
        if old_ids != list(self.contracts):
            self.securities.remove_all()
            for key, _, fields in rows:
                self.securities.append(str(key), f"{fields[0]} · {fields[1]}")
            if not selected or not self.securities.set_active_id(selected):
                self.securities.set_active(0)
            self.selection_changed()

    def selection_changed(self, *_):
        self.load_button.set_sensitive(bool(self.securities.get_active_id())
                                       and not (self.price_task and not self.price_task.done()))

    def open_holding(self, view, path, column):
        self.securities.set_active_id(str(self.store[path][0]))
        self.tabs.set_current_page(1)

    def refresh(self):
        if self.autoconnect and self.ib is None and GLib.get_monotonic_time() >= self.retry_at:
            self.start_connection()
        if not self.ready:
            return True
        values = self.ib.accountValues(self.account)
        if any(item.tag.lower() == "accountready" and item.value.lower() == "false" for item in values):
            self.status.set_text("IBKR is refreshing the account · Values may be stale")
            return True
        if self.status.get_text().startswith("IBKR is refreshing"):
            self.status.set_text("Connected read-only")
        pnl = next(iter(self.ib.pnl(self.account)), None)
        currency, metrics = account_metrics(values, pnl)
        self.render_metrics(currency, metrics)
        rows = []
        for item in self.ib.portfolio(self.account):
            contract = item.contract
            open_pnl = holding_metrics(item)["open_pnl"]
            fields = (
                contract.localSymbol or contract.symbol, f"{contract.secType} / {contract.currency}",
                formatted(item.position, decimals=6).rstrip("0").rstrip("."),
                formatted(item.averageCost), formatted(item.marketPrice),
                formatted(item.marketValue), formatted(item.unrealizedPNL),
                "—" if open_pnl is None else f"{open_pnl:+.2f}%",
            )
            rows.append((contract.conId, contract, fields))
        rows.sort(key=lambda row: (row[2][0], row[0]))
        self.render_holdings(rows)
        nav = metrics.get("NetLiquidation")
        snapshot = (self.account, currency, date.today(), nav)
        if self.history and nav is not None and snapshot != self.last_snapshot:
            try:
                self.history.record(self.account, currency, nav)
                points = self.history.series(self.account, currency)
            except sqlite3.Error as error:
                self.nav_status.set_text(f"Could not save local history · {error}")
            else:
                self.last_snapshot = snapshot
                self.nav_chart.update(points, currency)
                self.nav_status.set_text(
                    f"{len(points)} recorded days · Includes deposits and withdrawals")
        elif not self.history:
            self.nav_chart.update(empty="Snapshot recording is disabled")
        return True

    def load_prices(self, *_):
        active = self.securities.get_active_id()
        if not active:
            return
        key = int(active)
        duration = self.periods.get_active_text()
        if self.demo:
            days = {"1 M": 30, "3 M": 90, "6 M": 180, "1 Y": 365}[duration]
            self.price_chart.update(sample_series({1: 541, 2: 309, 3: 96}[key], days), "USD")
            self.price_status.set_text("Demo prices · Synthetic daily closes")
        elif self.ready:
            self.load_button.set_sensitive(False)
            self.price_task = self.loop.create_task(self.fetch_prices(self.contracts[key], duration))

    async def fetch_prices(self, contract, duration):
        contract = copy.copy(contract)
        if not contract.exchange:
            contract.exchange = "SMART" if contract.secType in {"STK", "OPT"} else contract.primaryExchange
        name = contract.localSymbol or contract.symbol
        source = "MIDPOINT" if contract.secType == "CASH" else "TRADES"
        self.price_chart.update(empty=f"Loading {name}…")
        self.price_status.set_text(f"{name} · {duration} · Daily {source.lower()}")
        try:
            if not contract.exchange:
                matches = await asyncio.wait_for(self.ib.reqContractDetailsAsync(contract), 12)
                if len(matches) != 1:
                    raise ValueError("TWS did not identify a unique exchange for this holding")
                contract = matches[0].contract
            bars = await self.ib.reqHistoricalDataAsync(
                contract, "", duration, "1 day", source, True, timeout=20)
            points = sorted((bar.date.isoformat(), close) for bar in bars
                            if isinstance(bar.date, date) and not isinstance(bar.date, datetime)
                            and (close := number(bar.close)) is not None)
            self.price_chart.update(points, contract.currency, "No daily prices returned")
            if len(points) > 1 and points[0][1] > 0:
                move = 100 * (points[-1][1] / points[0][1] - 1)
                self.price_status.set_text(f"{name} · {duration} · Price change {move:+.2f}%")
            if not points:
                self.price_status.set_text("No prices returned · Check market data access and try again")
        except Exception as error:
            self.price_chart.update(empty="Price history unavailable")
            self.price_status.set_text(str(error) or "Historical data request timed out")
        finally:
            self.price_task = None
            self.selection_changed()

    def show_demo(self, *_):
        self.autoconnect = False
        self.stop_connection()
        self.demo = True
        self.render_performance()
        self.status.set_text("Demo · Sample data")
        self.render_metrics("USD", dict(zip((key for _, key in METRICS),
                                              (104829, 6560, 18500, 54400, 927, 7109, -122))))
        self.render_holdings([
            (1, None, ("SPY", "STK / USD", "110", "488.50", "541.00", "59,510.00", "5,775.00", "+10.75%")),
            (2, None, ("MSFT", "STK / USD", "90", "298.10", "309.00", "27,810.00", "981.00", "+3.66%")),
            (3, None, ("AGG", "STK / USD", "114", "92.90", "96.00", "10,944.00", "353.40", "+3.34%")),
        ])
        self.load_prices()
        self.nav_chart.update(sample_series(104829, 48), "USD")
        self.nav_status.set_text("Demo account value · Synthetic daily snapshots")

    def close(self, *_):
        self.stop_connection()
        pending = asyncio.all_tasks(self.loop)
        for task in pending:
            task.cancel()
        if pending:
            self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self.loop.close()
        if self.history:
            self.history.db.close()
        Gtk.main_quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true", help="start compact, pinned and auto-connect")
    parser.add_argument("--reports", action="store_true", help="open saved performance without connecting")
    parser.add_argument("--connect", action="store_true", help="connect and open the performance tab")
    parser.add_argument("--holding", type=int, help="open a specific holding by its TWS contract ID")
    parser.add_argument("--demo", action="store_true", help="show synthetic portfolio data")
    parser.add_argument("--no-record", action="store_true", help="disable local NAV recording")
    parser.add_argument("--port", type=int, default=7496, choices=range(1, 65536), metavar="PORT")
    parser.add_argument("--client-id", type=int, default=19512, help="unique positive TWS API client ID")
    args = parser.parse_args()
    if args.holding is not None:
        args.connect = True
    if args.client_id <= 0:
        parser.error("--client-id must be positive")
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    widget = PortfolioWidget(args)
    widget.show_all()
    if args.demo and args.holding is not None:
        widget.securities.set_active_id(str(args.holding))
        widget.load_prices()
    if (args.connect or args.reports) and not args.desktop:
        widget.tabs.set_current_page(1 if args.holding is not None else 3)
    if args.desktop:
        monitor = Gdk.Display.get_default().get_primary_monitor()
        if monitor is not None:
            area = monitor.get_workarea()
            width, _ = widget.get_size()
            widget.move(area.x + max(0, area.width - width - 18), area.y + 18)
    Gtk.main()


if __name__ == "__main__":
    main()
