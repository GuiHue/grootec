#!/usr/bin/env python3
"""Checks of the stop chain, spindle lock and program keys against the running simulation (sim/run.sh).

    sim/test_config.py          all checks
    sim/test_config.py lock     only checks with "lock" in the name

Only for the simulation: it moves axes and starts the spindle without asking. It stops at once when the
sim.* pins are missing.
"""

import subprocess
import sys
import time

import linuxcnc

cmd = linuxcnc.command()
stat = linuxcnc.stat()
errors = linuxcnc.error_channel()

TEST_COAST_TIME = 5  # seconds, instead of [SPINDLE]COAST_TIME, so that the checks stay short


def halcmd(*args):
    return subprocess.run(("halcmd",) + args, capture_output=True, text=True)


def get(pin):
    value = halcmd("getp", pin).stdout.strip()
    return {"TRUE": True, "FALSE": False}.get(value) if value in ("TRUE", "FALSE") else float(value)


def put(pin, value):
    result = halcmd("setp", pin, str(value))
    assert result.returncode == 0, result.stderr


def wait(condition, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def messages():
    found = []
    while True:
        message = errors.poll()
        if not message:
            return found
        found.append(message[1])


def poll():
    stat.poll()
    return stat


def mdi(line, seconds=5):
    """Returns True when the line is finished."""
    cmd.mode(linuxcnc.MODE_MDI)
    cmd.wait_complete()
    cmd.mdi(line)
    return cmd.wait_complete(seconds) == linuxcnc.RCS_DONE


def machine_on():
    """Healthy machine, switched on, spindle stopped, tool clamped."""
    for pin, value in (("sim.DI1.din-0", 1), ("sim.DI2.din-1", 1), ("sim.DI2.din-2", 1), ("sim.DI3.din-2", 1),
                       ("sim.DI4.din-0", 0), ("sim.DI4.din-1", 1), ("sim.link-up", 1), ("sim.all-op", 1),
                       ("sim.slaves-responding", 16), ("sim.spindle.ntc-open", 0), ("sim.spindle.ntc-temp", 25),
                       ("sim.spindle.fault", 0), ("sim.x-axis.fault", 0), ("groot-error.air-trip-enable", 0),
                       ("groot-error.spindle-temp-trip-enable", 0)):
        put(pin, value)
    halcmd("sets", "DO-SPINDLE-drawbar-actuator-auto", "False")
    time.sleep(0.2)
    cmd.abort()
    cmd.wait_complete()
    cmd.state(linuxcnc.STATE_ESTOP_RESET)
    cmd.wait_complete()
    cmd.state(linuxcnc.STATE_ON)
    cmd.wait_complete()
    assert wait(lambda: poll().task_state == linuxcnc.STATE_ON), "machine does not switch on: %s" % messages()
    if not all(poll().homed[:5]):
        cmd.mode(linuxcnc.MODE_MANUAL)
        cmd.wait_complete()
        cmd.teleop_enable(0)
        cmd.wait_complete()
        cmd.home(-1)
        assert wait(lambda: all(poll().homed[:5]), 60), "homing does not finish"
    mdi("M5")
    mdi("M48")
    mdi("G21 G90 G94 G53 G0 X50 Y50 Z-10")
    assert wait(drawbar_free, 15), "spindle does not stop"
    messages()


def drawbar_free():
    """HAL accepts a drawbar request: spindle stopped and the time after the stop is over."""
    return not get("or.spindleturning.out")


def vfd_runs():
    return get("lcec.0.spindle.enable") or get("lcec.0.spindle.vel-rpm-cmd") != 0


# ---------------------------------------------------------------- homing

def test_home_all():
    """Home All from anywhere: every joint, A included, ends homed at HOME = 0 inside its limits."""
    mdi("G53 G0 X50 Y50 Z-10 A20")
    cmd.mode(linuxcnc.MODE_MANUAL)
    cmd.wait_complete()
    cmd.teleop_enable(0)
    cmd.wait_complete()
    cmd.unhome(-1)
    assert wait(lambda: not any(poll().homed[:5])), "joints stay homed"
    cmd.home(-1)
    assert wait(lambda: all(poll().homed[:5]), 60), "homed: %s" % (poll().homed[:5],)
    assert wait(lambda: poll().inpos, 5)
    positions = poll().joint_actual_position[:5]
    assert all(abs(position) < 0.01 for position in positions), "not at 0: %s" % (positions,)
    assert not messages(), "errors while homing"
    assert mdi("G53 G1 X1 Y1 Z-1 A1 F1000"), "no move after homing"


# ---------------------------------------------------------------- spindle lock

def test_lock_no_tool():
    for override in ("M48", "M49", "M51 P0"):
        mdi(override)
        put("sim.DI2.din-1", 0)
        time.sleep(0.1)
        mdi("M3 S6000")
        time.sleep(0.3)
        assert get("spindle.0.on"), "M3 did not arrive"
        assert not vfd_runs(), "%s: spindle runs without a tool" % override
        mdi("M5")
        put("sim.DI2.din-1", 1)


def test_lock_no_restart_after_clamping():
    put("sim.DI2.din-1", 0)
    mdi("M3 S6000")
    put("sim.DI2.din-1", 1)
    time.sleep(0.3)
    assert get("spindle.0.on") and not vfd_runs(), "spindle starts by itself after clamping a tool"
    mdi("M5")
    mdi("M3 S6000")
    assert wait(vfd_runs, 1), "a new M3 does not start the spindle"
    mdi("M5")


def test_lock_tool_lost_while_cutting():
    for override in ("M48", "M49"):
        mdi("M3 S3000")
        mdi(override)
        assert wait(lambda: get("spindle.0.at-speed")), "never at speed"
        cmd.mdi("G53 G1 X150 F600")
        time.sleep(1.5)
        put("sim.DI2.din-1", 0)
        time.sleep(0.5)
        assert not vfd_runs(), "%s: spindle keeps running" % override
        first = poll().actual_position[0]
        time.sleep(0.5)
        assert abs(poll().actual_position[0] - first) < 0.001, "%s: feed goes on with a stopped spindle" % override
        cmd.abort()
        cmd.wait_complete()
        machine_on()


def test_lock_manual_button():
    mdi("M3 S6000")
    time.sleep(1)
    put("sim.DI4.din-0", 1)
    time.sleep(0.3)
    assert not get("lcec.0.DO1.dout-4"), "button opens the drawbar on a turning spindle"
    put("sim.DI4.din-0", 0)
    mdi("M5")
    assert wait(drawbar_free, 10)
    time.sleep(0.2)
    for expected in (True, False):
        put("sim.DI4.din-0", 1)
        time.sleep(0.1)
        put("sim.DI4.din-0", 0)
        assert wait(lambda: get("lcec.0.DO1.dout-4") == expected, 2), "button: drawbar should be %s" % expected


def test_lock_m130_refused_while_turning():
    mdi("M3 S6000")
    time.sleep(1)
    mdi("M130")
    time.sleep(0.3)
    assert not get("lcec.0.DO1.dout-4"), "M130 opens the drawbar on a turning spindle"
    cmd.abort()
    cmd.wait_complete()
    mdi("M5")
    assert wait(drawbar_free, 10)
    time.sleep(0.5)
    assert not get("lcec.0.DO1.dout-4"), "refused M130 opens the drawbar later"


def test_lock_request_does_not_wait_for_standstill():
    """The HAL part alone, without the check inside M130."""
    mdi("M3 S3000")
    time.sleep(0.5)
    halcmd("sets", "DO-SPINDLE-drawbar-actuator-auto", "True")
    mdi("M5")
    assert wait(drawbar_free, 10)
    time.sleep(0.5)
    assert not get("lcec.0.DO1.dout-4"), "old request opens the drawbar at standstill"


def test_lock_m130_at_standstill():
    assert mdi("M130"), "M130 refused at standstill"
    assert get("lcec.0.DO1.dout-4")
    mdi("M3 S6000")
    time.sleep(0.2)
    assert not vfd_runs(), "spindle runs with an open drawbar"
    mdi("M5")
    mdi("M131")
    assert wait(lambda: not get("lcec.0.DO1.dout-4"))


def button_opens():
    put("sim.DI4.din-0", 1)
    time.sleep(0.1)
    put("sim.DI4.din-0", 0)
    time.sleep(0.1)
    return get("lcec.0.DO1.dout-4")


def test_lock_after_normal_stop():
    """M5: locked during the ramp and the short reserve, not for the coast time."""
    mdi("M3 S3000")
    assert wait(lambda: get("spindle.0.at-speed"))
    mdi("M5")
    assert wait(lambda: get("lcec.0.spindle.vel-fb-rpm-abs") < 1, 5)
    assert not button_opens(), "no reserve after the ramp"
    assert not get("timedelay.spindlecoast.out"), "M5 is taken for an uncontrolled stop"
    assert wait(drawbar_free, 3), "normal stop locks too long"


def test_lock_after_uncontrolled_stop():
    """E-stop and drive fault: the speed value is 0 at once, the drawbar must stay locked all the same."""
    for pin, bad, good in (("sim.DI2.din-2", 0, 1), ("sim.spindle.fault", 1, 0)):
        mdi("M3 S6000")
        time.sleep(1)
        put(pin, bad)
        time.sleep(0.2)
        assert get("lcec.0.spindle.vel-fb-rpm-abs") < 1
        put(pin, good)
        time.sleep(3)
        assert not button_opens(), "%s: drawbar opens on a coasting spindle" % pin
        halcmd("sets", "DO-SPINDLE-drawbar-actuator-auto", "True")
        time.sleep(0.1)
        assert not get("lcec.0.DO1.dout-4"), "%s: M130 opens the drawbar on a coasting spindle" % pin
        halcmd("sets", "DO-SPINDLE-drawbar-actuator-auto", "False")
        assert wait(drawbar_free, TEST_COAST_TIME + 1), "%s: lock does not end" % pin
        machine_on()


def test_lock_estop_at_standstill():
    put("sim.DI2.din-2", 0)
    time.sleep(0.3)
    assert drawbar_free(), "E-stop locks the drawbar although the spindle was not turning"


def test_motion_after_m5():
    """The gate on at-speed must not block moves without a spindle."""
    mdi("M3 S3000")
    assert wait(lambda: get("spindle.0.at-speed"))
    mdi("M5")
    assert mdi("G53 G1 X60 F3000", 5), "move after M5 does not finish"


# ---------------------------------------------------------------- stop chain

def trip(pin, bad, code, good):
    machine_on()
    put(pin, bad)
    assert wait(lambda: poll().task_state != linuxcnc.STATE_ON, 1), "%s does not stop the machine" % pin
    assert get("groot-error.trip-code") == code, "%s: cause %s" % (pin, get("groot-error.trip-code"))
    assert not vfd_runs()
    put(pin, good)


def test_chain_causes():
    trip("sim.DI2.din-2", 0, 2, 1)
    trip("sim.DI3.din-2", 0, 6, 1)
    trip("sim.slaves-responding", 15, 7, 16)
    trip("sim.link-up", 0, 8, 1)
    trip("sim.all-op", 0, 9, 1)
    put("sim.spindle.error-code", 21)
    trip("sim.spindle.fault", 1, 3, 0)


def test_chain_cause_cleared_at_switch_on():
    trip("sim.DI2.din-2", 0, 2, 1)
    machine_on()
    assert get("groot-error.trip-code") == 0


def test_chain_switchable_trips():
    for pin, bad, code, good, arm in (
            ("sim.DI4.din-1", 0, 5, 1, "groot-error.air-trip-enable"),
            ("sim.spindle.ntc-temp", 60, 4, 25, "groot-error.spindle-temp-trip-enable"),
            ("sim.spindle.ntc-open", 1, 4, 0, "groot-error.spindle-temp-trip-enable")):
        machine_on()
        put(pin, bad)
        time.sleep(0.7)
        assert poll().task_state == linuxcnc.STATE_ON, "%s stops the machine although the trip is off" % pin
        put(arm, 1)
        assert wait(lambda: poll().task_state != linuxcnc.STATE_ON, 1), "%s: armed trip does not stop" % pin
        assert get("groot-error.trip-code") == code
        put(pin, good)
        time.sleep(0.5)


def test_chain_axis_fault():
    put("sim.x-axis.fault", 1)
    assert wait(lambda: poll().task_state != linuxcnc.STATE_ON, 1), "axis drive fault does not stop the machine"


# ---------------------------------------------------------------- program keys of the pendant

def press(key):
    """Press and release a key of the Siemens panel, number as in docs/PANEL.md"""
    put("sim.EasyCAT.in-%d" % key, 0)
    time.sleep(0.1)
    put("sim.EasyCAT.in-%d" % key, 1)
    time.sleep(0.1)


def test_program_keys():
    with open("/tmp/groot-sim-test.ngc", "w") as program:
        program.write("G21 G90 G94\n" + "G53 G1 X100 F1200\nG53 G1 X50\n" * 5 + "M2\n")
    cmd.mode(linuxcnc.MODE_AUTO)
    cmd.wait_complete()
    cmd.program_open("/tmp/groot-sim-test.ngc")
    cmd.wait_complete()
    press(16)  # NC START
    assert wait(lambda: poll().interp_state == linuxcnc.INTERP_READING or poll().interp_state == linuxcnc.INTERP_WAITING, 2)
    time.sleep(0.5)
    press(15)  # NC STOP
    assert wait(lambda: poll().paused, 1), "pause does nothing"
    press(16)  # NC START
    assert wait(lambda: not poll().paused, 1), "resume does nothing"
    press(13)  # RESET
    assert wait(lambda: poll().interp_state == linuxcnc.INTERP_IDLE, 1), "stop does nothing"


def main():
    if halcmd("getp", "sim.link-up").returncode:
        sys.exit("No sim.* pins: this is not the simulation. Nothing was done.")
    wanted = sys.argv[1] if len(sys.argv) > 1 else ""
    failed = 0
    coast_time = get("timedelay.spindlecoast.off-delay")
    put("timedelay.spindlecoast.off-delay", TEST_COAST_TIME)
    for name, test in list(globals().items()):
        if not name.startswith("test_") or wanted not in name:
            continue
        try:
            machine_on()
            test()
            print("ok     ", name)
        except AssertionError as error:
            failed += 1
            print("FAILED ", name, "-", error, messages())
    machine_on()
    put("timedelay.spindlecoast.off-delay", coast_time)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
