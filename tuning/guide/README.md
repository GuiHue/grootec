# Geführtes Tuning: erst X, dann Y1 + Y2, dann XY, Z und A für sich

Claude Code auf dem Maschinenrechner liest die Aufnahmen, wählt die nächsten Werte und begründet sie. Du gibst sie frei. Dann schreibt Claude die Werte und lädt
das Testprogramm. **LinuxCNC, Referenzfahrt und Testlauf startest immer nur du**, mit dem Not-Aus in der Hand. Claude nimmt auf, wertet aus und kommt von
selbst mit dem nächsten Vorschlag, bis die Ziele erreicht sind oder weitere Runden nichts mehr bringen.
`tune.py` prüft jeden Vorschlag gegen feste Grenzen je Schritt, wertet die Aufnahme nach festen Definitionen aus und nimmt zurück, was auffällt. Regeln: [SPEC.md](SPEC.md).

Ziel, gemessen an den Motorgebern: 0,03 mm bis 1,5 m/min (Aluminium) und 0,10 mm bis 6 m/min (Holz, Kunststoff).
Ändern: `guide/tune.py goal --um 20 --feed 1500`.

## Der Ablauf im Überblick

Jeder Pfeil beginnt bei dem, der den Schritt auslöst, gestrichelte Pfeile sind Antworten und Daten. Orange: Ohne dich geht es dort nicht weiter.

```mermaid
sequenceDiagram
    autonumber
    actor G as Du
    participant C as Claude Code
    participant S as Skripte<br/>(tuning/)
    participant A as Antriebe<br/>X, Y1, Y2
    participant L as LinuxCNC
    participant T as toolcrib

    G->>C: „Starte das Tuning“
    C->>S: tune.py read
    S->>A: Parameter lesen (EtherCAT)
    A-->>S: jetzige Werte

    loop Runden: erst X, dann Y1 + Y2, dann XY
        opt nur bei X, zwei- bis dreimal
            G->>C: Screenshot der System Analysis aus ASDA-Soft
        end
        opt einmal, vor dem ersten Y-Lauf
            G->>C: Portal ist rechtwinklig und geprüft
        end
        C->>C: Aufnahmen ansehen, nächste Werte wählen
        C->>S: tune.py propose: Werte, Grund, Vorhersage
        S-->>C: geprüft, zu große Schritte abgelehnt
        C->>S: tune.py plan
        C->>G: alte und neue Werte, Grund, Vorhersage, Fahrbereich
        rect rgba(255, 170, 0, 0.18)
            Note over G,L: Freigabe und jeder Start kommen von dir
            G->>L: schließen, wenn Werte geändert werden
            G->>C: Freigabe für genau diese Werte und einen Lauf
            C->>S: tune.py step PLAN --write
            S->>A: Werte schreiben und zurücklesen
            G->>L: LinuxCNC starten, F1, F2, Home All
            S->>L: Programm laden, Aufzeichnung starten
            G->>L: Programm starten (R), Not-Aus in der Hand
        end
        L->>A: Sollpositionen, Achsen fahren
        A-->>L: Istposition, Schleppfehler, Moment
        opt Grenze überschritten
            L->>L: tune_guard schaltet die Maschine aus
        end
        L-->>S: Aufnahme (CSV)
        S->>S: auswerten und ins Protokoll schreiben
        S-->>T: Runde hochladen, wenn eingerichtet
        S-->>C: Kennzahlen, Vorhersage gegen Messung
        opt Auffälligkeit in der Aufnahme
            S-->>C: Änderung zurücknehmen, mit neuer Freigabe
        end
        G->>C: nur falls es gepfiffen oder gebrummt hat
    end

    opt wenn du es willst: großer Bereich
        Note over G,L: X, Y, dann beide, jeder Lauf wie oben mit eigener Freigabe
    end
    C->>G: Endstand, Vorschlag zum Speichern
    G->>C: Freigabe zum Speichern (X, dann Y1 + Y2)
    C->>S: write_params.py save
    S->>A: dauerhaft speichern
```

Claude Code startet keine Bewegung und schreibt keinen Wert ohne deine Freigabe. LinuxCNC startest immer nur du.

## Wer wählt die Werte?

