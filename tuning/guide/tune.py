#!/usr/bin/env python3
"""Guided XY tuning: keeps the ledger of a session and tells the next step (rules in SPEC.md and engine.py).

    guide/tune.py new <name>                     new session, becomes the current one
    guide/tune.py use <name>                     switch to another session
    guide/tune.py status                         stage, parameters per drive, last results
    guide/tune.py next                           the one next step
    guide/tune.py read                       reads all values from the drives over EtherCAT (read only) into the ledger
    guide/tune.py params x P2.000=56 P2.004=226  values READ BACK from the drive (x, y1, y2 or y = both sides)
    guide/tune.py add <csv> --noise yes|no       evaluate and store a recording; noise = whistling or humming heard?
    guide/tune.py params x --file x.txt          the same from a text file, one "P2.000 56" per line
    guide/tune.py abort --reason "..."           the run was stopped because of noise or shaking: counts as trouble, takes the change back
    guide/tune.py observe --noise yes|no         correct the noise answer of the newest recording
    guide/tune.py goal --um 20 --feed 1500       contour goal for 1500, 6000 or 8000 mm/min
    guide/tune.py approve <gate> <choice>        guide/tune.py void <n> --reason "..."
    guide/tune.py report                         write sessions/<name>/report.html
    guide/tune.py replay                         recompute everything from the files, exit 1 on any difference
    guide/tune.py repair                         put a half-written last line of the ledger aside

--json prints the result for machines. Never touches the drives, HAL or LinuxCNC.
Exit code: 0 = done, 1 = refused or difference found, 2 = recording not usable, 3 = stored, but values deviate.
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import tempfile
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine                    # noqa: E402
from engine import DRIVES, NAME, PARAMS, StateError, canonical, de, show      # noqa: E402

HERE = Path(__file__).resolve().parent
SESSIONS = Path(os.environ.get("TUNE_SESSIONS") or HERE / "sessions")
IGNORE = "# which session is current is a matter of this computer; reports are generated\n.current\n*/report.html\n*/.lock\n"
FIRST = "0" * 64


class Refused(Exception):
    """Text for the user (German); nothing was stored."""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.code = code


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def file_sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_file(path, text):
    """Whole or not at all."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------------ ledger

class Session:
    def __init__(self, name):
        self.name, self.dir = name, SESSIONS / name
        self.path = self.dir / "events.jsonl"

    @contextlib.contextmanager
    def lock(self):
        with open(self.dir / ".lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def raw(self):
        """Events as stored. Refuses a ledger that is damaged or was edited."""
        data = self.path.read_bytes()
        lines = data.split(b"\n")
        tail = lines.pop()
        if tail:
            raise Refused(f"Die letzte Zeile von {self.path} ist unvollständig (Absturz oder Stromausfall beim Schreiben). Der Eintrag "
                          "wurde nie bestätigt. 'guide/tune.py repair' legt den Rest beiseite, danach den letzten Befehl wiederholen.")
        out, prev = [], FIRST
        for n, ln in enumerate(lines, 1):
            try:
                ev = json.loads(ln)
                h = ev.pop("hash")
            except (ValueError, KeyError, AttributeError):
                raise Refused(f"Zeile {n} von {self.path} ist beschädigt. Bitte aus der Sicherung (git) wiederherstellen.") from None
            if ev.get("prev") != prev or h != sha(canonical(ev)) or ev.get("n") != n:
                raise Refused(f"Zeile {n} von {self.path} wurde nachträglich verändert oder verschoben. Das Protokoll gilt nicht mehr.")
            out.append(ev)
            prev = h
        self.prev = prev
        return out

    def events(self):
        """Events with the metrics filled in from their files."""
        out = self.raw()
        for ev in out:
            if ev["type"] == "record":
                p = self.dir / ev["metrics_file"]
                try:
                    text = p.read_bytes()
                except OSError:
                    raise Refused(f"Die Auswertung {p} fehlt. Bitte aus der Sicherung (git) wiederherstellen.") from None
                if sha(text) != ev["metrics_sha256"]:
                    raise Refused(f"Die Auswertung {p} wurde nachträglich verändert. Bitte aus der Sicherung (git) wiederherstellen.")
                ev["metrics"] = json.loads(text)
        return out

    def append(self, evs, ev):
        """Check and store one event. Returns (trace before, trace after)."""
        before = None
        if evs:
            state = engine.fold(evs)
            no = engine.admissible(state, ev)
            if no:
                raise Refused(no)
            before = engine.trace(state)
        after = engine.trace(engine.fold(evs + [ev]))
        stored = {k: v for k, v in ev.items() if k != "metrics"}
        stored |= {"n": len(evs) + 1, "t": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                   "prev": self.prev if evs else FIRST, "decision": sha(canonical(before["step"])) if before else None}
        stored["hash"] = sha(canonical(stored))
        data = (canonical(stored) + "\n").encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            size = os.fstat(fd).st_size
            if os.write(fd, data) != len(data):
                os.ftruncate(fd, size)
                raise Refused("Der Eintrag konnte nicht vollständig geschrieben werden (Datenträger voll?). Es wurde nichts gespeichert.")
            os.fsync(fd)
        finally:
            os.close(fd)
        return before, after


def current():
    try:
        name = (SESSIONS / ".current").read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    s = Session(name)
    if not name or not s.path.exists():
        raise Refused("Es ist keine Sitzung ausgewählt. Neu beginnen: guide/tune.py new <name>, wechseln: guide/tune.py use <name>.")
    return s


def check_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}", name):
        raise Refused("Der Name darf nur Buchstaben, Ziffern, - und _ enthalten.")
    return name


