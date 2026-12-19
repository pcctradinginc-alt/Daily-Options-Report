"""Offline report helpers and optional manual mail delivery."""
import json
import logging
import smtplib
import sys
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from rules import RULES
logger = logging.getLogger(__name__)

def _apply_mandate(result: dict, mandated_ticker: str | None,
                   mandated_direction: str | None) -> dict:
    """Erzwingt die deterministisch getroffene Auswahl im Claude-Result.

    Claude formuliert nur — die Auswahl ist gesetzt. Ohne Mandat unverändert. Selektions-
    basiertes no_trade wird aufgehoben; harte VIX-/Budget-Stops setzt apply_vix_rules danach.
    """
    if not mandated_ticker:
        return result
    result["ticker"] = mandated_ticker
    if mandated_direction:
        result["direction"] = mandated_direction
    result["no_trade"] = False
    result["no_trade_grund"] = ""
    return result


def build_html(d: dict, today: str) -> str:
    G = "#34c759"; R = "#ff3b30"; O = "#ff9500"
    GR = "#86868b"; LG = "#c7c7cc"; DK = "#1d1d1f"
    BG = "#f5f5f7"; WH = "#ffffff"; BD = "#e5e5ea"
    no_trade = d.get("no_trade", False)

    def card(icon, bg, title, content):
        return (f'<div style="background:{WH};border-radius:18px;padding:28px;'
                f'margin-bottom:16px;box-shadow:0 2px 12px rgba(0,0,0,0.07);">'
                f'<div style="display:flex;align-items:center;margin-bottom:20px;">'
                f'<div style="width:36px;height:36px;background:{bg};border-radius:10px;'
                f'text-align:center;line-height:36px;margin-right:12px;font-size:18px;">{icon}</div>'
                f'<h2 style="margin:0;font-size:18px;font-weight:700;color:{DK};">{title}</h2>'
                f'</div>{content}</div>')

    def row(label, val, col=None, last=False):
        c = col or DK
        b = "" if last else f"border-bottom:1px solid {BD};"
        return (f'<div style="display:flex;justify-content:space-between;padding:10px 0;{b}">'
                f'<span style="font-size:14px;color:{GR};">{label}</span>'
                f'<span style="font-size:14px;font-weight:600;color:{c};">{val}</span></div>')

    def section(label, html, border=True):
        b = f"border-bottom:1px solid {BD};" if border else ""
        return (f'<div style="padding:14px 0;{b}">'
                f'<p style="margin:0 0 6px 0;font-size:11px;font-weight:600;color:{GR};'
                f'text-transform:uppercase;letter-spacing:0.06em;">{label}</p>'
                f'<p style="margin:0;font-size:13px;color:{DK};line-height:1.6;">{html}</p></div>')

    # ── Trade Card ────────────────────────────────────────
    if no_trade:
        trade_card = card("❌", "#ffeaea", f'<span style="color:{R};">No Trade</span>',
                          f'<p style="margin:0 0 16px 0;font-size:14px;color:{DK};">'
                          f'{d.get("no_trade_grund","")}</p>'
                          f'<div style="background:{BG};border-radius:12px;padding:16px;">'
                          f'<p style="margin:0;font-size:13px;color:{DK};line-height:1.6;">'
                          f'Kein Trade heute — Kapitalschutz bei erhöhter Volatilität. '
                          f'Morgen läuft die Analyse erneut.</p></div>')
    else:
        einsatz   = d.get("einsatz", 150)
        stop_loss = d.get("stop_loss_eur", round(einsatz * RULES.exit_stop_loss_pct))
        sl_txt    = f"{RULES.exit_stop_loss_pct * 100:.0f}%"
        tp_txt    = f"{RULES.exit_take_profit_pct * 100:.0f}%"
        trail_txt = f"{RULES.exit_trailing_after_tp_pct * 100:.0f}%"

        # ML Win-Probability (nur wenn vorhanden)
        ml_row = ""
        ml_prob = d.get("ml_win_prob")
        if ml_prob is not None:
            try:
                mlp = float(ml_prob) * 100.0
                ml_col = G if mlp >= 55 else (O if mlp >= 50 else R)
                ml_row = row("ML Win-Prob", f"{mlp:.0f}%", ml_col)
            except (ValueError, TypeError):
                ml_row = ""

        # Richtung korrekt aus Daten lesen
        direction     = d.get("direction", "CALL")
        direction_str = "Long Call" if direction != "PUT" else "Long Put"
        direction_col = G if direction != "PUT" else O
        trade_icon    = "✅" if direction != "PUT" else "🔽"
        card_bg       = "#e8f5e9" if direction != "PUT" else "#fff3e0"

        trade_rows = (
            row("Richtung",            direction_str, direction_col) +
            row("Strike",              d.get("strike","n/v")) +
            row("Laufzeit",            d.get("laufzeit","n/v")) +
            row("Delta",               d.get("delta","n/v")) +
            row("IV",                  d.get("iv","n/v")) +
            row("Bid / Ask",           str(d.get("bid","n/v")) + " / " + str(d.get("ask","n/v"))) +
            row("Midpoint",             d.get("midpoint","n/v")) +
            row("Einstieg konservativ", d.get("entry_price", d.get("conservative_entry","n/v"))) +
            row("Fill-Wahrscheinlichkeit", d.get("fill_probability","n/v")) +
            row("Options-EV",          str(d.get("ev_pct","n/v")) + "% / " + str(d.get("ev_dollars","n/v")) + "$") +
            row("Break-even Move",     str(d.get("breakeven_move_pct","n/v")) + "%") +
            ml_row +
            row("Time-Stop",           d.get("time_stop", d.get("time_stop_rule", "48h: +1% Zielrichtung sonst Exit prüfen"))) +
            row("Kontrakte",           str(d.get("kontrakte","n/v"))) +
            row("Einsatz",             str(einsatz) + "€") +
            row("Stop-Loss",           f"–{sl_txt} = max. " + str(stop_loss) + "€", R) +
            row("Take-Profit 1",       f"+{tp_txt} → 50% verkaufen", G) +
            row("Take-Profit 2",       f"Rest mit –{trail_txt} Stop", G) +
            row("Unusual Activity",    "JA 🔥" if d.get("unusual") else "nein",
                O if d.get("unusual") else DK, last=True)
        )
        bd    = d.get("begruendung_detail", {})
        items = [
            ("🏆", "Ticker",        bd.get("ticker_wahl","n/v")),
            ("📐", "Option",        bd.get("option_wahl","n/v")),
            ("⏱",  "Timing",        bd.get("timing","n/v")),
            ("⚖️", "Chance/Risiko", bd.get("chance_risiko","n/v")),
            ("⚠️", "Hauptrisiko",   bd.get("risiko","n/v")),
        ]
        begr = ""
        for i, (icon, label, text) in enumerate(items):
            b = f"border-bottom:1px solid {BD};" if i < len(items) - 1 else ""
            begr += (f'<div style="display:flex;gap:10px;padding:10px 0;{b}">'
                     f'<span style="font-size:16px;min-width:24px;">{icon}</span>'
                     f'<div><p style="margin:0 0 2px 0;font-size:10px;font-weight:700;'
                     f'color:{GR};text-transform:uppercase;">{label}</p>'
                     f'<p style="margin:0;font-size:12px;color:{DK};line-height:1.5;">{text}</p>'
                     f'</div></div>')
        trade_card = card(
            trade_icon, card_bg,
            d.get("ticker","") +
            f' <span style="font-size:14px;color:{direction_col};">{direction_str}</span>',
            trade_rows +
            f'<div style="margin-top:20px;background:{BG};border-radius:14px;'
            f'padding:8px 16px 4px 16px;">'
            f'<p style="margin:10px 0 4px 0;font-size:10px;font-weight:700;color:{GR};'
            f'text-transform:uppercase;">Begründung</p>{begr}</div>',
        )

    # ── VIX Warnung ───────────────────────────────────────
    vix_warning = ""
    if d.get("vix_warnung") and not no_trade:
        vix_warning = (f'<div style="background:#fff9e6;border-left:4px solid {O};'
                       f'border-radius:12px;padding:14px 18px;margin-bottom:16px;">'
                       f'<span style="font-size:18px;">⚠️</span>'
                       f'<span style="font-size:13px;font-weight:600;color:{DK};margin-left:8px;">'
                       f'Erhöhte Volatilität (VIX 20–24) – Einsatz auf '
                       f'<strong>{d.get("einsatz",150)}€</strong> reduziert</span></div>')

    # ── Exit Plan mit konkreten USD-Preisen ───────────────
    exit_card = ""
    if not no_trade:
        stop_pct  = RULES.exit_stop_loss_pct
        tp1_pct   = RULES.exit_take_profit_pct
        trail_pct = RULES.exit_trailing_after_tp_pct
        sl_txt    = f"{stop_pct * 100:.0f}%"
        tp_txt    = f"{tp1_pct * 100:.0f}%"
        trail_txt = f"{trail_pct * 100:.0f}%"
        stop_e    = round(d.get("einsatz", 150) * stop_pct)

        try:
            mid_f = float(str(d.get("midpoint", "0")).replace(",", "."))
        except (ValueError, TypeError):
            mid_f = 0.0

        try:
            kontr = int(str(d.get("kontrakte", "1")).replace("n/v", "1"))
        except (ValueError, TypeError):
            kontr = 1

        if mid_f > 0:
            stop_usd   = round(mid_f * (1 - stop_pct), 2)
            tp1_usd    = round(mid_f * (1 + tp1_pct), 2)
            tp2_usd    = round(tp1_usd * (1 - trail_pct), 2)
            cost_total = round(mid_f * 100 * kontr, 2)
            cost_str   = f"Einstieg: {mid_f:.2f} USD × {kontr} Kontrakt(e) = {cost_total:.2f} USD"
            stop_str   = f"–{sl_txt} → {stop_usd:.2f} USD (max. {stop_e}€ Verlust)"
            tp1_str    = f"+{tp_txt} → {tp1_usd:.2f} USD | 50% schließen"
            tp2_str    = f"Rest mit –{trail_txt} Stop → {tp2_usd:.2f} USD"
        else:
            cost_str = "Einstieg: n/v"
            stop_str = f"–{sl_txt} = max. {stop_e}€"
            tp1_str  = f"+{tp_txt} → 50% schließen"
            tp2_str  = f"Rest mit –{trail_txt} Stop"

        exit_card = card("🎯", "#fff3e0", "Exit-Plan",
                         row("Gesamtkosten",   cost_str) +
                         row("Stop-Loss",       stop_str, R) +
                         row("Take-Profit 1",   tp1_str, G) +
                         row("Take-Profit 2",   tp2_str, G) +
                         row("Zeit-Exit",       d.get("time_stop", d.get("time_stop_rule", "48h ohne +1% Zielbewegung → Exit prüfen"))) +
                         row("Delta Rebalance", "Delta > ±0.30 → prüfen") +
                         row("Vega Exit",       "IV +20% → 50% schließen", last=True))

    # ── Marktstatus ───────────────────────────────────────
    rc    = {"gruen": G, "gelb": O, "rot": R}.get(d.get("regime_farbe","gelb"), O)
    ampel = (f'<span style="display:inline-block;width:11px;height:11px;border-radius:50%;'
             f'background:{rc};margin-right:7px;vertical-align:middle;"></span>')
    try:
        vix_f = float(str(d.get("vix","15")).replace(",","."))
    except (ValueError, TypeError):
        vix_f = 15.0
    vix_pct   = min(100, int((vix_f / 40) * 100))
    vix_color = G if vix_f < 18 else (O if vix_f < 25 else R)

    markt_card = card("🔍", "#e8f0fe", "Marktstatus",
                      f'<div style="display:flex;justify-content:space-between;'
                      f'padding:12px 0;border-bottom:1px solid {BD};">'
                      f'<span style="font-size:14px;color:{GR};">Regime</span>'
                      f'<span style="font-size:15px;font-weight:700;color:{rc};">'
                      f'{ampel}{d.get("regime","n/v")}</span></div>'
                      f'<div style="padding:12px 0;border-bottom:1px solid {BD};">'
                      f'<div style="display:flex;justify-content:space-between;margin-bottom:6px;">'
                      f'<span style="font-size:14px;color:{GR};">VIX</span>'
                      f'<span style="font-size:16px;font-weight:700;color:{vix_color};">'
                      f'{d.get("vix","n/v")}</span></div>'
                      f'<div style="height:5px;background:#e5e5ea;border-radius:3px;">'
                      f'<div style="height:5px;width:{vix_pct}%;background:{vix_color};'
                      f'border-radius:3px;"></div></div></div>' +
                      section("Marktlage", d.get("markt","")) +
                      section("Strategie", d.get("strategie","")) +
                      row("Ausgeschlossen", d.get("ausgeschlossen","–"), last=True))

    # ── Ticker Tabelle ────────────────────────────────────
    def th(label, align="right"):
        return (f'<th style="padding:8px 6px;text-align:{align};font-size:11px;'
                f'font-weight:600;color:{GR};text-transform:uppercase;'
                f'border-bottom:2px solid {BD};">{label}</th>')

    def td(val, align="right", color=DK, bold=False):
        fw = "700" if bold else "500"
        return (f'<td style="padding:10px 6px;text-align:{align};font-size:12px;'
                f'font-weight:{fw};color:{color};border-bottom:1px solid {BD};">{val}</td>')

    rows_html = ""
    for t in d.get("ticker_tabelle", []):
        if t.get("ticker","") in ("X","","SYMBOL"):
            continue
        chg       = t.get("chg","")
        chg_col   = G if "+" in str(chg) else (R if "-" in str(chg) else DK)
        row_color = LG if t.get("ausgeschlossen") else DK
        bold      = bool(t.get("gewinner"))
        rows_html += (f'<tr {"style=background:#f0fff4;" if bold else ""}>' +
                      td(("★ " if bold else "") + t.get("ticker",""), "left",
                         G if bold else row_color, bold) +
                      td(t.get("kurs",""),   "right", row_color, bold) +
                      td(chg,               "right", chg_col,   bold) +
                      td(t.get("ma50",""),  "right", row_color) +
                      td(t.get("trend",""), "center",row_color) +
                      td(t.get("relvol",""),"right", O if t.get("unusual") else row_color) +
                      td(t.get("bull",""),  "right", row_color) +
                      td(t.get("score",""), "right", row_color, bold) + "</tr>")

    if not rows_html:
        rows_html = (f'<tr><td colspan="8" style="padding:16px;text-align:center;'
                     f'font-size:12px;color:{GR};">Keine Daten</td></tr>')

    tabelle_card = card("📋", "#f0f0f5", "Alle analysierten Titel",
                        f'<table style="width:100%;border-collapse:collapse;"><thead><tr>'
                        f'{th("Ticker","left")}{th("Kurs")}{th("Δ%")}{th("MA50")}'
                        f'{th("Trend","center")}{th("RelVol")}{th("Bull%")}{th("Score")}'
                        f'</tr></thead><tbody>{rows_html}</tbody></table>')

    # Status-Zeile zeigt korrekte Richtung
    if no_trade:
        status     = "NO TRADE"
        status_col = R
    else:
        direction  = d.get("direction", "CALL")
        status     = ("CALL · " if direction != "PUT" else "PUT · ") + d.get("ticker","")
        status_col = G if direction != "PUT" else O

    return (f'<html><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1.0"></head>'
            f'<body style="margin:0;padding:0;background:{BG};'
            f"font-family:-apple-system,BlinkMacSystemFont,'Helvetica Neue',Arial,sans-serif;\">"
            f'<div style="max-width:620px;margin:0 auto;padding:32px 16px;">'
            f'<div style="text-align:center;margin-bottom:28px;">'
            f'<p style="margin:0 0 6px 0;font-size:12px;font-weight:600;color:{GR};'
            f'letter-spacing:0.08em;text-transform:uppercase;">Daily Options Report</p>'
            f'<h1 style="margin:0 0 8px 0;font-size:30px;font-weight:700;color:{DK};">'
            f'Daily Options Report</h1>'
            f'<div style="display:inline-block;background:{WH};border-radius:20px;'
            f'padding:6px 18px;box-shadow:0 1px 6px rgba(0,0,0,0.08);">'
            f'<span style="font-size:14px;color:{GR};">'
            f'{d.get("datum",today)} &nbsp;|&nbsp; '
            f'VIX <strong>{d.get("vix","n/v")}</strong> &nbsp;|&nbsp; '
            f'<strong style="color:{status_col};">{status}</strong>'
            f'</span></div></div>'
            f'{trade_card}{vix_warning}{exit_card}{markt_card}{tabelle_card}'
            f'<div style="text-align:center;padding:20px 0;'
            f'border-top:1px solid {BD};margin-top:8px;">'
            f'<p style="margin:0;font-size:12px;color:{GR};">VIX ✓ · Earnings ✓ · Greeks ✓</p>'
            f'</div></div></body></html>')


