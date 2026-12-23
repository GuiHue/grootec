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
    guide/tune.py propose x:P2.004=250 y:P2.089=60 --predict lag_x=13 --see "..." --cause "..." --why "..." --after "..."
                                                 Claude's next values with the explanation for the user, refused beyond the limits per step
    guide/tune.py propose --back 23 | --done   (each with --reason)     --two-dof on|off   (explained like values)
    guide/tune.py lead claude|rules              who picks the values from the next part on (new sessions: claude)
    guide/tune.py plan                           write the plan file for the next step and show the command that needs the user's yes
    guide/tune.py step PLAN.json --write         after that yes: values into the drives, wait for homing, record and evaluate
                                                 the ONE test run that the user starts
    guide/tune.py analysis x --image shot.png --gm 18.7 --pm 67.1 --fc 35.4 --fp 151.9 --shown P2.004=226 P2.006=36 P1.037=37.7
                                                 System Analysis of ASDA-Soft (or: analysis x --skip "reason")
    guide/tune.py upload                         send stored rounds to toolcrib (only if configured)
    guide/tune.py report                         write sessions/<name>/report.html
    guide/tune.py replay                         recompute everything from the files, exit 1 on any difference
    guide/tune.py repair                         put a half-written last line of the ledger aside

--json prints the result for machines. Only `step PLAN --write` changes drives, and only with the user's approval of
exactly that plan (tuning/approval.py). Nothing here starts motion. Everything else leaves the drives, HAL and LinuxCNC alone.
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
IGNORE = "# which session is current is a matter of this computer; reports are generated\n.current\n*/report.html\n*/.lock\n*/rounds/*.sent\n"
FIRST = "0" * 64
EXPLAIN = {"see": "Befund", "cause": "Ursache im Regelkreis", "why": "Warum hier drehen", "after": "Danach zu sehen oder zu hören"}      # required for every proposal of Claude
# What a parameter does, in plain words. Printed with every plan that changes it.
KNOBS = {
    "P1.037": "Sagt dem Antrieb, wie schwer die Achse im Verhältnis zum Motor ist. Zu klein: Die Achse ist weicher als gerechnet. Zu groß: wirkt wie zu viel P2.004.",
    "P2.004": "Wie hart der Motor eine falsche Drehzahl korrigiert. Höher: steifer, und P2.000 darf mit. Zu hoch: Pfeifen oder Brummen.",
    "P2.006": "Räumt den Rest aus, den P2.004 stehen lässt, vor allem durch Reibung. Zu hoch: Die Achse schwingt nach.",
    "P2.000": "Wie hart eine falsche Position korrigiert wird. Höher: Störungen und Reibung lenken weniger ab. Zu hoch gegenüber P2.004: Überschwingen, langsames Schaukeln.",
    "P2.089": "Wie schnell die Achse dem Befehl folgt. Höher: weniger Nachlauf. Zu hoch: Überschwingen beim Anhalten. X und Y müssen gleich nachlaufen, sonst werden Kreise oval.",
    "P2.025": "Filter gegen Resonanz. Kleiner Wert: weniger Verzögerung, der Regler hat mehr Reserve, aber hohe Töne kommen eher durch.",
    "P2.049": "Filter der gemessenen Drehzahl. Kleiner Wert: weniger Verzögerung, der Regler hat mehr Reserve, aber mehr Rauschen im Motorstrom.",
    "P1.062": "Zusätzliches Moment gegen Reibung beim Richtungswechsel. Höher: kleinere Beule. Zu hoch: Beule zur anderen Seite.",
    "P2.002": "Gibt dem Lageregler die Geschwindigkeit vorab mit, nur ohne 2DOF. Höher: weniger Nachlauf. Zu hoch: Überschwingen.",
    "P2.003": "Glättet die Vorsteuerung P2.002. Kleiner: Sie kommt früher, weniger Überschwingen beim Anhalten. Zu klein: rauer Lauf, Geräusch.",
    "P2.091": "Vorsteuerung bei 2DOF. Kleiner: ruhiger beim Anfahren und Anhalten, dafür mehr Nachlauf.",
    "P2.092": "Vorsteuerung bei 2DOF. Kleiner: ruhiger beim Anfahren und Anhalten, dafür mehr Nachlauf.",
    "P2.094": "Schaltet unter anderem 2DOF: Das Folgen auf den Befehl und das Ausregeln von Störungen lassen sich dann getrennt einstellen.",
    "P2.026": "Unterdrückt Störungen, zum Beispiel Reibung, wirkt nur ohne 2DOF. Höher: Störungen lenken weniger ab. Zu hoch: Die Achse schwingt nach.",
    "P2.032": "Betriebsart der Verstärkungen. 0 = von Hand: Der Antrieb ändert nichts mehr von selbst.",
}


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