def rel(path):
    """Inside the repository relative, so that a copy on another computer still finds it."""
    p, base = Path(path).resolve(), HERE.parent
    return str(p.relative_to(base)) if p.is_relative_to(base) else str(p)


def csv_path(ev):
    return HERE.parent / ev["csv"]          # an absolute path stays absolute


def evaluate(path):
    import metrics
    try:
        return metrics.evaluate(str(path))
    except metrics.Unusable as e:
        raise Refused(f"AUFNAHME UNBRAUCHBAR: {e}\nEs wurde nichts gespeichert. Bitte dieselbe Aufnahme wiederholen.\n"
                      "Hat die Maschine dabei laut gepfiffen oder gerüttelt: nicht wiederholen, sondern guide/tune.py abort --reason \"...\"", 2) from None


# ------------------------------------------------------------------ texts

def table(rows, head):
    rows = [[str(c) for c in r] for r in [head] + rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return ["  " + "  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip() for r in rows]


def set_rows(change):
    """[(who, param, old, new, meaning)], Y1 and Y2 in one line where they are the same."""
    out = []
    for d in DRIVES:
        for p, (a, b) in change.get(d, {}).items():
            if d == "y2" and change.get("y1", {}).get(p) == [a, b]:
                continue
            who = "Y1 + Y2" if d == "y1" and change.get("y2", {}).get(p) == [a, b] else NAME[d]
            out.append((who, p, show(p, a), show(p, b), PARAMS[p][3]))
    return out


def params_command(change):
    out, done = [], set()
    for d in DRIVES:
        if d in done or d not in change:
            continue
        both = d == "y1" and "y2" in change and list(change["y1"]) == list(change["y2"])
        done |= {"y1", "y2"} if both else {d}
        out.append(f"guide/tune.py params {'y' if both else d} " + " ".join(f"{p}=..." for p in change[d]))
    return out


def step_text(step):
    k = step["kind"]
    out = [f"{step['title']}   [{step['stage']}]", "", "Grund: " + step["reason"], ""]
    if k == "SET":
        change = step["set"]
        y = any(d in change for d in ("y1", "y2"))
        out += ["1. Maschine AUS.", "2. Diese Werte in die Antriebe eintragen:", ""]
        out += table(set_rows(change), ("Antrieb", "Parameter", "alt", "neu", "Bedeutung"))
        out += ["", "3. Werte aus den Antrieben zurücklesen (Maschine bleibt aus):", "", "     guide/tune.py read", "",
                "   Falls das nicht geht, in der Antriebssoftware ablesen und melden:", ""] + ["     " + c for c in params_command(change)]
        out += [""]
        if y:
            out += ["   ACHTUNG Portal: Die Maschine bleibt AUS, bis Y1 UND Y2 beide fertig sind."]
            if len([d for d in ("y1", "y2") if d in change]) == 1:
                d = "y1" if "y1" in change else "y2"
                out += [f"   Offen ist noch {NAME[d]}."]
        if not step["record"]:
            out += ["4. Maschine bleibt AUS. Es folgt noch ein Schritt: guide/tune.py next"]
        else:
            out += ["4. Erst wenn keine Abweichung angezeigt wird: Maschine EIN."]
            out += [f"5. Danach folgt eine Aufnahme mit Programm '{step['record']}'."]
    elif k == "RECORD":
        p = step["record"]
        out += ["1. In einem zweiten Terminal die Aufzeichnung starten:", "", f"     cd {HERE.parent}", f"     ./record.sh {p}", "",
                f"2. In LinuxCNC (gestartet mit ./run-xy.sh) nc/guide_{p}.ngc laden und starten. Vorschub-Override 100 %. Hand am Not-Aus.",
                "3. Hinhören: Pfeift oder brummt etwas? Bei lautem Pfeifen oder Rütteln Not-Aus, dann: guide/tune.py abort --reason \"...\"", "4. Nach dem Programmende auswerten:", "",
                "     guide/tune.py add <Datei> --noise yes|no"]
    elif k == "READ":
        out += ["Maschine AUS lassen.", "", "     guide/tune.py read", "", "liest alle Antriebe über EtherCAT aus. Es fehlen:", ""]
        out += ["  " + c for c in step["checks"]]
        out += ["", "Falls das nicht geht: in der Antriebssoftware ablesen und melden, zum Beispiel zum Beispiel: guide/tune.py params x P2.000=56 P2.004=226 P1.037=37.7 P2.094=0x1090",
                "y steht für Y1 und Y2 zusammen, aber nur, wenn beide Antriebe wirklich denselben Wert zeigen."]
    if k in ("STOP", "GATE", "DONE", "WAIT"):
        out += ["  - " + c for c in step["checks"]]
    if k == "GATE":
        g = step["gate"]
        out += ["", "Entscheiden mit:"] + [f"     guide/tune.py approve {g['name']} {c}" for c in g["choices"]]
    if k == "DONE":
        out += [""]
    return out


def param_table(params):
    rows = []
    for p, spec in PARAMS.items():
        v = [params[d].get(p) for d in DRIVES]
        rows.append((p, *[show(p, x) for x in v], spec[3] + ("   <-- Y1 und Y2 verschieden!" if v[1] != v[2] else "")))
    return table(rows, ("Parameter", "X", "Y1", "Y2", "Bedeutung"))


def record_text(t, goals):
    """Key figures of one recording."""
    m, rows = t["metrics"], []
    for d in DRIVES:
        a = (m.get("axes") or {}).get(d)
        if a:
            rows.append((NAME[d], de(a["lag_ms"], 2), de(a.get("overshoot_um")), de(a["vib_pct"]), de(a["peak_torque_pct"], 0),
                         de(a.get("friction_pct")), de(a.get("inertia_ratio"))))
    out = [f"Aufnahme {t['n']}, Programm {t['program']}"]
    if rows:
        out += table([[c if c != "?" else "-" for c in r] for r in rows],
                     ("Achse", "Nachlauf ms", "Überschwingen µm", "Schwingung %", "Spitzenmoment %", "Reibung %", "Trägheit"))
    y = m.get("gantry") or {}
    if y.get("skew_um") is not None:
        out.append(f"  Portal: Y1 und Y2 laufen bis {de(y['skew_um'])} µm auseinander.")
    if y.get("fight_pct") is not None:
        out.append(f"  Portal: Y1 und Y2 drücken mit {de(abs(y['fight_pct']))} % gegeneinander."
                   + (" Das ist Mechanik (Ausrichtung, HOME_OFFSET), kein Reglerwert." if abs(y["fight_pct"]) > 15 else ""))
    items = [(i, engine.goal_for(i["feed"], goals)) for i in engine.contour_items(m)]
    if items:
        sc, worst = engine.score(m, goals)
        for g in goals:
            v = [i for i, h in items if h == g]
            if v:
                w = max(v, key=lambda i: i["um"])
                out.append(f"  Bahnfehler bis F{g['feed']}: {de(w['um'])} µm, Ziel {de(g['um'], 0)} µm"
                           + (" erreicht" if w["um"] <= g["um"] else f" NICHT erreicht ({w['what']})"))
    out += ["  AUFFÄLLIG: " + x for x in t["trouble"]] or ["  Keine Auffälligkeit."]
    for n in m.get("notes") or []:
        out.append("  Hinweis der Auswertung: " + str(n))
    return out


def deviations(before, after, drives, given):
    """(lines, bad) after `params`: every value against the proposal that was open."""
    step, out, bad = before["step"], [], False
    for d in drives:
        for p, v in given.items():
            old, want = before["params"][d].get(p), step["set"].get(d, {}).get(p)
            if want:
                ok = v == want[1]
                txt = "wie vorgesehen" if ok else (f"noch der alte Wert, vorgesehen ist {show(p, want[1])}" if v == want[0] else
                                                   f"ABWEICHUNG, vorgesehen ist {show(p, want[1])}")
            elif old is None or step["kind"] == "READ":
                ok, txt = True, "eingetragen"
            elif old == v:
                ok, txt = True, "unverändert"
            else:
                target = step["kind"] == "WAIT"
                ok, txt = target, f"geändert, vorher {show(p, old)}" + ("" if target else ". Das war NICHT vorgesehen")
            bad |= not ok
            out.append((NAME[d], p, show(p, v), ("" if ok else "!! ") + txt))
    lines = table(out, ("Antrieb", "Parameter", "Wert", "")) if out else []
    diff = [p for p in PARAMS if after["params"]["y1"].get(p) != after["params"]["y2"].get(p)]
    diff = [p for p in diff if p in after["params"]["y1"] and p in after["params"]["y2"]]
    if diff:
        bad = bad or not any(d in after["step"]["set"] for d in ("y1", "y2"))
        lines += ["", "!! Y1 UND Y2 SIND VERSCHIEDEN: " + ", ".join(
            f"{p} ({show(p, after['params']['y1'][p])} / {show(p, after['params']['y2'][p])})" for p in diff),
            "!! MASCHINE AUS LASSEN, bis beide gleich sind."]
    if after["step"]["kind"] == "WAIT":
        bad = True
        lines += ["", "!! " + after["step"]["title"] + ".", "!! " + after["step"]["reason"]]
    return lines, bad


# ------------------------------------------------------------------ commands: return (lines, data for --json, exit code)

def cmd_new(o):
    s = Session(check_name(o.name))
    if s.dir.exists():
        raise Refused(f"Die Sitzung '{o.name}' gibt es schon. Wechseln mit: guide/tune.py use {o.name}")
    limits = json.loads((HERE / "limits.json").read_text(encoding="utf-8"))
    (s.dir / "metrics").mkdir(parents=True)
    if not (SESSIONS / ".gitignore").exists():
        write_file(SESSIONS / ".gitignore", IGNORE)
    _, t = s.append([], {"type": "init", "engine": engine.ENGINE, "limits": limits})
    write_file(SESSIONS / ".current", o.name + "\n")
    return [f"Sitzung '{o.name}' angelegt.", "", *step_text(t["step"])], {"session": o.name, "step": t["step"]}, 0


def cmd_use(o):
    s = Session(check_name(o.name))
    if not s.path.exists():
        have = sorted(p.parent.name for p in SESSIONS.glob("*/events.jsonl"))
        raise Refused(f"Die Sitzung '{o.name}' gibt es nicht. Vorhanden: {', '.join(have) or 'keine'}.")
    write_file(SESSIONS / ".current", o.name + "\n")
    return [f"Sitzung '{o.name}' ist jetzt aktiv."], {"session": o.name}, 0


def cmd_status(o):
    s = current()
    t = engine.trace(engine.fold(s.events()))
    step = t["step"]
    out = [f"Sitzung {s.name}, Stufe {step['stage']}, nächster Schritt: {step['title']}",
           "Ziele: " + ", ".join(f"{de(g['um'], 0)} µm bis F{g['feed']}" for g in t["goals"]), "", *param_table(t["params"])]
    last = {}
    for r in t["timeline"]:
        if r["type"] == "record":
            last[r["program"]] = r
    for r in last.values():
        out += ["", *record_text(r, t["goals"])]
    for g, c in t["caps"].items():
        names = {"gain": "P2.004 × (1 + P1.037)"}
        out += [f"Grenze {NAME[g]}: {names.get(k, k)} unter {de(v, 0)}" for k, v in c.items()]
    return out, {"session": s.name, **{k: t[k] for k in ("step", "params", "goals", "caps")}}, 0


def cmd_next(o):
    s = current()
    t = engine.trace(engine.fold(s.events()))
    out = step_text(t["step"])
    if t["step"]["kind"] == "DONE":
        out += param_table(t["params"])
    return out, t["step"], 0


def cmd_params(o):
    s, given = current(), {}
    values = list(o.values)
    if o.file:
        try:
            lines = Path(o.file).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            raise Refused(f"Die Datei {o.file} lässt sich nicht lesen.") from None
        values += ["=".join(re.split(r"\s*[=;:\s]\s*", ln.split("#")[0].strip(), maxsplit=1)) for ln in lines if ln.split("#")[0].strip()]
    if not values:
        raise Refused("Keine Werte angegeben. Schreibweise: P2.004=226, oder --file mit einer Zeile je Parameter.")
    for a in values:
        m = re.fullmatch(r"[Pp](\d)[.-](\d{1,3})=(.+)", a)
        if not m:
            raise Refused(f"'{a}' verstehe ich nicht. Schreibweise: P2.004=226")
        p = f"P{m[1]}.{int(m[2]):03d}"
        if p in given:
            raise Refused(f"{p} ist doppelt angegeben.")
        given[p] = engine.parse_value(p, m[3])
    with s.lock():
        evs = s.events()
        ev = {"type": "params", "drive": o.drive, "values": given}
        if o.note:
            ev["note"] = o.note
        before, after = s.append(evs, ev)
    lines, bad = deviations(before, after, engine.GROUPS.get(o.drive, (o.drive,)), given)
    step = after["step"]
    if after["timeline"][-1:] and any(t["type"] == "restart" for t in after["timeline"][len(before["timeline"]):]):
        lines += ["", "Als bewusste Abweichung eingetragen. Die Messung beginnt mit diesen Werten von vorn."]
    if step["kind"] == "SET":
        lines += ["", "Noch offen: " + ", ".join(f"{NAME[d]} {p} = {show(p, v[1])}" for d, c in step["set"].items() for p, v in c.items()),
                  "Maschine AUS lassen."]
    elif not bad:
        lines += ["", "Keine Abweichung." + (" Maschine darf eingeschaltet werden." if step["kind"] == "RECORD" else "")]
    return lines + ["Weiter mit: guide/tune.py next"], {"deviates": bad, "step": step}, 3 if bad else 0


def from_reader(doc):
    """Output of ../read_params.py --json -> ledger values (raw drive units where the ledger uses them)."""
    out, missing = {}, []
    for d in DRIVES:
        got = (doc.get("drives") or {}).get(d) or {}
        out[d] = {}
        for p, spec in PARAMS.items():
            v = got.get(p)
            if v is None:
                missing.append(f"{NAME[d]} {p}")
                continue
            if spec[2].startswith("hex"):
                v = int(v, 16)
            elif p in ("P2.091", "P2.092"):       # reader: %, ledger: 0.1 %
                v = round(v * 10)
            elif p == "P1.008":                   # reader: ms, ledger: 10 ms
                v = round(v / 10)
            out[d][p] = engine.check_value(p, v)
    return out, missing


def read_drives(save=None):
    """Values of the drives now. Refused with code 4 if they can't be read. Only reads (`ethercat upload`)."""
    script = os.environ.get("TUNE_READER") or str(HERE.parent / "read_params.py")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "params.json"
        try:
            r = subprocess.run([sys.executable, script, *DRIVES, "--json", str(f)], capture_output=True, text=True, timeout=120)
            text = f.read_text(encoding="utf-8")
            out = from_reader(json.loads(text))
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            why = (r.stderr.strip() or str(e)) if isinstance(e, FileNotFoundError) and "r" in locals() else str(e)
            raise Refused(f"Die Antriebe lassen sich nicht auslesen: {why}\nDie Werte stattdessen mit 'guide/tune.py params' melden.", 4) from None
    if save:
        write_file(Path(save), text)
    return out


def ledger_rows(ledger, drives):
    """Values in the drives that differ from the ledger."""
    return [f"{NAME[d]} {p}: im Antrieb {show(p, v)}, im Protokoll {show(p, ledger[d].get(p))}"
            for d in DRIVES for p, v in drives[d].items() if ledger[d].get(p) != v]


def cmd_read(o):
    drives, missing = read_drives(o.save)
    pairs = [p for p in PARAMS if p in drives["y1"] and p in drives["y2"] and drives["y1"][p] != drives["y2"][p]]
    lines = ["!! Y1 UND Y2 SIND VERSCHIEDEN: " + ", ".join(f"{p} ({show(p, drives['y1'][p])} / {show(p, drives['y2'][p])})" for p in pairs),
             "!! MASCHINE AUS LASSEN, bis beide gleich sind."] if pairs else []
    if o.check:                                   # before a recording: change nothing
        try:
            ledger = engine.fold(current().events())["params"]
        except Refused:
            return lines + ["Keine Sitzung aktiv, geprüft wurde nur Y1 gegen Y2."], {"differences": pairs}, 3 if pairs else 0
        rows = ledger_rows(ledger, drives)
        lines += ["!! " + r for r in rows]
        if rows:
            lines += ["Im Antrieb stehen andere Werte als im Protokoll. Zuerst: guide/tune.py read"]
        if missing:
            lines += ["Nicht lesbar: " + ", ".join(missing)]
        bad = bool(rows or pairs)
        return lines or ["Antriebe geprüft: Werte wie im Protokoll, Y1 und Y2 gleich."], {"differences": rows + pairs}, 3 if bad else 4 if missing else 0
    s = current()
    with s.lock():
        evs = s.events()
        state = engine.fold(evs)
        kind = engine.decide(state)["kind"]
        if kind not in ("READ", "SET", "WAIT") and not ledger_rows(state["params"], drives):
            return ["Unverändert, die Antriebe stehen wie im Protokoll.", "Weiter mit: guide/tune.py next"], {"deviates": False}, 0
        given = {d: v for d, v in drives.items() if v}
        if not given:
            raise Refused("Es kam kein einziger Wert zurück.", 4)
        ev = {"type": "params", "drives": given, "source": "ethercat"}
        if o.note:
            ev["note"] = o.note
        before, after = s.append(evs, ev)
    bad, rows = False, []
    for d in given:
        ls, b = deviations(before, after, (d,), given[d])
        bad |= b
        rows += [x for x in ls if "vorgesehen" in x or "geändert" in x or "alte Wert" in x]
    lines = rows + lines
    step = after["step"]
    if step["kind"] == "WAIT":
        lines += ["", "!! " + step["title"] + ".", "!! " + step["reason"]]
    if missing:
        lines += ["", "Nicht lesbar, bitte mit 'guide/tune.py params' melden: " + ", ".join(missing)]
    if not rows and not bad:
        lines = [f"Alle Werte aus {len(given)} Antrieben eingetragen."] + lines
    if step["kind"] == "RECORD" and not bad and not pairs:
        lines += ["", "Keine Abweichung. Maschine darf eingeschaltet werden."]
    else:
        lines += ["", "Maschine AUS lassen."]
    return lines + ["Weiter mit: guide/tune.py next"], {"deviates": bad, "step": step}, 3 if bad else 0


def cmd_add(o):
    s, path = current(), Path(o.csv)
    if not path.is_file():
        raise Refused(f"Die Datei {path} gibt es nicht.")
    with s.lock():
        evs = s.events()
        digest = file_sha(path)
        void = {e["index"] for e in evs if e["type"] == "void"}
        for e in evs:
            if e["type"] == "record" and e["sha256"] == digest and e["n"] not in void:
                raise Refused(f"Diese Datei ist schon als Aufnahme {e['n']} eingetragen. Jede Aufnahme muss ein eigener Lauf sein.")
        # the file name carries the start time: a recording from before the last change shows other values
        when = re.search(r"(\d{8}-\d{6})\.csv$", path.name)
        changed = next((e["t"] for e in reversed(evs) if e["type"] == "params"), None)
        if when and changed:
            made = datetime.datetime.strptime(when[1], "%Y%m%d-%H%M%S")
            if made < datetime.datetime.fromisoformat(changed).replace(tzinfo=None):
                raise Refused("Die Aufnahme ist älter als die letzte Meldung von Parametern und gehört darum nicht sicher zu den jetzigen "
                              "Werten. Bitte neu aufnehmen.")
        side = path.with_suffix(".params.json")   # written by record.sh right before the recording
        if side.is_file():
            rows = ledger_rows(engine.fold(evs)["params"], from_reader(json.loads(side.read_text(encoding="utf-8")))[0])
            if rows:
                raise Refused("Während der Aufnahme standen andere Werte in den Antrieben als im Protokoll:\n  " + "\n  ".join(rows)
                              + "\nZuerst 'guide/tune.py read', dann neu aufnehmen.")
        m = evaluate(path)
        if m["sha256"] != digest:
            raise Refused("Die Datei hat sich während der Auswertung verändert. Läuft die Aufzeichnung noch?")
        text = json.dumps(m, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
        name = f"metrics/{len(evs) + 1:03d}-{m['program']}.json"
        ev = {"type": "record", "csv": rel(path), "sha256": digest, "program": m["program"], "version": m["version"],
              "noise": o.noise == "yes", "metrics_file": name, "metrics_sha256": sha(text), "metrics": json.loads(text),
              "revision": sum(e["type"] == "params" for e in evs)}
        no = engine.admissible(engine.fold(evs), ev)
        if no:
            raise Refused(no)
        write_file(s.dir / name, text)
        _, after = s.append(evs, ev)
    goals = after["goals"]
    r = next(t for t in after["timeline"] if t["type"] == "record" and t["n"] == len(evs) + 1)
    return [*record_text(r, goals), "", "Weiter mit: guide/tune.py next"], \
        {"n": r["n"], "trouble": r["trouble"], "metrics": m, "step": after["step"]}, 0


def simple(ev, text):
    s = current()
    with s.lock():
        _, after = s.append(s.events(), ev)
    return [text, "Weiter mit: guide/tune.py next"], {"step": after["step"]}, 0


def cmd_observe(o):
    return simple({"type": "observe", "noise": o.noise == "yes", "note": o.note or ""}, "Beobachtung eingetragen.")


def cmd_abort(o):
    step = engine.decide(engine.fold(current().events()))
    if step["kind"] != "RECORD":
        raise Refused(f"Jetzt ist keine Aufnahme an der Reihe, sondern: {step['title']}.")
    return simple({"type": "abort", "program": step["record"], "reason": o.reason},
                  "Abbruch eingetragen. Maschine AUS lassen, bis der nächste Schritt gelesen ist.")


def cmd_goal(o):
    return simple({"type": "goal", "um": o.um, "feed": o.feed}, f"Ziel eingetragen: {de(o.um)} µm bis F{o.feed}.")


def cmd_approve(o):
    return simple({"type": "approve", "gate": o.gate, "choice": o.choice}, f"Entscheidung '{o.gate}' = '{o.choice}' eingetragen.")


def cmd_void(o):
    return simple({"type": "void", "index": o.n, "reason": o.reason}, f"Aufnahme {o.n} ist ungültig und wird nicht mehr benutzt.")


def cmd_report(o):
    import report
    s = current()
    evs = s.events()
    path = s.dir / "report.html"
    write_file(path, report.render(s.name, evs, csv_path))
    return [f"Bericht geschrieben: {path}"], {"report": str(path)}, 0


def cmd_replay(o):
    s = current()
    bad, evs = [], s.events()
    state = None
    for ev in evs:
        n = ev["n"]
        if state is None:
            if ev.get("engine") != engine.ENGINE:
                bad.append(f"Die Sitzung entstand mit Regelversion {ev.get('engine')}, jetzt gilt {engine.ENGINE}.")
        else:
            if sha(canonical(engine.decide(state))) != ev["decision"]:
                bad.append(f"Ereignis {n}: Der vorher vorgeschlagene Schritt kommt heute anders heraus.")
            no = engine.admissible(state, ev)
            if no:
                bad.append(f"Ereignis {n}: nicht zulässig. {no}")
        if ev["type"] == "record":
            p = csv_path(ev)
            if not p.is_file():
                bad.append(f"Aufnahme {n}: Die Datei {p} fehlt, die Auswertung lässt sich nicht nachrechnen.")
            elif file_sha(p) != ev["sha256"]:
                bad.append(f"Aufnahme {n}: Die Datei {p} wurde verändert.")
            else:
                try:
                    if canonical({**evaluate(p), "file": 0}) != canonical({**ev["metrics"], "file": 0}):
                        bad.append(f"Aufnahme {n}: Die Auswertung ergibt heute andere Zahlen.")
                except Refused as e:
                    bad.append(f"Aufnahme {n}: {e}")
        state = engine.apply(state, ev, n)
    out = ["!! " + b for b in bad] or [f"{len(evs)} Ereignisse nachgerechnet, keine Abweichung."]
    return out, {"events": len(evs), "differences": bad}, 1 if bad else 0


def cmd_repair(o):
    s = current()
    with s.lock():
        data = s.path.read_bytes()
        keep, _, tail = data.rpartition(b"\n")
        if not tail:
            s.raw()
            return ["Das Protokoll ist in Ordnung."], {"repaired": False}, 0
        k = 1
        while (aside := s.dir / f"events.broken-{k}").exists():
            k += 1
        aside.write_bytes(tail)
        with open(s.path, "r+b") as f:
            f.truncate(len(keep) + 1 if keep else 0)
            os.fsync(f.fileno())
    s.raw()
    return [f"Unvollständige Zeile nach {aside.name} verschoben. Bitte den letzten Befehl wiederholen."], {"repaired": True}, 0


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="Ausgabe für Programme")
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = q.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, **kw):
        c = sub.add_parser(name, parents=[common], **kw)
        c.set_defaults(fn=fn)
        return c
    add("new", cmd_new).add_argument("name")
    add("use", cmd_use).add_argument("name")
    add("status", cmd_status)
    add("next", cmd_next)
    c = add("read", cmd_read)
    c.add_argument("--note", help="Grund für eine bewusste Abweichung; die Messung beginnt dann von vorn")
    c.add_argument("--check", action="store_true", help="nur mit dem Protokoll vergleichen, nichts eintragen")
    c.add_argument("--save", metavar="FILE", help="gelesene Werte zusätzlich als JSON speichern")
    c = add("params", cmd_params)
    c.add_argument("drive", choices=["x", "y", "y1", "y2"], type=str.lower)
    c.add_argument("values", nargs="*", metavar="P2.004=226")
    c.add_argument("--file", help="Textdatei mit einer Zeile je Parameter: P2.004 226")
    c.add_argument("--note", help="Grund für eine bewusste Abweichung; die Messung beginnt dann von vorn")
    c = add("add", cmd_add)
    c.add_argument("csv")
    c.add_argument("--noise", choices=["yes", "no"], required=True, help="Pfeifen oder Brummen gehört?")
    add("abort", cmd_abort).add_argument("--reason", required=True, help="Was war zu hören oder zu sehen?")
    c = add("observe", cmd_observe)
    c.add_argument("--noise", choices=["yes", "no"], required=True)
    c.add_argument("--note")
    c = add("goal", cmd_goal)
    c.add_argument("--um", type=lambda s: float(s.replace(",", ".")), required=True)
    c.add_argument("--feed", type=int, required=True)
    c = add("approve", cmd_approve)
    c.add_argument("gate")
    c.add_argument("choice")
    c = add("void", cmd_void)
    c.add_argument("n", type=int)
    c.add_argument("--reason", required=True)
    add("report", cmd_report)
    add("replay", cmd_replay)
    add("repair", cmd_repair)
    o = q.parse_args(argv)
    try:
        lines, data, code = o.fn(o)
    except (Refused, StateError) as e:
        code = getattr(e, "code", 1)
        print(json.dumps({"error": str(e)}, ensure_ascii=False) if o.json else str(e), file=sys.stdout if o.json else sys.stderr)
        return code
    try:
        print(json.dumps(data, ensure_ascii=False, indent=1) if o.json else "\n".join(lines), flush=True)
    except BrokenPipeError:                    # `tune.py status | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return code


if __name__ == "__main__":
    sys.exit(main())
