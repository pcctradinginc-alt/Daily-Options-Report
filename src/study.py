"""Predeclared v2 protocol. Prices in USD per share. All clocks UTC."""

import hashlib
import math
from datetime import datetime, timezone

from extensions import equity_result, extra

UTC = timezone.utc
BOOK = 10000
FEE = 1.30
SLIP = 0.01
NAMES = dict(
    A="Momentum",
    B="Gegenbewegung",
    C="Quartalszahlen",
    D="Prognosen",
    E="Niedrige IV/RV",
    F="Zufall",
    G="Historische Auszahlung",
    H="Quartalszahlen nach IV-Rückgang",
    I="Verzögerte Reaktion bei niedriger IV",
    J="Brancheneffekt",
    K="Analystenrevisionen",
)
# One variable at a time. Only 'base' is confirmatory.
ARMS = {
    "base": (30, 0.50, 0.50, 0.30),
    "14d": (14, 0.50, 0.50, 0.30),
    "45d": (45, 0.50, 0.50, 0.30),
    "60d": (60, 0.50, 0.50, 0.30),
    "d30": (30, 0.30, 0.50, 0.30),
    "d70": (30, 0.70, 0.50, 0.30),
    "tight": (30, 0.50, 0.30, 0.20),
    "wide": (30, 0.50, 0.75, 0.40),
}
# 2027 discovery; 2028+ holdout has a fixed time boundary, independent of P&L.
SPLIT = "2028-01-01"
LIMIT = 200
VERSION = "options-v2.1"


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else 0.0
    except (ValueError, TypeError):
        return 0.0


def recent(stamp, now, seconds=300):
    raw = number(stamp)
    if raw > 1e11:
        raw /= 1000
    return 0 <= now - raw <= seconds


def live_bid(q, now):
    if (
        number(q.get("bidsize")) >= 1
        and recent(q.get("bid_date"), now)
        and number(q.get("bid")) > 0
        and (not number(q.get("ask")) or number(q["ask"]) >= number(q["bid"]))
    ):
        return number(q["bid"])
    return None


def spot(q, now):
    bid = live_bid(q, now)
    ask = number(q.get("ask"))
    if (
        bid
        and bid <= ask <= bid * 1.02
        and recent(q.get("ask_date"), now)
        and number(q.get("asksize")) >= 1
    ):
        return (bid + ask) / 2
    return None


def contract(q, now, budget):
    bid = live_bid(q, now)
    ask = number(q.get("ask"))
    greeks = q.get("greeks") or {}
    delta = number(greeks.get("delta"))
    side = q.get("option_type")
    if not (
        bid
        and recent(q.get("ask_date"), now)
        and number(q.get("asksize")) >= 1
        and ask >= bid
        and (ask - bid) / bid <= 0.05
        and (ask + SLIP) * 100 + FEE <= budget
        and number(q.get("contract_size")) == 100
        and number(q.get("open_interest")) >= 500
        and number(q.get("volume")) >= 1
        and q.get("symbol")
        and q.get("expiration_date")
        and ((side == "call" and 0 < delta < 1) or (side == "put" and -1 < delta < 0))
    ):
        return None
    dte = (
        datetime.fromisoformat(q["expiration_date"]).date()
        - datetime.fromtimestamp(now, UTC).date()
    ).days
    return dict(
        symbol=q["symbol"],
        expiry=q["expiration_date"],
        dte=dte,
        delta=abs(delta),
        strike=number(q.get("strike")),
        side=side,
        iv=number(greeks.get("mid_iv")),
        bid=bid,
        ask=ask,
        spread=(ask - bid) / bid,
        entry=round(ask + SLIP, 4),
    )


def exit_rule(entry, bid, hours, move, dte, expiry, tp=0.50, sl=0.30):
    """move is signed in trade direction, None when no fresh stock quote exists."""
    if bid is None:
        return None
    change = (max(0.0, bid - SLIP) - entry) / entry
    if expiry:
        return "expiry_bid"
    if change >= tp:
        return "target"
    if change <= -sl:
        return "stop"
    if (
        hours >= (36 if dte <= 14 else 72 if dte <= 30 else 108)
        and move is not None
        and move < 0.01
    ):
        return "time"
    return None


def choose(options, days, delta, side):
    valid = [
        c
        for c in options
        if c["side"] == side
        and abs(c["dte"] - days) <= 5
        and abs(c["delta"] - delta) <= 0.105
    ]
    return min(
        valid,
        key=lambda c: (
            abs(c["dte"] - days),
            abs(c["delta"] - delta),
            c["spread"],
            c["symbol"],
        ),
        default=None,
    )


def draw(slot, label, options):
    # Stable random priorities. Reordering the provider response cannot change the draw.
    return min(
        options,
        key=lambda c: hashlib.sha256(
            f"{VERSION}|{slot}|{label}|{c['symbol']}".encode()
        ).digest(),
        default=None,
    )


