#!/usr/bin/env python3
"""Tests components/rack_link.comp against the real firmware on a simulated Arduino Nano. No machine needed.

    apt install simavr libsimavr-dev gcc-avr avr-libc arduino-core-avr
    sudo halcompile --install components/rack_link.comp
    python3 firmware/rack_link/test/test_rack_link.py

Between the two sits a model of the EL6001 (handshake as in the Beckhoff manual). Real terminal, wiring and RS232
levels are not covered. Do not run it while LinuxCNC is running: it starts and ends its own realtime session.
"""
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time

import hal

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = "/usr/share/arduino/hardware/arduino/avr"
failed = 0


def build(tmp):
    flags = ("-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_NANO -Os -w -flto -ffunction-sections "
             f"-fdata-sections -I{CORE}/cores/arduino -I{CORE}/variants/eightanaloginputs").split()
    sketch = os.path.join(tmp, "sketch.cpp")
    with open(sketch, "w") as f, open(os.path.join(HERE, "..", "rack_link.ino")) as ino:
        f.write("#include <Arduino.h>\n" + ino.read())
    core = [os.path.join(CORE, "cores/arduino", f) for f in os.listdir(CORE + "/cores/arduino")]
    jobs, objects = [], []
    for src in [sketch] + [f for f in core if f.endswith((".c", ".cpp"))]:
        cxx = src.endswith(".cpp")
        objects.append(os.path.join(tmp, os.path.basename(src) + ".o"))
        jobs.append(subprocess.Popen(["avr-g++" if cxx else "avr-gcc", *flags, "-std=gnu++11" if cxx else "-std=gnu11",
                                      *(["-fno-exceptions", "-fno-threadsafe-statics"] if cxx else []),
                                      "-c", src, "-o", objects[-1]]))
    if any(j.wait() for j in jobs):
        sys.exit("firmware does not compile")
    elf, sim = os.path.join(tmp, "rack.elf"), os.path.join(tmp, "nano_sim")
    subprocess.run(["avr-gcc", "-mmcu=atmega328p", "-Os", "-flto", "-Wl,--gc-sections", *objects, "-o", elf, "-lm"], check=True)
    subprocess.run(["gcc", "-O2", "-w", "-o", sim, os.path.join(HERE, "nano_sim.c"), "-lsimavr", "-lelf"], check=True)
    return elf, sim


