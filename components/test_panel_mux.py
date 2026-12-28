#!/usr/bin/env python3
"""Tests components/panel_mux.comp in a bare HAL session, no EtherCAT and no machine needed.

    sudo halcompile --install components/panel_mux.comp
    python3 components/test_panel_mux.py

Do not run it while LinuxCNC is running: it starts and ends its own realtime session.
"""
import random
import subprocess
import sys
import time

import hal

UNIT = 0.0001
FEED = {0: "01101", 1: "01111", 2: "01110", 4: "11110", 6: "11111", 8: "11101", 10: "11100", 20: "11000", 30: "11001",
        40: "11011", 50: "11010", 60: "01010", 70: "01011", 75: "01001", 80: "01000", 85: "00000", 90: "00001",
        95: "00011", 100: "00010", 105: "10010", 110: "10011", 115: "10001", 120: "10000"}
SPINDLE = {50: "0001", 55: "0011", 60: "0010", 65: "1010", 70: "1011", 75: "1001", 80: "1000", 85: "1100", 90: "1101",
           95: "1111", 100: "1110", 105: "0110", 110: "0111", 115: "0101", 120: "0100"}
FEEDS, SPINDLES = sorted(FEED), sorted(SPINDLE)
KEY = dict(JOG=1, REPOS=2, INC1=6, INC10=8, INC100=9, AUTO=10, INC1000=11, INC10000=12, RESET=13, SINGLE=14, STOP=15,
           START=16, RELEASE=18, STORE=20, MQL=24, PRE_UP=28, VOL_DOWN=29, VOL_UP=31, X=32, Y=33, Z=34, A=35, ZERO=36, SAFEZ=40,
           ON=43, MINUS=44, RAPID=45, PLUS=46, SP_STOP=47, SP_START=48, FEED_STOP=49, FEED_START=50)

P = "panel-mux."
failed = 0