def select(slot, universe, arm):
    days, delta, *_ = ARMS[arm]
    proposals = {s: [] for s in NAMES}
    for ticker, info in sorted(universe.items()):
        gap = info["gap"]
        for side in ("call", "put"):
            c = choose(info["options"], days, delta, side)
            if not c:
                continue
            c = dict(
                c,
                ticker=ticker,
                start=info["spot"],
                age=None,
                stock_open=info.get("stock"),
            )
            proposals["F"].append(c)
            sign = 1 if side == "call" else -1
            extra(proposals, c, info, sign)
            continuation = sign * gap
            if continuation >= 0.02:
                proposals["A"].append((continuation, c))
            if continuation <= -0.03:
                proposals["B"].append((-continuation, c))
            if continuation > 0 and 0 < c["iv"] < info["rv"]:
                proposals["E"].append((1 - c["iv"] / info["rv"], c))
            for strategy, (direction, age) in info["news"].items():
                if direction == sign and 0 <= age <= 24:
                    proposals[strategy].append(
                        (
                            -age,
                            dict(
                                c,
                                age=age,
                                pre_move=info.get("context", {})
                                .get("moves", {})
                                .get(strategy),
                            ),
                        )
                    )
    picks = {}
    for s, choices in proposals.items():
        if s == "F":
            best = draw(slot, "F", choices)
        else:
            best = max(choices, key=lambda p: p[0])[1] if choices else None
        if best:
            picks[s] = best
            if s != "F" and arm == "base":
                # Exclude the selected contract. Match side, time, maturity,
                # absolute delta and premium; missing pairs stay visible.
                pool = [
                    c
                    for c in proposals["F"]
                    if c["ticker"] != best["ticker"]
                    and c["side"] == best["side"]
                    and abs(c["dte"] - best["dte"]) <= 5
                    and abs(c["delta"] - best["delta"]) <= 0.10
                    and 0.65 <= c["entry"] / best["entry"] <= 1.35
                ]
                control = draw(slot, s, pool)
                if control:
                    picks["ref" + s] = control
    return picks


def empty():
    return dict(
        trades=[], active=[], realized={}, curve=[], runs=[], seen=set(), history=[]
    )


def value(t):
    return round(100 * (t["mark"] - t["entry"]), 4)


def advance(state, snap):
    slot, now = snap["slot"], snap["ts"]
    if slot in state["seen"]:
        raise ValueError("Duplicate slot")
    if state["runs"] and now <= state["runs"][-1]["ts"]:
        raise ValueError("Out-of-order snapshot")
    day = datetime.fromtimestamp(now, UTC).date().isoformat()
    state["seen"].add(slot)
    positions = state["trades"]
    state["last_closed"] = []
    for t in state["active"]:
        q = snap["marks"].get(t["symbol"], {})
        bid = q.get("bid")
        price = q.get("spot")
        sign = 1 if t["side"] == "call" else -1
        move = sign * (price / t["start"] - 1) if price and price > 0 else None
        expired = day > t["expiry"]
        # A missing bid is never a sale. Reserve 100% until a fresh bid returns.
        t["missing"] = bid is None or expired
        t["mark"] = 0 if t["missing"] else max(0, bid - SLIP)
        reason = (
            "unknown_expiry"
            if expired
            else exit_rule(
                t["entry"],
                bid,
                (now - t["opened"]) / 3600,
                move,
                t["dte"],
                day == t["expiry"],
                *ARMS[t["arm"]][2:],
            )
        )
        if reason:
            t.update(
                exit=reason,
                closed=now,
                stock_net=equity_result(t, q, now) if not expired else None,
                post_move=move if not expired else None,
                end_iv=q.get("iv") if not expired else None,
            )
            state["last_closed"].append(dict(t))
            k = t["book"]
            state["realized"][k] = state["realized"].get(k, 0) + value(t) - FEE
    state["active"] = [t for t in state["active"] if not t.get("exit")]
    cash = {k: BOOK + gain for k, gain in state["realized"].items()}
    for t in state["active"]:
        k = t["book"]
        cash[k] = cash.get(k, BOOK) - 100 * t["entry"] - FEE
    opened = set()
    for arm in ARMS:
        picks = select(slot, snap["universe"], arm)
        for strategy, pick in picks.items():
            key = strategy + "/" + arm
            cost = pick["entry"] * 100 + FEE
            if cost > cash.get(key, BOOK):
                continue
            if strategy.startswith("ref") and strategy[-1] + "/base" not in opened:
                continue
            opened.add(key)
            positions.append(
                dict(
                    pick,
                    slot=slot,
                    opened=now,
                    day=day,
                    regime=snap["regime"],
                    book=key,
                    arm=arm,
                    strategy=strategy,
                    missing=False,
                    mark=max(0, pick["bid"] - SLIP),
                )
            )
            state["active"].append(positions[-1])
    nav = {s: BOOK + state["realized"].get(s + "/base", 0) for s in NAMES}
    for t in state["active"]:
        if t["arm"] == "base" and t["strategy"] in nav:
            nav[t["strategy"]] += value(t) - FEE
    state["curve"].append(nav)
    state["history"] = [x for x in state["history"] if 0 < now - x["ts"] <= 7 * 86400]
    state["history"].append(
        dict(ts=now, prices=snap.get("prices", {}), revisions=snap.get("revisions", []))
    )
    state["runs"].append(
        {
            k: v
            for k, v in snap.items()
            if k not in ("universe", "marks", "prices", "revisions")
        }
    )
