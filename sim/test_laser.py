#!/usr/bin/env python3
"""Checks the macros of the laser tool sensor against the running simulation. See docs/LASER.md.

    LASER=1 sim/run.sh          first terminal (add HEADLESS=1 without a screen). LASER=2: beam along X
    sim/test_laser.py           second terminal, about 15 min. Without calibration it starts with one
    sim/test_laser.py tip       only checks with "tip" in the name

Only for the simulation: it moves all axes and starts the spindle.
"""
import os
import sys
import tempfile
import time

import linuxcnc

from test_config import cmd, get, halcmd, machine_on, messages, poll, put, wait

failed = 0
BEAM_Z = -174.0
ini = linuxcnc.ini(poll().ini_filename)
ALONG_Y = int(ini.find("LASER", "BEAM_ALONG_Y"))
SIDE = int(ini.find("LASER", "ENTRY_SIDE"))
LANE_Y = float(ini.find("LASER", "LANE_Y"))
BEAM, GAP = (500.0, 1150.0) if ALONG_Y else (600.0, 336.0)


def check(what, ok, detail=""):
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", what, detail, flush=True)


def near(what, value, target, tolerance):
    check(what, abs(value - target) <= tolerance, f"{value:.3f}, expected {target:.3f} +- {tolerance}")


def run(line, seconds=400):
    """One MDI line. Returns (finished without error, messages)."""
    messages()
    cmd.mode(linuxcnc.MODE_MDI)
    cmd.wait_complete()
    cmd.mdi(line)
    done = cmd.wait_complete(seconds) == linuxcnc.RCS_DONE
    if not done:
        time.sleep(1)  # on_abort.ngc runs after the line has ended
    return done and poll().interp_state == linuxcnc.INTERP_IDLE, messages()


def tool(number, length, diameter, angle=0.0, flat=0.0, corner=0.0, table=None, rough=0.0):
    """Clamp a tool: the simulated one and the entry in the tool table."""
    run("G53 G0 Z0")
    for pin, value in (("length", length), ("dia", diameter), ("angle", angle), ("flat", flat), ("corner", corner)):
        put("sim.laser.tool-" + pin, value)
    put("sim.laser.crash", 0)
    run(f"M61 Q{number}")
    run(f"G10 L1 P{number} R{(diameter if table is None else table) / 2} Z{rough}")
    run("G43")


def entry():
    s = poll()
    return s.tool_table[0]


def refused(what, line, text=""):
    before = poll().position
    ok, said = run(line)
    moved = max(abs(a - b) for a, b in zip(before[:3], poll().position[:3])) > 1e-6
    check(what, not ok and not moved and any(text in m for m in said), said[-1:] if said else "no message")


def light():
    return {(True, True): "yellow", (True, False): "red", (False, True): "green", (False, False): "off"}[
        get("or.laserred.out"), get("lut5.lasergreen.out")]


def idle_state(what):
    s = poll()
    state = (abs(s.position[2]) < 1e-3, not s.spindle[0]["enabled"], not get("motion.digital-out-06"),
             not get("motion.digital-out-02"), bool(s.feed_override_enabled), bool(s.spindle[0]["override_enabled"]),
             s.g5x_index == 1)
    check(what + ": Z up, spindle off, hood closed, input disarmed, overrides back, G54", all(state),
          "" if all(state) else state)


def measure(what, line="o<laser_tool> call"):
    ok, said = run(line)
    check(what + ": finished", ok, said[-1:] if not ok else "")
    check(what + ": nothing touched", not get("sim.laser.crash"))
    return entry()


done = False


def calibrate():
    global done
    if done:
        return
    done = True
    tool(301, 80, 6)
    measure("calibration", "o<laser_calibrate> call [80] [6]")


def test_refusals():
    tool(301, 80, 6)
    if not calibrated():
        refused("not calibrated", "o<laser_tool> call", "not calibrated")
    calibrate()
    tool(301, 60, 6, table=0)
    refused("no diameter in the table", "o<laser_tool> call", "no diameter")
    tool(151, 60, 64)
    refused("diameter 64", "o<laser_tool> call", "does not fit")
    tool(258, 60, 45)
    refused("locked tool", "o<laser_tool> call", "by hand")
    tool(40, 60, 3.175, 60)
    refused("diameter of a pointed tool", "o<laser_diameter> call [0] [0]", "cannot be measured")
    tool(293, 48, 0.3)
    refused("thin tool without a rough length", "o<laser_tool> call", "thin tool")
    tool(301, 60, 6)
    refused("learn without a measurement", "o<laser_engrave_learn> call [0]", "first")
    put("sim.DI2.din-1", 0)
    refused("no tool in the spindle", "o<laser_tool> call", "sees no tool")
    put("sim.DI2.din-1", 1)


