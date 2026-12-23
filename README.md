# Weekly Stock Research Agent

Ein wöchentlicher KI-Agent, der mit Claude (Anthropic API) und Websuche mittelfristige Aktienideen (2–10 Wochen) recherchiert, sie gegen echte Marktdaten prüft und per Telegram meldet. Parallel handelt er automatisch in einem Alpaca-**Paper-Konto** (Fake-Geld). Antworten per Telegram („AAPL gekauft“, „TSMC zu riskant“) werden ausgewertet und fließen in die nächste Analyse ein.

> **In English:** A weekly research agent. Claude (web search) proposes mid-term stock ideas, deterministic Python guardrails verify every idea against live market data, and results go to Telegram. An Alpaca paper account trades the verified US ideas automatically. Free-text feedback from Telegram is turned into structured decisions and fed back into the next run. Structured output via forced tool calls, 64 offline tests, no real money involved.

**Kein Finanzberatungs-Tool.** Das Projekt ist ein technisches Experiment. Es gibt keine Belege, dass die Ideen Rendite bringen. Der Agent führt keine Orders auf einem echten Konto aus.

## Was das Projekt zeigt

- **LLM-Agent mit Werkzeugen:** Websuche für die Recherche, erzwungene Tool-Aufrufe für zuverlässig strukturierte Ausgabe.
- **LLM vorschlagen lassen, Code entscheiden lassen:** Alle harten Regeln (Haltedauer, Kursziel-Realismus, Momentum, Positionsgrößen, Limits) sind normaler, getesteter Python-Code.
- **Halluzinationen abfangen:** Kurse und Kursziele aus der Websuche werden gegen Live-Marktdaten geprüft, bevor etwas passiert.
- **Feedback-Schleife ohne Modelltraining:** Freitext-Antworten werden zu strukturierten Entscheidungen, die Positionen pflegen und als Kontext in den nächsten Prompt gehen. Zusätzlich misst ein Track Record die Kursentwicklung früherer Vorschläge.
- **Betriebssicherheit:** Fehler landen als Telegram-Nachricht bei mir, Kill-Switch, Dry-Run-Modus, Offline-Tests.

## Ablauf

```mermaid
flowchart TD
    T[Telegram: Feedback in Freitext] -->|täglich: collect| I[(inbox)]
    subgraph weekly["Wochenlauf, freitags"]
        I --> F[Claude: Feedback -> Entscheidungen]
        F --> S[(Positionen, Entscheidungen, Track Record)]
        S --> R[Claude + Websuche: Recherche-Memo]
        R --> ST[Claude: Memo -> strukturierte Daten, erzwungenes Tool]
        ST --> M[Echte Marktdaten laden: Alpaca / yfinance]
        M --> V[Claude: eigene Vorschläge korrigieren]
        V --> G{{Risk Guard in Python:\nKursabweichung, Kursziel-Realismus,\nMomentum, Haltedauer, Mindestpreis}}
        G -->|verifizierte US-Ticker| P[Alpaca Paper-Konto kauft/verkauft]
        G -->|alle Regionen| N[Telegram-Nachricht]
    end
```

Die Wochenlogik in Kürze:

1. **Recherche (Claude + Websuche):** Wochenrückblick, Termine der nächsten Wochen, Makrolage, Analystenmeinungen, Kandidaten mit Katalysator und Haltedauer 14–70 Tage. Ergebnis ist ein Freitext-Memo. Bestehende Positionen werden auf „halten oder verkaufen“ und Resthaltedauer geprüft.
2. **Strukturieren:** Ein zweiter Aufruf wandelt das Memo per erzwungenem Tool-Call in Daten um.
3. **Prüfen:** Echte Kurse werden geladen. Claude korrigiert seine Vorschläge. Danach entscheidet der Code (siehe unten).
4. **Handeln und melden:** Das Paper-Konto kauft nur verifizierte US-Ticker. Telegram bekommt alle Ideen, auch für Europa und Deutschland, die ich selbst bei meinem Broker prüfe.

## Design-Entscheidungen

