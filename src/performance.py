"""Descriptive exploration and locked forward comparison, in USD per contract."""

import math
import statistics
from collections import Counter, defaultdict
from datetime import date

from study import ARMS, BOOK, FEE, LIMIT, NAMES, SPLIT, value


def metrics(trades, fee=FEE):
    done = [t for t in trades if t.get("exit")]
    vals = [value(t) - fee for t in done]
    loss = -sum(min(v, 0) for v in vals)
    paid = sum(t["entry"] * 100 for t in done)
    return dict(
        n=len(vals),
        net=sum(vals),
        avg=statistics.mean(vals) if vals else None,
        rate=sum(v > 0 for v in vals) / len(vals) if vals else None,
        pf=sum(max(v, 0) for v in vals) / loss if loss else None,
        roi=sum(vals) / paid if paid else None,
        pending=len(trades) - len(done),
        missing=sum(t["missing"] for t in trades),
    )


def drawdown(values):
    peak = BOOK
    worst = 0
    for v in values:
        peak = max(v, peak)
        worst = max(worst, 1 - v / peak)
    return worst


def lower_bound(pairs):
    """Approximate one-sided, cluster robust mean bound, grouped in 28-day periods.

    2.808 ~ 99.75% one-sided (Bonferroni for 10 strategies x 2 endpoints).
    Small samples receive no inference. Assumes approximately independent blocks.
    """
    if not pairs:
        return None
    avg = statistics.mean(x for day, x in pairs)
    residual = defaultdict(float)
    for day, x in pairs:
        residual[date.fromisoformat(day).toordinal() // 28] += x - avg
    k = len(residual)
    if k < 20:
        return None
    se = math.sqrt(k / (k - 1) * sum(r * r for r in residual.values())) / len(pairs)
    return avg - 2.808 * se


def confirm(rows, refs, asof):
    # Never choose the first 200 winners to close. Use one fixed chronological cohort.
    cohort = [t for t in rows if SPLIT <= t["day"] < "2030-01-01"]
    complete = [t for t in cohort if t.get("exit")]
    pairs = [
        (t, refs[t["slot"]])
        for t in complete
        if t["slot"] in refs and refs[t["slot"]].get("exit")
    ]
    gains = [(t["day"], value(t) - 3) for t in complete]
    diffs = [(t["day"], value(t) - value(r)) for t, r in pairs]
    advantage = statistics.mean(d for _, d in diffs) if diffs else None
    if asof < "2030-03-15":
        return len(complete), len(pairs), advantage, None, None, "laufend"
    m = metrics(complete)
    if (
        len(pairs) < max(LIMIT, 0.80 * len(cohort))
        or len(complete) != len(cohort)
        or m["missing"]
        or any(r["missing"] for _, r in pairs)
    ):
        return len(complete), len(pairs), advantage, None, None, "unvollständig"
    bounds = lower_bound(gains), lower_bound(diffs)
    ok = None not in bounds and min(bounds) > 0 and (m["pf"] or 0) >= 1.30
    return (
        len(complete),
        len(pairs),
        advantage,
        *bounds,
        ("Kriterien erfüllt" if ok else "kein Nachweis"),
    )


def fmt(v):
    return "–" if v is None else f"{v:.2f}"


def pct(v):
    return "–" if v is None else f"{v:.1%}"


def breakdown(groups):
    result = [
        "| Gruppe | Abschlüsse | Ø netto | Netto | Profitfaktor |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, rows in sorted(groups.items()):
        m = metrics(rows)
        result.append(
            f"| {key} | {m['n']} | {fmt(m['avg'])} | {fmt(m['net'])} | {fmt(m['pf'])} |"
        )
    return result + [""]


def paired_stock(base):
    lines = [
        "## L · Aktie und Option beim selben Signal",
        "",
        "Durchschnitt in USD je vollständigem Paar. Die Aktienposition folgt dem Ausstieg der Option. Bei Puts ist der Vergleich eine modellierte Shortposition. Fehlende Kurse werden separat gezählt.",
        "",
        "| Signal | Paare | Ohne Paar | Ø Option netto | Ø Aktie netto | Ø Vorteil Option | Richtung richtig, Option im Minus |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for s, group in base.items():
        done = [t for t in group if t.get("exit")]
        matched = [
            t for t in done if not t["missing"] and t.get("stock_net") is not None
        ]
        option = statistics.mean(value(t) - FEE for t in matched) if matched else None
        stock = statistics.mean(t["stock_net"] for t in matched) if matched else None
        lost = sum((t.get("post_move") or 0) > 0 and value(t) < FEE for t in matched)
        delta = option - stock if matched else None
        lines.append(
            f"| {s} | {len(matched)} | {len(done) - len(matched)} | {fmt(option)} | {fmt(stock)} | {fmt(delta)} | {lost} |"
        )
    return lines + [""]


def dependencies(state, base):
    daily = defaultdict(dict)
    repeated = defaultdict(list)
    for s, group in base.items():
        seen = set()
        for t in group:
            key = t["ticker"], t["day"]
            repeated[
                s + (" · Wiederholung" if key in seen else " · erster Einstieg")
            ].append(t)
            seen.add(key)
    out = [
        "## Abhängigkeit der Basisdepots",
        "",
        "Erster Einstieg und Folgepositionen je Basiswert und UTC-Tag. Korrelation der täglichen Depotwertänderungen ab 20 gemeinsamen aktiven Tagen. Angezeigt werden die fünf stärksten Zusammenhänge nach Betrag.",
        "",
    ]
    for r, nav in zip(state["runs"], state["curve"]):
        daily[r["slot"][:10]] = nav
    previous = dict.fromkeys(NAMES, BOOK)
    changes = []
    for nav in daily.values():
        changes.append({s: nav[s] - previous[s] for s in NAMES})
        previous = nav
    corrs = []
    for s in NAMES:
        for other in NAMES:
            if other <= s:
                continue
            pairs = [(d[s], d[other]) for d in changes if d[s] and d[other]]
            if len(pairs) >= 20:
                x, y = zip(*pairs)
                if len(set(x)) > 1 and len(set(y)) > 1:
                    corrs.append((statistics.correlation(x, y), s, other, len(x)))
    if not corrs:
        out += ["Noch keine auswertbaren Korrelationspaare.", ""]
    else:
        out += [
            f"- {s}/{other} · {corr:.2f} bei {n} gemeinsamen Tagen"
            for corr, s, other, n in sorted(corrs, key=lambda row: -abs(row[0]))[:5]
        ] + [""]
    return out + breakdown(repeated)


def report(state):
    runs = state["runs"]
    rows = defaultdict(list)
    for t in state["trades"]:
        rows[t["book"]].append(t)
    base = {s: rows[s + "/base"] for s in NAMES}
    stats = {s: metrics(group) for s, group in base.items()}
    ranked = sorted(
        NAMES, key=lambda s: (stats[s]["n"] > 0, stats[s]["avg"] or 0), reverse=True
    )
    nav = state["curve"][-1] if runs else dict.fromkeys(NAMES, BOOK)
    lines = [
        "# Optionsforschung · v2.1",
        "",
        f"Stand {runs[-1]['slot'] if runs else 'vor dem ersten Börsenlauf'} UTC · {len(runs)} Beobachtungen · {sum(bool(r['health']) for r in runs)} mit Datenlücken",
        "",
        "## Rangfolge nach durchschnittlichem Nettoergebnis",
        "",
        "Je Strategie ein eigenes virtuelles Depot mit 10.000 USD. Basisvariante, ein Kontrakt je Einstieg. Alle Beträge in USD. Fehlende Geldkurse werden mit null bewertet. Die Rangfolge ist explorativ.",
        "",
        "| Strategie | Abschlüsse | Offen | Ohne Kurs | Gewinne | Ø netto | Netto realisiert¹ | Rendite auf Prämien | Profitfaktor | Depotwert | Max. Drawdown |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in ranked:
        m = stats[s]
        dd = drawdown(v[s] for v in state["curve"])
        lines.append(
            f"| {s} · {NAMES[s]} | {m['n']} | {m['pending']} | {m['missing']} | {pct(m['rate'])} | {fmt(m['avg'])} | {fmt(m['net'])} | {pct(m['roi'])} | {fmt(m['pf'])} | {nav[s]:.2f} | {pct(dd)} |"
        )
    lines += [
        "",
        "¹ Einschließlich voller Verlustreserve für Verfälle ohne Ausstiegskurs. Depotwert und Drawdown enthalten offene Positionen. Gebührenannahme 1,30 USD je Roundtrip. Der Profitfaktor bleibt ohne Verluste undefiniert.",
        "",
        "## Kostenvergleich · Netto gesamt",
        "",
        "| Strategie | 0 USD | 1,30 USD | 3 USD |",
        "|---|---:|---:|---:|",
    ]
    for s, group in base.items():
        lines.append(
            f"| {s} | "
            + " | ".join(fmt(metrics(group, c)["net"]) for c in (0, FEE, 3))
            + " |"
        )
    lines += [
        "",
        "## Signalvergleich · Erkundungszeitraum",
        "",
        "Je Paar gleicher Zeitpunkt, Richtung und ähnliche Prämie, Restlaufzeit und Delta. Die Referenz verwendet einen anderen Basiswert. Negative Differenzen sprechen gegen die Auswahl.",
        "",
        "| Signal | Paare | Ø Signal | Ø Referenz | Ø Vorteil |",
        "|---|---:|---:|---:|",
    ]
    for s in "ABCDEGHIJK":
        refs = {t["slot"]: t for t in rows["ref" + s + "/base"] if t.get("exit")}
        pairs = [
            (t, refs[t["slot"]])
            for t in base[s]
            if t["day"] < SPLIT and t.get("exit") and t["slot"] in refs
        ]
        means = [
            statistics.mean(value(pair[i]) - FEE for pair in pairs) if pairs else None
            for i in [0, 1]
        ]
        diff = means[0] - means[1] if pairs else None
        lines.append(
            f"| {s} | {len(pairs)} | {fmt(means[0])} | {fmt(means[1])} | {fmt(diff)} |"
        )
    lines += [
        "",
        "## Separate Vorwärtsprüfung ab " + SPLIT,
        "",
        "Fester Zeitraum 2028–2029 mit mindestens 200 Paaren je Basisstrategie. Untergrenzen für den Gewinn nach 3 USD Gebühren und die Differenz zur vergleichbaren Zufallsposition. Details im Studienplan.",
        "",
        "| Strategie | Abschlüsse | Paare | Ø Vorteil | Untergrenze netto | Untergrenze Vorteil | Status |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for s in "ABCDEGHIJK":
        n, k, d, g, a, status = confirm(
            base[s],
            {t["slot"]: t for t in rows["ref" + s + "/base"]},
            runs[-1]["slot"][:10] if runs else "",
        )
        lines.append(f"| {s} | {n} | {k} | {fmt(d)} | {fmt(g)} | {fmt(a)} | {status} |")
    lines += [""] + paired_stock(base) + dependencies(state, base)
    lines += ["", "## Monatsbilanz nach Einstiegsmonat · Basis", ""]
    months = defaultdict(list)
    cuts = defaultdict(list)
    for s, group in base.items():
        for t in group:
            months[t["day"][:7] + " · " + s].append(t)
            for tag in [t["side"], t["regime"], "UTC " + t["slot"][-4:][:2] + " Uhr"]:
                cuts[s + " · " + tag].append(t)
            cuts[
                s
                + (" · Spread unter 2 %" if t["spread"] < 0.02 else " · Spread ab 2 %")
            ].append(t)
            if t.get("pre_move") is not None:
                cuts[
                    s
                    + (
                        " · Reaktion bis 1 %"
                        if abs(t["pre_move"]) <= 0.01
                        else " · Reaktion über 1 %"
                    )
                ].append(t)
            if t.get("exit"):
                iv = "IV fehlt"
                if t.get("end_iv") and t["iv"] > 0:
                    iv = (
                        "IV mindestens 5 Punkte gefallen"
                        if t["end_iv"] <= t["iv"] - 0.05
                        else "IV sonst"
                    )
                cuts[s + " · " + iv].append(t)
            if t["age"] is not None:
                cuts[s + (" · bis 6 h" if t["age"] <= 6 else " · über 6 h")].append(t)
    lines += breakdown(months) + [
        "## Varianten · nur Erkundungszeitraum vor " + SPLIT,
        "",
    ]
    lines += breakdown(
        {
            s + "/" + arm: [t for t in rows[s + "/" + arm] if t["day"] < SPLIT]
            for s in NAMES
            for arm in ARMS
            if rows[s + "/" + arm]
        }
    )
    lines += [
        "## Richtung, Marktphase, Uhrzeit, Meldungen, Spread und IV · Basis",
        "",
    ] + breakdown(cuts)
    lines += ["## Datenqualität", ""]
    if runs:
        last = runs[-1]
        errors = Counter(x for r in runs for x in r["health"])
        lines += [
            f"Zuletzt {last['articles']} Meldungen und {last['news_count']} Unternehmen mit Ereignis. {last['contracts']} Kontrakte geprüft, {last['eligible']} Basiswerte mit Kandidaten.",
            "",
            f"Durch VIX gesperrte Beobachtungen {sum(r['vix_block'] for r in runs)}. Fehler je Quelle über alle Läufe {dict(errors)}.",
        ]
    else:
        lines += [
            "Noch keine Beobachtungen. Keine Aussage über Gewinn oder Verlust möglich."
        ]
    return "\n".join(lines) + "\n"
