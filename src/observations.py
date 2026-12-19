"""Read-only live observations. Only GET /v1/markets is available here."""

import calendar
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import requests

from extensions import clusters, context, relative_value, revisions
from study import ARMS, FEE, SLIP, choose, contract, live_bid, number, recent, spot

UTC = timezone.utc
BASE = "https://api.tradier.com/v1/markets/"
CORE = "F SOFI INTC BAC T PFE SNAP PLTR UBER AAL XLF".split()
COMPANIES = dict(
    zip(
        CORE,
        [
            "Ford",
            "SoFi",
            "Intel",
            "Bank of America",
            "AT&T",
            "Pfizer",
            "Snap Inc",
            "Palantir",
            "Uber",
            "American Airlines",
            "Financial Select Sector",
        ],
    )
)
COMPANIES.update(
    AAPL="Apple",
    MSFT="Microsoft",
    NVDA="Nvidia",
    TSLA="Tesla",
    GOOGL="Alphabet",
    AMZN="Amazon",
    AMD="Advanced Micro Devices",
    META="Meta Platforms",
    NKE="Nike",
    DIS="Disney",
    KO="Coca-Cola",
    WMT="Walmart",
    VZ="Verizon",
    DAL="Delta Air Lines",
    C="Citigroup",
    HOOD="Robinhood",
    PYPL="PayPal",
    CCL="Carnival",
    RIVN="Rivian",
)
COMPANIES.update(
    GM="General Motors",
    JPM="JPMorgan",
    WFC="Wells Fargo",
    GS="Goldman Sachs",
    MS="Morgan Stanley",
    TMUS="T-Mobile",
    MRK="Merck",
    BMY="Bristol Myers Squibb",
    LYFT="Lyft",
    UAL="United Airlines",
)
EVENTS = {
    "C": (
        r"beats (?:\w+ ){0,2}estimates|earnings beat|tops estimates|better.than.expected earnings",
        r"misses (?:\w+ ){0,2}estimates|earnings miss|weaker.than.expected earnings",
    ),
    "D": (
        r"(?:raises|lifts|boosts) (?:[\w-]+ ){0,2}(?:guidance|forecast|outlook)",
        r"(?:cuts|lowers|slashes) (?:[\w-]+ ){0,2}(?:guidance|forecast|outlook)|profit warning",
    ),
}


def events(articles, ts):
    found = defaultdict(dict)
    for a in articles:
        if not a.get("published"):
            continue
        age = (ts - calendar.timegm(a["published"])) / 3600
        title = a["title"]
        if not 0 <= age <= 24 or re.search(
            r"\?|\b(may|could|preview|not|denies|expected to)\b", title, re.I
        ):
            continue
        symbols = set(re.findall(r"(?:\$|NASDAQ:\s*|NYSE:\s*)\b([A-Z]{1,5})\b", title))
        symbols.update(
            t
            for t, name in COMPANIES.items()
            if re.search(r"\b" + re.escape(name) + r"\b", title, re.I)
        )
        if len(symbols) != 1:
            continue
        t = symbols.pop()
        for strategy, (up, down) in EVENTS.items():
            pos, neg = (
                bool(re.search(up, title, re.I)),
                bool(re.search(down, title, re.I)),
            )
            if pos != neg:
                prev = found[t].get(strategy)
                if not prev or age < prev[1]:
                    found[t][strategy] = (1 if pos else -1, age)
    return dict(found)


def items(x):
    return [x] if isinstance(x, (dict, str)) else (x or [])


class Markets:
    def __init__(self, token):
        if not token:
            raise RuntimeError("TRADIER_TOKEN missing")
        self.session = requests.Session()
        self.session.headers.update(
            Authorization="Bearer " + token, Accept="application/json"
        )
        self.errors = Counter()
        self.count = 0
        self.closes = {}

    def get(self, path, **params):
        if self.count >= 110:
            self.errors["budget"] += 1
            return {}
        self.count += 1
        try:
            r = self.session.get(
                BASE + path, params=params, timeout=8, allow_redirects=False
            )
            if r.status_code in (401, 403, 429):
                raise RuntimeError(f"Market data unavailable (HTTP {r.status_code})")
            if r.status_code == 200:
                return r.json() or {}
        except (requests.RequestException, ValueError):
            pass
        self.errors[path] += 1
        return {}

    def quotes(self, symbols):
        names = sorted(set(symbols))
        result = {}
        for i in range(0, len(names), 40):
            data = self.get(
                "quotes", symbols=",".join(names[i : i + 40]), greeks="true"
            )
            for q in items((data.get("quotes") or {}).get("quote")):
                result[q["symbol"]] = q
        return result

    def history(self, t, day):
        h = self.get(
            "history",
            symbol=t,
            interval="daily",
            start=str(day - timedelta(days=260)),
            end=str(day - timedelta(days=1)),
        )
        rows = sorted(
            items((h.get("history") or {}).get("day")), key=lambda x: x["date"]
        )
        closes = [number(r["close"]) for r in rows if r["date"] < str(day)][-161:]
        if len(closes) < 21 or min(closes) <= 0:
            return 0
        self.closes[t] = closes
        closes = closes[-21:]
        return statistics.stdev(
            math.log(b / a) for a, b in zip(closes, closes[1:])
        ) * math.sqrt(252)

    def options(self, t, day):
        dates = self.get("options/expirations", symbol=t, includeAllRoots="false")
        exps = items((dates.get("expirations") or {}).get("date"))
        wanted = set()
        for days in sorted({cfg[0] for cfg in ARMS.values()}):
            target = day + timedelta(days=days)
            distance = lambda date: abs(
                (datetime.fromisoformat(date).date() - target).days
            )
            if exps:
                exp = min(sorted(exps), key=distance)
                if distance(exp) <= 5:
                    wanted.add(exp)
        for exp in sorted(wanted):
            data = self.get("options/chains", symbol=t, expiration=exp, greeks="true")
            for q in items((data.get("options") or {}).get("option")):
                if q.get("root_symbol", t) == t and q.get("expiration_date") == exp:
                    yield q


