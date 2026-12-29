# Rack mit 9 Plaetzen und liegender Gabellichtschranke

Abgeleitet aus dem 8er-Rack (`../quellen`): Teilung 73 mm, der Sensor sitzt auf der Position eines 10. Platzes.

- `src9.py ../quellen quellen` erzeugt die Quellen, `make9.py quellen rack.json` die Bauschritte, `soll.py rack.json` die Sollwerte.
- `coll.py` prueft Ueberschneidungen und den Haubenschwenk, `gap.py` die Abstaende von Spindel und Werkzeugen (OCP).
- `chk.py` prueft den Verschlussblock (deckt bei geschlossener Haube beide Laserfenster ab) und die verlaengerte Unterlage ueber den Schwenk.
- In Fusion: `../bau.py` laden und `bauen(<dieser Ordner>, g)` wiederholen, bis `ALLE` erscheint.
