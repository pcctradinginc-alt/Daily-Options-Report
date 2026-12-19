"""Forward-only research. No broker orders, mail or model inference."""
import argparse
import calendar
import logging
import math
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import trading_journal as journal
from config_loader import load_config, validate_config
from gates import hard_gates_ok
from market_data import get_earnings, get_vix, process_ticker
from news_analyzer import cluster_articles, fetch_all_feeds
from paper_broker import place_order
from rules import RULES
from trade_selector import select_trade
from research import export, restore, report

UP = re.compile(r"\b(raises (guidance|outlook|forecast)|boosts outlook|lifts guidance|"
                r"beats estimates|tops estimates|earnings beat|tops forecasts|"
                r"fda approves|wins fda approval|receives fda approval|"
                r"announces (a )?(share )?(buyback|repurchase))\b", re.I)
DOWN = re.compile(r"\b(cuts guidance|lowers outlook|misses estimates|earnings miss|"
                  r"fda rejects|trial fails|profit warning|cuts forecast)\b", re.I)


def signals(clusters):
    picks = []
    for c in sorted(clusters, key=lambda x: (-x["news_alpha"], x["ticker"])):
        title = c["headline_repr"]
        up, down = bool(UP.search(title)), bool(DOWN.search(title))
        if up == down or re.search(r"\b(not|may|could|expected to|denies)\b|\?", title, re.I):
            continue
        if not re.fullmatch(r"[A-Z]{1,5}", c["ticker"]):
            continue
        picks.append(dict(ticker=c["ticker"], direction="CALL" if up else "PUT",
                          score="HIGH" if c["news_alpha"] >= 75 else "MED",
                          horizon="T1", dte_days=21))
    return picks[:RULES.max_tickers]


def evaluate(d, alpha, vix):
    opt = d.get("options") or {}
    info = dict(market_cap=d.get("market_cap"), price=d.get("price"),
                spread_pct=opt.get("spread_pct"))
    fill = place_order(opt, d["news_direction"])["simulated_fill_price"]
    budget = RULES.einsatz_reduced if vix >= RULES.vix_reduced_limit else RULES.einsatz_normal
    checks = [
        (0 < vix < RULES.vix_hard_limit, "vix"),
        ((d.get("change_pct") or 0) * (1 if d["news_direction"] == "CALL" else -1) > 0, "direction"),
        (RULES.evaluate_trade(info, d, alpha)[0], "market"),
        (hard_gates_ok(d)[0], "quality"),
        ((d.get("score") or 0) >= RULES.min_score, "score"),
        (bool(opt.get("option_symbol") and opt.get("expiration") and fill
              and opt.get("spread_pct") is not None and fill * 100 <= budget), "contract"),
    ]
    reason = next((name for ok, name in checks if not ok), "ok")
    conviction = (alpha * RULES.conviction_news_weight
                  + (d.get("score") or 0) * RULES.conviction_score_weight
                  + RULES.barrier_conviction_penalty(opt.get("barrier_asymmetry")))
    return dict(cleared=reason == "ok", reason=reason, conviction=round(conviction, 2))


def trading_minute(now):
    import exchange_calendars as xcals
    return xcals.get_calendar("XNYS").is_trading_minute(now.replace(second=0, microsecond=0))


def scan(now, cfg):
    if not trading_minute(now):
        print("XNYS closed")
        return
    if not validate_config(cfg):
        raise RuntimeError("Missing Tradier token")
    con = journal.connect()
    prior = con.execute("SELECT 1 FROM runs WHERE market_date=?", (now.date().isoformat(),)).fetchone()
    con.close()
    if prior:
        return
    cfg["strict_bid"] = True
    journal.resolve_open_trades(cfg, max_marks=500)
    journal.update_due_outcomes(cfg, max_updates=250)
    articles = fetch_all_feeds()
    if not articles:
        raise RuntimeError("No RSS data")
    fresh = [a for a in articles if a.get("published") and
             0 <= now.timestamp() - calendar.timegm(a["published"]) <= 86400]
    if not any(a.get("published") for a in articles):
        raise RuntimeError("RSS timestamps unavailable")
    clusters = cluster_articles(sorted(fresh, key=lambda a: a["title"]), {})
    picks = signals(clusters)
    by_symbol = {c["ticker"]: c for c in clusters}
    vix = get_vix()
    if not isinstance(vix, (int, float)) or not math.isfinite(vix) or vix <= 0:
        raise RuntimeError("Missing VIX")
    data = []
    if picks:
        earnings = get_earnings(str(now.date()), str(now.date()+timedelta(days=10)), cfg.get("finnhub_key"))
        with ThreadPoolExecutor(max_workers=3) as pool:
            data = list(pool.map(lambda p: process_ticker(p["ticker"], p["direction"],
                                                          earnings, cfg, p["dte_days"]), picks))
        if not any(d.get("price") and str(d.get("_src_quote", "")).startswith("tradier") for d in data):
            raise RuntimeError("No Tradier quotes available for candidates")
    gates = {}
    for d in data:
        t = d["ticker"]
        gates[t] = evaluate(d, by_symbol[t]["news_alpha"], vix)
        d["_no_trade_reason"] = gates[t]["reason"]
    chosen = select_trade(data, gates)
    if not trading_minute(datetime.now(timezone.utc)):
        raise RuntimeError("Session ended during scan")
    run = journal.create_run("OPEN", vix, article_count=len(fresh), cluster_count=len(clusters))
    journal.log_market_signals(run, picks, data, clusters)
    result = dict(no_trade=True, no_trade_grund="filtered" if picks else "no_signal")
    if chosen:
        result = dict(no_trade=False, ticker=chosen["ticker"], direction=chosen["news_direction"])
    journal.log_final_decision(run, result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    root = Path("research")
    with tempfile.TemporaryDirectory() as temp:
        run_ledger(root, args, temp)


def run_ledger(root, args, temp):
    os.environ["JOURNAL_DB_PATH"] = str(Path(temp) / "research.sqlite")
    restore(root)
    try:
        scan(datetime.now(timezone.utc), load_config())
    finally:
        if not args.dry_run:
            export(root)
        summary = report()
        print(summary)
        if not args.dry_run:
            (root / "README.md").write_text(summary)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
                out.write(summary)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
