#!/usr/bin/env python3
"""Siemens panel and WHB pendant against the running simulation (sim/run.sh). See docs/PANEL.md.

    sim/test_panel.py           all checks
    sim/test_panel.py feed      only checks with "feed" in the name

Only for the simulation: it moves axes and starts the spindle without asking. There is no pendant here, so its
values are set at the inputs of panel-mux. Start the simulation again afterwards: the pendant stays disconnected.
"""
import os
import sys
import tempfile
import time

import linuxcnc

from test_config import cmd, get, halcmd, machine_on, mdi, messages, poll, press, put, vfd_runs, wait

FEED = {0: "01101", 50: "11010", 60: "01010", 70: "01011", 80: "01000", 90: "00001", 100: "00010", 105: "10010", 120: "10000"}
JOG, INC100, AUTO, INC1000, RESET, STOP, START, RELEASE, STORE = 1, 9, 10, 11, 13, 15, 16, 18, 20
MDA, AIR, MQL, VAC, PRE_UP, VOL_DOWN, VOL_UP = 7, 23, 24, 25, 28, 29, 31
X, Y, Z, ZERO, POS_TC, SAFE_Z, HOME, ON, MINUS, PLUS = 32, 33, 34, 36, 38, 40, 41, 43, 44, 46
SP_STOP, SP_START, FEED_STOP, FEED_START = 47, 48, 49, 50


def down(key):
    put("sim.EasyCAT.in-%d" % key, 0)


def up(key):
    put("sim.EasyCAT.in-%d" % key, 1)


def switch(value):
    for i, c in enumerate(FEED[value]):
        put("sim.EasyCAT.in-%d" % (59 + i), 1 - int(c))
    time.sleep(0.5)


def wheel(clicks):
    for _ in range(abs(clicks)):
        put("sim.EasyCAT.enc1", int(get("sim.EasyCAT.enc1")) + (2 if clicks > 0 else -2))


def pendant(axis, clicks):
    pin = "panel-mux.whb-counts-%d" % axis
    put(pin, int(get(pin)) + clicks)


def disconnect_pendant():
    for i in range(4):
        for name in ("counts", "scale", "enable"):
            halcmd("unlinkp", "panel-mux.whb-%s-%d" % (name, i))
        put("panel-mux.whb-enable-%d" % i, 1)
        put("panel-mux.whb-scale-%d" % i, 0.1)
    for name in ("manual", "feed-scale", "feed-up", "feed-down"):
        halcmd("unlinkp", "panel-mux.whb-" + name)
    put("panel-mux.whb-feed-scale", 0.05)


def position():
    return poll().position[:4]


def still():
    assert wait(lambda: get("panel-mux.owner") == 0, 10), "axes do not stop"
    time.sleep(0.05)


def near(value, expected, tolerance=0.002):
    assert abs(value - expected) < tolerance, "%.4f instead of %.4f" % (value, expected)


def manual():
    time.sleep(0.3)  # halui reports the end of the MDI line a little later
    assert wait(lambda: get("halui.program.is-idle"))
    press(JOG)
    assert wait(lambda: get("halui.mode.is-manual") and get("motion.teleop-mode")), "no manual mode"


def program(lines, repeat=5):
    # A new file each time: Probe Basic can hang when the open program is rewritten twice in a row (QtPyVCP, updateFile)
    with tempfile.NamedTemporaryFile("w", suffix=".ngc", prefix="groot-sim-", delete=False) as f:
        f.write("G21 G90 G94\n" + lines * repeat + "M2\n")
    os.chmod(f.name, 0o644)
    cmd.mode(linuxcnc.MODE_AUTO)
    cmd.wait_complete()
    cmd.program_open(f.name)
    cmd.wait_complete()
    time.sleep(0.2)


def running():
    return get("halui.program.is-running")


def paused():
    return get("halui.program.is-paused")


# ------------------------------------------------------------------ jogging

def test_wheel_and_pendant():
    manual()
    x, y = position()[0], position()[1]
    press(X)
    press(INC100)
    wheel(5)
    pendant(1, 30)
    still()
    near(position()[0], x + 0.5)
    near(position()[1], y)
    pendant(1, 3)
    wheel(5)
    still()
    near(position()[0], x + 0.5)
    near(position()[1], y + 0.3)
    press(INC1000)
    still()
    near(position()[0], x + 0.5)
    wheel(-4)
    still()
    near(position()[0], x - 3.5)


def test_wheel_not_in_program():
    program("G53 G1 X60 F600\nG53 G1 X50\n")
    press(START)
    assert wait(running), "START does nothing"
    y = position()[1]
    press(Y)
    press(INC1000)
    wheel(5)
    pendant(1, 5)
    press(PLUS)
    press(RESET)
    assert wait(lambda: get("halui.program.is-idle"))
    manual()
    time.sleep(0.5)
    near(position()[1], y)


