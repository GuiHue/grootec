# Laser tool sensor: macros for length and diameter

Written 2026-12-25 for the Balluff BGL001M fork light barrier, changed 2026-12-29 for the fork that lies in line with the tool
rack. **The sensor does not exist yet.** The macros ran only in the simulation (`sim/test_laser.py`), which plays a simple
model of beam, tool, housing and hood. As long as `[LASER]RELEASED = 0` they refuse to move and M6 keeps using
`tool_touch_off.ngc` as before.

The fork lies right of pocket 9 **under the hood of the rack**, open towards the front (Y-). The beam runs along X. The tool comes
from the front, crosses the beam towards Y+ and is lowered in Z.

## Way to the sensor

      rack (Y+)
      [1][2] ... [8][9][sensor]     Y 1236.6 beam, Y 1250 tools in the pockets
                          ^
                          |         up in Y at Z0, only with the hood open
                          |
    LANE_Y  ------------->+         Y 820: travel in X, wait for the hood

* `X` 661, `Y` 1236.6, `Z` -187 come from the 3D model. **Measure all three before `RELEASED = 1`.** Nothing measures `X`: a 62 mm
  tool has only 2 mm of air to the arms.
* `LANE_Y` 820: the hood swings only while the spindle axis is there or further in front. The bracket of the cable chain at the
  back of the portal reaches down into the way of the hood: 16 mm of air at Y 820, 6.5 mm at 830, none at 840 (3D model, without the
  chain). `HOOD_Y` is the limit for the lock in HAL, 1 mm behind the lane.
* `PAST` 13: the spindle axis goes at most 13 mm past the beam. From 3D model and limits: at 13 mm the nose of a short tool
  has 4.3 mm to the hood arm and the clamp plate, at 18 mm only 0.5 mm, at 23 mm it hits. The Y axis ends 17.4 mm behind the beam.
* Room of the spindle (92 mm, then 110 mm) over the beam, hood open, tools in all pockets: at least 4.3 mm up to `PAST`.
* The way back is the same, it ends on `LANE_Y`.

## Hood of the rack

The macros use the hood of the rack, the sensor has none of its own.

1. Up to Z0, straight out to `LANE_Y`. Is the hood open already, it stays open, also afterwards.
2. Otherwise command "open" and wait for "is open" **and** "ok" for up to `HOOD_TIME` seconds. No answer: abort, nothing drives in.
3. After the measurement, back on the lane, the hood is closed again if it was closed before.

`lib/laser.hal` holds the lock: "open" and "close" reach the rack only with Y homed and not behind `HOOD_Y`, and never both. So nothing can
close the hood while a tool is in the fork, and the hood stops when the portal comes closer. An abort during the
swing also stops it. After an aborted measurement it stays open, because a tool may still be in the fork: `o<laser_hood> call [0]`
goes up, out and closes it.

What the lock does **not** do: it does not keep the spindle away from a closed hood. That check belongs to the tool change
macros and to the axis limits, both do not exist yet.

**The beam only counts with the hood open.** A block on the hood arm may cover it while the hood is closed, or not. Macros
and light work both ways.

**Air is optional.** `BLOW_TIME = 0`: no macro switches the valve, the lying fork has no nozzle. A value above 0 blows
that many seconds at the fork and at the tool. There is no purge air in the macros at all.

## Macros

| Call | What it does |
|---|---|
| `o<laser_calibrate> call [80.00] [10.00]` | Finds the beam with a flat pin, length from the spindle nose and diameter known. |
| `o<laser_tool> call` | Length of the tool in the spindle, writes the tool table. Also used by M6 and the MEASURE TOOL key |
| `o<laser_diameter> call [0] [0]` | Diameter. First value: depth above the tip, 0 = automatic. Second: 1 = write to the tool table |
| `o<laser_engrave> call` | Length of a pointed tool with its correction. `laser_tool` goes here by itself for listed tools |
| `o<laser_engrave_learn> call [0]` | Learns the correction of the pointed tool after touching off. Value: thickness of a gauge |
| `o<laser_hood> call [0]` | Up, out to the lane, then close the hood (1 = open). Needed after an aborted measurement |
| `o<laser_ack> call` | Red light seen, back to green |

