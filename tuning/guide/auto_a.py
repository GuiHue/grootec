"""LinuxCNC without the user, for A alone: start it, switch on, home, close it again. Used by `tune.py auto PLAN.json`.

Decided by the user on Dec 28, 2026: A may run like this as long as X, Y and Z are locked in the configuration. For X, Y and Z
nothing changes: there the user starts LinuxCNC and every program.

Locked means: tune-a.ini homes the joints 0 to 3 where they stand and holds them there with limits of +-1 mm. Their motors are on and
hold. Checked in the file before the start, in the running LinuxCNC before the machine is switched on, and while it is on by
looking whether they really stand still.

Whatever ends a run in an unexpected way (E-stop, F2, a moved axis) stops the automatic mode until the user agrees to go on:
somebody who presses the E-stop must not see the machine start again by itself.
"""
import contextlib
import os
import re
import signal
import subprocess
import time
from pathlib import Path

import runner
from runner import Mill, Problem

INI = runner.TUNING / "tune-a.ini"
STOPPED = runner.TUNING / ".auto-stopped"      # reason of an unexpected end
PINNED = 1.001         # mm, limits of a locked axis: +-1 in tune-a.ini since Dec 28, 2026 (gen.py)
STILL = 0.5            # mm a locked axis may give way, e.g. Z when its brake opens
START, BUS, ON, HOME, CLOSE = 90, 60, 15, 60, 30          # s
LOCKFILE = Path("/tmp/linuxcnc.lock")                      # of the start script linuxcnc
LOCKED = {"x": (0,), "y": (1, 2), "z": (3,)}


def section(text, name):
    m = re.search(rf"^\[{name}\][^\n]*\n(.*?)(?=^\[|\Z)", text, re.M | re.S)
    return dict(re.findall(r"^[ \t]*(\w+)[ \t]*=[ \t]*([^\s#;]+)", m[1], re.M)) if m else {}


def unlocked(path=None):
    """What keeps X, Y and Z from being locked in this configuration. [] = all three are locked."""
    text, out = Path(path or INI).read_text(encoding="utf-8"), []
    if section(text, "KINS").get("KINEMATICS") != "trivkins" or section(text, "TRAJ").get("COORDINATES") != "XYYZA":
        out.append("the joints are not X, Y, Y, Z, A")

    def number(values, key, default=None):
        try:
            return float(values.get(key, default))
        except (TypeError, ValueError):
            return float("inf")
    for a, joints in LOCKED.items():
        for name in (f"AXIS_{a.upper()}", *(f"JOINT_{j}" for j in joints)):
            v = section(text, name)
            out += [f"[{name}] {k} = {v.get(k)}" for k in ("MIN_LIMIT", "MAX_LIMIT") if not abs(number(v, k)) <= PINNED]
            if name.startswith("JOINT"):              # missing = 0 = home in place, that is LinuxCNC's default
                out += [f"[{name}] {k} = {v.get(k)}" for k in ("HOME_SEARCH_VEL", "HOME_LATCH_VEL", "HOME_OFFSET", "HOME") if number(v, k, 0) != 0]
                if v.get("HOME_USE_INDEX", "NO").upper() not in ("NO", "FALSE", "0"):
                    out.append(f"[{name}] HOME_USE_INDEX = {v['HOME_USE_INDEX']}")
    return out


def not_allowed(plan):
    """Why this plan must not run without the user, None = it may. Also asked by .claude/hooks/guard_params.py."""
    if STOPPED.exists():
        return f"The automatic mode was stopped: {STOPPED.read_text(encoding='utf-8').strip()} Only the user can release it: ./guide/tune.py auto --resume"
    if any(not str(c).startswith("a:") for c in plan["changes"]):
        return "This plan changes another drive than A. The automatic mode is for A alone."
    run = plan.get("run")
    if run:
        program = Path(run["program"]).stem.removeprefix("guide_")
        if program not in runner.REACH or runner.solo(program) != "a":
            return "This plan runs a program that is not for A. The automatic mode is for A alone."
        if run != runner.run_block(program):
            return "Program or travel of A have changed since the plan. Plan again: guide/tune.py plan"
    if open_ := unlocked():
        return "X, Y and Z are not all locked in tune-a.ini: " + "; ".join(open_)
    return None


