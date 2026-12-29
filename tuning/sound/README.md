# Geräusch einer Achse aufnehmen

Beantwortet: Welche Töne macht die Achse, bei welchem Vorschub, in welche Richtung, und was ist seit der letzten Aufnahme neu? Kann nicht: sagen, wie viel Reserve der Regelkreis hat.
Dafür gibt es die Schleifenmessung, [../loop/README.md](../loop/README.md).

## Einmal einrichten

    sudo apt install alsa-utils          # falls arecord fehlt
    sound/sound.sh mic --place "Z-Motor, 10 cm"
    sound/sound.sh test                  # während die Achse schnell fährt: lauteste Stelle zwischen -20 und -6 dB

Das Skript findet das USB-Mikrofon, stellt feste Lautstärke ein (`--volume 60`) und schaltet die automatische Verstärkung aus. Danach Mikrofon und Lautstärke nicht mehr ändern, sonst sind
Aufnahmen nicht vergleichbar. Abstand 5 bis 10 cm von Motor oder Lager, fest montiert, nicht am drehenden Teil.

## Aufnehmen

1. LinuxCNC mit `./run-xy.sh`, `./run-z.sh` oder `./run-a.sh` starten, Home All.
2. `sound/sound.sh run sound_z --note "nach dem Schmieren"`
3. `nc/sound_z.ngc` in LinuxCNC starten, Override 100 %. Kompressor und Absaugung aus, nicht sprechen.

Das Ergebnis steht im Terminal und in toolcrib unter Axes, Sound. Hat das Senden nicht geklappt: `sound/sound.sh send`.

| Programm | Fährt | Dauer |
|---|---|---|
| `sound_x`, `sound_y`, `sound_z`, `sound_a` | eine Achse hin und her, mehrere Vorschübe. Wege stehen im Kopf der Datei | 2 bis 3 min |
| eigene | `sound/make_nc.py z --name fast --from -20 --to -150 --feeds 4500,5000,5500,6000` | höchstens 10 min |

`make_nc.py` lehnt Positionen außerhalb des Fahrwegs und Vorschübe über denen des Tunings ab. Vor jeder Aufnahme wird geprüft, dass die Datei unverändert ist.

## Beim Tuning

Ist das Mikrofon eingerichtet, nimmt `record.sh` bei jeder geführten Runde den Ton mit auf, und `guide/tune.py add` vergleicht ihn mit der Runde davor. Nur ein Ton, der neu oder mindestens
6 dB lauter ist und nicht mit dem Vorschub wandert, wird mit fertigem Befehl gemeldet (`guide/tune.py observe --noise yes ...`). Alte Töne zählen nicht, sonst würde das Kreischen der Z-Achse
jede Änderung blockieren. `sound/sound.sh off` schaltet das ab.

## Dateien

| Datei | |
|---|---|
| `rec-<programm>-....wav` | nur die Zeit des Programms und je 1 s davor und danach, der Rest wird sofort gelöscht |
| `rec-....sound.json` | Spektren, Töne, Spektrogramm, Vergleich |
| `rec-....mic.json` | Mikrofon, Lautstärke, Ort, Zeitversatz |

Aufnahmen stehen in `.gitignore`: Das Repo ist öffentlich, und es kann Sprache darauf sein.

## Geprüft und nicht geprüft

- Geprüft: Die Auswertung findet in der echten Handyaufnahme vom 28.12.2026 das Kreischen von Z (4,14 kHz, nur abwärts, 4,5 und 6 m/min). Der Ablauf läuft mit nachgebildetem LinuxCNC und Mikrofon.
- Nicht geprüft: das echte USB-Mikrofon, die G-Codes in LinuxCNC, ob USB-Audio die Echtzeit stört. Beim ersten Mal ohne Achsbewegung `sound.sh test 60` laufen lassen und dabei
  auf "Unexpected realtime delay" achten.
- Schätzwerte: 7 dB für einen Ton, 6 dB für lauter. Nach einigen Aufnahmen mit gleichen Werten lässt sich die echte Streuung einsetzen.