## Which tool is measured how

| Tool | Length | Diameter |
|---|---|---|
| 1 to 20 mm | in the middle, turning | from both sides |
| over 20 to 40 mm | in the middle, turning | from the front only, with a message |
| 0.3 to 1 mm | finds the axis from both sides first, then the tip. **Needs its length in the tool table, to about 3 mm** | not measured, tool table |
| over 40 to 62 mm | only the rim, 2 mm past the beam (`RIM`) | from the front only, with a message. Aborts 1 mm past the beam, so the table diameter must be right to about 1.5 mm |
| pointed, listed in `subroutines/laser_tool_type.ngc` | as thin tools, plus a correction | not measured |
| over 62 mm, or no diameter in the tool table | refused | refused |

**`laser_tool_type.ngc` is a list that has to be kept.** A new chamfer mill or engraving bit that is not in it is
measured like an end mill, reads too short and cuts too deep. Listed now, from the names in `tool.tbl`: T40 to
T48, T201, T202, T340, T341. T252 has round inserts, its lowest point is 5 mm inside the rim. T258 is locked
and has to be measured by hand: it is 60 mm wide outside, but its lowest edges are at 45 mm (table), 7.5 mm
inside the rim. To reach the beam with them the body would touch the housing.
M6 stops the program after changing to it. Touch off, enter the length and start with T258 in the spindle.

**One side is less accurate than two.** It relies on the calibrated beam position, and an error there (temperature,
bumped sensor) counts twice in the diameter. A message says when only one side was measured.

The table diameter decides whether a tool goes between the arms. It must be the largest outside diameter.

**The tool table may be out of date.** The macros use only two of its values. The diameter is used for every tool: too
small a value can send a cutter against the housing. The length is used only below 1 mm: if the tool is really longer
than the table says and misses the beam, it goes too deep. Check both with a caliper before the
first measurement of a tool.

## Pointed tools

The beam switches only when the point is about 0.1 mm wide. The tool reads too short and would cut too deep.

1. Set Z zero on a flat surface with a normal tool that was measured with the laser.
2. Change to the pointed tool. Without a known correction 0.6 mm is added, so it cuts too shallow at first.
3. Jog until the tip just touches the same surface.
4. `o<laser_engrave_learn> call [0]`. The correction is stored per tool number, from then on step 2 is enough.

After regrinding: `#[4100+40]=0` for T40, then measure and learn again. The correction stays the same only as
long as the tip does. The learned value is as good as the touch-off.

## Sequence

Checks without moving, Z0, out to the lane, hood open, along the lane, in front of the fork, air (optional), 300 rpm, beam free,
into the fork **with the sensor armed** (a tool that is too long breaks the beam before it touches anything), down until
the beam breaks, air at the tool (optional), medium approach, three slow approaches at 0.01 mm per turn, up, out to
the front, spindle off, back to the lane, hood as it was before. A move that finds no contact ends after a fixed
distance and aborts.

Thin tools are the only ones that can miss the beam: 0.3 mm are gone when the beam has moved by 0.3 mm. In the
simulation such a tool ran on past the beam. The search therefore ends 5 mm below the length in
the tool table, and without one the macro refuses.

**The spindle starts by itself, also after a manual tool change with M6.** Hands off after confirming the change.

## Found on the way

After an error in an MDI line `on_abort.ngc` left G59.3 active, so the position display showed machine coordinates
and not the work offset. The old `tool_touch_off.ngc` had the same problem. Fixed in `on_abort.ngc`.

## Light strip

| Light | Meaning |
|---|---|
| Green | beam free, the last measurement was good |
| Yellow (red + green) | measuring |
| Red | the last measurement failed: refused, aborted by the macro, by you, by the E-stop or by an error. Also always while the E-stop chain is open |
| Off | beam broken while the hood is open and nothing is measured: tool, dirt, cable. Or no supply |

