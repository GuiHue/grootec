#!/usr/bin/env python3
"""Complete tunings, side by side: one set with 2DOF, one with feed-forward (or any other pair).

    ./sets.py save 2dof                   store the values of the present guided session under this name
    ./sets.py list
    ./sets.py compare 2dof feedforward    both sets by their own recordings, no run needed
    ./write_params.py set feedforward     what would change in the drives; with --write it is written after approval

A set is sets/NAME.json. It needs a clean recording of X and Y together (program xy) with exactly its values; the values come
from the ledger of the session, not from this file. Z is stored too when it can be read and is in manual mode.
This script only reads. Standard library only.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETS = Path(os.environ.get("TUNE_SETS") or HERE / "sets")
sys.path.insert(0, str(HERE / "guide"))
import engine  # noqa: E402
import tune  # noqa: E402

DOF = 0x1000
NAMES = {**engine.NAME, "z": "Z"}


class Problem(Exception):
    """Text for the user."""


def path(name):
    try:
        return SETS / f"{tune.check_name(name)}.json"
    except tune.Refused as err:
        raise Problem(str(err)) from None


def load(name):
    try:
        return json.loads(path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = ", ".join(sorted(p.stem for p in SETS.glob("*.json"))) or "none"
        raise Problem(f"The set '{name}' doesn't exist or can't be read. Available: {have}.") from None


def session(name):
    try:
        s = tune.Session(tune.check_name(name)) if name else tune.current()
        return s, engine.trace(engine.fold(s.events()))
    except (tune.Refused, OSError) as err:
        raise Problem(f"The session can't be read: {err}") from None


def clean(tr, program, values):
    """Newest clean recording of this program with exactly these values."""
    return next((t for t in reversed(tr["timeline"]) if t["type"] == "record" and t["program"] == program and not t["trouble"]
                 and t["values"] == values), None)


def as_text(values):
    return {d: {p: tune.reader_text(p, v) for p, v in c.items()} for d, c in values.items()}


def proven(name):
    """(set, {drive: {parameter: text}}). X and Y as the ledger has them for the recording the set names."""
    doc = load(name)
    _, tr = session(doc["session"])
    rec = next((t for t in tr["timeline"] if t["type"] == "record" and t["n"] == doc["recording"]), None)
    if not rec or rec["trouble"] or rec["program"] != "xy":
        raise Problem(f"The clean recording {doc['recording']} of set '{name}' is missing in session {doc['session']}.")
    drives = as_text(rec["values"])
    if any(doc["drives"].get(d) != drives[d] for d in drives):
        raise Problem(f"sets/{name}.json differs from the ledger of the session. Save it again: ./sets.py save {name} --replace")
    if drives["y1"] != drives["y2"]:
        raise Problem("Y1 and Y2 differ in this set.")
    if any(int(drives[d]["P2.032"], 16) for d in drives):
        raise Problem("A set is only valid in manual mode (P2.032 = 0).")
    return doc, drives | ({"z": doc["drives"]["z"]} if "z" in doc["drives"] else {})


def read_z(two_dof):
    """(values or None, why not)"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "z.json"
        try:
            subprocess.run([sys.executable, str(HERE / "read_params.py"), "z", "--json", str(f)], capture_output=True, timeout=60)
            z = json.loads(f.read_text())["drives"]["z"]
            mode, special = int(z["P2.032"], 16), int(z["P2.094"], 16)
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            return None, "Z can't be read right now"
    if mode:
        return None, "Z isn't tuned yet (P2.032 is not 0)"
    if bool(special & DOF) != two_dof:
        return None, "Z has another 2DOF setting than this set"
    import write_params
    return {p: f"0x{int(v, 16):04X}" if isinstance(v, str) else f"{v:g}" for p, v in z.items() if p in write_params.LIMITS and v is not None}, ""