def test_jog_keys():
    manual()
    press(X)
    press(JOG)
    x = position()[0]
    down(PLUS)
    time.sleep(1)
    up(PLUS)
    still()
    assert 15 < position()[0] - x < 40, "moved %.2f" % (position()[0] - x)
    x = position()[0]
    down(MINUS)
    time.sleep(0.3)
    put("sim.EasyCAT.slave-oper", 0)
    time.sleep(0.5)
    x = position()[0]
    time.sleep(0.5)
    near(position()[0], x)
    put("sim.EasyCAT.slave-oper", 1)
    time.sleep(1)
    near(position()[0], x)
    up(MINUS)


def test_jog_stops_at_limit():
    mdi("G53 G0 X10")
    manual()
    press(X)
    press(JOG)
    down(MINUS)
    time.sleep(2)
    up(MINUS)
    still()
    assert -0.02 < position()[0] < 2, "X %.3f" % position()[0]
    down(PLUS)
    time.sleep(0.5)
    up(PLUS)
    still()
    assert position()[0] > 5, "does not leave the limit"


# ------------------------------------------------------------------ overrides

def feed():
    return round(get("halui.feed-override.value") * 100)


def rapid():
    return round(get("halui.rapid-override.value") * 100)


def test_feed_switch_and_pendant():
    switch(100)
    assert wait(lambda: feed() == 100 and rapid() == 100, 6), "switch at 100, feed %d, rapid %d" % (feed(), rapid())
    switch(80)
    assert wait(lambda: feed() == 80 and rapid() == 80), "switch does not act"
    for _ in range(4):
        put("panel-mux.whb-feed-down", 1)
        time.sleep(0.1)
        put("panel-mux.whb-feed-down", 0)
        time.sleep(0.1)
    assert wait(lambda: feed() == 60), "pendant does not act: %d" % feed()
    switch(90)
    assert feed() == 60, "jump to %d" % feed()
    assert get("panel-mux.feed-linked") is False
    switch(80)
    switch(70)
    assert feed() == 60, "jump to %d" % feed()
    switch(60)
    switch(70)
    assert wait(lambda: feed() == 70), "switch does not take over"
    cmd.feedrate(1.1)
    assert wait(lambda: feed() == 110)
    switch(80)
    assert feed() == 110, "turned up, but feed falls to %d" % feed()
    switch(70)
    assert wait(lambda: feed() == 70), "turning down must act: %d" % feed()
    switch(0)
    assert wait(lambda: feed() == 0 and rapid() == 0), "0 %% does not act"
    switch(100)
    assert wait(lambda: feed() == 100 and rapid() == 100, 6), "switch at 100, feed %d, rapid %d" % (feed(), rapid())


def test_feed_switch_acts_on_rapids():
    program("G53 G0 X400\nG53 G0 X50\n")
    press(START)
    assert wait(running), "START does nothing"
    time.sleep(0.5)
    switch(0)
    time.sleep(0.5)
    x = position()[0]
    time.sleep(0.5)
    near(position()[0], x)
    switch(100)
    time.sleep(0.7)
    assert abs(position()[0] - x) > 1, "does not go on"
    press(RESET)


def test_feed_stop_holds_program():
    program("G53 G1 X60 F1200\nG53 G1 X50\n", 20)
    press(START)
    assert wait(running), "START does nothing"
    time.sleep(0.5)
    press(FEED_STOP)
    time.sleep(0.4)
    x = position()[0]
    time.sleep(0.4)
    near(position()[0], x)
    assert running(), 'program ended'
    press(FEED_START)
    time.sleep(0.4)
    assert abs(position()[0] - x) > 0.1, 'FEED START does nothing'
    press(RESET)


# ------------------------------------------------------------------ program and spindle

def test_program_spindle_stop():
    program("S3000 M3\nG53 G1 X60 F600\nG53 G1 X50\n", 10)
    press(START)
    assert wait(lambda: running() and get("spindle.0.at-speed") and get("spindle.0.on"), 5)
    time.sleep(1)
    press(SP_STOP)
    assert wait(paused, 2), "does not pause"
    assert wait(lambda: not vfd_runs(), 3), "spindle does not stop"
    messages()
    press(START)
    time.sleep(0.3)
    assert paused(), "goes on without a spindle"
    press(SP_START)
    assert wait(vfd_runs, 3), "spindle does not start"
    time.sleep(1)
    press(START)
    assert wait(running, 2), "does not go on"
    press(RESET)
    assert wait(lambda: not vfd_runs(), 3)