Claude, innerhalb dieser Grenzen je Schritt. Was darüber liegt, lehnt das Skript ab, bevor du es siehst.

| Parameter | höchstens nach oben | höchstens nach unten |
|---|---|---|
| 1 + P1.037 (Trägheit) | 25 % | 20 % |
| P2.004, P2.006 (Drehzahlregler) | 20 % | 20 % |
| P2.004 × (1 + P1.037) zusammen | 25 % | |
| P2.000, P2.089 (Lageregler, Befehlsantwort) | 25 % | 20 % |
| P2.025, P2.049 (Filter) | 25 % | 20 % |
| P1.062 (Reibung) | 2 Punkte | 2 Punkte |
| P2.002 / P2.091, P2.092 (Vorsteuerung) | 25 / 10 Punkte | 25 / 10 Punkte |

Dazu höchstens 3 Parameter je Schritt und feste Obergrenzen, zum Beispiel P2.004 bis 314 und P2.089 bis 150. Die Prozentwerte sind Schätzungen, das Handbuch nennt keine.

Vor jedem Lauf sagt Claude voraus, was herauskommt. Am Ende steht, wie gut das gestimmt hat. Neben jedem Vorschlag steht, was die festen Regeln getan hätten.
Nur nach festen Regeln: `guide/tune.py new <name> --rules`, oder in einer laufenden Sitzung ab dem nächsten Abschnitt `guide/tune.py lead rules`. Zurück zu Claude: `lead claude`.
Eine Sitzung aus der Zeit vor dieser Funktion läuft nach festen Regeln weiter.

## Von innen nach außen, und schneller (ab 28.12.2026)

Der Regler des A3 ist verschachtelt: Stromregler (fest, nichts einzustellen), darüber der Drehzahlregler (P1.037, P2.004, P2.006, Filter P2.025/P2.049, Notch),
darüber der Lageregler (P2.000), davor die Befehlsantwort von 2DOF (P2.089). Claude arbeitet in dieser Reihenfolge und schließt jede Stufe ab, bevor die nächste
äußere beginnt. Bei neuen Sitzungen lehnt `tune.py` ab, P2.000 oder P2.089 anzuheben, solange P1.037 nicht zur gemessenen Trägheit passt, und P2.089, solange
P2.000 über P2.004 / 4 liegt. Die ganze Zuordnung der Parameter steht im Skill `servo-tuning`.

Neue Sitzungen bewerten außerdem anders als bisher (Anlass war xy-3 mit 7 Y-Läufen ohne Fortschritt):

- Überschwingen wird mit der bisher gemessenen Streuung verglichen, nicht mit dem besten Wert.
- Nach einer Rücknahme folgt kein Kontrolllauf mehr. Die alten Werte sind schon sauber gemessen, es geht sofort mit einem anderen Vorschlag weiter.
- Überschwingen allein deckelt den Drehzahlregler nicht mehr.

Alte Sitzungen (xy-1 bis xy-3) entscheiden weiter wie vorher. Für Y also eine neue Sitzung anlegen.

**Große Schritte, nur auf deine Entscheidung:** `guide/tune.py new xy-4 --steps large` oder in einer laufenden neuen Sitzung `guide/tune.py lead claude --steps large`
(zurück mit `--steps small`). Dann gilt auf einer einzelnen Achse: Die wirkliche Verstärkung des Drehzahlreglers darf je Runde um 60 % statt 25 % steigen, solange die
letzte Aufnahme ruhig war und die wirkliche Bandbreite unter 65 % des Ziels bleibt. P1.037 darf direkt auf den gemessenen Wert, P2.089 darf sich verdoppeln, bis zu
6 Werte ändern sich zusammen. `tune.py next` zeigt dazu einen berechneten nächsten Schritt mit vorhergesagtem Nachlauf (Nachlauf = 1000 / P2.089 + 1,95 ms, an X und Y
gemessen). Für Y sind das mit den Werten vom 28.12. vier Runden statt etwa zehn. Die Abschaltung, die Grenzen des Handbuchs und deine Freigabe je Runde bleiben.

## Sprache

