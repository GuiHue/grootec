"""One approved test run: values into the drives, wait for the user's homing, start the recording and the program, watch it.

Used by `tune.py step PLAN.json --write` and nothing else. Also the only place that starts motion.
Texts are German (read at the machine).
"""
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
MARGIN = 40          # mm the permitted area stays away from the travel limits of tune-xy.ini
OUT = 10             # mm the area is wider than what the program does
WAIT_HOME = 900      # s for: start LinuxCNC, machine on, home all
COUNTDOWN = 10       # s between "everything is ready" and the first move
# what each program reaches in machine coordinates (nc/guide_*.ngc, checked by tests/test_runner.py), highest feed
REACH = {"x": ({"x": (236, 436), "y": (627, 627)}, 9000), "y": ({"x": (336, 336), "y": (527, 727)}, 9000),
         "xy": ({"x": (286, 386), "y": (577, 677)}, 8000), "validate": ({"x": (100, 570), "y": (200, 1050)}, 6000)}
TRIPS = {1: "Moment zu hoch", 2: "Schleppfehler zu groß", 3: "Achse schwingt", 4: "erlaubten Bereich verlassen",
         5: "Startskript hat nicht mehr geantwortet"}
AXIS = {0: "X", 1: "Y1", 2: "Y2", 3: "Z"}


class Problem(Exception):
    """German text. moved = the axes may have moved in this run."""

    def __init__(self, text, moved=False, trip=None):
        super().__init__(text)
        self.moved, self.trip = moved, trip


def program_file(program):
    return TUNING / "nc" / f"guide_{program}.ngc"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def travel():
    """Travel limits of X and Y in tune-xy.ini."""
    text, out = (TUNING / "tune-xy.ini").read_text(encoding="utf-8"), {}
    for a in ("x", "y"):
        body = re.search(rf"^\[AXIS_{a.upper()}\]\n(.*?)(?=^\[|\Z)", text, re.M | re.S)[1]
        out[a] = [float(re.search(rf"^\s*{k}\s*=\s*(\S+)", body, re.M)[1]) for k in ("MIN_LIMIT", "MAX_LIMIT")]
    return out


def area(program):
    """{axis: [min, max]} in machine coordinates. Refuses a program that needs more than the travel minus MARGIN."""
    reach, out = REACH[program][0], {}
    for a, (lo, hi) in travel().items():
        least, most = lo + MARGIN, hi - MARGIN
        if reach[a][0] < least or reach[a][1] > most:
            raise Problem(f"Programm {program} fährt {a.upper()} {reach[a][0]} bis {reach[a][1]}, erlaubt ist {least:.0f} bis {most:.0f}.")
        out[a] = [round(max(least, reach[a][0] - OUT), 2), round(min(most, reach[a][1] + OUT), 2)]
    return {**out, "z": [-0.5, 0.5]}


def run_block(program):
    f = program_file(program)
    return {"program": f"nc/{f.name}", "program_sha256": sha(f),
            "axes": {"x": "X", "y": "Y1 + Y2"}.get(program, "X, Y1 + Y2")
            + (". Vorher fahren X und Y mit 50 mm/s in die Mitte" if program in ("x", "y") else ""),
            "max_feed": f"{REACH[program][1]} mm/min", "area_abs_mm": area(program),
            "before": "Tisch leer, kein Werkzeug in der Spindel, Z oben. Not-Aus in der Hand"}


def check_run_block(program, run):
    """The plan must still describe exactly what this version of the files would do."""
    if run != run_block(program):
        raise Problem("Programm, Fahrbereich oder Fassung haben sich seit dem Plan geändert. Bitte neu planen: guide/tune.py plan")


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
            raise Problem(f"HAL-Pin {pin} lässt sich nicht setzen: {r.stderr.strip()}")

    def trip(self):
        """(code, text) if the guard has tripped, else None"""
        if self.getp("tune-guard.ok") == "TRUE":
            return None
        code = int(self.getp("tune-guard.code") or 0)
        axis = AXIS.get(int(self.getp("tune-guard.joint") or -1), "")
        return code, f"{TRIPS.get(code, 'unbekannt')} {axis} (Wert {float(self.getp('tune-guard.value') or 0):.1f})"

    def missing(self):
        """What the user still has to do before the run, None = ready."""
        s, l = self.s, self.l
        s.poll()
        if self.getp("tune-guard.ok") is None:
            raise Problem("In LinuxCNC läuft nicht die Tuning-Konfiguration mit der Abschaltung. LinuxCNC schließen und mit ./run-xy.sh starten.")
        t = self.trip()
        if t:
            raise Problem(f"Die Abschaltung hat schon beim Einschalten oder Referenzieren ausgelöst: {t[1]}.", moved=True, trip=t[0])
        if s.estop or not s.enabled:
            return "Not-Aus zurücksetzen (F1) und Maschine EIN (F2)"
        if not all(s.homed[:s.joints]):
            return "Alle Achsen referenzieren (Home All). Z fährt zuerst hoch"
        if s.interp_state != l.INTERP_IDLE or not s.inpos:
            return "Laufende Bewegung oder Programm beenden"
        if abs(s.joint_actual_position[3]) > 0.4:
            raise Problem(f"Z steht nicht oben, sondern bei {s.joint_actual_position[3]:.1f} mm. Kein Lauf.")
        if s.rotation_xy:
            return "Drehung des Werkstück-Koordinatensystems auf 0 setzen"
        return None


