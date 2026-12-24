#!/usr/bin/env python3
"""Play test of X and the gantry: is something loose between motor and table (bearing, nut, coupling, pulley)?

    check/play.py run [--note "Festlager Y2 angezogen"]     records nc/check_play.ngc (about 5 minutes) and evaluates it
    check/play.py show RECORDING.csv                         evaluates a recording again, also a .csv.gz

Two signs, both from motor position and motor torque only:
 travel   After a slow reversal a loose motor first turns almost without load, then the torque steps up. The arriving stroke is
          subtracted from the leaving one at the same position, so ripple of screw and motor cancels.
 share    Y1 drags a loose Y2 side along through the portal. The play then never closes, there is NO step: instead Y2 feels
          clearly less friction and less mass than Y1. So for Y both sides are compared.

It never moves the machine and never writes to a drive: YOU start the program in LinuxCNC with Cycle Start.
Results stay in check/runs/play-*, nothing is sent to toolcrib. All limits below are estimates from the simulated mill.
"""
import argparse
import gzip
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
from analyze_axis import AXES as MOTORS, DT, smooth  # noqa: E402

METHOD = 1
PROGRAM, VERSION = 20, 1
BASE = {"x": 100, "y1": 200, "y2": 200}         # segments: base + 1..3 slow swings, base + 10 brisk swings
SLOW, FAST = 2.0, 75.0                           # mm/s
SWINGS = {1: 14, 2: 14, 3: 14, 10: 20}           # strokes per segment
BIN = 0.02                                       # mm
FAR = 2.4                                        # mm behind the reversal that are looked at (the strokes are 4 mm long)
MAX_PLAY = 1.4                                   # mm, larger play can't be told from low friction
# limits, estimated
MIN_PLAY = 0.05                                  # mm, less disappears in friction and elasticity
SURE_PLAY = 0.1                                  # mm, below this soft friction (wipers, belt) can look the same
MIN_STEP = 0.15                                  # part of the friction that comes back in the step
MIN_STEP_PCT = 0.3                               # % rated torque
SHARE_BAD, SHARE_ODD = 0.5, 0.7                  # friction of the weaker gantry side / stronger side
MASS_BAD, MASS_ODD = 0.9, 0.85                   # the same for the total inertia at the motor; BAD only together with SHARE_BAD
NAMES = check.AXES


def segments(d):
    seg = np.rint(d["seg"]).astype(int)
    edges = np.concatenate(([0], np.where(np.diff(seg) != 0)[0] + 1, [len(seg)]))
    out = {}
    for a, b in zip(edges[:-1], edges[1:]):
        if seg[a] == 0:
            continue
        if seg[a] in out:
            raise metrics.Unusable(f"Abschnitt {seg[a]} kommt doppelt vor")
        out[int(seg[a])] = slice(int(a), int(b))
    if set(out) != {b + k for b in (100, 200) for k in SWINGS}:
        raise metrics.Unusable("Abschnitte fehlen: anderes Programm oder abgebrochen")
    on = seg != 0
    if set(d["prog"][on]) != {PROGRAM} or set(d["ver"][on]) != {VERSION}:
        raise metrics.Unusable("anderes Programm oder andere Version als nc/check_play.ngc")
    for ax, base in BASE.items():
        for k, n in SWINGS.items():
            c = d[f"{ax}_pos_cmd"][out[base + k]]
            v = np.abs(np.diff(c)) / DT
            want, span = (FAST, 30) if k == 10 else (SLOW, 4)
            if abs(np.percentile(v[v > 0.1 * want], 75) / want - 1 if v.max() > 0.1 * want else 1) > 0.02:
                raise metrics.Unusable(f"Abschnitt {base + k}: falsche Geschwindigkeit, der Vorschub-Override muss 100 % sein")
            if abs(np.ptp(c) - span) > 0.05 or abs(np.abs(np.diff(c)).sum() - n * span) > 0.5:
                raise metrics.Unusable(f"Abschnitt {base + k}: falscher Weg")
            for s in ("pos_fb", "torque_pct"):
                if not np.ptp(d[f"{ax}_{s}"][out[base + k]]):
                    raise metrics.Unusable(f"{ax}_{s} ändert sich nicht: Signal nicht verbunden")
    return out


