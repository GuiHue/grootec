# Guided XY tuning: specification

Everything a decision depends on is defined here and in `limits.json`. Same recordings + same
parameter entries + same limits = same metrics and same next step. No clock, no randomness, no judgement
by the assistant enters a decision.

Manual = DELTA ASDA-A3-EP user manual (EtherCAT version of the A3), sections given in brackets.

## Machine facts

- Joints X=0, Y1=1, Y2=2 (gantry, always identical values), Z=3, A=4. CSP, 1 ms, position loop in the drive.
- mm per motor rev: X 440/56 = 7.857142857, Y1/Y2 10. Motor 1.27 Nm, 0.277e-4 kg m2 (no brake).
- Limits X 200 mm/s, 1000 mm/s2, travel 0..672; Y 180 mm/s, 750 mm/s2, travel 0..1254. Never above 150 mm/s in tests.
- The user approves every set of values together with one test run, switches the machine on, homes it and starts every program, with the E-stop in hand (decided by the user on
  Dec 22, 2026). `tune.py step PLAN.json --write` is the only way software writes to a drive (through `../write_params.py`). No software starts motion.
  Exception for A alone (decided by the user on Dec 28, 2026), while X, Y and Z are locked in `tune-a.ini`: see "Automatic mode of A".
- A gantry side is never moved or identified alone.

## Goal (agreed Dec 22, 2026)

Router of aluminium plates and profiles for wood, plastic and some aluminium. Contour error at the motor encoders: 0.03 mm up to 1.5 m/min
(aluminium), 0.10 mm up to 6 m/min (wood, plastic). On a 45 deg line e = v/2 * |Tx - Ty|, so this needs |Tx - Ty| below about 2 ms. Circles are judged
on their own because an equal lag still makes them smaller. V2 note, not built: glass scales are mounted on X, Y1 and Y2 but not connected. They would show what the
encoders can't: belt stretch, backlash, screw error.

## Recording

One config `tune-xy.ini` (`run-xy.sh`) for all steps: Z homes to the top first, then Y1 + Y2, then X; Z and A are pinned.
`record.sh <x|y|xy|validate|x_large|y_large|z|z_large|a|a_large|play> [label]` writes `rec-<program>-<label>-<YYYYmmdd-HHMMSS>.csv`, space separated, 1 row per ms:

    sample prog ver seg x_pos_cmd x_pos_fb x_ferr_drive x_vel_rpm x_torque_pct y1_pos_cmd ... y1_torque_pct y2_pos_cmd ... y2_torque_pct

