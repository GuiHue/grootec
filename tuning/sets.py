#!/usr/bin/env python3
"""Complete tunings, side by side: one set with 2DOF, one with feed-forward (or any other pair).

    ./sets.py save 2dof                   store the values of the present guided session under this name
    ./sets.py list
    ./sets.py compare 2dof feedforward    both sets by their own recordings, no run needed
    ./write_params.py set feedforward     what would change in the drives; with --write it is written after approval

A set is sets/NAME.json. It needs a clean recording of X and Y together (program xy) with exactly its values; the values come
from the ledger of the session, not from this file. Z is stored too when it can be read and is in manual mode. Texts are German.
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
    """German text for the user."""


def path(name):
    try:
        return SETS / f"{tune.check_name(name)}.json"
    except tune.Refused as err:
        raise Problem(str(err)) from None


def load(name):
    try:
        return json.loads(path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = ", ".join(sorted(p.stem for p in SETS.glob("*.json"))) or "keine"
        raise Problem(f"Den Satz '{name}' gibt es nicht oder er ist nicht lesbar. Vorhanden: {have}.") from None


def session(name):
    try:
        s = tune.Session(tune.check_name(name)) if name else tune.current()
        return s, engine.trace(engine.fold(s.events()))
    except (tune.Refused, OSError) as err:
        raise Problem(f"Die Sitzung lässt sich nicht lesen: {err}") from None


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
        raise Problem(f"Zum Satz '{name}' fehlt in der Sitzung {doc['session']} die saubere Aufnahme {doc['recording']}.")
    drives = as_text(rec["values"])
    if any(doc["drives"].get(d) != drives[d] for d in drives):
        raise Problem(f"sets/{name}.json weicht vom Protokoll der Sitzung ab. Neu speichern: ./sets.py save {name} --replace")
    if drives["y1"] != drives["y2"]:
        raise Problem("Y1 und Y2 sind in diesem Satz verschieden.")
    if any(int(drives[d]["P2.032"], 16) for d in drives):
        raise Problem("Ein Satz gilt nur im manuellen Modus (P2.032 = 0).")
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
            return None, "Z lässt sich gerade nicht lesen"
    if mode:
        return None, "Z ist noch nicht getunt (P2.032 ist nicht 0)"
    if bool(special & DOF) != two_dof:
        return None, "Z hat 2DOF anders eingestellt als dieser Satz"
    import write_params
    return {p: f"0x{int(v, 16):04X}" if isinstance(v, str) else f"{v:g}" for p, v in z.items() if p in write_params.LIMITS and v is not None}, ""


def cmd_save(o):
    s, tr = session(o.session)
    now = tr["params"]
    rec = clean(tr, "xy", now)
    if not rec:
        raise Problem(f"In der Sitzung {s.name} fehlt eine saubere Aufnahme mit Programm xy und genau den jetzigen Werten. "
                      "Ein Satz gilt erst, wenn X und Y zusammen gelaufen sind.")
    f = path(o.name)
    if f.exists() and not o.replace:
        raise Problem(f"Den Satz '{o.name}' gibt es schon. Überschreiben mit --replace.")
    two_dof = bool(now["x"]["P2.094"] & DOF)
    z, why = read_z(two_dof)
    single = {g: clean(tr, g, now) for g in engine.GROUPS}
    doc = {"schema": 1, "name": o.name, "mode": "2dof" if two_dof else "feedforward", "session": s.name, "recording": rec["n"],
           "saved_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "drives": as_text(now) | ({"z": z} if z else {}), "goals": rec["goals"], "xy": rec["metrics"],
           **{g: r["metrics"] for g, r in single.items() if r}}
    SETS.mkdir(exist_ok=True)
    tune.write_file(f, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    out = [f"Satz '{o.name}' gespeichert ({tune.MODE_NAME[doc['mode']]}), belegt durch Aufnahme {rec['n']} der Sitzung {s.name}."]
    if why:
        out.append(f"Ohne Z: {why}. Beim Umschalten bleibt Z, wie es ist.")
    if (now["x"]["P2.094"] ^ now["y1"]["P2.094"]) & 0x300:
        out.append("Achtung: Die Schwingungstilgung (P2.094 Bit 8 und 9) steht bei X anders als bei Y. Sie wirkt nur mit 2DOF und verformt dort den Befehl.")
    return out


def cmd_list(_o):
    rows = []
    for f in sorted(SETS.glob("*.json")):
        d = load(f.stem)
        rows.append((d["name"], tune.MODE_NAME[d["mode"]], d["session"], d["saved_at"][:16].replace("T", " "), ", ".join(NAMES[a] for a in d["drives"])))
    return tune.table(rows, ("Satz", "Verfahren", "Sitzung", "gespeichert", "Achsen")) if rows else ["Noch kein Satz gespeichert."]


def figures(d):
    """{what: value or None}. Smaller is better."""
    out = {}
    for g in engine.GROUPS:
        out[f"Nachlauf {engine.NAME[g]}, ms"] = engine.lag(d["xy"], g)
        for key, text in (("overshoot_um", "Überschwingen {}, µm"), ("settle_ms", "Einschwingen {}, ms"), ("vib_pct", "Schwingung {}, %")):
            v = [d[g]["axes"][a].get(key) for a in engine.GROUPS[g]] if g in d else [None]
            out[text.format(engine.NAME[g])] = None if None in v else max(v)
    for i in engine.contour_items(d["xy"]):
        out[f"{i['what']}, µm"] = i["um"]
    out["Größter Bahnfehler, % des Ziels"] = 100 * engine.score(d["xy"], d["goals"])[0]
    return out


def cmd_compare(o):
    a, b = load(o.a), load(o.b)
    if a["xy"]["version"] != b["xy"]["version"] or a["xy"]["method"] != b["xy"]["method"]:
        raise Problem("Die Aufnahmen stammen von verschiedenen Programm- oder Auswertungsversionen und lassen sich nicht vergleichen.")
    fa, fb = figures(a), figures(b)
    rows = []
    for k in fa:
        x, y = fa[k], fb.get(k)
        both = x is not None and y is not None
        better = "" if not both or abs(x - y) <= 0.05 * max(x, y) else o.a if x < y else o.b
        rows.append((k, *("–" if v is None else tune.de(v) for v in (x, y)), better))
    out = [f"{d['name']}: {tune.MODE_NAME[d['mode']]}, Aufnahme {d['recording']} der Sitzung {d['session']}" for d in (a, b)] + [""]
    out += tune.table(rows, ("", o.a, o.b, "kleiner (über 5 %)"))
    if a["goals"] != b["goals"]:
        out += ["", "Achtung: Die Sitzungen hatten verschiedene Ziele, die letzte Zeile ist nicht vergleichbar."]
    return out + ["", "Es zählen die Bahnfehler, nicht der Nachlauf: Wenig Nachlauf mit zu großen Kreisen ist schlechter."]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(required=True)
    c = sub.add_parser("save")
    c.add_argument("name")
    c.add_argument("--session", help="sonst die aktive")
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
