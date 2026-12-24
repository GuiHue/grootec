#!/usr/bin/env python3
"""Checks M7/M8/M9, M88 and M89 against the running simulation (sim/run.sh). See docs/MQL.md.

Only for the simulation: it switches the machine on and moves X.
"""
import os
import sys
import tempfile
import time

import linuxcnc

from test_config import cmd, get, machine_on, mdi, messages, poll, put, wait

failed = 0


def expect(what, seconds=2.0, **pins):
    global failed
    names = {"mql." + name.replace("_", "-"): value for name, value in pins.items()}
    ok = wait(lambda: all(abs(get(p) - v) < 1e-3 for p, v in names.items()), seconds)
    failed += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else {p: get(p) for p in names})


def check(what, ok):
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", what)


def coolant_off():
    mdi("M89")
    wait(lambda: not get("mql.program-active"))


def program(text):
    path = os.path.join(tempfile.mkdtemp(), "mql.ngc")
    with open(path, "w") as f:
        f.write(text)
    cmd.mode(linuxcnc.MODE_AUTO)
    cmd.wait_complete()
    cmd.program_open(path)
    cmd.wait_complete()
    cmd.auto(linuxcnc.AUTO_RUN, 0)


machine_on()
manual = get("mql.volume-manual")
ml_per_rev = get("mql.ml-per-rev")


def speed(volume):
    """rev/s for ml/h"""
    return volume / 3600 / ml_per_rev


released = get("mql.pump-released")
put("mql.pump-released", 0)
messages()
mdi("M88 P80")
expect("pump locked by [MQL]PUMP_RELEASED = 0: air, no current", air_valve=1, drive_enable=0, velocity=0, fault=1)
coolant_off()

put("mql.pump-released", 1)
mdi("M7")
expect("M7: air only", air_valve=1, fluid_valve=0, velocity=0)
mdi("M9")
mdi("M8")
expect("M8: manual volume of the page", volume=manual, velocity=speed(manual), program_active=0, air_valve=1, fluid_valve=1)
mdi("M88 P80")
expect("M88 P80", velocity=speed(80), program_active=1)
mdi("M88 P12.5")
expect("M88 P12.5", velocity=speed(12.5))
mdi("M88 P0")
expect("M88 P0: air only", velocity=0, fluid_valve=0, air_valve=1)
mdi("M89")
expect("M89: all off", air_valve=0, fluid_valve=0, drive_enable=0)
# not by its message: Probe Basic reads the same queue and may take it first
check("M88 P-1 is refused", not mdi("M88 P-1") and not get("mql.fluid-valve"))

program("G21 G91 G94 G64 P0.05\nM88 P60\nG1 X30 F600\nM67 E3 Q90\nG1 X10\nG1 X30\nM2\n")
expect("program: M88 P60", 8, volume=60)
expect("program: M67 E3 Q90 within the cut", 8, volume=90)
cmd.abort()
expect("abort: all off", air_valve=0, fluid_valve=0, velocity=0)
wait(lambda: not get("mql.program-active"))
mdi("M8")
expect("M8 after the abort: manual volume again", volume=manual, program_active=0)

mdi("M88 P80")
expect("running", velocity=speed(80))
put("sim.mql.error", 1)
expect("pump drive error: fault shown, air stays on", velocity=0, fault=1, air_valve=1)
put("sim.mql.error", 0)
mdi("M89")
mdi("M88 P80")
expect("M88 again resets the drive", velocity=speed(80), fault=0)
mdi("M89")


def paused():
    return bool(poll().task_paused)


program("G21 G91 G94 G64 P0.05\nM88 P60\nG1 X30 F600\nM2\n")
expect("second program: M88 P60", 8, volume=60)
put("sim.mql.error", 1)
check("pump error in the cut pauses the program", wait(paused, 3))
expect("paused: air stays on", fault=1, air_valve=1, velocity=0)
time.sleep(1)
cmd.auto(linuxcnc.AUTO_RESUME)
check("resume without fluid is possible", wait(lambda: not paused(), 3) and not wait(paused, 1.5))
put("sim.mql.error", 0)
cmd.abort()
cmd.wait_complete()
mdi("M88 P80")
put("sim.DI2.din-2", 0)
expect("E-stop: all off", air_valve=0, fluid_valve=0, drive_enable=0, velocity=0)
put("sim.DI2.din-2", 1)

put("mql.pump-released", int(released))
print("all passed" if not failed else f"{failed} failed")
sys.exit(bool(failed))
