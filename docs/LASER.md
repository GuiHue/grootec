# Laser tool sensor: macros for length and diameter

Written 2026-12-25 for the Balluff BGL001M fork light barrier. **The sensor does not exist yet.** The macros ran
only in the simulation (`sim/test_laser.py`), which plays a simple model of beam, tool and housing. As long as
`[LASER]RELEASED = 0` they refuse to move and M6 keeps using `tool_touch_off.ngc` as before.

The fork stands upright, open at the top. The beam runs along X, the tool enters along Y and is lowered in Z.

## Macros

| Call | What it does |
|---|---|
| `o<laser_calibrate> call [80.00] [10.00]` | Finds the beam with a flat pin, length from the spindle nose and diameter known |
| `o<laser_tool> call` | Length of the tool in the spindle, writes the tool table. Also used by M6 and the MEASURE TOOL key |
| `o<laser_diameter> call [0] [0]` | Diameter. First value: depth above the tip, 0 = automatic. Second: 1 = write to the tool table |
| `o<laser_engrave> call` | Length of a pointed tool with its correction. `laser_tool` goes here by itself for listed tools |
| `o<laser_engrave_learn> call [0]` | Learns the correction of the pointed tool after touching off. Value: thickness of a gauge |
| `o<laser_hood> call [0]` | Up, then close the hood (1 = open). Needed after an aborted measurement |

## Which tool is measured how

| Tool | Length | Diameter |
|---|---|---|
| 1 to 40 mm | in the middle, turning | from both sides |
| 0.3 to 1 mm | finds the axis from both sides first, then the tip. **Needs its length in the tool table, to about 3 mm** | not measured, tool table |
| over 40 to 56 mm | only the rim, 2 mm past the beam (`RIM`) | from the entry side, needs a good calibration |
| pointed, listed in `subroutines/laser_tool_type.ngc` | as thin tools, plus a correction | not measured |
| over 56 mm, or no diameter in the tool table | refused | refused |

**`laser_tool_type.ngc` is a list that has to be kept.** A new chamfer mill or engraving bit that is not in it is
measured like an end mill, reads too short and cuts too deep. Listed now, from the names in `tool.tbl`: T40 to
T48, T201, T202, T340, T341. T252 has round inserts, its lowest point is 5 mm inside the rim. T258 is locked: its table diameter is
probably not the largest outside diameter.

The table diameter decides whether a tool goes between the arms. It must be the largest outside diameter.

## Pointed tools

The beam switches only when the point is about 0.1 mm wide. The tool reads too short and would cut too deep.

1. Set Z zero on a flat surface with a normal tool that was measured with the laser.
2. Change to the pointed tool. Without a known correction 0.6 mm is added, so it cuts too shallow at first.
3. Jog until the tip just touches the same surface.
4. `o<laser_engrave_learn> call [0]`. The correction is stored per tool number, from then on step 2 is enough.

After regrinding: `#[4100+40]=0` for T40, then measure and learn again. The correction stays the same only as
long as the tip does. The learned value is as good as the touch-off.

## Sequence

Checks without moving, Z0, around the sensor to the entry side, hood open, air, 300 rpm, beam free, along Y into
the fork **with the sensor armed** (a tool that is too long breaks the beam before it touches anything), down until
the beam breaks, air at the tool, medium approach, three slow approaches at 0.01 mm per turn, up, out along Y,
spindle off, hood closed. One length takes about 40 s. A move that finds no contact ends after a fixed distance and aborts. After an abort the
hood stays open, because a tool may still be in the fork.

Thin tools are the only ones that can miss the beam: 0.3 mm are gone when the beam has moved by 0.3 mm. In the
simulation such a tool ran down into the bottom of the fork. The search therefore ends 5 mm below the length in
the tool table, and without one the macro refuses.

**The spindle starts by itself, also after a manual tool change with M6.** Hands off after confirming the change.

## Found on the way

After an error in an MDI line `on_abort.ngc` left G59.3 active, so the position display showed machine coordinates
and not the work offset. The old `tool_touch_off.ngc` had the same problem. Fixed in `on_abort.ngc`.

## Signals

| Signal | Where | State |
|---|---|---|
| Beam broken | DI3 input 1 (`DI-CNC-tls`), light-on wiring: broken cable = beam broken | the present tool setter uses this input, the laser replaces it |
| Hood open | DI4 input 3 (`DI-LASER-hood-open`) | **proposed, not wired** |
| Hood valve | DO1 output 7, `M64 P6` | valve not fitted |
| Air | DO1 output 6, `M64 P0` | as before |

## Taking it into operation

1. Stop LinuxCNC, run `scripts/laser-parameters.py`. LinuxCNC keeps numbered parameters only if they are in
   `linuxcnc.var` already. The script leaves existing values alone.
2. Enter `X`, `Y`, `Z`, `X_CLEAR` and `ENTRY_SIDE` in `[LASER]`. `Z` is the machine Z at which the spindle nose
   would be level with the beam.
3. Check by hand on STATUS and in HAL: finger in the beam, hood open, hood closed, cable pulled off.
4. Check that the spindle runs smoothly at 300 rpm. If not, change `RPM`; calibrate again after that.
5. `RELEASED = 1`, a short pin, feed override does not work while measuring, so hand on the E-stop.
   `o<laser_calibrate>`.
6. Measure the pin ten times, clamped again each time, and compare. Only then trust it in M6.

Calibrate again when warm, after work on the sensor and after changing `RPM` or `RESOLUTION`.

## Not covered

* Accuracy on the machine. The simulation has no runout, backlash, oil or sensor delay.
* Ball mills over 15 mm: the full diameter is deeper than the 8 mm the fork allows.
* The holder: with `laser_diameter` the tool goes up to 8 mm below the beam, and the housing is 6 mm above it.
  The tool must stick out of the holder by more than 15 mm.
