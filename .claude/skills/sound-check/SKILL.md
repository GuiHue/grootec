---
name: sound-check
description: Record and evaluate the sound of an axis of the groot mill with the USB microphone, make NC programs for it, and measure the reserve of the control loop without ASDA-Soft. Use for "Audio aufnehmen", "Geräusch", "Kreischen", "Pfeifen", "FFT", "Mikrofon", "Testaufnahme", "Schleifenmessung", "Störfrequenz", a rec-*.sound.json or a rec-loop_*.csv.
---
# Sound and loop measurement, groot mill

Speak the user's language, short sentences: they stand at the machine. Details: `tuning/sound/README.md`, `tuning/loop/README.md`. Work in `tuning/`.

## What you must not do

- Start motion: LinuxCNC, machine on, Home All and every program start are the user's, always. Your scripts only wait and record.
- Change drive values from here. That goes through the skill `servo-tuning` only.
- Edit `nc/sound_*.ngc` or `nc/loop_*.ngc` by hand. Raise the test signal (`loop-probe.amp`) or set any HAL pin.
- Run `test_*.py` on the mill's computer. Commit or upload recordings anywhere but toolcrib: the repository is public and they may hold speech.

## Which one?

| Question | Use |
|---|---|
| Where does a whistle, shriek or hum come from? Is it new? | sound |
| May a gain go higher? How close is the loop to oscillating? | loop measurement |
| Below 100 Hz, shaking | neither: `servo-analysis` |

## Sound

1. Once: `sound/sound.sh mic --place "Z motor, 10 cm"`, then `sound/sound.sh test` (loudest between -20 and -6 dB while the axis moves fast). Later neither move the microphone nor
   change the volume. If the place changes, run `mic` again with the new `--place`: old recordings are then rightly not compared.
2. Program: `sound_x`, `sound_y`, `sound_z`, `sound_a` are there. Only for a special question make one:
   `sound/make_nc.py z --name fast --from -20 --to -150 --feeds 4500,5000,5500,6000`. Show the user what moves, and from where to where. Refused limits stay refused.
3. The user starts LinuxCNC (`run-xy.sh`, `run-z.sh`, `run-a.sh`) and homes. First run of a new program: without recording, low override, hand on the E-stop.
4. `sound/sound.sh run sound_z --note "after greasing"` in the background, then ask the user to start `nc/sound_z.ngc` at 100 % override. Compressor and extraction off, nobody speaks.
5. Read the result to the user and give the toolcrib link. Not sent: `sound/sound.sh send`. A certain earlier one: `sound/analyze_sound.py rec-....csv --compare rec-....sound.json`.

What a tone means (a rule of thumb, say so):

| Kind | Cause | Tuning? |
|---|---|---|
| fixed frequency, both directions | resonance or control loop | only if new or louder since a change of values: take it back, then notch or filter |
| fixed, one direction | friction: nut, bearing, seal, grease | no |
| grows with the feed | something that turns. Hz / (mm/s) = periods per mm. Turns: X motor 7.86 mm, X and Y screw 10 mm, Z 5 mm | no |
| at standstill | drive, fan, compressor. New since a change of values: the loop may whistle at standstill | see left |

To prove a cause change ONE thing (grease, one drive value) and record the same program again. Never call a tone solved without that comparison.

## Loop measurement

Never run on the mill before (as of December 29, 2026): the first one follows "Erstes Mal" in `tuning/loop/README.md` step by step, on X only.

1. The user starts `./run-loop.sh xy` (z, a), homes. `./record.sh loop_x round1` in the background, the user starts `nc/loop_x.ngc` at 100 %.
2. `loop/analyze_loop.py rec-loop_x-....csv --png rec-loop_x-....png [--compare rec-....loop.json]`
3. Judge by the peak: up to 1.7 reserve, above 2 too little, no higher gains. The gain margin is rough. Above 450 Hz it sees nothing.
4. X in a tuning session: it prints the `guide/tune.py analysis x ...` command. Tell the user that the values are from the loop measurement and not from ASDA-Soft, and only enter them once the
   first comparison with an ASDA-Soft file fitted. Y, Z, A: the engine has no step for it. Use the peak as a reason in `propose`, and don't propose higher gains with a peak above 2.
