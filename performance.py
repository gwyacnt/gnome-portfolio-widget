"""Store PortfolioAnalyst money-weighted period returns by account."""
import calendar
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from portfolio import number


AMOUNTS = ("beginning_nav", "ending_nav", "net_contributions")


def import_returns(db, path, account):
    periods = {}
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if not {"period_start", "period_end", "mwr_pct"} <= set(reader.fieldnames or []):
            raise ValueError("CSV needs period_start, period_end and mwr_pct columns")
        for row in reader:
            try:
                start = date.fromisoformat(row["period_start"] or "")
                end = date.fromisoformat(row["period_end"] or "")
                value = number((row["mwr_pct"] or "").strip().removesuffix("%"))
                if (start.month, start.day) != (1, 1) or end.year != start.year:
                    raise ValueError("Use January 1 and an end date in the same year")
                if not start <= end <= date.today() or value is None:
                    raise ValueError("Check the end date and money-weighted return")
                if (start, end) in periods:
                    raise ValueError("Duplicate period")
                currency = (row.get("currency") or "").strip().upper()
                amounts = []
                for key in AMOUNTS:
                    raw = (row.get(key) or "").strip()
                    amount = number(raw)
                    if raw and amount is None:
                        raise ValueError(f"{key} must be a number")
                    amounts.append(amount)
                if any(amount is not None for amount in amounts):
                    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
                        raise ValueError("Use a three-letter report currency for monetary values")
            except ValueError as error:
                raise ValueError(f"Line {reader.line_num} · {error}") from None
            periods[start, end] = (value, currency, *amounts)
    with db:
        db.executemany("""INSERT INTO money_weighted_returns VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account, period_start, period_end) DO UPDATE SET
                mwr=excluded.mwr, currency=excluded.currency,
                beginning_nav=excluded.beginning_nav, ending_nav=excluded.ending_nav,
                net_contributions=excluded.net_contributions""",
            [(account, start.isoformat(), end.isoformat(), *values)
             for (start, end), values in periods.items()])
    return len(periods)


def calendar_returns(db, account, today=None):
    today = today or date.today()
    rows = db.execute("""SELECT period_start, period_end, mwr, currency,
            beginning_nav, ending_nav, net_contributions, 1 AS estimated
        FROM estimated_money_weighted_returns WHERE account=? AND period_end<=?
        UNION ALL
        SELECT period_start, period_end, mwr, currency,
            beginning_nav, ending_nav, net_contributions, 0 AS estimated
        FROM money_weighted_returns WHERE account=? AND period_end<=?
        ORDER BY period_end, estimated DESC""",
        (account, today.isoformat(), account, today.isoformat()))
    values = {}
    for start, end, mwr, currency, beginning, ending, contributed, estimated in rows:
        year = int(start[:4])
        if year == today.year or end.endswith("-12-31"):
            values[year] = dict(end=end, mwr=mwr, currency=currency,
                                beginning_nav=beginning, ending_nav=ending,
                                net_contributions=contributed, estimated=bool(estimated),
                                pnl=(ending - beginning - contributed
                                     if None not in (ending, beginning, contributed) else None),
                                partial=not start.endswith("-01-01"))
    first = min(values, default=today.year - 3)
    return [{"period": f"{year} YTD" if year == today.year else str(year),
             **values.get(year, {})} for year in range(first, today.year + 1)]



def inception_summary(db, account):
    row = db.execute("""SELECT period_start, period_end, currency, mwr, net_deposits, pnl,
            dividends, interest, fees
        FROM inception_summary LEFT JOIN inception_income USING(account, period_start, period_end)
        LEFT JOIN inception_mwr USING(account, period_start, period_end)
        WHERE account=? ORDER BY period_start ASC, period_end DESC LIMIT 1""", (account,)).fetchone()
    keys = ("start", "end", "currency", "mwr", "net_deposits", "pnl", "dividends", "interest", "fees")
    return dict(zip(keys, row)) if row else None


def modified_dietz(first, last, opening, closing, flows):
    span = Decimal((last - first).days + 1)
    net = sum((amount for _, amount in flows), Decimal(0))
    weighted = sum((amount * (last - day).days / span for day, amount in flows), Decimal(0))
    gain = closing - opening - net
    base = opening + weighted
    return (gain / base * 100 if base > 0 else None), net, gain