class Rack:
    """The board: firmware on a simulated ATmega328P."""

    def __init__(self, elf, sim):
        self.elf, self.sim, self.process, self.port, self.leds, self.places = elf, sim, None, None, (0, 0), 0

    def on(self):
        self.port, other = socket.socketpair()
        self.port.setblocking(False)
        self.process = subprocess.Popen([self.sim, self.elf, str(other.fileno())], pass_fds=[other.fileno()],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        other.close()
        threading.Thread(target=self.watch, args=(self.process.stdout,), daemon=True).start()
        self.set(self.places)

    def watch(self, out):
        for line in out:
            if line.startswith("L "):
                self.leds = tuple(int(v, 16) for v in line.split()[1:])

    def set(self, places):
        self.places = places
        self.process.stdin.write(f"P {places:02x}\n")
        self.process.stdin.flush()

    def off(self):
        self.process.kill()
        self.process.wait()
        self.port.close()
        self.port = None


class Terminal(threading.Thread):
    """EL6001 with its cable. Faults: cut_to_pc, cut_to_rack, noise (share of damaged bytes), replay (bytes)."""

    def __init__(self, rack):
        super().__init__(daemon=True)
        self.rack, self.fifo = rack, bytearray()
        self.cut_to_pc = self.cut_to_rack = False
        self.noise, self.replay, self.last = 0.0, None, bytearray()
        c = self.c = hal.component("el6001")
        for n in ("transmit-request", "receive-accepted", "init-request"):
            c.newpin(n, hal.HAL_BIT, hal.HAL_IN)
        for n in ("transmit-accepted", "receive-request", "init-accepted", "slave-oper"):
            c.newpin(n, hal.HAL_BIT, hal.HAL_OUT)
        c.newpin("out-length", hal.HAL_U32, hal.HAL_IN)
        c.newpin("in-length", hal.HAL_U32, hal.HAL_OUT)
        for i in range(7):
            c.newpin(f"out-data-{i:02}", hal.HAL_U32, hal.HAL_IN)
        for i in range(22):
            c.newpin(f"in-data-{i:02}", hal.HAL_U32, hal.HAL_OUT)
        c.ready()

    def damage(self, data):
        return bytes(b ^ (1 << random.randrange(8)) if random.random() < self.noise else b for b in data)

    def run(self):
        c, next_replay = self.c, 0
        while True:
            time.sleep(0.001)
            port = self.rack.port
            data = b""
            if port:
                try:
                    data = port.recv(64)
                except OSError:
                    pass
            if data:
                self.last = (self.last + data)[-64:]
            if self.replay is not None:
                data = b""
                if time.monotonic() >= next_replay:
                    data, next_replay = self.replay, time.monotonic() + 0.01
            if not self.cut_to_pc:
                self.fifo += self.damage(data)
            if not c["slave-oper"] or c["init-request"]:
                self.fifo.clear()
                c["transmit-accepted"] = c["receive-request"] = False
                c["init-accepted"] = c["slave-oper"] and c["init-request"]
                continue
            c["init-accepted"] = False
            if c["transmit-request"] != c["transmit-accepted"]:
                out = bytes(c[f"out-data-{i:02}"] for i in range(c["out-length"]))
                if port and not self.cut_to_rack:
                    try:
                        port.send(self.damage(out))
                    except OSError:
                        pass
                c["transmit-accepted"] = c["transmit-request"]
            if self.fifo and c["receive-request"] == c["receive-accepted"]:
                n = min(22, len(self.fifo))
                for i in range(n):
                    c[f"in-data-{i:02}"] = self.fifo[i]
                c["in-length"] = n
                del self.fifo[:n]
                c["receive-request"] = not c["receive-request"]


def sh(*cmd):
    subprocess.run(["halcmd", *cmd], stdout=subprocess.DEVNULL, check=True)


def pin(name):
    return hal.get_value("rack-link." + name)


def bits(name):
    return sum(bool(pin(f"{name}-{i}")) << i for i in range(8))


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


def leds(red, green):
    for i in range(8):
        hal.set_p(f"rack-link.red-{i}", str(red >> i & 1))
        hal.set_p(f"rack-link.green-{i}", str(green >> i & 1))


def tests(rack, term):
    def shows(places):
        return pin("link-ok") and bits("occupied") == places and bits("empty") == places ^ 0xFF

    def nothing():
        return not pin("link-ok") and bits("occupied") == 0 and bits("empty") == 0

    time.sleep(0.2)
    check("bus not in OP: no link, no place reported", nothing() and pin("state") == 0)
    rack.set(0x81)
    term.c["slave-oper"] = True
    t = until(lambda: shows(0x81), 3)
    check("start", t is not None, f"after {t:.2f} s" if t else "")

    worst = 0
    for places in [1 << i for i in range(8)] + [0xFF, 0x00, 0xA5]:
        rack.set(places)
        t = until(lambda: shows(places), 1)
        check(f"sensors {places:08b}", t is not None)
        worst = max(worst, t or 9)
    check("a sensor arrives within 60 ms", worst < 0.06, f"slowest {worst * 1000:.0f} ms")

    for red, green in [(1 << i, 0) for i in range(8)] + [(0, 1 << i) for i in range(8)] + [(0x5A, 0xA5), (0, 0)]:
        leds(red, green)
        check(f"LEDs red {red:08b} green {green:08b}", until(lambda: rack.leds == (red, green), 0.5) is not None)

    leds(0, 0xFF)
    until(lambda: rack.leds == (0, 0xFF), 0.5)
    old = bytes(term.last)
    old = old[old.rfind(b"\xa5\x11", 0, len(old) - 6):][:7]

    losses = pin("link-losses")
    term.cut_to_pc = True
    t = until(nothing, 1)
    check("wire rack to PC cut: link lost, neither occupied nor empty", t is not None, f"after {t * 1000:.0f} ms" if t else "")
    check("the loss is counted", pin("link-losses") == losses + 1)
    time.sleep(2.5)     # several new starts of the terminal in between
    term.cut_to_pc = False
    check("mended", until(lambda: shows(0xA5), 3) is not None)

    term.cut_to_rack = True
    t = until(nothing, 1)
    check("wire PC to rack cut: link lost too", t is not None, f"after {t * 1000:.0f} ms" if t else "")
    check("rack blinks red without PC", until(lambda: rack.leds == (0xFF, 0), 2) is not None
          and until(lambda: rack.leds == (0, 0), 2) is not None)
    term.cut_to_rack = False
    check("mended, LEDs as commanded", until(lambda: shows(0xA5) and rack.leds == (0, 0xFF), 3) is not None)

    time.sleep(0.5)
    term.replay = old
    check("old telegram repeated for ever: link lost", len(old) == 7 and until(nothing, 5) is not None)
    seen, end = 0, time.monotonic() + 5
    while time.monotonic() < end:
        seen += bool(pin("link-ok"))
        time.sleep(0.002)
    check("and it stays lost", seen == 0)
    term.replay = None
    check("mended", until(lambda: shows(0xA5), 3) is not None)

    term.noise = 0.02
    wrong, end = 0, time.monotonic() + 10
    before = pin("telegrams")
    while time.monotonic() < end:
        wrong += bits("occupied") & 0x5A != 0 or bits("empty") & 0xA5 != 0
        time.sleep(0.002)
    check("2 % of all bytes damaged for 10 s: never a wrong place", wrong == 0,
          f"{pin('telegrams') - before} good telegrams, {pin('bad-bytes')} bytes thrown away")
    term.noise = 0
    check("clean again", until(lambda: shows(0xA5), 3) is not None)

    rack.off()
    check("rack without power: link lost", until(nothing, 1) is not None)
    rack.places = 0x18
    rack.on()
    t = until(lambda: shows(0x18), 5)
    check("rack back with other tools", t is not None, f"after {t:.2f} s" if t else "")

    term.c["slave-oper"] = False
    check("terminal leaves OP: link lost", until(nothing, 0.2) is not None and pin("state") == 0)
    term.c["slave-oper"] = True
    check("terminal back in OP", until(lambda: shows(0x18), 3) is not None)

    losses = pin("link-losses")
    time.sleep(10)
    check("10 s undisturbed: no loss", pin("link-losses") == losses and shows(0x18))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        rack = Rack(*build(tmp))
        subprocess.run(["halrun", "-U"], capture_output=True, start_new_session=True)
        subprocess.run(["realtime", "start"], check=True)
        try:
            term = Terminal(rack)
            sh("loadrt", "threads", "name1=t", "period1=1000000")
            sh("loadrt", "rack_link")
            sh("addf", "rack-link", "t")
            for a, b in ([(f"rack-link.{n}", f"el6001.{n}") for n in
                          ["transmit-request", "receive-accepted", "init-request", "transmit-accepted", "receive-request",
                           "init-accepted", "slave-oper", "in-length", "out-length"]
                          + [f"in-data-{i:02}" for i in range(22)] + [f"out-data-{i:02}" for i in range(7)]]):
                sh("net", a.split(".")[1], a, b)
            sh("start")
            rack.on()
            term.start()
            tests(rack, term)
            print("all passed" if not failed else f"{failed} FAILED", flush=True)
        finally:
            if rack.process:
                rack.process.kill()
            for cmd in (["halcmd", "stop"], ["halcmd", "unloadrt", "all"]):
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.stdout.flush()
    os._exit(bool(failed))


main()
