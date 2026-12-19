from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

import ledger
import main
import observations as obs
import performance as perf
import study as st

START = datetime(2026, 12, 21, 15, 28, tzinfo=timezone.utc)
TS = int(START.timestamp())


def quote(t, price=1, now=TS):
    return dict(
        symbol=t,
        bid=price,
        ask=price + 0.02,
        bidsize=2,
        asksize=1,
        bid_date=now * 1000,
        ask_date=now,
        prevclose=price - 0.6,
    )


def option(t, dte=30, side="call", delta=0.5):
    q = quote(t + side + str(dte) + str(delta))
    q.update(
        option_type=side,
        greeks=dict(delta=delta if side == "call" else -delta, mid_iv=0.25),
        contract_size=100,
        volume=100,
        open_interest=600,
        expiration_date=str(START.date() + timedelta(days=dte)),
    )
    return q


def sample(hour=0):
    ts = TS + hour * 3600
    universe = {}
    if not hour:
        for t in ("ABC", "XYZ"):
            choices = [
                st.contract(option(t, d, s, a), TS, 250)
                for d, a in {(d, a) for d, a, _, _ in st.ARMS.values()}
                for s in ("call", "put")
            ]
            universe[t] = dict(
                spot=10,
                gap=0.04,
                rv=0.3,
                options=choices,
                news={"C": [1, 4], "D": [-1, 7]},
            )
    return dict(
        slot=datetime.fromtimestamp(ts, st.UTC).strftime("%Y-%m-%d-%H%M"),
        ts=ts,
        universe=universe,
        regime="up/low",
        marks={},
        health=[],
        contracts=1,
        eligible=2,
        news_count=1,
        articles=2,
        vix_block=False,
    )


def test_strategy_grid_and_deterministic_matched_control():
    s = sample()
    picks = st.select(s["slot"], s["universe"], "base")
    assert set(picks) == set("ABCDEF") | {"ref" + x for x in "ABCDE"}
    assert picks["A"]["side"] == "call" and picks["B"]["side"] == "put"
    assert picks["C"]["age"] == 4 and picks["D"]["side"] == "put"
    assert picks["refA"]["ticker"] != picks["A"]["ticker"]
    assert (
        st.select(s["slot"], dict(reversed(list(s["universe"].items()))), "base")
        == picks
    )
    state = st.empty()
    st.advance(state, s)
    assert len(state["trades"]) == len(st.ARMS) * 6 + 5
    with pytest.raises(ValueError):
        st.advance(state, s)


@pytest.mark.parametrize(
    "bad",
    [
        dict(bid=0),
        dict(bid_date=TS - 301),
        dict(ask_date=TS + 60),
        dict(asksize=0),
        dict(bidsize=0),
        dict(bid=1.1),
        dict(contract_size=10),
        dict(open_interest=0),
        dict(volume=0),
        dict(ask=float("nan")),
        dict(greeks={}),
    ],
)
def test_bad_entry_quotes(bad):
    assert st.contract(option("T") | bad, TS, 250) is None


def test_exit_rules_and_missing_prices():
    assert st.exit_rule(1, 1, 71, 0, 30, False) is None
    assert st.exit_rule(1, 1, 72, 0, 30, False) == "time"
    assert st.exit_rule(1, 1, 73, None, 30, False) is None
    assert st.exit_rule(1, 1.52, 1, 0, 30, False) == "target"
    assert st.exit_rule(1, 0.5, 1, 0, 30, False) == "stop"
    assert st.exit_rule(1, 0.9, 5, 0, 30, True) == "expiry_bid"
    assert st.exit_rule(1, None, 96, 0, 30, True) is None