def loops(pos, torque):
    """Friction in % rated torque against the travel since the reversal, one row per reversal."""
    high = pos > (pos.max() + pos.min()) / 2
    cross = np.where(np.diff(high.astype(int)) != 0)[0]
    turn = []                                    # (index of the motor's reversal, +1 at the upper end)
    for a, b in zip(cross[:-1], cross[1:]):
        up = high[a + 1]
        turn.append((a + int(np.argmax(pos[a:b]) if up else np.argmin(pos[a:b])), 1 if up else -1))
    n, rows = round(FAR / BIN), []

    def binned(a, b, at):
        w = (np.abs(pos[a:b] - pos[at]) / BIN).astype(int)
        ok = w < n
        count = np.bincount(w[ok], minlength=n)
        seen = np.where(count)[0]
        if len(seen) < 0.7 * n:
            raise metrics.Unusable("der Motor springt beim langsamen Fahren (Stick-Slip), so nicht auswertbar")
        return np.interp(np.arange(n), seen, np.bincount(w[ok], torque[a:b][ok], minlength=n)[seen] / count[seen])
    for (a, _), (q, end), (b, _) in zip(turn[1:-2], turn[2:-1], turn[3:]):       # the first swing only settles
        rows.append(end * (binned(a, q, q) - binned(q, b, q)) / 2)
    return rows


def step(curve):
    """(play mm or None, friction, friction before the step), % rated torque"""
    full = float(np.median(curve[round(MAX_PLAY / BIN):]))
    noise = float(np.std(curve[round(MAX_PLAY / BIN):]))
    best = (0.0, None, full)
    for i in range(2, round(MAX_PLAY / BIN) + 1):            # bin 0 is the torque turning round while the motor stands
        low, rest = curve[1:i], curve[i:]
        gain = len(low) * len(rest) / len(curve) * (rest.mean() - low.mean()) ** 2
        if rest.mean() > low.mean() and gain > best[0]:
            best = (gain, i, float(low.mean()))
    _, i, low = best
    if i is None or full - low < max(MIN_STEP * full, MIN_STEP_PCT, 5 * noise) or i * BIN < MIN_PLAY - 1e-9:
        return None, full, None
    return i * BIN, full, low


def mass(d, ax, where):
    """Total inertia at the motor in rotor inertias (1 = bare motor), from the brisk swings."""
    pos, torque = d[f"{ax}_pos_fb"][where], d[f"{ax}_torque_pct"][where]
    w = smooth(np.gradient(pos, DT), 11) / metrics.UPR[ax] * 2 * np.pi
    al = smooth(np.gradient(w, DT), 11)
    tq = smooth(smooth(torque, 11), 11)
    m = np.abs(w) > 0.05 * np.abs(w).max()
    a = np.column_stack([al, w, np.sign(w), np.ones(len(w)), (pos - pos.mean()) / 15])[m]
    x = np.linalg.lstsq(a, tq[m], rcond=None)[0]
    rated, rotor = MOTORS[ax][2]
    return float(x[0]) / 100 * rated / rotor


def evaluate(path):
    d = metrics.read(path)
    seg = segments(d)
    out = {"method": METHOD, "axes": {}}
    for ax, base in BASE.items():
        places = []
        for k in (1, 2, 3):
            s = seg[base + k]
            places.append(loops(d[f"{ax}_pos_fb"][s], d[f"{ax}_torque_pct"][s]))
        play, friction, low = step(np.median([r for p in places for r in p], axis=0))
        out["axes"][ax] = {"play_mm": play, "friction_pct": friction, "friction_before_pct": low,
                           "play_places_mm": [step(np.median(p, axis=0))[0] for p in places], "mass": mass(d, ax, seg[base + 10])}
    share = {}
    for key in ("friction_pct", "mass"):
        low, high = sorted(max(out["axes"][a][key], 0.0) for a in ("y1", "y2"))
        share[key] = low / high if high else 1.0
    out["gantry"] = {"friction_share": share["friction_pct"], "mass_share": share["mass"]}
    out = tidy(out)
    out["findings"] = findings(out)
    return out


def tidy(x):
    if isinstance(x, dict):
        return {k: tidy(v) for k, v in x.items()}
    if isinstance(x, list):
        return [tidy(v) for v in x]
    return x if x is None else metrics.rounded(x)


