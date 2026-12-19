"""Prespecified research signals. No external API or automatic parameter fitting."""

import calendar
import re
import statistics
from collections import defaultdict

# Related companies with liquid candidates in the fixed core. Ordered and frozen.
PEERS = {
    "GM": "F",
    "TSLA": "F",
    "RIVN": "F",
    "AMD": "INTC",
    "NVDA": "INTC",
    "JPM": "BAC",
    "WFC": "BAC",
    "C": "BAC",
    "GS": "XLF",
    "MS": "XLF",
    "VZ": "T",
    "TMUS": "T",
    "MRK": "PFE",
    "BMY": "PFE",
    "META": "SNAP",
    "LYFT": "UBER",
    "DAL": "AAL",
    "UAL": "AAL",
    "HOOD": "SOFI",
}
FIRMS = {
    "jpm": r"j\.?p\.?\s*morgan(?: chase)?",
    "ms": r"morgan stanley",
    "gs": r"goldman sachs",
    "citi": r"citi(?:group)?",
    "ubs": "ubs",
    "barclays": "barclays",
    "bofa": r"bofa(?: securities)?|bank of america",
    "wf": "wells fargo",
    "jeff": "jefferies",
    "db": "deutsche bank",
    "rbc": r"rbc(?: capital markets)?",
    "baird": "baird",
    "bernstein": "bernstein",
    "piper": "piper sandler",
    "truist": "truist",
}
ACTION = r"\b(upgrades?|downgrades?|raises?|cuts?|lifts?|lowers?)\b"


def revision(title, companies):
    """High precision subset: explicit firm, action and unique target. No consensus inference."""
    if re.search(r"\?|\b(may|could|preview|not|denies|expected to)\b", title, re.I):
        return None
    firms = [
        (name, m)
        for name, pattern in FIRMS.items()
        if (m := re.search(r"\b(?:" + pattern + r")\b", title, re.I))
    ]
    actions = list(re.finditer(ACTION, title, re.I))
    if len(firms) != 1 or len(actions) != 1:
        return None
    firm, m = firms[0]
    action = actions[0].group().lower()
    if not action.startswith(("upgrade", "downgrade")) and not re.search(
        r"price target|target price|EPS estimate|earnings estimate", title, re.I
    ):
        return None
    if re.search(r"\b(guidance|outlook|dividend)\b", title, re.I):
        return None
    rest = title[: m.start()] + " " + title[m.end() :]
    names = set(re.findall(r"(?:\$|NASDAQ:\s*|NYSE:\s*)\b([A-Z]{1,5})\b", rest))
    names.update(
        t
        for t, n in companies.items()
        if re.search(r"\b" + re.escape(n) + r"\b", rest, re.I)
    )
    if len(names) == 1:
        return (
            names.pop(),
            firm,
            1 if action.startswith(("upgrade", "raise", "lift")) else -1,
        )
    return None


def revisions(articles, companies, now):
    rows = set()
    for a in articles:
        if not a.get("published"):
            continue
        ts = calendar.timegm(a["published"])
        if 0 <= now - ts <= 86400 and (item := revision(a["title"], companies)):
            rows.add((*item, ts))
    return sorted(rows)


def clusters(rows, now):
    latest = defaultdict(dict)
    for t, firm, d, ts in sorted(rows, key=lambda x: x[3]):
        if 0 <= now - ts <= 7 * 86400:
            old = latest[t].get(firm)
            latest[t][firm] = (0 if old and old[1] == ts and old[0] != d else d, ts)
    out = {}
    for t, by_firm in latest.items():
        dirs = {v[0] for v in by_firm.values()}
        age = (now - max(v[1] for v in by_firm.values())) / 3600
        if len(by_firm) >= 2 and len(dirs) == 1 and 0 not in dirs and age <= 24:
            out[t] = (dirs.pop(), age)
    return out


def relative_value(c, price, closes, fee, slip):
    """Historical terminal payoffs at today's strike/moneyness, not a forecast."""
    n = round(c["dte"] * 252 / 365)
    if (
        n < 1
        or len(closes) - n < 60
        or not price
        or not c.get("strike")
        or min(closes) <= 0
        or any(abs(b / a - 1) > 0.40 for a, b in zip(closes, closes[1:]))
    ):
        return None
    sign = 1 if c["side"] == "call" else -1
    gross = statistics.mean(
        max(0, sign * (price * b / a - c["strike"]) - slip)
        for a, b in zip(closes, closes[n:])
    )
    return gross / (c["entry"] + fee / 100) - 1


def context(state, news, ticker, now, price, analysts):
    result = {}
    if ticker in analysts:
        result["K"] = analysts[ticker]
    peers = [
        (age, source, sign)
        for source, related in PEERS.items()
        if related == ticker
        for sign, age in news.get(source, {}).values()
        if 0 <= age <= 24
    ]
    if peers and not news.get(ticker) and len({p[2] for p in peers}) == 1:
        age, source, sign = min(peers)
        result["J"] = (sign, age, source)
    own = news.get(ticker, {})
    if not own or len({v[0] for v in own.values()}) != 1:
        return result
    for kind, (sign, age) in sorted(own.items()):
        pub = now - round(age * 3600)
        before = next(
            (
                x
                for x in reversed(state["history"])
                if 0 < pub - x["ts"] <= 96 * 3600 and ticker in x["prices"]
            ),
            None,
        )
        if before is None:
            continue
        prior = before["prices"][ticker]
        move = price / prior["spot"] - 1
        result.setdefault("moves", {})[kind] = move
        if (
            1 <= age <= 24
            and abs(move) <= 0.01
            and ("I" not in result or age < result["I"][1])
        ):
            result["I"] = (sign, age, move)
        if kind == "C" and 1 <= age <= 24 and sign * move > 0:
            result["H"] = (sign, age, prior["iv"])
    return result


def extra(proposals, c, info, sign):
    score = c.get("relative")
    if score is not None and score > 0 and c["spread"] < 0.02:
        proposals["G"].append((score, c))
    for k, data in info.get("context", {}).items():
        if k == "moves":
            continue
        direction, age, *details = data
        if direction != sign or age > 24:
            continue
        p = dict(c, age=age)
        if k == "H":
            before = details[0].get(c["symbol"])
            if not before or not 0 < c["iv"] <= before - 0.05:
                continue
            p["pre_iv"] = before
        if k == "I":
            if not (0 < c["iv"] < info["rv"] and c["spread"] < 0.02):
                continue
            p["pre_move"] = details[0]
        if k == "J":
            p["source"] = details[0]
        proposals[k].append((-age, p))


def equity_result(t, quote, now):
    """Same premium notional, fractional shares, no reinvestment, timed to option exit."""
    buy = t["side"] == "call"
    opening = t.get("stock_open")
    closing = quote.get("stock")
    if not opening or not closing:
        return None
    start = opening["ask"] if buy else opening["bid"]
    end = closing["bid"] if buy else closing["ask"]
    if min(start, end) <= 0:
        return None
    notional = t["entry"] * 100
    borrow = 0 if buy else 0.03 * (now - t["opened"]) / (365 * 86400)
    return round(notional * ((1 if buy else -1) * (end / start - 1) - borrow), 4)
