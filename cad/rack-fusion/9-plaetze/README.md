# Rack mit 9 Plaetzen und liegender Gabellichtschranke

Abgeleitet aus dem 8er-Rack (`../quellen`): Teilung 73 mm, der Sensor sitzt auf der Position eines 10. Platzes.

- `src9.py ../quellen quellen` erzeugt die Quellen, `make9.py quellen rack.json` die Bauschritte, `soll.py rack.json` die Sollwerte.
- `coll.py` prueft Ueberschneidungen und den Haubenschwenk, `gap.py` die Abstaende von Spindel und Werkzeugen (OCP).
- `screws.py` setzt die 58 Linsenschrauben als Koerper ein und prueft Koepfe und Schaefte, geschlossen und ueber den Schwenk.
- `switch.py` misst den Abstand der Schaltschrauben zu den Omron-Sensoren der Haube ueber den Schwenk.
- `chk.py` prueft den Verschlussblock (deckt bei geschlossener Haube beide Laserfenster ab) und die verlaengerte Unterlage ueber den Schwenk.
- In Fusion: `../bau.py` laden und `bauen(<dieser Ordner>, g)` wiederholen, bis `ALLE` erscheint.

## Board points, exports, exploded view (Dec 29, late)

- Board box follows the 94 x 82 board: posts at (3.6, 51.2), (90.4, 31.7), (46.6, 77.4) from its front left corner. The D-Sub opening is 11.6 high with 5.4 slots for the screw locks, because the height of the plug's middle is not confirmed.
- `export9.py rack.json <sources> <outdir>` writes STL, STEP and DXF, `explo.py <outdir>` the exploded pictures and `explosion.json` (offset per part in mm). It needs `xvfb-run`.