def findings(r):
    """[(level, text)], level "bad" or "odd". Empty = nothing found."""
    out = []
    y1, y2, g = r["axes"]["y1"], r["axes"]["y2"], r["gantry"]
    weak = "y1" if y1["friction_pct"] < y2["friction_pct"] else "y2"
    light = "y1" if y1["mass"] < y2["mass"] else "y2"
    uneven = g["friction_share"] < SHARE_ODD
    for ax, v in r["axes"].items():
        if v["friction_pct"] < MIN_STEP_PCT:
            out.append(("bad", f"{NAMES[ax]}: Der Motor dreht praktisch ohne Last. Kupplung oder Riemen lose?"))
        if not v["play_mm"] or (uneven and ax in ("y1", "y2") and ax != weak):
            continue                # the stronger side drags the other one along: its late torque is the portal twisting, not play
        if v["play_mm"] >= SURE_PLAY - 1e-9:
            out.append(("bad", f"{NAMES[ax]}: rund {check.num(v['play_mm'])} mm Leerweg nach dem Umkehren. Festlager, Mutter, Kupplung oder "
                               "Riemenscheibe prüfen."))
        else:
            out.append(("odd", f"{NAMES[ax]}: rund {check.num(v['play_mm'])} mm bis zur vollen Last. Kleines Spiel oder nur weiche Reibung, "
                               "das trennt der Test hier nicht: Messuhr."))
    if weak == light and g["friction_share"] < SHARE_BAD and g["mass_share"] < MASS_BAD:
        out.append(("bad", f"{NAMES[weak]} trägt kaum mit und wird vom Portal mitgezogen: dort ist wahrscheinlich etwas lose. "
                           "Wie viel, zeigt nur die Messuhr."))
    elif uneven or g["mass_share"] < MASS_ODD:
        out.append(("odd", f"{NAMES[weak if uneven else light]} trägt weniger als die andere Seite. Das kann Spiel sein, ungleiche Reibung "
                           "oder ein verspanntes Portal: Messuhr an beide Seiten."))
    return out


def previous(before=None):
    """Result of the last play test"""
    done = sorted(p for p in check.RUNS.glob("play-*/play.json") if p.parent.name != before)
    return json.loads(done[-1].read_text(encoding="utf-8")) if done else None


def show(r, old=None):
    ref = old["result"] if old and old["result"]["method"] == r["method"] else None
    print(f"\n  {'':34}{'jetzt':>8}" + (f"{'zuletzt':>10}" if ref else ""))

    def row(name, get):
        print(f"  {name:34}{check.num(get(r)) if get(r) is not None else 'keiner':>8}"
              + ((f"{check.num(get(ref)) if get(ref) is not None else 'keiner':>10}") if ref else ""))
    for ax in BASE:
        for key, name in (("play_mm", "Leerweg (mm)"), ("friction_pct", "Reibung (%)"), ("mass", "Bewegte Masse (Rotor = 1)")):
            row(f"{NAMES[ax]:4}{name}", lambda q: q["axes"][ax][key])
    row("Y1/Y2 Reibung, schwach zu stark", lambda q: q["gantry"]["friction_share"])
    row("Y1/Y2 Masse, leicht zu schwer", lambda q: q["gantry"]["mass_share"])
    print()
    for level, text in r["findings"]:
        print({"bad": "LOSE? ", "odd": "ANSEHEN: "}[level] + text)
    if not r["findings"]:
        print(f"Nichts Loses gefunden. Spiel unter etwa {check.num(MIN_PLAY)} mm sieht dieser Test nicht, an Y auch etwas mehr.")


def load(path):
    """A recording, unpacked if it is a .gz"""
    if path.suffix != ".gz":
        return evaluate(path)
    with tempfile.NamedTemporaryFile(suffix=".csv") as t:
        with gzip.open(path) as f:
            shutil.copyfileobj(f, t)
        t.flush()
        return evaluate(t.name)


def store(csv, note):
    stamp = re.search(r"(\d{8}-\d{6})\.csv$", csv.name)[1]
    folder = check.RUNS / f"play-{stamp}"
    folder.mkdir(parents=True)
    with open(csv, "rb") as f, gzip.open(folder / "recording.csv.gz", "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    params = csv.with_suffix(".params.json")
    if params.exists():
        shutil.copyfile(params, folder / "params.json")
    check.discard(csv)                           # from here on the packed copy is the recording
    result = load(folder / "recording.csv.gz")
    check.write(folder / "play.json", json.dumps({"id": folder.name, "note": note, "result": result}, ensure_ascii=False, indent=1))
    return folder, result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--note", default="", help="z. B. was seit dem letzten Test gemacht wurde")
    s = sub.add_parser("show")
    s.add_argument("recording", type=Path)
    o = ap.parse_args(argv)
    try:
        if o.cmd == "show":
            show(load(o.recording))
        else:
            folder, result = store(check.record("play"), o.note)
            print(f"\nGespeichert in {folder}")
            show(result, previous(before=folder.name))
    except metrics.Unusable as e:
        print(f"Aufnahme unbrauchbar: {e}", file=sys.stderr)
        return 1
    except (check.Failed, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
