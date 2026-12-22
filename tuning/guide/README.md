# Geführtes Tuning von X, Y1/Y2 und der XY-Ebene

Du startest die Maschine und trägst die Werte ein. `tune.py` wertet aus und nennt immer genau einen nächsten Schritt.
Dieselben Aufnahmen und dieselben Eintragungen ergeben immer dieselben Schritte. Regeln: [SPEC.md](SPEC.md), Grenzwerte: `limits.json`.

Ziel, gemessen an den Motorgebern: 0,03 mm bis 1,5 m/min (Aluminium) und 0,10 mm bis 6 m/min (Holz, Kunststoff).
Ändern: `./tune.py goal --um 20 --feed 1500`.

## Start

```
cd ~/linuxcnc/configs/grootec
sudo apt install python3-numpy
claude            # dann: "Starte das XY-Tuning"
```

Ohne Claude geht es genauso: `cd tuning/guide`, `./tune.py new xy-1`, danach immer `./tune.py next`.

## Vor der ersten Fahrt

1. Die Parameter aller drei Antriebe in ASDA-Soft in je eine Datei sichern.
2. `tuning/run-xy.sh` starten. **Z hochfahren, bevor referenziert wird**, danach ist Z gesperrt.
3. Der ganze Verfahrweg von X und Y muss frei sein, eine Hand am Not-Aus.
4. Jedes Programm zuerst mit 10 bis 20 % Vorschub-Override ohne Aufzeichnung fahren. Aufgenommen wird mit 100 %.

## Eine Runde

1. `./tune.py next` nennt Parameter, alten und neuen Wert.
2. Maschine aus. Werte eintragen, zurücklesen und mit `./tune.py params ...` melden. Bei Y erst einschalten, wenn beide Antriebe fertig sind.
3. `../record.sh xy` starten, dann das genannte Programm in LinuxCNC.
4. `./tune.py add <Datei> --noise yes|no`.

Pfeift oder rüttelt die Maschine stark: Not-Aus, dann `./tune.py abort --reason "..."`. Die letzte Änderung wird zurückgenommen.

## Ablauf

| Stufe | Inhalt |
|---|---|
| SETUP, BASELINE | Werte auslesen und angleichen, jedes Programm zweimal unverändert fahren |
| MANUAL | P2.032 = 0. Die 2DOF-Regelung bleibt an, dadurch sind alle Werte von Hand einstellbar |
| INERTIA, SPEED | je Achse: P1.037, dann Drehzahlregler mit Filtern |
| POSITION, MATCH, RESPONSE | gemeinsam: Lageregler, gleicher Nachlauf, Bahnfehler |
| FRICTION | Beulen beim Richtungswechsel (P1.062) |
| FF | nur auf deine Entscheidung: 2DOF aus und klassische Vorsteuerung P2.002 |
| VALIDATE | Kreise und Diagonalen an drei Stellen, zweimal |

Der Simulator brauchte dafür 25 Aufnahmen und 11 Runden mit Eintragungen. An der Maschine können es mehr oder weniger werden.

`./tune.py report` schreibt eine HTML-Seite mit Verlauf und Kreisdiagrammen, ohne Server. `./tune.py replay` rechnet die ganze Sitzung nach.

## Grenzen

- Die Motorgeber sehen weder Riemendehnung noch Umkehrspiel oder Spindelfehler. Am Ende steht deshalb ein gefrästes und gemessenes Teil.
- Getestet mit einer simulierten Maschine und LinuxCNC 2.9.4 in Simulation, noch nicht an der echten Maschine.
- Eine Aufnahme hat 21 bis 57 MB. Sie liegen in `tuning/` und nicht in git.

## Notizen für V2 (nicht gebaut)

- Glasmaßstäbe an X, Y1 und Y2: verbaut, nicht angeschlossen. Sie würden Riemendehnung, Spiel und Spindelfehler zeigen.
- Parameter per Skript aus den Antrieben lesen. Bis dahin werden sie von Hand eingetragen.

## Tests

`python3 -m unittest discover -s tests` (etwa 3 Minuten), der ganze Ablauf gegen die Simulation mit `GUIDE_E2E=1` (etwa 12 Minuten).
