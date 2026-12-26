#!/usr/bin/env python3
"""Tests components/mql.comp in a bare HAL session, no EtherCAT and no machine needed.

    sudo halcompile --install components/mql.comp
    python3 components/test_mql.py

Do not run it while LinuxCNC is running: it starts and ends its own realtime session.
"""
import subprocess
import sys
import time

HAL = """
loadrt threads name1=t period1=1000000
loadrt mql
addf mql t
setp mql.volume-manual 40
setp mql.prime-time 0
setp mql.pump-released 1
setp mql.volume-max 175
setp mql.volume-prime 150
setp mql.ml-per-rev 0.02777777778
start
"""
failed = 0


def sh(*cmd):
    return subprocess.run(["halcmd", *cmd], capture_output=True, text=True, check=True).stdout.strip()


def put(wait=0.15, **pins):
    for name, value in pins.items():
        sh("setp", "mql." + name.replace("_", "-"), str(value))
    time.sleep(wait)


def get(name):
    text = sh("getp", "mql." + name)
    return {"TRUE": True, "FALSE": False}.get(text) if text in ("TRUE", "FALSE") else float(text)


def check(what, **expected):
    global failed
    actual = {k: get(k.replace("_", "-")) for k in expected}
    ok = all(abs(actual[k] - v) < 1e-6 for k, v in expected.items())
    failed += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else f"expected {expected}, got {actual}")


def tests():
    put(flood=1, mist=1)
    check("machine off: nothing opens or turns", air_valve=0, fluid_valve=0, drive_enable=0, velocity=0)
    put(flood=0, machine_on=1)
    check("M7: air only", air_valve=1, fluid_valve=0, drive_enable=0, volume=0)

    put(mist=0, flood=1)
    check("M8: valves open, drive enabled, no speed before it is ready",
          air_valve=1, fluid_valve=1, drive_enable=1, velocity=0, volume=40, program_active=0)
    put(drive_ready=1)
    check("drive ready: pump at the manual volume", velocity=0.4, pump_running=1)

    put(volume_program=80, program_select=1)
    check("M88 P80: program volume", velocity=0.8, volume=80, program_active=1)
    put(override_factor=1.5)
    check("override 150 %", velocity=1.2)
    put(override_factor=3)
    check("limited to volume-max", velocity=1.75, volume=175)
    put(0.3, override_factor=0)
    check("override 0 %: fluid off, air stays on", velocity=0, fluid_valve=0, air_valve=1, drive_enable=0)
    put(override_factor=1, volume_program="nan")
    check("NaN from the program is 0", velocity=0, volume=0)
    put(volume_program=80, force_manual=1)
    check("force manual", velocity=0.4, program_active=0)
    put(force_manual=0, air_only=1)
    check("air only button", velocity=0, fluid_valve=0, air_valve=1)
    put(air_only=0, direction=-1)
    check("direction reversed", velocity=-0.8)
    put(direction=1)

    put(flood=0)
    put(flood=1)
    check("short M9 keeps the program volume", velocity=0.8, program_active=1)
    put(0.8, flood=0)
    put(flood=1)
    check("M8 long after M9/abort: manual volume", velocity=0.4, program_active=0)
    put(program_select=0)
    put(program_select=1)
    check("next M88 selects the program volume again", velocity=0.8, program_active=1)

    put(purge=1)
    check("purge: volume-max", velocity=1.75)
    put(flood=0)
    check("purge without flood: fluid valve open, no air", velocity=1.75, fluid_valve=1, air_valve=0)
    put(0.3, purge=0)
    check("purge released: all off", velocity=0, fluid_valve=0, drive_enable=0)

    put(1.5, calibrate_target=2, calibrate_speed=5, prime_time=5, calibrate=1)
    turns = get("calibrate-turns")
    check("calibration: stops by itself, fluid valve closed", calibrating=0, velocity=0, fluid_valve=0, drive_enable=0)
    check("calibration: the run-down is counted (2 + 5^2 / 2 / 10)", calibrate_turns=turns)
    global failed
    if abs(turns - 3.25) > 0.02:
        failed += 1
        print("FAIL turns", turns)
    put(calibrate=0)
    put(0.2, calibrate=1)
    check("next run counts from 0", calibrating=1, fluid_valve=1, air_valve=0, priming=0)
    put(calibrate=0)
    put(0.6)
    check("released early: stops", calibrating=0, velocity=0)
    put(program_running=1, calibrate=1)
    check("no calibration while a program runs", calibrating=0, velocity=0)
    put(program_running=0)
    check("and none afterwards by itself", calibrating=0)
    put(calibrate=0, prime_time=0)

    put(0.2, prime_time=0.6, program_select=0, flood=1)
    check("priming", velocity=1.5, priming=1)
    put(0.6)
    check("priming over", velocity=0.4, priming=0)
    put(0.3, override_factor=0)
    put(0.2, override_factor=1)
    check("override back from 0 %: no priming", velocity=0.4, priming=0)
    put(0.3, override_factor=0, flood=0)
    put(flood=1)
    check("M8 at 0 %: no fluid", velocity=0, priming=0)
    put(override_factor=1, flood=0)
    put(prime_factor=2, flood=1)
    put(0.75)
    check("prime-factor 200 %: still priming after 0.9 s", priming=1)
    put(0.6)
    check("... and over after 1.2 s", velocity=0.4, priming=0)
    put(prime_factor=0, flood=0)
    put(flood=1)
    check("prime-factor 0 %: no priming", velocity=0.4, priming=0)
    put(prime_factor=1)
    put(prime_time=0, machine_on=0)
    check("E-stop: all off at once", velocity=0, air_valve=0, fluid_valve=0, drive_enable=0)

    put(0.7, machine_on=1, drive_error=1)
    check("drive error: no pump, fault, air stays on", velocity=0, drive_enable=0, fault=1, air_valve=1)
    check("no program: nothing to pause", program_pause=0)
    put(0.3, program_running=1)
    check("no pause yet", program_pause=0)
    put(0.4)
    check("program without fluid is paused", program_pause=1)
    put(0.9)
    check("only once, so it can be resumed dry", program_pause=0)
    put(air_only=1)
    put(0.7, air_only=0, purge=1, flood=0)
    check("filling the hose never pauses", program_pause=0)
    put(purge=0, flood=1, program_running=0)
    put(0.03, fault_reset=1)
    check("fault reset pulse", drive_reset=1)
    put(0.2, fault_reset=0, drive_error=0)
    check("pulse over, pump runs again", drive_reset=0, velocity=0.4, fault=0)
    put(2.3, drive_ready=0)
    check("drive never gets ready: fault", velocity=0, fault=1)
    put(drive_ready=1)
    check("and recovers", velocity=0.4, fault=0)

    put(pump_released=0)
    check("pump not released: no current, fault shown", velocity=0, drive_enable=0, fault=1, air_valve=1)


subprocess.run(["halrun", "-U"], capture_output=True)
subprocess.run(["realtime", "start"], check=True)
subprocess.run(["halcmd", "-f"], input=HAL, text=True, check=True)
try:
    tests()
finally:
    subprocess.run(["halrun", "-U"], capture_output=True)
print("all passed" if not failed else f"{failed} failed")
sys.exit(bool(failed))