def cmd_save(o):
    s, tr = session(o.session)
    now = tr["params"]
    rec = clean(tr, "xy", now)
    if not rec:
        raise Problem(f"Session {s.name} has no clean recording of program xy with exactly the present values. "
                      "A set only counts once X and Y have run together.")
    f = path(o.name)
    if f.exists() and not o.replace:
        raise Problem(f"The set '{o.name}' already exists. Overwrite it with --replace.")
    two_dof = bool(now["x"]["P2.094"] & DOF)
    z, why = read_z(two_dof)
    single = {g: clean(tr, g, now) for g in engine.GROUPS}
    doc = {"schema": 1, "name": o.name, "mode": "2dof" if two_dof else "feedforward", "session": s.name, "recording": rec["n"],
           "saved_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "drives": as_text(now) | ({"z": z} if z else {}), "goals": rec["goals"], "xy": rec["metrics"],
           **{g: r["metrics"] for g, r in single.items() if r}}
    SETS.mkdir(exist_ok=True)
    tune.write_file(f, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    out = [f"Set '{o.name}' saved ({tune.MODE_NAME[doc['mode']]}), proven by recording {rec['n']} of session {s.name}."]
    if why:
        out.append(f"Without Z: {why}. Z stays as it is when you switch.")
    if (now["x"]["P2.094"] ^ now["y1"]["P2.094"]) & 0x300:
        out.append("Caution: vibration elimination (P2.094 bits 8 and 9) is set differently on X and Y. It only acts with 2DOF and shapes the command there.")
    return out


def cmd_list(_o):
    rows = []
    for f in sorted(SETS.glob("*.json")):
        d = load(f.stem)
        rows.append((d["name"], tune.MODE_NAME[d["mode"]], d["session"], d["saved_at"][:16].replace("T", " "), ", ".join(NAMES[a] for a in d["drives"])))
    return tune.table(rows, ("Set", "Method", "Session", "saved", "Axes")) if rows else ["No set saved yet."]


def figures(d):
    """{what: value or None}. Smaller is better."""
    out = {}
    for g in engine.GROUPS:
        out[f"Lag of {engine.NAME[g]}, ms"] = engine.lag(d["xy"], g)
        for key, text in (("overshoot_um", "Overshoot of {}, µm"), ("settle_ms", "Settling of {}, ms"), ("vib_pct", "Vibration of {}, %")):
            v = [d[g]["axes"][a].get(key) for a in engine.GROUPS[g]] if g in d else [None]
            out[text.format(engine.NAME[g])] = None if None in v else max(v)
    for i in engine.contour_items(d["xy"]):
        out[f"{i['what']}, µm"] = i["um"]
    out["Largest contour error, % of the goal"] = 100 * engine.score(d["xy"], d["goals"])[0]
    return out


def cmd_compare(o):
    a, b = load(o.a), load(o.b)
    if a["xy"]["version"] != b["xy"]["version"] or a["xy"]["method"] != b["xy"]["method"]:
        raise Problem("The recordings come from different program or evaluation versions and can't be compared.")
    fa, fb = figures(a), figures(b)
    rows = []
    for k in fa:
        x, y = fa[k], fb.get(k)
        both = x is not None and y is not None
        better = "" if not both or abs(x - y) <= 0.05 * max(x, y) else o.a if x < y else o.b
        rows.append((k, *("–" if v is None else tune.de(v) for v in (x, y)), better))
    out = [f"{d['name']}: {tune.MODE_NAME[d['mode']]}, recording {d['recording']} of session {d['session']}" for d in (a, b)] + [""]
    out += tune.table(rows, ("", o.a, o.b, "smaller (by over 5 %)"))
    if a["goals"] != b["goals"]:
        out += ["", "Caution: the sessions had different goals, the last line can't be compared."]
    return out + ["", "Contour errors count, not lag: little lag with circles that are too large is worse."]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(required=True)
    c = sub.add_parser("save")
    c.add_argument("name")
    c.add_argument("--session", help="otherwise the active one")
    c.add_argument("--replace", action="store_true")
    c.set_defaults(fn=cmd_save)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.set_defaults(fn=cmd_compare)
    o = ap.parse_args(argv)
    try:
        print("\n".join(o.fn(o)))
    except Problem as err:
        print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
