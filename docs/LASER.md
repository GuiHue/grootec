# Laser tool sensor: macros for length and diameter

Written 2026-12-25 for the Balluff BGL001M fork light barrier. **The sensor does not exist yet.** The macros ran
only in the simulation (`sim/test_laser.py`), which plays a simple model of beam, tool and housing. As long as
`[LASER]RELEASED = 0` they refuse to move and M6 keeps using `tool_touch_off.ngc` as before.

The fork stands upright at the Y+ end beside the tool rack, open at the top. The beam runs along Y, the tool crosses
it in X and is lowered in Z. `BEAM_ALONG_Y = 0` turns this by 90 degrees (beam along X, tool crosses it in Y).

## Way to the sensor

    LANE_Y  ----------------------------->  travel in X only here or further in front, at Z0
                                    |
      rack (Y+)                     |  up in Y beside the sensor, on the ENTRY_SIDE
      [ ][ ][ ][ ]      sensor  <---+  into the fork in X, sensor armed

* `LANE_Y`: at least 81 mm in front of the rack (concept of the rack) and clear of sensor and hood.
* `ENTRY_SIDE`: -1 = enters from smaller X and moves towards X+. 1 = enters from larger X. It must be the side
  away from the rack. Set to 1, because the concept has the rack on the X- side.
* `SPACE_MIN`, `SPACE_MAX`: the spindle axis stays between these X beside the sensor. The macros cannot see the
  rack, they only keep to these two numbers. Allow for the largest width of the spindle, not only for the tool.
* Needed from the beam to the spindle axis: entry side half the diameter + 17 mm, other side half the diameter
  + 3 mm. For 60 mm that is 47 and 33 mm.
* The middle of the gap is 120.5 mm in front of the tools in the rack. The spindle (109 mm) then has 19.5 mm to the closed
  hood of the rack, at any height, so tools of any length can be measured from both sides. The macros move in Y only
  at Z0. **The hood of the rack must not swing while a tool is measured** (`laser-measuring` in `lib/laser.hal`). There is no
  interlock yet, because the rack has no outputs yet.
* `Y` must be right to 0.5 mm: a 60 mm tool has only 1.6 mm of air to the arms. Nothing measures it.
* The way back is the same, it ends on `LANE_Y`.

## Macros

| Call | What it does |
|---|---|
| `o<laser_calibrate> call [80.00] [10.00]` | Finds the beam with a flat pin, length from the spindle nose and diameter known. |
| `o<laser_tool> call` | Length of the tool in the spindle, writes the tool table. Also used by M6 and the MEASURE TOOL key |
| `o<laser_diameter> call [0] [0]` | Diameter. First value: depth above the tip, 0 = automatic. Second: 1 = write to the tool table |
| `o<laser_engrave> call` | Length of a pointed tool with its correction. `laser_tool` goes here by itself for listed tools |
| `o<laser_engrave_learn> call [0]` | Learns the correction of the pointed tool after touching off. Value: thickness of a gauge |
| `o<laser_hood> call [0]` | Up, then close the hood (1 = open). Needed after an aborted measurement |
| `o<laser_ack> call` | Red light seen, back to green |

## Which tool is measured how

| Tool | Length | Diameter |
|---|---|---|
| 1 to 40 mm | in the middle, turning | from both sides |
| 0.3 to 1 mm | finds the axis from both sides first, then the tip. **Needs its length in the tool table, to about 3 mm** | not measured, tool table |
| over 40 to 62 mm | only the rim, 2 mm past the beam (`RIM`) | from both sides, lifted over the housing in between. Too long to lift or without room in `SPACE_*`: from the entry side only, with a message. Aborts 1 mm past the beam, so the table diameter must be right to about 1.5 mm |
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
than the table says and misses the beam, it can reach the bottom of the fork. Check both with a caliper before the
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

Checks without moving, Z0, along the lane and beside the sensor, hood open, air, 300 rpm, beam free, sideways into
the fork **with the sensor armed** (a tool that is too long breaks the beam before it touches anything), down until
the beam breaks, air at the tool, medium approach, three slow approaches at 0.01 mm per turn, up, out
sideways, spindle off, hood closed, back to the lane. One length takes about 40 s. A move that finds no contact ends after a fixed distance and aborts. After an abort the
hood stays open, because a tool may still be in the fork.

Thin tools are the only ones that can miss the beam: 0.3 mm are gone when the beam has moved by 0.3 mm. In the
simulation such a tool ran down into the bottom of the fork. The search therefore ends 5 mm below the length in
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
| Off | beam broken while nothing is measured: tool, dirt, cable, or no supply |

`lib/laser.hal` decides about red, not the macro, because an aborted macro cannot switch anything. A macro sets
"measuring" as its first and clears it as its last step. If it is still set while nothing runs, the strip turns red
after 0.5 s and stays red until the next good measurement or `o<laser_ack> call`. If LinuxCNC itself stops, the
outputs drop and the strip is off. Red is a message, not a lock.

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
| Hood open | DI4 input 3 (`DI-LASER-hood-open`) | **proposed, not wired** |
| Hood valve | DO1 output 7, `M64 P6` | valve not fitted |
| Light red, green, blue | EL2088, channel 1 to 3 (blue unused) | **terminal not in the EtherCAT configuration yet**, end of `lib/laser.hal` |
| Air | DO1 output 6, `M64 P0` | as before |

## Taking it into operation

1. Stop LinuxCNC, run `scripts/laser-parameters.py`. LinuxCNC keeps numbered parameters only if they are in
   `linuxcnc.var` already. The script leaves existing values alone.
2. Enter `X`, `Y`, `Z`, `LANE_Y`, `SPACE_MIN` and `SPACE_MAX` in `[LASER]` and check `ENTRY_SIDE`. `Z` is the machine Z
   at which the spindle nose would be level with the beam. It also sets the longest tool, because at Z0 its tip must be
   above the beam. The -174 in the file is rough: nose 275 mm above the table at Z0, beam at 101 mm. The longest
   tool, 120 mm, then has 54 mm of air. Measure it exactly, calibration refuses more than 3 mm off.
3. Check by hand on STATUS and in HAL: finger in the beam, hood open, hood closed, cable pulled off.
4. Check that the spindle runs smoothly at 300 rpm. If not, change `RPM`; calibrate again after that.
   Drive the way to the sensor by hand first, without a tool, at Z0 and slowly.
5. `RELEASED = 1`, a short flat pin, feed override does not work while measuring, so hand on the E-stop.
   `o<laser_calibrate>`.
6. Measure the pin ten times, clamped again each time, and compare. Only then trust it in M6.

Calibrate again when warm, after work on the sensor and after changing `RPM` or `RESOLUTION`.

## Not covered

* Accuracy on the machine. The simulation has no runout, backlash, oil or sensor delay.
* Ball mills over 15 mm: the full diameter is deeper than the 8 mm the fork allows.
* The holder: with `laser_diameter` the tool goes up to 8 mm below the beam, and the housing is 6 mm above it.
  The tool must stick out of the holder by more than 15 mm.