MODE_NAME = {"2dof": "2DOF", "feedforward": "Feedforward, 2DOF aus"}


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

    def mode(self):
        return self.raw()[0].get("mode", "2dof")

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


def reason_text(reason):
    """An explained proposal with one line per part, any other reason as it is."""
    for label in (*EXPLAIN.values(), "Vorhersage", "Die festen Regeln würden"):
        reason = reason.replace(f" {label}: ", f"\n  {label}: ")
    return "Grund: " + reason


def knobs_text(params):
    rows = [f"  {p}  {KNOBS[p]}" for p in PARAMS if p in params and p in KNOBS]
    return ["", "Was diese Parameter tun:"] + rows if rows else []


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
    out = [f"{step['title']}   [{step['stage']}]", "", reason_text(step["reason"]), ""]
    if k in ("SET", "RECORD"):
        out += ["Mit Claude: guide/tune.py plan  (zeigt Werte, Fahrbereich und den Befehl zur Freigabe)", "", "Von Hand:"]
    if k == "SET":
        change = step["set"]
        y = any(d in change for d in ("y1", "y2"))
        out += ["1. Maschine AUS.", "2. Diese Werte in die Antriebe eintragen:", ""]
        out += table(set_rows(change), ("Antrieb", "Parameter", "alt", "neu", "Bedeutung"))
        out += knobs_text({p for c in change.values() for p in c})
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
    elif k == "ANALYSIS":
        out += ["1. LinuxCNC schließen. Not-Aus in Reichweite: Die Analyse regt den Motor kurz selbst an, X muss frei stehen, nahe der Mitte.",
                "2. ASDA-Soft mit dem Antrieb X verbinden, System Analysis öffnen.",
                "3. Analysis Type '[1]: Speed Open-loop', Haken bei 'Enable Low Frequency Analysis', Rated Current 50 %, dann Run.",
                "4. Screenshot vom ganzen Fenster: links die Parameter (A-Line), rechts beide Kurven, unten Gain Margin und Phase Margin.",
                "5. Einmalig sinnvoll, nicht nötig: Screenshot der 'Inertia (Weight) Estimation' von X (JL/JM), als Gegenprobe zur Aufnahme.", "",
                "     guide/tune.py analysis x --image <Bild> --gm <dB> --pm <Grad> --fc <Hz> --fp <Hz> --shown P2.004=.. P2.006=.. P1.037=.. [--peak 2700:-15] [--inertia 38.3]",
                "", "gm = Gain Margin, pm = Phase Margin, fc = Gain Crossover Frequency, fp = Phase Crossover Frequency.",
                "Ohne Screenshot weiter: guide/tune.py analysis x --skip \"Grund\""]
    elif k == "READ":
        out += ["Maschine AUS lassen.", "", "     guide/tune.py read", "", "liest alle Antriebe über EtherCAT aus. Es fehlen:", ""]
        out += ["  " + c for c in step["checks"]]
        out += ["", "Falls das nicht geht: in der Antriebssoftware ablesen und melden, zum Beispiel: guide/tune.py params x P2.000=56 P2.004=226 P1.037=37.7 P2.094=0x1090",
                "y steht für Y1 und Y2 zusammen, aber nur, wenn beide Antriebe wirklich denselben Wert zeigen."]
    elif k == "PROPOSE":
        out += lead_text(step["lead"])
    if k in ("STOP", "GATE", "DONE", "WAIT", "PROPOSE"):
        out += ["  - " + c for c in step["checks"]]
    if k == "GATE":
        g = step["gate"]
        out += ["", "Entscheiden mit:"] + [f"     guide/tune.py approve {g['name']} {c}" for c in g["choices"]]
    if k == "DONE":
        out += [""]
    return out