def import_portfolioanalyst(db, path, account):
    """Import NAV, calendar returns, and cash metrics from one inception report."""
    sections = {}
    headers = {}
    names = {"Introduction", "Key Statistics", "Allocation by Asset Class", "Deposits And Withdrawals"}
    with open(path, newline="", encoding="utf-8-sig") as source:
        for section, kind, *fields in (row for row in csv.reader(source) if len(row) >= 2):
            if section not in names:
                continue
            if kind == "Header":
                headers[section] = fields
            elif kind == "Data" and section in headers:
                sections.setdefault(section, []).append(dict(zip(headers[section], fields)))

    try:
        intro, = sections["Introduction"]
        summary, = sections["Key Statistics"]
        if intro["Account"] != account:
            raise ValueError("The PortfolioAnalyst report belongs to a different account")
        start_text, end_text = intro["AnalysisPeriod"].split(" (", 1)[0].split(" to ", 1)
        start, end = [datetime.strptime(part, "%B %d, %Y").date() for part in (start_text, end_text)]
        currency = intro["BaseCurrency"]
        if "(Monthly)" not in intro["AnalysisPeriod"] or not start <= end <= date.today():
            raise ValueError("Choose a monthly PortfolioAnalyst report with valid dates")
        nav = {}
        for row in sections["Allocation by Asset Class"]:
            month = datetime.strptime(row["Date"], "%Y%m").date()
            day = min(end, month.replace(day=calendar.monthrange(month.year, month.month)[1]))
            nav[day] = Decimal(row["NAV"])
        flows = [(datetime.strptime(row["Date"], "%m/%d/%y").date(), Decimal(row["Amount"]))
                 for row in sections.get("Deposits And Withdrawals", [])]
        if (abs(nav[end] - Decimal(summary["EndingNAV"])) > Decimal("0.01")
                or abs(sum(amount for _, amount in flows)
                       - Decimal(summary["Deposits & Withdrawals"])) > Decimal("0.01")
                or any(not start <= day <= end for day, _ in flows)):
            raise ValueError("The report's NAV or cash flows failed to reconcile")
        beginning = Decimal(summary["BeginningNAV"])
        inception_mwr, net_deposits, pnl = modified_dietz(start, end, beginning, nav[end], flows)
        income = [number(summary.get(key)) for key in ("Dividends", "Interest", "Fees & Commissions")]
        periods = []
        for year in range(start.year, end.year + 1):
            first = max(start, date(year, 1, 1))
            last = min(end, date(year, 12, 31))
            cash = [(day, amount) for day, amount in flows if first <= day <= last]
            closing = nav[last]
            mwr, contributions, _ = modified_dietz(first, last, beginning, closing, cash)
            if mwr is not None:
                periods.append((account, first.isoformat(), last.isoformat(), float(mwr), currency,
                                float(beginning), float(closing), float(contributions)))
            beginning = closing
    except (KeyError, InvalidOperation, OverflowError) as error:
        raise ValueError("PortfolioAnalyst report is missing required NAV or cash-flow data") from error

    with db:
        db.execute("""INSERT INTO inception_summary (account, period_start, period_end, currency, net_deposits, pnl)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(account, period_start, period_end) DO UPDATE SET
                currency=excluded.currency,
                net_deposits=excluded.net_deposits, pnl=excluded.pnl""",
            (account, start.isoformat(), end.isoformat(), currency, float(net_deposits), float(pnl)))
        db.execute("""INSERT INTO inception_mwr VALUES (?, ?, ?, ?)
            ON CONFLICT(account, period_start, period_end) DO UPDATE SET mwr=excluded.mwr""",
            (account, start.isoformat(), end.isoformat(),
             float(inception_mwr) if inception_mwr is not None else None))
        db.execute("""INSERT INTO inception_income VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(account, period_start, period_end) DO UPDATE SET
                dividends=excluded.dividends, interest=excluded.interest, fees=excluded.fees""",
            (account, start.isoformat(), end.isoformat(), *income))
        db.executemany("INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?)",
                       [(account, currency, day.isoformat(), float(value)) for day, value in nav.items()])
        db.executemany("""INSERT INTO estimated_money_weighted_returns VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account, period_start, period_end) DO UPDATE SET
                mwr=excluded.mwr, currency=excluded.currency,
                beginning_nav=excluded.beginning_nav, ending_nav=excluded.ending_nav,
                net_contributions=excluded.net_contributions""", periods)
    return len(periods), len(nav)
