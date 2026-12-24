# Probe Basic on groot: state, pages, gaps to the old config

Checked on 2026-12-24 against Probe Basic `8fc1c41`, QtPyVCP `e328b8c` and LinuxCNC 2.9.10, in the
simulation (`sim/`). **Nothing here has run on the machine.**

After pulling this, `groot_error` must be rebuilt once, otherwise `grootec.ini` does not start:

    sudo halcompile --install components/groot_error.comp

`grootec-axes.ini` and `tuning/` keep working with the old and the new build.

## Found and fixed

| Finding | Effect | Fix |
|---|---|---|
| `spindle.0.inhibit` is ignored under M49 / M51 P0 (`enables & spindle_inhibit` in LinuxCNC 2.9.10, `control.c`) | **The spindle started without a tool.** Reproduced in the simulation | Lock acts on enable and speed of the VFD, `lib/spindle.hal` |
| The lock only set the speed to 0, `spindle.0.on` stayed | Spindle starts by itself when a tool is clamped | Lock is stored until M5, a new M3 is needed |
| Feed went on when the spindle was locked | Tool pushed through the work | Feed hold while the spindle is commanded but locked |
| M130 opened the drawbar without a check | Drawbar opens on a turning spindle | Only accepted at standstill, refused requests are dropped, the program stops |
| Current Probe Basic has no built-in DRO, `USER_DROS_PATH` was missing | Position display empty | Path and `user_dro_display/xyza_dros` (upstream copy) added |
| `custom_config.yml` lost the `provider` line on Dec 21 | `custom_probebasic.py` was not used, two STATUS tabs | Line restored |
| Pendant start / pause / resume / stop went nowhere, "running" and "paused" had no source | Keys dead | `lib/console.hal`, `lib/pendant_whb.hal` |

The feed hold also applies to a dry run: a program with M3 and no tool in the spindle now stops at the
first move. Take M3 out or clamp a tool.

## Pages

* **STATUS** (`user_tabs/status_custom`): stop chain with the first cause of the last stop, spindle, axis
  drives with torque and alarm number, probe and tool setter, messages.
* **INFO** side page (`user_tabs/machine_sidebar`): the few states needed while a program runs. Probe Basic
  loads only one side page.
* The pages only display. Locks and trips stay in HAL.

Add a signal: one row in the page, one `net` line in `lib/postgui.hal`. Widgets are in `groot_widgets.py`.
QtPyVCP loads exactly one `POSTGUI_HALFILE`; further files must be sourced from `lib/postgui.hal`.

## Trips that are prepared but off

`[SAFETY]` in `grootec.ini`, both 0 as before. The page shows them as "TRIP OFF".

* `SPINDLE_TEMP_TRIP`: set to 1 once the NTC is repaired and compared with a thermometer. Limit is
  `[NTC]NTC_MAX_TEMP` (50 C). A broken wire counts as too hot.
* `AIR_TRIP`: set to 1 once the page shows OK with air and LOW without.

## Old config against today

| Function | State |
|---|---|
| Position display, timer, probe light, spindle speed, manual tool change dialog | connected, dialog not tested |
| Spindle load bar | back, 100 % = 7.5 A (was 5.5 A in the old file, the motor is rated 7.5 A) |
| Status page with E-stop, temperatures, sensors, drive alarms | back, extended |
| MQL page and dosing | prepared, pump locked until the motor data are known, see docs/MQL.md |
| Siemens panel: start, stop, pause, feed and rapid knobs, lights | **open**, keys not mapped |
| Tower lights | **open**, no output assigned |
| Pendant probe-Z | **open**, macro never existed |
| Carousel | left out on purpose |

Panel: the public drawing of the 840C panel numbers keys from 0 and puts the two rotary switches on 54-57
and 58-62. `EasyCAT.in-*` counts from 1, so they are probably `in-55` to `in-58` and `in-59` to `in-63`,
active low. Check with `halcmd show pin lcec.0.EasyCAT` while pressing.

## Still open for the spindle

The speed "from the drive" is object 0x6043, the speed the drive wants, not a measured one. After an E-stop
(STO) it can read 0 while the spindle is still coasting, and the drawbar would then be released too early.
This needs a decision: a fixed time after switching off, or a real speed signal.

## First start on the mill

1. Pull, rebuild `groot_error`, start `grootec.ini`, do not switch on. STATUS: every row must match reality.
2. Press E-stop, pendant reset, tool setter overtravel by hand. The rows and "last stop" must follow.
3. Standstill, STO active: clamp and release a tool, watch SPINDLE LOCK.
4. Drive enabled, no tool, hand on the E-stop: `M49`, `M3 S1000`. Nothing may turn. `M5`.
5. Tool in, `M3 S1000`, press the drawbar button and send `M130`: the drawbar must stay closed.
6. Only then the run-in.