def rule_text(rule):
    """The proposal of the fixed rules in one line."""
    rows = "; ".join(f"{who} {p} {a} -> {b}" for who, p, a, b, _ in set_rows(rule["set"]))
    return rows or rule["title"]


def lead_text(lead):
    rows = [(NAME[g], p, show(p, lead["base"][g][p]), f"{show(p, lo)} bis {show(p, hi)}", PARAMS[p][3])
            for g, c in lead["range"].items() for p, (lo, hi) in c.items()]
    c = engine.LEAD
    return ["In diesem Schritt erlaubt:", ""] + table(rows, ("Achse", "Parameter", "jetzt", "erlaubt", "Bedeutung")) + [
        "", f"Höchstens {c['params']} Parameter je Schritt (P2.025 und P2.049 zählen zusammen). P2.004 × (1 + P1.037) steigt höchstens um {de(100 * c['gain'] - 100, 0)} %"
        + "".join(f", {NAME[g]} höchstens bis {de(v, 0)}" for g, v in lead["gain_max"].items() if v < 1e8) + ".",
        f"Saubere Aufnahmen, zu denen es zurück geht: {', '.join(map(str, lead['proven']))}. Noch erlaubte Auffälligkeiten: {lead['trouble_left']}.", "",
        "Die festen Regeln würden: " + rule_text(lead["rule"]), "  Grund: " + lead["rule"]["reason"], "",
        "     guide/tune.py propose x:P2.004=... --predict lag_x=... --see \"Befund\" --cause \"Ursache\" --why \"warum dieser Parameter\" --after \"was danach zu sehen oder zu hören ist\"",
        f"     Vorhersagen: {', '.join(engine.PREDICT)} (ms, µm, %, % des Ziels)",
        "     guide/tune.py propose --back <Aufnahme> | --done, jeweils mit --reason" + ("" if lead["part"] != "xy" else ", oder --two-dof on|off, erklärt wie Werte"), ""]