**Strukturierte Ausgabe per Tool-Call statt „antworte als JSON“.** Die erste Version bat Claude, JSON als Text zu schreiben. Das scheiterte in der Praxis: Die Websuche mischte Zitat-Markup in Textfelder, außerdem tauchten unescapte Anführungszeichen auf („vibe coding“), und der Parser brach ab. Prompt-Anweisungen lösen das nicht zuverlässig. Jetzt gibt es zwei Schritte: erst Freitext-Recherche mit Websuche, dann ein erzwungener Tool-Aufruf ohne Websuche, bei dem die API die Felder als fertiges Objekt liefert. Zusätzlich normalisiert der Code alle Werte (Typen, Wertebereiche) und verwirft kaputte Einträge. Der Fall ist als Test festgehalten (`tests/test_llm.py`).

**Realitätscheck im Code.** Ein Beispiel aus der Praxis: Der Agent schlug eine Aktie mit Kursziel 730 bei einem Kurs von 500 und 14 Tagen Haltedauer vor, obwohl sie gerade an Momentum verloren hatte. Deshalb prüft `risk_guard.assess_proposal()` jeden Vorschlag deterministisch:

| Regel | Standard |
|---|---|
| Angenommener Kurs weicht vom echten Kurs ab | max. 10 % |
| Kursziel-Aufschlag | höchstens 4 % pro Woche Haltedauer, absolut max. 30 % |
| Kursziel unter aktuellem Kurs | verworfen |
| Verlorenes Momentum | −15 % in 30 Tagen oder −8 % in 5 Tagen |
| Haltedauer | 14 bis 70 Tage |
| Mindestkurs | 5 (keine Pennystocks) |

Der Fall aus der Praxis ist in `tests/test_risk_guard.py::test_amd_case_is_rejected` nachgestellt. Alle Schwellen stehen in `config.yaml`. Der Paper-Handel läuft zusätzlich nur auf **verifizierten** Kursen. Ideen ohne verifizierbaren Kurs gehen mit Warnhinweis nur an Telegram. Unterhalb von `paper_trading.min_confidence` kauft das Paper-Konto nicht, und offene Orders zählen als gehalten.

**Bereits gehaltene Aktien werden nie erneut vorgeschlagen.** Das steht nicht nur im Prompt, sondern wird im Code erzwungen.

**„Lernen“ ehrlich benannt.** Es gibt kein Fine-Tuning. Das Modell bekommt bei jedem Lauf (a) meine bisherigen Entscheidungen samt Begründung („zu riskant“, „keine Rüstung“) und (b) einen Track Record seiner früheren Vorschläge (Kursentwicklung seit Vorschlag, Ziel erreicht ja/nein) als Kontext. Das ist In-Context-Learning: einfach und nachvollziehbar, aber ohne Garantie, dass jedes Muster konsistent berücksichtigt wird.

**Telegram statt Push-Dienst.** Ein Push allein reicht nicht, weil ich in normaler Sprache antworten will. Telegram hält ungelesene Bot-Nachrichten nur etwa 24 Stunden vor. Daher sammelt `python main.py collect` täglich ohne LLM-Kosten Nachrichten in eine Inbox, und der Wochenlauf wertet sie aus. Nachrichten fremder Chats werden ignoriert.

**Lokal statt Cloud.** Der Zustand (Positionen, Feedback) ist privat und liegt in `data/` (nicht im Repo). Ein Windows-Aufgabenplaner reicht für zwei Termine pro Woche. Eine Cloud-Variante würde Zustandsspeicher und Geheimnisverwaltung brauchen, ohne hier Mehrwert zu bringen.

## Einrichtung (Windows)

Voraussetzungen: Python 3.11 oder neuer, ein Alpaca-Paper-Konto, ein Anthropic-API-Key mit Guthaben, ein Telegram-Bot.

```bat
git clone https://github.com/OliverMassa/weekly-stock-research-agent.git
cd weekly-stock-research-agent
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

1. **`.env` ausfüllen:** Alpaca-Paper-Keys, `ANTHROPIC_API_KEY`, Telegram-Token und Chat-ID. Den Telegram-Bot legst du bei `@BotFather` mit `/newbot` an. Schreibe dem Bot eine Nachricht und öffne `https://api.telegram.org/bot<TOKEN>/getUpdates`, dort steht deine Chat-ID. Den Token niemals teilen.
2. **Verbindung testen:** `python telegram_bot.py --test`
3. **Probelauf ohne Orders und ohne Versand:** `python main.py run --dry-run`. Die Nachricht erscheint in der Konsole, der Lauf wird unter `data/logs/` protokolliert.
4. **Echter Lauf:** `python main.py`
5. **Optional automatisieren** (Pfade anpassen). Ohne diesen Schritt startet der Agent nur von Hand:

```bat
schtasks /Create /SC WEEKLY /D FRI /ST 07:30 /TN "Agent Wochenlauf" /TR "\"C:\pfad\venv\Scripts\python.exe\" \"C:\pfad\main.py\""
schtasks /Create /SC DAILY /ST 20:00 /TN "Agent Feedback" /TR "\"C:\pfad\venv\Scripts\python.exe\" \"C:\pfad\main.py\" collect"
```

Der Rechner muss zur Laufzeit an sein. Im Aufgabenplaner lässt sich einstellen, dass verpasste Aufgaben nachgeholt werden.

**Notbremse:** Eine leere Datei `STOP` im Projektordner stoppt jeden Lauf.

**Feedback geben:** Einfach dem Bot antworten, z. B. „NVDA gekauft, 3 Stück zu 205“, „ENR.DE gibt es bei Trade Republic nicht“, „keine Rüstungsaktien mehr“.

## Konfiguration

Alles Wichtige steht in `config.yaml`: Modell, Kosten-Obergrenze für Websuchen, Realitätscheck-Schwellen, Paper-Limits, Telegram-Schwellen. In der Lernphase sind viele Ideen erlaubt. Später lassen sich `notification.min_confidence` erhöhen und `max_per_run` senken, damit nur wenige, sichere Meldungen pro Woche kommen.

## Tests

```bat
pip install -r requirements-dev.txt
python -m pytest
```

64 Tests laufen komplett offline mit einem simulierten Anthropic-Client: Risk-Guard-Regeln inklusive Praxisfall, strukturierte Ausgabe inklusive Zitat-Markup und `pause_turn`, Feedback-Auswertung, Zustand, Track Record, Telegram-Filter und ein End-to-End-Wochenlauf mit allen Fehlerpfaden. GitHub Actions führt sie bei jedem Push aus.

## Bekannte Grenzen

- **Kosten:** Ein Lauf kostet grob geschätzt 0,50 bis 1,50 $ API-Guthaben (Websuche und Tokens). Auch der Dry-Run ruft Claude auf. Der Agent wird deshalb derzeit von Hand gestartet.
- **Keine Performance-Aussage.** Es gab keinen Backtest. Ob die Ideen besser sind als ein Indexfonds, ist offen. Der Track Record in `data/proposals.jsonl` soll das mit der Zeit zeigen.
- **Kursdaten Europa** kommen von yfinance (inoffizielle Yahoo-Schnittstelle). Fällt sie aus, werden europäische Ideen als „nicht verifiziert“ markiert statt blind übernommen.
- **Alpaca handelt nur US-Aktien.** Europäische Ideen gehen deshalb nur per Telegram raus.
- **Trade Republic hat keine öffentliche API.** Verfügbarkeit lässt sich nicht automatisch prüfen. Meldest du „nicht handelbar“, wird die Aktie künftig ausgeschlossen.
- **Die Websuche liefert keine Echtzeitdaten.** Deshalb gibt es den Realitätscheck. Er mindert das Risiko, eliminiert es nicht.
- **Steuern** (Verlustverrechnung, Vorabpauschale) sind nicht berücksichtigt.

## Projektstruktur

```
main.py          Einstieg: Wochenlauf (run) und Feedback-Sammler (collect)
ai_analyst.py    Prompts und die drei Claude-Stufen
llm.py           Anthropic-Aufrufe: Recherche mit Websuche, erzwungene Tool-Calls
schemas.py       JSON-Schemas der strukturierten Antworten
risk_guard.py    Deterministische Regeln (Realitätscheck, Filter, Limits)
data_fetcher.py  Echte Marktdaten (Alpaca, yfinance, optional Finnhub)
state_store.py   Zustand in Dateien: Positionen, Entscheidungen, Track Record
telegram_bot.py  Senden, Einsammeln, Aufteilen langer Nachrichten
report.py        Aufbau der Telegram-Nachricht
executor.py      Orders im Alpaca-Paper-Konto
tests/           64 Offline-Tests
config.yaml      Schwellen und Einstellungen
```

## Lizenz

MIT, siehe [LICENSE](LICENSE).