# ══════════════════════════════════════════════════════════
# EMAIL
# ══════════════════════════════════════════════════════════

def send_email(subject: str, html_content: str, cfg: dict) -> bool:
    recipient = cfg.get("gmail_recipient","")
    sender    = cfg.get("smtp_sender","")
    password  = cfg.get("smtp_password","")
    host      = cfg.get("smtp_host","smtp.gmail.com")
    port      = int(cfg.get("smtp_port", 587))

    if not all([recipient, sender, password]):
        logger.warning("SMTP nicht vollständig konfiguriert — Email nicht verschickt")
        return False

    msg            = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = sender
    msg["To"]      = recipient
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(sender, password)
            smtp.sendmail(sender, recipient, msg.as_string())
        logger.info("Email verschickt an %s", recipient)
        return True
    except smtplib.SMTPException as e:
        logger.error("SMTP-Fehler: %s", e)
        return False
    except OSError as e:
        logger.error("Netzwerk-Fehler beim Email-Versand: %s", e)
        return False


# ══════════════════════════════════════════════════════════
# MONATLICHER WIN-RATE REPORT
# ══════════════════════════════════════════════════════════

def _fmt_rate(block: dict) -> str:
    """'62% (n=21, CI 41–79%)' — oder '—' bei leerer Stichprobe."""
    if not block or not block.get("n"):
        return "—"
    wr = block.get("win_rate")
    if wr is None:
        return f"n={block['n']}"
    s = f"{wr * 100:.0f}% (n={block['n']}"
    lo, hi = block.get("ci_low"), block.get("ci_high")
    if lo is not None and hi is not None:
        s += f", CI {lo * 100:.0f}–{hi * 100:.0f}%"
    return s + ")"