Die Skripte schreiben alles auf Englisch, weil dieselben Texte in toolcrib landen. Claude erklärt sie dir an der Maschine auf Deutsch. Ältere Einträge einer Sitzung bleiben, wie sie sind.

## Woran drehen?

Zu jedem Vorschlag gehören der Befund, die Ursache im Regelkreis, warum genau dieser Parameter, und was du danach sehen oder hören solltest. Fehlt etwas davon, nimmt das Skript den Vorschlag nicht an.
Zum Mitdenken, von innen nach außen. Erst wenn der innere Regler stimmt, lohnt sich der nächste:

| Reihenfolge | Parameter | Aufgabe |
|---|---|---|
| 1. Trägheit | P1.037 | sagt dem Antrieb, wie schwer die Achse ist |
| 2. Drehzahlregler | P2.004, P2.006, Filter P2.025 und P2.049 | hält die Drehzahl, macht die Achse steif |
| 3. Lageregler | P2.000 | hält die Position |
| 4. Befehlsantwort | P2.089 | bestimmt den Nachlauf |
| 5. Reibung | P1.062 | glättet den Richtungswechsel |

| Was du siehst oder hörst | Wahrscheinliche Ursache | Zuerst drehen an |
|---|---|---|
| Hohes Pfeifen | Drehzahlregler zu hart oder eine Resonanz | P2.004 runter, Notch prüfen |
| Tiefes Brummen, langsames Schaukeln | Lageregler zu hart für den Drehzahlregler, oder P1.037 stimmt nicht | P1.037 prüfen, P2.000 runter |
| Überschwingen beim Anhalten | Befehlsantwort zu schnell oder zu viel Integral | P2.089 runter, dann P2.006 runter |
| Kreis wird oval, Diagonale liegt daneben | X und Y laufen verschieden weit nach | P2.089 der langsameren Achse hoch |
| Kreis ist rund, aber zu klein | beide laufen gleich, aber zu weit nach | P2.089 von X und Y gemeinsam hoch |
| Beule am Kreis bei 0, 90, 180 und 270 Grad | Reibung beim Richtungswechsel | erst P2.004 und P2.000 hoch, dann P1.062 |
| Y1 und Y2 verschieden, obwohl die Werte gleich sind | Mechanik: Lager, Spindel, Ausrichtung | an keinem Parameter |

Die Tabelle ist Faustwissen, kein Messwert von deiner Maschine. Ob eine Ursache stimmt, zeigt erst die nächste Aufnahme.

## Einmal einrichten

```
cd ~/linuxcnc/configs/grootec
sudo apt install python3-numpy
sudo halcompile --install components/groot_error.comp
sudo halcompile --install components/tune_guard.comp     # die Abschaltung
claude                                                   # im Hauptordner starten, sonst gibt es keine Freigabe
```

Dann: „Starte das Tuning“. Vorher die Parameter aller Antriebe in ASDA-Soft in je eine Datei sichern.

## Allererster Start

1. `tuning/run-xy.sh`, F1, F2, Home All. Prüfen: Z fährt zuerst hoch, Y1 und Y2 gemeinsam, die Positionsanzeige stimmt.
2. Abschaltung prüfen: Achsen stehen, `halcmd setp tune-guard.torque-max -1`. Die Maschine muss sofort ausgehen. LinuxCNC danach neu starten.
3. `nc/guide_x.ngc` einmal von Hand mit 10 bis 20 % Vorschub-Override fahren, dann erst die erste Freigabe geben. Bei den anderen Programmen ebenso.

## Vor dem ersten Y-Lauf: Portal rechtwinklig stellen

Nach X fragt der Ablauf danach und plant vorher keinen Y-Lauf. `HOME_OFFSET` von Y1 und Y2 in `grootec.ini` (`JOINT_1`, `JOINT_2`) setzen, `python3 tuning/gen.py`
ausführen, dieselben Werte in `grootec-axes.ini` eintragen, neu referenzieren und einmal gegen den Referenzwinkel prüfen. Dann „ist rechtwinklig“ sagen.

## Eine Runde

