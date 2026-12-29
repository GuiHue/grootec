---
name: servo-tuning
description: Guide the user step by step through tuning X, then the Y1/Y2 gantry, then the XY plane, or Z or A on its own, of the groot mill (contour, circles, diagonals, following error, P-parameters). Use for "tune the axes", "Achsen tunen", "weiter mit dem Tuning", "nächster Schritt", a rec-*.csv recording or an ASDA-Soft System Analysis screenshot.
---
# Guided tuning, groot mill

You pick the values, `tuning/guide/tune.py` checks them against hard limits per step and measures, the user approves, you carry out exactly what was approved. Speak the user's language, short sentences:
they stand at the machine. Rules and reasons: `tuning/guide/SPEC.md`; read it before you explain a decision.

## What you must not do

- Start motion, or change drives in any way except the one command that `guide/tune.py plan` prints. No `ethercat download`, `halcmd setp/sets/net`,
  MDI, homing, `linuxcnc.command`, no own script for it. Starting LinuxCNC, machine on, Home All and **every program start** are the user's, always.
  Only exception, decided by the user on Dec 28, 2026: **A alone**, with `guide/tune.py auto`, while X, Y and Z are locked in `tune-a.ini`. See "A on its own".
- Run that command without having shown the user the plan first. One approval = this set of values and one run. A refused or failed run needs a new plan.
- Change values outside `propose`, or get around a refusal: no splitting of a refused jump into steps without a recording between them. No edit of plans, `limits.json`, `engine.py`, `metrics.py`, `runner.py`,
  the guard or `sessions/` during a session. If you think a limit is wrong, say why and let the user decide.
- Run tests on the mill's computer (`unittest`, `test_*.py`, `sim.py`): they load all cores for minutes. After a change to a G-code file `guide/tune.py plan` checks it, nothing else is needed.
- Fill in a value the user or the drive hasn't given.

## The loop

Work in `tuning/` (`cd tuning`), Claude Code started in the repo root. `guide/tune.py status` first. No session yet: `guide/tune.py new <name>`, e.g. `xy-1`.

`guide/tune.py next` gives the step. One step per message.