class Auto:
    """One LinuxCNC of our own. Never touches one that somebody else has started."""

    def __init__(self, say):
        self.say, self.proc, self.mill, self.stand, self.beat = say, None, None, None, False

    def ready(self):
        """Refuse before anything is written or started."""
        if Mill.running():
            raise Problem("LinuxCNC is already running and was not started by this command. Close it first.")
        if LOCKFILE.exists():                                # its start script would open a window and wait for an answer
            raise Problem(f"LinuxCNC is just closing or has crashed before: {LOCKFILE} exists. If it stays, start and close LinuxCNC once by hand.")
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            raise Problem("LinuxCNC needs a screen, DISPLAY is not set. Start Claude Code in a terminal on the desktop of the mill's computer.")

    def wait(self, what, seconds, done):
        t0 = time.time()
        while time.time() - t0 < seconds:
            self.watch()
            if done():
                return
            time.sleep(0.2)
        raise Problem(f"{what} (waited {seconds} s).", moved=self.stand is not None)

    def start(self):
        """LinuxCNC up, checked, switched on and homed. A is at 0 afterwards."""
        if open_ := unlocked():
            raise Problem("X, Y and Z are not all locked in tune-a.ini: " + "; ".join(open_))
        self.say("Starting LinuxCNC for A.")
        self.began = time.time()
        self.proc = subprocess.Popen(["./run-a.sh"], cwd=runner.TUNING, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            self.wait("LinuxCNC doesn't start", START, self.answers)
        except Problem as e:
            raise Problem(f"{e} {self.messages()}") from None
        m, c = self.mill, self.mill.c
        self.check_running()
        self.wait("Not all EtherCAT slaves are in operation", BUS, lambda: m.getp("lcec.all-op") == "TRUE")
        if m.getp("lcec.0.DI2.din-2") != "TRUE":
            raise Problem("The E-stop is pressed.")
        c.state(m.l.STATE_ESTOP_RESET)
        self.wait("The E-stop can't be reset", ON, lambda: not self.poll().estop)
        self.stand = self.places()                          # from here on the locked axes are watched
        c.state(m.l.STATE_ON)
        self.wait("The machine doesn't switch on", ON, lambda: self.poll().enabled)
        time.sleep(1)                                       # the brake of Z opens
        self.watch()
        self.say("Machine on. X, Y and Z are locked and stand still. A homes.")
        m.setp("tune-guard.heartbeat", 0)
        m.setp("tune-guard.armed", 1)                       # if this script dies while A looks for its switch, the guard switches off
        c.mode(m.l.MODE_MANUAL)
        c.wait_complete(5)
        c.teleop_enable(0)
        c.wait_complete(5)
        c.home(-1)
        self.wait("A doesn't find its home switch", HOME, lambda: all(self.poll().homed[:5]) and m.s.inpos)
        m.setp("tune-guard.armed", 0)
        return m

    def messages(self):
        """The end of what LinuxCNC's start script has written. Without a terminal it goes there."""
        files = [f for f in Path("/tmp").glob("linuxcnc.debug.*") if f.stat().st_mtime >= self.began]
        lines = [ln for f in files for ln in f.read_text(errors="replace").splitlines() if ln.strip()]
        return "Its last messages: " + " | ".join(lines[-6:]) if lines else "It has left no message."

    def run(self):
        """What the user does with R. The program is loaded, the area is set, the recorder runs."""
        self.watch()
        self.mill.c.auto(self.mill.l.AUTO_RUN, 0)

    def answers(self):
        if self.proc.poll() is not None:
            raise Problem("LinuxCNC has ended by itself.")
        if not Mill.running() or Mill.getp("tune-guard.ok") is None or Mill.getp("halui.machine.is-on") is None:
            return False
        try:
            self.mill = Mill()
        except (RuntimeError, runner.mill_error()):          # task isn't up yet
            return False
        return bool(self.poll().ini_filename)

    def poll(self):
        self.mill.s.poll()
        return self.mill.s

    def check_running(self):
        """The same as unlocked(), but of what LinuxCNC has really loaded."""
        if Path(self.poll().ini_filename).resolve() != INI.resolve():
            raise Problem(f"LinuxCNC runs {self.mill.s.ini_filename}, not {INI.name}.")
        for pin in (f"ini.{n}.{k}_limit" for a, joints in LOCKED.items() for n in (a, *joints) for k in ("min", "max")):
            v = Mill.getp(pin)
            if v is None or not abs(float(v)) <= PINNED:
                raise Problem(f"X, Y and Z are not all locked in the running LinuxCNC: {pin} = {v}")

    def places(self):
        """Motor positions of the joints 0 to 3 in mm. Homing doesn't change them."""
        return [float(v) if (v := Mill.getp(f"cia402.{j}.pos-fb")) else float("nan") for j in range(4)]

    def check_still(self):
        for name, was, now in zip(("X", "Y1", "Y2", "Z"), self.stand, self.places()):
            if not abs(now - was) <= STILL:                  # also when the position can't be read
                raise Problem(f"{name} is locked but has moved by {now - was:.2f} mm. The machine is switched off.", moved=True)

    def watch(self):
        """Every 0.2 s from switching on to the end of homing. During the program runner._execute does the same."""
        if self.stand is None:
            return
        self.check_still()
        t = self.mill.trip()
        if t:
            raise Problem(f"GUARD TRIPPED: {t[1]}. The machine is off.", moved=True, trip=t[0])
        self.beat = not self.beat
        self.mill.setp("tune-guard.heartbeat", int(self.beat))

    def close(self):
        """Machine off, LinuxCNC closed. Only the one started here."""
        if not self.proc:
            return
        if self.mill:
            try:
                c = self.mill.c
                c.abort()
                c.state(self.mill.l.STATE_OFF)
                c.wait_complete(5)
            except (RuntimeError, runner.mill_error()):       # already gone
                pass
        def quit_axis():      # as if the window was closed: the start script then cleans up. Only in our session (-s). axis-remote depends on the X server's rights
            subprocess.run(["pkill", "-TERM", "-s", str(self.proc.pid), "-x", "axis"], capture_output=True, timeout=15)
        for stop, seconds in ((quit_axis, CLOSE), (lambda: os.killpg(self.proc.pid, signal.SIGTERM), CLOSE), (lambda: os.killpg(self.proc.pid, signal.SIGKILL), 10)):
            t0 = time.time()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                stop()
            while time.time() - t0 < seconds:
                if self.proc.poll() is not None and not Mill.running():
                    self.proc = None
                    return
                time.sleep(0.5)
        raise Problem("LinuxCNC doesn't close. Please close it by hand.")