1. Claude zeigt alte und neue Werte, den Grund, das Testprogramm und den erlaubten Bereich.
2. LinuxCNC schließen. Nur dann werden Werte geschrieben.
3. Du gibst den Befehl frei. Das gilt für genau diese Werte und **einen** Lauf.
4. Die Werte werden geschrieben und zurückgelesen.
5. **Du** startest LinuxCNC (`tuning/run-xy.sh`), F1, F2, Home All. Z fährt zuerst hoch.
   Wartet Claude schon auf den Lauf, zeigt LinuxCNC das richtige Testprogramm gleich beim Start an. Sonst wird nichts geladen.
6. Auf „Recording ready“ warten (bis zu 15 Minuten Zeit). Dann startest **du** das Programm (Taste R), Vorschub 100 %.
   Ist die Aufnahme vollständig, fahren X und Y noch mit 100 mm/s auf X 10 Y 10, damit das nächste Referenzieren schneller geht.
   Die Abschaltung bleibt dabei scharf. Nach einem Abbruch gibt es diese Fahrt nicht.
   Startest du zu früh, stoppt das Skript das Programm sofort wieder, und du wartest auf die Meldung.
7. Claude wertet aus und zeigt den nächsten Vorschlag. Hat es gepfiffen oder gebrummt, sag es, bevor du freigibst.

Vor jedem Lauf: Tisch leer, kein Werkzeug in der Spindel, Z oben. Die INI kennt keine Spannmittel.

## Fahrbereiche (Maschinenkoordinaten, mm)

Getunt wird im **kleinen Bereich**, höchstens ±100 mm um die Achsmitte (X 336, Y 627). Den **großen Bereich** bietet der Ablauf erst am Ende an, mit denselben
Werten, nach sauberen Läufen in der Mitte und mit eigener Freigabe.

| Programm | fährt | Abschaltung bei | höchstens |
|---|---|---|---|
| x | X 236 bis 436, Y 50 | X 226 / 446 | 9 m/min |
| y | Y 527 bis 727, X 336 | Y 517 / 737 | 9 m/min |
| xy | X 286 bis 386, Y 577 bis 677 | 10 mm weiter | 8 m/min |
| x_large (groß) | X 100 bis 570, Y 50 | 10 mm weiter | 9 m/min |
| y_large (groß) | Y 200 bis 1050, X 336 | 10 mm weiter | 9 m/min |
| validate (groß) | X 100 bis 570, Y 200 bis 1050 | 10 mm weiter | 6 m/min |

Vorher fährt die Maschine mit 50 mm/s von der Referenzposition in die Mitte, bei den X-Programmen bleibt Y dabei auf 50. Dort pendelt sie mit 2, 10, 30 und 50 mm, bevor die Messung anfängt.
Bei 9 m/min bleiben auf 200 mm rund 1 s mit gleichmäßigem Tempo.
Außengrenze für alle Programme: 40 mm Abstand zu den Grenzen der INI (X 0 bis 672, Y 0 bis 1254).

## Die Abschaltung

`tune_guard` läuft im Echtzeittakt und schaltet die Maschine aus bei

- Schwingen: 10 Momentwechsel über ±15 % in Folge,
- Moment über 200 % für 20 ms,
- Schleppfehler über 0,5 mm + 40 ms × Geschwindigkeit,
- Verlassen des erlaubten Bereichs oder Z nicht oben,
- Ausfall des Startskripts.

Die ersten drei gelten immer, auch beim Referenzieren. Danach F1 und F2. Die Werte sind Schätzungen: Deine X-Aufnahme vom 22.12. kam auf
2 Momentwechsel und 48 % Moment. Es gibt keine geführte Bremsung, der Antrieb wird abgeschaltet. Der Not-Aus bleibt nötig.

## Ablauf

| Stufe | Inhalt |
|---|---|
| SETUP | Werte auslesen und angleichen |
| BASELINE, MANUAL, INERTIA, SPEED | für X allein, dann dasselbe für Y1 + Y2: Ausgangszustand, P2.032 = 0, Trägheit, Drehzahlregler |
| BASELINE, POSITION, MATCH, RESPONSE | XY gemeinsam: Lageregler, gleicher Nachlauf, Bahnfehler. Dabei kann sich P2.000 und P2.089 von X noch einmal ändern |
| FRICTION | Beulen beim Richtungswechsel (P1.062) |
| FF | nur auf deine Entscheidung: 2DOF aus und klassische Vorsteuerung P2.002 |
| VALIDATE | Kreise und Diagonalen an drei Stellen, zweimal |