`prog`, `ver`, `seg` come from the running program: `M68 E1 Q<prog>`, `M68 E2 Q<ver>`, `M68 E0 Q<seg>`
(motion.analog-out-01/-02/-00). seg 0 = not measured. The order around every test move is: go to start, G4 P0.5, M68 E0 Q<seg>, move(s),
G4 P0.5, M68 E0 Q0. Positions are motor coordinates (constant offset to machine coordinates, differs per joint).
Lost samples (halsampler prints "overrun") make a recording unusable. record.sh stops by itself when the program ends
(seg back to 0 and prog set to 0 by the program's last lines) or at a time limit.

After `M68 E1 Q0` each program waits up to 20 s for `motion.digital-in-00` (M66) and then goes to X10 Y10 at 6000 mm/min, close to the
home switches. `step` sets the input only when `record.sh` has ended well, and lowers the area of X and Y to 5 mm just before. The
guard stays armed until the program has ended. Without `step`, after an abort or with an unusable recording there is no such move.

## Programs (`nc/guide_*.ngc`), version 2, G61, G53 G1 to positions, relative arcs from there

| prog | file | segments |
|---|---|---|
| 1 | guide_x.ngc | 10 slow scan 236..436 and back at 3000; 21..24 two strokes there and back 236..436 at 2250/4500/6750/9000, G4 P0.5 at each end; 30 ten short moves there and back 236..276 at 9000, G4 P0.3; 40 five slow reversals of 2 mm at 200 |
| 2 | guide_y.ngc | same for Y: 10 scan 527..727 at 3000; 21..24 strokes 527..727; 30: 527..567; 40 |
| 3 | guide_xy.ngc | centre X336 Y627: lines through the centre, there and back, 100 mm long: 110 (45 deg), 111 (-45), 120 (30), 121 (60) at 6000, 112 (45 deg) at 1500; circles, 3 full turns each: 201/202 R10 F1500, 203/204 R25 F1500, 205/206 R25 F6000, 207/208 R50 F6000, 209/210 R50 F8000 (odd = G3 CCW, even = G2 CW); 300 square 50 x 50 at 3000 with exact corners |
| 4 | guide_validate.ngc | segments 110, 111, 112, 203, 204, 205, 206, 207, 208 at three places: 1000+seg at (150,250), 2000+seg at (336,627), 3000+seg at (520,1000) |
| 5 | guide_x_large.ngc | as 1, scan and strokes 100..570, short moves 100..140 |
| 6 | guide_y_large.ngc | as 2, scan and strokes 200..1050, short moves 200..240 |

For programs 1, 2, 5 and 6 the other axis stands still, moved there by the program itself before seg 10: X in the middle, Y at 50 (short travel).
Every program first goes to the middle (X336 Y627, the X programs X336 Y50) and swings around it, +-2 to +-50 mm, slow to fast, with seg 0: new gains show there first.
Every program ends with M68 E0 Q0, M68 E1 Q0, M2. Feed override must be 100 %; metrics reject a recording whose speed is off by > 2 %.

## Metrics (`metrics.py`): `evaluate(path) -> dict`, raises `Unusable`

```
{"method":1,"program":"x|y|xy|validate|x_large|y_large","range":"small|large","version":2,"file":basename,"sha256":hex,"duration_s":f,"notes":[str],
 "axes":{"x"|"y1"|"y2":{"lag_ms","lcnc_lag_ms","lag_by_speed":[{"speed","lag_ms"}],"overshoot_um","settle_ms","vib_pct","vib_hz",
         "peak_torque_pct","rms_torque_pct","friction_pct","inertia_ratio","inertia_se","inertia_ok"}},
 "gantry":{"skew_um","fight_pct"} | null,
 "contour":{"lines":[{"seg","place","angle","feed","max_um","rms_um"}],
            "circles":[{"seg","place","radius","feed","dir","max_um","min_um","rms_um","mean_um","roundness_um","lag2_um","amp2_um","quad_x_um","quad_y_um"}],
            "square":{"max_um"} | null} | null}
```

- program x, x_large: axes x only. y, y_large: y1, y2 and gantry. xy, validate: all three axes with lag (from the lines at constant speed), vibration, peak and RMS torque; the
  other keys None; plus gantry skew and contour.
- Definitions of lag, overshoot, settling, vibration, inertia, friction: those of `../analyze_axis.py` (METHOD 1), y with the position polynomial of `../analyze_gantry.py`.
  lag_ms from 0x60F4, sign-corrected; lcnc_lag_ms from cmd - fb.
- Contour uses x and y = (y1 + y2) / 2 of command and feedback, both from LinuxCNC. A delay that is the same on both axes only moves the point along the path, so the bus delay doesn't matter.
  The reference is the *commanded* path, so what G61/G64 or the planner does to the path is not counted as servo error.
  - line: signed perpendicular distance to the commanded line, constant speed only.
  - circle: centre and radius fitted to the command; e_r = |fb - c| - R at constant path speed, whole turns only. mean = radius error; harmonics over the
    angle of the *feedback* point: lag2 = amplitude of sin(2 theta), signed so that positive means X lags more than Y in both directions (it is v*(Tx-Ty)/2);
    amp2 = amplitude of cos(2 theta). roundness = max - min of e_r after a 5 ms moving average. quad_x / quad_y = largest e_r deviation from the fitted (0th, 2nd harmonic) curve
    within 15 deg after the reversal of X / Y, signed, + = outward bump = too little friction compensation.
  - square: largest distance to the nearest point of the commanded path.
- Floats are rounded in the JSON to 4 significant decimals so that the output is byte-identical on every machine.

## Session (`tune.py`)

`sessions/<name>/events.jsonl`, append only. State = fold over the events. Event types: `init` (limits copy, goal), `params` (drive, values read from the drive),
`record` (csv path, sha256, metrics file and its sha256, the params revision that was active, program, noise yes/no), `observe` (corrects the noise answer of the newest
recording, note), `abort` (program, reason), `approve` (gate, choice), `goal`, `void` (index, reason).
Every event has `t` for the log only; decisions never read it. Every event also has the hash of the event before it, its own hash, and the hash of the step that was
proposed when it was added, so `replay` finds an edited line and a changed decision.
- `void` only for recordings, and only while no value was changed after them: what was built on a recording can't be undone by removing it.
- A value that differs from the proposal is `WAIT` until it is corrected. With `--note` it is accepted, and everything starts again at stage 1 with the values now in the
  drives (new baseline); the limits found so far stay. That is also the way out of a STOP after the user has set a notch filter.
- `goal` is refused while a SET is open. A new goal after that restarts at MATCH.
- `add` refuses a file that was already used, a program that isn't due, and a file whose name carries a time before the last `params`.

- `analysis` (drive x, values or reason for skipping, image and its sha256, the parameters shown in the picture, which must be the present ones).
- `run` (plan, its sha256, ok, text, trip code, csv): what was approved and how the run ended. Never read by a decision. A trip of the guard for oscillation, torque or
  lag also adds an `abort`.

## Mode feedforward and sets

- `init` may carry `"mode": "feedforward"`; without it the session is 2DOF. P2.003 is kept only in feed-forward ledgers, so older ledgers decide exactly as before.
- SETUP switches P2.094 bit 12 off with P2.026 = P2.006, P2.007 = 0, P2.002 = 0. Before the first XY run P2.000 (min), P2.002 (min) and P2.003 (max) are made equal [5.8.3].
  POSITION leaves P2.089 alone. Claude may change P2.002 (25 points), P2.003 (3 ms, 2 to 50) and P2.026 on single axes too. `two_dof` is refused.
- The session can't end before XY was recorded with P2.002 > 0. The fixed rules try all of ff_steps_pct and keep the best clean one, or 0.
- P2.003: how the drive filters is not documented; `sim.py` assumes a first-order low-pass.
- A set (`sets.py`, `sets/NAME.json`) names a session and a clean `xy` recording. `write_params.py set` takes the values from the ledger (hash chain checked) and refuses if the file differs.
  Because they ran together, the limit of +25 % per write doesn't apply to X and Y; absolute ranges, Y1 = Y2, P2.089 <= 2 x P2.000 (with 2DOF) and the roll-back do. Z keeps the step limit.
- `runner.check_program` compares positions, feeds and the ending of the program file with REACH at every plan. Lines it can't read are refused.

## Session for one axis (Z, A)

- `init` carries `"axis": "z"`, `"lag"` (target in ms, normally the lag of X) and optionally `"motor"` (rated torque, rotor inertia). Without `axis` the session is XY; old ledgers decide exactly as before.
- Programs, version 2: 7 `guide_z.ngc` (Z -20..-90) and 8 `guide_z_large.ngc` (-20..-180), segments as in program 1: 10 scan at 1200; 21..24 strokes at 1500/3000/4500/6000;
  30 ten short moves of 30 mm at 6000; 40 five slow reversals of 2 mm at 200. First move to Z-55. No parking at the end.
- 3.846 mm per motor rev (screw 5 mm, belt 40:52). `record.sh` writes only the columns of Z.
- Metrics in addition: torque, lag and overshoot up and down; `gravity_pct` = half the difference of the torque up and down at constant speed. Without `motor` there is no inertia ratio and P1.037 stays.
- Gate `bearing` (stage BEARING) comes once, before the first recording of Z. Like `squared` it survives a restart.
- POSITION brings the lag to the target +-0.5 ms. No XY stages, no circles, no ANALYSIS stage. After that the gate `large`, then DONE.
- `tune-z.ini` loads `guard-z.hal`: the same component `tune_guard`, Z wired to its input 0. So LinuxCNC's message names X; `runner.py` translates it.

A, in addition:

- `"axis": "a"` needs `"mode": "feedforward"`. The drive is an ASDA-A2: `engine.ABSENT` lists the parameters it lacks or uses differently (no 2DOF; P2.049 is a code 0x00 to 0x1F). They count as switched
  off, are never read, written or proposed. Units and ranges: ASDA-A2 manual, chapter 8. P2.032 other than 0 goes to 0 before the baseline; by the manual the A2 keeps its gains then.
- Programs, version 2: 9 `guide_a.ngc` (0..90 deg) and 10 `guide_a_large.ngc` (0..720). 10 scan at 1800 deg/min; 21..24 at 3000/6000/9000/12000; 30 ten moves of 30 deg at 12000; 40 five reversals of
  2 deg at 200. 9 deg per motor rev (1:40). Keys of the metrics stay `_um`, for A they are 0.001 deg.
- `tune-a.ini` limits A to -40..760 (the main config lets it turn endlessly) and has `guard-a.hal`, thresholds 0.5 deg + 40 ms * speed. FERROR 40, MIN_FERROR 10: in simulation an untuned A was 4.7 deg
  behind after braking from 200 deg/s.

## Automatic mode of A (`tune.py auto PLAN.json`, `auto_a.py`)

- Same plan, writer, guard, recorder and evaluation as `step`; `auto_a.Auto` takes the user's part: LinuxCNC through `run-a.sh`, E-stop reset, machine on, Home All, program start, close.
- Locked = in `tune-a.ini` AXIS_X/Y/Z and JOINT_0..3 have limits within +-0.001 and home in place (search and latch velocity, offset and home 0, no index). Checked by the hook, by `auto`, again right
  before the start, then on the `ini.*` pins of the running LinuxCNC before the machine goes on. After that the motor positions of the joints 0 to 3 may not move by more than 0.5 mm (every 0.2 s).
- Only plans of a session for A, only changes `a:...`, only programs `a` and `a_large`. The hook answers `allow` and leaves the tickets; without the hook the scripts refuse. Saving permanently asks.
- Gate `compared` (stage SETUP) comes once per session, right after the first `read`: values as in ASDA-Soft, chuck free. The hook lets only the user answer it.
- The guard is armed during homing too: if the script dies, its heartbeat switches the machine off after 2 s. No home switch within 60 s ends the run.
- `.auto-stopped` holds the reason of an unexpected end; it is written before LinuxCNC starts and removed at an expected end (recording complete, or a trip for torque, lag or oscillation). While it exists `auto` refuses;
  `auto --resume` removes it with a ticket of its own. `run` events carry `"auto": true`.
- An already running LinuxCNC is never touched. Closing: AXIS of the own session gets SIGTERM and LinuxCNC's start script cleans up; after 30 s the whole session.

## Texts

All texts are English; they also go to toolcrib. The labels of a proposal ("Finding", "Cause in the loop", "Why turn this", "What to see or hear afterwards", "Prediction", "The fixed rules would") are split there, so
change them together. An event stores `asked`, a hash of what the step before it asked for without its texts (`engine.essence`). Events up to Dec 23, 2026 have `decision` instead, which covered the German wording;
`replay` only checks that these were admissible.

## Approved runs (`tune.py plan`, `tune.py step`, `runner.py`, `components/tune_guard.comp`)

- The plan holds reason, changes in the notation of `write_params.py`, session, hash of the open step, and the run: program and sha256, axes, highest feed, permitted area. `step`
  refuses if any of it no longer fits, takes the one-time approval (`../approval.py`), writes, reads back into the ledger, waits for machine on and Home All, loads
  the program and starts the recorder. The user starts the program; that arms the guard. Then it evaluates the recording with noise = no, which `observe` corrects. P2.032 always goes in a plan of its own, without a run.
- Area = reach of the program + 10 mm, at least 40 mm inside the limits of `tune-xy.ini`. Set in the guard before the run and as LinuxCNC soft limits (`ini.x.min_limit` ...) once the program has started: earlier, AXIS would warn "program exceeds machine minimum" because of the way from X0 Y0.
- Guard, every servo cycle, homing included: torque > 200 % for 20 ms; drive following error > 0.5 mm + 40 ms * speed; 10 torque swings in a row beyond +-15 % (above 10 Hz, less than 50 ms
  apart). Armed runs only: area, Z +-0.5 mm, heartbeat of the script 2 s. It drops `motion.enable`. The thresholds are estimates; the X recording of Dec 22, 2026 reached 48 %, 2 swings
  and a quarter of the lag limit.
- `rounds/NNN-<program>.json`: one document per recording for toolcrib (schema 1), optional upload, never blocks.

CLI (all output plain text, `--json` for machine reading):

    tune.py new <name>                       tune.py use <name>
    tune.py status                           session, stage, parameters per drive, last results
    tune.py next                             exactly one next step with reason, exact values per drive, what to record afterwards
    tune.py params x P2.000=56 P2.004=226 ...   (y = y1 and y2 together; values as READ BACK from the drive)
    tune.py add <csv> [--noise yes|no]       evaluates and stores; --noise = did you hear whistling or humming? required
    tune.py goal --um 20 --feed 1500         feed 1500, 6000 or 8000; replaces the goal at that feed
    tune.py approve <gate> <choice>          tune.py void <n> --reason "..."
    tune.py read | plan | step PLAN --write | analysis x ... | upload      see the sections above
    tune.py report                           writes sessions/<name>/report.html (self-contained, no server) and prints the path
    tune.py params x --file x.txt            the same from a text file, one "P2.000 56" per line
    tune.py abort --reason "..."             run stopped because of noise or shaking: trouble without a recording, so the last change is taken back
    tune.py observe --noise yes|no           corrects the noise answer of the newest recording
    tune.py repair                           puts a half-written last line of the ledger aside
    tune.py replay                           recomputes all metrics and all decisions from the files; exit 1 on any difference

`next` refuses to go on (`WAIT`) when parameters in the ledger differ from the last proposal without a note, when a recording is missing, or when a recording was
made with a program version other than the current one.

## Parameters

Required per drive: P1.008 P1.036 P1.037 P1.062 P1.063 P1.068 P2.000 P2.002 P2.004 P2.006 P2.007 P2.025 P2.026 P2.031 P2.032 P2.049 P2.053 P2.089 P2.090 P2.091 P2.092 P2.094 P3.018,
notches P2.023 P2.024 P2.043 P2.044 P2.045 P2.046 P2.098 P2.099 P2.101 P2.102. P2.094 and P3.018 as hex (0x1090), decimals with a point or comma.
Integers except P1.037, P2.025, P2.049 (one decimal). Rounding half up. Every range from the manual is checked on entry (P2.000 0..2047, P2.002 0..100, P2.004 0..8191, P2.006 0..1023,
P2.007 0..100, P2.089 1..2000, P2.090 500..1999, P2.091/P2.092 0..3000, P1.062 0..100).

## Stages: `engine.decide(state) -> Step`, first rule that applies

Groups: X = {x}, Y = {y1, y2}. bw = P2.004 / 2 pi, which is the real speed bandwidth only while P1.037 is right [5.6].
"Real gain" = P2.004 * (1 + P1.037), what the machine sees in manual mode.
On every recording: *trouble* = vibration > vib_pct, noise heard, overshoot > overshoot_um, or peak torque > peak_torque_pct.
Trouble after a change = REVERT that change, record again, and the value that caused it is marked as the limit of that group (never proposed again; for P1.037 and P2.004 the
limit is the real gain). Trouble without any change before it, or still there after the revert = STOP with the reason (mechanics, notch filter), the user decides.
Overshoot is an exception until CHECK: an untuned machine may overshoot, that is what the tuning is for. The baseline only notes it, after that no change may raise it by more
than repeat_contour_um above the best value so far; from CHECK on the limit counts.
In every SET (except a revert to values that were clean) P2.000 <= P2.004 / kvp_kpp_ratio and P2.089 <= p2089_kpp_max * P2.000; if P2.004 falls they fall with it, in the same step.

Two ways to pick the values, switched with the event `lead` (at the start of a part): the fixed rules below, or Claude (new sessions). SETUP, BASELINE, MANUAL, the margins of X, GATE `squared`,
VALIDATE, trouble and STOP are the same in both.

LEAD (instead of INERTIA, SPEED for X and Y, and of POSITION to FF for xy). Step PROPOSE; its `lead` holds base values, allowed range, clean recordings and the proposal of the fixed rules, found by running
them on a copy. Event `propose`: `set`, `back`, `two_dof` or `done`, with a reason (`tune.py` builds it for `set` and `two_dof` from four required texts: finding, cause, why this parameter, what to see or hear afterwards); `set` and `two_dof` also with a prediction, compared with the recording. `engine.check_proposal` refuses it before
anything is shown for approval. Limits (`engine.LEAD`; estimates, not from the manual unless marked):

| | per step | absolute |
|---|---|---|
| 1 + P1.037 | +25 % / -20 % | at most 20 % above the measured one; `done` for X or Y needs it within 20 % |
| P2.004 | +20 % / -20 % | 50 Hz = 314, 2 x bandwidth <= active notch [5.7.1.1] |
| P2.004 x (1 + P1.037) | +25 % | 70 % of a value that caused trouble; gain margin of X |
| P2.006 | +20 % / -20 % | 1.5 x bandwidth [5.6] |
| P2.000 | +25 % / -20 % | P2.004 / 4 [5.6], 150, below a value that caused trouble |
| P2.089 | +25 % / -20 % | 2 x P2.000, 150, below a value that caused trouble |
| P2.025, P2.049 | +25 % / -20 % | 1000 / (6 x bandwidth) [5.6] |
| P1.062 | 2 points | measured friction, 25 % |
| P2.002 (2DOF off) | 25 points | the same on all axes [5.8.3] |
| P2.091, P2.092 | 10 points | 50 to 100 %, the same on all axes [5.8.3] |

At most 3 parameters per step (both filters count as one, P1.062 and feedforward only in xy). Down is 20 %, not more, because write_params.py takes at most 25 % upwards and the way back must fit in one write.
Trouble: taken back, control run, the same values are refused from then on. A part ends with `done`, after 15 (X, Y) or 20 (xy) rounds or 4 recordings with trouble. xy ends with the values of the best clean recording that
programs x and y confirm too, goal missed: GATE `goal`.

### Rule version 2 (sessions created from Dec 28, 2026; `init` carries `"engine": 2`)

Sessions with `"engine": 1` decide exactly as before; `replay` accepts both. Found in session xy-3, where Y made 7 runs without progress:

- Overshoot before CHECK is judged against the **largest** value of the clean recordings so far plus repeat_contour_um, not against the smallest. Y2 scattered 18 to 33 µm with unchanged values;
  measured against the best value, runs failed that had changed nothing for the worse.
- Trouble that is overshoot alone sets no limit for P2.004 × (1 + P1.037). In xy-3 one such run limited the gain of Y to 742 while the drives stood at 848, so the speed loop could never be made stiffer.
- When Claude's change is taken back, no control run follows: the values that apply again have a clean recording. The SET has no test run, the next proposal starts from them. (The fixed rules keep their control run.)
- From the inside out, on a single axis (`lead["inner"]` = measured inertia ratio): P2.000 and P2.089 are not raised while P1.037 is further than 20 % of (1 + measured) from the measured value [5.6.2, 5.7.5.1];
  P2.089 is not raised while P2.000 > P2.004 / 4 [5.6].

### Large steps (event `lead` or `init` with `"steps": "large"`; `"small"` switches back; only the user decides)

On a single axis (x, y, z, a), never in the common part XY. `lead["steps"]` = {"params", "gain"} then replaces the two limits of the table above, `engine.LARGE` the factors:

| | per step | why |
|---|---|---|
| P2.004 × (1 + P1.037) | +60 % while the last recording was calm (vibration at most half of vib_pct) and the real bandwidth after the step stays below 65 % of speed_bw_target_hz; otherwise +25 % | 60 % is what the fixed rules have always taken per round (inertia_step). Real bandwidth = P2.004 / 2π × (1 + P1.037) / (1 + measured ratio) [5.6] |
| 1 + P1.037 | up to × 3, only with a measured inertia, and never beyond measured + 20 % | with P2.004 lowered in the same step the product, and with it the loop, stays the same |
| P2.004, P2.006, P2.000, filters | × 1.6 / ÷ 1.6 | they follow the speed loop by the rules of the manual |
| P2.089 | × 2, at most 2 × P2.000 | outside the loops; its limits are overshoot and 2 × P2.000 [5.7.5.3] |
| parameters per step | 6 | one knob with what follows it |

The rules of the manual are judged with the old values converted to the new P1.037 (same product = same loop), so correcting P1.037 doesn't count as breaking P2.000 <= P2.004 / 4.
`write_params.py` takes these steps only for a plan of a session whose ledger holds the choice, and then also limits the product to +60 % per call. By hand the writer stays at +25 %.

`lead["calc"]` (`Run.calc`) is the next step by calculation, shown beside the proposal of the fixed rules; Claude may take, change or ignore it. Real gain up by the allowed factor towards speed_bw_target_hz;
P1.037 = measured; P2.006 = max(present, bandwidth) [5.5.9.3]; filters 1000 / (8 bw); P2.000 = P2.004 / 4, not lowered on the way up; P2.089 only once P2.000 fits, then towards the lag that is wanted
(session for one axis: its target; Y: the lag of X) by lag = 1000 / P2.089 + t0, t0 = mean of (lag − 1000 / P2.089) over the clean recordings of the axis (groot: 1.95 ms on X and Y), at most
real P2.004 / 3.3 (the ratio X runs with, an estimate) and 2 × P2.000. With the Y values of Dec 28 (3.2 / 163 / 40 / 30, measured 7.6) that is 4 rounds: P2.004 127, 203, 253, 314 at P1.037 7.6.

Order: SETUP, then BASELINE to SPEED for X alone, GATE `squared` (gantry squared by hand and checked against the reference square; asked once), the same for Y, then BASELINE xy and everything from POSITION on for both.

1. SETUP. All required parameters of all three drives known. Fix first, in one step per item: P2.032 = 0 if it is not 0, 2 or 3 (the other modes change values while measuring); P2.047 digit X = 0 in mode 0;
   y1 = y2 in every value (gains: the smaller one; a notch is taken as a pair from the side where it is deeper; values the drive calculates itself can't be typed, if they differ P2.032 = 0
   on Y1 and Y2 at the same time); P3.018 digit B (manual p. 7-86: U Z Y X are the low, D C B A the high four hex digits, so B = (value >> 20) & 15) = 0; P2.094 bit 12 = 1;
   P1.008, P1.036, P1.068, P2.002 (the smallest), P2.091, P2.092 (1000 if they differ) the same on all drives [5.8.3]; P2.053 = 0.
2. BASELINE. The program of the group (later xy) twice, nothing changed. The two runs must agree within repeat_lag_ms and, per line and circle, within repeat_contour_um or min_gain_percent
   of the value, whichever is larger; else STOP: tuning against noise is pointless.
3. MANUAL. P2.032 = 0 and P2.047 digit X = 0 (no notches changed by the drive itself, p. 7-58) in the drives of the group, 2DOF stays on (P2.094 bit 12 = 1) [5.7.5.3 describes this combination]. Then read back and enter every gain; values that changed are typed back to the old value.
   On groot the drive clears them to 0 (Dec 22, 2026). From 0 the writer allows one step back up to the last value other than 0 that `read` stored in this session for this drive, not above. No recording is asked for while P2.000, P2.004 or P2.089 is 0.
   Program of the group: lag of each axis within mode_change_lag_dev of the baseline, else STOP. Trouble: back to the old mode, then STOP. Skipped if they are already in mode 0.
4. INERTIA per group, X first. If the measured ratio (Y: mean of both) differs by more than inertia_dev * (1 + P1.037): set P1.037 to it, but change (1 + P1.037) by at most the factor inertia_step per round,
   because in manual mode this scales the real gain. If raising it would push the real bandwidth above speed_bw_target_hz (or above speed_backoff * a known limit), P2.004 is lowered in the
   same step so that it doesn't. After trouble one more try under that rule, then P1.037 stays. inertia_ok false: keep P1.037, note it. Program of the group.
5. SPEED per group. Until bw >= speed_bw_target_hz or a limit is known: P2.004 * speed_step (last step lands on the target, rounded: 314 for 50 Hz), P2.006 = bw [5.5.9.3], P2.025 and P2.049 lowered if above
   1000 / (8 bw) [5.7.2, 5.7.3.1] (cutoff = 1000 / value Hz; mode 3 of the drive picks the same). One change = these together. The target is lower if an active notch needs it: notch frequency >= 2 bw [5.7.1.1], and with a limit known
   from before it is speed_backoff * limit. A limit found: P2.004 = max(value at the start of the stage, speed_backoff * limit), once, then the group is done. If nothing is to be raised but P2.006 > 1.5 bw [5.6],
   a filter or a notch breaks its rule, one step corrects that. Program of the group.
   X only: System Analysis (ASDA-Soft, speed open loop) at the baseline and whenever P1.037, P2.004, P2.006, P2.025, P2.049 or a notch differs from the last one at the end of SPEED or before
   DONE. The open loop moves up in proportion to the real gain, so gain margin G at real gain g allows g * 10^((G - gain_margin_db) / 20) as a further ceiling. At the end of SPEED both margins must be
   met (gain_margin_db, phase_margin_deg, common rules of thumb, not from the manual), else P2.004 goes down, three times at most, then STOP. Skipping is allowed and noted.
   Not for Y: the manual says nothing about two coupled motors, and the software excites one of them.
   An inertia ratio from ASDA-Soft (optional) is only compared, note above inertia_check_dev.
6. POSITION. Target P2.000 = P2.089 = floor(min over groups P2.004 / kvp_kpp_ratio) on all drives [5.6, 5.8.3]; each group goes there from its own value, at most position_step per round up. Trouble: last clean
   values, done. Program xy.
7. MATCH. Tolerance dT = max(lag_tol_min_ms, min over goals of 2 * lag_goal_share * um / v), v = feed / 60. |Tx - Ty| above it: raise P2.089 of the slower group to old * T_slow / T_fast (rounded), at most
   * p2089_step per round, as long as <= p2089_kpp_max * P2.000; otherwise lower the faster group. If rounding gives no change: accept, note the resolution limit. At most 3 rounds with the full correction.
8. RESPONSE. A line or circle is judged by the goal with the smallest feed >= its own feed; above all goal feeds it is information only. Compared: |contour error| / goal. All <= 1: go on. Otherwise P2.089 * p2089_step on
   all drives (keeps the ratio between the groups), cap p2089_kpp_max * P2.000. Then MATCH again. An equal lag T still shrinks circles by about v^2 T^2 / (2 R) for a first-order lag, so matching alone can't reach
   every goal. Ends at the cap (less than min_gain_percent left), after trouble, or when it made the error worse by more than min_gain_percent (then one step back).
   CHECK: programs x and y with the result, because only they show overshoot. Trouble: P2.089 / p2089_step on all drives (P2.000 too if it isn't overshoot alone), no more raising, check again; after 6 rounds STOP.
9. FRICTION per group, if quad (mean over the judged circles, both directions) > quadrant_um, positive only: P1.062 = friction_start_share * friction_pct, then + friction_step_pct per round,
   until it is below the limit, turns negative beyond it (one step back), improves less than min_gain_percent (one step back) or reaches friction_max_pct or the measured friction_pct. Program xy, then CHECK;
   trouble there: P1.062 back to the value before the stage.
10. GATE `ff`, only if the goal is still missed: choice `accept` (keep 2DOF) or `try-ff`. try-ff: P2.094 bit 12 = 0, P2.000 the same on all drives, P2.026 = P2.006, P2.007 = 0, P2.002 = ff_steps_pct in order on all
    drives, lag = (1 - P2.002) / P2.000. Stop at goal or trouble. The best clean step is kept if it passes CHECK and is better than the 2DOF result, otherwise all values go back to it. Then FRICTION again.
    Goal still missed: GATE `goal` (`accept`, or change the goal).
11. GATE `large` (`run` or `skip`): everything so far ran within 100 mm of the middle. `skip` ends with DONE for the middle only.
    VALIDATE. Programs x_large and y_large once each, trouble there: STOP. Then program validate twice, repeatability as in 2, goal at all three places; missed although it was reached before: GATE `goal`. Then DONE: final parameter table, instruction to save all three parameter
    files, load test (`metrics.contour_free`, information only).

Step = {"stage","kind":"READ|PROPOSE|SET|RECORD|ANALYSIS|GATE|STOP|WAIT|DONE","title","reason","set":{drive:{param:[old,new]}},"record":program|null,"checks":[str],
"gate":{"name","choices"}|null}. In a SET, `set` holds what is still open and `record` the program that follows.
SET always means: machine off, enter in every listed drive, read back. Machine on only if a RECORD follows.
