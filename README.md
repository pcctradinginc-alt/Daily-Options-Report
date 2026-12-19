# Daily Options Report · Paper Research v1

[Ergebnisse und Monatsübersicht](research/README.md) · [Laufhistorie](../../actions/workflows/research.yml)

Die automatische Studie startet mit einem neuen Journal. Für die frühere Strategie sind keine vollständigen Einzeltrades verfügbar. Die im [Juli dokumentierten fünf Trades](../../pull/2) gehören zu einer anderen Regelversion und fließen nicht in die Auswertung ein.

## Ablauf

- Montag bis Freitag um 15.37 UTC prüft GitHub Actions die NYSE-Sitzung. Pro Handelstag wird höchstens einmal gescannt. Bei geschlossener Börse werden keine Kurse als Ausführung gewertet.
- RSS-Meldungen mit Zeitstempel aus den letzten 24 Stunden werden nach Unternehmen zusammengefasst. Eindeutige Schlüsselwörter bestimmen die Richtung, etwa angehobene Prognosen für Calls und Gewinnwarnungen für Puts. Neutrale oder widersprüchliche Überschriften liefern kein Signal. Die Regeln erfassen nur einen Teil der Nachrichten und können sie falsch zuordnen.
- Bis zu fünf Kandidaten mit angestrebten 21 Tagen Restlaufzeit. Marktrichtung, Kursbewegung, Volumen, Nachrichtenqualität, Liquidität, Datenqualität, Sektor, Earnings und modellierter Optionswert begrenzen die Auswahl. Ab VIX 25 gibt es keine Auswahl. Budget pro Kontrakt 250 USD, ab VIX 20 nur 150 USD. Bei fehlendem VIX stoppt der Scan.
- Je Kandidat wird eine Order simuliert. Nur der bestplatzierte zugelassene Kandidat zählt als Auswahl. Die übrigen dienen als Vergleich, einschließlich abgelehnter Signale. Keine echten Orders, keine automatischen E-Mails und keine Sprachmodelle. Die früheren ML-Module sind offline und beeinflussen die Studie nicht.

## Auswertung

Primär zählt das durchschnittliche Nettoergebnis pro abgeschlossener Auswahl. Zusätzlich werden Summe, Gewinnquote, Profitfaktor, realisierter Drawdown und Nettorendite relativ zur Summe der eingesetzten Optionsprämien berechnet. Das ist keine Depotrendite. Je Trade ein Kontrakt mit Faktor 100. Der simulierte Einstieg liegt innerhalb der Geld-Brief-Spanne. Ausstieg zum positiven Geldkurs bei den gespeicherten spreadbereinigten Gewinn- und Verlustschwellen, Zeitlimit oder am Verfallstag. Fehlende Ausstiegskurse bleiben sichtbar und werden nicht als Gewinne oder Verluste geschätzt.

Der tägliche Snapshot kann untertägige Ausstiege verpassen. Die Basiswert-Zeithorizonte in outcomes.jsonl sind frühestmögliche Prüfzeitpunkte. Für die Optionsrendite zählen nur die Kontraktergebnisse. Kleine Stichproben, fehlende Kurse und gleichzeitig laufende Signale schränken die Aussagekraft ein. Der Vergleich ist keine randomisierte Kontrollgruppe. Bei Regeländerungen eine neue Studienversion starten.

## Betrieb und Daten

Der Workflow verwendet den Standard-Linux-Runner nur im öffentlichen Repository. Er benötigt das vorhandene Secret TRADIER_TOKEN für lesenden Marktdatenzugang. FINNHUB_KEY und SEC_USER_AGENT sind optional. Fehlende Finnhub-Daten beschränken die Prüfung von Quartalsterminen und Marktkapitalisierung. Vorhandene externe Abonnements werden nicht geändert. Es werden keine kostenpflichtigen KI-Dienste, Datenabos oder Cloud-Speicher eingerichtet.

Die sechs JSONL-Dateien unter research/ sind öffentlich. Sie enthalten simulierte Orders, Kontrakte, Bewertungszeitpunkte, Ergebnisse, Vergleichsdaten und Laufstatus. Keine Zugangsdaten, Mailadressen, Konten oder vollständigen News- und API-Antworten. Git versioniert jede Änderung auf main. Ein neues temporäres SQLite-Journal wird vor jedem Lauf aus den geprüften Dateien aufgebaut. Bei fehlenden oder beschädigten Dateien bricht der Import ab. In diesem Fall den kompletten Ordner aus dem letzten intakten Git-Stand wiederherstellen. Kein Zurücksetzen auf ein leeres Journal.

Unter Actions → Options research lässt sich ein Lauf manuell starten. Der erste Push des Workflows prüft die Einrichtung. Die täglichen Daten-Commits lösen keinen neuen Scan aus.

Lokal mit Python 3.12 im Repository-Stamm:

```bash
python -m pip install requests feedparser 'exchange-calendars>=4.5,<5' pytest
python -m pytest -q tests/test_research.py
python src/main.py --dry-run
```

Der Probelauf schreibt keine Journaldateien. Für die vollständige historische Testsuite zusätzlich requirements.txt installieren.