def observe(api, state, slot, ts, articles, clock=time.time):
    day = datetime.fromtimestamp(ts, UTC).date()
    active = [t for t in state["active"] if t["expiry"] >= str(day)]
    news = events(articles, ts)
    current = revisions(articles, COMPANIES, ts)
    history = [row for h in state["history"] for row in h["revisions"]]
    analysts = clusters(history + current, ts)
    ages = {t: min(v[1] for v in ns.values()) for t, ns in news.items()}
    for t, (_, age) in analysts.items():
        ages[t] = min(age, ages.get(t, 24))
    extra = sorted(set(ages) - set(CORE), key=lambda t: (ages[t], t))[:4]
    names = CORE + extra
    symbols = set(names + ["SPY", "VIX"]) | {t["ticker"] for t in active}
    quotes = api.quotes(symbols)
    ts = int(clock())
    v = quotes.get("VIX", {})
    vix = number(v.get("last")) if recent(v.get("trade_date"), ts, 1800) else 0
    spy = quotes.get("SPY", {})
    bench = spot(spy, ts)
    prior = number(spy.get("prevclose"))
    regime = ("up" if bench >= prior else "down") if bench and prior > 0 else "unknown"
    regime += "/low" if 0 < vix < 20 else "/high" if vix >= 20 else "/unknown"
    chains = {}
    rv = {}
    if 0 < vix < 25:
        for t in names:
            if spot(quotes.get(t, {}), ts):
                rv[t] = api.history(t, day)
                chains[t] = list(api.options(t, day))
    # Recheck underlying and exits after chain download. Never use a future quote.
    final = api.quotes(symbols | {t["symbol"] for t in active})
    now = int(clock())
    now_news = events(articles, now)
    analysts = clusters(history + current, now)

    def stock(t):
        quote = final.get(t, {})
        if spot(quote, now):
            return dict(bid=number(quote["bid"]), ask=number(quote["ask"]))

    prices = {}
    for t in names:
        price = spot(final.get(t, {}), now)
        if price:
            prices[t] = dict(
                spot=price,
                iv={
                    row["symbol"]: number((row.get("greeks") or {}).get("mid_iv"))
                    for row in chains.get(t, [])
                    if row.get("symbol")
                    and number((row.get("greeks") or {}).get("mid_iv")) > 0
                },
            )
    marks = {}
    for t in active:
        sym = t["symbol"]
        marks[sym] = dict(
            bid=live_bid(final.get(sym, {}), now),
            spot=spot(final.get(t["ticker"], {}), now),
            stock=stock(t["ticker"]),
            iv=number((final.get(sym, {}).get("greeks") or {}).get("mid_iv")),
        )
    universe = {}
    total = 0
    for t, chain in chains.items():
        q = final.get(t, {})
        price = spot(q, now)
        prev = number(q.get("prevclose"))
        if not price or prev <= 0:
            continue
        total += len(chain)
        opts = [
            c for row in chain if (c := contract(row, now, 150 if vix >= 20 else 250))
        ]
        # Retain exactly the candidates that can win a preregistered cell.
        grid = {}
        for days, delta in sorted({cfg[:2] for cfg in ARMS.values()}):
            for side in ("call", "put"):
                c = choose(opts, days, delta, side)
                if c:
                    grid[c["symbol"]] = c
        if grid:
            for c in grid.values():
                c["relative"] = relative_value(
                    c, price, getattr(api, "closes", {}).get(t, []), FEE, SLIP
                )
            universe[t] = dict(
                spot=price,
                gap=price / prev - 1,
                rv=rv[t],
                news=now_news.get(t, {}),
                stock=stock(t),
                context=context(state, now_news, t, now, price, analysts),
                options=list(grid.values()),
            )
    faults = []
    if not vix:
        faults.append("VIX")
    if total and not universe:
        faults.append("no_eligible_contracts")
    if not bench:
        faults.append("SPY")
    if 0 < vix < 25 and not total:
        faults.append("chains")
    if not any(a.get("published") for a in articles):
        faults.append("RSS")
    if active and not any(m["bid"] for m in marks.values()):
        faults.append("exit_quotes")
    if api.errors:
        faults.append("provider")
    return dict(
        slot=slot,
        ts=now,
        marks=marks,
        prices=prices,
        revisions=current,
        universe=universe,
        regime=regime,
        health=faults,
        contracts=total,
        eligible=len(universe),
        news_count=len(news),
        articles=len(articles),
        vix_block=vix >= 25,
        requests=api.count,
    )
