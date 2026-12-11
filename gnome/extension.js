import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import Clutter from 'gi://Clutter';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const signed = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2, signDisplay: 'exceptZero'});
const quantity = new Intl.NumberFormat(undefined, {maximumFractionDigits: 6});

function percent(value) {
    return value == null ? '—' : `${signed.format(value)}%`;
}

function text(value, styleClass = '') {
    return new St.Label({text: value, style_class: styleClass, y_align: Clutter.ActorAlign.CENTER});
}

function stack(styleClass = '') {
    return new St.BoxLayout({vertical: true, style_class: styleClass});
}

function tone(actor, value) {
    actor.remove_style_class_name('ibkr-positive');
    actor.remove_style_class_name('ibkr-negative');
    if (value)
        actor.add_style_class_name(value > 0 ? 'ibkr-positive' : 'ibkr-negative');
}

export default class PortfolioExtension extends Extension {
    enable() {
        this._data = {};
        this._button = new PanelMenu.Button(0.5, 'IBKR Portfolio');
        const panel = new St.BoxLayout({style_class: 'ibkr-panel'});
        panel.add_child(new St.Icon({icon_name: 'view-statistics-symbolic', style_class: 'system-status-icon'}));
        this._topUnrealized = text('Open —');
        this._topDaily = text('Day —');
        panel.add_child(this._topUnrealized);
        panel.add_child(text('·'));
        panel.add_child(this._topDaily);
        this._button.add_child(panel);
        this._button.menu.box.add_style_class_name('ibkr-popup');

        const header = new St.BoxLayout({style_class: 'ibkr-header'});
        const title = text('Portfolio', 'ibkr-title');
        title.x_expand = true;
        header.add_child(title);
        this._status = text('Connecting', 'ibkr-status');
        header.add_child(this._status);
        this._button.menu.box.add_child(header);

        const tabs = new St.BoxLayout({style_class: 'ibkr-tabs'});
        this._tabs = new Map();
        for (const [id, label] of [['overview', 'Overview'], ['holdings', 'Holdings'], ['movers', 'Movers'], ['returns', 'Returns']]) {
            const tab = new St.Button({label, style_class: 'ibkr-tab', can_focus: true,
                x_expand: true, toggle_mode: true});
            tab.connect('clicked', () => this._show(id));
            tabs.add_child(tab);
            this._tabs.set(id, tab);
        }
        this._button.menu.box.add_child(tabs);
        this._body = stack('ibkr-body');
        this._button.menu.box.add_child(this._body);
        const details = new St.Button({label: 'Open portfolio details', style_class: 'ibkr-action', can_focus: true});
        details.connect('clicked', () => this._openDetails());
        this._button.menu.box.add_child(details);
        this._show('overview');
        Main.panel.addToStatusArea(this.uuid, this._button, 0, 'center');

        try {
            const config = Gio.File.new_for_path(GLib.build_filenamev([this.path, 'config.json']));
            const [, contents] = config.load_contents(null);
            this._config = JSON.parse(new TextDecoder().decode(contents));
            this._project = this._config.project;
            this._cancel = new Gio.Cancellable();
            this._startFeed();
        } catch (error) {
            this._status.text = 'Service unavailable';
            console.error('IBKR Portfolio: could not start', error);
        }
    }

