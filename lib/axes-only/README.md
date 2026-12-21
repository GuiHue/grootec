# Axes-only commissioning config

`grootec-axes.ini` (config root) + `lib/axes-only/axes-only.hal` + the unchanged `lib/axis.hal`.

Loads only motion, EtherCAT, the 5 servo joints, the home switches, the external E-stop and the
EtherCAT watchdog (via `groot_error`). No spindle, air, tool setter, probe, pendant, Probe Basic.
GUI: stock AXIS. Separate parameter file `linuxcnc-axes.var`, so the real work offsets are untouched.

Before the first start: `sudo halcompile --install components/groot_error.comp` (or run the migration script).

Suggested order: `ethercat slaves` (16, PREOP) → start → E-stop test → machine on → jog each joint
a few mm at low speed → home joint by joint (Z/A first, then Y pair, then X) with a hand on E-stop.
