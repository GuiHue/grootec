# Simulation: the groot config without the machine

`sim/run.sh` starts `grootec.ini` with the real Probe Basic on a development computer. A small module
(`lcec_sim.c`) replaces the EtherCAT driver: axes follow their command, home switches close at the end of
travel, the spindle ramps, the drawbar sensor follows the valve.

**Never use it on the mill.** `run.sh` stops if it finds the real driver. The module is called `lcec_sim`,
so it cannot overwrite the real `lcec`.

Needs LinuxCNC 2.9, QtPyVCP and Probe Basic. The script works on a copy in `/tmp`, so tool table,
`linuxcnc.var` and `position.txt` of the repo stay untouched.

    sim/run.sh                     # start
    sim/test_config.py             # second terminal: stop chain, spindle lock, program keys (about 1 min)
    sim/test_mql.py                # second terminal: M7/M8/M88/M89, pump lock, pump error, pause (about 45 s)
    sim/test_panel.py              # second terminal: Siemens panel and pendant (about 2 min)
    LASER=1 sim/run.sh             # laser tool sensor released. BLOW=1: with air. HEADLESS=1: no Probe Basic
    sim/test_laser.py              # second terminal, only with LASER: laser tool sensor (about 25 min). BLOCK=1: hood covers the beam
    halcmd setp sim.DI2.din-1 0    # play yourself: no tool in the spindle

| Pin | Meaning |
|---|---|
| `sim.DI<n>.din-<m>` | input terminals, numbered as in `lib/io.hal` |
| `sim.<axis>-axis.fault`, `.warning`, `.alarm-code`, `.torque` | axis drives |
| `sim.spindle.ntc-temp`, `.ntc-open` | spindle temperature, broken sensor wire |
| `sim.spindle.fault`, `.error-code`, `.warn-code`, `.current`, `.vfd-temp` | spindle drive |
| `sim.mql.error`, `sim.mql.turns` | MQL pump drive: error, revolutions so far |
| `sim.EasyCAT.in-<n>` (pressed = 0), `.enc1`, `.analog1`, `.analog2`, `.slave-oper` | Siemens panel, see docs/PANEL.md |
| `sim.laser.tool-*`, `.beam`, `.gap`, `.z`, `.dirty`, `.block`, `.hood-stuck`, `.crash` | laser tool sensor: shape of the tool, beam, block on the hood arm, faults, tool, nose or hood has touched something |
| `sim.link-up`, `.all-op`, `.slaves-responding` | EtherCAT bus |

What it cannot show: real-time behaviour, wiring, sensor polarity, and how the MS300 reacts to STO.
A new terminal pin in `lib/*.hal` needs the same pin in `lcec_sim.c`.