def calibrated():
    with open(os.path.join(os.path.dirname(poll().ini_filename), "linuxcnc.var")) as f:
        return any(line.split()[0] == "4500" and float(line.split()[1]) == 1 for line in f if line.strip())


def test_faults():
    calibrate()
    for what, pin, value in (("hood does not open", "sim.laser.hood-stuck", 1), ("beam dirty", "sim.laser.dirty", 1)):
        tool(301, 60, 6)
        put(pin, value)
        ok, said = run("o<laser_tool> call")
        check(what + ": aborted at Z0, spindle off, length unchanged", not ok and abs(poll().position[2]) < 1e-3
              and not poll().spindle[0]["enabled"] and entry().zoffset == 0, said[-1:])
        put(pin, 0)
    tool(301, 179, 6)
    ok, said = run("o<laser_tool> call")
    check("tool longer than the way to the beam: stopped by the beam, nothing touched",
          not ok and not get("sim.laser.crash") and any("too long" in m for m in said), said[-1:])
    tool(301, 5, 6)
    ok, said = run("o<laser_tool> call")
    check("tool too short: stopped above the sensor",
          not ok and poll().position[2] >= BEAM_Z + 19 and any("no contact" in m for m in said), said[-1:])
    check("abort: input disarmed, hood stays open", not get("motion.digital-out-02") and get("motion.digital-out-06"),
          (get("motion.digital-out-02"), get("motion.digital-out-06")))
    check("abort: G54 and overrides back", poll().g5x_index == 1 and poll().feed_override_enabled)
    run("o<laser_hood> call [0]")
    idle_state("laser_hood after the abort")

    # the same from a program
    path = os.path.join(tempfile.mkdtemp(), "laser.ngc")
    with open(path, "w") as f:
        f.write("G21 G90 G55\no<laser_tool> call\nG53 G0 X10\nM2\n")
    tool(301, 5, 6)
    cmd.mode(linuxcnc.MODE_AUTO)
    cmd.wait_complete()
    cmd.program_open(path)
    cmd.wait_complete()
    cmd.auto(linuxcnc.AUTO_RUN, 0)
    time.sleep(1)
    check("program: ends at the abort", wait(lambda: poll().interp_state == linuxcnc.INTERP_IDLE, 60))
    time.sleep(1)
    s = poll()
    check("program: does not go on, spindle off, input disarmed, G55 back", s.position[0] > 300
          and not s.spindle[0]["enabled"] and not get("motion.digital-out-02") and s.g5x_index == 2,
          f"X{s.position[0]:.1f} {s.g5x_index}")
    run("G54")
    run("o<laser_hood> call [0]")


def test_length():
    calibrate()
    for number, length, diameter in ((301, 61.234, 6), (302, 95.5, 10), (251, 50, 40)):
        tool(number, length, diameter)
        near(f"length of T{number}, {diameter} mm", measure(f"T{number}").zoffset, length, 0.03)
    idle_state("after the measurement")
    check("position display uses the new length", abs(poll().tool_offset[2] - 50) < 0.03)
    tool(293, 47.8, 0.3, rough=46)
    near("length of a 0.3 mm tool", measure("0.3 mm").zoffset, 47.8, 0.03)


def test_large():
    calibrate()
    tool(151, 55, 55)
    near("length at the rim, 55 mm", measure("55 mm").zoffset, 55, 0.03)
    tool(151, 48, 60)
    near("length at the rim, 60 mm", measure("60 mm").zoffset, 48, 0.03)
    tool(252, 55, 50, corner=5)
    near("length at the rim, 50 mm with round inserts", measure("round inserts").zoffset, 55, 0.06)
    for diameter, length, sides in ((54.6, 120, "both"), (54.6, 167, "one"), (60, 55, "both")):
        tool(151, length, diameter, table=round(diameter))
        ok, said = run("o<laser_diameter> call [0] [1]")
        check(f"{diameter} mm, {length} long: {sides}, nothing touched", ok and not get("sim.laser.crash")
              and any("one side" in m for m in said) == (sides == "one"), said)
        near("diameter", entry().diameter, diameter, 0.06)


