"""One scheduled paper observation or an exact offline replay."""

import argparse
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import exchange_calendars as xcals

from ledger import append, load, vault
from news_analyzer import fetch_all_feeds
from observations import Markets, observe
from performance import report


def trading_minute(now):
    cal = xcals.get_calendar("XNYS")
    return cal.is_trading_minute(now.replace(second=0, microsecond=0))


def window(now):
    if not trading_minute(now):
        return None
    minute = now.hour * 60 + now.minute
    for start in (15 * 60 + 27, 17 * 60 + 27, 19 * 60 + 27):
        if start <= minute < start + 90:
            return f"{now.date()}-{start // 60:02}27"
    return None


def preflight(api):
    """Read-only connectivity check. Never book a trade or publish a quote."""
    quotes = api.quotes(["SPY", "VIX"])
    if not quotes.get("SPY"):
        raise RuntimeError("Market quote preflight failed")
    if not quotes.get("VIX", {}).get("last"):
        raise RuntimeError("VIX unavailable")
    day = datetime.now(timezone.utc).date()
    if not api.history("SPY", day) or len(api.closes["SPY"]) < 110:
        raise RuntimeError("Historical check failed")
    chain = list(api.options("SPY", day))
    if not any(
        all(
            k in q
            for k in (
                "symbol",
                "bid_date",
                "ask_date",
                "bidsize",
                "asksize",
                "contract_size",
                "strike",
                "expiration_date",
                "greeks",
            )
        )
        for q in chain
    ):
        raise RuntimeError("No compatible option chains")
    sample = [q["symbol"] for q in chain if (q.get("greeks") or {}).get("mid_iv")][:3]
    if not sample or not any(
        (q.get("greeks") or {}).get("mid_iv") for q in api.quotes(sample).values()
    ):
        print(
            "::warning::Option IV unavailable at preflight. IV analyses require valid data."
        )
    else:
        print("Historical data and option IV fields verified")
    if not fetch_all_feeds():
        raise RuntimeError("RSS preflight failed")
    print(
        "Read-only market, chain and RSS checks passed. Freshness requires open session."
    )


def run(root, mode):
    keys = vault() if list(root.glob("*.sealed")) else None
    state, prev = load(root, keys)
    if mode == "probe":
        preflight(Markets(os.getenv("TRADIER_TOKEN")))
    if mode in ("scan", "dry"):
        slot = window(datetime.now(timezone.utc))
        if slot and slot not in state["seen"]:
            keys = keys or vault()
            api = Markets(os.getenv("TRADIER_TOKEN"))
            articles = fetch_all_feeds()
            snap = observe(api, state, slot, int(time.time()), articles)
            if window(datetime.fromtimestamp(snap["ts"], timezone.utc)) != slot:
                raise RuntimeError("Observation finished outside session or slot")
            if mode == "scan":
                append(root, keys, prev, snap)
                state, _ = load(root, keys)
            else:
                from study import advance

                advance(state, snap)
        else:
            print("Closed, outside observation window or already recorded")
    summary = report(state)
    print(summary)
    if mode == "scan":
        (root.parent / "README.md").write_text(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            out.write(summary)
    if mode == "scan" and slot and state["runs"][-1]["health"]:
        print("::warning::Incomplete market coverage. See aggregate diagnostics.")
        if set(state["runs"][-1]["health"]) & {"VIX", "chains", "exit_quotes"}:
            return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode", choices=("scan", "dry", "replay", "probe"), default="dry"
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    raise SystemExit(run(Path("research/v2"), "dry" if args.dry_run else args.mode))
