# Schleifenmessung: Reserve des Regelkreises ohne ASDA-Soft

Die Achse fährt langsam und gleichmäßig. LinuxCNC gibt ein kleines bekanntes Drehmoment dazu (64 Sinus von 4 bis 450 Hz, zusammen höchstens 8 % Nennmoment, CoE-Objekt 0x60B2). Der Antrieb meldet
sein gesamtes Drehmoment. Das Verhältnis zeigt, was der Regelkreis aus einer Störung macht, mit allen Filtern und Notches.

| Wert | Bedeutung | Sicherheit (Simulation mit den echten .dit von X) |
|---|---|---|
| **peak** | größte Verstärkung einer Störung. Bis 1,7 gut, über 2 zu wenig Reserve | ±0,1 |
| pm, fc | Phasenreserve und Durchtrittsfrequenz wie in ASDA-Soft | ±4°, ±3 Hz |
| gm | Amplitudenreserve | grob, 3 bis 5 dB daneben. Aus peak folgt eine sichere Untergrenze |

Über 450 Hz sieht sie nichts: Die Motorresonanz von X bei 2,9 kHz bleibt unsichtbar.

## Noch nie an der Maschine gelaufen

Offen sind zwei Dinge: ob die Antriebe 0x60B2 im PDO annehmen, und ob es im Modus CSP wirkt. Das Handbuch des A3 zeigt es im Blockschaltbild des CSP (10.3.5), die Beschreibung des Objekts nennt aber
nur CST. Die Konfiguration ist deshalb ein eigener Satz Dateien, das geführte Tuning bleibt unberührt.

## Erstes Mal, nur X

1. Einmal: `sudo halcompile --install components/loop_probe.comp`
2. `./run-loop.sh xy`, Maschine noch aus. Kommen alle Antriebe nach OP? Wenn nicht: LinuxCNC beenden, `dmesg` ansehen, fertig. Dann geht dieser Weg nicht.
3. Home All. Tisch frei, Hand am Not-Aus.
4. `nc/loop_x.ngc` einmal ohne Aufnahme fahren und zuhören. Leises Rauschen ist richtig. Wird es laut oder lauter: Not-Aus.
5. `./record.sh loop_x erste`, dann das Programm bei genau 100 % Override starten.
6. `loop/analyze_loop.py rec-loop_x-....csv --png rec-loop_x.png`
7. Vergleichen mit der letzten brauchbaren System Analysis von X: Phasenreserve 55 bis 56° bei 51 Hz, daraus berechnet peak 1,6 (Werte P2.004 295, P2.006 47, P2.000 73). Weicht es stark ab, zählt die Messung nicht.
   "the answer to the signal is lost in noise" oder ein peak um 0 heißt: 0x60B2 wirkt nicht.

Erst danach Y, dann A, zuletzt Z.

## Danach

| Achse | Start | Programm | Bereich |
|---|---|---|---|
| X | `./run-loop.sh xy` | `loop_x` | 236 bis 436, 540 mm/min |
| Y1 + Y2 | `./run-loop.sh xy` | `loop_y` | 527 bis 727. Erst beide gleich, dann gegeneinander mit halber Größe |
| Z | `./run-loop.sh z` | `loop_z` | -20 bis -90, 180 mm/min |
| A | `./run-loop.sh a` | `loop_a` | 0 bis 90° |

`--compare rec-....loop.json` zeigt den Wert davor. Für X gibt das Skript den fertigen Befehl `guide/tune.py analysis x ...` aus.

Schutz: Das Signal läuft nur bei eingeschalteter Maschine und nur in diesen Programmen, ist auf 10 % begrenzt und endet spätestens nach 120 s. Die Überwachung (`guard.hal`) bleibt aktiv.
`loop-*.ini`, `loop-*.hal` und `ethercat-loop-*.xml` schreibt `gen.py`.
