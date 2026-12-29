#!/usr/bin/env python3
"""Grid of X and the gantry: drives lines all over the table, so that toolcrib can draw error maps of it.

    check/grid.py run [x|y] [--note "nach dem XY-Tuning"]    X (about 10 minutes) and then Y (about 13 minutes), or only one of them
    check/grid.py show RECORDING.csv                          evaluates a recording again
    check/grid.py send                                        sends grids that toolcrib doesn't have yet

X runs on 7 lines, Y on 5, there and back at 2250, 4500, 6750 and 9000 mm/min. Here only the recording is checked, and lag and peak torque per
line are shown. toolcrib calculates the maps from the recording: Axes, Error maps.

It never moves the machine and never writes to a drive: YOU start the program in LinuxCNC with Cycle Start.
Results are kept in check/runs/grid-* and sent to toolcrib.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402  (also puts guide/ on the path)
import metrics  # noqa: E402
import travel  # noqa: E402
from analyze_axis import DT, runs  # noqa: E402

METHOD = 1            # raise when a definition below changes
VERSION = 1
FEEDS = (2250, 4500, 6750, 9000)
# what nc/check_grid_*.ngc do: program number, drives, travel, the axis that stands still, its first line, distance and number of lines
PROGRAMS = {"x": (23, ("x",), 40, 630, "y1", 40, 195, 7), "y": (24, ("y1", "y2"), 40, 1210, "x", 40, 147.5, 5)}
SETTLED = 100         # ms at constant speed until the lag has built up


def evaluate(path):
    """The metrics document for toolcrib. Refuses a recording that isn't one complete run at 100 % feed override."""
    d = travel.read(path)
    seg = np.rint(d["seg"]).astype(int)
    on = seg != 0
    axis = next((a for a, p in PROGRAMS.items() if set(d["prog"][on]) == {p[0]}), None)
    if axis is None or set(d["ver"][on]) != {VERSION}:
        raise metrics.Unusable("anderes Programm oder andere Version als nc/check_grid_x.ngc und check_grid_y.ngc")
    _, drives, lo, hi, still, first, apart, n = PROGRAMS[axis]
    found = [(int(seg[a]), slice(a, b)) for a, b in runs(on, 1)]
    if [s for s, _ in found] != [10 * i + k for i in range(1, n + 1) for k in range(1, 5)]:
        raise metrics.Unusable("Abschnitte fehlen: abgebrochen?")
    lags, lines, start = {a: [] for a in drives}, [], None
    for s, where in found:
        i, k = divmod(s, 10)
        speed = FEEDS[k - 1] / 60
        at = float(np.median(d[f"{still}_pos_cmd"][where]))
        start = at if start is None else start
        if abs(at - start - apart * (i - 1)) > 0.05 or np.ptp(d[f"{still}_pos_cmd"][where]) > 0.01:
            raise metrics.Unusable(f"Abschnitt {s}: die andere Achse steht nicht auf ihrer Linie")
        one = {}
        for a in drives:
            c = d[f"{a}_pos_cmd"][where]
            v = np.diff(c, prepend=c[0]) / DT
            if abs(np.percentile(np.abs(v), 90) / speed - 1) > 0.02:
                raise metrics.Unusable(f"Abschnitt {s}: falsche Geschwindigkeit, der Vorschub-Override muss 100 % sein")
            if abs(np.ptp(c) - (hi - lo)) > 0.05 or abs(np.abs(np.diff(c)).sum() - 2 * (hi - lo)) > 0.5:
                raise metrics.Unusable(f"Abschnitt {s}: falscher Weg")
            for sig in ("pos_fb", "torque_pct", "ferr_drive"):
                if not np.ptp(d[f"{a}_{sig}"][where]):
                    raise metrics.Unusable(f"{a}_{sig} ändert sich nicht: Signal nicht verbunden")
            e = d[f"{a}_ferr_drive"][where]
            ways = [way * float(np.median(e[p + SETTLED:q])) for way in (1, -1) for p, q in runs(way * v > 0.99 * speed, SETTLED + 200)]
            if len(ways) != 2:
                raise metrics.Unusable(f"Abschnitt {s}: nicht je einmal gleichmäßig hin und zurück gefahren")
            one[a] = 1000 * float(np.mean(ways)) / speed
            lags[a].append(one[a])
        lines.append({"at_mm": first + apart * (i - 1), "feed": FEEDS[k - 1], "lag_ms": one})
    out = {"method": METHOD, "program": f"grid_{axis}", "version": VERSION, "gantry": None,
           "axes": {a: {"lag_ms": float(np.mean(lags[a])), "peak_torque_pct": float(np.abs(d[f"{a}_torque_pct"][on]).max())} for a in drives},
           "lines": lines, "notes": ["The maps are under Error maps."]}
    return metrics.rounded(out)


