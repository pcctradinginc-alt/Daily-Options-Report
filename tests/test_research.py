from datetime import datetime, timedelta, timezone

import pytest

import legacy_v1 as main
import market_data
import research
import trading_journal as db


def cluster(t, title):
    return dict(ticker=t, headline_repr=title, news_alpha=75, confidence_score=8)


def candidate(t, direction, *args):
    expiry = str(datetime.now(timezone.utc).date()+timedelta(days=21))
    return dict(ticker=t, news_direction=direction, price=50, change_pct=5 if direction=="CALL" else -5, _src_quote="tradier",
                _data_quality_ok=True, gap_volume_confirmed=True, score=85,
                options=dict(option_symbol=t+"TEST", strike=50, expiration=expiry,
                             bid=0.99, ask=1.01, midpoint=1, conservative_entry=1.01,
                             spread_pct=2, ev_ok=True, iv_decimal=0.2))


def test_direction():
    cs = [cluster("C", "Merger announced"), cluster("D", "May raise outlook"),
          cluster("A", "A beats estimates"), cluster("B", "B cuts guidance"),
          cluster("E", "E beats estimates but cuts guidance")]
    assert [(p["ticker"], p["direction"]) for p in main.signals(cs)] == [("A", "CALL"), ("B", "PUT")]


def test_gate_vix_and_budget():
    d = candidate("ABC", "CALL")
    assert main.evaluate(d, 80, 19)["cleared"]
    assert not main.evaluate(d, 80, 25)["cleared"]
    d["options"].update(bid=1.99, ask=2.01, midpoint=2, conservative_entry=2)
    assert not main.evaluate(d, 80, 21)["cleared"]
    d["_liquidity_fail"] = True
    assert not main.evaluate(d, 80, 18)["cleared"]


def test_scan_restore_resolve(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "trading_minute", lambda t: True)
    monkeypatch.setattr(main, "fetch_all_feeds", lambda: [dict(title="SECRET", published=now.utctimetuple())])
    monkeypatch.setattr(main, "cluster_articles", lambda *a: [
        cluster("ABC", "SECRET raises guidance"), cluster("XYZ", "SECRET cuts guidance")])
    monkeypatch.setattr(main, "process_ticker", candidate)
    monkeypatch.setattr(main, "get_vix", lambda: 17)
    monkeypatch.setattr(main, "get_earnings", lambda *a: [])
    for _ in range(2):
        main.scan(now, {"tradier_token": "SECRET"})
    research.export(tmp_path)
    assert all("SECRET" not in p.read_text() for p in tmp_path.glob("*.jsonl"))
    monkeypatch.setenv("JOURNAL_DB_PATH", str(tmp_path / "next.db"))
    research.restore(tmp_path)
    assert "1 Scans" in research.report()
    assert "| Auswahl | 0 | 1 |" in research.report()
    assert "| Vergleich | 0 | 1 |" in research.report()
    monkeypatch.setattr(market_data, "get_option_quote", lambda *a: {"mid": 2})
    assert db.resolve_open_trades({"strict_bid": True}) == 0
    monkeypatch.setattr(market_data, "get_option_quote", lambda *a: {"bid": 2})
    assert db.resolve_open_trades({"strict_bid": True}) == 2
    assert "| Auswahl | 1 | 0 | 0 | 100.0%" in research.report()
    assert "97.70" in research.report()
    research.export(tmp_path)
    (tmp_path / "runs.jsonl").write_text("")
    monkeypatch.setenv("JOURNAL_DB_PATH", str(tmp_path / "bad.db"))
    with pytest.raises(ValueError, match="Corrupt"):
        research.restore(tmp_path)


def test_metrics():
    rows = [dict(resolution_id=i, resolved_at=str(i), status="resolved", entry_price=2,
                 exit_return_pct=r, quantity=1) for i, r in enumerate([20, -10, 0.1])]
    result = research.metrics(rows + [dict(status="open"), dict(status="expired_no_data")])
    assert result["net"] == pytest.approx(16.3)
    assert result["wins"] == result["pending"] == result["missing"] == 1
    assert result["dd"] == pytest.approx(22.40)
    assert result["pf"] == pytest.approx(38.7/22.4)


def test_closed_day(monkeypatch):
    monkeypatch.setattr(main, "trading_minute", lambda t: False)
    main.scan(datetime.now(timezone.utc), {})
    assert "0 Scans" in research.report()


def test_session_calendar():
    pytest.importorskip("exchange_calendars")
    assert not main.trading_minute(datetime(2026, 12, 25, 16, tzinfo=timezone.utc))
    assert main.trading_minute(datetime(2026, 12, 21, 16, tzinfo=timezone.utc))
