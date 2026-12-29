# Axes-only commissioning config

`grootec-axes.ini` (config root) + `lib/axes-only/axes-only.hal` + the unchanged `lib/axis.hal`.

Loads only motion, EtherCAT, the 5 servo joints, the home switches, the external E-stop and the
EtherCAT watchdog (via `groot_error`) and the wireless pendant. No spindle, air, tool setter, probe, Probe Basic.
GUI: stock AXIS. Separate parameter file `linuxcnc-axes.var`, so the real work offsets are untouched.

Before the first start, and once after the pendant was added:

    sudo halcompile --install components/groot_error.comp
    sudo halcompile --install components/whb_wheel.comp

Suggested order: `ethercat slaves` (16, PREOP) → start → E-stop test → machine on → jog each joint
a few mm at low speed → home joint by joint (Z/A first, then Y pair, then X) with a hand on E-stop.

## Pendant (XHC WHB04B-6)

Wiring: `pendant.hal`. **It is a radio device and does not replace the wired E-stop.**

Before homing the wheel moves nothing. After homing it always moves Y1 and Y2 together.

| Key | Function |
|---|---|
| RESET | machine off and locked. Press again to release, then switch on in AXIS |
| STOP | aborts homing, program and jog |
| START/PAUSE | runs, pauses and resumes the program loaded in AXIS |
| M-HOME | homes **all** axes at once: Z and A, then Y1+Y2, then X |
| STEP | 0.001 / 0.01 / 0.1 / 1 mm per click |
| Continuous | 2 to 100 % of 0.75 mm per click |
| FEED+ / FEED- | feed override, 5 % per press |
| Macro-10 | display: machine or work coordinates |

All other keys do nothing here (spindle, Safe-Z, W-HOME, Probe-Z, macros).

- After the start and after the LEAD position the wheel does not jog. Press STEP or Continuous. The first click
  after that is dropped on purpose, see `components/whb_wheel.comp`.
- Y is limited to 75 mm/s (4.5 m/min) for wheel, AXIS and G-code until it is tuned: last `setp` in `pendant.hal`.
  Homing speed is not affected.
- If the battery dies while RESET is active, the lock stays. Restart LinuxCNC.

First test: "Receiver found" in the side panel is green. With the wheel off, press RESET with the machine on: it must
switch off. Then M-HOME with a hand on the wired E-stop, STOP during the Z move. Then STEP 0.01 on X.

"Receiver found" stays gray: check `lsusb | grep 10ce:eb93`. If the receiver is listed, the udev rule is missing
(`99-xhc-whb04b-6.rules`, part of the linuxcnc-uspace package).