def test_pendant_click_does_not_abort_mdi():
    cmd.mode(linuxcnc.MODE_MDI)
    cmd.wait_complete()
    cmd.mdi("G53 G1 X80 F1200")
    time.sleep(0.4)
    put("panel-mux.whb-manual", 1)
    pendant(0, 1)
    time.sleep(0.2)
    put("panel-mux.whb-manual", 0)
    cmd.wait_complete(5)
    near(position()[0], 80)


# ------------------------------------------------------------------ machine and macros

def test_on_and_home():
    put("sim.DI2.din-2", 0)
    time.sleep(0.3)
    put("sim.DI2.din-2", 1)
    time.sleep(0.3)
    assert poll().task_state != linuxcnc.STATE_ON
    press(ON)
    time.sleep(0.5)
    press(ON)
    assert wait(lambda: poll().task_state == linuxcnc.STATE_ON), "MACHINE ON does nothing"
    cmd.mode(linuxcnc.MODE_MANUAL)
    cmd.wait_complete()
    cmd.teleop_enable(0)
    cmd.wait_complete()
    cmd.unhome(-1)
    assert wait(lambda: not any(poll().homed[:5]))
    time.sleep(0.3)
    press(HOME)
    assert wait(lambda: all(poll().homed[:5]), 40), "HOME does nothing: %s" % messages()
    assert wait(lambda: get("motion.teleop-mode"), 5)


def test_macros():
    manual()
    press(X)
    press(ZERO)
    assert wait(lambda: abs(poll().g5x_offset[0] + poll().g92_offset[0] - position()[0]) < 0.001), "ZERO X"
    assert wait(lambda: get("halui.program.is-idle"))
    time.sleep(0.2)
    press(SAFE_Z)
    assert wait(lambda: abs(position()[2]) < 0.001, 5), "SAFE Z"
    still()
    assert wait(lambda: get("halui.program.is-idle"))
    press(POS_TC)
    assert wait(lambda: abs(position()[0] - 500) < 0.01, 15), "POS TC: X %.2f" % position()[0]


def test_message():
    """The LED flashes together with the message. Probe Basic reads the message queue too and is mostly first, so the
    text itself can only be checked when it was slower."""
    messages()
    press(STORE)
    assert get("panel-mux.lamp-20"), "no reaction"
    time.sleep(0.2)
    seen = messages()
    assert not seen or any("STORE TOOL has no function" in m for m in seen), seen


def test_release_tool():
    down(RELEASE)
    time.sleep(0.4)
    up(RELEASE)
    time.sleep(0.2)
    assert not get("lcec.0.DO1.dout-4"), "a short press opens the drawbar"
    down(RELEASE)
    opened = wait(lambda: get("lcec.0.DO1.dout-4"), 2)
    up(RELEASE)
    assert opened, "drawbar does not open"
    time.sleep(0.5)
    down(RELEASE)
    time.sleep(1.2)
    up(RELEASE)
    assert wait(lambda: not get("lcec.0.DO1.dout-4"), 2), "drawbar does not close"


# ------------------------------------------------------------------ MQL, needs the page of Probe Basic

def test_mql_keys_and_knobs():
    for key, pin in ((AIR, "mql.air-valve"), (VAC, "lcec.0.DO1.dout-8"), (MQL, "mql.fluid-valve")):
        press(key)
        assert wait(lambda: get(pin), 2), "%s does not switch on" % pin
        press(key)
        assert wait(lambda: not get(pin), 2), "%s does not switch off" % pin
    volume, prime = get("mql.volume-manual"), get("mql.prime-time")
    press(VOL_UP)
    press(VOL_UP)
    press(PRE_UP)
    assert wait(lambda: get("mql.volume-manual") == volume + 20 and get("mql.prime-time") == prime + 0.5), "page does not follow"
    put("sim.EasyCAT.analog1", 0.98)
    press(MQL)
    assert wait(lambda: abs(get("mql.volume") - 2 * (volume + 20)) < 1, prime * 1.5 + 5), "volume %.1f" % get("mql.volume")
    put("sim.EasyCAT.analog1", 0.5)
    press(MQL)
    press(VOL_DOWN)
    press(VOL_DOWN)
    press(26)
    assert wait(lambda: get("mql.volume-manual") == volume and get("mql.prime-time") == prime)


def main():
    if halcmd("getp", "sim.link-up").returncode:
        sys.exit("No sim.* pins: this is not the simulation. Nothing was done.")
    disconnect_pendant()
    failed = 0
    wanted = sys.argv[1:]
    for name, test in list(globals().items()):
        if not name.startswith("test_") or (wanted and not any(w in name for w in wanted)):
            continue
        try:
            for key in range(1, 51):
                up(key)
            put("sim.EasyCAT.slave-oper", 1)
            machine_on()
            time.sleep(0.6)
            test()
            print("ok     ", name, flush=True)
        except AssertionError as error:
            failed += 1
            print("FAILED ", name, "-", error, messages(), flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
