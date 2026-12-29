"""One approved test run: values into the drives, wait for the user's homing, load the program, record and watch it.

Used by `tune.py step PLAN.json --write`: it never starts motion, the user presses Cycle Start. For A alone also by `tune.py auto PLAN.json`:
there auto_a.py starts and homes LinuxCNC and the program starts by itself, as long as X, Y and Z are locked in tune-a.ini.
Texts are English, reasons of an abort also go to toolcrib.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TUNING = HERE.parent
WAITING = TUNING / ".waiting-program"      # read by run-xy.sh, see announced()
MARGIN = 40          # mm the permitted area stays away from the travel limits of tune-xy.ini
OUT = 10             # mm the area is wider than what the program does
PARK, PARK_MIN = 10, 5            # X and Y after the recording (last lines of nc/guide_*.ngc), and the area's lower end for it, mm
PARK_PIN = "motion.digital-in-00"        # the program waits for it before it parks; free in tune-xy.ini
WAIT_HOME = 900      # s for: start LinuxCNC, machine on, home all
# what each program reaches in machine coordinates (nc/guide_*.ngc, compared by check_program), highest feed
REACH = {"x": ({"x": (236, 436), "y": (50, 50)}, 9000), "y": ({"x": (336, 336), "y": (527, 727)}, 9000),
         "xy": ({"x": (286, 386), "y": (577, 677)}, 8000), "validate": ({"x": (100, 570), "y": (200, 1050)}, 6000),
         "x_large": ({"x": (100, 570), "y": (50, 50)}, 9000), "y_large": ({"x": (336, 336), "y": (200, 1050)}, 9000),
         "z": ({"z": (-90, -20)}, 6000), "z_large": ({"z": (-180, -20)}, 6000),
         "a": ({"a": (0, 90)}, 12000), "a_large": ({"a": (0, 720)}, 12000)}          # deg, deg/min
MARGINS = {"z": 10, "a": 5}          # instead of MARGIN
TRIPS = {1: "torque too high", 2: "following error too large", 3: "axis oscillates", 4: "left the permitted area",
         5: "start script stopped answering"}
JOINTS = {"x": (0,), "y": (1, 2), "z": (0,), "a": (0,)}       # inputs of the guard. In guard-z.hal and guard-a.hal Z or A is on input 0, so LinuxCNC's own message says X
AXIS = {0: "X", 1: "Y1", 2: "Y2", 3: "Z"}


class Problem(Exception):
    """Text for the user. moved = the axes may have moved in this run."""

    def __init__(self, text, moved=False, trip=None):
        super().__init__(text)
        self.moved, self.trip = moved, trip


def program_file(program):
    return TUNING / "nc" / f"guide_{program}.ngc"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def axes(program):
    """The axes that move, as the ini files name them."""
    return tuple(REACH[program][0])


def solo(program):
    """z or a when the program moves only that axis, else None"""
    return None if "x" in axes(program) else axes(program)[0]


def config(program):
    """Which tune-*.ini and run-*.sh this program needs."""
    return solo(program) or "xy"


def travel(program="xy"):
    """Travel limits of the axes in the tuning configuration of this program."""
    text, out = (TUNING / f"tune-{config(program)}.ini").read_text(encoding="utf-8"), {}
    for a in axes(program):
        body = re.search(rf"^\[AXIS_{a.upper()}\]\n(.*?)(?=^\[|\Z)", text, re.M | re.S)[1]
        out[a] = [float(re.search(rf"^\s*{k}\s*=\s*(\S+)", body, re.M)[1]) for k in ("MIN_LIMIT", "MAX_LIMIT")]
    return out


def area(program):
    """{axis: [min, max]} in machine coordinates. Refuses a program that needs more than the travel minus MARGIN."""
    reach, out = REACH[program][0], {}
    for a, (lo, hi) in travel(program).items():
        margin = MARGINS.get(a, MARGIN)
        least, most = lo + margin, hi - margin
        if reach[a][0] < least or reach[a][1] > most:
            raise Problem(f"Program {program} moves {a.upper()} {reach[a][0]} to {reach[a][1]}, allowed is {least:.0f} to {most:.0f}.")
        out[a] = [round(max(least, reach[a][0] - OUT), 2), round(min(most, reach[a][1] + OUT), 2)]
    return out if solo(program) else {**out, "z": [-0.5, 0.5]}


def check_program(program):
    """Cheap look at the program file, on every plan: no position and no feed beyond REACH, and the known last lines. This replaces
    running the tests on the mill after a change to the G-code."""
    head, end, tail = program_file(program).read_text(encoding="utf-8").partition("\nM68 E1 Q0\n")
    code = [ln for ln in (re.sub(r"\(.*?\)", "", ln).strip() for ln in tail.splitlines()) if ln]
    if solo(program):                                                    # ends where it is
        if not end or code != ["M2"]:
            raise Problem(f"guide_{program}.ngc: the last lines (end of the recording) were changed.")
    elif not end or code != ["M66 P0 L3 Q20", "o900 if [#5399 EQ 1]", "F6000", f"G53 G1 X{PARK} Y{PARK}", "o900 endif", "M2"]:
        raise Problem(f"guide_{program}.ngc: the last lines (end of the recording, way to X{PARK} Y{PARK}) were changed.")
    reach, fmax = REACH[program]
    known, seen = {}, {a: [] for a in reach}

    def value(text):
        text = re.sub(r"#<(\w+)>", lambda m: str(known[m[1]]), text).replace("[", "(").replace("]", ")")
        if not re.fullmatch(r"[-+*/(). \d]+", text):
            raise KeyError(text)
        return float(eval(text, {"__builtins__": {}}))                  # digits and + - * / only, see above
    inside_sub = False
    for raw in head.splitlines():
        ln = re.sub(r"\(.*?\)", "", raw).strip()
        if re.fullmatch(r"o<\w+> (sub|endsub)", ln):
            inside_sub = ln.endswith(" sub")
        if inside_sub or not ln:
            continue
        try:
            if m := re.fullmatch(r"#<(\w+)>\s*=\s*(.+)", ln):
                if m[1] not in known:                                    # later ones only count loops
                    known[m[1]] = value(m[2])
            elif m := re.match(r"o<guide_\w+> call \[(.+?)\]\s+\[(.+?)\]\s", ln):
                for a, c in zip("xy", (value(m[1]), value(m[2]))):
                    seen[a] += [c - 50, c + 50]                         # the longest line and the largest circle
            elif ln.startswith("G53 G1 "):
                for a, v in re.findall(r"([XYZA])(\[.*?\]|[^XYZA]+)", ln[7:]):
                    seen[a.lower()].append(value(v.strip()))            # KeyError: an axis this program must not move
            elif re.search(r"\bG(0?[0-3]|28|30|38\.\d|53|8[1-9]|92)\b|[XYZA]", ln):
                raise KeyError(ln)
            elif (m := re.fullmatch(r"F(.+)", ln)) and "#<k>" not in ln and value(m[1]) > fmax:
                raise Problem(f"guide_{program}.ngc: feed {ln} is higher than {fmax}.")
        except KeyError:
            raise Problem(f"guide_{program}.ngc: this line can't be checked: {ln}") from None
    for a, v in seen.items():
        if not v or min(v) < reach[a][0] - 0.01 or max(v) > reach[a][1] + 0.01:
            raise Problem(f"guide_{program}.ngc moves {a.upper()} {min(v, default=0):g} to {max(v, default=0):g}, registered is {reach[a][0]} to {reach[a][1]} "
                          "(REACH in guide/runner.py).")


def run_block(program):
    check_program(program)
    f = program_file(program)
    if solo(program) == "a":
        return {"program": f"nc/{f.name}", "program_sha256": sha(f), "axes": "A. X, Y and Z stay where they are, their motors hold", "max_feed": f"{REACH[program][1]} deg/min",
                "area_abs_mm": area(program), "before": "No workpiece in the chuck, jaws closed, everything free to turn, tool well clear. E-stop in hand",
                "after": f"A stops at A{REACH[program][0]['a'][0]}"}
    if "z" in axes(program):
        low = area(program)["z"][0]
        return {"program": f"nc/{f.name}", "program_sha256": sha(f), "axes": "Z. X and Y stay where they are, their motors hold", "max_feed": f"{REACH[program][1]} mm/min",
                "area_abs_mm": area(program), "before": f"No tool in the spindle, nothing under the spindle nose down to Z{low:g}. E-stop in hand",
                "after": f"Z stops at Z{REACH[program][0]['z'][1]}"}
    return {"program": f"nc/{f.name}", "program_sha256": sha(f),
            "axes": {"x": "X", "y": "Y1 + Y2", "x_large": "X", "y_large": "Y1 + Y2"}.get(program, "X, Y1 + Y2")
            + ("" if program in ("xy", "validate") else ". Before that X and Y move at 50 mm/s to X336 " + ("Y50" if program[0] == "x" else "Y627")),
            "max_feed": f"{REACH[program][1]} mm/min", "area_abs_mm": area(program),
            "before": "Table clear, no tool in the spindle, Z at the top. E-stop in hand",
            "after": f"After a complete recording X and Y move at 100 mm/s to X{PARK} Y{PARK}, for this the range from {PARK_MIN} mm applies"}


def check_run_block(program, run):
    """The plan must still describe exactly what this version of the files would do."""
    if run != run_block(program):
        raise Problem("Program, travel or version have changed since the plan. Please plan again: guide/tune.py plan")


# ------------------------------------------------------------------ LinuxCNC

class Mill:
    """LinuxCNC as this script needs it. hal pins through halcmd: no HAL component of our own is left behind."""

    def __init__(self):
        import linuxcnc
        self.l, self.s, self.c = linuxcnc, linuxcnc.stat(), linuxcnc.command()
        self.s.poll()

    @staticmethod
    def running():
        return Mill.getp("motion.motion-enabled") is not None

    @staticmethod
    def getp(pin):
        r = subprocess.run(["halcmd", "getp", pin], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else None

    @staticmethod
    def setp(pin, value):
        r = subprocess.run(["halcmd", "setp", pin, str(value)], capture_output=True, text=True, timeout=10)
        if r.returncode:
            raise Problem(f"HAL pin {pin} can't be set: {r.stderr.strip()}")

    def trip(self):
        """(code, text) if the guard has tripped, else None"""
        if self.getp("tune-guard.ok") == "TRUE":
            return None
        code = int(self.getp("tune-guard.code") or 0)
        axis = AXIS.get(int(self.getp("tune-guard.joint") or -1), "")
        if axis == "X":
            axis = {"xy": "X"}.get(self.config(), self.config().upper())
        return code, f"{TRIPS.get(code, 'unknown')} {axis} (value {float(self.getp('tune-guard.value') or 0):.1f})"

    def stop_early(self):
        """The program is visible before the recorder and the guard are ready. Started too early it must not go on."""
        s, l = self.s, self.l
        s.poll()
        if s.interp_state == l.INTERP_IDLE or not Path(s.file or "").name.startswith("guide_") or s.task_mode != l.MODE_AUTO:
            return False
        c = l.command()
        c.abort()
        c.wait_complete(5)
        c.error_msg("Started too early and stopped. Wait for the message 'Recording ready'.")
        return True

    def config(self):
        """The running tune-*.ini: axes that aren't tuned are held by their limits."""
        return "z" if float(self.getp("ini.z.min_limit") or 0) < -1 else "a" if float(self.getp("ini.a.max_limit") or 0) > 1 else "xy"

    def missing(self, program="xy"):
        """What the user still has to do before the run, None = ready."""
        s, l, alone = self.s, self.l, solo(program)
        s.poll()
        if self.config() != config(program):
            raise Problem(f"LinuxCNC runs another tuning configuration. Close it and start it with ./run-{config(program)}.sh.")
        if self.getp("tune-guard.ok") is None:
            raise Problem(f"LinuxCNC isn't running the tuning configuration with the guard. Close LinuxCNC and start it with ./run-{config(program)}.sh.")
        t = self.trip()
        if t:
            raise Problem(f"The guard already tripped while switching on or homing: {t[1]}.", moved=True, trip=t[0])
        if s.estop or not s.enabled:
            return "Reset the E-stop (F1) and switch the machine ON (F2)"
        if not all(s.homed[:s.joints]):
            return "Home all axes (Home All). " + {"z": "Z goes up", "a": "A turns to its switch"}.get(alone, "Z goes up first")
        if s.interp_state != l.INTERP_IDLE or not s.inpos:
            return "End the running motion or program"
        if not alone and abs(s.joint_actual_position[3]) > 0.4:
            raise Problem(f"Z is not at the top but at {s.joint_actual_position[3]:.1f} mm. No run.")
        if s.rotation_xy:
            return "Set the rotation of the work coordinate system to 0"
        return None


