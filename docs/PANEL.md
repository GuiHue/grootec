# Siemens panel next to the WHB pendant

State: Dec 25, 2026. Key map and concept, with Guido's decisions of Dec 25. Nothing is wired in HAL yet and nothing was tried on the panel.

Panel: Siemens 6FC5103-0AD03-0AA0 (machine control panel of a SINUMERIK 840C), connected through the
[EtherCAT-CNC-HMI](https://github.com/GuiHue/EtherCAT-CNC-HMI) boards. In `lib/ethercat-conf.xml` it is slave 15,
`EasyCAT`, so the pins are `lcec.0.EasyCAT.*`. The entry is already complete, also on this branch.

## 1. Signal rules

| Rule | Source |
|---|---|
| `in-N` = signal `E(N-1)` of the schematic and of [Signale.png](https://github.com/Watze85/TWSSIO_V1.0_840C/blob/main/Bilder/Signale.png), which count from 0 | firmware `shiftIn()`, schematic sheets 3 to 6 |
| `out-N` = the LED above the key on `in-N`. No LED on 13 and 45 | same, `shiftOut()` |
| **Inputs are inverted: idle = 1, pressed = 0** (10k pull-ups to +5 V, the key pulls to GND) | schematic sheet 3, `-not` pins in the Smart Serial example |
| The generic lcec driver has no `-not` pins, so the inversion has to be done in our component | `lib/ethercat-conf.xml` |

**Consequence of the inversion:** before the bus is up all inputs read 0, which means "every key pressed", START included.
See section 5.

## 2. Key map

Position is row / column within the block, from the top left.

### Left block (Siemens symbols)

| Pos | Pin | Symbol | Siemens name | Meaning at Siemens | Proposal for groot |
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
| 5/0 | in-13 | red, `//` (worn off) | RESET | abort the program, clear messages | `halui.program.stop` + `halui.abort` |
| 5/1 | in-14 | arrow into a box in the frame | SINGLE BLOCK | one block per START | single step on/off |
| 5/2 | in-15 | red, triangle in a circle | NC STOP | stop, can be continued | `halui.program.pause` |
| 5/3 | in-16 | green, line in a diamond | NC START | start or continue | run or resume |

The meanings are from the Siemens
[operator's guide](https://support.industry.siemens.com/cs/attachments/107178737/840C_BA_OEM_0797_en.pdf), section 2.2.4.
"1 increment = 0.001 mm" is the usual Siemens metric setting.

### Middle block (Guido's labels)

| Pin | Label | What exists in the config |
|---|---|---|
| in-17 | MEASURE TOOL | `tool_touch_off.ngc` |
| in-18 | RELEASE TOOL | drawbar, only through the lock in `lib/atc.hal` |
| in-19 | M6 | remapped M6, needs a tool number from somewhere |
| in-20, in-21, in-22 | STORE TOOL, GET TOOL, OPEN TC | belonged to the carousel. **No function, shows a message** (4.6) |
| in-23, in-24 | AIR, MQL | mist / flood, `mql.comp` (PR 24) |
| in-25 | VAC | M171 / M172 |
| in-26, in-28 | PRE - / PRE + | base value of the pre-flow (4.7), `prime-time` in PR 24 |
| in-27 | blank | |
| in-29, in-31 | VOL - / VOL + | base value of the volume (4.7), `volume-manual` in PR 24 |
| in-30 | FAST PUMP | priming the pump, PR 24 |

### Right block

| Pin | Label | What exists in the config |
|---|---|---|
| in-32, in-33, in-34 | X, Y, Z | axis for the panel wheel and the +/- keys |
| in-35 | blank, below X | axis A |
| in-36 | ZERO | `G10 L20 P0` for the selected axis |
| in-37 | PROBE Z | macro missing, also on the pendant |
| in-38 | POS TC | `go_to_mtc.ngc` |
| in-39 | POS MHOME | `go_to_home.ngc` |
| in-40 | SAFE Z | `G53 G0 Z0` |
| in-41 | HOME | `halui.home-all` |
| in-42 | blank | |
| in-43 | MACHINE ON | `halui.machine.on` |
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

One new realtime component, `panel_mux`, sits between both devices and LinuxCNC. Nothing else writes to the jog and
override pins. The decoders are part of it.

    WHB wheel  -> whb_wheel -\
    panel wheel, +/- keys  ---> panel_mux --> axis.L.jog-counts / jog-scale / jog-enable, halui.axis.L.plus/minus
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
  speed with the feed switch itself, so 0 % also stops the keys.

### 4.4 Program keys

- START, STOP and RESET work from both devices at any time, through the existing `or.program-*` gates (`lib/console.hal`,
  PR 23).
- START from the panel acts only in AUTO, and never while an axis is being jogged.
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
- Changes are ramped (feed 100 %/s up, spindle 20 %/s; feed down without a ramp).
- LED of the feed and spindle start key blinks while its switch is released.
- `MAX_FEED_OVERRIDE` and `MAX_SPINDLE_OVERRIDE` go from 2.0 to 1.2. Otherwise the pendant could set 150 %, which the
  spindle switch can never reach to take over.
- halui sends a new override only when `counts` changes. After a GUI change the same count would do nothing. So the component
  works relative to `halui.*-override.value` and checks the result, instead of `direct-value` as in the linked example.
- The pendant's +/- keys go through the component too: `halui.feed-override.scale` is one pin for both.

### 4.6 Message for keys without a function

Keys without a function must not be silent. Pressing one shows a message such as "GET TOOL: no function on this machine",
in Probe Basic and in AXIS. This applies to STORE TOOL, GET TOOL, OPEN TC, and also to REPOS, TEACH IN and REF POINT.

It uses the stock realtime component `message`: its text goes to the LinuxCNC error channel (`emc/motion/motion.c`), which
Probe Basic polls every 200 ms. No change to the GUI is needed, and unlike an MDI command it does not touch a running
program. Read in the source, not tried. It comes as an error message, the component has no other level.

### 4.7 MQL: potentiometers and keys

Decided by Guido: **the potentiometers are overrides, the keys set the base values.** So a knob and a key never set the same
number, and no takeover logic is needed.

| Control | Sets | Range (proposal) |
|---|---|---|
| VOL - / + | manual volume | 0 to 800 ml/h, 10 ml/h per press, repeats while held |
| Volume knob | override of the volume that counts at the moment, manual or program | 0 to 200 % |
| PRE - / + | pre-flow time | 0 to 10 s, 0.5 s per press |
| PreFlow knob | override of the pre-flow time | 0 to 200 % |

Proposed, not confirmed yet:

- The middle of a knob is 100 %, with a dead zone of 5 % of the travel to each side, so 100 % can be found without looking.
- VOL -/+ changes only the manual volume. The volume in the program (`M88 P`, `M67 E3`) is corrected with the knob.
- The amount during pre-flow stays fixed (`VOLUME_PRIME`). The time is taken when the fluid starts, turning the knob during
  the pre-flow changes the next one only.
- FILL HOSE and the calibration run ignore both knobs.
- The keys change the values on the MQL page, which also stores them. There is only one value, the page and the keys both
  show and change it.
- The override on the MQL page becomes a display. Until the panel has reported once it is 100 %, after a loss of the panel
  the last value stays.

Changes needed in PR 24 (`components/mql.comp`, MQL page), after its merge:

- `override-factor` acts on the program volume only today, it has to act on the manual volume too.
- There is no override for `prime-time` yet.
- **0 % on the Volume knob must not go unnoticed.** Volume 0 means "no fluid wanted" to `mql.comp`, so there is no pump fault
  and no pause, and the tool cuts dry. If fluid is requested and the knob alone makes it 0, show a message.
  Proposal, not confirmed by Guido: message only, the knob still goes down to 0 so the fluid can be switched off on purpose.
- Today each return from volume 0 counts as a new start and triggers the pre-flow. Start it on the request (M8, M88)
  instead, otherwise turning the knob through 0 squirts fluid at every pass.

The knobs are filtered (100 ms) and small changes under 1 % are ignored, so the pump speed does not flutter. A broken wire at a
potentiometer cannot be told from a real position.

## 5. Faults that must not move anything

| Fault | Effect without protection | Protection |
|---|---|---|
| Bus not up yet | all inputs 0 = all keys pressed, START too | keys count only with `slave-oper`, after 200 ms, and only after each key was seen released |
| Bus lost while a direction key is held | last value stays, axis keeps moving | `slave-oper` low releases all keys at once |
| Panel restarts | firmware counts the wheel from 0 again: one large jump | take a new reference after every loss, drop implausible steps |
| Ribbon cable off | no key works, feed reads 85 % | the key switch must show exactly one position, otherwise hold the override. The switch has no other use |
| Several keys at once | unclear request | more than 3 keys: ignore all except RESET and STOP |

Neither the panel nor the pendant replaces the wired E-stop. The spindle keys only request, the locks in `lib/spindle.hal`
and `lib/atc.hal` stay as they are.

## 6. Limits and findings in LinuxCNC 2.9.10

- **Jogging during a paused program does not work.** LinuxCNC refuses to leave AUTO while the interpreter is not idle
  (`emctaskmain.cc`). So "both at any time" holds for overrides and START/STOP/RESET, while jogging is limited to the time
  when no program is active. That is also why REPOS has no use.
- **The pendant wheel can abort a running macro.** Each click in STEP or CONT requests manual mode. During a program
  LinuxCNC refuses that. During an MDI command (tool measurement, POS TC, SAFE Z) it accepts it and aborts the command.
  Read in the source, not tried. Fix in the same step: pass the mode request on only while the interpreter is idle.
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

## 9. Order of work

1. Check on the panel (section 8).
2. Merge PR 23 and PR 24 first: both change the program gates, the feed hold and the MQL keys this needs. PR 24 also
   needs the changes from 4.7.
3. `panel_mux` with tests: random turns and presses on both devices, step size changes, bus loss, panel restart.
4. Wire wheel, axis keys, program keys and overrides. Test in the simulation, then on the mill.
5. Macro keys, messages, MQL keys and LEDs.
