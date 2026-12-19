"""Portable, versioned paper ledger. Never export raw API responses or config."""
import hashlib
import json
from collections import defaultdict
from contextlib import closing

import trading_journal as db
from monthly_winrate_report import wilson_ci

COLUMNS = {
    "runs": "run_id started_at market_date market_status vix article_count cluster_count no_trade no_trade_reason final_ticker final_direction",
    "signals": "signal_id run_id created_at ticker direction signal_strength horizon dte_days selected_trade score news_confidence_score ev_pct no_trade_reason sector",
    "paper_orders": "order_id signal_id run_id ticker option_symbol direction side quantity expiration strike limit_price simulated_fill_price filled fill_reason entry_spread_pct entry_price_vs_mid_pct created_at filled_at",
    "trade_resolutions": "resolution_id signal_id run_id ticker direction option_symbol expiration strike opt_type entry_price underlying_entry_price tp_pct sl_pct time_stop_hours time_stop_required_move_pct opened_at last_mark last_mark_at last_return_pct marks_json status exit_reason exit_return_pct is_win win_threshold_used resolved_at paper_order_id quantity fill_price",
    "outcomes": "outcome_id signal_id horizon due_at checked_at start_price end_price underlying_return_pct direction_return_pct status",
    "option_iv_history": "iv_id market_date created_at run_id signal_id ticker direction expiration strike dte_actual option_iv realized_vol_20d iv_to_rv source",
}


def restore(root):
    manifest = json.loads((root / "manifest.json").read_text())
    if set(manifest) != set(COLUMNS):
        raise ValueError("Incomplete ledger")
    with closing(db.connect()) as con, con:
        for table, names in COLUMNS.items():
            raw = (root / f"{table}.jsonl").read_bytes()
            if hashlib.sha256(raw).hexdigest() != manifest[table]:
                raise ValueError(f"Corrupt ledger: {table}")
            if con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise ValueError("Restore requires a fresh database")
            fields = names.split()
            sql = f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})"
            for line in raw.splitlines():
                row = json.loads(line)
                con.execute(sql, [row[k] for k in fields])
        if con.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Broken journal references")


def export(root):
    manifest = {}
    with closing(db.connect()) as con:
        if con.execute("SELECT 1 FROM runs WHERE no_trade=0 AND COALESCE(final_ticker,'')=''").fetchone():
            raise ValueError("Incomplete decision")
        for table, names in COLUMNS.items():
            fields = names.split()
            rows = con.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY {fields[0]}")
            raw = ''.join(json.dumps(dict(r), allow_nan=False, separators=(',', ':'))+'\n'
                          for r in rows).encode()
            (root / f"{table}.jsonl").write_bytes(raw)
            manifest[table] = hashlib.sha256(raw).hexdigest()
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2)+'\n')


def metrics(rows, fee=1.30):
    closed = sorted((r for r in rows if r["status"] == "resolved"),
                    key=lambda r: (r["resolved_at"], r["resolution_id"]))
    pnl = [(r["entry_price"] * r["exit_return_pct"] - fee) * r["quantity"] for r in closed]
    invested = sum(r["entry_price"] * 100 * r["quantity"] for r in closed)
    n = len(pnl)
    wins = sum(p > 0 for p in pnl)
    gains = sum(max(p, 0) for p in pnl)
    losses = -sum(min(p, 0) for p in pnl)
    peak = total = dd = 0
    for p in pnl:
        total += p
        peak = max(peak, total)
        dd = max(dd, peak-total)
    return dict(n=n, wins=wins, net=total, ci=wilson_ci(wins, n),
                roi=100*total/invested if invested else None,
                avg=total/n if n else None, pf=gains/losses if losses else None, dd=dd,
                pending=sum(r["status"] == "open" for r in rows),
                missing=sum(r["status"] == "expired_no_data" for r in rows))


def report():
    with closing(db.connect()) as con:
        rows = con.execute("""SELECT t.*, s.selected_trade FROM trade_resolutions t
                              JOIN signals s USING(signal_id)""").fetchall()
        runs, last, skipped = con.execute("SELECT count(*),max(market_date),sum(no_trade) FROM runs").fetchone()
        unfilled = con.execute("SELECT count(*) FROM paper_orders WHERE filled=0").fetchone()[0]
    selected = [r for r in rows if r["selected_trade"]]
    groups = {"Auswahl": selected, "Vergleich": [r for r in rows if not r["selected_trade"]]}
    months = defaultdict(list)
    for r in selected:
        months[r["opened_at"][:7]].append(r)
    groups.update(sorted(months.items()))
    lines = ["# Optionsforschung · v1", "",
             f"Letzter Handelstag {last or '–'} · {runs} Scans · {skipped or 0} ohne Auswahl · {unfilled} ungefüllte Orders",
             "", "Simulation in USD, ein Kontrakt je Signal. Monatsgruppen nach Einstieg, nur ausgewählte Trades.",
             "", "| Gruppe | Geschlossen | Offen | Ohne Exitkurs | Treffer (95 % Wilson) | Netto | Ø netto | Rendite auf Prämien | Profitfaktor | Max. Drawdown |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, group in groups.items():
        m = metrics(group)
        n = m['n']
        lo, hi = m['ci']
        hit = f"{m['wins']/n:.1%} ({lo:.1%}–{hi:.1%})" if n else "–"
        pf = f"{m['pf']:.2f}" if m['pf'] is not None else "–"
        values = (f"{m['net']:.2f} | {m['avg']:.2f} | {m['roi']:.2f}% | {pf} | {m['dd']:.2f}"
                  if n else "– | – | – | – | –")
        lines.append(f"| {name} | {n} | {m['pending']} | {m['missing']} | {hit} | {values} |")
    lines += ["", "## Kostenvergleich für die Auswahl", ""]
    for fee in (0, 1.30, 3):
        m = metrics(selected, fee)
        val = f"{m['net']:.2f} USD" if m["n"] else "keine Abschlüsse"
        lines.append(f"- Bei {fee:.2f} USD je Ein- und Ausstieg zusammen ergibt sich {val}.")
    lines += ["", "Die Tabelle verwendet 1,30 USD je Roundtrip als Annahme. Der Drawdown erfasst nur realisierte Ergebnisse. "
              "Offene und abgelaufene Positionen ohne Exitkurs fehlen in der Rendite. "
              "Tägliche Kurse können Intraday-Bewegungen verpassen. Überlappende Trades sind abhängig. "
              "Das Trefferintervall ist eine Orientierung und kein Nachweis für Profitabilität.", ""]
    return '\n'.join(lines)
