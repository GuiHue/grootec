"""Decisions of the guided XY tuning (rules: SPEC.md, numbers: limits.json).

    state = fold(events)        events of a session -> state (plain data)
    step  = decide(state)       state -> the one next step

Both are pure: no clock, no files, no randomness. decide() runs the whole procedure from the start and feeds it with the
session's log; where the log ends, the request that finds no answer is the next step. So there is no second place where a
"current stage" is stored that could disagree with the log.

Texts in a step are German (read at the machine). [x.y] = section of the DELTA ASDA-A3-EP manual.
"""
import copy
import json
import math

ENGINE = 1                       # raise when a rule changes: `replay` of an older session then shows differences
PROGRAM_VERSION = 2              # version of nc/guide_*.ngc the rules were written for
DRIVES = ("x", "y1", "y2")
GROUPS = {"x": ("x",), "y": ("y1", "y2")}
NAME = {"x": "X", "y": "Y1 und Y2", "y1": "Y1", "y2": "Y2"}
PROGRAMS = {"x": 1, "y": 2, "xy": 3, "validate": 4, "x_large": 5, "y_large": 6}
SINGLE = {"x": ("x",), "y": ("y1", "y2"), "x_large": ("x",), "y_large": ("y1", "y2")}      # one axis alone
GOAL_FEEDS = (1500, 6000, 8000)
KINDS = ("READ", "SET", "RECORD", "ANALYSIS", "GATE", "STOP", "WAIT", "DONE")

# name: (low, high, format, meaning). Ranges: manual chapter 7.
PARAMS = {
    "P1.008": (0, 1000, "int", "Befehlsfilter Tiefpass (10 ms)"),
    "P1.036": (0, 65500, "int", "S-Kurve (ms)"),
    "P1.037": (0, 200, "dec", "Lastträgheitsverhältnis"),
    "P1.062": (0, 100, "int", "Reibungskompensation (%)"),
    "P1.063": (1, 1000, "int", "Reibungskompensation Zeitkonstante (%)"),
    "P1.068": (0, 100, "int", "Befehlsfilter gleitend (ms)"),
    "P2.000": (0, 2047, "int", "Lageregler Verstärkung"),
    "P2.002": (0, 100, "int", "Lage-Vorsteuerung (%)"),
    "P2.004": (0, 8191, "int", "Drehzahlregler Verstärkung"),
    "P2.006": (0, 1023, "int", "Drehzahlregler Integral"),
    "P2.007": (0, 100, "int", "Drehzahl-Vorsteuerung (%)"),
    "P2.023": (50, 5000, "int", "Notch 1 Frequenz (Hz)"),
    "P2.024": (0, 40, "int", "Notch 1 Dämpfung (-dB)"),
    "P2.025": (0, 100, "dec", "Tiefpass Resonanz (1000/x Hz)"),
    "P2.026": (0, 1023, "int", "Störunterdrückung"),
    "P2.031": (1, 50, "int", "Bandbreitenstufe"),
    "P2.032": (0, 6, "int", "Verstärkungsmodus"),
    "P2.043": (50, 5000, "int", "Notch 2 Frequenz (Hz)"),
    "P2.044": (0, 40, "int", "Notch 2 Dämpfung (-dB)"),
    "P2.045": (50, 5000, "int", "Notch 3 Frequenz (Hz)"),
    "P2.046": (0, 40, "int", "Notch 3 Dämpfung (-dB)"),
    "P2.047": (0, 0x01F2, "hex4", "Automatische Resonanzunterdrückung"),
    "P2.049": (0, 100, "dec", "Drehzahlfilter (1000/x Hz)"),
    "P2.053": (0, 1023, "int", "Lageregler Integral"),
    "P2.089": (1, 2000, "int", "Befehlsantwort (2DOF)"),
    "P2.090": (500, 1999, "int", "Störunterdrückung (2DOF)"),
    "P2.091": (0, 3000, "int", "Lage-Vorsteuerung (2DOF, 0,1 %)"),
    "P2.092": (0, 3000, "int", "Drehzahl-Vorsteuerung (2DOF, 0,1 %)"),
    "P2.094": (0, 0xF3F6, "hex4", "Sonderbits 3 (Bit 12 = 2DOF)"),
    "P2.098": (50, 5000, "int", "Notch 4 Frequenz (Hz)"),
    "P2.099": (0, 40, "int", "Notch 4 Dämpfung (-dB)"),
    "P2.101": (50, 5000, "int", "Notch 5 Frequenz (Hz)"),
    "P2.102": (0, 40, "int", "Notch 5 Dämpfung (-dB)"),
    "P3.018": (0, 0x01112211, "hex8", "EtherCAT-Sonderfunktionen"),
}
NOTCHES = (("P2.023", "P2.024"), ("P2.043", "P2.044"), ("P2.045", "P2.046"), ("P2.098", "P2.099"), ("P2.101", "P2.102"))
# What the drive calculates itself while P2.032 is not 0 [table 7.2.15]. P2.089 only in mode 2.
AUTO = ("P2.000", "P2.004", "P2.006", "P2.025", "P2.049") + tuple(p for pair in NOTCHES for p in pair)
TWO_DOF = 0x1000
# What shapes the speed open loop: a System Analysis of ASDA-Soft is valid as long as these stay the same.
LOOP = ("P1.037", "P2.004", "P2.006", "P2.025", "P2.049") + tuple(p for pair in NOTCHES for p in pair)
MARGINS = {"gm": (-60, 100), "pm": (-180, 180), "fc": (0.1, 5000), "fp": (0.1, 5000)}      # dB, deg, Hz, Hz
MIN_WINS = ("P1.008", "P1.036", "P1.037", "P1.062", "P1.068", "P2.000", "P2.002", "P2.004", "P2.006", "P2.007", "P2.026",
            "P2.031", "P2.032", "P2.053", "P2.089")


class StateError(ValueError):
    """An event that can't be applied. The text is German and goes to the user."""


# ------------------------------------------------------------------ numbers and texts

def snap(params):
    return {d: dict(v) for d, v in params.items()}


def half_up(x):
    return math.floor(x + 0.5 + 1e-9)


def down(x, unit=1):
    """Largest multiple of unit (1 or 0.1) that isn't above x."""
    return math.floor(x + 1e-9) if unit == 1 else math.floor(x * 10 + 1e-9) / 10


def up1(x):
    return math.ceil(x * 10 - 1e-9) / 10


def de(x, digits=1):
    """Number for German prose: 15,3"""
    if x is None:
        return "?"
    if not math.isfinite(x):
        return "unendlich"
    s = f"{x:.{digits}f}"
    if float(s) == 0:
        s = s.lstrip("-")
    return s.replace(".", ",")


def show(name, v):
    """Parameter value the way the drive software shows it."""
    if v is None:
        return "?"
    f = PARAMS[name][2]
    return {"int": lambda: str(int(v)), "dec": lambda: f"{v:.1f}", "hex4": lambda: f"0x{int(v):04X}",
            "hex8": lambda: f"0x{int(v):08X}"}[f]()


def parse_value(name, text):
    """'37,7' / '56' / '0x1090' -> value; StateError if it can't be in the drive."""
    if name not in PARAMS:
        raise StateError(f"{name} gehört nicht zur Liste der abgefragten Parameter.")
    lo, hi, f, _ = PARAMS[name]
    t = str(text).strip().replace(",", ".")
    try:
        if f.startswith("hex"):
            if not t.lower().startswith("0x"):
                raise StateError(f"{name} bitte hexadezimal mit 0x eingeben, zum Beispiel {show(name, 0x1090)}.")
            v = int(t, 16)
        else:
            v = float(t)
    except StateError:
        raise
    except ValueError:
        raise StateError(f"{name}: '{text}' ist keine Zahl.") from None
    return check_value(name, v)


