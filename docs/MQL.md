# MQL: air, fluid and dosing from G-code

State: prepared and tested in the simulation (`sim/test_mql.py`). Nothing has run on the machine yet. The pump
is locked (`[MQL]PUMP_RELEASED = 0`) until the motor data are entered.

## G-code

| Code | Effect |
|---|---|
| `M88 P80` | air and fluid, volume 80, the operator's override applies |
| `M88 P0` | air only |
| `M88` or `M8` | air and fluid at the manual volume of the MQL page |
| `M7` | air only |
| `M89` or `M9` | all off |
| `M67 E1 Q120` | new volume within a cut, switches together with the next move, no stop |

`M88` interrupts path blending for a moment, `M67 E1` does not. `M67 E1` only has an effect after `M88 P`.
A negative P aborts the program with a message; a value above `VOLUME_MAX` is limited to it.
Program end, abort and E-stop switch everything off. After that, the program volume is forgotten: a plain
`M8` uses the manual volume again.

Difference to the first version (GuiHue/kondor, M88/M89 with M178-M180): the volume goes through motion
(`motion.analog-out-01`, `motion.digital-out-05`) instead of `halcmd` in M-code scripts, so it is in step with
the program. FILL HOSE now also opens the fluid valve.

## Which volume counts

1. FILL HOSE held: `VOLUME_MAX`, also without a running program.
2. USE MANUAL VOLUME on the page: manual volume, even if the program says otherwise.
3. Program volume from `M88 P` or `M67 E1`, times the override (0 to 200 %).
4. Otherwise the manual volume, without override.

The result is limited to `VOLUME_MAX`. At each start of the fluid the pump runs for the priming time of the page
at `VOLUME_PRIME` at least, 0 s switches that off. AIR ONLY keeps the pump and fluid off while the program runs unchanged.
All of this is in `components/mql.comp`; the page only sets requests, and M88 works without a GUI.

## Fusion post processor

`post/mql.cps` is a block, not a complete post. Paste it at the end of a copy of the LinuxCNC post.
Flood and Mist give `M88 P..`, Air gives `M88 P0`, Disabled gives `M89`. The volume is a property of the
operation, 0 means the default volume of the post. Fusion shows operation properties only when the setup has a
machine definition that uses the post. Checked with `node post/test_mql.js`, not in Fusion.

## Pump drive

EtherCAT slave 7 is a **Beckhoff EL7031**: 24 V, 1.5 A maximum per phase, 1/64 microstep. (An EL7041 is not on
the bus.) It is set up in `lib/ethercat-conf.xml` as a generic slave in velocity mode. The lcec driver for the
EL7031 only offers position mode and does not export the counter, so the pump could run to its old position
after a restart.

| Object | Meaning | Default of the terminal | Set here |
|---|---|---|---|
| 8010:01 | maximal current | 1500 mA | **missing**, type plate |
| 8010:02 | reduced current at standstill | 500 mA | **missing**, about half of the above |
| 8010:03 | supply voltage | 24000 mV | 24000 mV |
| 8010:04 | coil resistance, 0.01 Ohm | 100 | **missing**, data sheet or measured |
| 8010:06 | full steps per revolution | 200 | 200, assumed (1.8 deg) |
| 8012:01 | operation mode | automatic | 1, direct velocity |
| 8012:05 | speed range | 1 | 1, 2000 full steps/s = 10 rev/s |

Source: Beckhoff [CoE parameters](https://infosys.beckhoff.com/content/1033/el70x1/2279537931.html) and
[process data](https://infosys.beckhoff.com/content/1033/el70x1/2327893387.html).

The tuning configs (`tuning/ethercat-tuning.xml`) still use the old EL7031 driver in position mode. Every start
of `grootec.ini` or `grootec-axes.ini` writes the mode again.

## Commissioning

`lib/ethercat-conf.xml` is also used by `grootec-axes.ini`, so an error in slave 7 stops the axes too. Do this
when no other work on the axes is running.

1. `sudo halcompile --install components/mql.comp`. Without it `grootec.ini` does not start.
2. Start with `PUMP_RELEASED = 0`. All 16 slaves must reach OP (`ethercat slaves`).
3. Test air: `M7`, then `M9`. The page shows PUMP LOCKED, `M8` gives air only.
4. Enter the motor data in the commented lines of slave 7 (little endian, two bytes: 1000 mA = `E8 03`) and
   remove the comment marks. Restart, then compare with `ethercat upload -p 7 -t uint16 0x8010 1`.
5. Set `PUMP_RELEASED = 1`. Hose end in a cup, hold FILL HOSE. Wrong direction: `DIRECTION = -1`.
6. Motor hot after 10 minutes or losing steps: check current and resistance first, then `ACCEL`.
7. Calibrate: run `M88 P100` for some minutes into a cup on a scale. With the wanted unit per hour,
   `REV_PER_VOLUME` new = old x wanted / measured.

## Open questions

- Motor: phase current, coil resistance, step angle.
- Does DO1.0 (`DO-CNC-flood`) switch a fluid valve? If there is none, the output does nothing.
- Unit of the volume. The old numbers (0 to 175, 0.01 rev/s each) have none; after calibration ml/h is possible.
- Should a pump fault stop the program? Now there is a message and the air stays on.
