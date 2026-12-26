#!/usr/bin/env python3
"""Tests components/rack_chain.comp against a model of the rack's board, about 1 minute. No machine needed.

    sudo halcompile --install components/rack_chain.comp
    sudo halcompile --install components/test/rack_board_sim.comp
    python3 components/test/test_rack_chain.py

The model has the shift registers, a 3 ms input filter and one bus cycle each way. Real levels, edges and the wiring are
not covered. Do not run it while LinuxCNC is running: it starts and ends its own realtime session.
"""
import subprocess
import sys
import time

import hal

failed = 0


def sh(*cmd):
    subprocess.run(["halcmd", *cmd], stdout=subprocess.DEVNULL, check=True)


def rack(name):
    return hal.get_value("rack-chain." + name)


def board(name, value):
    hal.set_p("rack-board-sim." + name, str(int(value)))


def bits(name):
    return sum(bool(rack(f"{name}-{i}")) << i for i in range(8))


def sensors(places):
    for i in range(8):
        board(f"sensor-{i}", places >> i & 1)


def shows(places):
    return rack("link-ok") and bits("occupied") == places and bits("empty") == places ^ 0xFF


def nothing():
    return not rack("link-ok") and bits("occupied") == 0 and bits("empty") == 0


def until(condition, seconds):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if condition():
            return time.monotonic() - start
        time.sleep(0.001)
    return None


def check(what, ok, note=""):
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", what, note, flush=True)


def tests():
    hal.set_p("rack-chain.enable", "0")
    time.sleep(0.1)
    check("terminals not in OP: no link, no place reported", nothing())
    sensors(0x81)
    hal.set_p("rack-chain.enable", "1")
    t = until(lambda: shows(0x81), 3)
    check("start", t is not None, f"after {t:.2f} s" if t else "")

    worst = 0
    for places in [1 << i for i in range(8)] + [0xFF, 0x5A, 0xA5, 0x00]:
        sensors(places)
        t = until(lambda: shows(places), 2)
        check(f"sensors {places:08b}", t is not None)
        worst = max(worst, t or 9)
    check("a sensor arrives within 0.7 s", worst < 0.7, f"slowest {worst:.2f} s")

    for active, red in [(i + 1, 1 << i) for i in range(8)] + [(0, 0), (9, 0), (-1, 0)]:
        hal.set_p("rack-chain.active", str(active))
        check(f"active {active}: red {red:08b}", until(lambda: hal.get_value("rack-board-sim.red") == red, 1) is not None)
    hal.set_p("rack-chain.active", "3")

    for places in (0x00, 0xFF, 0x5A, 0xA5):
        sensors(places)
        until(lambda: shows(places), 2)
        for fault in ("cut-clock", "cut-data", "cut-latch", "cut-back", "short-back", "no-power", "latch-stuck-high"):
            board(fault, 1)
            t = until(nothing, 2)
            quiet = t is not None and until(lambda: not nothing(), 0.8) is None
            check(f"sensors {places:08b}, {fault}: link lost and stays lost", quiet, f"after {t:.2f} s" if t else "")
            board(fault, 0)
            if until(lambda: shows(places), 3) is None:
                check("mended", False)

    sensors(0xA5)
    until(lambda: shows(0xA5), 2)
    board("noise", 20)
    good, bad, wrong, end = rack("frames"), rack("bad-frames"), 0, time.monotonic() + 12
    while time.monotonic() < end:
        wrong += bits("occupied") & 0x5A != 0 or bits("empty") & 0xA5 != 0
        time.sleep(0.002)
    check("false clock edges, 2 per second, for 12 s: never a wrong place", wrong == 0,
          f"{rack('frames') - good} good frames, {rack('bad-frames') - bad} thrown away")
    board("noise", 0)
    time.sleep(1)       # the frame that was disturbed last still ends as a bad one
    check("clean again", until(lambda: shows(0xA5), 3) is not None)

    losses, bad = rack("link-losses"), rack("bad-frames")
    time.sleep(5)
    check("5 s undisturbed: no loss, no bad frame", (rack("link-losses"), rack("bad-frames")) == (losses, bad))


def main():
    subprocess.run(["halrun", "-U"], capture_output=True, start_new_session=True)
    subprocess.run(["realtime", "start"], check=True)
    try:
        for cmd in ("loadrt threads name1=t period1=1000000", "loadrt rack_chain", "loadrt rack_board_sim",
                    "addf rack-chain t", "addf rack-board-sim t"):
            sh(*cmd.split())
        for n in ("clock", "data", "latch", "back"):
            sh("net", n, "rack-chain." + n, "rack-board-sim." + n)
        sh("start")
        me = hal.component("test_rack_chain")
        me.ready()
        tests()
        me.exit()
        print("all passed" if not failed else f"{failed} FAILED", flush=True)
    finally:
        for cmd in (["halcmd", "stop"], ["halcmd", "unloadrt", "all"]):
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit(bool(failed))


main()
