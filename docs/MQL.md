# MQL: air, fluid and dosing from G-code

State: prepared and tested in the simulation (`sim/test_mql.py`). Nothing has run on the machine yet. The pump
is released with conservative motor values. For the first start on the machine follow "Commissioning" below.

All volumes are in **ml/h**, true only after calibration.

## G-code

| Code | Effect |
|---|---|
| `M88 P80` | air and fluid, volume 80, the operator's override applies |
| `M88 P0` | air only |
| `M88` or `M8` | air and fluid at the manual volume of the MQL page |
| `M7` | air only |
| `M89` or `M9` | all off |
| `M67 E3 Q120` | new volume within a cut, switches together with the next move, no stop |

`M88` interrupts path blending for a moment, `M67 E3` does not. `M67 E3` only has an effect after `M88 P`.
A negative P aborts the program with a message; a value above `VOLUME_MAX` is limited to it.
Program end, abort and E-stop switch everything off. After that, the program volume is forgotten: a plain
`M8` uses the manual volume again.

Difference to the first version (GuiHue/kondor, M88/M89 with M178-M180): the volume goes through motion
(`motion.analog-out-03`, `motion.digital-out-05`) instead of `halcmd` in M-code scripts, so it is in step with
the program.

There is no fluid valve. The peristaltic pump closes the hose when it stands, so DO1 O1 (`DO-CNC-flood`) is free.
What is in the hose behind the pump can still be drawn out by the air: set the priming time on the page so that
fluid arrives at once.

## Which volume counts

1. FILL HOSE held: `VOLUME_MAX`, also without a running program.
2. USE MANUAL VOLUME on the page: manual volume, even if the program says otherwise.
3. Program volume from `M88 P` or `M67 E3`.
4. Otherwise the manual volume.

3 and 4 are multiplied with the override (0 to 200 %). It comes from the Volume knob of the Siemens panel, or from the slider on
the page as long as the panel has not reported. The PreFlow knob does the same with the priming time. VOL -/+ and PRE -/+ on the
panel change the manual volume and the priming time of the page (docs/PANEL.md, 4.7).

Pump speed = ml/h / 3600 / `ML_PER_REV`. The first version had numbers without a unit, 0 to 175, at 0.01 rev/s
each. At the assumed 0.127 ml/rev one old unit is 4.57 ml/h: flood 75 is 340, mist 25 is 115, the limit 175 is 800.

The result is limited to `VOLUME_MAX`. When fluid is requested the pump runs for the priming time of the page
at `VOLUME_PRIME` at least, 0 s switches that off. AIR ONLY keeps the pump and fluid off while the program runs unchanged.
All of this is in `components/mql.comp`; the page only sets requests, and M88 works without a GUI.

## When the pump fails

If a program wants fluid and the pump does not run (drive error, not ready, or locked) for 0.5 s, the
program is **paused**, with a message. Axes stop, spindle and air keep running. Fix it and resume, or resume at
once to go on without fluid; it does not pause again for the same failure. To run a program dry on purpose, also
with the locked pump, switch on AIR ONLY first. FILL HOSE never pauses.

The pause goes through `halui.program.pause`, joined with the pendant's pause key in `or.program-pause-mql`.

## Fusion post processor

`post/linuxcnc-groot-mql.patch` changes Guido's own post (`linuxcnc.cps`, "LinuxCNC Groot XYYZA", revision
44104). The post is Autodesk's and not in this repository. `patch --binary -p1 < linuxcnc-groot-mql.patch` applies it.

- "MQL Flood Level" and "MQL Mist Level" are in ml/h now, 340 and 115 (the old 75 and 25).
- New operation property "MQL volume" in ml/h, for flood and mist. 0 = the level of the post. Fusion shows
  operation properties only when the setup has a machine definition that uses the post.
- A new volume without a change of the coolant mode gives a new `M88 P`, without `M89` in between.
- Unchanged: air `M7`, suction `M171`/`M172`. "Flood and mist" and "through tool" give `M8`, the manual volume.

Programs posted before contain the old numbers and must be posted again: `M88 P75` now means 75 ml/h.
Checked with `node post/test_mql.js linuxcnc.cps`, not in Fusion.

## Calibration

CALIBRATE PUMP on the MQL page finds out what the pump delivers per revolution, so the tube size need not be
known. Needed once, and again after a new tube or another fluid.

1. FILL HOSE until fluid leaves the nozzle without bubbles. Air and MQL off.
2. Empty, weighed cup under the nozzle. START: the pump turns `CALIBRATE_TURNS` (200) times, 2 min 15 s, and
   stops. STOP ends it early, at least 20 turns are needed. The turns are counted in HAL, up to standstill.