def show(m):
    axis = m["program"][-1]
    other = "Y" if axis == "x" else "X"
    print(f"\n{axis.upper()}: Nachlauf in ms je Linie\n  {'':12}" + "".join(f"{f:>16}" for f in FEEDS) + "  mm/min")
    for at in sorted({q["at_mm"] for q in m["lines"]}):
        print(f"  {other} {at:<10g}" + "".join(f"{' / '.join(check.num(v) for v in q['lag_ms'].values()):>16}" for q in m["lines"] if q["at_mm"] == at))
    for a, v in m["axes"].items():
        print(f"  {check.AXES[a]}: größtes Moment {check.num(v['peak_torque_pct'])} %")
    print("Die Karten zeigt toolcrib: Axes, Error maps, Grid.")


def store(csv, axis, note=""):
    """Checks the recording and keeps it in the form check.py sends. Returns the folder and the metrics."""
    m = evaluate(csv)
    if m["program"] != f"grid_{axis}":
        raise metrics.Unusable(f"es lief {m['program']}, nicht grid_{axis}")
    stamp = re.search(r"(\d{8}-\d{6})\.csv$", csv.name)[1]
    try:
        drives = json.loads(csv.with_suffix(".params.json").read_text())["drives"]
    except (OSError, ValueError, KeyError):
        drives = {}
    nc = check.TUNING / "nc" / f"check_grid_{axis}.ngc"
    doc = {"schema": 1, "id": f"grid-{axis}-{stamp}", "machine": check.MACHINE, "kind": "check", "note": note,
           "at": datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").astimezone().isoformat(),
           # all three drives: toolcrib puts X and Y into one map and warns when their values differ
           "params": {a: {p: v for p, v in vals.items() if p != "P2.030"} for a, vals in drives.items()},
           "program": {"name": f"grid_{axis}", "version": VERSION, "sha256": hashlib.sha256(nc.read_bytes()).hexdigest()}, "metrics": m}
    folder = check.RUNS / doc["id"]
    folder.mkdir(parents=True)
    with open(csv, "rb") as f, gzip.open(folder / "recording.csv.gz", "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    check.write(folder / "run.json", json.dumps(doc, ensure_ascii=False, indent=1))      # last: with it the grid is complete
    check.discard(csv)
    return folder, m


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("axis", nargs="?", choices=tuple(PROGRAMS))
    r.add_argument("--note", default="", help="z. B. was seit dem letzten Raster gemacht wurde")
    sub.add_parser("show").add_argument("recording", type=Path)
    sub.add_parser("send")
    o = ap.parse_args(argv)
    try:
        if o.cmd == "show":
            show(evaluate(o.recording))
            return 0
        if o.cmd == "run":
            for axis in (o.axis,) if o.axis else tuple(PROGRAMS):
                csv = check.record(f"grid_{axis}")
                folder, m = store(csv, axis, o.note)
                print(f"\nGespeichert in {folder}")
                show(m)
        todo = [f for f in check.pending() if f.name.startswith("grid-")]
        if not todo:
            print("Nichts zu senden.")
        return 0 if check.deliver(todo) else 3
    except metrics.Unusable as e:
        print(f"Aufnahme unbrauchbar: {e}" + (f"\nDie Datei liegt noch in {check.TUNING}." if o.cmd == "run" else ""), file=sys.stderr)
        return 1
    except (check.Failed, OSError) as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