def check_value(name, v):
    if name not in PARAMS:
        raise StateError(f"{name} gehört nicht zur Liste der abgefragten Parameter.")
    lo, hi, f, _ = PARAMS[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise StateError(f"{name}: '{v}' ist keine Zahl.")
    if not lo <= v <= hi:
        raise StateError(f"{name} = {v:g} liegt außerhalb des Bereichs {show(name, lo)} bis {show(name, hi)}.")
    if f == "dec":
        if abs(v * 10 - round(v * 10)) > 1e-6:
            raise StateError(f"{name} hat nur eine Nachkommastelle, {v:g} kann nicht im Antrieb stehen.")
        return round(v * 10) / 10
    if v != int(v):
        raise StateError(f"{name} ist eine ganze Zahl, {v:g} kann nicht im Antrieb stehen.")
    return int(v)


def bw(kvp):
    """Speed loop bandwidth in Hz, real only while P1.037 is right [5.6]."""
    return kvp / (2 * math.pi)


# ------------------------------------------------------------------ events -> state

def check_metrics(program, m):
    """Raise StateError if a metrics dict lacks what the rules need for this program."""
    def bad(what):
        raise StateError(f"Die Auswertung ist unvollständig ({what}). Aufnahme wiederholen.")
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if not isinstance(m, dict) or m.get("program") != program:
        bad("Programm")
    need = SINGLE.get(program, DRIVES)
    keys = ["lag_ms", "vib_pct", "peak_torque_pct"]
    if program in SINGLE:
        keys += ["overshoot_um", "friction_pct"]
    for a in need:
        ax = (m.get("axes") or {}).get(a) or bad(f"Achse {a.upper()} fehlt")
        for k in keys:
            if not num(ax.get(k)):
                bad(f"{a.upper()} {k}")
        if program in SINGLE and ax.get("inertia_ok") and not num(ax.get("inertia_ratio")):
            bad(f"{a.upper()} inertia_ratio")
    if program in ("xy", "validate"):
        c = m.get("contour") or bad("Kontur fehlt")
        if not c.get("lines") or not c.get("circles"):
            bad("Linien oder Kreise fehlen")
        for ln in c["lines"]:
            if not num(ln.get("max_um")) or not num(ln.get("feed")):
                bad("Linie")
        for k in c["circles"]:
            if not all(num(k.get(n)) for n in ("max_um", "min_um", "feed", "quad_x_um", "quad_y_um")):
                bad("Kreis")


def check_goal(um, feed):
    if feed not in GOAL_FEEDS:
        raise StateError(f"Ein Ziel gibt es nur für den Vorschub {', '.join(map(str, GOAL_FEEDS))} mm/min.")
    if isinstance(um, bool) or not isinstance(um, (int, float)) or not 1 <= um <= 1000:
        raise StateError("Das Ziel muss zwischen 1 und 1000 µm liegen.")


def apply(state, ev, n):
    """state after event number n (1 = first). Doesn't change the state it gets."""
    t = ev.get("type")
    if state is None:
        if t != "init":
            raise StateError("Die Sitzung beginnt nicht mit 'init'.")
        return {"engine": ev["engine"], "limits": copy.deepcopy(ev["limits"]), "goals": copy.deepcopy(ev["limits"]["goals"]),
                "params": {d: {} for d in DRIVES}, "log": [], "n": n}
    s = {**state, "log": list(state["log"]), "n": n}
    log = s["log"]
    if t == "params":
        # "drives": all drives read at once over EtherCAT; otherwise typed in for one drive or for y = both sides
        raw = ev["drives"] if "drives" in ev else {ev["drive"]: ev["values"]}
        given = {}
        for d, vals in raw.items():
            if d not in GROUPS and d not in DRIVES:
                raise StateError(f"Antrieb '{d}' gibt es hier nicht (x, y, y1, y2).")
            vals = {k: check_value(k, v) for k, v in vals.items()}
            if not vals:
                raise StateError("Keine Werte angegeben.")
            given.update({q: dict(vals) for q in GROUPS.get(d, (d,))})
        s["params"] = {d: dict(v) for d, v in state["params"].items()}
        changed = any(s["params"][d].get(k) != v for d in given for k, v in given[d].items())
        for d in given:
            s["params"][d].update(given[d])
        log.append({"k": "params", "n": n, "given": given, "note": ev.get("note") or "", "changed": changed})
    elif t == "record":
        if ev["program"] not in PROGRAMS:
            raise StateError(f"Programm '{ev['program']}' ist unbekannt.")
        check_metrics(ev["program"], ev["metrics"])
        log.append({"k": "record", "n": n, "program": ev["program"], "version": ev["version"], "metrics": ev["metrics"],
                    "noise": bool(ev["noise"])})
    elif t == "abort":
        # stopped by the user (loud noise, shaking): there is no usable recording, but it counts as trouble
        if ev["program"] not in PROGRAMS or not str(ev.get("reason") or "").strip():
            raise StateError("Zum Abbruch bitte einen Grund angeben.")
        log.append({"k": "record", "n": n, "program": ev["program"], "version": PROGRAM_VERSION, "noise": False,
                    "metrics": {"program": ev["program"], "axes": {}, "contour": None, "gantry": None, "notes": []},
                    "abort": ev["reason"]})
    elif t == "analysis":
        if ev["drive"] != "x":
            raise StateError("Eine System Analysis gibt es in diesem Ablauf nur für X. An Y1/Y2 würde ein Motor allein gegen den anderen "
                             "arbeiten, und das Handbuch sagt nichts zum Portal.")
        v = ev.get("values")
        if v is None:
            if not str(ev.get("reason") or "").strip():
                raise StateError("Zum Überspringen bitte einen Grund angeben.")
        else:
            for k, (lo, hi) in MARGINS.items():
                x = v.get(k)
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
                    raise StateError(f"System Analysis: {k} fehlt oder liegt außerhalb von {lo} bis {hi}.")
            jl = v.get("inertia")
            if jl is not None and (isinstance(jl, bool) or not isinstance(jl, (int, float)) or not 0 <= jl <= 200):
                raise StateError("Die Trägheit aus ASDA-Soft muss zwischen 0 und 200 liegen.")
            for f, _db in v.get("peaks") or []:
                if not 1 <= f <= 5000:
                    raise StateError("System Analysis: Die Resonanzfrequenz muss zwischen 1 und 5000 Hz liegen.")
        log.append({"k": "analysis", "n": n, "drive": ev["drive"], "values": v, "reason": ev.get("reason") or ""})
    elif t == "run":
        pass                             # what was approved and how the run ended: for the report, never for a decision
    elif t == "observe":
        i = _last_record(log)
        log[i] = {**log[i], "noise": bool(ev["noise"])}
    elif t == "approve":
        log.append({"k": "approve", "n": n, "gate": ev["gate"], "choice": ev["choice"]})
    elif t == "goal":
        check_goal(ev["um"], ev["feed"])
        old = next((g for g in s["goals"] if g["feed"] == ev["feed"]), None)
        s["goals"] = sorted([g for g in s["goals"] if g["feed"] != ev["feed"]]
                            + [{"name": old["name"] if old else "eigenes Ziel", "um": ev["um"], "feed": ev["feed"]}],
                            key=lambda g: g["feed"])
        log.append({"k": "goal", "n": n, "goals": s["goals"]})
    elif t == "void":
        i = next((i for i, e in enumerate(log) if e["n"] == ev["index"]), None)
        if i is None or log[i]["k"] != "record":
            raise StateError(f"Ereignis {ev['index']} ist keine gültige Aufnahme. Ungültig machen kann man nur Aufnahmen; "
                             "Parameter korrigiert man durch erneutes Eintragen.")
        if not str(ev.get("reason") or "").strip():
            raise StateError("Bitte einen Grund angeben.")
        if any(e["k"] == "params" and e["changed"] for e in log[i:]):
            raise StateError(f"Nach Aufnahme {ev['index']} wurden schon Werte geändert, die auf ihr beruhen. "
                             "Sie bleibt gültig. Falls sie wirklich falsch war: neue Sitzung mit den jetzigen Werten beginnen.")
        del log[i]
    else:
        raise StateError(f"Unbekanntes Ereignis '{t}'.")
    return s


def _last_record(log):
    for i in range(len(log) - 1, -1, -1):
        if log[i]["k"] == "record":
            return i
        if log[i]["k"] == "params" and log[i]["changed"]:
            break
    raise StateError("Es gibt keine Aufnahme mit den jetzigen Werten, zu der die Beobachtung gehört.")


def fold(events):
    state = None
    for n, ev in enumerate(events, 1):
        state = apply(state, ev, n)
    if state is None:
        raise StateError("Die Sitzung ist leer.")
    return state


def admissible(state, ev):
    """Why this event must not be added now (German), or None."""
    try:
        apply(state, ev, state["n"] + 1)
    except StateError as e:
        return str(e)
    step, t = decide(state), ev["type"]
    if t in ("record", "abort"):
        if step["kind"] != "RECORD":
            return f"Jetzt ist keine Aufnahme an der Reihe, sondern: {step['title']}."
        if step["record"] != ev["program"]:
            return f"Erwartet wird eine Aufnahme mit Programm '{step['record']}', diese ist von '{ev['program']}'."
        if t == "record" and ev["version"] != PROGRAM_VERSION:
            return (f"Die Aufnahme stammt von Programmversion {ev['version']}, gültig ist {PROGRAM_VERSION}. "
                    "Bitte das aktuelle Programm laden und neu aufnehmen.")
    elif t == "approve":
        g = step.get("gate")
        if not g:
            return f"Es ist keine Entscheidung offen. Nächster Schritt: {step['title']}."
        if g["name"] != ev["gate"] or ev["choice"] not in g["choices"]:
            return f"Offen ist die Entscheidung '{g['name']}' mit der Auswahl: {', '.join(g['choices'])}."
    elif t == "analysis" and step["kind"] in ("READ", "SET", "WAIT"):
        return f"Erst den offenen Schritt abschließen: {step['title']}."
    elif t == "goal" and step["kind"] in ("SET", "WAIT"):
        return "Erst den offenen Schritt abschließen, dann das Ziel ändern."
    return None


# ------------------------------------------------------------------ judging a recording

def trouble(m, noise, lim, over=None):
    """Reasons why this recording is not acceptable, [] = clean. over = overshoot allowed per axis where the machine
    was already above the limit before anything was changed."""
    out = ["Pfeifen oder Brummen gehört"] if noise else []
    for a in DRIVES:
        ax = (m.get("axes") or {}).get(a)
        if not ax:
            continue
        v = ax.get("vib_pct")
        if v is not None and v > lim["vib_pct"]:
            hz = f" bei {de(ax['vib_hz'], 0)} Hz" if ax.get("vib_hz") else ""
            out.append(f"{NAME[a]}: Schwingung {de(v)} %{hz} (Grenze {de(lim['vib_pct'])} %)")
        v = ax.get("overshoot_um")
        top = max(lim["overshoot_um"], (over or {}).get(a, 0))
        if v is not None and v > top:
            out.append(f"{NAME[a]}: Überschwingen {de(v)} µm (Grenze {de(top, 0)} µm)")
        v = ax.get("peak_torque_pct")
        if v is not None and v > lim["peak_torque_pct"]:
            out.append(f"{NAME[a]}: Spitzenmoment {de(v, 0)} % (Grenze {de(lim['peak_torque_pct'], 0)} %)")
    return out


def goal_for(feed, goals):
    """The goal with the smallest feed that is not below this feed, None = information only."""
    g = [g for g in goals if g["feed"] >= feed * 0.99]
    return min(g, key=lambda g: g["feed"]) if g else None


def contour_items(m):
    """[{seg, place, what, feed, um}] with the largest deviation of each line and circle."""
    c = m.get("contour") or {}
    out = [{"seg": ln["seg"], "place": ln.get("place"), "feed": ln["feed"], "um": abs(ln["max_um"]),
            "what": f"Linie {de(ln.get('angle'), 0)}° F{de(ln['feed'], 0)}"} for ln in c.get("lines", [])]
    return out + [{"seg": k["seg"], "place": k.get("place"), "feed": k["feed"], "um": max(abs(k["max_um"]), abs(k["min_um"])),
                   "what": f"Kreis R{de(k.get('radius'), 0)} F{de(k['feed'], 0)} {k.get('dir', '')}".strip()}
                  for k in c.get("circles", [])]


def score(m, goals):
    """(largest error / goal, the item it comes from). 0 when nothing is judged."""
    best, item = 0.0, None
    for it in contour_items(m):
        g = goal_for(it["feed"], goals)
        if g and it["um"] / g["um"] > best:
            best, item = it["um"] / g["um"], {**it, "goal": g["um"]}
    return best, item


def lag(m, group):
    v = [m["axes"][d]["lag_ms"] for d in GROUPS[group]]
    return sum(v) / len(v)


def lag_tolerance(goals, lim):
    """Allowed |Tx - Ty| in ms: on a 45 deg line e = v / 2 * |Tx - Ty|."""
    return max(lim["lag_tol_min_ms"], min(2 * lim["lag_goal_share"] * g["um"] / (g["feed"] / 60) for g in goals))


def quad(m, group, goals):
    """Mean bump after the reversal of this axis over the judged circles, um."""
    v = [c[f"quad_{group}_um"] for c in m["contour"]["circles"] if goal_for(c["feed"], goals)]
    return sum(v) / len(v) if v else 0.0


# ------------------------------------------------------------------ the procedure

class Pending(Exception):
    def __init__(self, step):
        super().__init__(step["title"])
        self.step = step


class Restart(Exception):
    """The user changed values on their own (with a note): begin again with what is in the drives now."""


class GoalChanged(Exception):
    pass


def make_step(stage, kind, title, reason, set=None, record=None, checks=(), gate=None):
    return {"stage": stage, "kind": kind, "title": title, "reason": reason, "set": set or {}, "record": record,
            "checks": list(checks), "gate": gate}


class Run:
    def __init__(self, state):
        self.L = state["limits"]
        self.goals = self.L["goals"]             # later goals come from the log, at the place where they were set
        self.log, self.i = state["log"], 0
        self.cur = {d: {} for d in DRIVES}
        self.given = {d: set() for d in DRIVES}
        self.caps = {"x": {}, "y": {}}           # values that caused trouble; survive a restart
        self.timeline = []
        self.jl_noted = self.squared = False
        self.ana = None                          # newest System Analysis of X with the loop values it was made with
        self.reset()

    def reset(self):
        self.pool, self.recs = [], []
        self.goal_flag = self.in_contour = False
        self.accepted = None
        self.matched = None

    # ---- reading the log

    def pull(self, step):
        if self.i >= len(self.log):
            raise Pending(step)
        self.i += 1
        e = self.log[self.i - 1]
        if e["k"] == "approve" and e["gate"] == "squared":      # stays true when an older recording is voided later
            self.squared = True
        if e["k"] == "analysis":
            self.ana = {"loop": self.loop(), "v": e["values"], "gain": self.v("x", "P2.004") * (1 + self.v("x", "P1.037"))}
            self.timeline.append({"type": "analysis", "stage": step["stage"], "n": e["n"], "drive": e["drive"], "values": e["values"],
                                  "text": e["reason"]})
        return e

    def absorb(self, e):
        for d, vals in e["given"].items():
            self.cur[d].update(vals)
            self.given[d].update(vals)

    def goal(self, e):
        self.goals, self.goal_flag = e["goals"], True
        self.note("Ziel geändert: " + ", ".join(f"{de(g['um'], 0)} µm bis F{g['feed']}" for g in self.goals))

    def note(self, text, stage=""):
        self.timeline.append({"type": "note", "stage": stage, "text": text})

    @staticmethod
    def listing(rows):
        return "; ".join(f"{NAME[d]} {p}: im Antrieb {show(p, have)}, vorgesehen {show(p, want)}" for d, p, have, want in rows)

    def wait_values(self, stage, rows):
        return make_step(stage, "WAIT", "Eingetragene Werte weichen vom Vorschlag ab",
                         self.listing(rows) + ". Entweder den vorgesehenen Wert in den Antrieb eintragen und erneut mit "
                         "'guide/tune.py read' einlesen, oder die Abweichung mit 'guide/tune.py read --note \"Grund\"' bestätigen. Dann beginnt die Messung mit den "
                         "neuen Werten von vorn.", checks=["Maschine aus lassen, bis die Werte stimmen."])

    def read(self, stage, title, reason, names, drives=DRIVES):
        """Ask until every one of these parameters has been read back since the last change."""
        while True:
            missing = {d: [p for p in names if p not in self.given[d]] for d in drives}
            missing = {d: m for d, m in missing.items() if m}
            if not missing:
                return
            e = self.pull(make_step(stage, "READ", title, reason,
                                    checks=[f"{NAME[d]}: " + " ".join(m) for d, m in missing.items()]))
            if e["k"] == "params":
                self.absorb(e)
            elif e["k"] == "goal":
                self.goal(e)

    def set(self, stage, title, reason, changes, loose=(), then=None):
        """One change. changes = {drive: {param: new}}; loose = parameters the drive may recalculate by itself;
        then = the program recorded afterwards."""
        changes = {d: {p: check_value(p, v) for p, v in c.items() if self.cur[d][p] != v} for d, c in changes.items()}
        changes = {d: c for d, c in changes.items() if c}
        if not changes:
            return False
        old = snap(self.cur)
        self.pool = []
        self.given = {d: set() for d in DRIVES}
        full = {d: {p: [old[d][p], v] for p, v in c.items()} for d, c in changes.items()}
        while True:
            left = {d: {p: v for p, v in c.items() if self.cur[d][p] == v[0]} for d, c in full.items()}
            left = {d: c for d, c in left.items() if c}
            rows = [(d, p, self.cur[d][p], v[1]) for d, c in full.items() for p, v in c.items() if self.cur[d][p] not in v]
            rows += [(d, p, v, old[d][p]) for d in DRIVES for p, v in self.cur[d].items()
                     if v != old[d][p] and p not in full.get(d, {}) and p not in loose]
            if not left and not rows:
                break
            step = self.wait_values(stage, rows) if rows else make_step(stage, "SET", title, reason, set=left, record=then)
            e = self.pull(step)
            if e["k"] == "params":
                before = snap(self.cur)
                self.absorb(e)
                if e["note"] and self.cur != before and any(
                        self.cur[d][p] not in ((old[d][p],) + ((full[d][p][1],) if p in full.get(d, {}) else ()))
                        for d in DRIVES for p in self.cur[d] if p not in loose or p in full.get(d, {})):
                    self.timeline.append({"type": "restart", "stage": stage, "text": e["note"]})
                    raise Restart
            elif e["k"] == "goal":
                self.goal(e)
        self.timeline.append({"type": "set", "stage": stage, "title": title, "reason": reason, "set": full})
        return True

    def idle(self, step, safe=False):
        """Wait at a point where no value may change. Returns the next record or approval.
        safe = nothing is half done here, so a new goal may restart the contour part."""
        base = snap(self.cur)
        while True:
            rows = [(d, p, v, base[d][p]) for d in DRIVES for p, v in self.cur[d].items() if v != base[d][p]]
            if safe and self.in_contour and self.goal_flag and not rows:
                raise GoalChanged
            e = self.pull(self.wait_values(step["stage"], rows) if rows else step)
            if e["k"] == "params":
                self.absorb(e)
                if e["note"] and self.cur != base:
                    self.timeline.append({"type": "restart", "stage": step["stage"], "text": e["note"]})
                    raise Restart
            elif e["k"] == "goal":
                self.goal(e)
            elif not rows:
                return e

    # ---- requests

    def record(self, stage, program, title, reason, safe=False):
        step = make_step(stage, "RECORD", title, reason, record=program)
        while True:
            e = next((r for r in self.pool if r["program"] == program), None)
            if e:
                self.pool.remove(e)
            else:
                e = self.idle(step, safe)
                if e["k"] != "record":
                    continue
                if e["version"] != PROGRAM_VERSION:
                    raise Pending(make_step(stage, "WAIT", "Aufnahme von einer anderen Programmversion",
                                            f"Aufnahme {e['n']} stammt von Programmversion {e['version']}, gültig ist {PROGRAM_VERSION}. "
                                            f"Bitte mit 'guide/tune.py void {e['n']} --reason \"...\"' ungültig machen und neu aufnehmen."))
                if e["program"] != program:
                    self.pool.append(e)
                    continue
            bad = [f"Lauf abgebrochen: {e['abort']}"] if e.get("abort") else []
            r = {"n": e["n"], "program": program, "m": e["metrics"], "values": snap(self.cur),
                 "abort": bool(bad), "trouble": bad + trouble(e["metrics"], e["noise"], self.L, {} if stage == "CHECK" else self.overshoot(stage, program))}
            self.recs.append(r)
            self.timeline.append({"type": "record", "stage": stage, "n": e["n"], "program": program, "metrics": e["metrics"],
                                  "noise": e["noise"], "trouble": r["trouble"], "goals": self.goals,
                                  "values": r["values"]})
            return r

    def overshoot(self, stage, program):
        """An untuned machine may overshoot: that is what the tuning is for. In the baseline it is only noted, then no
        change may make it worse, and from stage CHECK on the limit counts."""
        if stage == "BASELINE":
            return {d: math.inf for d in DRIVES}
        seen = [r["m"]["axes"] for r in self.recs if r["program"] == program and not r["trouble"]]
        return {d: min(a[d]["overshoot_um"] for a in seen) + self.L["repeat_contour_um"] for d in DRIVES
                if seen and (seen[0].get(d) or {}).get("overshoot_um") is not None}

    def clean(self, program, strict=False):
        """Recordings of this program without trouble, made with the present values."""
        return [r for r in self.recs if r["program"] == program and not r["trouble"] and r["values"] == self.cur
                and not (strict and trouble(r["m"], False, self.L))]

    def last(self, program):
        """Newest recording of this program with any values: for what belongs to the machine, not to the gains."""
        return [r for r in self.recs if r["program"] == program and r["m"]["axes"]][-1]

    def ensure(self, stage, program, count, title, reason):
        """`count` clean recordings with the present values. Trouble here has no change before it: STOP."""
        while len(self.clean(program)) < count:
            k = len(self.clean(program)) + 1
            r = self.record(stage, program, title + (f" ({k} von {count})" if count > 1 else ""), reason, safe=True)
            if r["trouble"]:
                self.stop_trouble(stage, r)
        return self.clean(program)[-count:]

    def stop(self, stage, title, reason, checks=()):
        while True:
            self.idle(make_step(stage, "STOP", title, reason, checks=checks))

    def stop_trouble(self, stage, r, taken_back=False):
        self.stop(stage, "Halt: Auffälligkeit bleibt trotz Zurücknehmen" if taken_back else "Halt: Auffälligkeit ohne vorherige Änderung",
                  "; ".join(r["trouble"]) + f" (Aufnahme {r['n']}). " + (
                      "Die letzte Änderung ist schon zurückgenommen, sie war also nicht die Ursache. " if taken_back else
                      "Es wurde vorher nichts geändert, das man zurücknehmen könnte. ") + "Die Ursache liegt in der Mechanik oder in einem fehlenden Notch-Filter und wird nicht mit den Reglerwerten gelöst.",
                  ["Kupplungen, Riemen, Spindellager, Führungen und Schrauben prüfen.",
                   f"Danach: 'guide/tune.py void {r['n']} --reason \"...\"' und dieselbe Aufnahme wiederholen.",
                   "Wer selbst einen Notch-Filter setzt: danach 'guide/tune.py read --note \"...\"', die Messung beginnt dann von vorn."])

    # ---- System Analysis of ASDA-Soft, X only

    def loop(self):
        return {p: self.cur["x"].get(p) for p in LOOP}

    def analysis(self, stage, reason):
        """The margins of the present speed loop, None if the user skipped it. Asks only if the loop has changed since the last one."""
        while not self.ana or self.ana["loop"] != self.loop():
            self.idle(make_step(stage, "ANALYSIS", "System Analysis von X, bitte als Screenshot", reason))
        return self.ana["v"]

    def gm_cap(self, group):
        """Highest P2.004 * (1 + P1.037) that keeps the gain margin: the open loop moves up in proportion to it."""
        if group != "x" or not self.ana or not self.ana["v"]:
            return math.inf
        return self.ana["gain"] * 10 ** ((self.ana["v"]["gm"] - self.L["gain_margin_db"]) / 20)

    def margins(self):
        """Enough distance to instability after the speed loop of X was changed? Otherwise a smaller gain, at most three times."""
        s, L = "SPEED", self.L
        for k in range(4):
            v = self.analysis(s, "Der Drehzahlregler von X hat sich geändert. Die Analyse zeigt, wie weit er von der Instabilität entfernt ist; "
                                 "das kann keine Aufnahme aus LinuxCNC zeigen.")
            if not v or (v["gm"] >= L["gain_margin_db"] - 0.5 and v["pm"] >= L["phase_margin_deg"]):
                return
            why = (f"Amplitudenreserve {de(v['gm'])} dB (mindestens {de(L['gain_margin_db'], 0)}), Phasenreserve {de(v['pm'], 0)}° "
                   f"(mindestens {de(L['phase_margin_deg'], 0)}).")
            if k == 3:
                break
            kvp = self.v("x", "P2.004")
            new = max(1, down(kvp * min(0.8, 10 ** ((v["gm"] - L["gain_margin_db"]) / 20))))
            self.cap("x", "gain", kvp * (1 + self.v("x", "P1.037")))
            if self.try_change(s, f"X: P2.004 = {new} für mehr Reserve", why, self.both("x", self.legal("x", {
                    "P2.004": new, "P2.006": max(1, min(self.v("x", "P2.006"), half_up(bw(new))))})), "x") is None:
                break
        self.stop(s, "Halt: X hat zu wenig Reserve", why + " Kleinere Verstärkung hat nicht geholfen.",
                  ["Resonanzspitze in der System Analysis ansehen: dort fehlt vermutlich ein Notch-Filter.",
                   "Wer ihn setzt: danach 'guide/tune.py read --note \"...\"', die Messung beginnt dann von vorn."])

    def gate(self, stage, name, choices, title, reason, checks=()):
        while True:
            e = self.idle(make_step(stage, "GATE", title, reason, checks=checks, gate={"name": name, "choices": choices}), safe=True)
            if e["k"] == "approve" and e["gate"] == name and e["choice"] in choices:
                self.note(f"Entscheidung '{name}': {e['choice']}", stage)
                return e["choice"]

    def try_change(self, stage, title, reason, changes, program, on_trouble=None, restore=None):
        """Change, record, and take it back if the recording shows trouble. Returns the recording or None (taken back)."""
        old = snap(self.cur)
        if not self.set(stage, title, reason, changes, then=program):
            return self.ensure(stage, program, 1, "Aufnahme", "Mit den jetzigen Werten fehlt eine Aufnahme.")[-1]
        r = self.record(stage, program, "Wirkung der Änderung aufnehmen", f"Zuletzt geändert: {title}.")
        if not r["trouble"]:
            return r
        if on_trouble:
            on_trouble()
        why = "; ".join(r["trouble"]) + f" (Aufnahme {r['n']})."
        if restore:                                          # further back than the old values
            t, why2, back = restore()
        else:
            t, why2 = "Änderung zurücknehmen", ("Die letzten Werte ohne Auffälligkeit gelten wieder; der verworfene Wert wird nicht "
                                                "mehr vorgeschlagen.")
            back = {d: {p: old[d][p] for p in PARAMS if self.cur[d][p] != old[d][p]} for d in DRIVES}
        self.set(stage, t, why + " " + why2, back, then=program)
        r = self.record(stage, program, "Kontrolle nach dem Zurücknehmen", "Prüft, ob die Auffälligkeit damit weg ist.")
        if r["trouble"]:
            self.stop_trouble(stage, r, taken_back=True)
        return None

    # ---- helpers on values

    def v(self, group, p):
        return self.cur[GROUPS[group][0]][p]

    def both(self, group, vals):
        return {d: dict(vals) for d in GROUPS[group]}

    def everywhere(self, vals):
        return {d: dict(vals) for d in DRIVES}

    def auto(self):
        """Parameters the drives calculate themselves in the present mode."""
        modes = {self.cur[d]["P2.032"] for d in DRIVES}
        return () if modes == {0} else AUTO + (("P2.089",) if modes - {0, 3} else ())

    def two_dof(self):
        return bool(self.cur["x"]["P2.094"] & TWO_DOF)

    def legal(self, group, vals):
        """Lower P2.000 and P2.089 along with P2.004 so that [5.6] and [5.7.5.3] stay fulfilled."""
        kvp = vals.get("P2.004", self.v(group, "P2.004"))
        kpp = min(vals.get("P2.000", self.v(group, "P2.000")), max(1, down(kvp / self.L["kvp_kpp_ratio"])))
        crg = min(vals.get("P2.089", self.v(group, "P2.089")), max(1, down(kpp * self.L["p2089_kpp_max"])))
        return {**vals, "P2.000": kpp, "P2.089": crg}

    def notch_cap(self, group):
        """Highest P2.004 the active notch filters allow: frequency >= 2 x speed bandwidth [5.7.1.1]."""
        f = [self.v(group, hz) for hz, db in NOTCHES if self.v(group, db) > 0]
        return down(math.pi * min(f)) if f else PARAMS["P2.004"][1]

    def gain_cap(self, group):
        """Highest allowed P2.004 * (1 + P1.037), the gain the machine really sees, after trouble."""
        g = self.caps[group].get("gain")
        return math.inf if g is None else self.L["speed_backoff"] * g

    def cap(self, group, key, value):
        c = self.caps[group]
        c[key] = min(value, c.get(key, math.inf))

    def filters(self, kvp, start):
        """P2.025 and P2.049 <= 1000 / (8 bw), never raised. Both are shown in ms, but the cutoff is 1000 / value Hz [5.7.2], so this
        keeps it at 8 times the bandwidth, which is also what the drive picks itself in mode 3. The limit in [5.6] is 6 times."""
        return {"P2.025": min(start["P2.025"], max(0.1, down(1000 / (8 * bw(kvp)), 0.1))),       # 0 would switch it off
                "P2.049": min(start["P2.049"], max(0.1, down(1000 / (8 * bw(kvp)), 0.1)))}

    # ---- stages

    def run(self):
        self.read("SETUP", "Parameter aller drei Antriebe auslesen",
                  "Ohne die jetzigen Werte lässt sich nichts vergleichen und nichts zurücknehmen. Bitte so eintragen, wie sie im "
                  "Antrieb stehen.", list(PARAMS))
        while True:
            try:
                self.setup()
                for g in GROUPS:                 # X alone, then Y1 + Y2, then both together
                    if g == "y":
                        self.square_gantry()
                    self.baseline(g)
                    if g == "x":
                        self.analysis("BASELINE", "Ausgangszustand des Drehzahlreglers: Reserven und Resonanzen. Daraus folgt, wie weit P2.004 "
                                                  "steigen darf, ohne nach jedem Schritt neu zu messen.")
                    self.manual(g)
                    self.inertia(g)
                    self.speed(g)
                    if g == "x":
                        self.margins()
                self.baseline("xy")
                self.position()
                self.goal_flag, self.in_contour = False, True
                while True:
                    try:
                        self.contour()
                    except GoalChanged:
                        self.goal_flag, self.accepted, self.matched = False, None, None
            except Restart:
                self.reset()

    def setup(self):
        s = "SETUP"
        odd = [d for d in DRIVES if self.cur[d]["P2.032"] not in (0, 2, 3)]
        if odd:
            self.set(s, "Verstärkungsmodus auf 0 (manuell)", "In diesem Modus ändert der Antrieb Trägheit oder Verstärkungen selbst, "
                     "während gemessen wird. Dann wären zwei Aufnahmen nicht vergleichbar.",
                     self.everywhere({"P2.032": 0}), loose=AUTO + ("P1.037", "P2.089"))
            self.read(s, "Verstärkungen erneut auslesen", "Beim Moduswechsel kann der Antrieb Werte geändert haben.",
                      AUTO + ("P1.037", "P2.089"))
        if not self.auto():
            self.no_auto_notch(s)
        for _ in range(4):
            diff = [p for p in PARAMS if self.cur["y1"][p] != self.cur["y2"][p]]
            if not diff:
                break
            a, b = self.cur["y1"], self.cur["y2"]
            mode = 0 if a["P2.032"] != b["P2.032"] else a["P2.032"]
            auto = () if mode == 0 else AUTO + (("P2.089",) if mode == 2 else ())
            if mode:                              # goes to manual with P2.032 later, see manual()
                diff = [p for p in diff if p != "P2.047"]
                if not diff:
                    break
            typed = [p for p in diff if p not in auto]
            if not typed:                         # only calculated values differ: they can't be typed in this mode
                typed, mode, auto = diff + ["P2.032"], 0, ()
            new = {}
            for p in typed:
                pair = next((q for q in NOTCHES if p in q), None)
                if pair:                          # a notch belongs together: take the side where it is deeper
                    src = a if a[pair[1]] >= b[pair[1]] else b
                    new.update({q: src[q] for q in pair})
                else:
                    new[p] = min(a[p], b[p]) if p in MIN_WINS else a[p]
            if "P2.032" in new:
                new["P2.032"] = mode
            loose = tuple(p for p in AUTO + ("P2.089",) if p not in new)
            self.set(s, "Y1 und Y2 gleich einstellen", "Beide Seiten des Portals sind mechanisch verbunden. Unterschiedliche Werte "
                     "lassen sie gegeneinander arbeiten. Bei Verstärkungen gilt der kleinere Wert.",
                     {"y1": new, "y2": new}, loose=loose if auto or "P2.032" in new else ())
            if auto or "P2.032" in new:
                self.read(s, "Y1 und Y2 erneut auslesen", "Der Antrieb kann daraufhin andere Werte neu berechnet haben.", AUTO,
                          ("y1", "y2"))
        else:
            self.stop(s, "Halt: Y1 und Y2 lassen sich nicht angleichen", "Nach vier Versuchen stehen noch verschiedene Werte in den "
                      "Antrieben.", ["Prüfen, ob beide Antriebe denselben Typ und dieselbe Firmware haben."])
        if not self.auto():                       # the mode may have changed just now
            self.no_auto_notch(s)
        auto = self.auto()
        self.set(s, "P3.018 Stelle B auf 0", "Nur dann zeigt 0x60F4 den ganzen Schleppfehler gegen den Sollwert (Handbuch 7-86). Die "
                 "Stelle B ist die dritte der acht Hex-Stellen von links.",
                 {d: {"P3.018": self.cur[d]["P3.018"] & ~(15 << 20)} for d in DRIVES}, loose=auto)
        if self.set(s, "P2.094 Bit 12 = 1 (2DOF ein)", "Die Bahnsteuerung braucht auf allen Achsen dieselbe Einstellung [5.8.3]; "
                    "das Verfahren beginnt mit 2DOF.", {d: {"P2.094": self.cur[d]["P2.094"] | TWO_DOF}
                     | ({"P2.089": max(1, min(self.cur[d]["P2.089"], self.cur[d]["P2.000"]))}      # had no effect until now
                        if self.cur[d]["P2.032"] in (0, 3) and not self.cur[d]["P2.094"] & TWO_DOF else {}) for d in DRIVES},
                    loose=auto) and auto:
            self.read(s, "Verstärkungen erneut auslesen", "Mit 2DOF kann der Antrieb andere Werte berechnet haben.", AUTO)
        for p in ("P1.008", "P1.036", "P1.068", "P2.002", "P2.091", "P2.092"):
            v = [self.cur[d][p] for d in DRIVES]
            if p in ("P1.008", "P1.036", "P1.068") and min(v) > 0:
                self.note(f"{p} ist auf keiner Achse 0. Dieser Befehlsfilter kostet Genauigkeit; das Verfahren lässt ihn stehen.", s)
            self.set(s, f"{p} auf allen Achsen gleich", "Für Bahnen müssen Filter und Vorsteuerung auf allen Achsen gleich sein, sonst "
                     "verzerrt die Kontur [5.8.3].",
                     self.everywhere({p: v[0] if len(set(v)) == 1 else 1000 if p in ("P2.091", "P2.092") else min(v)}), loose=auto)
        self.set(s, "P2.053 auf 0", "Ein Integralanteil im Lageregler führt zu Überschwingen und verdeckt den Schleppfehler.",
                 self.everywhere({"P2.053": 0}), loose=auto)

    def no_auto_notch(self, s):
        """P2.047 digit X = 0: otherwise each drive looks for resonances and changes its own notch filters [p. 7-58]."""
        notch = tuple(p for pair in NOTCHES for p in pair)
        if self.set(s, "P2.047 letzte Stelle auf 0", "Sonst sucht jeder Antrieb selbst nach Resonanzen und verstellt seine Notch-Filter, "
                    "während gemessen wird. Schon gefundene Filter bleiben erhalten (Handbuch 7-58).",
                    {d: {"P2.047": self.cur[d]["P2.047"] & ~15} for d in DRIVES}, loose=notch):
            self.read(s, "Notch-Filter erneut auslesen", "Beim Abschalten speichert der Antrieb die gefundenen Filter.", notch)

    def same(self, stage, a, b):
        """STOP if two runs with the same values disagree."""
        out, L = [], self.L
        for d in DRIVES:
            if a["m"]["axes"].get(d) and b["m"]["axes"].get(d):
                x, y = a["m"]["axes"][d]["lag_ms"], b["m"]["axes"][d]["lag_ms"]
                if abs(x - y) > L["repeat_lag_ms"]:
                    out.append(f"Nachlauf {NAME[d]} {de(x, 2)} und {de(y, 2)} ms (erlaubt {de(L['repeat_lag_ms'], 2)} ms Unterschied)")
        one = {i["seg"]: i for i in contour_items(a["m"])}
        for i in contour_items(b["m"]):
            j = one.get(i["seg"])
            # an untuned machine is off by several 100 um: there a fixed limit in um would only measure friction noise
            ok = max(L["repeat_contour_um"], L["min_gain_percent"] / 100 * max(i["um"], j["um"])) if j else math.inf
            if j and abs(i["um"] - j["um"]) > ok:
                out.append(f"{i['what']} (Satz {i['seg']}) {de(j['um'])} und {de(i['um'])} µm (erlaubt {de(ok)} µm Unterschied)")
        if out:
            self.stop(stage, "Halt: zwei gleiche Aufnahmen stimmen nicht überein",
                      f"Aufnahme {a['n']} und {b['n']}: " + "; ".join(out[:4]) + (f"; und {len(out) - 4} weitere" if len(out) > 4 else "")
                      + ". So lässt sich nicht erkennen, ob eine Änderung etwas bewirkt.",
                      ["Lose Teile, Spiel, Schmierung, Kabelschlepp und Temperatur prüfen.",
                       f"Danach die falsche der beiden ungültig machen ('guide/tune.py void {a['n']} --reason \"...\"' oder dasselbe mit {b['n']}) und neu aufnehmen."])

    def square_gantry(self):
        """Before the first Y run. Asked once: a restart of the tuning doesn't bend the gantry."""
        if not self.squared:
            self.gate("SQUARE", "squared", ["done"], "Portal rechtwinklig stellen, bevor Y fährt",
                      "Steht das Portal schief, drücken Y1 und Y2 gegeneinander. Dann misst jede Y-Aufnahme diese Kraft mit. Die Referenzpunkte müssen stimmen, "
                      "bevor Y getunt wird.",
                      ["Referenzpunkte von Y1 und Y2 (HOME_OFFSET) setzen, von Hand, und einmal gegen den Referenzwinkel prüfen.",
                       "HOME_OFFSET in grootec.ini ändern (JOINT_1 und JOINT_2), dann python3 tuning/gen.py: Das überträgt die Werte nach tune-xy.ini. Dieselben Werte in grootec-axes.ini eintragen.",
                       "done: Das Portal ist rechtwinklig und geprüft."])
            self.squared = True

    def baseline(self, p):
        a, b = self.ensure("BASELINE", p, 2, f"Ausgangszustand, Programm {p}",
                           "Das Programm läuft zweimal ohne Änderung. Das zeigt den jetzigen Stand und wie genau sich die Messung "
                           "wiederholt.")
        self.same("BASELINE", a, b)

    def manual(self, g):
        s, on = "MANUAL", GROUPS[g]
        modes = {d: self.cur[d]["P2.032"] for d in on}
        if not any(modes.values()):
            return
        base = [r["m"] for r in self.recs if r["program"] == g][-2:]
        names = AUTO + ("P2.089",)
        old = {d: {p: self.cur[d][p] for p in names} for d in on}
        self.set(s, f"{NAME[g]}: Verstärkungsmodus auf 0 (manuell)", "Im jetzigen Modus berechnet der Antrieb die Verstärkungen selbst. Für gezielte "
                 "Einzeländerungen müssen sie fest eingetragen sein. 2DOF bleibt ein [5.7.5.3]. P2.047 auf 0, damit der "
                 "Antrieb seine Notch-Filter nicht selbst verstellt.",
                 {d: {"P2.032": 0, "P2.047": self.cur[d]["P2.047"] & ~15} for d in on}, loose=names)
        self.read(s, "Verstärkungen erneut auslesen", "Prüft, ob der Antrieb beim Moduswechsel Werte geändert hat.", names,
                  [d for d in on if modes[d]])
        self.set(s, "Verstärkungen auf die alten Werte zurückstellen", "Der Moduswechsel hat Werte verändert. Mit den alten Werten bleibt "
                 "das Verhalten gleich.", old)
        for p in ("P2.047",) + tuple(p for pair in NOTCHES for p in pair):
            if g == "y" and self.cur["y1"][p] != self.cur["y2"][p]:
                self.set(s, f"{p} an Y1 und Y2 gleich", "Beide Seiten des Portals müssen gleich eingestellt sein.",
                         {"y2": {p: self.cur["y1"][p]}})
        r = self.record(s, g, "Kontrolle nach dem Moduswechsel", "Die Maschine muss sich genauso verhalten wie vorher.")
        if r["trouble"]:
            self.set(s, "Verstärkungsmodus zurückstellen", "; ".join(r["trouble"]) + f" (Aufnahme {r['n']}).",
                     {d: {"P2.032": m} for d, m in modes.items()}, loose=names)
            self.stop(s, "Halt: manueller Modus läuft nicht sauber", "Mit denselben Verstärkungen tritt im manuellen Modus auf: "
                      + "; ".join(r["trouble"]) + ". Der alte Modus ist wieder eingestellt.",
                      ["Alle Werte im Antrieb mit der gesicherten Parameterdatei vergleichen."])
        for d in on:
            was, now = sum(m["axes"][d]["lag_ms"] for m in base) / len(base), r["m"]["axes"][d]["lag_ms"]
            if abs(now - was) > self.L["mode_change_lag_dev"] * abs(was):
                self.stop(s, "Halt: Verhalten nach dem Moduswechsel verändert",
                          f"Nachlauf {NAME[d]} vorher {de(was, 2)} ms, jetzt {de(now, 2)} ms (erlaubt {de(100 * self.L['mode_change_lag_dev'], 0)} % "
                          "Unterschied). Dann rechnet der Antrieb mit anderen Werten als angezeigt.",
                          ["Alle Verstärkungen in den Antrieben noch einmal ablesen und vergleichen.",
                           "Steht etwas anderes im Antrieb als eingetragen: richtig melden mit 'guide/tune.py read --note \"Ablesefehler\"'."])

    def inertia(self, g):
        s, L, failed = "INERTIA", self.L, 0
        for _ in range(16):
            ax = [self.last(g)["m"]["axes"][d] for d in GROUPS[g]]
            if not all(a.get("inertia_ok") for a in ax):
                self.note(f"{NAME[g]}: Trägheit nicht sicher messbar, P1.037 bleibt bei {show('P1.037', self.v(g, 'P1.037'))}.", s)
                return
            m, cur, kvp = sum(a["inertia_ratio"] for a in ax) / len(ax), self.v(g, "P1.037"), self.v(g, "P2.004")
            jl = (self.ana or {}).get("v") and self.ana["v"].get("inertia") if g == "x" else None
            if jl is not None and not self.jl_noted:
                self.jl_noted, off = True, abs(jl - m) / (1 + m)
                self.note(f"X: Trägheit aus ASDA-Soft {de(jl)}, aus der Aufnahme {de(m)}. " + (
                    "Beide passen zusammen." if off <= L["inertia_check_dev"] else
                    f"Das sind {de(100 * off, 0)} % Unterschied. Es gilt die Aufnahme; Riemenspannung und Klemmung der Riemenscheiben prüfen."), s)
            goal = min(max(half_up(m * 10) / 10, 0), PARAMS["P1.037"][1])
            if abs(m - cur) <= L["inertia_dev"] * (1 + cur) or goal == cur:
                return
            if failed == 2:
                self.note(f"{NAME[g]}: P1.037 = {show('P1.037', cur)} bleibt, obwohl {de(m)} gemessen wurde: Jede Änderung führte zu "
                          "Auffälligkeiten.", s)
                return
            f = L["inertia_step"]
            new = min(goal, down((1 + cur) * f - 1, 0.1)) if goal > cur else max(goal, up1((1 + cur) / f - 1), 0)
            if new == cur:
                return
            # The drive multiplies P2.004 with 1 + P1.037. Raising P1.037 may close the gap to the wanted bandwidth, but
            # not jump beyond it, nor beyond what an earlier trouble allows.
            limit = max(kvp * (1 + cur), min(half_up(2 * math.pi * L["speed_bw_target_hz"]) * (1 + max(m, 0)), self.gain_cap(g)))
            vals, more = {"P1.037": new}, ""
            if new > cur and kvp * (1 + new) > limit:
                vals["P2.004"] = max(1, down(limit / (1 + new)))
                more = " P2.004 sinkt im selben Schritt, damit die wirksame Verstärkung nicht über das Ziel springt."
            r = self.try_change(
                s, f"{NAME[g]}: Trägheitsverhältnis P1.037 = {show('P1.037', new)}",
                f"Gemessen {de(m)}, eingestellt {show('P1.037', cur)}. Damit rechnet der Antrieb mit falscher Verstärkung"
                + (f"; je Runde höchstens Faktor {de(f)}." if new != goal else ".") + more,
                self.both(g, self.legal(g, vals)), g,
                on_trouble=(lambda: self.cap(g, "gain", vals.get("P2.004", kvp) * (1 + new))) if new > cur else None)
            if r is None:
                failed += 1
        self.stop(s, f"Halt: Trägheit von {NAME[g]} wird nicht stabil gemessen", "Nach 16 Runden weicht die gemessene Trägheit immer noch "
                  "vom eingestellten Wert ab.", ["Mechanik auf Klemmen und Schlupf prüfen."])

    def speed(self, g):
        s, L = "SPEED", self.L
        start = {p: self.v(g, p) for p in ("P2.000", "P2.004", "P2.006", "P2.025", "P2.049", "P2.089")}
        j = 1 + self.v(g, "P1.037")

        def package(kvp):
            return self.both(g, self.legal(g, {"P2.004": kvp, "P2.006": max(1, min(1023, half_up(bw(kvp)))), **self.filters(kvp, start)}))
        ceiling = max(1, min(half_up(2 * math.pi * L["speed_bw_target_hz"]), self.notch_cap(g)))
        if self.gain_cap(g) < math.inf:
            ceiling = max(1, min(ceiling, down(self.gain_cap(g) / j)))
        ceiling = max(1, min(ceiling, down(min(self.gm_cap(g) / j, PARAMS["P2.004"][1]))))
        kvp = self.v(g, "P2.004")
        while kvp < ceiling:
            new = min(ceiling, max(kvp + 1, down(kvp * L["speed_step"])))
            clean = kvp

            def restore(new=new, clean=clean):
                b = min(max(start["P2.004"], down(L["speed_backoff"] * new)), clean)
                return (f"{NAME[g]}: P2.004 mit Abstand unter der Grenze", f"Grenze gefunden bei P2.004 = {new}. Mit Reserve gilt "
                        f"{de(L['speed_backoff'], 1)} × {new}, mindestens der Startwert {start['P2.004']}.",
                        self.both(g, start) if b == start["P2.004"] else package(b))
            r = self.try_change(
                s, f"{NAME[g]}: Drehzahlregler P2.004 = {new}",
                f"Bandbreite jetzt {de(bw(kvp))} Hz, neu {de(bw(new))} Hz, Ziel {de(bw(ceiling))} Hz. P2.006 = Bandbreite [5.5.9.3]; "
                "die Filter P2.025 und P2.049 dürfen dafür nicht zu langsam sein [5.7.2, 5.7.3].",
                package(new), g, on_trouble=lambda new=new: self.cap(g, "gain", new * j), restore=restore)
            if r is None:
                return
            kvp = new
        # nothing to raise, but integral, filters or notch may still break a rule of the manual
        lower = max(1, min(kvp, self.notch_cap(g), down(min(self.gm_cap(g) / j, PARAMS["P2.004"][1]))))
        want = self.filters(lower, start)
        if lower < kvp or self.v(g, "P2.006") > 1.5 * bw(kvp) or any(self.v(g, p) > w for p, w in want.items()):
            vals = {"P2.004": lower, **want}
            if self.v(g, "P2.006") > 1.5 * bw(lower):
                vals["P2.006"] = max(1, half_up(bw(lower)))
            self.try_change(s, f"{NAME[g]}: Regler an die Handbuchregeln anpassen",
                            f"Bei {de(bw(lower))} Hz Bandbreite: P2.006 höchstens 1,5 × Bandbreite [5.6], P2.025 und P2.049 höchstens "
                            f"{de(1000 / 8 / bw(lower))} [5.7.2, 5.7.3], aktive Notch-Filter "
                            "mindestens bei der doppelten Bandbreite [5.7.1].", self.both(g, self.legal(g, vals)), g)

    def position(self):
        s, L = "POSITION", self.L
        target = min(PARAMS["P2.000"][1], max(1, down(min(self.v(g, "P2.004") for g in GROUPS) / L["kvp_kpp_ratio"])))
        lim = min(self.caps[g].get("P2.000", math.inf) for g in GROUPS)
        if lim < math.inf:
            target = min(target, max(1, down(lim / L["position_step"])))
        # P2.089 has its own limit after trouble; the same for all axes, MATCH does the rest
        crg_top = max(1, min(target, *(self.caps[g].get("P2.089", math.inf) - 1 for g in GROUPS)))
        want = {"P2.000": target, "P2.089": crg_top}
        step = L["position_step"]
        for _ in range(60):
            new = {}
            for g in GROUPS:
                kpp, crg = self.v(g, "P2.000"), self.v(g, "P2.089")
                k = min(target, max(kpp + 1, down(kpp * step)))
                new[g] = {"P2.000": k, "P2.089": min(k, crg_top, max(crg + 1, down(crg * step)))}
            if all(self.v(g, p) == w for g in GROUPS for p, w in want.items()):
                return
            old = {g: {p: self.v(g, p) for p in new[g]} for g in GROUPS}

            def mark(new=new, old=old):
                for g in GROUPS:
                    raised = [p for p in ("P2.000", "P2.089") if new[g][p] > old[g][p]]
                    if raised:                             # P2.089 is only blamed where the position loop stayed
                        self.cap(g, raised[0], new[g][raised[0]])
            r = self.try_change(
                s, "Lageregler: " + ", ".join(f"{NAME[g]} P2.000 = {c['P2.000']}, P2.089 = {c['P2.089']}" for g, c in new.items()),
                f"Der Lageregler darf höchstens ein Viertel des Drehzahlreglers haben [5.6]: Ziel {target}, am Ende auf allen Achsen gleich "
                f"[5.8.3]; je Runde höchstens Faktor {de(step)} nach oben.",
                {d: new[g] for g in GROUPS for d in GROUPS[g]}, "xy", on_trouble=mark)
            if r is None:
                self.note("Lageregler: Der nächste Schritt führte zu Auffälligkeiten, es bleibt beim letzten sauberen Wert.", s)
                return

    # ---- contour part, may run again after a new goal

    def xy(self, stage="MATCH"):
        return self.ensure(stage, "xy", 1, "Bahnen aufnehmen, Programm xy", "Mit den jetzigen Werten fehlt noch eine Aufnahme der Bahnen.")[-1]

    def crg_cap(self, g):
        c = down(self.L["p2089_kpp_max"] * self.v(g, "P2.000"))
        return min(c, self.caps[g].get("P2.089", math.inf) - 1, self.L["p2089_max"])

    def match(self):
        s, L = "MATCH", self.L
        tol = lag_tolerance(self.goals, L)
        full = 0                                 # rounds with the whole correction; smaller ones only follow the step limit
        for _ in range(12):
            r = self.xy()
            if self.matched == self.cur:
                return r
            t = {g: lag(r["m"], g) for g in GROUPS}
            d = abs(t["x"] - t["y"])
            if full == 3:
                self.note(f"Unterschied im Nachlauf {de(d, 2)} ms bleibt nach drei Runden (erlaubt {de(tol, 2)} ms).", s)
                break
            if d <= tol or min(t.values()) <= 0:
                return r
            slow, fast = ("x", "y") if t["x"] > t["y"] else ("y", "x")
            a, b = self.v(slow, "P2.089"), self.v(fast, "P2.089")
            want = half_up(a * t[slow] / t[fast])
            up = min(want, max(a + 1, down(a * L["p2089_step"])))
            full += up == want or up > self.crg_cap(slow)
            low = max(1, half_up(b * t[fast] / t[slow]))
            why = (f"Nachlauf X {de(t['x'], 2)} ms, Y {de(t['y'], 2)} ms, Unterschied {de(d, 2)} ms (erlaubt {de(tol, 2)} ms). Unterschiedlicher "
                   "Nachlauf versetzt schräge Linien und verzieht Kreise.")
            if a < up <= self.crg_cap(slow):
                if self.try_change(s, f"{NAME[slow]}: P2.089 = {up}", why + " Die langsamere Achse wird schneller.",
                                   self.both(slow, {"P2.089": up}), "xy", on_trouble=lambda: self.cap(slow, "P2.089", up)) is None:
                    continue
            elif up > a and low < b:
                if self.try_change(s, f"{NAME[fast]}: P2.089 = {low}", why + " Die langsamere Achse ist am Anschlag, darum wird die schnellere "
                                   "langsamer.", self.both(fast, {"P2.089": low}), "xy") is None:
                    break
            else:
                self.note(f"Unterschied im Nachlauf {de(d, 2)} ms bleibt: Kleiner lässt er sich mit ganzen Zahlen in P2.089 nicht einstellen.", s)
                break
        r = self.xy()
        self.matched = snap(self.cur)
        return r

    def score(self, r=None):
        return score((r or self.xy("RESPONSE"))["m"], self.goals)

    @staticmethod
    def worst(item):
        return f"{item['what']}: {de(item['um'])} µm bei Ziel {de(item['goal'], 0)} µm" if item else "kein bewerteter Satz"

    def response(self, may_raise):
        s, L = "RESPONSE", self.L
        gain = L["min_gain_percent"] / 100
        for _ in range(8):
            sc, item = self.score(self.match())
            if sc <= 1 or not may_raise:
                return
            f = min([L["p2089_step"]] + [self.crg_cap(g) / self.v(g, "P2.089") for g in GROUPS])
            if f < 1 + gain:
                return
            old = snap(self.cur)
            new = {g: max(1, down(self.v(g, "P2.089") * f)) for g in GROUPS}
            if all(new[g] <= self.v(g, "P2.089") for g in GROUPS):
                return

            def mark(new=new):
                for g in GROUPS:
                    self.cap(g, "P2.089", new[g])
            r = self.try_change(
                s, f"P2.089 erhöhen: X {new['x']}, Y1 und Y2 {new['y']}",
                f"Ziel noch nicht erreicht: {self.worst(item)}. Weniger Nachlauf auf allen Achsen macht Kreise genauer.",
                {d: {"P2.089": new[g]} for g in GROUPS for d in GROUPS[g]}, "xy", on_trouble=mark)
            if r is None:
                return
            after, _i = self.score(self.match())
            if after > sc * (1 + gain):
                mark()
                self.set(s, "P2.089 wieder zurückstellen", f"Die Bahn ist dadurch schlechter geworden: vorher {de(100 * sc, 0)} %, jetzt "
                         f"{de(100 * after, 0)} % des Ziels.", {d: {"P2.089": old[d]["P2.089"]} for d in DRIVES})
                return

    def moves(self):
        """Programs x and y with the present values: only they show overshoot. Returns the recording with trouble or None."""
        for p in ("x", "y"):
            if not self.clean(p, strict=True):
                r = self.record("CHECK", p, f"Einzelachse prüfen, Programm {p}",
                                "Überschwingen und Drehmoment sind nur in den Einzelprogrammen zu sehen. Vor dem Weitergehen müssen sie mit den "
                                "jetzigen Werten sauber sein.")
                if r["trouble"]:
                    return r
        return None

    def friction(self):
        """[5.8.3.3]. Returns True if anything was changed for good."""
        s, L, before = "FRICTION", self.L, snap(self.cur)
        for g in GROUPS:
            for _ in range(60):
                q = quad(self.xy(s)["m"], g, self.goals)
                if q <= L["quadrant_um"]:
                    if q < -L["quadrant_um"]:
                        self.note(f"{NAME[g]}: Bahn beim Richtungswechsel nach innen gezogen ({de(q)} µm).", s)
                    break
                fr = [self.last(g)["m"]["axes"][d]["friction_pct"] for d in GROUPS[g]]
                fr = sum(fr) / len(fr)
                cur = self.v(g, "P1.062")
                top = min(L["friction_max_pct"], down(fr), self.caps[g].get("P1.062", math.inf) - 1)
                new = cur + L["friction_step_pct"] if cur else max(1, half_up(L["friction_start_share"] * fr))
                if new > top:
                    self.note(f"{NAME[g]}: Richtungswechsel-Beule {de(q)} µm bleibt, P1.062 ist mit {cur} % am Anschlag.", s)
                    break
                r = self.try_change(
                    s, f"{NAME[g]}: Reibungskompensation P1.062 = {new}",
                    f"Beule beim Richtungswechsel {de(q)} µm (Grenze {de(L['quadrant_um'], 0)} µm), gemessene Reibung {de(fr)} %. "
                    "P1.062 gleicht sie aus [5.8.3.3].", self.both(g, {"P1.062": new}), "xy", on_trouble=lambda: self.cap(g, "P1.062", new))
                if r is None:
                    break
                q2 = quad(r["m"], g, self.goals)
                if q2 < -L["quadrant_um"] or (q2 > L["quadrant_um"] and q2 > q * (1 - L["min_gain_percent"] / 100)):
                    self.cap(g, "P1.062", new)
                    self.set(s, f"{NAME[g]}: P1.062 einen Schritt zurück auf {cur}", f"Beule vorher {de(q)} µm, jetzt {de(q2)} µm: "
                             + ("zu viel Kompensation." if q2 < 0 else "kein Gewinn mehr."), self.both(g, {"P1.062": cur}))
                    break
        if self.cur == before:
            return
        r = self.moves()
        if r:
            for g in GROUPS:
                if self.v(g, "P1.062") != before[GROUPS[g][0]]["P1.062"]:
                    self.cap(g, "P1.062", self.v(g, "P1.062"))
            self.set(s, "Reibungskompensation zurücknehmen", "; ".join(r["trouble"]) + f" (Aufnahme {r['n']}).",
                     {d: {"P1.062": before[d]["P1.062"]} for d in DRIVES})
            self.verify(s)

    def verify(self, stage):
        """After taking something back because of programs x / y: is the trouble gone?"""
        r = self.record(stage, self.recs[-1]["program"], "Kontrolle nach dem Zurücknehmen", "Prüft, ob die Auffälligkeit damit weg ist.")
        if not r["trouble"]:
            r = self.moves()
        if r:
            self.stop_trouble(stage, r, taken_back=True)

    def tune_2dof(self):
        may_raise, f = True, self.L["p2089_step"]
        for _ in range(6):
            self.response(may_raise)
            r = self.moves()
            if not r:
                return
            may_raise = False
            # overshoot alone is a matter of the command response; everything else also of the position loop
            both = r["abort"] or any("Überschwingen" not in t for t in r["trouble"])
            ch = {}
            for g in GROUPS:
                self.cap(g, "P2.089", self.v(g, "P2.089"))
                vals = {"P2.089": max(1, down(self.v(g, "P2.089") / f))}
                if both:
                    self.cap(g, "P2.000", self.v(g, "P2.000"))
                    vals["P2.000"] = max(1, down(self.v(g, "P2.000") / f))
                ch.update(self.both(g, self.legal(g, vals)))
            if not self.set("CHECK", "Alle Achsen eine Stufe langsamer", "; ".join(r["trouble"]) + f" (Aufnahme {r['n']}).", ch):
                break
        self.stop_trouble("CHECK", r)

    def feedforward(self):
        """[5.6.2] 2DOF off, P2.002 in steps. Keeps the best clean result; everything goes back if 2DOF was better."""
        s, L = "FF", self.L
        start, best0 = snap(self.cur), self.score()[0]
        tried = []
        now = -1 if self.two_dof() else self.cur["x"]["P2.002"]
        for pfg in [p for p in L["ff_steps_pct"] if p > now and p < self.caps["x"].get("P2.002", math.inf)]:
            kpp = min(self.cur[d]["P2.000"] for d in DRIVES)      # without 2DOF it must be the same everywhere [5.8.3]

            def mark(pfg=pfg):
                for g in GROUPS:
                    self.cap(g, "P2.002", pfg)
            r = self.try_change(
                s, f"2DOF aus, Vorsteuerung P2.002 = {pfg} %",
                f"Ohne 2DOF ist der Nachlauf etwa (1 - P2.002) / P2.000 = {de(10 * (100 - pfg) / kpp)} ms auf allen Achsen.",
                {d: {"P2.094": self.cur[d]["P2.094"] & ~TWO_DOF, "P2.026": self.cur[d]["P2.006"], "P2.007": 0, "P2.002": pfg,
                     "P2.000": kpp} for d in DRIVES},
                "xy", on_trouble=mark)
            if r is None:
                break
            tried.append((self.score(r)[0], snap(self.cur)))
            if tried[-1][0] <= 1:
                break
        names = ("P2.000", "P2.094", "P2.026", "P2.007", "P2.002")
        while tried:
            sc, vals = min(tried, key=lambda t: t[0])
            if sc >= best0:
                break
            self.set(s, f"Beste Vorsteuerung P2.002 = {vals['x']['P2.002']} %", f"Größter Bahnfehler damit {de(100 * sc, 0)} % des Ziels.",
                     {d: {p: vals[d][p] for p in names} for d in DRIVES})
            r = self.moves()
            if not r:
                return True
            for g in GROUPS:
                self.cap(g, "P2.002", vals["x"]["P2.002"])
            self.note(f"P2.002 = {vals['x']['P2.002']} % verworfen: " + "; ".join(r["trouble"]), s)
            tried = [t for t in tried if t[1]["x"]["P2.002"] < vals["x"]["P2.002"]]
        moved = self.set(s, "Zurück zu den Werten vor dem Versuch", "Die Vorsteuerung war nicht besser als die Einstellung davor.",
                         {d: {p: start[d][p] for p in names} for d in DRIVES})
        if moved and self.recs[-1]["trouble"]:
            self.verify(s)
        return False

    def contour(self):
        if self.two_dof():
            self.tune_2dof()
        else:
            r = self.moves()
            if r:
                self.stop_trouble("CHECK", r)
        self.friction()
        sc, item = self.score()
        if sc > 1:
            choice = "try-ff"
            if self.two_dof():
                choice = self.gate(
                    "FF", "ff", ["accept", "try-ff"], "Entscheidung: Ziel mit 2DOF nicht erreicht",
                    f"Mehr geht mit P2.089 nicht. Größter Fehler: {self.worst(item)}.",
                    ["accept: Ergebnis so behalten und an drei Stellen der Maschine prüfen.",
                     "try-ff: 2DOF ausschalten und die Vorsteuerung P2.002 stufenweise erhöhen. Weniger Nachlauf, aber mehr Neigung zum "
                     "Überschwingen. Ist es schlechter, kommt alles zurück.",
                     "Oder das Ziel ändern: guide/tune.py goal --um ... --feed ..."])
            if choice == "try-ff" and self.feedforward():
                self.friction()
            sc, item = self.score()
            if sc > 1 and choice == "try-ff":
                self.gate_goal("FF", sc, item)
            self.accepted = sc if sc > 1 else None
        self.validate()

    def gate_goal(self, stage, sc, item):
        self.gate(stage, "goal", ["accept"], "Entscheidung: Ziel nicht erreicht",
                  f"Alle Mittel dieses Verfahrens sind ausgeschöpft. Größter Fehler: {self.worst(item)}.",
                  ["accept: Ergebnis so behalten.", "Oder das Ziel ändern: guide/tune.py goal --um ... --feed ..."])

    def validate(self):
        s = "VALIDATE"
        sc, item = self.score()                  # clean in the middle with these values, otherwise we wouldn't be here
        large = self.gate(s, "large", ["run", "skip"], "Entscheidung: Prüfung im großen Bereich",
                          f"In der Mitte ist alles sauber, größter Fehler: {self.worst(item)}. Bisher fuhren X und Y nur ±100 mm um die Mitte.",
                          ["run: dieselben Werte im großen Bereich prüfen, X 100 bis 570 und Y 200 bis 1050. Erst X allein, dann Y allein, dann beide an drei Stellen. "
                           "Jeder Lauf mit eigener Freigabe. Der Tisch muss dort überall frei sein.",
                           "skip: hier aufhören. Ob es am Rand genauso gut ist, bleibt offen."])
        if large == "run":
            sc, item = self.validate_large(s)
        self.analysis(s, "Der Drehzahlregler von X hat sich seit der letzten Analyse geändert. Sie gehört zum Endstand dazu.")
        step = make_step(
            s, "DONE", "Fertig" if sc <= 1 else "Fertig, Ziel nicht erreicht",
            f"Größter Fehler: {self.worst(item)}." + (" Das Ziel ist " + ("an allen drei Stellen" if large == "run" else "in der Mitte") + " erreicht."
                                                      if sc <= 1 else " Das Ergebnis wurde so angenommen."),
            checks=["Die Werte dauerhaft sichern: ./write_params.py save x --write und ./write_params.py save y1 y2 --write",
                    "In der Antriebssoftware die Parameter von X, Y1 und Y2 jeweils in eine Datei sichern.",
                    "Zum Schluss ein echtes Teil fräsen und nachmessen: Last beim Zerspanen, Riemendehnung und Umkehrspiel sind in diesen "
                    "Messungen nicht enthalten."])
        while True:
            self.idle(step, safe=True)

    def validate_large(self, s):
        for g, name, way in (("x", "X", "100 bis 570"), ("y", "Y1 + Y2", "200 bis 1050")):
            self.ensure(s, f"{g}_large", 1, f"{name} im großen Bereich", f"{name} allein über {way} mm, mit denselben Werten wie in der Mitte. Zeigt, ob "
                        "die Achse auch auf langen Wegen und bei langer Fahrt mit 9 m/min ruhig bleibt.")
        a, b = self.ensure(s, "validate", 2, "Abnahme an drei Stellen, Programm validate",
                           "Zeigt, ob das Ergebnis im ganzen Arbeitsraum gilt und sich wiederholt.")
        self.same(s, a, b)
        sc, item = max((self.score(a), self.score(b)), key=lambda t: t[0])
        if sc > 1 and not (self.accepted and sc <= self.accepted * (1 + self.L["min_gain_percent"] / 100)):
            place = {1: "(150, 250)", 2: "(336, 627)", 3: "(520, 1000)"}.get(item["seg"] // 1000, "?")
            self.gate(s, "goal", ["accept"], "Entscheidung: Ziel bei der Abnahme nicht erreicht",
                      f"Größter Fehler an der Stelle X/Y {place}: {self.worst(item)}. In der Mitte war es besser, das deutet auf die Mechanik "
                      "an dieser Stelle hin.", ["accept: Ergebnis so behalten.", "Oder das Ziel ändern: guide/tune.py goal --um ... --feed ...",
                                               f"Oder nach einer Reparatur beide Aufnahmen ungültig machen (guide/tune.py void {a['n']} --reason \"...\", dann {b['n']}) und neu aufnehmen."])
        return sc, item


def trace(state):
    """The next step plus everything the report shows: timeline, limits found, values."""
    run = Run(state)
    try:
        run.run()
    except Pending as p:
        step = p.step
    return {"step": step, "timeline": run.timeline, "caps": run.caps, "params": state["params"], "goals": state["goals"]}


def decide(state):
    return trace(state)["step"]


def canonical(obj):
    """One spelling per content: the base of every hash in a session."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