3. Enter the weight of the fluid and its density. 1.0 g/ml is set, for SAMNOS AL
   ([data sheet](https://www.upload.sorotec.de/doku/manuals/TDB-SAMNOS%20AL-DE.pdf): about 1 g/cm3 at 20 C).
4. SAVE. `ml per revolution = weight / density / turns` is active at once and stored in
   `.vcp_persistent_data.pickle`. From then on `[MQL]ML_PER_REV` no longer counts, it is only the start value.

SAMNOS AL must not get cold: store above 10 C, below 3 C it flocculates for good (data sheet). The workshop
stays above 15 C (Guido).

It does not start while M7, M8 or a program is on, and stops when one of them starts. The turns are commanded
ones: a pump that loses steps gives a wrong result.

## Pump drive

EtherCAT slave 7 is a **Beckhoff EL7031**: 24 V, 1.5 A maximum per phase, 1/64 microstep. (An EL7041 is not on
the bus.) It is set up in `lib/ethercat-conf.xml` as a generic slave in velocity mode. The lcec driver for the
EL7031 only offers position mode and does not export the counter, so the pump could run to its old position
after a restart.

| Object | Meaning | Default of the terminal | Set here |
|---|---|---|---|
| 8010:01 | maximal current | 1500 mA | 800 mA, the motor takes 1200 mA at most |
| 8010:02 | reduced current at standstill | 500 mA | 400 mA |
| 8010:03 | supply voltage | 24000 mV | 24000 mV |
| 8010:04 | coil resistance, 0.01 Ohm | 100 | 160, assumed |
| 8010:06 | full steps per revolution | 200 | 200 (1.8 deg, KCM manual) |
| 8012:01 | operation mode | automatic | 1, direct velocity |
| 8012:05 | speed range | 1 | 1, 2000 full steps/s = 10 rev/s |

Pump: Kamoer KCM, two-phase stepper, 24 V, coils black + green and red + blue. The manual (A/4) gives no phase
current and no coil resistance. Guido decided on conservative values for a NEMA 17 of about 50 mm. A usual one, the
[17HS19-1684S1](https://www.omc-stepperonline.com/nema-17-bipolar-1-8deg-45ncm-64oz-in-1-68a-2-8v-42x42x48mm-4-wires-17hs19-1684s1),
has 1.68 A at 2.8 V, so 1.67 Ohm. Another data sheet Guido found (Dec 24) says 1.2 A max for this motor.

Peak or RMS: Beckhoff does not say it for 8010:01. The [description of the EL7031](https://infosys.beckhoff.com/content/1033/el70x1/2257866507.html)
calls its 1.5 A, the upper end of this setting, a "peak current per phase" with a sine shape, so most likely peak.
800 mA are then 566 mA RMS. Were it RMS after all, the peak would be 1131 mA. Both stay below 1.2 A.
Delivery at 300 rpm with water, from the manual:

| Tube | Inner x outer | ml/min | `ML_PER_REV` |
|---|---|---|---|
| 14# | 1.6 x 4.8 mm | 38 | 0.127 (start value) |
| 19# | 2.4 x 5.6 mm | 90 | 0.30 |
| 16# | 3.2 x 6.4 mm | 160 | 0.53 |

Source: Beckhoff [CoE parameters](https://infosys.beckhoff.com/content/1033/el70x1/2279537931.html) and
[process data](https://infosys.beckhoff.com/content/1033/el70x1/2327893387.html).

The tuning configs (`tuning/ethercat-tuning.xml`) still use the old EL7031 driver in position mode. Every start
of `grootec.ini` or `grootec-axes.ini` writes the mode again.

## Commissioning

`lib/ethercat-conf.xml` is also used by `grootec-axes.ini`, so an error in slave 7 stops the axes too. Do this
when no other work on the axes is running.

1. `sudo halcompile --install components/mql.comp`. Without it `grootec.ini` does not start.
2. Set `PUMP_RELEASED = 0` and start. All 16 slaves must reach OP (`ethercat slaves`).
3. Test air: `M7`, then `M9`. The page shows PUMP LOCKED, `M8` gives air only.
4. Compare the current with `ethercat upload -p 7 -t uint16 0x8010 1`, it must say 800.
5. Set `PUMP_RELEASED = 1` again. Hose end in a cup, hold FILL HOSE. Wrong direction: `DIRECTION = -1`.
6. Touch the motor after 10 minutes: warm is fine. If it loses steps (hums, stutters) and stays cool, raise
   8010:01 in steps of 100 mA, up to 1000 mA. 8010:02 is about half of it. Never above 1200 mA, the limit of the
   motor.
7. Calibrate, see above.