def test_fees_nav_and_no_survivorship():
    state = st.empty()
    st.advance(state, sample())
    assert state["curve"][0]["A"] == pytest.approx(st.BOOK - 5.3)
    st.advance(state, sample(2))
    assert state["curve"][1]["A"] == pytest.approx(st.BOOK - 104.3)
    nxt = sample(4)
    nxt["marks"] = {t["symbol"]: dict(bid=1.65, spot=11) for t in state["active"]}
    st.advance(state, nxt)
    assert state["curve"][-1]["A"] == pytest.approx(st.BOOK + 59.70)
    assert perf.drawdown([v["A"] for v in state["curve"]]) == pytest.approx(0.01043)
    assert {t["arm"] for t in state["active"]} == {"wide"}
    assert "ABC" not in perf.report(state)
    state = st.empty()
    st.advance(state, sample())
    st.advance(state, sample(24 * 70))
    assert not state["active"]
    m = perf.metrics([t for t in state["trades"] if t["book"] == "A/base"])
    assert m["missing"] == 1 and m["net"] == pytest.approx(-104.30)
    assert m["n"] == 1 and m["pf"] == 0


def test_slot_guard_and_market_calendar():
    assert main.window(START) == "2026-12-21-1527"
    assert not main.window(START.replace(day=25))
    assert not main.window(START.replace(day=24, hour=19))
    assert not main.window(START.replace(hour=17, minute=1))


def test_encrypted_replay_rotation_and_damage(tmp_path, monkeypatch):
    (tmp_path / "HEAD").write_text("initial")
    monkeypatch.setenv("TRADIER_TOKEN", "a" * 30)
    key = ledger.vault()
    ledger.append(tmp_path, key, "initial", sample())
    path = next(tmp_path.glob("*.sealed"))
    assert b"ABCcall" not in path.read_bytes()
    state, head = ledger.load(tmp_path, key)
    assert len(state["trades"]) == 53
    monkeypatch.setenv("RESEARCH_KEY", "b" * 30)
    ledger.append(tmp_path, ledger.vault(), head, sample(4))
    monkeypatch.delenv("TRADIER_TOKEN")
    with pytest.raises(RuntimeError):
        ledger.load(tmp_path, ledger.vault())
    monkeypatch.setenv("PREVIOUS_RESEARCH_KEY", "a" * 30)
    assert len(ledger.load(tmp_path, ledger.vault())[0]["runs"]) == 2
    path.write_bytes(b"corrupt")
    with pytest.raises(RuntimeError):
        ledger.load(tmp_path, ledger.vault())


def test_no_lookahead_and_no_ambiguous_events():
    def article(title, hours):
        return dict(
            title=title, published=(START - timedelta(hours=hours)).utctimetuple()
        )

    r = obs.events(
        [
            article("Intel beats estimates", 1),
            article("$AAPL cuts guidance", 10),
            article("Nike cuts outlook", -1),
            article("Tesla earnings beat", 25),
            article("Amazon and Nvidia raise guidance", 1),
            article("Ford beats estimates?", 1),
        ],
        TS,
    )
    assert r == {"INTC": {"C": (1, 1)}, "AAPL": {"D": (-1, 10)}}


def test_provider_roundtrip():
    class Fake:
        count = 0
        errors = Counter()

        def quotes(self, symbols):
            return {
                t: quote(t, 10) if t != "VIX" else dict(last=16, trade_date=TS)
                for t in symbols
            }

        def history(self, *args):
            return 0.35

        def options(self, t, day):
            return [option(t)]

    snap = obs.observe(
        Fake(),
        st.empty(),
        "2026-12-21-1527",
        TS,
        [dict(title="Ford beats estimates", published=START.utctimetuple())],
        lambda: TS,
    )
    assert snap["eligible"] == len(obs.CORE)
    assert not snap["health"]
    state = st.empty()
    st.advance(state, snap)
    assert any(t["book"] == "C/base" for t in state["active"])


