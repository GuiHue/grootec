#!/usr/bin/env python3
"""Quick check of the axes: has anything changed since the reference?

    check/check.py run          X and then Y, about 8 minutes
    check/check.py run x        only X (or: y)
    check/check.py run --large  the large range, X 100..570 and Y 200..1050, after a clean small check
    check/check.py send         sends checks that toolcrib doesn't have yet

Records one run of nc/check_<program>.ngc (x, y, x_large, y_large), evaluates it with guide/metrics.py, keeps it in check/runs/ and
sends it to toolcrib, which compares it with the reference and shows the history.

It never moves the machine and never writes to a drive: YOU start the program in LinuxCNC with Cycle Start.
Without toolcrib nothing is lost: the check stays here and `send` delivers it later.

Address and token of toolcrib: ~/.config/groot/toolcrib.json  {"url": "http://...:8080", "token": "..."}
or the environment variables TOOLCRIB_URL and TOOLCRIB_TOKEN. Needs python3-numpy.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TUNING = HERE.parent
sys.path.insert(0, str(TUNING / "guide"))
import metrics  # noqa: E402

RUNS = Path(os.environ.get("CHECK_RUNS") or HERE / "runs")
CONFIG = Path.home() / ".config" / "groot" / "toolcrib.json"      # the guided tuning uses the same file
MACHINE = "groot"
# warm-up of nc/check_*.ngc: strokes, from, to (machine coordinates), mm/s
WARMUP = {"x": (54, 236, 436, 100), "y": (54, 527, 727, 100), "x_large": (24, 100, 570, 100), "y_large": (14, 200, 1050, 100)}
PAUSE = 3               # s the axis may stand still during the warm-up (feed hold)

AXES = {"x": "X", "y1": "Y1", "y2": "Y2", "gantry": "Portal"}
METRICS = {"friction_pct": "Reibung (%)", "inertia_ratio": "Bewegte Masse (x)", "lag_ms": "Nachlauf (ms)",
           "overshoot_um": "Überschwingen (µm)", "vib_pct": "Schwingen (%)", "peak_torque_pct": "Spitzenmoment (%)",
           "skew_um": "Y1 gegen Y2, Weg (µm)", "fight_pct": "Y1 gegen Y2, Moment (%)",
           "spot_pct": "Schwergängigste Stelle (%)", "map_change_pct": "Karte gegen Referenz (%)", "play_mm": "Leerweg (mm)",
           "friction_share": "Reibung, schwach zu stark"}
STATUS = {"ok": "ok", "creep": "schleicht weg", "warn": "AUFFÄLLIG", "bad": "STARK VERÄNDERT", None: "-"}
VERDICT = {
    "ok": "Alles wie in der Referenz.",
    "creep": "Noch in der Toleranz, aber drei Checks in Folge in dieselbe Richtung. Beobachten.",
    "warn": "AUFFÄLLIG: mindestens ein Wert liegt außerhalb der Toleranz.",
    "bad": "STARK VERÄNDERT: mindestens ein Wert liegt weit außerhalb der Toleranz.",
    "not_comparable": "Nicht vergleichbar mit der Referenz.",
    "no_reference": "Noch keine Referenz. In toolcrib unter 'Axes' diesen Check als Referenz setzen.",
    "reference": "Das ist die Referenz.",
}


class Failed(Exception):
    pass


# ------------------------------------------------------------------ recording

def record(axis):
    """Runs record.sh until the program has ended. Returns the recording."""
    folder = tempfile.mkdtemp(prefix="check-")      # no tuning session here: record.sh then only checks Y1 against Y2
    cmd = [str(TUNING / "record.sh"), axis, "check"]
    out = None
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, env={**os.environ, "TUNE_SESSIONS": folder}) as p:
            old = signal.signal(signal.SIGINT, signal.SIG_IGN)      # Ctrl-C reaches record.sh, which cleans up and ends
            try:
                for line in p.stdout:
                    m = re.match(r"recording to (.*\.csv)$", line)
                    if m:
                        out = TUNING / m[1]
                        print(f"\n>>> Jetzt in LinuxCNC nc/check_{axis}.ngc laden und mit Cycle Start starten.\n"
                              + "    GROSSER BEREICH: X 100 bis 570 oder Y 200 bis 1050. Ganzer Weg frei?\n" * axis.endswith("_large") +
                              "    GANZER WEG: X 40 bis 630 oder Y 40 bis 1210. Alles frei?\n" * axis.startswith(("travel_", "grid_")) +
                              "    Tisch frei, Vorschub-Override 100 %, Hand am Not-Aus. Abbrechen: Strg-C", flush=True)
                    elif line.startswith("program is running"):
                        print("Programm läuft ...", flush=True)
                    elif line.startswith("!!"):
                        print(line, end="", flush=True)
            finally:
                signal.signal(signal.SIGINT, old)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if p.returncode or out is None:
        discard(out)
        raise Failed("Keine brauchbare Aufnahme (Grund siehe oben). Es wurde nichts gespeichert.")
    return out


def discard(csv):
    """Removes a recording that record.sh made for this check."""
    if csv:
        csv.unlink(missing_ok=True)
        csv.with_suffix(".params.json").unlink(missing_ok=True)


def check_warmup(csv, axis):
    """The program does the warm-up itself. This finds a changed feed override or a long feed hold in it."""
    names = metrics.COLS
    cols = [names.index("seg"), names.index("x_pos_cmd" if axis[0] == "x" else "y1_pos_cmd")]
    seg, pos = np.loadtxt(csv, skiprows=1, usecols=cols, unpack=True)
    pos = pos[:int(np.argmax(seg != 0))]
    speed = np.abs(np.diff(pos)) / 0.001
    fast = np.where(speed > 1)[0]
    strokes, lo, hi, feed = WARMUP[axis]
    length = hi - lo
    way = np.abs(np.diff(pos))[speed > feed * 0.6].sum()        # the way to the start is driven at half the speed
    if way < 0.93 * strokes * length:       # up to 4 % of each stroke is speeding up and slowing down
        raise Failed(f"Das Warmfahren fehlt oder lief zu langsam ({way:.0f} statt {strokes * length} mm mit vollem Vorschub).")
    first, last = np.where(speed > feed * 0.6)[0][[0, -1]]
    top = float(np.median(speed[first:last][speed[first:last] > feed * 0.6]))
    if abs(top / feed - 1) > 0.02:
        raise Failed(f"Warmfahren mit {top * 60:.0f} statt {feed * 60} mm/min: Vorschub-Override muss 100 % sein.")
    still = (last - first - np.count_nonzero((fast >= first) & (fast <= last))) / 1000
    if still > PAUSE:
        raise Failed(f"Das Warmfahren war {still:.0f} s lang angehalten.")


def store(csv, axis, note=""):
    """Evaluates the recording and keeps it. Returns the folder of the check."""
    try:
        check_warmup(csv, axis)
        m = metrics.evaluate(csv)
    except metrics.Unusable as e:
        raise Failed(f"Aufnahme unbrauchbar: {e}") from None
    if m["program"] != axis:
        raise Failed(f"Es lief das Programm für {m['program']}, nicht für {axis}.")
    stamp = re.search(r"(\d{8}-\d{6})\.csv$", csv.name)[1]
    at = datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").astimezone()
    try:
        drives = json.loads(csv.with_suffix(".params.json").read_text())["drives"]
        # P2.030 only says whether changes are temporary. It doesn't change how the drive moves.
        params = {d: {p: v for p, v in values.items() if p != "P2.030"} for d, values in drives.items()}
    except (OSError, ValueError, KeyError, AttributeError):
        params = {}
    nc = TUNING / "nc" / f"check_{axis}.ngc"
    doc = {"schema": 1, "id": f"check-{axis}-{stamp}", "machine": MACHINE, "kind": "check",
           "at": at.isoformat(), "params": params, "metrics": m, "note": note,
           "program": {"name": f"check_{axis}", "version": m["version"], "sha256": hashlib.sha256(nc.read_bytes()).hexdigest()}}
    folder = RUNS / doc["id"]
    folder.mkdir(parents=True)
    with open(csv, "rb") as f, gzip.open(folder / "recording.csv.gz", "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    write(folder / "run.json", json.dumps(doc, ensure_ascii=False, indent=1))      # last: with it the check is complete
    discard(csv)
    return folder


def write(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------ toolcrib

def server():
    try:
        conf = json.loads(CONFIG.read_text())
    except FileNotFoundError:
        conf = {}
    except (OSError, ValueError) as e:
        raise Failed(f"{CONFIG} ist nicht lesbar: {e}") from None
    url, token = os.environ.get("TOOLCRIB_URL") or conf.get("url"), os.environ.get("TOOLCRIB_TOKEN") or conf.get("token")
    if not url or not token:
        raise Failed(f"toolcrib ist nicht eingerichtet. Adresse und Token gehören in {CONFIG}: "
                     '{"url": "http://...:8080", "token": "..."}')
    return url.rstrip("/"), token


def call(method, path, data, kind, length=None):
    url, token = server()
    head = {"Authorization": f"Bearer {token}", "Content-Type": kind}
    if length is not None:
        head["Content-Length"] = str(length)
    try:
        with urllib.request.urlopen(urllib.request.Request(url + path, data=data, method=method, headers=head), timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise Failed(f"toolcrib lehnt ab ({e.code}): {e.read(500).decode(errors='replace')}") from None
    except (OSError, ValueError) as e:
        raise Failed(f"toolcrib ist nicht erreichbar: {e}") from None


def send(folder):
    """Sends one check. Sending twice is harmless. Returns toolcrib's comparison."""
    answer = call("POST", "/api/axis/runs", (folder / "run.json").read_bytes(), "application/json")
    raw = folder / "recording.csv.gz"
    with open(raw, "rb") as f:
        call("PUT", f"/api/axis/runs/{folder.name}/files/{raw.name}", f, "application/gzip", raw.stat().st_size)
    write(folder / "sent.json", json.dumps(answer, ensure_ascii=False, indent=1))
    return answer["result"]