def build_monthly_winrate_html(stats: dict) -> str:
    """Rendert den monatlichen Win-Rate-Report. Erwartet das stats-Dict aus
    monthly_winrate_report.compute_stats(). Zeigt Stichprobengrößen + Konfidenz-
    intervalle und ist ehrlich bei zu wenig Daten (keine Schein-Signifikanz)."""
    G = "#34c759"; R = "#ff3b30"; O = "#ff9500"
    GR = "#86868b"; DK = "#1d1d1f"; BG = "#f5f5f7"; WH = "#ffffff"; BD = "#e5e5ea"

    def card(icon, bg, title, content):
        return (f'<div style="background:{WH};border-radius:18px;padding:24px;margin-bottom:16px;'
                f'box-shadow:0 2px 12px rgba(0,0,0,0.07);">'
                f'<div style="display:flex;align-items:center;margin-bottom:16px;">'
                f'<div style="width:34px;height:34px;background:{bg};border-radius:10px;'
                f'text-align:center;line-height:34px;margin-right:12px;font-size:17px;">{icon}</div>'
                f'<h2 style="margin:0;font-size:17px;font-weight:700;color:{DK};">{title}</h2>'
                f'</div>{content}</div>')

    def row(label, val, col=None, last=False):
        b = "" if last else f"border-bottom:1px solid {BD};"
        return (f'<div style="display:flex;justify-content:space-between;padding:9px 0;{b}">'
                f'<span style="font-size:13px;color:{GR};">{label}</span>'
                f'<span style="font-size:13px;font-weight:600;color:{col or DK};">{val}</span></div>')

    def table(title, rows):
        if not rows:
            body = f'<tr><td colspan="2" style="padding:12px;color:{GR};font-size:12px;">Keine Daten</td></tr>'
        else:
            body = ""
            for r in rows:
                wr = r.get("win_rate")
                if wr is None:
                    wcol = DK
                else:
                    wcol = G if wr >= 0.55 else (O if wr >= 0.45 else R)
                val = r.get("display") or _fmt_rate(r)
                body += (f'<tr><td style="padding:8px 6px;font-size:12px;color:{DK};'
                         f'border-bottom:1px solid {BD};">{r.get("label","")}</td>'
                         f'<td style="padding:8px 6px;font-size:12px;text-align:right;color:{wcol};'
                         f'border-bottom:1px solid {BD};">{val}</td></tr>')
        return (f'<p style="margin:14px 0 6px 0;font-size:11px;font-weight:700;color:{GR};'
                f'text-transform:uppercase;letter-spacing:0.05em;">{title}</p>'
                f'<table style="width:100%;border-collapse:collapse;"><tbody>{body}</tbody></table>')

    month = stats.get("month_label", "")
    overall = stats.get("overall", {})
    ml = stats.get("ml", {})

    # Hinweis bei zu wenig Daten.
    notice = ""
    if stats.get("insufficient"):
        notice = (f'<div style="background:#fff9e6;border-left:4px solid {O};border-radius:12px;'
                  f'padding:14px 18px;margin-bottom:16px;font-size:13px;color:{DK};">⚠️ '
                  f'Noch zu wenig abgeschlossene Trades (n={overall.get("n",0)} < '
                  f'{stats.get("min_sample",30)}) für belastbare Aussagen. Die Zahlen sind rein '
                  f'deskriptiv — Konfidenzintervalle sind entsprechend breit.</div>')

    # Overall.
    rec_block = overall.get("recommended", {})
    overall_card = card("📊", "#e8f0fe", "Gesamt-Win-Rate",
                        row("Alle aufgelösten Trades", _fmt_rate(overall),
                            G if (overall.get("win_rate") or 0) >= 0.5 else R) +
                        row("Nur empfohlene (versendet)", _fmt_rate(rec_block)) +
                        row("Ø Return Gewinner", f'{overall.get("avg_win_ret","n/v")}%', G) +
                        row("Ø Return Verlierer", f'{overall.get("avg_loss_ret","n/v")}%', R, last=True))

    # Struktureller Drag: legt offen, wie viel Bewegung der Trade ALLEIN wegen Near-Ask-Entry +
    # Bid-Exit braucht (Spread), unabhängig von der Richtung. Erklärt "0 TP, alles TIME_STOP/SL".
    structural_card = ""
    if overall.get("structural_n"):
        rtd = overall.get("round_trip_drag_pct")
        asym = overall.get("barrier_asymmetry")
        tpg = overall.get("tp_mid_gain_needed_pct")
        structural_card = card(
            "🧱", "#fdecea", "Strukturelle Payoff-Geometrie (Spread-Drag)",
            row("Ø Round-Trip-Drag (flat)", "n/v" if rtd is None else f"−{rtd:.1f}%",
                R if (rtd or 0) > 0 else GR) +
            row("Ø Mid-Move für TP (+50%)", "n/v" if tpg is None else f"+{tpg:.1f}%", O) +
            row("Ø Barriere-Asymmetrie (TP:SL)",
                "n/v" if asym is None else f"{asym:.2f}×",
                R if (asym or 0) >= 1.5 else O) +
            row("Basis", f'aufgelöste Trades mit gespeicherter Geometrie (n={overall.get("structural_n",0)})',
                GR, last=True))

    # ML-Impact.
    if not ml.get("available"):
        ml_inner = row("Status", "ML nicht verfügbar (sklearn/Modell fehlt)", GR, last=True)
    elif not ml.get("reliable"):
        ml_inner = row("Status", ml.get("note", "Modell noch nicht verlässlich"), O, last=True)
    else:
        imp = ml.get("impact_pp")
        imp_txt = "n/v" if imp is None else f'{"+" if imp >= 0 else ""}{imp:.0f}pp'
        imp_col = G if (imp or 0) > 0 else (R if (imp or 0) < 0 else GR)
        ml_inner = (
            row(f'Gefiltert (≥{int(ml.get("threshold",0.55)*100)}%)', _fmt_rate(ml.get("filtered", {})), G) +
            row("Ungefiltert (alle)", _fmt_rate(ml.get("unfiltered", {}))) +
            row("ML-Impact (Differenz)", imp_txt, imp_col) +
            row("Methodik", ml.get("note", "out-of-sample/forward"), GR, last=True))
    ml_card = card("🤖", "#f3e8ff", "ML-Mehrwert (ehrlich, out-of-sample)", ml_inner)

    # Breakdown-Tabellen.
    breakdown = card("🧭", "#f0f0f5", "Aufschlüsselung",
                     table("Pro Monat (letzte 6)", stats.get("by_month", [])) +
                     table("Pro Horizon", stats.get("by_horizon", [])) +
                     table("Pro Signal-Stärke", stats.get("by_strength", [])) +
                     table("Pro Sektor", stats.get("by_sector", [])) +
                     table("Pro VIX-Regime", stats.get("by_regime", [])) +
                     table("Exit-Gründe (Anteil aufgelöster Trades)", stats.get("exit_reasons", [])))

    # Paper-Trading (simuliert, ehrlich): Fill-Rate, PnL, Profit-Factor, Max-DD.
    paper = stats.get("paper", {})

    def _money(v):
        if v is None:
            return "n/v"
        return f'{"+" if v >= 0 else "−"}${abs(v):,.0f}'

    fr = paper.get("fill_rate")
    pf = paper.get("profit_factor")
    pnl = paper.get("paper_pnl")
    wrf = paper.get("win_rate_filled")
    mdd = paper.get("max_drawdown") or 0
    pf_col = DK if pf is None else (G if pf >= 1.2 else (R if pf < 1.0 else O))
    paper_inner = (
        row("Orders gesamt", str(paper.get("n_orders", 0))) +
        row("Fill-Rate",
            "n/v" if fr is None else f'{fr*100:.0f}% ({paper.get("n_filled",0)}/{paper.get("n_orders",0)})',
            G if (fr or 0) >= 0.8 else O) +
        row("No-Fill (kein Label)", str(paper.get("n_no_fill", 0)), GR) +
        row("Paper-PnL (1 Kontrakt/Trade)", _money(pnl), G if (pnl or 0) >= 0 else R) +
        row("Profit-Factor", "n/v" if pf is None else f'{pf:.2f}', pf_col) +
        row("Max-Drawdown", f'−${mdd:,.0f}' if mdd else "$0", R if mdd else GR) +
        row("Win-Rate (nur gefüllte)",
            "n/v" if wrf is None else f'{wrf*100:.0f}% (n={paper.get("n_resolved",0)})',
            G if (wrf or 0) >= 0.5 else R, last=True))
    paper_card = card("📝", "#fff3e0", "Paper-Trading (simuliert, Entry≈Limit · Exit am Bid)", paper_inner)

    # Feature-Importances.
    fi = stats.get("feature_importance", [])
    if fi:
        fi_rows = "".join(
            row(f["feature"], f'{f["importance"]*100:.1f}%') for f in fi[:10]
        )
        interp = stats.get("feature_interpretation", "")
        fi_card = card("🔬", "#e8f5e9", "Feature-Importances (Modell)",
                       fi_rows + (f'<p style="margin:12px 0 0 0;font-size:12px;color:{GR};'
                                  f'line-height:1.5;">{interp}</p>' if interp else ""))
    else:
        fi_card = card("🔬", "#e8f5e9", "Feature-Importances (Modell)",
                       row("Status", "Noch kein trainiertes Modell", GR, last=True))

    return (f'<html><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1.0"></head>'
            f'<body style="margin:0;padding:0;background:{BG};'
            f"font-family:-apple-system,BlinkMacSystemFont,'Helvetica Neue',Arial,sans-serif;\">"
            f'<div style="max-width:620px;margin:0 auto;padding:32px 16px;">'
            f'<div style="text-align:center;margin-bottom:24px;">'
            f'<p style="margin:0 0 6px 0;font-size:12px;font-weight:600;color:{GR};'
            f'letter-spacing:0.08em;text-transform:uppercase;">Daily Options Report</p>'
            f'<h1 style="margin:0 0 4px 0;font-size:28px;font-weight:700;color:{DK};">'
            f'Monthly Win-Rate Report</h1>'
            f'<p style="margin:0;font-size:15px;color:{GR};">{month}</p></div>'
            f'{notice}{overall_card}{structural_card}{paper_card}{ml_card}{breakdown}{fi_card}'
            f'<div style="text-align:center;padding:18px 0;border-top:1px solid {BD};margin-top:8px;">'
            f'<p style="margin:0;font-size:11px;color:{GR};">Label: echte Exit-Regeln (TP/SL/Time-Stop) '
            f'auf Optionsebene · forward-only</p></div></div></body></html>')


