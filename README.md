# Daily Options Report · Optionsforschung v2

[Ergebnisse und Monatsbilanz](research/README.md) · [Läufe](https://github.com/pcctradinginc-alt/Daily-Options-Report/actions/workflows/research.yml) · [Studienregeln](src/study.py)

**Welche Signale verdienen nach Geld-Brief-Spanne, Zeitwertverlust und Gebühren Geld?** Der Scanner führt sechs getrennte virtuelle Depots und zeichnet beobachtete Optionskurse ab Studienstart auf. Es gibt keine Brokerorders, keine Sprachmodelle und keinen automatischen Versand. Die frühere Juli-Auswertung und das leere v1-Journal bleiben außerhalb der Studie.

## Vorab festgelegte Auswahl

| Depot | Testbare Hypothese | Auswahl pro Messzeitpunkt |
|---|---|---|
| A | Momentum | Größte absolute Bewegung ab 2 % gegenüber Vortag, in Kursrichtung |
| B | Gegenbewegung | Größte absolute Bewegung ab 3 %, gegen Kursrichtung |
| C | Quartalszahlen | Jüngste eindeutige Schlagzeile über übertroffene oder verfehlte Erwartungen |
| D | Prognosen | Jüngste eindeutige Prognoseerhöhung oder -senkung |
| E | Relative Optionsbewertung | Kleinste positive implizite Volatilität relativ zur realisierten 20-Tages-Volatilität unter 1, in Kursrichtung |
| F | Zufall | Gleichberechtigte reproduzierbare Ziehung aus zulässigen Call- und Put-Kandidaten |

Das feste Universum umfasst F, SOFI, INTC, BAC, T, PFE, SNAP, PLTR, UBER, AAL und XLF. Bis zu vier zusätzliche Ticker mit den jüngsten Ereignissen ergänzen es. Die Titelauswahl ist ein Forschungsdesign und begrenzt die Übertragbarkeit. C und D verwenden englische RSS-Überschriften mit Veröffentlichungszeit in den letzten 24 Stunden. Schlüsselwörter können Meldungen falsch zuordnen oder verpassen. Für die IV verwendet das System die vom Provider gelieferten, teils stündlich aktualisierten Greeks. Die historische Volatilität basiert auf 20 abgeschlossenen Tagesrenditen.

Jedes Depot startet mit 10.000 USD und darf je Beobachtung einen Kontrakt kaufen, sofern das freie Kapital reicht. Dieselbe Meldung kann zu verschiedenen Uhrzeiten neue Einstiege auslösen. Alle Trades desselben Depots teilen das Kapital. Testvarianten und Kontrollpositionen haben eigene Budgets. Keine Nachschüsse, keine Hebelfinanzierung. Der Basisversuch verwendet 30 Kalendertage Restlaufzeit und Delta 0,50 im Betrag. Jeweils nur ein Parameter ändert sich bei den sieben Alternativen.

- Restlaufzeit 14, 45 oder 60 Tage, maximal fünf Tage Abweichung
- Delta 0,30 oder 0,70, maximal 0,105 Abweichung
- Gewinnziel und Verlustgrenze +30/−20 % oder +75/−40 % anstelle von +50/−30 %

Die Auswahl erfolgt nach Nähe zur Laufzeit, dann Delta, dann Spread und Symbol. Der frühere rechnerische Gewinn aus der bisherigen Kursbewegung spielt keine Rolle. Der geschätzte Erwartungswert ist das beobachtete mittlere Nettoergebnis je abgeschlossenem Kontrakt. Er fließt nicht automatisch in die Regeln ein.

## Ausführung und Kosten

Der Workflow versucht werktags um 15.27, 17.27 und 19.27 Uhr UTC je eine Beobachtung innerhalb von 90 Minuten bei geöffneter NYSE. Ein Slot wird höchstens einmal gespeichert. Ausfälle werden nicht nachträglich mit späteren Kursen aufgefüllt. Zeitverzögerungen bei GitHub sind möglich. Die Uhrzeit im Bericht benennt den geplanten Slot. Das Journal enthält die tatsächliche Messzeit.

- Nur Standardkontrakte mit Faktor 100, mindestens 500 offenen Kontrakten, positivem Handelsvolumen und verfügbaren Stückzahlen. Geld und Brief höchstens 300 Sekunden alt, Spread höchstens 5 % des Geldkurses. VIX unter 20 erlaubt 250 USD je Einstieg, ab 20 nur 150 USD. VIX ab 25 oder fehlender gültiger VIX sperrt neue Trades. Offene Positionen werden weiter geprüft.
- Kauf zum angezeigten Briefkurs plus 0,01 USD, Verkauf zum Geldkurs minus 0,01 USD, jeweils pro Aktie. Pro Kontrakt fallen im Basisszenario zusätzlich 1,30 USD für beide Seiten zusammen an. Die Gebührenvergleiche mit 0 und 3 USD verwenden dieselben Trades. Dies sind Modellannahmen. Echte Ausführungen sind nicht garantiert.
- Die beobachteten Optionspreise enthalten den Zeitwertverlust bereits. Es erfolgt kein zusätzlicher Theta-Abzug. Gewinn- und Verlustgrenzen gelten auf den ausführbaren Modellpreis vor Gebühren. Bei fehlender Bewegung von 1 % in Zielrichtung greift der Zeitstopp ab 36 Stunden bis 14 Tagen Restlaufzeit, 72 Stunden bis 30 Tagen, sonst 108 Stunden. Ein fehlender Aktienkurs löst keinen Zeitstopp aus. Am Verfallstag schließt die erste verfügbare Geldnotierung die Position.
- Ohne aktuellen Geldkurs wird der Wert vorläufig mit null angesetzt. Nach Verfall ohne Kurs bleibt die volle Verlustreserve bestehen. Das ist eine konservative Untergrenze und kein beobachteter Verkauf oder offizieller Abrechnungskurs. Intraday-Schwankungen zwischen den Messzeitpunkten bleiben unbeobachtet.
- Depotwert und Drawdown enthalten alle offenen Positionen inklusive der vollständigen Gebührenreserve. Die Rendite auf Prämien ist kein jährlicher Portfolioertrag. Das Monatsdashboard gruppiert nach Einstiegsmonat. Ein Profitfaktor ohne beobachtete Verluste bleibt undefiniert.

## Vergleich und unabhängige Prüfung

Neben F wird für A bis E im Basisversuch eine Zufallsposition bei einem anderen Unternehmen zum selben Zeitpunkt gezogen. Richtung identisch, Laufzeitdifferenz höchstens fünf Tage, Delta-Differenz höchstens 0,10 und Prämie zwischen 65 und 135 % der gewählten Prämie. Gibt es keine passende Position, bleibt der Trade im Gesamtergebnis. Die Zahl der verfügbaren Paare erscheint separat. Zufallsprioritäten sind aus Studienversion, Slot, Gruppe und Symbol reproduzierbar.

Bis Ende 2027 dient die Studie zur Erkundung. Die Basisregeln bleiben für die separate Prüfung der Einstiege von 2028 bis Ende 2029 unverändert. Auswertung ab 15. März 2030 nach Ablauf aller Laufzeiten. Monatliche Zwischenstände und Varianten sind beschreibend. Sie entscheiden nicht über die Hypothesen.

1. Mindestens 200 abgeschlossene Vergleichspaare und mindestens 80 % Paarabdeckung je Strategie. Keine offenen oder unaufgeklärten Verfälle im ausgewerteten Bestand.
2. Profitfaktor mindestens 1,30 im Basisszenario.
3. Positive untere statistische Grenzen für den mittleren Nettogewinn bei 3 USD Kosten und den Vorteil gegenüber der Kontrollposition. Gruppierung nach 28-Tage-Blöcken, mindestens 20 Blöcke, näherungsweise einseitige Normalgrenze mit Bonferroni-Korrektur für zehn Tests.

Die Blockmethode setzt annähernd unabhängige Zeitblöcke voraus. Überschneidungen, fehlende Kurse, Ausfälle, Universum und Branchenunterschiede können die Aussagekraft reduzieren. Eine bestandene Prüfung garantiert keine künftigen Gewinne. Für Änderungen an den Handelsregeln eine neue Studienversion mit eigenem Journal beginnen.

## Betrieb und Datenschutz

GitHub Actions läuft ausschließlich im öffentlichen Repo auf einem Standard-Linux-Runner. Für den Workflow sind keine LLM-, Mail-, Datenbank- oder kostenpflichtigen Cloud-Dienste vorgesehen. Er verwendet nur den vorhandenen Tradier-Zugang über GET-Aufrufe unter /v1/markets und öffentliche RSS-Feeds. Pro Lauf sind höchstens 110 Tradier-Abfragen vorgesehen. Der Workflow eröffnet oder ändert kein Konto. Die Gebühren des bestehenden Kontos und die persönlichen Nutzungsrechte sind separat zu prüfen.

[GitHub Actions](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) · [Tradier-Konditionen](https://tradier.com/pricing) · [Nutzung](https://docs.tradier.com/brokerage-api/overview/faq) · [Daten und Aktualität](https://docs.tradier.com/brokerage-api/market-data)

Nur zusammengefasste Ergebnisse erscheinen im Dashboard. Jeder Snapshot enthält verschlüsselt die für den Vergleich ausgewählten Kandidaten, offenen und geschlossenen Positionen, Bewertungen und Diagnosen. Keine vollständigen Feeds oder API-Antworten. Die Git-Historie enthält verschlüsselte Dateien, deren Zeitpunkte und Größen sichtbar sind. Eine Verkettung und authentifizierte Verschlüsselung erkennen fehlende oder beschädigte Dateien. Der Replay prüft Entscheidungen und Depotstände erneut. Für die Reproduktion ist der passende Schlüssel erforderlich.

- TRADIER_TOKEN ist das notwendige GitHub-Actions-Secret für die Marktdaten.
- RESEARCH_KEY ist ein optionaler separater geheimer Zufallswert mit mindestens 32 zufälligen Bytes. Ohne diesen Wert wird ein eigener Journalschlüssel per HKDF aus dem vorhandenen Token abgeleitet. Keine Schlüssel ins Repo schreiben.
- **Vor einem Schlüssel- oder Tokenwechsel** das frühere Geheimnis sicher aufbewahren. Bei Umstellung auf einen separaten Schlüssel den alten Wert als PREVIOUS_RESEARCH_KEY für die bisherigen Daten verfügbar halten. Das Löschen des letzten passenden Schlüssels macht diese Historie unlesbar. Ein fehlgeschlagener Import setzt das Journal niemals still zurück.
- Der Push-Test liest Marktdaten und prüft das Datenformat. Er erzeugt keine Trades. Der manuelle Workflow folgt denselben Zeitfenstern wie der Zeitplan. Bei schwerwiegenden Datenlücken wird eine gespeicherte Beobachtung als fehlerhafter Lauf gemeldet. Die Recherche benötigt keinen manuellen Monatsstart.

### Lokal mit Python 3.12

```bash
python -m pip install -r requirements-study.txt pytest
python -m pytest -q tests/test_study.py
python src/main.py --mode replay
python src/main.py --dry-run
```

Der Replay benötigt keinen Netzwerkzugriff. Er nutzt exakt dieselbe Auswahl-, Ausführungs- und Kostenlogik wie der Live-Scanner. Der Probelauf schreibt keine Journaldateien. Für die vollständigen älteren Tests zusätzlich requirements.txt installieren. Die v1-Module dienen zur Regression. tools/payoff_sim.py ist nur ein synthetischer Stresstest mit vereinfachten Zeitpunkten und künstlichen Kursen.