def test_diameter():
    calibrate()
    for diameter, length, sides in ((5.93, 60, "both"), (19.9, 92, "both"), (39.7, 50, "both")):
        what = f"{diameter} mm, {length} long, {sides}"
        tool(301, length, diameter, table=round(diameter))
        ok, said = run("o<laser_diameter> call [0] [1]")
        check(what + ": finished, nothing touched", ok and not get("sim.laser.crash"), said)
        check(what, any("one side" in m for m in said) == (sides == "one"), said)
        near(what, entry().diameter, diameter, 0.04)
    tool(301, 60, 6, table=8)
    measure("only show", "o<laser_diameter> call [0] [0]")
    check("write = 0 leaves the tool table alone", entry().diameter == 8)


def test_tip():
    calibrate()
    for number, angle in ((40, 30), (41, 90)):
        run(f"#{4100 + number}=0")
        tool(number, 62, 6, angle)
        first = measure(f"{angle} degree, not learned").zoffset
        check(f"{angle} degree, not learned: too long, so it cuts too shallow", 62 < first < 62.7, f"{first:.3f}")
        # Work zero on a surface at machine Z -100: the tip touches it with the spindle 62 mm higher.
        run("G10 L2 P1 Z-100")
        run("G53 G0 Z-38")
        ok, said = run("o<laser_engrave_learn> call [0]")
        check(f"{angle} degree: learned", ok, said[-1:])
        near(f"{angle} degree: length after learning", entry().zoffset, 62, 0.001)
        tool(number, 58.4, 6, angle)
        near(f"{angle} degree, clamped again", measure("second time").zoffset, 58.4, 0.03)
    run("G53 G0 Z-20")
    refused("implausible correction", "o<laser_engrave_learn> call [0]", "not plausible")
    run("G10 L2 P1 Z0")


def test_tip_missed():
    """The beam has moved by 0.4 mm since the calibration: a thin tool misses it with the tip."""
    calibrate()
    put("sim.laser.beam", BEAM + 0.4)
    tool(40, 62, 6, 30)
    run("#4140=0.2")
    near("beam 0.4 mm off, 30 degree", measure("beam off").zoffset, 62, 0.05)
    tool(293, 47.8, 0.3, rough=46)
    ok, said = run("o<laser_tool> call")
    check("beam 0.4 mm off, 0.3 mm tool: right length or an abort, never a wrong length",
          abs(entry().zoffset - 47.8) < 0.03 or (not ok and entry().zoffset == 46), f"{entry().zoffset:.3f} {said[-1:]}")
    check("beam off: nothing touched", not get("sim.laser.crash"))
    put("sim.laser.beam", BEAM)


def start(line):
    cmd.mode(linuxcnc.MODE_MDI)
    cmd.wait_complete()
    cmd.mdi(line)


def test_light():
    calibrate()
    run("o<laser_ack> call")
    check("ready: green", light() == "green", light())
    put("sim.laser.dirty", 1)
    time.sleep(0.1)
    check("beam broken: off", light() == "off", light())
    put("sim.laser.dirty", 0)
    # with the spindle still coasting the E-stop would lock the drawbar for COAST_TIME, machine_on() waits for it
    check("spindle has stopped", wait(lambda: not get("or.spindleturning.out"), 15))
    put("sim.DI2.din-2", 0)
    check("E-stop without a measurement: red", wait(lambda: light() == "red", 3), light())
    machine_on()
    check("E-stop released: green again", wait(lambda: light() == "green", 3), light())
    ends = (("abort by the user", cmd.abort), ("E-stop", lambda: put("sim.DI2.din-2", 0)),
            ("machine off", lambda: cmd.state(linuxcnc.STATE_OFF)))
    for what, end in ends:
        tool(301, 60, 6)
        start("o<laser_tool> call")
        seen = set()
        for _ in range(40):
            time.sleep(0.1)
            seen.add(light())
        check(what + ": yellow while measuring", light() == "yellow" and "red" not in seen, seen)
        end()
        check(what + ": red", wait(lambda: light() == "red", 3), light())
        machine_on()
        run("G53 G0 Z0")
        start("G4 P2")
        time.sleep(1)
        check(what + ": still red during another command", light() == "red", light())
        time.sleep(1.5)
        run("o<laser_ack> call")
        check(what + ": green after laser_ack", light() == "green", light())
    tool(301, 60, 6, table=0)
    run("o<laser_tool> call")
    check("refused by a check: red", light() == "red", light())
    tool(301, 60, 6)
    start("o<laser_tool> call")
    time.sleep(1.5)
    check("next measurement: yellow", light() == "yellow", light())
    cmd.wait_complete(200)
    time.sleep(1)
    check("next measurement good: green", light() == "green" and abs(entry().zoffset - 60) < 0.03, light())