def send_monthly_winrate_email(cfg: dict, stats: dict | None = None, dry_run: bool = False) -> bool:
    """Baut den Monatsreport und verschickt ihn (oder speichert ihn im Dry-run).

    Wird ohne stats lazy aus monthly_winrate_report berechnet (kein Import-Zyklus,
    da der Import erst zur Laufzeit erfolgt)."""
    if stats is None:
        from monthly_winrate_report import compute_stats
        stats = compute_stats(cfg)

    html = build_monthly_winrate_html(stats)
    ml = stats.get("ml", {})
    impact = ml.get("impact_pp")
    if ml.get("reliable") and impact is not None:
        suffix = f' | ML Impact: {"+" if impact >= 0 else ""}{impact:.0f}pp'
    elif not ml.get("available"):
        suffix = " | ML: n/v"
    else:
        suffix = " | ML: noch zu wenig Daten"
    subject = f"📈 Daily Options Report – Monthly Win-Rate {stats.get('month_label','')}{suffix}"

    if dry_run:
        with open("monthly_winrate_preview.html", "w", encoding="utf-8") as f:
            f.write(html)
        logger.info("Dry-run: monthly_winrate_preview.html gespeichert (%s)", subject)
        return True
    return send_email(subject, html, cfg)


# ══════════════════════════════════════════════════════════
# DIREKTE AUSFÜHRUNG
# ══════════════════════════════════════════════════════════