    _show(id) {
        this._active = id;
        for (const [key, tab] of this._tabs)
            tab.checked = key === id;
        this._body.destroy_all_children();
        if (id === 'overview') {
            this._cards = new Map();
            for (const cards of [
                [['daily', 'Daily P&L / NAV'], ['exposure', 'Gross exposure / NAV']],
                [['cash', 'Cash / NAV'], ['liquidity', 'Excess liquidity / NAV']],
                [['unrealized', 'Unrealized / open cost']],
            ]) {
                const row = new St.BoxLayout({style_class: 'ibkr-card-row'});
                for (const [key, caption] of cards) {
                    const card = stack('ibkr-card');
                    card.x_expand = true;
                    const value = text('—', 'ibkr-metric');
                    card.add_child(text(caption, 'ibkr-muted'));
                    card.add_child(value);
                    this._cards.set(key, value);
                    row.add_child(card);
                }
                this._body.add_child(row);
            }
            this._body.add_child(text('Ratios use the latest account net liquidation value.', 'ibkr-muted'));
        } else if (id === 'holdings') {
            const search = new St.Entry({hint_text: 'Filter by symbol, type or currency',
                style_class: 'ibkr-search', can_focus: true});
            search.set_text(this._query ?? '');
            search.clutter_text.connect('text-changed', () => {
                this._query = search.get_text();
                this._drawHoldings();
            });
            this._body.add_child(search);
            this._body.add_child(text('Holding  /  Exposure vs. NAV  /  Stock open P&L', 'ibkr-muted'));
            const scroll = new St.ScrollView({style_class: 'ibkr-scroll',
                hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.AUTOMATIC});
            this._holdings = stack('ibkr-holdings');
            scroll.set_child(this._holdings);
            this._body.add_child(scroll);
        } else if (id === 'movers') {
            this._body.add_child(text('Watchlist movers', 'ibkr-heading'));
            this._body.add_child(text('Daily share-price change · Top-holdings watchlist', 'ibkr-muted'));
            this._movers = stack('ibkr-return-chart');
            this._body.add_child(this._movers);
        } else {
            this._body.add_child(text('Calendar returns', 'ibkr-heading'));
            this._returnChart = stack('ibkr-return-chart');
            const scroll = new St.ScrollView({style_class: 'ibkr-results-scroll',
                hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.AUTOMATIC});
            scroll.set_child(this._returnChart);
            this._body.add_child(scroll);
            const importButton = new St.Button({label: 'Import Since Inception CSV…',
                style_class: 'ibkr-action', can_focus: true});
            importButton.connect('clicked', () => this._openDetails());
            this._body.add_child(importButton);
        }
        this._viewKey = null;
        this._updateView();
    }

    _updateView() {
        if (this._active === 'overview') {
            for (const [key, actor] of this._cards) {
                const value = this._data.ratios?.[key];
                actor.text = percent(value);
                if (key === 'daily' || key === 'unrealized')
                    tone(actor, value);
            }
        } else if (this._active === 'holdings') {
            const key = JSON.stringify([this._data.holdings_available, this._data.holdings]);
            if (this._viewKey !== key) {
                this._viewKey = key;
                this._drawHoldings();
            }
        } else if (this._active === 'movers') {
            const key = JSON.stringify([this._data.movers, this._data.watchlist]);
            if (this._viewKey !== key) {
                this._viewKey = key;
                this._drawMovers();
            }
        } else {
            const key = JSON.stringify([this._data.returns, this._data.inception]);
            if (this._viewKey !== key) {
                this._viewKey = key;
                this._drawReturns();
            }
        }
    }

    _drawHoldings() {
        this._holdings.destroy_all_children();
        const filter = (this._query ?? '').trim().toLowerCase();
        const rows = (this._data.holdings ?? []).filter(item =>
            `${item.symbol} ${item.type} ${item.currency}`.toLowerCase().includes(filter));
        if (!rows.length) {
            const message = !this._data.holdings_available ? 'Waiting for portfolio data'
                : filter ? 'No matching holdings' : 'No open holdings';
            this._holdings.add_child(text(message, 'ibkr-muted'));
            return;
        }
        const scale = Math.max(100, ...rows.map(item => Math.abs(item.weight ?? 0)));
        for (const item of rows) {
            const content = new St.BoxLayout({style_class: 'ibkr-holding-row'});
            const description = stack('ibkr-holding-name');
            description.x_expand = true;
            description.add_child(text(item.symbol, 'ibkr-symbol'));
            description.add_child(text(`${item.type} · ${item.currency} · ${quantity.format(item.quantity)}`, 'ibkr-muted'));
            content.add_child(description);
            const weight = stack('ibkr-weight');
            weight.add_child(text(percent(item.weight)));
            weight.add_child(this._bar(item.weight, scale, 84));
            content.add_child(weight);
            const pnl = text(percent(item.open_pnl), 'ibkr-pnl');
            tone(pnl, item.open_pnl);
            content.add_child(pnl);
            content.add_child(text('›', 'ibkr-muted'));
            const row = new St.Button({style_class: 'ibkr-holding', child: content, can_focus: true,
                accessible_name: `Open price history for ${item.symbol}`});
            row.connect('clicked', () => this._openDetails(item.id));
            this._holdings.add_child(row);
        }
    }