def test_holdout_and_small_sample():
    first = datetime(2028, 1, 1)
    rows = [
        dict(
            day=str((first + timedelta(days=i * 3)).date()),
            slot=i,
            entry=1,
            mark=1.2 if i % 4 else 0.9,
            exit="time",
            missing=False,
        )
        for i in range(220)
    ]
    refs = {i: dict(t, mark=1) for i, t in enumerate(rows)}
    assert perf.confirm(rows, refs, "2029-01-01")[-1] == "laufend"
    assert perf.confirm(rows, refs, "2030-04-01")[-1] == "Kriterien erfüllt"
    assert perf.confirm(rows, {}, "2030-04-01")[-1] == "unvollständig"
    assert perf.confirm(rows[:100], refs, "2030-04-01")[-1] == "unvollständig"
    assert (
        perf.confirm([dict(t, day="2027-12-31") for t in rows], refs, "2030-04-01")[0]
        == 0
    )


def test_silent_rule_drift_blocked(tmp_path, monkeypatch):
    (tmp_path / "HEAD").write_text("initial")
    monkeypatch.setenv("RESEARCH_KEY", "z" * 32)
    key = ledger.vault()
    ledger.append(tmp_path, key, "initial", sample())
    monkeypatch.setattr(st, "FEE", 999)
    with pytest.raises(ValueError, match="Rule drift"):
        ledger.load(tmp_path, key)


def test_same_contract_execution_from_ledger_and_live(tmp_path, monkeypatch):
    (tmp_path / "HEAD").write_text("initial")
    monkeypatch.setenv("RESEARCH_KEY", "z" * 32)
    key = ledger.vault()
    state = st.empty()
    for hour in (0, 2, 4, 24 * 70):
        snap = sample(hour)
        if hour == 2:
            snap["marks"] = {
                t["symbol"]: dict(bid=1.65, spot=11) for t in state["active"]
            }
        st.advance(state, snap)
        ledger.append(tmp_path, key, (tmp_path / "HEAD").read_text().strip(), snap)
        restored, _ = ledger.load(tmp_path, key)
        assert perf.report(restored) == perf.report(state)
        assert restored["trades"] == state["trades"]


def test_vix_pause_keeps_exit_pricing():
    state = st.empty()
    st.advance(state, sample())

    class RiskOff:
        count = 0
        errors = Counter()

        def quotes(self, symbols):
            return {
                t: quote(t, 10, TS + 7200)
                if t != "VIX"
                else dict(last=30, trade_date=TS + 7200)
                for t in symbols
            }

    snap = obs.observe(
        RiskOff(), state, "2026-12-21-1727", TS + 7200, [], lambda: TS + 7200
    )
    assert snap["vix_block"] and snap["marks"] and not snap["universe"]
    st.advance(state, snap)
    assert not state["active"]


def test_fees_change_sign():
    t = dict(mark=1.01, entry=1, exit="time", missing=False)
    assert perf.metrics([t], 0)["net"] > 0
    assert perf.metrics([t])["net"] < 0


def test_put_does_not_treat_missing_spot_as_profit():
    from trading_journal import _target_move_ok

    assert not _target_move_ok("PUT", 100, 0, 1)
    assert not _target_move_ok("PUT", 100, None, 1)


def test_revision_requires_distinct_houses_and_consistency():
    from extensions import clusters, revisions

    articles = [
        dict(title=x, published=START.utctimetuple())
        for x in (
            "Morgan Stanley upgrades Intel",
            "Morgan Stanley raises Intel price target",
            "UBS upgrades Intel",
            "Citi may upgrade Intel",
            "Ford and Intel upgraded by Baird",
        )
    ]
    a = revisions(articles, obs.COMPANIES, TS)
    assert len(a) == 2
    assert clusters(a, TS) == {"INTC": (1, 0)}
    assert not clusters(a[:1] * 2, TS)
    assert not clusters(a + [("INTC", "citi", -1, TS)], TS)
    assert not clusters(a, TS + 25 * 3600)
    assert not clusters(a, TS - 1)


def test_historical_payoff_after_cost_and_split_filter():
    from extensions import relative_value

    c = dict(dte=30, side="call", strike=10, entry=0.5)
    assert relative_value(c, 10, [10] * 161, st.FEE, st.SLIP) == -1
    assert (
        relative_value(c, 10, [10 * 1.005**i for i in range(161)], st.FEE, st.SLIP) > 0
    )
    assert relative_value(c, 10, [10] * 60, st.FEE, st.SLIP) is None
    assert relative_value(c, 10, [10] * 80 + [5] * 81, st.FEE, st.SLIP) is None