def param_table(params):
    rows = []
    for p, spec in PARAMS.items():
        v = [params[d].get(p) for d in DRIVES]
        if p in engine.FF_ONLY and v == [None] * 3:
            continue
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
    _, t = s.append([], {"type": "init", "engine": engine.ENGINE, "limits": limits, **({} if o.rules else {"lead": "claude"}),
                         **({"mode": o.mode} if o.mode != "2dof" else {})})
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
    out = [f"Sitzung {s.name} ({MODE_NAME[t['mode']]}), Stufe {step['stage']}, nächster Schritt: {step['title']}",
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


READER_UNIT = {"P2.091": 10, "P2.092": 10, "P2.090": 1000, "P1.008": 0.1}      # ledger = reader * this: %, %, -, ms there; raw steps here


def from_reader(doc, mode="2dof"):
    """Output of ../read_params.py --json -> ledger values (raw drive units where the ledger uses them), as far as this mode keeps them."""
    out, missing = {}, []
    for d in DRIVES:
        got = (doc.get("drives") or {}).get(d) or {}
        out[d] = {}
        for p in engine.names(mode):
            v = got.get(p)
            if v is None:
                missing.append(f"{NAME[d]} {p}")
                continue
            if isinstance(v, str):                # hex there, also P2.032, which is a plain number here
                v = int(v, 16)
            elif p in READER_UNIT:
                v = round(v * READER_UNIT[p])
            out[d][p] = engine.check_read(p, v)
    return out, missing


def read_drives(save=None, mode="2dof"):
    """Values of the drives now. Refused with code 4 if they can't be read. Only reads (`ethercat upload`)."""
    script = os.environ.get("TUNE_READER") or str(HERE.parent / "read_params.py")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "params.json"
        try:
            r = subprocess.run([sys.executable, script, *DRIVES, "--json", str(f)], capture_output=True, text=True, timeout=120)
            text = f.read_text(encoding="utf-8")
            out = from_reader(json.loads(text), mode)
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
    try:
        mode = current().mode()
    except Refused:
        if not o.check:
            raise
        mode = "2dof"
    drives, missing = read_drives(o.save, mode)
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
            rows = ledger_rows(engine.fold(evs)["params"], from_reader(json.loads(side.read_text(encoding="utf-8")), s.mode())[0])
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
        (s.dir / "rounds").mkdir(exist_ok=True)
        n = len(evs) + 1
        write_file(s.dir / "rounds" / f"{n:03d}-{m['program']}.json", json.dumps(round_doc(s, s.events(), n), ensure_ascii=False, indent=1) + "\n")
    sent = upload(s)
    goals = after["goals"]
    r = next(t for t in after["timeline"] if t["type"] == "record" and t["n"] == len(evs) + 1)
    return [*record_text(r, goals), *([sent] if sent else []), "", "Weiter mit: guide/tune.py next"], \
        {"n": r["n"], "trouble": r["trouble"], "metrics": m, "step": after["step"]}, 0


def reader_text(p, v):
    """Ledger value the way read_params.py prints it and write_params.py takes it."""
    if PARAMS[p][2].startswith("hex") or p == "P2.032":
        return f"0x{v:04X}"
    return f"{v / READER_UNIT.get(p, 1):g}"


def make_plan(step):
    """(changes, everything) for the open SET. The drive may recalculate gains with P2.032, so that one goes alone:
    to manual mode before the others, to an automatic mode after them."""
    todo = [(d, p, a, b) for d in DRIVES for p, (a, b) in step["set"].get(d, {}).items()]
    mode = [t for t in todo if t[1] == "P2.032"]
    rest = [t for t in todo if t[1] != "P2.032"]
    now = todo if not mode or not rest else mode if all(t[3] == 0 for t in mode) else rest
    names = {(d, p) for d, p, _, _ in now}
    return now, len(now) == len(todo), [p for d, p in names if d in ("y1", "y2") and ({"y1": "y2", "y2": "y1"}[d], p) not in names]


def cmd_plan(o):
    import runner
    s = current()
    t = engine.trace(engine.fold(s.events()))
    step = t["step"]
    if step["kind"] not in ("SET", "RECORD"):
        raise Refused(f"Jetzt gibt es nichts zu planen, sondern: {step['title']}. Siehe guide/tune.py next")
    now, full, single = make_plan(step) if step["kind"] == "SET" else ([], True, [])
    changes = [f"{d}:{p}={reader_text(p, a)}:{reader_text(p, b)}" for d, p, a, b in now]
    for p in sorted(set(single)):                   # the writer wants both sides named, also where one is right already
        d, other = next((d, {"y1": "y2", "y2": "y1"}[d]) for d, q, _, _ in now if q == p)
        v = reader_text(p, t["params"][other][p])
        changes.append(f"{other}:{p}={v}:{v}")
    program = step["record"] if full else None
    try:
        run = runner.run_block(program) if program else None
    except runner.Problem as e:
        raise Refused(str(e)) from None
    plan = {"reason": f"{step['title']}. {step['reason']}", "changes": changes, "session": s.name, "decision": sha(canonical(step))}
    if run:
        plan["run"] = run
    n = len(s.raw())
    path = s.dir / "plans" / f"{n:03d}.json"
    path.parent.mkdir(exist_ok=True)
    write_file(path, json.dumps(plan, indent=1, ensure_ascii=False) + "\n")
    name = rel(path)
    out = [step["title"], "", reason_text(step["reason"]), ""]
    out += table(set_rows({d: {p: [a, b] for q, p, a, b in now if q == d} for d in DRIVES}), ("Antrieb", "Parameter", "alt", "neu", "Bedeutung")) \
        if now else ["Es wird kein Wert geändert."]
    out += knobs_text({p for _, p, _, _ in now})
    if run:
        a = run["area_abs_mm"]
        out += ["", f"Danach EIN Testlauf: {run['program']}, bewegt {run['axes']}, höchstens {run['max_feed']}.",
                f"Erlaubter Bereich, Maschinenkoordinaten: X {a['x'][0]:g} bis {a['x'][1]:g}, Y {a['y'][0]:g} bis {a['y'][1]:g}, Z bleibt oben.",
                f"Vorher: {run['before']}.", "",
                *(["1. LinuxCNC schließen (sonst wird nichts geschrieben)."] if now else []),
                f"{'2' if now else '1'}. Freigabe für diesen Befehl geben:"]
        cmd = f"./guide/tune.py step {name} --write"
    else:
        out += ["", "Danach bleibt die Maschine AUS." + ("" if full else " Der Rest dieses Schritts folgt mit dem nächsten Plan."), "",
                "1. LinuxCNC schließen.", "2. Freigabe für diesen Befehl geben:"]
        cmd = f"./write_params.py --plan {name} --write"
    out += ["", "     " + cmd, ""]
    if run:
        out += [f"3. {'Danach ' if now else ''}Du startest: LinuxCNC mit ./run-xy.sh, F1, F2, Home All. Das Programm ist dann geladen, und du startest es."]
    else:
        out += ["3. guide/tune.py read"]
    return out, {"plan": name, "command": cmd, "changes": changes, "run": run}, 0


def cmd_step(o):
    import runner
    s, path = current(), Path(o.plan)
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        program = Path(plan["run"]["program"]).stem.removeprefix("guide_") if plan.get("run") else None
        changes = plan["changes"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"Der Plan {path} lässt sich nicht lesen: {e!r}") from None
    if program not in runner.REACH:
        raise Refused("Dieser Plan enthält keinen Testlauf. Nur Werte schreibt ./write_params.py --plan.")
    evs = s.events()
    step = engine.decide(engine.fold(evs))
    if plan.get("session") != s.name or plan.get("decision") != sha(canonical(step)):
        raise Refused("Der Plan passt nicht mehr zum offenen Schritt. Neu planen: guide/tune.py plan")

    def say(text):
        print(text, file=sys.stderr, flush=True)
    try:
        runner.check_run_block(program, plan["run"])
        if changes and runner.Mill.running():
            raise Refused("LinuxCNC läuft noch. Erst schließen, dann denselben Befehl noch einmal. Es wurde nichts geschrieben.")
        if not o.write:
            return ["Plan geprüft, er passt zum offenen Schritt. Es wurde nichts geschrieben und nichts bewegt."], {"ok": True}, 0
        if not runner.approved(path):
            raise Refused("Keine Freigabe. Den Befehl genau so und allein ausführen, Claude Code im Hauptordner des Repositorys gestartet.")
        if changes:
            out = path.with_suffix(".written.json")
            say(runner.write_values(path, out))
            lines, data, code = cmd_read(argparse.Namespace(save=None, check=False, note=None))
            say("\n".join(lines[:-1]))
            if code or data["step"]["kind"] != "RECORD" or data["step"]["record"] != program:
                raise Refused("Nach dem Schreiben stehen nicht die geplanten Werte in den Antrieben. Kein Lauf. Weiter mit: guide/tune.py next", 3)
    except runner.Problem as e:
        raise Refused(str(e)) from None
    base = {"type": "run", "plan": plan, "plan_sha256": file_sha(path), "program": program}

    def note(**kw):
        with s.lock():
            s.append(s.events(), {**base, **kw})
    try:
        csv = runner.execute(program, plan["run"]["area_abs_mm"], s.name, say)
    except runner.Problem as e:
        note(ok=False, moved=e.moved, trip=e.trip, text=str(e))
        if e.trip in (1, 2, 3):                     # the machine showed that these values don't work
            with s.lock():
                s.append(s.events(), {"type": "abort", "program": program, "reason": str(e)})
            raise Refused(f"{e}\nDas zählt als Auffälligkeit und ist eingetragen. LinuxCNC schließen, dann: guide/tune.py next", 2) from None
        raise Refused(f"{e}\nDie Werte bleiben, der Lauf muss neu freigegeben werden: guide/tune.py plan", 2) from None
    note(ok=True, csv=rel(csv), csv_sha256=file_sha(csv))
    lines, data, code = cmd_add(argparse.Namespace(csv=str(csv), noise="no"))
    return ["Lauf beendet und ausgewertet, ohne gemeldetes Geräusch.", "", *lines, "Hat es gepfiffen oder gebrummt: guide/tune.py observe --noise yes"], data, code


def cmd_analysis(o):
    s = current()
    if o.skip:
        return simple({"type": "analysis", "drive": o.drive, "values": None, "reason": o.skip}, "Ohne System Analysis weiter, eingetragen.")
    if not o.image or None in (o.gm, o.pm, o.fc, o.fp) or not o.shown:
        raise Refused("Es fehlen Angaben: --image, --gm, --pm, --fc, --fp und --shown (oder --skip \"Grund\").")
    img = Path(o.image)
    if not img.is_file() or img.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise Refused(f"{img} ist kein Bild (.png oder .jpg).")
    shown = {}
    for a in o.shown:
        k, _, v = a.partition("=")
        shown[k.upper()] = engine.parse_value(k.upper(), v)
    for k in ("P2.004", "P2.006", "P1.037"):
        if k not in shown:
            raise Refused(f"--shown braucht mindestens P2.004, P2.006 und P1.037, wie im Screenshot angezeigt. Es fehlt {k}.")
    peaks = []
    for a in o.peak or []:
        m = re.fullmatch(r"([\d.]+):(-?[\d.]+)", a)
        if not m:
            raise Refused("--peak bitte als Frequenz:dB, zum Beispiel 2700:-15")
        peaks.append([float(m[1]), float(m[2])])
    with s.lock():
        evs = s.events()
        now = engine.fold(evs)["params"][o.drive]
        bad = [f"{k}: im Bild {show(k, v)}, im Protokoll {show(k, now.get(k))}" for k, v in shown.items() if now.get(k) != v]
        if bad:
            raise Refused("Der Screenshot gehört zu anderen Werten als den jetzigen: " + "; ".join(bad) + ". Bitte neu messen.")
        name = f"analysis/{len(evs) + 1:03d}-{o.drive}{img.suffix.lower()}"
        ev = {"type": "analysis", "drive": o.drive, "image": name, "image_sha256": file_sha(img), "shown": shown,
              "values": {"gm": o.gm, "pm": o.pm, "fc": o.fc, "fp": o.fp, "peaks": peaks, "inertia": o.inertia}}
        no = engine.admissible(engine.fold(evs), ev)
        if no:
            raise Refused(no)
        (s.dir / "analysis").mkdir(exist_ok=True)
        (s.dir / name).write_bytes(img.read_bytes())
        _, after = s.append(evs, ev)
    return ["System Analysis eingetragen und Bild gespeichert.", "Weiter mit: guide/tune.py next"], {"step": after["step"]}, 0


# ------------------------------------------------------------------ rounds for toolcrib (schema 1)

def round_doc(s, evs, n):
    """Everything about recording n as one document. evs = the whole session with metrics."""
    rec = evs[n - 1]
    before = engine.trace(engine.fold(evs[:n]))
    params = engine.fold(evs[:n - 1])["params"]
    sets = [t for t in before["timeline"] if t["type"] in ("set", "record")]
    last = sets[-2] if len(sets) > 1 and sets[-2]["type"] == "set" else None
    run = next((e for e in reversed(evs[:n - 1]) if e["type"] == "run" and e.get("csv_sha256") == rec["sha256"]), None)
    return {"schema": 1, "id": f"groot-{s.name}-{n:03d}-{rec['sha256'][:8]}", "machine": "groot", "kind": "tuning", "session": s.name, "set": before["mode"], "at": rec["t"],
            "program": {"name": rec["program"], "version": rec["version"], "sha256": run["plan"]["run"]["program_sha256"] if run else None},
            "params": {d: {p: t if (t := reader_text(p, v)).startswith("0x") else float(t) for p, v in c.items()}
                       for d, c in params.items()},
            "metrics": rec["metrics"], "goals": before["goals"], "noise": rec["noise"],
            "decision": last and {"stage": last["stage"], "title": last["title"], "reason": last["reason"], "changes": last["set"],
                                  **next(({"predict": v["predict"]} for v in before["verdicts"] if v["n"] == n), {})},
            "approval": run and {"by": "Bediener, Freigabe in Claude Code", "at": run["t"], "text": run["plan"]["reason"]},
            "plots": None, "note": "; ".join(next(t for t in before["timeline"] if t["type"] == "record" and t["n"] == n)["trouble"])}


def upload(s):
    """Send rounds that toolcrib doesn't have yet. Never raises: the machine side must work without a network."""
    import urllib.request
    conf = Path(os.environ.get("TOOLCRIB_CONFIG") or Path.home() / ".config" / "groot" / "toolcrib.json")
    if not conf.is_file():
        return None
    done = 0
    try:
        c = json.loads(conf.read_text(encoding="utf-8"))
        for f in sorted((s.dir / "rounds").glob("*.json")):
            mark = f.with_suffix(".sent")
            if mark.exists():
                continue
            q = urllib.request.Request(c["url"].rstrip("/") + "/api/axis/runs", f.read_bytes(), method="POST",
                                       headers={"Authorization": f"Bearer {c['token']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(q, timeout=5):
                mark.touch()
            done += 1
        return f"toolcrib: {done} Runde(n) übertragen."
    except Exception as e:                       # noqa: BLE001 - offline, wrong token, wrong file: only worth a line
        return f"toolcrib: nicht übertragen ({e}). Liegt lokal bereit, später: guide/tune.py upload"


def cmd_upload(o):
    text = upload(current())
    return [text or "toolcrib ist nicht eingerichtet (~/.config/groot/toolcrib.json mit url und token)."], {"result": text}, 0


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


def cmd_lead(o):
    return simple({"type": "lead", "who": o.who}, "Ab dem nächsten Abschnitt wählt " + ("Claude die Werte." if o.who == "claude" else "das Skript die Werte nach festen Regeln."))


def cmd_propose(o):
    s, new, predict = current(), {}, {}
    for a in o.values:
        m = re.fullmatch(r"([xyXY]):[Pp](\d)[.-](\d{1,3})=(.+)", a)
        if not m:
            raise Refused(f"'{a}' verstehe ich nicht. Schreibweise: x:P2.004=250 oder y:P2.089=60 (y = Y1 und Y2)")
        g, p = m[1].lower(), f"P{m[2]}.{int(m[3]):03d}"
        if p in new.setdefault(g, {}):
            raise Refused(f"{g}:{p} ist doppelt angegeben.")
        new[g][p] = engine.parse_value(p, m[4])
    for a in o.predict or []:
        k, _, v = a.partition("=")
        try:
            predict[k] = float(v.replace(",", "."))
        except ValueError:
            raise Refused(f"'{a}' verstehe ich nicht. Schreibweise: lag_x=14") from None
    reason = " ".join((o.reason or "").split())
    if new or o.two_dof:
        parts = {k: " ".join((getattr(o, k) or "").split()) for k in EXPLAIN}
        missing = [f"--{k} ({EXPLAIN[k]})" for k, v in parts.items() if not v]
        if missing:
            raise Refused("Zu diesem Vorschlag fehlt die Erklärung: " + ", ".join(missing) + ".")
        reason = " ".join([reason] * bool(reason) + [f"{EXPLAIN[k]}: {v if v[-1] in '.!?' else v + '.'}" for k, v in parts.items()])
    ev = {"type": "propose", "reason": reason}
    ev |= {"set": new} if new else {}
    ev |= {"predict": predict} if predict else {}
    ev |= {"back": o.back} if o.back is not None else {}
    ev |= {"two_dof": o.two_dof == "on"} if o.two_dof else {}
    ev |= {"done": True} if o.done else {}
    with s.lock():
        evs = s.events()
        step = engine.decide(engine.fold(evs))
        if step["kind"] == "PROPOSE":
            ev["rule"] = rule_text(step["lead"]["rule"])
        _, after = s.append(evs, ev)
    return ["Vorschlag innerhalb der Grenzen, eingetragen. In den Antrieben ist noch nichts geändert.", "Weiter mit: guide/tune.py "
            + ("plan" if after["step"]["kind"] in ("SET", "RECORD") else "next")], {"step": after["step"]}, 0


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
    c = add("new", cmd_new)
    c.add_argument("name")
    c.add_argument("--mode", choices=engine.MODES, default="2dof", help="feedforward: 2DOF aus, Vorsteuerung P2.002; bekommt eine eigene Sitzung")
    c.add_argument("--rules", action="store_true", help="die festen Regeln wählen die Werte, nicht Claude")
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
    add("lead", cmd_lead).add_argument("who", choices=["claude", "rules"])
    c = add("propose", cmd_propose)
    c.add_argument("values", nargs="*", metavar="x:P2.004=250")
    c.add_argument("--predict", nargs="+", metavar="lag_x=14")
    c.add_argument("--back", type=int, metavar="AUFNAHME")
    c.add_argument("--two-dof", choices=["on", "off"])
    c.add_argument("--done", action="store_true")
    c.add_argument("--reason", help="für --back und --done")
    for k, label in EXPLAIN.items():
        c.add_argument("--" + k, help=label)
    c = add("void", cmd_void)
    c.add_argument("n", type=int)
    c.add_argument("--reason", required=True)
    add("plan", cmd_plan)
    c = add("step", cmd_step)
    c.add_argument("plan")
    c.add_argument("--write", action="store_true", help="nach der Freigabe ausführen, sonst nur prüfen")
    c = add("analysis", cmd_analysis)
    c.add_argument("drive", choices=["x"], type=str.lower)
    for k, h in (("gm", "Gain Margin (dB)"), ("pm", "Phase Margin (Grad)"), ("fc", "Gain Crossover Frequency (Hz)"),
                 ("fp", "Phase Crossover Frequency (Hz)"), ("inertia", "JL/JM aus der Inertia Estimation")):
        c.add_argument("--" + k, type=lambda t: float(t.replace(",", ".")), help=h)
    c.add_argument("--image")
    c.add_argument("--shown", nargs="+", metavar="P2.004=226", help="Parameter, wie sie im Screenshot stehen")
    c.add_argument("--peak", nargs="+", metavar="2700:-15", help="Resonanzspitzen über 100 Hz")
    c.add_argument("--skip", metavar="GRUND")
    add("upload", cmd_upload)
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
