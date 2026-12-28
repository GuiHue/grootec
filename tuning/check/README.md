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

## Streckentest: gibt es schlechte Stellen auf dem Weg?

```
check/travel.py run --note "Spindel X gereinigt"      # LinuxCNC läuft mit ./run-xy.sh, X etwa 5 und Y etwa 8 Minuten
check/travel.py run x                                 # nur X (oder: y)
```

**Fährt fast den ganzen Weg: X 40 bis 630, Y 40 bis 1210**, höchstens 4,5 m/min. Erst nach einem sauberen Spieltest. Beim ersten Mal
`nc/check_travel_x.ngc` und `nc/check_travel_y.ngc` ohne Aufnahme mit 10 bis 20 % Vorschub zusehen.

- **Reibungskarte:** Die Achse fährt zweimal langsam hin und zurück (1,2 m/min). Die halbe Differenz der Momente ist die Reibung an jedem Ort.
  Gemittelt wird über 10 mm, eine Umdrehung der Spindel. Eine enge Stelle zählt nur, wenn beide Durchgänge sie zeigen.
- **Y1 gegen Y2 über dem Weg:** Ändert sich das Moment gegeneinander, laufen Schienen oder Spindeln nicht parallel. Ein gleichbleibender Anteil
  kommt vom Ausrichten und ist hier kein Befund.
- **Leerweg an 6 (X) oder 7 (Y) Stellen**, je fünf kleine langsame Umkehrbewegungen wie beim Spieltest. Überall gleich spricht für Festlager,
  Kupplung oder Riemenscheibe, nur an einigen Stellen für Verschleiß an der Spindel. Die Abstände von 107 und 187 mm sorgen dafür, dass
  die Spindel (10 mm Steigung) an jeder Stelle in einem anderen Winkel steht.
- **Grenzen:** Gemessen wird nur am Motor. Geradheit, Winkligkeit und Positionsfehler am Werkzeug brauchen Messuhr oder Lineal. Eine Stelle
  schmaler als 10 mm erscheint flacher als sie ist. Die äußeren 5 mm fehlen. Leerweg unter 0,1 mm zählt hier nicht, den findet eher der Spieltest. Alle Grenzwerte stammen aus der Simulation.
- Am meisten sagt der Vergleich: Nach dem Tuning einen Test in gutem Zustand in toolcrib als Referenz setzen (*Axes*, X oder Y, *Travel test*).

`check/travel.py show` rechnet den letzten Test neu aus, `check/travel.py send` holt das Senden nach.

## Raster: Fehlerkarten über den ganzen Tisch

```
check/grid.py run --note "nach dem XY-Tuning"         # LinuxCNC läuft mit ./run-xy.sh, X etwa 10 und Y etwa 13 Minuten
check/grid.py run y                                   # nur Y (oder: x)
```

**Fährt fast den ganzen Tisch mit bis zu 9 m/min: X 40 bis 630, Y 40 bis 1210.** Erst nach einem sauberen großen Lauf mit denselben Antriebswerten.
Beim ersten Mal `nc/check_grid_x.ngc` und `nc/check_grid_y.ngc` ohne Aufnahme mit 10 bis 20 % Vorschub zusehen.

- X fährt auf 7 Linien (Y 40, 235, ... 1210), Y auf 5 Linien (X 40, 187,5, ... 630), je einmal hin und zurück mit 2250, 4500, 6750 und 9000 mm/min.
  Das sind die Vorschübe des großen Laufs.
- Der große Lauf misst jede Achse nur auf einer Linie. Das Raster zeigt, ob sich Y anders verhält, wenn die Spindel links oder rechts steht.
- Auf der Maschine wird nur geprüft, ob die Aufnahme vollständig ist, dazu Nachlauf und größtes Moment je Linie. Die Karten rechnet toolcrib (*Axes*, *Error maps*).
- Jeder Vorschub fährt jede Linie nur einmal hin und zurück. Wie stark die Messung streut, zeigt deshalb erst ein zweites Raster.
- Gemessen wird nur am Motor: keine Geradheit, keine Winkligkeit, kein Steigungsfehler der Spindeln.

`check/grid.py send` holt das Senden nach.

## Ohne Netz

Jeder Check liegt in `check/runs/`. Ist toolcrib nicht erreichbar, bleibt er dort, und `check/check.py send` liefert ihn nach.

## Stand

Mit simulierten Aufnahmen und einem echten toolcrib getestet, noch nicht in LinuxCNC und nicht an der Maschine.
Streckentest und Raster nur mit simulierten Aufnahmen.
Tests: `python3 -m unittest discover -s check/tests` (etwa 4 Minuten).