def test_strict_pre_event_iv_and_delayed_entry():
    from extensions import context

    snap = sample()
    info = snap["universe"]["ABC"]
    c = st.choose(info["options"], 30, 0.50, "call")
    c.update(spread=0.015, relative=0.2)
    news = {"ABC": {"C": (1, 2)}}
    state = st.empty()

    def build(hours, iv):
        state["history"].append(
            dict(
                ts=TS - hours * 3600,
                prices={"ABC": dict(spot=9.95, iv={c["symbol"]: iv})},
            )
        )

    build(1, 0.70)
    assert not context(state, news, "ABC", TS, 10, {})
    build(3, 0.35)
    state["history"].reverse()
    info["context"] = context(state, news, "ABC", TS, 10, {"ABC": (1, 3)})
    picks = st.select(snap["slot"], snap["universe"], "base")
    assert picks["H"]["pre_iv"] == 0.35
    assert picks["I"]["pre_move"] == pytest.approx(10 / 9.95 - 1)
    assert picks["G"]["relative"] == 0.2 and picks["K"]["ticker"] == "ABC"
    c["iv"] = 0.33
    picks = st.select(snap["slot"], snap["universe"], "base")
    assert "H" not in picks and "I" not in picks
    c["iv"] = 0.25
    c["spread"] = 0.02
    picks = st.select(snap["slot"], snap["universe"], "base")
    assert "I" not in picks and "G" not in picks


def test_peer_signal_requires_unambiguous_direction_and_no_own_event():
    from extensions import context

    news = {"NVDA": {"D": (-1, 5)}}
    assert context(st.empty(), news, "INTC", TS, 30, {})["J"] == (-1, 5, "NVDA")
    assert "J" not in context(
        st.empty(), dict(news, AMD={"C": (1, 3)}), "INTC", TS, 30, {}
    )
    assert "J" not in context(
        st.empty(), dict(news, INTC={"C": (1, 3)}), "INTC", TS, 30, {}
    )


def test_stock_same_notional_and_funding():
    from extensions import equity_result

    t = dict(stock_open=dict(bid=10, ask=10.1), side="call", opened=TS, entry=1.01)
    q = dict(stock=dict(bid=11.1, ask=11.2))
    assert equity_result(t, q, TS + 86400) == 10
    t.update(side="put", entry=1)
    assert equity_result(t, q, TS + 86400) == pytest.approx(-12 - 3 / 365, abs=0.0001)
    assert equity_result(t, {}, TS + 86400) is None


def test_encrypted_signal_replay_with_stock_and_exit_iv(tmp_path, monkeypatch):
    (tmp_path / "HEAD").write_text("initial")
    monkeypatch.setenv("RESEARCH_KEY", "c" * 32)
    key = ledger.vault()
    snap = sample()
    p = snap["universe"]["ABC"]
    p.update(stock=dict(bid=9.99, ask=10.01), context=dict(J=[1, 3, "NVDA"], K=[1, 2]))
    ledger.append(tmp_path, key, "initial", snap)
    state, head = ledger.load(tmp_path, key)
    nxt = sample(2)
    nxt["marks"] = {
        t["symbol"]: dict(bid=1.8, spot=11, iv=0.15, stock=dict(bid=10.99, ask=11.01))
        for t in state["active"]
    }
    ledger.append(tmp_path, key, head, nxt)
    recovered, _ = ledger.load(tmp_path, key)
    t = next(t for t in recovered["trades"] if t["book"] == "J/base")
    assert t["stock_net"] > 0 and t["end_iv"] == 0.15
    output = perf.report(recovered)
    assert "J · IV mindestens 5 Punkte gefallen" in output and "| J | 1 | 0 |" in output
    assert "NVDA" not in output and "ABC" not in output