def test_key_and_restore():
    """The way of M6 and the panel key: tool_touch_off.ngc. Work offset, feed and speed survive."""
    calibrate()
    tool(301, 60, 6)
    run("G55")
    run("S5000 F700")
    ok, said = run("o<tool_touch_off> call")
    s = poll()
    check("tool_touch_off uses the laser", ok and abs(entry().zoffset - 60) < 0.03, said[-1:])
    check("G55, S and F are back", s.g5x_index == 2 and s.settings[1] == 700 and s.settings[2] == 5000,
          f"{s.g5x_index} {s.settings[1:3]}")
    run("G54")
    tool(41, 60, 9.5, 90)
    run("#4141=0")
    ok, said = run("o<tool_touch_off> call")
    check("listed pointed tool goes to its own sequence", ok and 60.05 < entry().zoffset < 60.7
          and any("NOT KNOWN" in m for m in said), said[-1:])


def test_way_around():
    """Starts in front of and behind the lane, and with a long tool still in the fork after an abort."""
    calibrate()
    starts = ((50, 1200 if not ALONG_Y else 990), (650, 1200), (650, 300), (50, 50))
    for x, y in starts:
        tool(301, 60, 6)
        run(f"G53 G0 Y{LANE_Y}")
        run(f"G53 G0 X{x}")
        run(f"G53 G0 Y{y}")
        near(f"from X{x} Y{y}", measure(f"from X{x} Y{y}").zoffset, 60, 0.03)
        check("ends on the lane", abs(poll().position[1] - LANE_Y) < 1e-3)
    tool(301, 179, 6)
    ok, _ = run("o<laser_tool> call")
    check("too long: stopped in the fork", not ok)
    ok, _ = run("o<laser_tool> call")
    check("again from there: out the way it came in, nothing touched", not ok and not get("sim.laser.crash"))
    run(f"G53 G0 {'X' if ALONG_Y else 'Y'}{BEAM + SIDE * 45}")
    run(f"G53 G0 Y{LANE_Y}")
    run("o<laser_hood> call [0]")
    if ALONG_Y:
        tool(301, 60, 6)
        run("G53 G0 X430 Y1180")
        check("beside the hood of the rack at Z0", not get("sim.laser.crash"))
        run("G53 G0 Z-114")
        check("the simulation notices the rack", bool(get("sim.laser.crash")))
        run("G53 G0 Z0")
        run(f"G53 G0 Y{LANE_Y}")


def main():
    if not os.path.basename(os.path.dirname(poll().ini_filename)).startswith("groot-sim"):
        sys.exit("Not the simulation (working copy groot-sim.*).")
    for i, joint in enumerate((0, 1, 3)):
        halcmd("net", f"sim-laser-pos-{i}", f"joint.{joint}.pos-fb", f"sim.laser.pos-{i}")
    machine_on()
    put("sim.laser.along-y", ALONG_Y)
    put("sim.laser.beam", BEAM)
    put("sim.laser.gap", GAP)
    put("sim.laser.crash", 0)
    put("sim.laser.on", 1)
    wanted = sys.argv[1] if len(sys.argv) > 1 else ""
    for name, test in list(globals().items()):
        if name.startswith("test_") and (wanted in name[5:] or not wanted):
            print("--", name[5:].replace("_", " "))
            test()
    print("all passed" if not failed else f"{failed} failed")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