def wait_ready(say, timeout=WAIT_HOME):
    t0, told, mill = time.time(), None, None
    while time.time() - t0 < timeout:
        if not Mill.running():
            mill, need = None, "LinuxCNC mit ./run-xy.sh starten, dann F1, F2 und Home All"
        else:
            try:
                mill = mill or Mill()
                need = mill.missing()
            except (ImportError, RuntimeError) as e:          # still starting up
                if isinstance(e, ImportError):
                    raise Problem("Das Python-Modul von LinuxCNC fehlt. Dieser Befehl läuft nur am Maschinenrechner.") from None
                mill, need = None, "LinuxCNC startet noch"
            except mill_error() as e:
                mill, need = None, f"LinuxCNC startet noch ({e})"
        if need is None:
            return mill
        if need != told:
            say("JETZT DU: " + need)
            told = need
        time.sleep(0.5)
    raise Problem(f"Nach {timeout // 60} Minuten war die Maschine nicht bereit. Es ist nichts gefahren.")


def mill_error():
    try:
        import linuxcnc
        return linuxcnc.error
    except (ImportError, AttributeError):
        return ()


def execute(program, limits, label, say):
    """Record one program from start to end. Returns the csv path. The guard is armed only in between."""
    with open(Path(tempfile.gettempdir()) / f"groot-step-{os.getuid()}.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("Es wartet oder läuft schon ein Testlauf. Diesen zuerst zu Ende bringen oder abbrechen.") from None
        return _execute(program, limits, label, say)


def _execute(program, limits, label, say):
    mill = wait_ready(say)
    say(f"Alles bereit. Programm {program} startet in {COUNTDOWN} s. Not-Aus in die Hand. Abbrechen: Maschine AUS (F2)")
    mill.c.display_msg(f"Testlauf {program} startet in {COUNTDOWN} s. Abbrechen: F2")
    for _ in range(COUNTDOWN * 2):
        time.sleep(0.5)
        if mill.missing():
            raise Problem("Während des Countdowns abgebrochen. Es ist nichts gefahren.")

    l, s, c = mill.l, mill.s, mill.c
    rec, moved, old = None, False, {}
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        c.mode(l.MODE_AUTO)
        c.wait_complete(5)
        c.feedrate(1.0)
        for a, js in (("x", (0,)), ("y", (1, 2))):
            for k, i in (("min", 0), ("max", 1)):
                pin = f"ini.{a}.{k}_limit"
                old[pin] = mill.getp(pin)
                mill.setp(pin, limits[a][i])                  # LinuxCNC refuses targets outside
                for j in js:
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
            raise Problem("Die Aufzeichnung startet nicht:\n  " + "\n  ".join(lines[-6:]))

        beat = False
        mill.setp("tune-guard.heartbeat", int(beat))
        mill.setp("tune-guard.armed", 1)
        if mill.missing():
            raise Problem("Die Maschine ist nicht mehr bereit. Es ist nichts gefahren.")
        moved = True
        c.auto(l.AUTO_RUN, 0)
        say("Programm läuft.")
        t0, started = time.time(), False
        while True:
            time.sleep(0.2)
            beat = not beat
            mill.setp("tune-guard.heartbeat", int(beat))
            s.poll()
            t = mill.trip()
            if t:
                raise Problem(f"ABSCHALTUNG: {t[1]}. Die Maschine ist aus.", moved=True, trip=t[0])
            if not s.enabled:
                raise Problem("Die Maschine wurde während des Laufs ausgeschaltet.", moved=True)
            if s.interp_state != l.INTERP_IDLE:
                started = True
            elif started and s.inpos:
                break
            elif not started and time.time() - t0 > 10:
                raise Problem("LinuxCNC hat das Programm nicht gestartet. Meldung in LinuxCNC beachten.", moved=True)
            if rec.poll() is not None and rec.returncode:
                raise Problem("Die Aufzeichnung ist während des Laufs ausgefallen.", moved=True)
        mill.setp("tune-guard.armed", 0)                      # standing still again, nothing to watch over any more
        try:
            rest = rec.communicate(timeout=60)[0].splitlines()
        except subprocess.TimeoutExpired:
            raise Problem("Die Aufzeichnung wird nicht fertig.", moved=True) from None
        if rec.returncode:
            raise Problem("Aufnahme unbrauchbar. Hat LinuxCNC eine Meldung gezeigt? " + " ".join(rest[-2:]), moved=True)
        return csv
    except KeyboardInterrupt:
        raise Problem("Abgebrochen.", moved=moved) from None
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        # c.abort only when it didn't end by itself; harmless otherwise
        s.poll()
        if s.interp_state != l.INTERP_IDLE or not s.inpos:
            c.abort()
            c.wait_complete(5)
        for pin, v in [("tune-guard.armed", 0), *old.items()]:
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
        raise Problem(("Die Werte wurden NICHT geschrieben" if r.returncode == 1 else "FEHLER BEIM SCHREIBEN, Maschine AUS lassen") + f":\n{text}")
    return text


def approved(plan_file):
    """The user's yes to exactly this file, once (tuning/approval.py, .claude/hooks/guard_params.py)."""
    sys.path.insert(0, str(TUNING))
    import approval
    return approval.take("run", Path(plan_file))