    _bar(value, scale, pixels, signedAxis = false) {
        const bar = new St.Widget({style_class: 'ibkr-bar'});
        bar.set_size(pixels, signedAxis ? 13 : 4);
        const midpoint = signedAxis ? Math.floor(pixels / 2) : 0;
        if (signedAxis) {
            const zero = new St.Widget({style_class: 'ibkr-axis'});
            zero.set_size(1, 13);
            zero.set_position(midpoint, 0);
            bar.add_child(zero);
        }
        if (value != null && value !== 0) {
            const length = Math.max(2, Math.round(Math.abs(value) / scale * (signedAxis ? midpoint : pixels)));
            const fill = new St.Widget({style_class: `ibkr-fill ${signedAxis
                ? (value >= 0 ? 'ibkr-fill-up' : 'ibkr-fill-down') : 'ibkr-fill-weight'}`});
            fill.set_size(length, signedAxis ? 9 : 4);
            fill.set_position(signedAxis && value < 0 ? midpoint - length : midpoint, signedAxis ? 2 : 0);
            bar.add_child(fill);
        }
        return bar;
    }

    _drawMovers() {
        this._movers.destroy_all_children();
        const data = this._data.movers;
        if (!data?.coverage) {
            this._movers.add_child(text(data ? 'No comparable quotes available' : this._data.watchlist
                ? 'Waiting for TWS quotes' : 'No watchlist configured', 'ibkr-muted'));
            return;
        }
        for (const [heading, rows] of [['Top gainers', data.winners], ['Top losers', data.losers]]) {
            this._movers.add_child(text(heading, 'ibkr-heading'));
            if (!rows.length)
                this._movers.add_child(text('None this session', 'ibkr-muted'));
            for (const item of rows) {
                const row = new St.BoxLayout({style_class: 'ibkr-holding-row'});
                const symbol = text(item.symbol === 'TSM' ? 'TSM (ADR)' : item.symbol, 'ibkr-symbol');
                symbol.x_expand = true;
                row.add_child(symbol);
                row.add_child(text(item.funds.join(' + '), 'ibkr-muted'));
                const change = text(percent(item.change), 'ibkr-pnl');
                tone(change, item.change);
                row.add_child(change);
                this._movers.add_child(row);
            }
        }
        this._movers.add_child(text(`${data.session} · ${data.coverage}/${data.total} stocks with quotes`, 'ibkr-muted'));
    }

    _drawReturns() {
        this._returnChart.destroy_all_children();
        const year = new Date().getFullYear();
        const rows = this._data.returns ?? [year - 3, year - 2, year - 1, year].map(period =>
            ({period: period === year ? `${year} YTD` : String(period)}));
        const scale = Math.max(5, ...rows.map(item => Math.abs(item.mwr ?? 0)));
        const headings = new St.BoxLayout({style_class: 'ibkr-return-row'});
        headings.add_child(text('Period', 'ibkr-period ibkr-muted'));
        headings.add_child(text('', 'ibkr-return-spacer'));
        headings.add_child(text('MWR', 'ibkr-pnl ibkr-muted'));
        headings.add_child(text('P&L', 'ibkr-period-pnl ibkr-muted'));
        this._returnChart.add_child(headings);
        for (const item of rows) {
            const row = new St.BoxLayout({style_class: 'ibkr-return-row'});
            row.add_child(text(item.period + (item.partial ? '*' : ''), 'ibkr-period'));
            row.add_child(this._bar(item.mwr, scale, 105, true));
            const value = text((item.estimated ? '≈ ' : '') + percent(item.mwr), 'ibkr-pnl');
            tone(value, item.mwr);
            row.add_child(value);
            const amount = item.pnl == null ? '—'
                : new Intl.NumberFormat(undefined, {style: 'currency', currency: item.currency}).format(item.pnl);
            const pnl = text(amount, 'ibkr-period-pnl');
            tone(pnl, item.pnl);
            row.add_child(pnl);
            this._returnChart.add_child(row);
        }
        const ytd = rows.at(-1);
        const end = ytd?.end;
        const note = end ? `YTD through ${end}` : 'Report values appear after import.';
        this._returnChart.add_child(text(note, 'ibkr-muted'));
        if (rows.some(item => item.estimated))
            this._returnChart.add_child(text('≈ Modified Dietz estimate', 'ibkr-muted'));
        if (rows.some(item => item.partial))
            this._returnChart.add_child(text('* Partial year from inception', 'ibkr-muted'));
        const inception = this._data.inception;
        if (!inception)
            return;
        this._returnChart.add_child(text('Since inception', 'ibkr-heading'));
        this._returnChart.add_child(text(`${inception.start} to ${inception.end}`, 'ibkr-muted'));
        const amounts = new Intl.NumberFormat(undefined, {
            style: 'currency', currency: inception.currency, currencyDisplay: 'code',
        });
        for (const [label, value, change] of [
            ['Inception MWR', inception.mwr == null ? '—' : '≈ ' + percent(inception.mwr), inception.mwr],
            ['Net deposits & transfers', amounts.format(inception.net_deposits), null],
            ['Inception P&L', amounts.format(inception.pnl), inception.pnl],
            ['Dividends', inception.dividends == null ? '—' : amounts.format(inception.dividends), null],
            ['Interest', inception.interest == null ? '—' : amounts.format(inception.interest), null],
            ['Fees & commissions', inception.fees == null ? '—' : amounts.format(inception.fees), null],
        ]) {
            const row = new St.BoxLayout({style_class: 'ibkr-return-row'});
            const name = text(label);
            name.x_expand = true;
            const result = text(value, 'ibkr-pnl');
            tone(result, change);
            row.add_child(name);
            row.add_child(result);
            this._returnChart.add_child(row);
        }

    }

