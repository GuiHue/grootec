#!/usr/bin/env python3
"""Play test of X and the gantry: is something loose between motor and table (bearing, nut, coupling, pulley)?

    check/play.py run [--note "Festlager Y2 angezogen"]     records nc/check_play.ngc (about 5 minutes) and evaluates it
    check/play.py show [RECORDING.csv]                       evaluates a recording again, also a .csv.gz; without a name the last one
    check/play.py send                                       sends tests that toolcrib doesn't have yet, older ones evaluated again

Two signs, both from motor position and motor torque only:
 travel   After a slow reversal a loose motor first turns almost without load, then the torque steps up. The arriving stroke is
          subtracted from the leaving one at the same position, so ripple of screw and motor cancels.
          Soft friction (wipers, seals) also takes some travel, but there the torque creeps up instead of stepping.
 share    Y1 drags a loose Y2 side along through the portal. The play then never closes, there is NO step: instead Y2 feels
          clearly less friction and less mass than Y1. So for Y both sides are compared.

It never moves the machine and never writes to a drive: YOU start the program in LinuxCNC with Cycle Start.
Results are kept in check/runs/play-* and sent to toolcrib, one entry for X and one for Y. All limits below are estimates from the
simulated mill.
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
from analyze_axis import AXES as MOTORS, DT, smooth  # noqa: E402

METHOD = 2            # raise when a definition below changes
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
SOFT, SHARP = 0.35, 1.0                          # error of the creeping curve / error of the step: below SOFT it creeps, above SHARP it steps
MASS_BAD, MASS_ODD = 0.9, 0.75                   # the same for the total inertia at the motor; BAD only together with SHARE_BAD
NAMES = check.AXES
TUNING_NC = check.TUNING / "nc" / "check_play.ngc"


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


def shape(curve, play, full):
    """"step" (play), "soft" (friction that builds up along the travel) or "unclear": which curve fits better?"""
    n, i = round(MAX_PLAY / BIN), round(play / BIN)
    y, s = curve[1:n], (np.arange(1, n) + 0.5) * BIN
    stepped = np.where(np.arange(1, n) < i, curve[1:i].mean(), curve[i:].mean())
    creeping = np.inf
    for length in np.geomspace(0.01, 0.6, 40):
        e = np.exp(-s / length)
        creeping = min(creeping, float(np.sum((y - full + e * np.sum((full - y) * e) / np.sum(e * e)) ** 2)))
    ratio = creeping / max(float(np.sum((y - stepped) ** 2)), 1e-9)
    return "soft" if ratio < SOFT else "step" if ratio > SHARP else "unclear"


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
        curve = np.median([r for p in places for r in p], axis=0)
        play, friction, low = step(curve)
        out["axes"][ax] = {"play_mm": play, "rise": shape(curve, play, friction) if play else None, "friction_pct": friction, "friction_before_pct": low,
                           "play_places_mm": [step(np.median(p, axis=0))[0] for p in places], "mass": mass(d, ax, seg[base + 10]),
                           "curve_step_mm": BIN, "curve_pct": [float(v) for v in curve[:round(MAX_PLAY / BIN)]]}
    share = {}
    for key in ("friction_pct", "mass"):
        low, high = sorted(max(out["axes"][a][key], 0.0) for a in ("y1", "y2"))
        share[key] = low / high if high else 1.0
    out["gantry"] = {"friction_share": share["friction_pct"], "mass_share": share["mass"]}
    if share["friction_pct"] < SHARE_ODD:       # the stronger side drags the other one along: its late torque is the portal twisting
        strong = max(("y1", "y2"), key=lambda a: out["axes"][a]["friction_pct"])
        if out["axes"][strong]["play_mm"]:
            out["axes"][strong]["rise"] = "portal"
    out = tidy(out)
    out["findings"] = findings(out)
    return out


def tidy(x):
    if isinstance(x, dict):
        return {k: tidy(v) for k, v in x.items()}
    if isinstance(x, list):
        return [tidy(v) for v in x]
    return x if x is None or isinstance(x, str) else metrics.rounded(x)


def findings(r):
    """[(level, text)], level "bad", "odd" or "info". Empty = nothing found."""
    out = []
    y1, y2, g = r["axes"]["y1"], r["axes"]["y2"], r["gantry"]
    weak = "y1" if y1["friction_pct"] < y2["friction_pct"] else "y2"
    light = "y1" if y1["mass"] < y2["mass"] else "y2"
    uneven = g["friction_share"] < SHARE_ODD
    for ax, v in r["axes"].items():
        if v["friction_pct"] < MIN_STEP_PCT:
            out.append(("bad", f"{NAMES[ax]}: Der Motor dreht praktisch ohne Last. Kupplung oder Riemen lose?"))
        if not v["play_mm"] or v["rise"] == "portal":
            continue
        way = f"{NAMES[ax]}: rund {check.num(v['play_mm'])} mm"
        if v["rise"] == "soft":
            out.append(("info", f"{way}, bis die volle Reibung da ist, aber ohne Sprung: eher weiche Reibung (Abstreifer, Dichtungen) als Spiel."))
        elif v["rise"] == "step" and v["play_mm"] >= SURE_PLAY - 1e-9:
            out.append(("bad", f"{way} Leerweg nach dem Umkehren, dann ein Sprung. Festlager, Mutter, Kupplung oder Riemenscheibe prüfen."))
        else:
            out.append(("odd", f"{way} bis zur vollen Last. Spiel oder weiche Reibung, das trennt der Test hier nicht: Messuhr."))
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
        for key, name in (("play_mm", "Weg bis zur Last (mm)"), ("friction_pct", "Reibung (%)"), ("mass", "Bewegte Masse (Rotor = 1)")):
            row(f"{NAMES[ax]:4}{name}", lambda q: q["axes"][ax][key])
    row("Y1/Y2 Reibung, schwach zu stark", lambda q: q["gantry"]["friction_share"])
    row("Y1/Y2 Masse, leicht zu schwer", lambda q: q["gantry"]["mass_share"])
    print()
    for level, text in r["findings"]:
        print({"bad": "LOSE? ", "odd": "ANSEHEN: ", "info": "HINWEIS: "}[level] + text)
    if not any(level != "info" for level, _ in r["findings"]):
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
    check.write(folder / "note.json", json.dumps({"note": note}, ensure_ascii=False))
    params = csv.with_suffix(".params.json")
    if params.exists():
        shutil.copyfile(params, folder / "params.json")
    check.discard(csv)                           # from here on the packed copy is the recording
    return folder, evaluated(folder)["result"]


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def evaluated(folder):
    """play.json of a test. Made from the recording if it is missing or comes from an older method."""
    doc = read(folder / "play.json")
    if doc.get("result", {}).get("method") != METHOD:
        note = doc.get("note") or read(folder / "note.json").get("note", "")
        doc = {"id": folder.name, "note": note, "result": load(folder / "recording.csv.gz")}
        check.write(folder / "play.json", json.dumps(doc, ensure_ascii=False, indent=1))
    return doc


# ------------------------------------------------------------------ toolcrib

def notes(r, drives):
    """The findings in English: everything in toolcrib is."""
    out = []
    for ax in drives:
        v = r["axes"][ax]
        if v["play_mm"] and v["rise"] != "portal":
            what = {"soft": "creeps up, which looks like soft friction (wipers, seals) rather than play",
                    "step": "steps up, which looks like play: check fixed bearing, nut, coupling and pulley",
                    "unclear": "rises neither clearly in a step nor softly: check with a dial gauge"}[v["rise"]]
            out.append(f"{ax.upper()}: about {v['play_mm']:g} mm after a reversal until the torque is back. It {what}.")
    if "y1" in drives:
        g = r["gantry"]
        weak = "Y1" if r["axes"]["y1"]["friction_pct"] < r["axes"]["y2"]["friction_pct"] else "Y2"
        light = "Y1" if r["axes"]["y1"]["mass"] < r["axes"]["y2"]["mass"] else "Y2"
        if weak == light and g["friction_share"] < SHARE_BAD and g["mass_share"] < MASS_BAD:
            out.append(f"{weak} hardly carries any load and is dragged along by the portal: something there is probably loose.")
        elif g["friction_share"] < SHARE_ODD or g["mass_share"] < MASS_ODD:
            out.append(f"{weak if g['friction_share'] < SHARE_ODD else light} carries less than the other side: play, uneven friction or a "
                       "twisted portal.")
    return out or ["No play found."]


def documents(folder):
    """What toolcrib gets: X and the gantry are separate programs, so each has its own reference and verdict."""
    doc = evaluated(folder)
    r = doc["result"]
    at = datetime.datetime.strptime(folder.name, "play-%Y%m%d-%H%M%S").astimezone().isoformat()
    params = read(folder / "params.json").get("drives", {})
    nc = TUNING_NC.read_bytes()
    for axis, drives in (("x", ("x",)), ("y", ("y1", "y2"))):
        axes = {}
        for ax in drives:
            v = r["axes"][ax]
            axes[ax] = {**v, "play_mm": v["play_mm"] if v["play_mm"] and v["rise"] in ("step", "unclear") else 0.0, "load_after_mm": v["play_mm"],
                        "inertia_ratio": round(v["mass"] - 1, 3)}
        yield {"schema": 1, "id": f"{folder.name}-{axis}", "machine": check.MACHINE, "kind": "check", "at": at, "note": doc["note"],
               "params": {d: {p: v for p, v in params[d].items() if p != "P2.030"} for d in drives if d in params},
               "program": {"name": f"play_{axis}", "version": VERSION, "sha256": hashlib.sha256(nc).hexdigest()},
               "metrics": {"method": r["method"], "axes": axes, "gantry": r["gantry"] if axis == "y" else None, "notes": notes(r, drives)}}


def send():
    """Sends every test toolcrib doesn't have. Sending twice is harmless."""
    sent = 0
    for folder in sorted(check.RUNS.glob("play-*")):
        raw = folder / "recording.csv.gz"
        if (folder / "sent.json").exists() or not raw.exists():
            continue
        try:
            docs = list(documents(folder))
        except metrics.Unusable as e:
            print(f"{folder.name}: nicht auswertbar, wird nicht gesendet ({e})")
            continue
        for doc in docs:
            check.call("POST", "/api/axis/runs", json.dumps(doc, ensure_ascii=False).encode(), "application/json")
            with open(raw, "rb") as f:
                check.call("PUT", f"/api/axis/runs/{doc['id']}/files/{raw.name}", f, "application/gzip", raw.stat().st_size)
        check.write(folder / "sent.json", json.dumps([doc["id"] for doc in docs]))
        print(f"{folder.name}: an toolcrib gesendet, dort unter Axes, X und Y, 'Play test'")
        sent += 1
    return sent


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--note", default="", help="z. B. was seit dem letzten Test gemacht wurde")
    s = sub.add_parser("show")
    s.add_argument("recording", type=Path, nargs="?")
    sub.add_parser("send")
    o = ap.parse_args(argv)
    try:
        if o.cmd == "show":
            last = o.recording or max(check.RUNS.glob("play-*/recording.csv.gz"), default=None)
            if last is None:
                raise check.Failed(f"Kein Spieltest in {check.RUNS}.")
            show(load(last))
        elif o.cmd == "send":
            if not send():
                print("Nichts zu senden.")
        else:
            folder, result = store(check.record("play"), o.note)
            print(f"\nGespeichert in {folder}")
            show(result, previous(before=folder.name))
            print()
            try:
                send()
            except check.Failed as e:
                print(f"NICHT GESENDET: {e}\nDer Test bleibt hier gespeichert. Später: check/play.py send", file=sys.stderr)
                return 3
    except metrics.Unusable as e:
        print(f"Aufnahme unbrauchbar: {e}", file=sys.stderr)
        return 1
    except (check.Failed, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
