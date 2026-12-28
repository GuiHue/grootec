#!/usr/bin/env python3
"""Travel test of X and the gantry: is a place on the axis different from the rest of it?

    check/travel.py run [x|y] [--note "Spindel X gereinigt"]   X (about 5 minutes) and then Y (about 8 minutes), or only one of them
    check/travel.py show [RECORDING.csv]                        evaluates a recording again, also a .csv.gz; without a name the last one
    check/travel.py send                                        sends tests that toolcrib doesn't have yet

 friction map   The axis drives slowly over the whole travel, twice there and back. Half the difference of the torque there and back is
                the friction at each place. Forces that push the same way in both directions (ripple of the motor, the two gantry sides
                against each other) cancel. A tight spot counts only if both trips show it. For Y the other half, Y1 against Y2, is kept too.
 play by place  Small slow reversals at 6 (X) or 7 (Y) places, evaluated like check/play.py. Play everywhere: fixed bearing, coupling or
                pulley. Play only in places: rather the screw, worn there.

Only the motors are measured. Straightness, squareness and the real position of the tool need a dial gauge or a ruler.

It never moves the machine and never writes to a drive: YOU start the program in LinuxCNC with Cycle Start.
Results are kept in check/runs/travel-* and sent to toolcrib, which draws the map over the one of the reference. All limits below are
estimates from the simulated mill.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402  (also puts guide/ on the path)
import metrics  # noqa: E402
import play  # noqa: E402
from analyze_axis import DT, runs  # noqa: E402

METHOD = 1            # raise when a definition below or in play.loops, play.step, play.shape changes
VERSION = 1
# what nc/check_travel_*.ngc do: program number, drives, travel, first place, distance of the places, number of places
PROGRAMS = {"x": (21, ("x",), 40, 630, 50, 107, 6), "y": (22, ("y1", "y2"), 40, 1210, 50, 187, 7)}
MAP, SLOW = 20.0, 2.0                            # mm/s, on the map and at the places
TRIPS, SWINGS = 4, 10                            # strokes
EDGE = 5                                         # mm at both ends of the travel that are left out: starting, stopping and the lag
BIN = 2                                          # mm
SPREAD = 5                                       # bins averaged = 10 mm = one turn of the screw, so that its ripple disappears
AROUND = 60                                      # mm to both sides: what a tight spot is compared with
# limits, estimated
SPOT_PCT, SPOT_SHARE = 1.5, 0.15                 # a tight spot is this much above its surroundings: % rated torque, and part of the friction
TIGHT, EASY = 1.35, 0.65                         # a longer stretch / the whole axis
FIGHT_SPAN = 10.0                                # % rated torque, change of Y1 against Y2 along the travel
NAMES = check.AXES


def read(path):
    """The columns of a recording. Leaner than metrics.read, a run over the whole of Y has 9 million numbers."""
    with open(path, encoding="utf-8", errors="replace") as f:
        if f.readline().split() != metrics.COLS:
            raise metrics.Unusable("keine Aufnahme von record.sh mit X, Y1 und Y2")
    try:
        a = np.loadtxt(path, skiprows=1, ndmin=2)
    except ValueError as e:
        raise metrics.Unusable(f"nicht lesbar oder Messwerte verloren: {e}") from None
    if a.shape[1] != len(metrics.COLS) or len(a) < 2000 or not np.isfinite(a).all() or np.any(np.diff(a[:, 0]) != 1):
        raise metrics.Unusable("die Aufnahme ist unvollständig")
    return {n: a[:, i] for i, n in enumerate(metrics.COLS)}


def segments(d):
    """(axis, {segment: slice}) of a complete run at 100 % feed override"""
    seg = np.rint(d["seg"]).astype(int)
    on = seg != 0
    axis = next((a for a, p in PROGRAMS.items() if set(d["prog"][on]) == {p[0]}), None)
    if axis is None or set(d["ver"][on]) != {VERSION}:
        raise metrics.Unusable("anderes Programm oder andere Version als nc/check_travel_x.ngc und check_travel_y.ngc")
    _, drives, lo, hi, _, _, places = PROGRAMS[axis]
    want = [1, *range(11, 11 + places)]
    found = [(int(seg[a]), slice(a, b)) for a, b in runs(on, 1)]
    if [s for s, _ in found] != want:
        raise metrics.Unusable("Abschnitte fehlen: abgebrochen?")
    out = dict(found)
    for s, where in out.items():
        speed, span, n = (MAP, hi - lo, TRIPS) if s == 1 else (SLOW, 4, SWINGS)
        for ax in drives:
            c = d[f"{ax}_pos_cmd"][where]
            v = np.abs(np.diff(c)) / DT
            if not v.max() or abs(np.percentile(v[v > 0.1 * v.max()], 75) / speed - 1) > 0.02:
                raise metrics.Unusable(f"Abschnitt {s}: falsche Geschwindigkeit, der Vorschub-Override muss 100 % sein")
            if abs(np.ptp(c) - span) > 0.05 or abs(np.abs(np.diff(c)).sum() - n * span) > 0.5:
                raise metrics.Unusable(f"Abschnitt {s}: falscher Weg")
            for sig in ("pos_fb", "torque_pct"):
                if not np.ptp(d[f"{ax}_{sig}"][where]):
                    raise metrics.Unusable(f"{ax}_{sig} ändert sich nicht: Signal nicht verbunden")
    return axis, out


def average(y, n=SPREAD):
    """Moving average that gets shorter towards the ends."""
    k = np.ones(n)
    return np.convolve(y, k, "same") / np.convolve(np.ones(len(y)), k, "same")


def around(y):
    """Median of the surroundings of each place"""
    n = round(AROUND / BIN)
    return np.array([np.median(y[max(0, i - n):i + n + 1]) for i in range(len(y))])


def strokes(d, ax, where, lo, hi):
    """Torque per place, one row per stroke: there, back, there, back"""
    c, pos, tq = (d[f"{ax}_{s}"][where] for s in ("pos_cmd", "pos_fb", "torque_pct"))
    shift = c.min() - lo                         # the recording has motor coordinates, they differ by the home offset
    v = np.diff(c, prepend=c[0]) / DT
    n, out = round((hi - lo - 2 * EDGE) / BIN), []
    found = [(way, a, b) for way in (1, -1) for a, b in runs(way * v > 0.98 * MAP, 1000)]
    for i, (way, a, b) in enumerate(sorted(found, key=lambda r: r[1])):
        k = np.floor((pos[a:b] - shift - lo - EDGE) / BIN).astype(int)
        ok = (k >= 0) & (k < n)
        count = np.bincount(k[ok], minlength=n)
        if way != (1, -1)[i % 2] or not count.all():
            raise metrics.Unusable("die Karte hat Lücken: der Motor springt oder die Fahrt wurde angehalten")
        out.append(np.bincount(k[ok], tq[a:b][ok], minlength=n) / count)
    if len(out) != TRIPS:
        raise metrics.Unusable("die Karte hat nicht vier Fahrten: angehalten?")
    return np.array(out)


def spots(trips, mean, at):
    """Tight spots of one drive: (those in both trips, those in only one), each [(place mm, % above the surroundings)]"""
    over, each = mean - around(mean), [t - around(t) for t in trips]
    limit = max(SPOT_PCT, SPOT_SHARE * float(np.median(mean)))
    both = [(a, b) for a, b in runs(over > limit, 1) if min(e[a:b].max() for e in each) > 0.6 * limit]
    one = [(a, b) for e, other in (each, each[::-1]) for a, b in runs(e > 1.5 * limit, 1) if other[max(0, a - 2):b + 2].max() < 0.5 * limit]

    def peak(y, a, b):
        i = a + int(np.argmax(y[a:b]))
        return float(at[i]), float(y[i])
    return over, [peak(over, *r) for r in both], [peak(np.maximum(*each), *r) for r in one]


def stretches(mean, at):
    """[(from mm, to mm, times the friction of the whole axis)] of longer tight or easy stretches"""
    level = around(mean) / float(np.median(mean))
    return [(float(at[a]), float(at[b - 1]), float((np.max if way > 0 else np.min)(level[a:b])))
            for way, limit in ((1, TIGHT), (-1, -EASY)) for a, b in runs(way * level > limit, round(AROUND / 2 / BIN))]


def places(d, ax, seg, first, apart, n):
    out = []
    for k in range(n):
        s, place = seg[11 + k], {"at_mm": first + apart * k}
        rows = play.loops(d[f"{ax}_pos_fb"][s], d[f"{ax}_torque_pct"][s])
        curve = np.median(rows, axis=0)
        mm, friction, _ = play.step(curve)
        out.append({**place, "load_after_mm": mm, "rise": play.shape(curve, mm, friction) if mm else None, "friction_pct": friction})
    return out


def evaluate(path):
    """The metrics document for toolcrib. "findings" is for the screen of the mill, "notes" says the same in English."""
    d = read(path)
    axis, seg = segments(d)
    _, drives, lo, hi, first, apart, n = PROGRAMS[axis]
    out, tell, torque = {"method": METHOD, "program": f"travel_{axis}", "version": VERSION, "axes": {}, "gantry": None}, [], {}
    at = lo + EDGE + (np.arange(round((hi - lo - 2 * EDGE) / BIN)) + 0.5) * BIN
    detail = {}
    for ax in drives:
        t = torque[ax] = strokes(d, ax, seg[1], lo, hi)
        trips = [average((t[k] - t[k + 1]) / 2) for k in (0, 2)]
        mean = (trips[0] + trips[1]) / 2
        over, both, one = spots(trips, mean, at)
        detail[ax] = both, one, stretches(mean, at)
        out["axes"][ax] = {"friction_pct": float(np.median(mean)), "spot_pct": max(0.0, float(over.max())), "spot_at_mm": float(at[np.argmax(over)]),
                           "places": places(d, ax, seg, first, apart, n), "map_from_mm": float(at[0]), "map_step_mm": BIN, "map_pct": mean.tolist()}
    if axis == "y":
        level = {a: max(out["axes"][a]["friction_pct"], 0.0) for a in drives}
        weak, strong = sorted(drives, key=level.get)
        fight = average((torque["y1"] - torque["y2"]).mean(axis=0) / 2)
        out["gantry"] = {"friction_share": level[weak] / level[strong] if level[strong] else 1.0, "fight_pct": float(np.abs(fight).max()),
                         "fight_from_mm": float(at[0]), "fight_step_mm": BIN, "fight_map_pct": fight.tolist()}
        if out["gantry"]["friction_share"] < play.SHARE_ODD:      # as in play.py: the stronger side twists the portal, that looks like play
            for p in out["axes"][strong]["places"]:
                p["rise"] = "portal" if p["load_after_mm"] else None
    for v in out["axes"].values():
        for p in v["places"]:
            # less than SURE_PLAY is no result here: with five reversals a tight spot beside the place already makes 0.06 mm
            sure = p["rise"] in ("step", "unclear") and p["load_after_mm"] >= play.SURE_PLAY - 1e-9
            p["play_mm"] = p["load_after_mm"] if sure else 0.0
        v["play_mm"] = max(p["play_mm"] for p in v["places"])
    out = play.tidy(out)
    for ax in drives:
        tell += tell_axis(ax, out["axes"][ax], *detail[ax])
    if axis == "y":
        tell += tell_gantry(out, weak)
    out["findings"] = [[level, german] for level, german, _ in tell]
    out["notes"] = [english for *_, english in tell] or ["No odd place found along the travel."]
    return out


def tell_axis(ax, v, both, one, long):
    """[(level, German, English)], level "bad", "odd" or "info" """
    out, name, letter = [], NAMES[ax], ax[0].upper()
    n = check.num
    for mm, pct in both:
        out.append(("odd", f"{name}: schwergängige Stelle bei {letter} {mm:.0f}, {n(round(pct, 1))} % Moment über der Umgebung, in beiden Durchgängen. "
                           "Führung und Spindel dort auf Schmutz, Druckstelle und Kabelschlepp ansehen.",
                    f"{name}: tight spot at {letter} {mm:.0f}, {pct:.1f} % torque above its surroundings in both trips. Look for dirt, a dent or a "
                    "dragging cable there."))
    for mm, pct in one:
        out.append(("info", f"{name}: bei {letter} {mm:.0f} nur in einem von zwei Durchgängen {n(round(pct, 1))} % mehr Moment. Eher ein Span oder Zufall.",
                    f"{name}: {pct:.1f} % more torque at {letter} {mm:.0f}, but only in one of two trips. Rather a chip or chance."))
    for a, b, level in long:
        way = f"{letter} {a:.0f} bis {b:.0f}", f"{letter} {a:.0f} to {b:.0f}"
        if level > 1:
            out.append(("odd", f"{name}: von {way[0]} läuft die Achse schwerer, bis {n(round(level, 1))}-mal so viel Reibung wie sonst. "
                               "Schienen und Spindel fluchten dort vielleicht nicht, oder es fehlt Schmierung.",
                        f"{name}: heavier from {way[1]}, up to {level:.1f} times the usual friction. Rails and screw may be out of line there, or "
                        "lubrication is missing."))
        else:
            out.append(("odd", f"{name}: von {way[0]} läuft die Achse leichter, nur {n(round(level, 1))}-mal so viel Reibung wie sonst. "
                               "Das passt zu einer dort abgenutzten Spindel.",
                        f"{name}: easier from {way[1]}, only {level:.1f} times the usual friction. That fits a screw that is worn there."))
    loose = [p for p in v["places"] if p["play_mm"]]
    if loose:
        # a dial gauge has to confirm what only looks like play
        level = "bad" if any(p["rise"] == "step" for p in loose) else "odd"
        most, least = max(p["play_mm"] for p in loose), min(p["play_mm"] for p in v["places"])
        size, english = (n(most), f"{most:g}") if most == least else (f"{n(least)} bis {n(most)}", f"{least:g} to {most:g}")
        if len(loose) == len(v["places"]) and most - least < max(0.1, 0.5 * most):
            out.append((level, f"{name}: an allen {len(loose)} Stellen {size} mm Leerweg nach dem Umkehren. Überall gleich spricht für "
                               "Festlager, Kupplung oder Riemenscheibe. Mit der Messuhr bestätigen.",
                        f"{name}: {english} mm of play at all {len(loose)} places. The same everywhere points to the fixed bearing, coupling or "
                        "pulley. Confirm with a dial gauge."))
        else:
            where = ", ".join(f"{p['at_mm']:g}" for p in loose)
            out.append((level, f"{name}: Leerweg nach dem Umkehren hängt vom Ort ab, bis {n(most)} mm bei {letter} {where}. Das spricht eher für "
                               "Verschleiß an der Spindel als für ein loses Lager. Mit der Messuhr bestätigen.",
                        f"{name}: the play depends on the place, up to {most:g} mm at {letter} {where}. That points to a worn screw rather than a loose "
                        "bearing. Confirm with a dial gauge."))
    return out


def tell_gantry(r, weak):
    out, g = [], r["gantry"]
    f = np.array(g["fight_map_pct"])
    if g["friction_share"] < play.SHARE_ODD:
        out.append(("odd", f"{NAMES[weak]} hat viel weniger Reibung als die andere Seite. Ist dort etwas lose? Der Spieltest vergleicht auch die Masse.",
                    f"{NAMES[weak]} has much less friction than the other side. The play test also compares the moving mass."))
    if np.ptp(f) > FIGHT_SPAN:
        lo, hi = (g["fight_from_mm"] + BIN * int(i) for i in (np.argmin(f), np.argmax(f)))
        out.append(("odd", f"Portal: Y1 gegen Y2 ändert sich entlang des Wegs um {check.num(round(float(np.ptp(f)), 1))} % Moment (Y {lo:.0f} gegen Y {hi:.0f}). "
                           "Schienen oder Spindeln laufen nicht parallel, oder ihre Steigungen weichen ab.",
                    f"Gantry: Y1 against Y2 changes by {np.ptp(f):.1f} % torque along the travel (Y {lo:.0f} against Y {hi:.0f}). Rails or screws are not "
                    "parallel, or their pitches differ."))
    return out


# ------------------------------------------------------------------ output

BARS = "▁▂▃▄▅▆▇█"


def show(m):
    print()
    for ax, v in m["axes"].items():
        c = np.array(v["map_pct"])
        cells = [float(p.max()) / max(v["friction_pct"], 1e-9) for p in np.array_split(c, 60)]       # 1 = usual friction = half height
        end = v["map_from_mm"] + v["map_step_mm"] * (len(c) - 1)
        print(f"{NAMES[ax]}: Reibung über dem Weg, im Mittel {check.num(v['friction_pct'])} %, von {check.num(float(c.min()))} bis {check.num(float(c.max()))} %")
        print("  " + "".join(BARS[int(max(0.0, min(0.999, q - 0.5)) * len(BARS))] for q in cells))
        print(f"  {v['map_from_mm']:<30.0f}{end:>30.0f}")
        print("  Leerweg (mm):  " + "   ".join(f"{p['at_mm']:g}: {check.num(p['play_mm'])}" for p in v["places"]) + "\n")
    if m["gantry"]:
        print(f"Y1/Y2: Reibung schwach zu stark {check.num(m['gantry']['friction_share'])}, größtes Moment gegeneinander {check.num(m['gantry']['fight_pct'])} %\n")
    for level, text in m["findings"]:
        print({"bad": "LOSE? ", "odd": "ANSEHEN: ", "info": "HINWEIS: "}[level] + text)
    if not any(level != "info" for level, _ in m["findings"]):
        print("Keine auffällige Stelle gefunden. Geradheit, Winkligkeit und Positionsfehler am Werkzeug sieht dieser Test nicht.")


def load(path):
    if path.suffix != ".gz":
        return evaluate(path)
    with tempfile.NamedTemporaryFile(suffix=".csv") as t:
        with gzip.open(path) as f:
            shutil.copyfileobj(f, t)
        t.flush()
        return evaluate(t.name)


def store(csv, axis, note=""):
    """Evaluates the recording and keeps it in the form check.py sends. Returns the folder and the metrics."""
    m = evaluate(csv)
    if m["program"] != f"travel_{axis}":
        raise metrics.Unusable(f"es lief {m['program']}, nicht travel_{axis}")
    stamp = re.search(r"(\d{8}-\d{6})\.csv$", csv.name)[1]
    try:
        drives = json.loads(csv.with_suffix(".params.json").read_text())["drives"]
    except (OSError, ValueError, KeyError):
        drives = {}
    nc = check.TUNING / "nc" / f"check_travel_{axis}.ngc"
    doc = {"schema": 1, "id": f"travel-{axis}-{stamp}", "machine": check.MACHINE, "kind": "check", "note": note,
           "at": datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").astimezone().isoformat(),
           "params": {a: {p: v for p, v in drives[a].items() if p != "P2.030"} for a in m["axes"] if a in drives},
           "program": {"name": f"travel_{axis}", "version": VERSION, "sha256": hashlib.sha256(nc.read_bytes()).hexdigest()},
           "metrics": {k: v for k, v in m.items() if k != "findings"}}
    folder = check.RUNS / doc["id"]
    folder.mkdir(parents=True)
    with open(csv, "rb") as f, gzip.open(folder / "recording.csv.gz", "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    check.write(folder / "run.json", json.dumps(doc, ensure_ascii=False, indent=1))      # last: with it the test is complete
    check.discard(csv)
    return folder, m


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("axis", nargs="?", choices=tuple(PROGRAMS))
    r.add_argument("--note", default="", help="z. B. was seit dem letzten Test gemacht wurde")
    s = sub.add_parser("show")
    s.add_argument("recording", type=Path, nargs="?")
    sub.add_parser("send")
    o = ap.parse_args(argv)
    try:
        if o.cmd == "show":
            last = o.recording or max(check.RUNS.glob("travel-*/recording.csv.gz"), key=lambda p: p.parent.name[-15:], default=None)
            if last is None:
                raise check.Failed(f"Kein Test in {check.RUNS}.")
            show(load(last))
            return 0
        if o.cmd == "run":
            for axis in (o.axis,) if o.axis else tuple(PROGRAMS):
                csv = check.record(f"travel_{axis}")
                folder, m = store(csv, axis, o.note)
                print(f"\nGespeichert in {folder}")
                show(m)
        todo = [f for f in check.pending() if f.name.startswith("travel-")]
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