def pending():
    return sorted((p.parent for p in RUNS.glob("*/run.json") if not (p.parent / "sent.json").exists()),
                  key=lambda f: f.name[-15:])


# ------------------------------------------------------------------ output

def num(v):
    return "-" if v is None else f"{v:.4g}".replace(".", ",")


def show_values(folder):
    m = json.loads((folder / "run.json").read_text())["metrics"]
    print(f"\n{folder.name}: gemessen und gespeichert in {folder}")
    for a, vals in [*m["axes"].items(), ("gantry", m["gantry"] or {})]:
        for k, name in METRICS.items():
            if k in vals:
                print(f"  {AXES[a]:7}{name:26}{num(vals[k]):>8}")
    for n in m["notes"]:
        print("  Hinweis:", n)


def show_result(name, r):
    print(f"\n{name}: {VERDICT[r['verdict']]}")
    for c in r["param_changes"]:
        print(f"  Antriebswert geändert: {AXES.get(c['drive'], c['drive'])} {c['param']}: {c['ref']} -> {c['value']}")
    for text in r["reasons"]:
        print("  " + text)
    if r["items"]:
        print(f"  {'':7}{'':26}{'jetzt':>8}{'Referenz':>10}{'erlaubt':>10}")
    for i in r["items"]:
        print(f"  {AXES.get(i['axis'], i['axis']):7}{METRICS.get(i['metric'], i['metric']):26}{num(i['value']):>8}{num(i['ref']):>10}"
              f"{('±' if i['both'] else '+') + num(i['tol']):>10}  {STATUS.get(i['status'], i['status'])}")


def deliver(folders):
    for i, f in enumerate(folders):
        try:
            r = send(f)
        except Failed as e:
            print(f"\nNICHT GESENDET: {e}\n{len(folders) - i} Check(s) bleiben hier gespeichert. Später: check/check.py send", file=sys.stderr)
            return False
        show_result(f.name, r)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("axis", nargs="?", choices=("x", "y"))
    r.add_argument("--large", action="store_true", help="großer Fahrbereich, erst nach einem sauberen kleinen Check")
    r.add_argument("--note", default="", help="z. B. was seit dem letzten Check gemacht wurde")
    sub.add_parser("send")
    o = ap.parse_args(argv)
    try:
        if o.cmd == "run":
            for axis in (o.axis,) if o.axis else ("x", "y"):
                axis += "_large" * o.large
                csv = record(axis)
                try:
                    folder = store(csv, axis, o.note)
                except Failed:
                    discard(csv)
                    raise
                show_values(folder)
        todo = pending()
        if not todo:
            print("Nichts zu senden.")
        return 0 if deliver(todo) else 3
    except Failed as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