## System Analysis von X (Screenshot)

Claude fragt danach

- am Anfang, im Ausgangszustand,
- wenn der Drehzahlregler von X fertig ist,
- später nur, wenn sich P1.037, P2.004, P2.006, ein Filter oder ein Notch seit dem letzten Bild geändert hat.

Nicht nach jeder Stufe: Aus der ersten Messung lässt sich ausrechnen, wie viel Amplitudenreserve bei höherem P2.004 bleibt (mindestens 10 dB, am Ende
auch 45° Phasenreserve). Und jede Analyse kostet dich LinuxCNC schließen und neu referenzieren. Für P2.089 ist sie nutzlos.
Einstellung: `[1]: Speed Open-loop`, Haken bei „Enable Low Frequency Analysis“, Rated Current 50 %.

Am besten speicherst du die Messung als `.dit` und legst sie auf den Maschinenrechner. `./analyze_dit.py DATEI.dit --png kurve.png` rechnet daraus die Kurve und die Reserven. Fehlen Daten in der Messung (ASDA-Soft meldet „Data Loss“), lehnt das Skript die Datei ab. Miss dann neu. Fehlt nur der Anfang des hohen Sweeps, warnt es: Dann stimmt die Kurve zwischen 100 und etwa 300 Hz nicht und damit meist auch der Gain Margin.
Den Gain Margin von dort nehmen, nicht aus der Anzeige: ASDA-Soft nannte bei X 17,56 dB bei 33,98 Hz, wo die Phase gar nicht bei -180° liegt. Die `.txt` ist unvollständig.

**Nicht für Y1/Y2.** Das Handbuch sagt nichts zu zwei gekoppelten Motoren, und ASDA-Soft regt nur einen an. Dort bleibt die Schwingungsfrequenz
aus der Aufnahme, die bei 1 ms Takt nur bis 500 Hz reicht.

Ein Screenshot der „Inertia Estimation“ von X ist als einmalige Gegenprobe möglich (`--inertia 38.3`). Es gilt trotzdem die Aufnahme.

## Zweites Verfahren: Feedforward statt 2DOF

`guide/tune.py new xy-ff --mode feedforward` beginnt eine eigene Sitzung. Sie schaltet 2DOF aus (P2.094 Bit 12 = 0), setzt P2.000, P2.002 und P2.003 auf
allen Achsen gleich und beginnt bei P2.002 = 0. Danach läuft alles wie sonst: X, Y1 + Y2, XY. Drehknöpfe sind hier P2.002 (wie viel Vorsteuerung), P2.003
(wie stark sie geglättet wird) und P2.026; P2.089 wirkt ohne 2DOF nicht.

Mit viel Vorsteuerung wird der Nachlauf fast null. Das sieht gut aus, ist aber nicht das Ziel: Dieselbe Vorsteuerung lässt die Achse beim Anhalten eher
überschwingen und kann Kreise zu groß machen. Es zählen Bahnfehler und Überschwingen.

### Zwei Sätze speichern, umschalten, vergleichen

Ein Satz sind alle Werte von X, Y1 und Y2 zusammen, belegt durch eine saubere Aufnahme von XY mit genau diesen Werten.

1. Am Ende der 2DOF-Sitzung: `./sets.py save 2dof`. Am Ende der Feedforward-Sitzung: `./sets.py save feedforward`. Beide Dateien (`sets/`) committen.
2. `./sets.py compare 2dof feedforward` stellt die Messwerte nebeneinander. Dafür muss die Maschine nicht laufen.
3. LinuxCNC schließen. `./write_params.py set feedforward` zeigt, was sich ändern würde. Mit `--write` schreibt es alles nach deiner Freigabe und liest es zurück.
   Klappt ein Wert nicht, kommen alle alten zurück.
4. `guide/tune.py use <Sitzung>` nennt der Schreiber am Ende, damit die Führung mit dem richtigen Protokoll vergleicht.