def sh(*cmd):
    r = subprocess.run(["halcmd", *cmd], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def get(pin):
    return hal.get_value(P + pin)


def put(wait=0.03, **pins):
    for name, value in pins.items():
        hal.set_p(P + name.replace("_", "-"), str(value))
    time.sleep(wait)


def sync():
    """Return only after panel-mux has run on the present inputs, however late the thread is."""
    for _ in range(3):
        n = hal.get_value("sum2.0.in0") + 1
        hal.set_p("sum2.0.in0", str(n))
        assert wait_for(lambda: hal.get_value("sum2.0.out") == n), "thread stands still"


def raw(key, pressed):
    hal.set_p(P + "in-%02d" % key, "0" if pressed else "1")


def down(*names, wait=0.03):
    for n in names:
        raw(KEY[n], True)
    time.sleep(wait)


def up(*names, wait=0.03):
    for n in names:
        raw(KEY[n], False)
    time.sleep(wait)


def press(*names, hold=0.03):
    for n in names:
        down(n, wait=hold)
        up(n)


def switch(first, code, wait=0.09):
    """Bits change one after the other in real life. The component must wait until the code is stable."""
    for i, c in enumerate(code):
        raw(first + i, c == "1")
    time.sleep(wait)


def feed(value, **kw):
    switch(59, FEED[value], **kw)


def spindle(value, **kw):
    switch(55, SPINDLE[value], **kw)


def pos():
    return [get("counts-%d" % i) * UNIT for i in range(4)]


def wait_for(condition, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


def check(what, ok, info=""):
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else info)


def near(a, b, eps=1e-3):
    return all(abs(x - y) < eps for x, y in zip(a, b))


def moved(action, settle=0.05):
    before = pos()
    action()
    time.sleep(settle)
    return [round(b - a, 5) for a, b in zip(before, pos())]


def nobody():
    assert wait_for(lambda: get("owner") == 0, 2), "owner does not end"


def healthy():
    for k in range(1, 51):
        raw(k, False)
    for k, on in ((51, False), (52, False), (53, False), (54, True)):
        raw(k, on)
    put(0, oper=1, machine_on=1, is_manual=1, is_mdi=0, is_auto=0, teleop=1, idle=1, running=0, paused=0, estopped=0,
        spindle_on=0, stop_request=0, virt_lo=0, virt_hi=0)
    time.sleep(0.3)
    if get("feed-hold"):
        press("FEED_START")
    nobody()


class Halui:
    """Overrides like halui: only a change of counts sends a new value, relative to the present one, with a delay."""

    def __init__(self):
        self.value = dict(feed=100.0, rapid=100.0, spindle=100.0)
        self.old = {n: get(n + "-counts") for n in self.value}
        self.range = dict(feed=(0, 120), rapid=(0, 100), spindle=(50, 120))
        self.trace = {n: [] for n in self.value}

    def run(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            for n in self.value:
                c = get(n + "-counts")
                if c != self.old[n]:
                    lo, hi = self.range[n]
                    self.value[n] = min(hi, max(lo, self.value[n] + c - self.old[n]))
                    self.old[n] = c
                    self.trace[n].append(self.value[n])
                hal.set_p(P + n + "-value", str(self.value[n] / 100))
            time.sleep(0.012)

    def steps(self, n, start):
        values = [start] + self.trace[n]
        return [b - a for a, b in zip(values, values[1:])]


# ------------------------------------------------------------------------------------------------ tests

def test_dead_bus():
    put(oper=0)
    for k in range(1, 65):
        hal.set_p(P + "in-%02d" % k, "0")
    time.sleep(0.05)
    put(is_auto=1, is_manual=0)
    before = pos()
    put(0.4, oper=1)
    check("all inputs 0 at the start: no key counts", get("keys-lo") == 0 and get("keys-hi") == 0
          and not get("program-run") and not get("turn-on") and pos() == before)
    check("... and no switch value", get("feed-switch") == -1)
    healthy()
    check("panel ok after the keys were released", get("panel-ok"))


def test_wheel():
    press("X", "INC100")
    check("panel wheel: 3 clicks at 0.1 mm", near(moved(lambda: turn(3)), [0.3, 0, 0, 0]))
    check("half a click does nothing", near(moved(lambda: put(enc=get("enc") + 1)), [0, 0, 0, 0]))
    put(enc=get("enc") - 1)
    check("new step size alone does not move", near(moved(lambda: press("INC1000")), [0] * 4))
    check("new axis alone does not move", near(moved(lambda: press("Z")), [0] * 4))
    check("back by 2 at 1 mm", near(moved(lambda: turn(-2)), [0, 0, -2, 0]))
    press("INC10000")
    check("no wheel at 10 mm", near(moved(lambda: turn(1)), [0] * 4))
    press("JOG")
    check("no wheel without a step size", near(moved(lambda: turn(1)), [0] * 4))
    press("INC100")
    nobody()


def turn(clicks, wait=0.02):
    step = 1 if clicks > 0 else -1
    for _ in range(abs(clicks)):
        put(0.004, enc=get("enc") + 2 * step)
    time.sleep(wait)


def whb(axis, clicks, wait=0.02):
    n = "whb-counts-%d" % axis
    hal.set_p(P + n, str(get(n) + clicks))
    time.sleep(wait)


def test_two_devices():
    press("X", "INC100")
    nobody()
    put(whb_scale_0=1.0, whb_scale_1=0.01)

    def fight():
        turn(1)
        whb(0, 50)
        turn(1)
    check("panel first: 50 pendant clicks of 1 mm are dropped", near(moved(fight), [0.2, 0, 0, 0]))
    nobody()
    check("... and not made up for later", near(moved(lambda: whb(1, 1)), [0, 0.01, 0, 0]))
    check("pendant first: panel clicks are dropped", near(moved(lambda: turn(5)), [0] * 4))
    nobody()
    check("panel again", near(moved(lambda: turn(1)), [0.1, 0, 0, 0]))
    nobody()
    put(whb_scale_0=0.001)
    check("pendant step size alone does not move", near(moved(lambda: put(whb_scale_0=1.0)), [0] * 4))


def test_not_allowed():
    for name, pins, back in (("machine off", dict(machine_on=0), dict(machine_on=1)),
                             ("not homed", dict(teleop=0), dict(teleop=1)),
                             ("program active", dict(is_manual=0, is_auto=1, idle=0), dict(is_manual=1, is_auto=0, idle=1))):
        put(**pins)

        def try_all():
            turn(5)
            whb(0, 5)
            press("PLUS")
            put(**back)
        check("%s: wheels and keys do nothing, also not afterwards" % name, near(moved(try_all, 0.2), [0] * 4))


def test_direction_keys():
    press("Y", "INC1000")
    check("INC 1 mm: one press, one step", near(moved(lambda: press("PLUS"), 0.4), [0, 1, 0, 0]))
    nobody()
    check("INC 10 mm goes on after the release", near(moved(lambda: (press("INC10000"), press("MINUS")), 1.3), [0, -10, 0, 0]))
    nobody()

    def interrupted():
        press("MINUS")
        press("STOP")
    d = moved(interrupted, 0.5)[1]
    check("STOP ends a step", -5 < d < -0.05, d)
    press("JOG")
    nobody()
    t = time.time()
    before = pos()[1]
    down("PLUS", wait=0.5)
    t = time.time() - t
    v = (pos()[1] - before) / (t - 0.01)
    check("JOG: moves at jog-speed", abs(v - 10) < 1, v)
    before = pos()[1]
    whb(1, 100)
    check("pendant is ignored while the key is held", pos()[1] - before < 1.0)
    before = pos()[1]
    down("RAPID", wait=0.3)
    check("rapid key", (pos()[1] - before) > 20, pos()[1] - before)
    up("RAPID", "PLUS")
    check("stops after the release", near(moved(lambda: time.sleep(0.2)), [0] * 4))
    down("PLUS", wait=0.1)
    put(0.02, oper=0)
    check("bus lost with the key held: stands still", near(moved(lambda: time.sleep(0.2)), [0] * 4))
    put(0.3, oper=1)
    check("... and stays there when the bus is back", near(moved(lambda: time.sleep(0.2)), [0] * 4))
    up("PLUS")
    put(feed_value=0)
    check("feed 0 %: keys do not move", near(moved(lambda: (down("PLUS", wait=0.2), up("PLUS"))), [0] * 4))
    put(feed_value=1)
    press("FEED_STOP")
    check("FEED STOP: keys and wheels do not move", get("feed-hold") and near(moved(
        lambda: (down("PLUS", wait=0.2), up("PLUS"), whb(0, 3))), [0] * 4))
    press("FEED_START")
    check("FEED START", not get("feed-hold"))


def test_panel_restart():
    press("X", "INC1000")
    put(enc=get("enc") + 5000)
    check("wheel counter jumps by 5000: no motion", near(moved(lambda: None), [0] * 4))
    put(oper=0)
    put(enc=0)
    check("restart of the panel: no motion", near(moved(lambda: put(0.4, oper=1)), [0] * 4))
    check("wheel works again", near(moved(lambda: turn(1)), [1, 0, 0, 0]))
    nobody()


def test_many_keys():
    before = pos()
    down("PLUS", "X", "START", "SAFEZ", "ON")
    check("5 keys at once: ignored", not get("safe-z") and near(pos(), before, 0.5) and get("keys-hi") == 0)
    down("RESET")
    check("RESET works all the same", get("program-stop"))
    up("PLUS", "X", "START", "SAFEZ", "ON", "RESET")
    nobody()


def beat(seconds, **pins):
    put(0, **pins)
    end = time.time() + seconds
    while time.time() < end:
        put(0.05, virt_beat=(get("virt-beat") + 1) % 1000)


def bit(name):
    n = KEY[name]
    return {"virt_lo": 1 << (n - 1)} if n <= 32 else {"virt_hi": 1 << (n - 33)}


def test_screen_keys():
    press("X", "JOG")
    nobody()
    put(**bit("PLUS"))
    check("screen key without a heartbeat: nothing", near(moved(lambda: time.sleep(0.2)), [0] * 4))
    check("heartbeat starts with the key held: nothing", near(moved(lambda: beat(0.3)), [0] * 4))
    beat(0.2, virt_hi=0)
    d = moved(lambda: beat(0.4, **bit("PLUS")), 0)[0]
    check("screen key moves", 3 < d < 5, d)
    check("... and is shown as pressed", get("keys-hi") == bit("PLUS")["virt_hi"])
    time.sleep(0.35)
    check("screen hangs: axis stops", near(moved(lambda: time.sleep(0.3)), [0] * 4))
    check("... and does not go on by itself", near(moved(lambda: beat(0.4)), [0] * 4))
    beat(0.2, virt_hi=0)
    put(virt_jog_max=0.5)
    d = moved(lambda: beat(1.2, **bit("PLUS")), 0)[0]
    check("lost release: stops after virt-jog-max", 4 < d < 6, d)
    beat(0.1, virt_hi=0)
    put(virt_jog_max=5)
    beat(0.2, **bit("STORE"))
    check("key without a function: message only, LED flashes", get("lamp-20"))
    beat(0.1, virt_lo=0)


def test_tables():
    ok = True
    for v in FEEDS:
        feed(v)
        ok &= get("feed-switch") == v
    check("23 feed positions", ok)
    ok = True
    for v in SPINDLES:
        spindle(v)
        ok &= get("spindle-switch") == v
    check("15 spindle positions", ok)
    raw(54, False)
    time.sleep(0.05)
    check("key switch shows nothing (cable off): switches do not count", get("feed-switch") == -1)
    raw(54, True)


def test_overrides():
    h = Halui()
    feed(100)
    spindle(100)
    h.run(0.5)
    check("start in step", get("feed-linked") and get("spindle-linked"))
    feed(90)
    h.run(0.3)
    check("switch acts: feed and rapid 90", h.value["feed"] == 90 and h.value["rapid"] == 90, h.value)
    feed(110)
    h.run(0.8)
    check("rapid stops at 100", h.value["feed"] == 110 and h.value["rapid"] == 100, h.value)

    feed(100)
    h.run(0.5)
    put(whb_feed_scale=0.05)
    for _ in range(8):
        put(0, whb_feed_down=1)
        h.run(0.06)
        put(0, whb_feed_down=0)
        h.run(0.06)
    check("pendant: 8 times -5 % makes 60", h.value["feed"] == 60, h.value)
    feed(105)
    h.run(0.4)
    check("one notch up at the switch: stays 60", h.value["feed"] == 60 and not get("feed-linked"), h.value)
    for v in (100, 95, 90, 85, 80, 75, 70):
        feed(v)
        h.run(0.1)
    check("switch above 60: still 60", h.value["feed"] == 60, h.value)
    feed(60)
    h.run(0.1)
    feed(70)
    h.run(0.4)
    check("picked up at 60, then 70", h.value["feed"] == 70 and get("feed-linked"), h.value)

    feed(80)
    h.run(0.1)
    h.value["feed"] = 79
    h.run(0.2)
    check("slider sends 79 back: no ping-pong, switch keeps acting", h.value["feed"] == 79 and get("feed-linked"), h.value)
    feed(85)
    h.run(0.3)
    check("... and goes on to 85", h.value["feed"] == 85, h.value)
    feed(70)
    h.run(1.3)

    h.value["feed"] = 115
    h.run(0.1)
    feed(75)
    h.run(0.3)
    check("screen set 115, switch turned up below it: stays", h.value["feed"] == 115, h.value)
    feed(70)
    h.run(0.3)
    check("turned down: feed follows at once", h.value["feed"] == 70, h.value)
    h.value["feed"] = 30
    h.run(0.1)
    feed(0)
    h.run(0.3)
    check("0 % acts at once", h.value["feed"] == 0 and h.value["rapid"] == 0, h.value)

    h.value["rapid"] = 25
    h.run(0.1)
    feed(10)
    h.run(0.3)
    check("rapid at 25 on the screen is not raised", h.value["rapid"] == 25 and h.value["feed"] == 10, h.value)
    feed(50)
    h.run(0.6)
    check("... until the switch passes 25", h.value["rapid"] == 50, h.value)

    h.value["spindle"] = 80
    h.run(0.1)
    spindle(95)
    h.run(0.6)
    check("spindle: turned down above the value: stays 80", h.value["spindle"] == 80, h.value)
    h.value["spindle"] = 120
    h.run(0.1)
    spindle(90)
    h.run(0.6)
    check("spindle: below the value: stays 120, no sudden drop", h.value["spindle"] == 120, h.value)
    h.trace["spindle"].clear()
    spindle(120)
    h.run(0.6)
    spindle(100)
    h.run(1.5)
    check("spindle: picked up, falls in steps of 5", h.value["spindle"] == 100
          and max(map(abs, h.steps("spindle", 120))) <= 5, h.trace["spindle"])

    put(oper=0)
    feed(120)
    h.run(0.2)
    before = dict(h.value)
    put(0, oper=1)
    h.run(0.6)
    check("switch turned while the bus was off: no change", h.value == before, h.value)
    put(0, machine_on=0)
    h.run(1.5)
    check("machine off: values follow the switches", h.value["feed"] == 120 and h.value["spindle"] == 100, h.value)
    put(0, machine_on=1)
    feed(100)
    h.run(0.6)


def test_override_storm():
    """Random turns on all sources. Up never faster than 5 % per step, at the switch only within a notch."""
    h = Halui()
    fi, si = FEEDS.index(100), SPINDLES.index(100)
    feed(100)
    spindle(100)
    h.run(0.3)
    worst = 0
    for _ in range(60):
        for n in h.trace:
            h.trace[n].clear()
        start = dict(h.value)
        kind = random.choice("ffsswg")
        notch = 0
        if kind == "f":
            old = FEEDS[fi]
            fi = min(len(FEEDS) - 1, max(0, fi + random.choice((-2, -1, 1, 2))))
            feed(FEEDS[fi], wait=0.07)
            notch = abs(FEEDS[fi] - old)
        elif kind == "s":
            old = SPINDLES[si]
            si = min(len(SPINDLES) - 1, max(0, si + random.choice((-2, -1, 1, 2))))
            spindle(SPINDLES[si], wait=0.07)
            notch = abs(SPINDLES[si] - old)
        elif kind == "w":
            pin = random.choice(("whb-feed-up", "whb-feed-down"))
            hal.set_p(P + pin, "1")
            h.run(0.03)
            hal.set_p(P + pin, "0")
            notch = 5
        else:
            h.value["feed"] = start["feed"] = random.randrange(0, 121)
        h.run(0.25)
        for n in ("feed", "spindle", "rapid"):
            up_total = h.value[n] - start[n]
            worst = max(worst, up_total - notch)
        worst = max(worst, start["spindle"] - h.value["spindle"] - notch)
    check("60 random changes: never up by more than the notch, spindle also not down", worst < 1, worst)


def test_program():
    put(is_manual=0, is_auto=1)
    down("START")
    check("START runs in AUTO", get("program-run"))
    up("START")
    time.sleep(0.35)
    put(running=1, idle=0)
    down("STOP")
    check("STOP pauses", get("program-pause"))
    put(running=0, paused=1)
    up("STOP")
    down("START")
    check("START continues", get("program-resume") and not get("program-run"))
    up("START")
    put(paused=0, running=1, spindle_on=1)
    down("SP_STOP")
    check("SPINDLE STOP in a program: axes first", get("program-pause") and not get("spindle-stop"))
    put(running=0, paused=1, current_vel=5)
    check("... waits for standstill", not get("spindle-stop"))
    put(current_vel=0)
    check("... then the spindle", get("spindle-stop"))
    up("SP_STOP")
    time.sleep(0.4)
    check("... as a pulse", not get("spindle-stop"))
    check("... repeated while the spindle is still on", wait_for(lambda: get("spindle-stop"), 0.5))
    put(1.0, spindle_on=0)
    check("... and not when it is off", not get("spindle-stop"))
    down("START")
    check("no START with a stopped spindle", not get("program-resume"))
    up("START")
    put(resume_in=1)
    check("... also not from the pendant", not get("program-resume"))
    put(resume_in=0)
    put(spindle_on=1)
    put(resume_in=1)
    check("spindle on again: pendant may continue", get("program-resume"))
    put(0.35, resume_in=0, paused=0, idle=1, is_auto=0, is_manual=1)
    down("START")
    check("no START in JOG", not get("program-run"))
    up("START")
    put(idle=0, is_manual=0, is_mdi=1, whb_manual=1)
    check("pendant click during an MDI command does not ask for manual mode", not get("mode-manual"))
    put(idle=1)
    check("... but does when it is over", get("mode-manual"))
    put(whb_manual=0, is_mdi=0, is_manual=1)


def test_macros():
    put(homed_0=1, homed_1=1, homed_2=1, homed_3=1)
    nobody()
    down("SAFEZ")
    check("SAFE Z", get("safe-z"))
    up("SAFEZ")
    time.sleep(0.35)
    put(idle=0)
    down("SAFEZ")
    check("SAFE Z refused while something runs", not get("safe-z"))
    up("SAFEZ")
    put(idle=1)
    down("RELEASE")
    check("RELEASE TOOL at the panel acts at once", get("release-tool"))
    time.sleep(1.2)
    check("... and only once while held", not get("release-tool"))
    up("RELEASE")
    put(running=1, idle=0)
    down("RELEASE")
    check("... not while a program runs", not get("release-tool"))
    up("RELEASE")
    put(running=0, idle=1)
    beat(0.2, virt_lo=0)
    beat(0.6, **bit("RELEASE"))
    check("RELEASE TOOL on the screen: short press does nothing", not get("release-tool"))
    beat(0.5)
    check("... one second does", get("release-tool"))
    beat(0.5, virt_lo=0)
    v = get("volume-steps")
    press("VOL_UP", "VOL_UP", "VOL_DOWN")
    check("VOL + + -", get("volume-steps") == v + 1)
    put(flood=0)
    down("MQL")
    check("MQL on", get("flood-on") and not get("flood-off"))
    up("MQL")
    time.sleep(0.35)
    check("... as a pulse", not get("flood-on"))


def test_knobs():
    for x, want in ((0.0, 0.0), (0.5, 1.0), (0.47, 1.0), (1.0, 2.0)):
        put(0.8, analog_volume=x, analog_preflow=1 - x)
        ok = abs(get("volume-factor") - want) < 0.01
        check("volume knob %.2f = %d %%" % (x, want * 100), ok, get("volume-factor"))
    put(0.3, oper=0, analog_volume=0.0)
    check("bus lost: last value stays", get("volume-factor") == 2.0)
    put(0.8, analog_volume=0.5, analog_preflow=0.5, oper=1)


def test_jog_storm():
    """Both hands at once: each input may move the axes by its own distance at most."""
    h = Halui()
    h.run(0.05)
    healthy()
    sizes = {"INC1": 0.001, "INC10": 0.01, "INC100": 0.1, "INC1000": 1.0}
    size, axis = 1.0, 0
    press("X", "INC1000")
    scales = [1.0, 0.01, 0.1, 0.001]
    worst, total = 0.0, 0
    end = time.time() + 12
    while time.time() < end:
        before = pos()
        allowed = [0.0] * 4
        kind = random.choice("wwwpppsasb")
        if kind == "w":
            a, n = random.randrange(4), random.choice((-3, -1, 1, 2))
            whb(a, n, 0.004)
            allowed[a] = abs(n) * scales[a]
        elif kind == "p":
            n = random.choice((-2, -1, 1, 3))
            turn(n, 0.004)
            allowed[axis] = abs(n) * size
        elif kind == "s":
            name = random.choice(list(sizes))
            press(name, hold=0.015)
            size = sizes[name]
        elif kind == "a":
            axis = random.randrange(4)
            press("XYZA"[axis], hold=0.015)
            i = random.randrange(4)
            scales[i] = random.choice((0.001, 0.01, 0.1, 1.0))
            put(0.004, **{"whb_scale_%d" % i: scales[i]})
        elif random.random() < 0.2:
            put(0.01, oper=0)
            put(0, enc=random.randrange(-500, 500))
            put(0.25, oper=1)
        else:
            time.sleep(random.choice((0.01, 0.6)))
        total += 1
        sync()
        worst = max([worst] + [abs(b - a) - m for a, b, m in zip(before, pos(), allowed)])
    check("%d random actions on both devices: no jump" % total, worst < 2 * UNIT, worst)
    nobody()


def main():
    subprocess.run(["halrun", "-U"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["realtime", "start"], check=True)
    # The first loadrt leaves the realtime process behind. It would keep a pipe open for ever.
    subprocess.run(["halcmd", "loadrt", "threads", "name1=t", "period1=1000000"], check=True)
    sh("loadrt", "panel_mux")
    sh("loadrt", "sum2")
    sh("addf", "panel-mux", "t")
    sh("addf", "sum2.0", "t")
    me = hal.component("test-panel")
    me.ready()
    for i in range(4):
        put(0, **{"jog_speed_%d" % i: 10, "rapid_speed_%d" % i: 100, "whb_enable_%d" % i: 1, "whb_scale_%d" % i: 0.01})
    sh("start")
    chosen = sys.argv[1:]
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_") and (not chosen or any(c in name for c in chosen)):
                healthy()
                test()
    finally:
        me.exit()
        subprocess.run(["halrun", "-U"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("all passed" if not failed else "%d failed" % failed)
    sys.exit(bool(failed))


if __name__ == "__main__":
    random.seed(4)
    main()