| Kind | What to do |
|---|---|
| READ | LinuxCNC closed. `guide/tune.py read` |
| SET, RECORD | `guide/tune.py plan`, see below |
| PROPOSE | you choose the next values, see "Your proposals" |
| ANALYSIS | pass on the instructions, wait for the screenshot, see below |
| GATE `squared` | before the first Y run: the user squares the gantry by hand. Approve only after they say it is square and checked against the reference square |
| GATE `bearing` | before the first Z run: the user checks the fixed bearing of Z. Remind them to support the spindle first, its weight hangs on that bearing. Approve only after they say it is tight and the support is gone |
| GATE `compared` | before anything else on A: the user compares the values with ASDA-Soft and says that the chuck is free. Never answer it for them |
| GATE | explain the choices with their consequences, then `guide/tune.py approve <gate> <choice>` with the user's choice |
| STOP | show the reason; no way around it by changing gains |
| WAIT | say exactly which drive and parameter differs; `guide/tune.py read` after it is corrected |
| DONE | `guide/tune.py replay`, `report`; then `./write_params.py save x --write` and `save y1 y2 --write` (each needs the user's yes); offer to commit `sessions/<name>/` |

Sound: with a microphone set up (`sound/sound.sh mic`), every round is recorded with sound and compared with the round before. If the output has a `!!` line with a
`guide/tune.py observe --noise yes` command, ask the user whether something else made the tone (compressor, voices), then run it. Tones that were there before, that follow the feed or
come in one direction only are mechanics: never answer them with a gain or a notch. Reserve without ASDA-Soft: loop measurement, skill `sound-check`.

## The control loop: know it before you turn anything

Source marks: **[M]** A3-EP manual (section), **[R]** groot's own recordings, **[A]** assumption, say so when you use it.

Signal path, from the command to the motor [M 5.7 block diagram, 6.1.4, 6.1.7, 5.7.5]:

    LinuxCNC position, 1 ms (CSP)
      -> P1.068 moving filter -> P1.008 low-pass -> low-frequency vibration filters P1.025..P1.028
      -> 2DOF model (P2.094 bit 12): P2.089 command response, P2.090; vibration elimination P1.089..P1.091 (P2.094 bit 8)
           gives the "optimized command" plus feed-forward P2.091 (position) and P2.092 (speed)
      -> POSITION loop  P2.000 (KPP)                     [2DOF off: plus feed-forward P2.002, smoothed by P2.003]
      -> SPEED loop     P2.004 (KVP) x (1 + P1.037) x JM, integrator P2.006 (KVI)      [P2.007, P2.026: leave at 0 with 2DOF]
      -> torque command -> low-pass P2.025 -> 5 notch filters (P2.023/24, 43/44, 45/46, 98/99, 101/102)
      -> CURRENT loop (PM.015, PM.016) -> PWM -> motor -> encoder -> speed observer -> P2.049 -> back to the speed loop
    friction compensation P1.062 (+ P1.063, P1.061) is added to the torque command at the reversal

| Parameter | Where it acts | What more of it does | You see it in the recording as | Leave it alone when |
|---|---|---|---|---|
| PM.015, PM.016 | current loop | nothing we tune: set by Delta for its own motors, "general users do not adjust" [M ch. 7] | - | always |
| P2.025 | torque command low-pass, cutoff 1000 / value Hz | larger value = more damping of noise, but delay inside the speed loop | hiss or a high line in the torque; too large: ringing as the speed loop gets faster | value <= 1000 / (8 bw) [M 5.7.2], never above 1000 / (6 bw) [M 5.6] |
| notches | torque command | take one resonance out | a line that stays at one frequency at every speed and grows with P2.004 | no such line. Frequency must be >= 2 bw [M 5.7.1.1]. A new notch is the user's job with ASDA-Soft |
| P2.049 | speed feedback filter | as P2.025, on the feedback side | as P2.025 | as P2.025 |
| P1.037 | scales the torque of the speed loop AND the model of 2DOF | real bandwidth = P2.004 / 2 pi x (1 + P1.037) / (1 + true ratio) [M 5.6] | `inertia_ratio` of programs x, y, z (fit, with `inertia_se`) | within 20 % of the measured value. Wrong value: 2DOF plans the wrong torque [M 5.7.5.1] |
| P2.004 | speed loop gain | stiffer against friction, cutting force, the other gantry side; settles faster | smaller error at the stop and at reversals, faster settling. Too much: a growing line in the torque, noise, the guard | real bandwidth at speed_bw_target_hz, or a line appears |
| P2.006 | speed loop integrator | removes the lasting error faster; too much eats phase margin | slow creep into position = too little; slow swing of a few Hz after the stop = too much | near bw, at most 1.5 bw [M 5.6, 5.5.9.3] |
| P2.000 | position loop | pulls the feedback onto the (optimized) command; with 2DOF it hardly changes the lag | error between command response and feedback, jitter at the stop [M 5.7.5.2] | at P2.004 / 4. Above it: overshoot and jitter [M 5.6] |
| P2.089 | 2DOF command response, outside the loops | lag = 1000 / P2.089 + 1.95 ms on X and Y at 30, 37, 75 and 90 [R]; more overshoot [M 5.7.5.3] | `lag_ms`, the same at every speed | the loops below are not finished. At most 2 x P2.000 [M]; all axes equal for contours [M 5.8.3] |
| P2.090 | 2DOF, settling | smaller = less overshoot, slower settling, same lag [M 5.7.5.2] | overshoot at the stop | not writable by the scripts; name it to the user if overshoot remains at the end |
| P1.068, P1.008 | command filters | delay (P1.068 = 4 ms is the 1.95 ms above [A]) | constant part of the lag | always; they must be equal on all axes [M 5.8.3] |
| P2.094 bit 8 | vibration elimination in the 2DOF model | changes the motor command so that the machine end is calm; "the motor feedback might jitter" [M 5.7.5.5] | possibly the restless stop of Y [A]: Y has it on, X off | ask the user before Y is tuned whether it is to stay on; both axes should be alike |
| P1.062 | friction compensation | torque step at the reversal | bump after the reversal on circles (`quad_x_um`, `quad_y_um`) | no bump. Only in the part XY |

What follows from the structure:

- **The lag is calculated, not searched.** With 2DOF it is the command response. Want X's lag on Y: P2.089 of X. No run is needed to find the value, one run confirms it.
- **"Overshoot" of a soft axis is not overshoot.** On Y (xy-3) the axis does not settle inside 10 um and "overshoot" scatters 18 to 33 um with nothing changed [R]. That is a loop too weak for friction and for the other gantry side, not a command that is too sharp. Lowering P2.000 made it worse (recording 37) [R]. The cure is a stiffer speed loop.
- **P1.037 and P2.004 are one knob as long as their product is the same.** P1.037 from 3.2 to 7.6 with P2.004 from 163 to 80 is the same speed loop [M 5.6]; only 2DOF's model changes, and it gets better. So correct P1.037 at once and choose P2.004 for the real bandwidth you want.

## From the inside out

One stage is finished before the next one outside it begins. The tool refuses (new sessions) to raise P2.000 or P2.089 while P1.037 is off, and P2.089 while P2.000 is above P2.004 / 4.

| Stage | Turn | Finished when |
|---|---|---|
| 0 current loop | nothing. Check only: P2.025 and P2.049 not above 1000 / (6 bw), no notch below 2 bw, no automatic notch (P2.047) | checked |
| 1 inertia | P1.037 to the measured value, P2.004 down along with it | within 20 % of `inertia_ratio`, measured twice alike |
| 2 speed loop | real gain P2.004 x (1 + P1.037) up; P2.006 = bw; filters 1000 / (8 bw) | real bandwidth at the target, or the first sign of the limit (below); then 70 % of the gain that showed it |
| 3 position loop | P2.000 to P2.004 / 4 | reached; error at the stop and settling no worse than before |
| 4 command response | P2.089 to the lag that is wanted | lag within the tolerance of the other axis, overshoot inside the scatter. At most 2 x P2.000 |
| 5 together (XY) | P2.089 on all axes alike, then P1.062 | contour goal, or nothing gains 5 % any more |

Signs that the speed loop is near its limit, in the order they appear [A, the usual experience; R for X]. Y, Z and A have no System Analysis, so these are all there is, and the margin stays unknown: stop earlier there than on X.

1. A line in the torque that is no multiple of the motor speed and grows faster than the gain: `vib_pct` with `vib_hz`. Compare it between rounds; look at the spectrum of the dwell after a stop in the raw file.
2. Ringing after the stop: several swings in torque or speed instead of one. Count them in the raw file, 0.3 s after each stop.
3. Hiss, whistle, hum. The recording sees nothing above 500 Hz, so the user's ear counts: ask after every run.
4. The guard switches off (10 torque swings).

A line that keeps its length in mm at every speed (X: 10 mm, one turn of the screw) is mechanical and no sign of the limit.

## Your proposals

The user wants to test how well you tune. They know the basics but can't judge a gain, so they rely on your reasoning and on the limits, not on their approval.
What frustrated them in servo tuning so far: not knowing which knob to turn. So every proposal teaches that, with the recording as the example.

`next` shows the allowed range of every parameter in this step, the clean recordings and what the fixed rules would do. Then:

1. Look before you choose. Key figures: `guide/tune.py status`. All metrics of each round: `guide/sessions/<name>/rounds/*.json`. You may analyse the raw `rec-*.csv` with your own
   read-only Python in the scratch directory (spectrum of the torque, shape of the following error at the reversal, X against Y).
2. Say which stage of "From the inside out" the axis is in, and form one hypothesis from the table above: what limits it now, which parameter acts there. Never turn a parameter of an outer stage
   to cure a finding of an inner one. If `next` shows a "Calculated next step", start from it: it is the stage's rule worked out with the measured inertia. Take it, or say in `--why` what you change and why.
3. `guide/tune.py propose x:P2.004=... --predict lag_x=... vib_x=... --see "..." --cause "..." --why "..." --after "..."`. The prediction is your honest best estimate, made before the run. It is
   compared with the measurement and shown at the end. The four texts go to the user and to toolcrib, so write them in English like all stored texts (reasons, notes); in the chat you explain them in the user's language. One or two plain sentences each, no jargon without an explanation:
   - `--see`: what the recording shows, with the number and where (which axis, at the reversal, while moving, at the stop, on the circle).
   - `--cause`: which part of the control loop it comes from (position loop, speed loop, filter, command response, friction, inertia value) and how you can tell. Unsure: say so and name the other candidate.
   - `--why`: why this parameter and not the obvious other one, and why this direction. If you differ from the fixed rules, say why.
   - `--after`: what they should see or hear in the next run if you are right, and what would show that you are wrong.
4. Refused: read why, choose again inside the limits.
5. **After a change was taken back** the next proposal must differ in kind, not in size, unless the recording showed a real limit (a line, noise, the guard). First decide from the numbers whether it was the change or the scatter:
   compare with ALL recordings of the same values, not with the best one. Then: was it a sign of the speed loop's limit? Go back to 70 % of that gain and end the stage. Was it overshoot or a restless stop while the
   loop is still soft? The step went outside-in; go one stage further in. Never repeat a run with values that already have a clean recording, and never propose again what `failed` lists.
6. After each run: did what `--after` promised happen, was the prediction right? Tell the user both. If not, say so and correct your picture of the machine before the next proposal.

**Large steps** (`guide/tune.py lead claude --steps large`, the user's decision, never yours): on a single axis the real gain may rise by 60 % per step while the last recording was calm and the real bandwidth
stays below 65 % of the target, P1.037 may go straight to the measured value, P2.089 may double, up to 6 values change together because they are one knob. Near the target the step is 25 % again.

X and Y alone: get P1.037 to the measured inertia and the loops stiff, with reserve. XY: `error` in % of the goal counts, the best clean recording wins at the end.
`propose --back N --reason` returns to a clean recording. `propose --done --reason` ends the part: when the goal is met with reserve, or two or three proposals in a row bring less than about 5 %.
Don't use up rounds for nothing, each one costs the user a new homing. Rather stop with reserve than at the edge: cutting forces, a warm machine and wear are not in these recordings.
Vibration above 500 Hz can't be seen in the recordings; X has a notch at 546 Hz. A missing notch is a case for the user and ASDA-Soft, not for more gain.

The fixed rules instead: `guide/tune.py lead rules` hands over from the next part on, `new <name> --rules` starts a session with them. That makes a comparison possible.

**A round with a test run.** The user says "tune the axis" once. After that keep going by yourself: every evaluation is followed at once by the next plan, until GATE, STOP,
ANALYSIS or DONE needs the user. Don't ask "shall I go on?".

1. `guide/tune.py plan`. Show the user: old and new values, the explanation (finding, cause, why this parameter, what to see or hear afterwards) and what the parameters do, which axes move, the permitted area.
   For a step of the fixed rules or a revert you give the same four points yourself, in short. With it: table clear there, no tool in the spindle,
   E-stop in hand, LinuxCNC closed if values change.
2. Say what they do after the approval: start LinuxCNC (`tuning/run-xy.sh`), F1, F2, Home All, wait for "Recording ready", then start the loaded program (R). **You never start it.** While your step waits, `run-xy.sh` shows the program right at the start: so start the step before they start LinuxCNC. Homing is the first motion
   with new values, so the E-stop belongs in the hand then too.
3. Run the printed command `./guide/tune.py step guide/sessions/<name>/plans/NNN.json --write` as a Bash call of its own, nothing chained, **in the background**
   (`run_in_background`), because it waits for the user. The permission prompt is the approval. It records and evaluates by itself.
4. When it has ended: two or three lines with the key figures and what they mean. Then directly the next plan, with the line "Hat es gepfiffen oder gebrummt? Dann sag es
   jetzt, statt freizugeben." If yes: `guide/tune.py observe --noise yes` and plan again.

A plan without a run (setup, mode change) prints `./write_params.py --plan ... --write` instead; afterwards `guide/tune.py read`.

**The guard has switched the machine off** (oscillation, torque, following error): it is entered already, the next step takes the change back. Tell the
user which axis and why. After F2 or E-stop by the user because of noise or shaking: `guide/tune.py abort --reason "..."`. Stopped for another reason: plan again.

**Gains at 0 after the change to manual mode** are expected on this machine: `guide/tune.py read`, then `plan` puts the old values back in one step. The machine stays off until then.

**The writer refuses a value** (more than 25 % up, or 60 % in a session with large steps, out of its range): show its message. The user can enter the value in ASDA-Soft, then `guide/tune.py read`.

## Feed-forward instead of 2DOF, and switching between the two

- `guide/tune.py new <name> --mode feedforward`, only when the user asks for it, best after the 2DOF session is done and stored. It is a session of its own; 2DOF can't be switched on in it.
- Knobs there: P2.002 (share of feed-forward), P2.003 (its smoothing in ms), P2.026; P2.089 has no effect. The lag goes about with (1 - P2.002) / P2.000. P2.000, P2.002, P2.003 must be the same on all axes.
- Don't chase the lag. Judge by overshoot at the stop and by circles (`mean_um` > 0: too large). A simple model expects the best contour near 50 to 75 %, not at 100 %. That is unproven, so measure.
- The speed loop is the same with and without 2DOF: with P1.037, P2.004, P2.006 and the filters unchanged, the last `.dit` still holds.
- A finished session: `./sets.py save 2dof` or `./sets.py save feedforward`, commit `sets/`. Compare: `./sets.py compare 2dof feedforward`; explain contour errors first, lag last.
- Switch: LinuxCNC closed, `./write_params.py set NAME` (shows the differences, show them to the user), then the same with `--write` as a Bash call of its own. Then `guide/tune.py use <session>` and `read`.
  It is temporary: a power cycle brings back what was last saved with `save`. Never edit a set by hand. Say when Z isn't in a set.

## Z on its own

- A session for Z alone, best after XY is done: `guide/tune.py new z-1 --axis z --lag <lag of X from guide/tune.py status of the XY session> --motor 1.27:0.30e-4`.
  The lag of X is the target, because 3D surfaces need the same lag on X, Y and Z. Another target needs a new session.
- `--motor` = rated torque and rotor inertia: ECMA-C10604SS, 1.27 Nm, 0.30e-4 kg m2 with its brake (ASDA-A2 manual 11.2). Another motor on the axis: ask for its nameplate, never guess.
  Without `--motor` the inertia ratio isn't measured and P1.037 stays as it is.
- LinuxCNC is started with `tuning/run-z.sh`, not `run-xy.sh`; `run-xy.sh` refuses while a Z step waits. X and Y stand still where they are.
- Before each run: no tool in the spindle, nothing below it. The spindle hangs on this axis; the brake engages when the machine goes off, so a trip of the guard ends with a short jerk.
- LinuxCNC's own message after a trip says "X" also for Z, because the guard's first input is used. Believe `tune.py`.
- No System Analysis, no inertia estimation and no auto tuning in ASDA-Soft on Z: they move the motor on their own. So there is no margin from there: stay further away from the edge than on X.
- Up and down are measured separately. Different torque is the weight, not friction and not a fault. Different lag or overshoot up and down is worth a sentence.
- One turn of the screw is 5 mm (20 Hz at 100 mm/s). A wave with this length at every speed is mechanical, not a case for gains.
- Without 2DOF: P2.000, P2.002 and P2.003 like X and Y.
- DONE: `./write_params.py save z --write`, with the user's yes. A set takes Z in when it is saved after that and Z is in the same mode as X and Y.

## A on its own

- `guide/tune.py new a-1 --axis a --motor 2.39:1.13e-4` (ECMA-C10807ES, no brake). `--lag` only if A is to turn while X, Y or Z cut.
- **You do the whole loop yourself**, without asking between the rounds: `next`, `propose`, `plan`, then the command that `plan` prints,
  `./guide/tune.py auto guide/sessions/<name>/plans/NNN.json`. It writes the values, starts LinuxCNC, switches on, homes, runs the program, evaluates and closes LinuxCNC. About 2 minutes, so give the call
  10 minutes or run it in the background. One Bash call of its own. The user needs to be asked for only three things: gate `compared`, `auto --resume` and `save a`.
  - Claude Code must run in a terminal on the desktop of the mill's computer, LinuxCNC must be closed. Never close a LinuxCNC that somebody else has started; ask.
  - It refuses unless X, Y and Z are locked: joints 0 to 3 home where they stand and are held by limits of +-1 mm. Never change `tune-a.ini`, the guard or `auto_a.py` to get past a refusal.
    Locked axes are switched on and hold, the brake of Z opens.
  - Guard trips for torque, lag or oscillation are part of tuning: go on with `next`. After every other end (E-stop, F2, home switch not found, a locked axis moved, crash) it stays stopped. Tell the user what
    happened, find out why, and only when they agree run `./guide/tune.py auto --resume`.
  - Still tell the user after each round in one or two lines what changed and what came of it. Proposals keep their four texts. In these texts no `$`, backtick or backslash, otherwise the command asks.
  - Gate `large`: choose `run` yourself, the user's decision covers it.
  - Nobody listens. Whistling above 500 Hz isn't in the recording. So stay further from the edge than on X, and before `save a` have the user listen to one run with the final values.
  - `plan` says "Not automatic" with the reason: then the ordinary way with `step --write` and `tuning/run-a.sh`, where the user starts everything.
- The drive is an ASDA-A2: no 2DOF, so the session always works with feed-forward (P2.002, P2.003). P2.089, P2.094 and P2.049 are not used; P2.049 is a code there, no time.
- **First `read` on the real drive**: reading and writing the A2 over EtherCAT was never tried. Gate `compared` lists P1.037, P2.000, P2.002, P2.004, P2.006 and P2.025 for the comparison with
  ASDA-Soft. If one differs, stop.
- Units are degrees. What the metrics call `um` is 0.001 degrees, about 1 um at a radius of 57 mm.
- The whole time: no workpiece, jaws closed, everything free to turn, tool well clear, nobody at the chuck. Tune with the chuck that is normally used.
- The encoder sits on the motor, behind a 1:40 gearbox. Its play (up to 9 arc minutes by the catalogue, 0.13 mm at 50 mm radius) is larger than anything gains can improve. Say so and stop early.
- LinuxCNC's own message after a trip says "X" also for A.
- DONE: `./write_params.py save a --write`, with the user's yes. A is not part of a set.

## System Analysis screenshot (X only)

- Best is the `.dit` file (ASDA-Soft, save): `./analyze_dit.py FILE.dit --png curve.png` computes everything and prints the complete `guide/tune.py analysis` command; `--image` takes the user's
  screenshot or that curve. Files the user has sent lie in `tuning/analysis/`. Use its gain margin, not the one ASDA-Soft shows: on X it showed 17.56 dB at 33.98 Hz, where the phase isn't near -180 degrees.
  The `.txt` export is incomplete, ask for the `.dit`.
  If the script refuses a file with "Data Loss", ask for a new measurement. Don't use the screenshot of that run instead, its margins come from the same incomplete data.
  If it warns that the start of the high sweep is missing, phase margin and resonance are usable, the gain margin isn't.
- Only a screenshot: read off Gain Margin, Phase Margin, Gain Crossover Frequency, Phase Crossover Frequency, P2.004, P2.006 and P1.037 from the A-Line column, and
  peaks that stick out above 100 Hz (frequency and dB, by eye). Show what you read as a table and let the user confirm, then
  `guide/tune.py analysis x --image ... --gm ... --pm ... --fc ... --fp ... --shown P2.004=... P2.006=... P1.037=... --peak ...`.
- The analysis type must be `[1]: Speed Open-loop` with low frequency analysis on, otherwise ask for a new one.
- The tool refuses a picture whose parameters aren't the present ones. Don't bend them.
- The user can't or doesn't want to: `--skip "reason"`.
- Never ask for it, or for inertia estimation or auto tuning, on Y1 or Y2: ASDA-Soft drives one motor of the coupled gantry.

## Limits of the method

- All values come from the motor encoders. Belt stretch, backlash and screw error don't show. A measured part comes at the end.
- `sim.py` is a test bench for the software. Never quote its numbers as a forecast for the mill.
- An older `capture-*.csv`: skill `servo-analysis`.
