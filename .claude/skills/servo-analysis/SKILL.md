---
name: servo-analysis
description: Evaluate a single servo recording (capture-*.csv) of the groot mill. Use for one axis incl. Z and A, following error, lag, overshoot, vibration, inertia ratio, or comparing two captures. For tuning X, Y or the XY plane step by step use servo-tuning.
---
# Servo analysis, groot mill

To tune X, Y1/Y2 or the XY plane use the skill `servo-tuning`: there `tuning/guide/tune.py` keeps the ledger and decides. While such a session is
open, don't propose parameter changes from here. This skill is for single recordings and for Z and A.

All numbers come from the two scripts in `tuning/`. Do not write your own evaluation, change
thresholds or compute a figure by hand: results only compare when the method stays the same. If a script
can't answer the question, say so. A change to a definition is a separate commit that raises `METHOD`.

| Recording | Record with | Evaluate with |
|---|---|---|
| one axis (X, Z, A) | `./capture.sh x 90000` | `./analyze_axis.py` |
| gantry Y1 + Y2 | `./capture-gantry.sh 200 <label>` | `./analyze_gantry.py` |

Run everything in `tuning/`. Needs `python3-numpy`; for the gantry plot also `python3-matplotlib`.

## Limits

- Never move the machine: no machine on, homing, jogging, MDI or program start. The user does that
  at the machine, with a hand on the E-stop.
- Never run `halcmd setp/sets/net/loadrt` yourself. The only thing that touches HAL is the capture script,
  and only when the user asks for a recording.
- Drive parameters only through `./write_params.py`, one proposed change per call, and only after the user's approval in the permission prompt.
- Do not analyse Y1 or Y2 alone to tune them. They are coupled and always get identical values.

## Steps

1. **Pick the file.** Newest `capture-*.csv` unless the user names one. Say which one you use.
2. **Get the drive values that were active during the recording:** P1.037, P2.000, P2.004, P2.006, P2.031,
   P2.089. `./read_params.py` reads X, Y1, Y2 and Z (LinuxCNC closed); ask whether anything changed since the recording. For A ask
   the user. Never take them from an old result or from the script's defaults.
3. **Evaluate.**
   ```
   ./analyze_axis.py capture-x-<time>.csv --param P1.037=.. --param P2.000=.. --param P2.031=.. --param P2.089=.. \
       --target-lag <ms> --compare results/<earlier>.json
   ./analyze_gantry.py capture-gantry-<label>-<time>.csv --jratio <P1.037> --kpp <P2.000> --kvp <P2.004> --kvi <P2.006> --p2089 <P2.089>
   ```
   Leave `--target-lag` out while no target is agreed. For Z and A the inertia ratio needs `--trated` and `--jm`
   from the motor's data sheet.
4. **`UNUSABLE RECORDING` ends the evaluation.** Give the reason and how to repeat it. Draw no conclusion.
5. **Propose one change** by the order below, then the same test program again.
6. **Keep the result.** For a run worth comparing later, copy the JSON to `results/<axis>-<label>-<date>.json`.
   Raw CSVs are not in git.

## Order of changes

Stop at the first line that applies. One parameter per round, then record again.

1. Vibration over the limit: raise nothing. Notch at that frequency, or undo the last step.
2. P1.037 off by more than the script's limit: set it to the measured value. In mode 3 the drive then recalculates
   its gains, so read them again.
3. Overshoot over the limit: undo the last step.
4. Speed bandwidth (P2.031) too low compared with the other axes: raise it, then read the gains again.
5. Lag differs between X and Y: adjust P2.089 on the slower axis until the ms match.
6. All of the above fine and less lag wanted: P2.089 on X, Y1 and Y2 together, at most 25 % per step, never
   above 2 x P2.000.

Mode 3 facts: P2.002 has no effect while P2.094 bit 12 is 1. P2.091 and P2.092 stay at 1000 (100 %).
P3.018 digit B must be 0, otherwise 0x60F4 hides part of the lag.

## Comparing

- Only the same test program with the same feeds, unchanged. `analyze_axis.py` refuses other moves; for the gantry
  check it yourself in the first output line of both runs.
- Compare lag in ms, not in mm: mm depends on the feed.
- Reference for X: `results/x-baseline-2026-12-22.json`, 15.28 ms at 2 m/min. Its drive values come from an
  ASDA-Soft screenshot taken before the run, not from a reading during it.

## Report

Always in this form, in the user's language:

1. One sentence: usable or not, and the most important finding.
2. Table: lag in ms, overshoot, settling, vibration, peak torque, inertia ratio, with the earlier run beside it.
3. The next step: parameter, old value, new value, reason. Or "stop here".
4. What stays open, with every `OPEN` line of the script.

Keep measured values apart from conclusions. All values are taken at the motor encoder: belt stretch,
backlash and accuracy at the tool are not visible in them. Results at one feed do not prove another feed.
