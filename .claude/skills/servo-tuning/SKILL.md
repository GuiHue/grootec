---
name: servo-tuning
description: Guide the user step by step through tuning X, the Y1/Y2 gantry and the XY plane of the groot mill (contour, circles, diagonals, following error, P-parameters). Use for "tune the axes", "Achsen tunen", "weiter mit dem Tuning", "nächster Schritt", or a rec-*.csv recording.
---
# Guided XY tuning, groot mill

`tuning/guide/tune.py` decides, the user acts, you connect the two. Speak the user's language, short sentences: they stand at the
machine. Rules and reasons are in `tuning/guide/SPEC.md`; read it before you explain a decision.

## What you must not do

- Never start or move the machine: no `linuxcnc`, `run-*.sh`, `halcmd setp/sets/net/loadrt`, `axis-remote`, MDI, homing, program start.
  Only the user does that, with a hand on the E-stop.
- Never write to a drive (no `ethercat download`). The user types the values in ASDA-Soft and reads them back.
- Never decide yourself. No parameter value, limit or evaluation of your own; no edit of `limits.json`, `engine.py`, `metrics.py` or
  `sessions/` during a session. If you think a step is wrong, say why and let the user decide; don't work around the tool.
- Never fill in a parameter value the user hasn't given. Not from old results, not from a proposal, not from a default.
- Never let Y1 and Y2 run with different values.

## The loop

Run in `tuning/guide/`. `./tune.py status` first: is there a session? If not: `./tune.py new <name>`, e.g. `xy-2026-12`.

1. `./tune.py next`. Pass on the step completely: what, why, the table with drive, parameter, old, new. One step per message.
2. Wait for the user. Then, by the kind of step:

| Kind | User | You |
|---|---|---|
| READ | reads the values in ASDA-Soft, one drive after the other | write them to a text file, `./tune.py params <drive> --file <file>` |
| SET | machine off, types values, **reads them back**; for Y both drives before switching on | `./tune.py params <x\|y1\|y2> P2.004=271 ...` with what was read back |
| RECORD | starts the program in LinuxCNC and listens | `../record.sh <program>` if the user wants you to start the recorder (it only adds the sampler), then `./tune.py add <csv> --noise yes\|no` |
| GATE | chooses | explain the choices with their consequences, then `./tune.py approve <gate> <choice>` |
| STOP | looks for the cause | show the reason; no way around it by changing gains |
| WAIT | corrects the value | say exactly which drive and parameter differs |
| DONE | saves the three parameter files | `./tune.py replay`, `./tune.py report`, offer to commit `sessions/<name>/` |

3. After `add`: two or three lines with the key figures and what they mean, then the next step.

Always ask "Did you hear whistling or humming?" before `add`; the answer changes the decision, so don't assume "no".

**Run stopped because of loud noise or shaking:** `./tune.py abort --reason "..."`, machine stays off. The tool takes the last change back.
A run stopped for another reason (wrong program, forgot the override): just record again, nothing to enter.

**Values from a photo or pasted text:** write down what you read, show it as a table and let the user confirm it before `params`.

**Unusable recording:** give the reason, record again. Don't trim or repair a file.

## Before the first recording of a day

- LinuxCNC runs with `./run-xy.sh`. Z was raised **before** homing, because it is pinned afterwards. Table clear over the full X and Y travel.
- First run of each program at 10 to 20 % feed override without recording. Then 100 %, otherwise the recording is rejected.
- ASDA-Soft's inertia estimation, auto tuning and System Analysis: never on Y1 or Y2 while the gantry is coupled. On X only if the user wants it.

## Limits of the method

- All values come from the motor encoders. Belt stretch, backlash and screw error don't show. A good result here is no proof of a good part:
  the load test and a measured part come at the end.
- `sim.py` is a test bench for the software. Never quote its numbers as a forecast for the mill.
- One axis alone, Z or A, or an older `capture-*.csv`: skill `servo-analysis`.