Umgeschaltet wird nur vorübergehend: Nach dem Aus- und Einschalten der Antriebe gilt wieder der Satz, den du zuletzt mit `save` dauerhaft gesichert hast.

Z hat noch kein geführtes Tuning. Ist Z im manuellen Modus und hat 2DOF wie der Satz, kommt es mit hinein, sonst bleibt es beim Umschalten, wie es ist. Für
Taschen und Konturen in XY reicht das. Für 3D-Flächen nicht, dort muss Z zum Verfahren passen.

## Dateien einer Sitzung (`sessions/<name>/`)

`events.jsonl` Protokoll, `plans/` freigegebene Pläne und zurückgelesene Werte, `metrics/` Auswertungen, `analysis/` Screenshots,
`rounds/` ein Dokument je Aufnahme für toolcrib. `guide/tune.py report` schreibt eine HTML-Seite, `guide/tune.py replay` rechnet alles nach.

Übertragung zu toolcrib: `~/.config/groot/toolcrib.json` mit `{"url": "...", "token": "..."}`. Ohne Datei wird nichts übertragen, ein
Fehler dabei hält nichts auf.

## Z für sich

Z ist eine eigene Sitzung, am besten nach XY. Sag Claude „Z tunen“ und nenne das Typenschild des Z-Motors.

```
guide/tune.py new z-1 --axis z --lag 13.06 --motor 1.27:0.30e-4
```

- `--lag` ist der Schleppverzug von X in ms. Z wird darauf gebracht, damit schräge Flächen beim 3D-Fräsen passen.
- `--motor` sind Nennmoment und Rotorträgheit aus dem Datenblatt: ECMA-C10604SS, 1,27 Nm, mit Bremse 0,30e-4 kg m² (ASDA-A2-Handbuch, Kapitel 11.2). Ohne sie wird das Trägheitsverhältnis nicht gemessen und P1.037 bleibt, wie es ist.
- Der Ablauf ist derselbe wie bei X: Plan, Freigabe, Start durch dich. Du startest aber **`./run-z.sh`** statt `./run-xy.sh`.
- **Vor dem ersten Lauf** fragt der Ablauf nach dem Festlager von Z, denn an X und Y2 war es locker. Stütze zuerst die Spindel ab: Ihr Gewicht hängt an diesem Lager,
  und die Bremse am Motor hilft dagegen nicht.
- Vor jedem Lauf: kein Werkzeug in der Spindel und nichts darunter. Klein fährt Z von -20 bis -90 mm, groß von -20 bis -180 mm.
- Auf und Ab werden getrennt ausgewertet. Der Unterschied im Moment ist das Gewicht der Spindel, kein Fehler.
- Schaltet die Abschaltung aus, greift die Bremse. LinuxCNC nennt in seiner Meldung dann „X“, gemeint ist Z. `tune.py` zeigt es richtig.
- Keine System Analysis an Z: ASDA-Soft bewegt dabei den Motor, an dem die Spindel hängt.
- Am Ende: `./write_params.py save z --write`.

Bisher nur mit simulierten Antrieben und LinuxCNC in Simulation getestet, noch nie an der Maschine.

## A für sich

```
guide/tune.py new a-1 --axis a --motor 2.39:1.13e-4
```