    _openDetails(holding = null) {
        if (!this._project)
            return;
        try {
            const args = [this._project + '/launch', holding === null ? '--reports' : '--connect',
                '--client-id', String(GLib.random_int_range(19600, 21000))];
            args.push('--port', String(this._config.port));
            if (this._config.demo)
                args.push('--demo');
            if (holding !== null)
                args.push('--holding', String(holding));
            Gio.Subprocess.new(args, Gio.SubprocessFlags.NONE);
            this._button.menu.close();
        } catch (error) {
            console.error('IBKR Portfolio: could not open details', error);
        }
    }

    _startFeed() {
        const args = [this._project + '/.venv/bin/python', this._project + '/shell_feed.py',
            '--port', String(this._config.port), '--client-id', String(this._config.client_id)];
        if (this._config.watchlist)
            args.push('--watchlist', this._config.watchlist);
        if (this._config.demo)
            args.push('--demo');
        this._feed = Gio.Subprocess.new(args, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        this._stream = new Gio.DataInputStream({base_stream: this._feed.get_stdout_pipe()});
        this._readNext(this._stream, this._cancel);
    }

    _readNext(stream, cancel) {
        stream.read_line_async(GLib.PRIORITY_DEFAULT, cancel, (source, result) => {
            try {
                const [line] = source.read_line_finish_utf8(result);
                if (cancel.is_cancelled())
                    return;
                if (line === null) {
                    this._render({status: 'offline'});
                    this._restart = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 15, () => {
                        this._restart = 0;
                        try {
                            this._startFeed();
                        } catch (error) {
                            console.error('IBKR Portfolio: could not restart', error);
                        }
                        return GLib.SOURCE_REMOVE;
                    });
                    return;
                }
                try {
                    const data = JSON.parse(line);
                    this._render(data);
                } finally {
                    this._readNext(stream, cancel);
                }
            } catch (error) {
                if (!cancel.is_cancelled())
                    console.error('IBKR Portfolio: summary feed error', error);
            }
        });
    }

    _render(data) {
        this._data = data;
        const open = data.ratios?.unrealized;
        const day = data.ratios?.daily;
        this._topUnrealized.text = `Open ${percent(open)}`;
        this._topDaily.text = `Day ${percent(day)}`;
        tone(this._topUnrealized, open);
        tone(this._topDaily, day);
        this._status.text = data.status === 'demo' ? 'Sample data' : data.status === 'connected' ? 'TWS connected'
            : data.status === 'waiting' ? 'Syncing' : data.inception ? 'Saved reports' : 'TWS offline';
        this._updateView();
    }

    disable() {
        if (this._restart)
            GLib.Source.remove(this._restart);
        this._restart = 0;
        this._cancel?.cancel();
        this._feed?.force_exit();
        this._button?.destroy();
        this._button = this._cancel = this._feed = this._stream = null;
    }
}