`lib/laser.hal` decides about red, not the macro, because an aborted macro cannot switch anything. A macro sets
"measuring" as its first and clears it as its last step. If it is still set while nothing runs, the strip turns red
after 0.5 s and stays red until the next good measurement or `o<laser_ack> call`. If LinuxCNC itself stops, the
outputs drop and the strip is off. Red is a message, not a lock.

**The lying fork has no place for the strip yet**, that is open in the design. The macros do not need it, without the terminal nothing
is missing.

The strip is an RGB strip with common plus on a Beckhoff EL2088, which switches to minus. It is **not connected yet**:

1. Hang the EK1100 for it behind the last device, the EasyCAT board of the panel, on its free EtherCAT port. The
   existing devices then keep their `idx`. Add after the EasyCAT block in `lib/ethercat-conf.xml`:

       <slave idx="16" type="EK1100" name="EK1100-2"/>
       <slave idx="17" type="EL2088" name="DO2"/>

   More terminals on that coupler follow with 18, 19 and so on.
2. Raise `groot-error.ec-slaves` from 16 to 18 in `lib/estop.hal` and `lib/axes-only/axes-only.hal` (both use this file).
3. Remove the `#` at the end of `lib/laser.hal`. Terminal name and channels are only changed there.

Fit the terminals and change the files together: the count must match exactly, one device too few or too many keeps
the E-stop active.
From then on a dead cable or supply at this coupler also stops the mill.

The 24 V of coupler, terminal and strip must stay on during an E-stop, otherwise the strip goes dark instead of red.

## Signals

| Signal | Where | State |
|---|---|---|
| Beam broken | DI3 input 1 (`DI-CNC-tls`), light-on wiring: broken cable = beam broken | the present tool setter uses this input, the laser replaces it |
| Hood is open, is closed | DI1 input 7 and 8 (`DI-RACK-hood-is-open`, `-is-closed`) | **proposed, not wired**, same as in `lib/rack-chain/rack_chain.hal` |
| Hood ok | DI4 input 4 (`DI-RACK-hood-ok`), high = no error | **proposed, not wired** |
| Hood open, close | DO1 output 13 and 14, requested with `M64 P6` and `M64 P7` | **proposed, not wired**, behind the lock |
| Light red, green, blue | EL2088, channel 1 to 3 (blue unused) | **terminal not in the EtherCAT configuration yet**, end of `lib/laser.hal` |
| Air | DO1 output 6, `M64 P0` | as before, only with `BLOW_TIME` above 0 |

## Taking it into operation

1. Stop LinuxCNC, run `scripts/laser-parameters.py`. LinuxCNC keeps numbered parameters only if they are in
   `linuxcnc.var` already. The script leaves existing values alone.
2. Measure `X`, `Y` and `Z` and enter them in `[LASER]`. `Z` is the machine Z at which the spindle nose would be level with the
   beam: -187 = nose 275 mm above the table at Z0, beam at 88 mm. The longest tool, 120 mm, then has 67 mm of air. Calibration
   refuses more than 3 mm off in `Y` and `Z`.
3. Hood: first by hand with the portal at `LANE_Y`, look at the cable chain. Then with `o<laser_hood> call [1]` and `[0]`. Check in HAL:
   finger in the beam, hood open, hood closed, cable pulled off (no "ok" = the macro must abort).
4. Check that the spindle runs smoothly at 300 rpm. If not, change `RPM`; calibrate again after that.
   Drive the way to the sensor by hand first, hood open, without a tool, at Z0 and slowly. Then go down in Z beside
   pocket 9 and look at the room between nose, hood arm and the tool in pocket 9.
5. `RELEASED = 1`, a short flat pin, feed override does not work while measuring, so hand on the E-stop.
   `o<laser_calibrate>`.
6. Measure the pin ten times, clamped again each time, and compare. Only then trust it in M6.

Calibrate again when warm, after work on the sensor and after changing `RPM` or `RESOLUTION`.

## Not covered

* Accuracy on the machine. The simulation has no runout, backlash, oil or sensor delay.
* Ball mills over 15 mm: the full diameter is deeper than the 8 mm the fork allows.
* The holder: with `laser_diameter` the tool goes up to 8 mm below the beam, and the housing is 6 mm above it.
  The tool must stick out of the holder by more than 15 mm.