- Motor ECMA-C10807ES: 2,39 Nm, ohne Bremse, 1,13e-4 kg m² (ASDA-A2-Handbuch, Kapitel 11.2).
- **Claude macht hier alles selbst** (deine Entscheidung vom 28.12.2026, nur für A): Werte schreiben, LinuxCNC starten, einschalten, Referenzfahrt, Programm, Auswertung, LinuxCNC schließen.
  Eine Runde dauert etwa 2 Minuten. Der Befehl dafür ist `guide/tune.py auto PLAN.json`, `plan` zeigt ihn an.
  - Das gilt nur, solange X, Y und Z in `tune-a.ini` gesperrt sind: Sie referenzieren im Stand und hängen an Grenzen von ±0,001 mm. Geprüft wird die Datei, dann das laufende LinuxCNC vor dem
    Einschalten, dann laufend, ob die Achsen wirklich stehen (0,5 mm). Die Motoren von X, Y und Z sind dabei an und halten, die Bremse von Z ist offen.
  - **Du wirst nur dreimal gefragt:** einmal am Anfang (Werte wie in ASDA-Soft, Futter frei), nach einem unerwarteten Ende und vor dem dauerhaften Sichern. Nach der ersten Antwort kann A jederzeit
    von selbst losdrehen: Hände weg vom Futter, kein Werkstück, bis das Tuning fertig ist.
  - Anhalten: E-Stop, F2 oder LinuxCNC schließen. Danach startet nichts mehr von selbst, bis du `auto --resume` freigibst. Schaltet die Überwachung wegen Schwingen, Moment oder
    Schleppfehler ab, nimmt Claude die Änderung zurück und macht weiter.
  - Claude Code muss in einem Terminal auf dem Desktop des Maschinenrechners laufen, in der Wurzel des Repos. LinuxCNC muss zu sein.
  - Niemand hört zu: Pfeifen über 500 Hz sieht die Aufnahme nicht. Hör dir vor dem Sichern einen Lauf an.
  - Von Hand geht es weiter wie bei Z, mit `./run-a.sh`.
- A hat einen ASDA-A2. Er kennt kein 2DOF, deshalb arbeitet die Sitzung immer mit Vorsteuerung (P2.002).
- **Beim ersten Mal:** Lesen und Schreiben über EtherCAT ist an diesem Antrieb noch nie erprobt. Vergleiche die gelesenen Werte (P1.037, P2.000, P2.002, P2.004, P2.006,
  P2.025) mit ASDA-Soft. Die Sitzung fragt danach, bevor sich etwas bewegt.
- Vor jedem Lauf: kein Werkstück, Backen geschlossen, alles frei drehbar, Werkzeug weit weg. Das übliche Futter bleibt montiert.
- Klein dreht A zwischen 0 und 90°, groß zweimal ganz herum (0 bis 720°), höchstens 200°/s.
- Überschwingen steht in 0,001°. Bei 57 mm Radius ist das 1 µm.
- Der Geber sitzt am Motor vor dem Getriebe 1:40. Das Getriebespiel sieht er nicht. Miss es mit der Messuhr am Futter.
- Am Ende: `./write_params.py save a --write`.

## Grenzen

- Geschriebene Werte sind vorläufig, bis sie gesichert werden: `./write_params.py save x --write`, danach `save y1 y2`. Nach dem Aus- und Einschalten
  des Schaltschranks gelten sonst wieder die alten.
- Die Motorgeber sehen weder Riemendehnung noch Umkehrspiel oder Spindelfehler. Am Ende steht deshalb ein gefrästes und gemessenes Teil.
- Getestet mit simulierten Antrieben und LinuxCNC 2.9.4 in Simulation. An der echten Maschine bestätigt sind bisher nur Freigabe und Schreiben von
  Werten mit `write_params.py`. **Neu und dort noch nie gelaufen:** Abschaltung, `tune-xy.ini`, Testprogramme, `tune.py step`, das Lesen der Antriebe bei
  laufendem LinuxCNC (klappt das nicht, warnt `record.sh` nur).
- Eine Aufnahme hat 21 bis 57 MB. Sie liegen in `tuning/` und nicht in git.

## Notiz für V2 (nicht gebaut)

Glasmaßstäbe an X, Y1 und Y2: verbaut, nicht angeschlossen. Sie würden Riemendehnung, Spiel und Spindelfehler zeigen.

## Tests

**Nie am Maschinenrechner.** Sie simulieren ganze Aufnahmen: minutenlang Volllast auf mehreren Kernen und bis 600 MB. Dort überspringen sie sich selbst
(`nomill.py` erkennt EtherCAT oder den Echtzeitkern). Nach einer Änderung am G-Code genügt `guide/tune.py plan`: Es prüft Positionen, Vorschübe und das Ende des
Programms gegen `REACH` in `runner.py`, in Millisekunden.

Auf einem anderen Rechner, in `tuning/`: `python3 -m unittest discover -s guide/tests` (etwa 3 Minuten) und `python3 test_write_params.py`. Der ganze Ablauf gegen die
Simulation: `GUIDE_E2E=1` (etwa 12 Minuten), nur Feedforward: `GUIDE_E2E=feedforward`.
