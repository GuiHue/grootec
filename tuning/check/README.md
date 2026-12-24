# Quick-Check der Achsen

Hat sich an X oder am Portal etwas verändert? Der Check fährt immer dasselbe Programm und vergleicht mit einer Referenz.
Er ändert keine Antriebswerte und startet nichts: Cycle Start drückst du.

```
cd ~/linuxcnc/configs/grootec/tuning
./run-xy.sh                 # LinuxCNC mit der XY-Konfiguration, dann Home All
check/check.py run          # zweites Terminal, führt durch X und dann Y, zusammen etwa 8 Minuten
```

Vorher: Tisch ganz frei, kein Werkzeug in der Spindel, Z oben, Vorschub-Override 100 %, Hand am Not-Aus.
**Beim allerersten Mal** `nc/check_x.ngc` und `nc/check_y.ngc` je einmal mit 10 bis 20 % Vorschub ohne Aufnahme fahren und zusehen.

## Großer Bereich

```
check/check.py run --large  # X 100 bis 570, Y 200 bis 1050, zusammen etwa 12 Minuten
```

Erst nach einem sauberen kleinen Check, und auch hier beim ersten Mal ohne Aufnahme mit 10 bis 20 % Vorschub zusehen.
Klein und groß werden nie miteinander verglichen: Jeder Bereich braucht in toolcrib seine eigene Referenz.

## Einmal einrichten

Die Abschaltung `tune_guard` muss installiert und geprüft sein, siehe [guide/README.md](../guide/README.md), „Einmal einrichten“ und
„Allererster Start“. Sie wacht auch beim Check über Schwingen, Moment und Schleppfehler, aber nicht über den Fahrbereich.

`~/.config/groot/toolcrib.json`, nicht in git, danach `chmod 600`:

```
{"url": "http://<toolcrib>:8080", "token": "<TOOLCRIB_MILL_TOKEN oder TOOLCRIB_ADDIN_TOKEN>"}
```

Dann einen Check in gutem Zustand fahren und in toolcrib auf der Seite *Axes* als Referenz setzen. Nach jedem Tuning neu setzen:
Mit anderen Antriebswerten ist ein Check „nicht vergleichbar“, kein Fehler.

## Was gemessen wird

Das Programm pendelt kurz in der Mitte, fährt die Achse dann etwa 2 Minuten warm (im selben Bereich wie die Messung, mit 6 m/min), und danach folgt genau die Messung von
`guide_x.ngc` / `guide_y.ngc` (groß: `guide_x_large.ngc` / `guide_y_large.ngc`). Fehlt das Warmfahren oder war der Override verstellt, wird die Aufnahme abgelehnt.
Ausgewertet wird mit `guide/metrics.py`: Reibung, bewegte Masse, Nachlauf, Überschwingen, Schwingen, Spitzenmoment, dazu Y1 gegen Y2.

- Die Toleranzen in toolcrib sind **geschätzt**. Fünf Checks an zwei, drei Tagen zeigen die echte Streuung, danach anpassen.
- Ohne Zusatz wird nur ±100 mm um die Mitte gefahren: X 236 bis 436, Y 527 bis 727. Verschleiß außerhalb davon sieht nur `run --large`.
- X misst wie beim Tuning bei Y50. Anders als dort fährt der Check danach nicht nach X10 Y10, das nächste Home All dauert also länger.
- Die Motorgeber sehen kein Umkehrspiel und keine Riemendehnung.
- Zwei Minuten Warmfahren sind ebenfalls eine Annahme. Ändert sich die Reibung noch deutlich zwischen zwei Checks direkt nacheinander, ist es zu kurz.

## Spieltest: ist etwas lose?

```
check/play.py run --note "Festlager Y2 angezogen"     # LinuxCNC läuft mit ./run-xy.sh, etwa 5 Minuten für X und Y
```

Vorbereitung wie oben. Beim ersten Mal `nc/check_play.ngc` ohne Aufnahme mit 10 bis 20 % Vorschub zusehen. X 236 bis 436, Y 527 bis 727,
höchstens 4,5 m/min, also auch vor dem Tuning von Y erlaubt. Jeder Test bleibt in `check/runs/play-*` und geht an toolcrib (*Axes*, X und Y,
*Play test*). Ohne Netz später `check/play.py send`. `check/play.py show` rechnet den letzten Test neu aus, ohne zu fahren.

- **Leerweg:** Nach dem langsamen Umkehren dreht ein loser Motor erst fast ohne Last, dann springt das Moment.
- **Y1 gegen Y2:** Ist nur eine Seite lose, zieht das Portal sie mit. Dann gibt es dort keinen Sprung, aber der Motor spürt viel weniger
  Reibung und Masse als der andere. Der Test nennt die lose Seite, wie viel Spiel sie hat, zeigt nur die Messuhr.
- **Weiche Reibung** von Abstreifern oder Dichtungen braucht auch etwas Weg, dort steigt das Moment aber langsam statt zu springen. Das ist
  nur ein Hinweis, kein Alarm.
- **Grenzen:** Ab etwa 0,1 mm mit Sprung meldet er „LOSE?“, sonst höchstens „ANSEHEN“. Unter 0,05 mm sieht er nichts. Bei Y verschwindet einseitiges Spiel von 0,05 mm oft ganz. Mitten in der Fahrt gemessen, nicht über den ganzen Weg.
- **Z** geht so nicht: Das Spindelgewicht drückt das Spiel immer zur selben Seite zu.
- Alle Grenzwerte stammen aus der Simulation. Ein Test mit fest angezogenen Lagern zeigt, was an der Maschine normal ist.

## Ohne Netz

Jeder Check liegt in `check/runs/`. Ist toolcrib nicht erreichbar, bleibt er dort, und `check/check.py send` liefert ihn nach.

## Stand

Mit simulierten Aufnahmen und einem echten toolcrib getestet, noch nicht in LinuxCNC und nicht an der Maschine.
Der Spieltest nur mit simulierten Aufnahmen.
Tests: `python3 -m unittest discover -s check/tests` (etwa 3 Minuten).
