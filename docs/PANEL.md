# Siemens panel next to the WHB pendant

State: Dec 25, 2026. Built and tested in the simulation, together with a PANEL page in Probe Basic. **Nothing was tried on
the panel or the mill.** Key numbers, switch codes, wheel counts and the order of the potentiometers come from the schematic and
the firmware: do section 8 first.

Needed once on the mill, otherwise `grootec.ini` does not start:

    sudo halcompile --install components/panel_mux.comp
    sudo halcompile --install components/mql.comp

| File | Content |
|---|---|
| `components/panel_mux.comp` | everything that decides: keys, wheel, switches, takeover, messages, LEDs |
| `lib/panel.hal` | wiring between EasyCAT, `panel_mux` and LinuxCNC |
| `lib/pendant_whb.hal` | pendant side |
| `user_tabs/panel`, `lib/panel_postgui.hal` | PANEL page |
| `[PANEL]` in `grootec.ini` | wheel counts and direction, potentiometers, increments, jog speeds |
| `components/test_panel_mux.py`, `sim/test_panel.py` | tests without and with LinuxCNC |

`grootec-axes.ini` is unchanged, there the panel does nothing.

Panel: Siemens 6FC5103-0AD03-0AA0 (machine control panel of a SINUMERIK 840C), connected through the
[EtherCAT-CNC-HMI](https://github.com/GuiHue/EtherCAT-CNC-HMI) boards. In `lib/ethercat-conf.xml` it is slave 15,
`EasyCAT`, so the pins are `lcec.0.EasyCAT.*`. The entry is already complete, also on this branch.

## 1. Signal rules

| Rule | Source |
|---|---|
| `in-N` = signal `E(N-1)` of the schematic and of [Signale.png](https://github.com/Watze85/TWSSIO_V1.0_840C/blob/main/Bilder/Signale.png), which count from 0 | firmware `shiftIn()`, schematic sheets 3 to 6 |
| `out-N` = the LED above the key on `in-N`. No LED on 13 and 45 | same, `shiftOut()` |
| **Inputs are inverted: idle = 1, pressed = 0** (10k pull-ups to +5 V, the key pulls to GND) | schematic sheet 3, `-not` pins in the Smart Serial example |
| The generic lcec driver has no `-not` pins, so the inversion is done in `panel_mux` | `lib/ethercat-conf.xml` |

**Consequence of the inversion:** before the bus is up all inputs read 0, which means "every key pressed", START included.
See section 5.

## 2. Key map

Position is row / column within the block, from the top left.

### Left block (Siemens symbols)

| Pos | Pin | Symbol | Siemens name | Meaning at Siemens | On groot |
|---|---|---|---|---|---|
| 1/1 | in-1 | zigzag above a wave | JOG | manual mode | manual mode, +/- keys move while held |
| 1/2 | in-2 | arrow back onto a contour | REPOS | return to the contour after an interruption | no equivalent in LinuxCNC 2.9, shows a message (4.6) |
| 1/3 | in-3 | arrow onto a reference mark | REF POINT | approach the reference point | no function, shows a message (4.6). Homing is on HOME (in-41) |
| 2/1 | in-4 | diamond with a dot in the program frame | TEACH IN | store positions as a program | no function, shows a message (4.6) |
| 2/2 | in-5 | arrow to a stop, `[.]` | INC VAR | increment of any size | increment from the INI, for example 0.05 mm |
| 2/3 | in-6 | arrow to a stop, 1 | INC 1 | 1 increment | 0.001 mm |
| 3/1 | in-7 | hand in the program frame | MDA | run single typed blocks | MDI mode |
| 3/2 | in-8 | 10 | INC 10 | 10 increments | 0.01 mm |
| 3/3 | in-9 | 100 | INC 100 | 100 increments | 0.1 mm |
| 4/1 | in-10 | arrow into the program frame | AUTO | run a program | auto mode |
| 4/2 | in-11 | 1000 | INC 1000 | 1000 increments | 1 mm |
| 4/3 | in-12 | 10000 | INC 10000 | 10000 increments | 10 mm, **+/- keys only, never the wheel** |
| 5/0 | in-13 | red, `//` (worn off) | RESET | abort the program, clear messages | `halui.program.stop`, ends program and MDI |
| 5/1 | in-14 | arrow into a box in the frame | SINGLE BLOCK | one block per START | single step on/off |
| 5/2 | in-15 | red, triangle in a circle | NC STOP | stop, can be continued | `halui.program.pause` |
| 5/3 | in-16 | green, line in a diamond | NC START | start or continue | run or resume |

The meanings are from the Siemens
[operator's guide](https://support.industry.siemens.com/cs/attachments/107178737/840C_BA_OEM_0797_en.pdf), section 2.2.4.
"1 increment = 0.001 mm" is the usual Siemens metric setting.

### Middle block (Guido's labels)

| Pin | Label | What exists in the config |
|---|---|---|
| in-17 | MEASURE TOOL | `tool_touch_off.ngc`, with `[LASER]RELEASED = 1` the laser, docs/LASER.md |
| in-18 | RELEASE TOOL | drawbar, only through the lock in `lib/atc.hal`. The key at the panel acts at once, on the screen it has to be held for 1 s, so a tool does not drop by accident |
| in-19 | M6 | shows a message: it would need a tool number from somewhere |
| in-20, in-21, in-22 | STORE TOOL, GET TOOL, OPEN TC | belonged to the carousel. **No function, shows a message** (4.6) |
| in-23, in-24 | AIR, MQL | mist / flood on and off, `mql.comp` |
| in-25 | VAC | vacuum on and off, same output as M171 / M172 |
| in-26, in-28 | PRE - / PRE + | base value of the pre-flow (4.7), `prime-time` |
| in-27 | blank | shows a message |
| in-29, in-31 | VOL - / VOL + | base value of the volume (4.7), `volume-manual` |
| in-30 | FAST PUMP | fills the hose while held, like FILL HOSE on the MQL page |

### Right block

| Pin | Label | What exists in the config |
|---|---|---|
| in-32, in-33, in-34 | X, Y, Z | axis for the panel wheel and the +/- keys |
| in-35 | blank, below X | axis A |
| in-36 | ZERO | `G10 L20 P0` for the selected axis |
| in-37 | PROBE Z | shows a message: the macro is missing, also on the pendant |
| in-38 | POS TC | `go_to_mtc.ngc` |
| in-39 | POS MHOME | `go_to_home.ngc` |
| in-40 | SAFE Z | `G53 G0 Z0` |
| in-41 | HOME | `halui.home-all` |
| in-42 | blank | shows a message |
| in-43 | MACHINE ON | first press after an E-stop resets it, the next one switches on |
| in-44, in-46 | - / + | direction |
| in-45 | wave | rapid traverse: together with - or + |

### Right side

| Pin | Element |
|---|---|
| in-47 / in-48 | spindle stop / start |
| in-49 / in-50 | feed stop / start |
| in-51, in-52, in-53, in-54 | key switch: left (1), top (2), right (3), bottom (0). Locks nothing |
| in-55 to in-58 | spindle override switch |
| in-59 to in-63 | feed override switch |
| in-64 | terminal for the E-stop button of the original panel. Not a safety input |
| enc1 | wheel. Counts per click and direction must be measured (expected: 2 per click) |
| analog1 / analog2 | MQL potentiometers Volume and PreFlow, 0 to 1. Which is which must be measured |

`out-57` to `out-64` are commented out in the XML (pin limit of lcec). They are the free outputs on terminal block 2.
That may be why the lights in `TODO.md` do not work, if they are wired there.

## 3. Override switches

The linked repository ships the decoders only as compiled `.so` files, without source. They are tied to the LinuxCNC build
they were made with, so they should not be installed on the mill. The tables below were read from the machine code.
Every step changes exactly one bit (Gray code) and the values match the printed scale and the 23 / 16 positions in the
Siemens guide.

Bits are given **after inversion**, lowest pin first.

Feed, `in-59 in-60 in-61 in-62 in-63`:

| Code | % | Code | % | Code | % | Code | % |
|---|---|---|---|---|---|---|---|
| 01101 | 0 | 11100 | 10 | 01011 | 70 | 00010 | 100 |
| 01111 | 1 | 11000 | 20 | 01001 | 75 | 10010 | 105 |
| 01110 | 2 | 11001 | 30 | 01000 | 80 | 10011 | 110 |
| 11110 | 4 | 11011 | 40 | 00000 | 85 | 10001 | 115 |
| 11111 | 6 | 11010 | 50 | 00001 | 90 | 10000 | 120 |
| 11101 | 8 | 01010 | 60 | 00011 | 95 | | |

Spindle, `in-55 in-56 in-57 in-58`:

| Code | % | Code | % | Code | % |
|---|---|---|---|---|---|
| 0001 | 50 | 1001 | 75 | 1110 | 100 |
| 0011 | 55 | 1000 | 80 | 0110 | 105 |
| 0010 | 60 | 1100 | 85 | 0111 | 110 |
| 1010 | 65 | 1101 | 90 | 0101 | 115 |
| 1011 | 70 | 1111 | 95 | 0100 | 120 |

Two traps:

- Feed code `00000` is a valid position (85 %). A pulled ribbon cable also reads `00000`. So the code alone cannot tell
  "85 %" from "not connected".
- Spindle has 15 codes for 16 positions. `0000` is not in the table: keep the last value.

A code counts only after it was stable for 50 ms.

## 4. Two devices, no jumps

One realtime component, `panel_mux`, sits between both devices and LinuxCNC. Nothing else writes to the jog and
override pins. The decoders are part of it.

    WHB wheel  -> whb_wheel -\
    panel wheel, +/- keys  ---> panel_mux --> axis.L.jog-counts (smoothed by ilowpass)
    WHB keys, switches, GUI --> panel_mux --> halui.feed-override.counts, halui.spindle.0.override.counts
    WHB keys, panel keys   ---> or.program-* (in1 / in0, already there) --> halui.program.*

### 4.1 Every device keeps its own settings

The pendant has its axis and step size, the panel has its own axis key and INC key. Changing one never changes the other.
The panel LEDs show the panel's selection. For the same reason `siemens_jog` from the linked repository is not used: it
works through `halui.axis.selected`, which the pendant also changes.

### 4.2 Wheels: pass on distance, not position

- Per servo cycle only the **new** clicks of a wheel count. Each click is multiplied by the step size of its device at that
  moment and added to one common counter with a fixed `axis.L.jog-scale` of 0.0001 mm. A new step size or axis therefore
  acts on future clicks only.
- Whoever turns first owns the motion, for all axes. The clicks of the other device are **dropped, not stored**, until the
  owner has been still for 0.5 s and the axes have stopped.
- Clicks in the wrong mode, before homing or during a program are dropped as well.
- `jog-vel-mode` stays 1: the axis stops when the wheel stops.
- The wheel is limited to 1 mm per click. With INC 10000 selected it does not move.

### 4.3 Direction keys

- JOG: moves while the key is held. INC: one increment per press. The rapid key raises the speed while held.
- A direction key owns the motion like a wheel. If the pendant is moving, the press is ignored and has to be repeated.
- LinuxCNC does not apply the feed override to jogging in teleop mode (`emc/motion/axis.c`). The component multiplies the jog
  speed with the feed override itself, with the rapid key held with the rapid override, so 0 % also stops the keys.
- The motion is made in realtime as wheel counts, not through `halui.axis.L.plus`. A hanging halui or GUI cannot keep an
  axis moving.
- The jog buttons of Probe Basic do not go through the component. LinuxCNC takes one source per axis at a time.

### 4.4 Program keys

- START, STOP and RESET work from both devices at any time, through the existing `or.program-*` gates (`lib/console.hal`,
  PR 23).
- START from the panel acts only in AUTO, and never while an axis is being jogged.
- SPINDLE STOP during a program pauses it, waits until the axes stand still and then stops the spindle, because LinuxCNC
  refuses the stop in a running program. It is repeated until the spindle is off, for 10 s at most.
- After that no device can continue the program before the spindle turns again.
- FEED STOP holds the feed until FEED START, also in a program, together with the spindle lock.
- After a STOP, START on either device continues.

### 4.5 Overrides: soft takeover

A switch has a fixed position, the pendant keys and the GUI slider do not. Example: the pendant sets 60 %, the switch
stands at 100 %. One notch up must not turn 60 into 105 %.

| Case | Reaction |
|---|---|
| Switch and value agree | the switch acts directly |
| Value was changed elsewhere | the switch is released. It takes over again when it reaches or passes the current value |
| Feed switch turned down to a value below the current one | acts at once. **Feed can always be reduced at the switch** |
| Feed switch at 0 % | acts at once |
| Spindle | takes over only at the current value, in both directions, because a sudden drop in speed can break a tool |
| Start, machine off | value follows the switch |
| Rapids | the feed switch also limits rapids, at most 100 %, with the same rules as for feed |

- Feed and rapid are followed separately. If the rapid slider in Probe Basic stands at 25 %, turning the feed switch up
  does not raise it before the switch has reached 25 %.

- The value can thus never rise by more than one notch at a time.
- Changes are ramped (feed at most 100 %/s up, spindle 20 %/s; feed down without a ramp).
- LED of the feed and spindle start key blinks while its switch is released.
- `MAX_FEED_OVERRIDE` and `MAX_SPINDLE_OVERRIDE` go from 2.0 to 1.2. Otherwise the pendant could set 150 %, which the
  spindle switch can never reach to take over.
- halui sends a new override only when `counts` changes. After a GUI change the same count would do nothing. So the component
  works relative to `halui.*-override.value` and checks the result, instead of `direct-value` as in the linked example.
- The override sliders of Probe Basic sent every value they showed back to LinuxCNC, rounded down: 65 % became 64 %. That looked
  like an operator at the screen. `custom_probebasic.py` stops it.
- The pendant's +/- keys go through the component too: `halui.feed-override.scale` is one pin for both.

### 4.6 Message for keys without a function

Keys without a function must not be silent. Pressing one shows a message such as "GET TOOL: no function on this machine",
in Probe Basic and in AXIS. This applies to STORE TOOL, GET TOOL, OPEN TC, and also to REPOS, TEACH IN and REF POINT.

`panel_mux` prints the text as a realtime error message, which LinuxCNC passes to Probe Basic and AXIS. It does not touch a
running program. It appears as an error, there is no lower level that reaches the screen.

### 4.7 MQL: potentiometers and keys

Decided by Guido: **the potentiometers are overrides, the keys set the base values.** So a knob and a key never set the same
number, and no takeover logic is needed.

| Control | Sets | Range (chosen by Claude) |
|---|---|---|
| VOL - / + | manual volume | 0 to 800 ml/h, 10 ml/h per press, repeats while held |
| Volume knob | override of the volume that counts at the moment, manual or program | 0 to 200 % |
| PRE - / + | pre-flow time | 0 to 10 s, 0.5 s per press |
| PreFlow knob | override of the pre-flow time | 0 to 200 % |

Chosen by Claude, easy to change:

- The middle of a knob is 100 %, with a dead zone of 5 % of the travel to each side, so 100 % can be found without looking.
- VOL -/+ changes only the manual volume. The volume in the program (`M88 P`, `M67 E3`) is corrected with the knob.
- The amount during pre-flow stays fixed (`VOLUME_PRIME`). The time is taken when the fluid starts, turning the knob during
  the pre-flow changes the next one only.
- FILL HOSE and the calibration run ignore both knobs.
- The keys change the values on the MQL page, which also stores them. There is only one value, the page and the keys both
  show and change it.
- The override on the MQL page becomes a display. Until the panel has reported once it is 100 %, after a loss of the panel
  the last value stays.

Changes in `components/mql.comp` for this:

- `override-factor` also acts on the manual volume, `prime-factor` is new.
- The pre-flow starts with the request (M8, M88), not when the knob leaves 0 %. Otherwise every pass through 0 would squirt.
- **0 % on the Volume knob shows a message** when fluid is requested. Volume 0 means "no fluid wanted" to `mql.comp`, so there
  is no pump fault and no pause, and the tool cuts dry. The knob still goes down to 0, to switch the fluid off on purpose.

The knobs are filtered (100 ms) and small changes under 1 % are ignored, so the pump speed does not flutter. A broken wire at a
potentiometer cannot be told from a real position.

### 4.8 PANEL page in Probe Basic

The page draws the panel with the state `panel_mux` sees: pressed keys (blue frame), LEDs, both override switches, key switch,
wheel, potentiometers. A key lights up no matter whether it is pressed at the machine or on the screen.

- All 50 keys can be pressed on the screen, several at once on a touch screen. They run through the same logic and locks as the
  real ones. They also work while the panel itself is missing.
- Switches, key switch, wheel and potentiometers are only shown.
- In the dials the white pointer is the switch and the coloured mark is the override LinuxCNC uses. Orange: the switch is
  released, and the text below says where to turn it.
- **A direction key on the screen cannot get stuck.** The page has to send a sign of life every 0.1 s. If it stays away for
  0.3 s, `panel_mux` releases all screen keys, and none acts again before it was released. A finger that slides off its key,
  another page or a window in front release it too. After 5 s a held direction key stops in any case.

## 5. Faults that must not move anything

| Fault | Effect without protection | Protection |
|---|---|---|
| Bus not up yet | all inputs 0 = all keys pressed, START too | keys count only with `slave-oper`, after 200 ms, and only after each key was seen released |
| Bus lost while a direction key is held | last value stays, axis keeps moving | `slave-oper` low releases all keys at once |
| Panel restarts | firmware counts the wheel from 0 again: one large jump | take a new reference after every loss, drop implausible steps |
| Ribbon cable off | no key works, feed reads 85 % | the key switch must show exactly one position, otherwise hold the override. The switch has no other use |
| GUI hangs while a screen key is held | axis keeps moving | sign of life, see 4.8 |
| Several keys at once | unclear request | more than 3 keys: ignore all except RESET and STOP |

Neither the panel nor the pendant replaces the wired E-stop. The spindle keys only request, the locks in `lib/spindle.hal`
and `lib/atc.hal` stay as they are.

## 6. Limits and findings in LinuxCNC 2.9.10

- **Jogging during a paused program does not work.** LinuxCNC refuses to leave AUTO while the interpreter is not idle
  (`emctaskmain.cc`). So "both at any time" holds for overrides and START/STOP/RESET, while jogging is limited to the time
  when no program is active. That is also why REPOS has no use.
- **The pendant wheel can abort a running macro.** Each click in STEP or CONT requests manual mode. During a program
  LinuxCNC refuses that. During an MDI command (tool measurement, POS TC, SAFE Z) it accepts it and aborts the command.
  Read in the source. `panel_mux` passes the mode request on only while the interpreter is idle.
- **`motion.in-position` stays off** when a program is paused in the middle of a move. Standstill is read from
  `motion.current-vel` instead (found in the simulation).
- **halui sometimes misses a pulse of 0.1 s** (found in the simulation). All key pulses are 0.3 s long.
- **Feed override does not act on rapids.** Without the link from 4.5 a G0 still runs at 0 % on the switch.
  The switch therefore drives both overrides, as at Siemens.

## 7. Decided by Guido (Dec 25, 2026)

1. The feed switch also limits rapids. The link was removed in November 2022 (`archive/lib/post_console.hal`), the reason is
   not known.
2. STORE TOOL, GET TOOL and OPEN TC have no function and show a message.
3. The key switch locks nothing.
4. The blank key below X is the A axis.
5. MQL potentiometers are overrides, VOL -/+ and PRE -/+ set the base values.

## 8. First check on the panel

No motion needed, the machine stays off.

    halcmd show pin lcec.0.EasyCAT.in-

1. No key pressed: 1 to 50 are TRUE and exactly one of 51 to 54 is FALSE.
2. Press JOG, RESET, NC START, X, MACHINE ON one after the other: in-1, in-13, in-16, in-32, in-43 go FALSE.
3. Feed switch at 0 %: in-59 to in-63 read `T F F T F`. At 100 %: `T T T F T`.
4. Spindle switch at 100 %: in-55 to in-58 read `F F F T`.
5. Turn the wheel ten clicks clockwise: note `lcec.0.EasyCAT.enc1` before and after.
6. Turn Volume, then PreFlow, to the left stop, the middle and the right stop: note `lcec.0.EasyCAT.analog1` and `analog2`.

Then correct `[PANEL]` in `grootec.ini`: `COUNTS_PER_CLICK` = difference of enc1 divided by 10, `WHEEL_DIRECTION` = -1 if it
counted down, `VOLUME_KNOB` / `PREFLOW_KNOB` = number of the analog input, `..._REVERSE` = 1 if the value falls clockwise.

## 9. First start on the mill

1. Merge PR 23, PR 24 and this one, in that order. Install the components (top of this page).
2. Start `grootec.ini`, leave the machine off. Open the PANEL page and press every key: the right one must light up.
   Turn both switches through all positions, the page must show the same value as the printed scale.
3. Machine on, home. Step 0.01 mm: one click of each wheel on each axis, then change step and axis on both devices without
   turning. Nothing may move.
4. JOG with - and +, feed switch at a low value first. Then on the PANEL page.
5. Program in the air: feed switch, FEED STOP, NC STOP, START, SPINDLE STOP.

What the simulation cannot show: wiring, bouncing keys, the touch screen of the mill, and realtime behaviour.