@contextlib.contextmanager
def announced(program):
    """While a step waits, ../run-xy.sh finds its program here and shows it at the start of LinuxCNC. The lock tells
    it that the step is alive: a file left behind by a crash loads nothing."""
    with open(WAITING, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:                                       # only a convenience: the step loads the program itself anyway
            yield
            return
        f.truncate(0)
        f.write(program_file(program).name + "\n")
        f.flush()
        try:
            yield
        finally:
            f.truncate(0)


def wait_ready(say, program="xy", timeout=WAIT_HOME):
    t0, told, mill = time.time(), None, None
    while time.time() - t0 < timeout:
        if not Mill.running():
            mill, need = None, f"Start LinuxCNC with ./run-{config(program)}.sh, then F1, F2 and Home All"
        else:
            try:
                mill = mill or Mill()
                if mill.stop_early():
                    say("STARTED TOO EARLY, the program is stopped: recording and guard weren't ready yet. Wait for the message.")
                need = mill.missing(program)
            except (ImportError, RuntimeError) as e:          # still starting up
                if isinstance(e, ImportError):
                    raise Problem("The Python module of LinuxCNC is missing. This command only runs on the mill's computer.") from None
                mill, need = None, "LinuxCNC is still starting"
            except mill_error() as e:
                mill, need = None, f"LinuxCNC is still starting ({e})"
        if need is None:
            return mill
        if need != told:
            say("YOUR TURN: " + need)
            told = need
        time.sleep(0.5)
    raise Problem(f"After {timeout // 60} minutes the machine wasn't ready. Nothing has moved.")


def mill_error():
    try:
        import linuxcnc
        return linuxcnc.error
    except (ImportError, AttributeError):
        return ()


def execute(program, limits, label, say, auto=None):
    """Record one program from start to end. Returns the csv path. The guard is armed only in between.
    auto: an auto_a.Auto that takes the user's part. Only for programs of A."""
    if auto and solo(program) != "a":
        raise Problem("The automatic mode is for A alone.")
    with open(Path(tempfile.gettempdir()) / f"groot-step-{os.getuid()}.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("A test run is already waiting or running. Finish or abort that one first.") from None
        if not auto:
            return _execute(program, limits, label, say)
        try:
            return _execute(program, limits, label, say, auto)
        except (Exception, KeyboardInterrupt) as e:
            raise e if isinstance(e, Problem) else Problem(f"Ended by {e!r}", moved=True) from None
        finally:
            auto.close()


def _execute(program, limits, label, say, auto=None):
    with announced(program):
        if auto:
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                auto.start()
            except KeyboardInterrupt:
                raise Problem("Aborted.", moved=auto.stand is not None) from None
        mill = wait_ready(say, program, *([10] if auto else []))
    l, s, c = mill.l, mill.s, mill.c
    rec, moved, old = None, False, {}
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        mill.setp(PARK_PIN, 0)
        c.mode(l.MODE_AUTO)
        c.wait_complete(5)
        c.feedrate(1.0)
        for a in axes(program):
            for k, i in (("min", 0), ("max", 1)):
                pin = f"ini.{a}.{k}_limit"
                old[pin] = mill.getp(pin)
                for j in JOINTS[a]:
                    mill.setp(f"tune-guard.{k}-{j}", limits[a][i])        # the guard stops the machine there
        c.program_open(str(program_file(program)))
        c.wait_complete(5)

        rec = subprocess.Popen(["./record.sh", program, label], cwd=TUNING, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, start_new_session=True)
        lines, csv = [], None
        for ln in rec.stdout:
            lines.append(ln.rstrip())
            m = re.match(r"recording to (\S+)", ln)
            if m:
                csv = TUNING / m[1]
                break
        if not csv:
            raise Problem("The recording doesn't start:\n  " + "\n  ".join(lines[-6:]))

        beat = False
        started = parked = False
        name = program_file(program).name
        if auto:
            say(f"Recording ready, {name} starts by itself.")
            c.display_msg(f"{name} is started by Claude. Only A moves.")
            auto.run()
        else:
            say(f"YOUR TURN: E-stop in hand. {name} is loaded, start it in LinuxCNC (R). Feed 100 %.")
            c.display_msg(f"Recording ready. Start {name} now (R).")
        while True:
            time.sleep(0.2)
            beat = not beat
            mill.setp("tune-guard.heartbeat", int(beat))
            s.poll()
            if auto and s.enabled:
                auto.check_still()
            if not started and s.interp_state != l.INTERP_IDLE:
                mill.setp("tune-guard.armed", 1)
                started = moved = True
                # LinuxCNC now refuses targets outside. Not before the start: AXIS would warn "program exceeds machine
                # minimum", because the way from X0 Y0 to the first position counts there.
                for a in axes(program):
                    for k, i in (("min", 0), ("max", 1)):
                        mill.setp(f"ini.{a}.{k}_limit", limits[a][i])
                say("Program running.")
            t = mill.trip()
            if t:
                raise Problem(f"GUARD TRIPPED: {t[1]}. The machine is off.", moved=True, trip=t[0])
            if not s.enabled:
                raise Problem("The machine was switched off.", moved=moved)
            if started and s.interp_state == l.INTERP_IDLE and s.inpos:
                break
            if rec.poll() is not None and rec.returncode:
                raise Problem("The recording has stopped: " + " ".join(rec.stdout.read().splitlines()[-2:]), moved=moved)
            if started and not parked and "x" in axes(program) and rec.poll() == 0:            # recording complete: open the way, the guard stays armed
                parked = True
                for a, js in (("x", (0,)), ("y", (1, 2))):
                    mill.setp(f"ini.{a}.min_limit", PARK_MIN)
                    for j in js:
                        mill.setp(f"tune-guard.min-{j}", PARK_MIN)
                time.sleep(0.2)                                       # LinuxCNC takes the new limits over
                mill.setp(PARK_PIN, 1)
                say(f"Recording complete. X and Y move to X{PARK} Y{PARK}, so that the next homing is faster.")
        mill.setp("tune-guard.armed", 0)                      # standing still again, nothing to watch over any more
        try:
            rest = rec.communicate(timeout=60)[0].splitlines()
        except subprocess.TimeoutExpired:
            raise Problem("The recording doesn't finish.", moved=True) from None
        if rec.returncode:
            raise Problem("Recording unusable. Did LinuxCNC show a message? " + " ".join(rest[-2:]), moved=True)
        return csv
    except KeyboardInterrupt:
        raise Problem("Aborted.", moved=moved) from None
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        # c.abort only when it didn't end by itself; harmless otherwise
        s.poll()
        if s.interp_state != l.INTERP_IDLE or not s.inpos:
            c.abort()
            c.wait_complete(5)
        for pin, v in [("tune-guard.armed", 0), (PARK_PIN, 0), *old.items()]:
            if v is not None:
                subprocess.run(["halcmd", "setp", pin, str(v)], capture_output=True, timeout=10)
        if rec and rec.poll() is None:
            os.killpg(rec.pid, signal.SIGINT)
            try:
                rec.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(rec.pid, signal.SIGKILL)
        signal.signal(signal.SIGINT, signal.default_int_handler)


def write_values(plan_file, out):
    """The approved values through write_params.py, which takes its own ticket and reads everything back."""
    r = subprocess.run([sys.executable, str(TUNING / "write_params.py"), "--plan", str(plan_file), "--write", "--json", str(out)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    text = (r.stdout + r.stderr).strip()
    if r.returncode:
        raise Problem(("The values were NOT written" if r.returncode == 1 else "ERROR WHILE WRITING, leave the machine OFF") + f":\n{text}")
    return text


def approved(plan_file):
    """The user's yes to exactly this file, once (tuning/approval.py, .claude/hooks/guard_params.py)."""
    sys.path.insert(0, str(TUNING))
    import approval
    return approval.take("run", Path(plan_file))
