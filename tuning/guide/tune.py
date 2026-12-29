#!/usr/bin/env python3
"""Guided XY tuning: keeps the ledger of a session and tells the next step (rules in SPEC.md and engine.py).

    guide/tune.py new <name>                     new session, becomes the current one
    guide/tune.py new a-1 --axis a --motor 2.39:1.18e-4              A alone, always without 2DOF
    guide/tune.py new z-1 --axis z --lag 13.1 --motor 2.39:1.18e-4   Z alone. lag = what X and Y have; motor = rated torque Nm : rotor inertia kg m2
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
    guide/tune.py lead claude --steps large      the user's decision: larger steps on a single axis, with a calculated proposal (small = back)
    guide/tune.py plan                           write the plan file for the next step and show the command that needs the user's yes
    guide/tune.py step PLAN.json --write         after that yes: values into the drives, wait for homing, record and evaluate
                                                 the ONE test run that the user starts
    guide/tune.py auto PLAN.json                 A alone, X, Y and Z locked in tune-a.ini: the same without the user, LinuxCNC included
    guide/tune.py auto --resume                  only the user: go on after an E-stop or another unexpected end of the automatic mode
    guide/tune.py analysis x --image shot.png --gm 18.7 --pm 67.1 --fc 35.4 --fp 151.9 --shown P2.004=226 P2.006=36 P1.037=37.7
                                                 System Analysis of ASDA-Soft (or: analysis x --skip "reason")
    guide/tune.py upload                         send stored rounds to toolcrib (only if configured)
    guide/tune.py report                         write sessions/<name>/report.html
    guide/tune.py replay                         recompute everything from the files, exit 1 on any difference
    guide/tune.py repair                         put a half-written last line of the ledger aside

--json prints the result for machines. Only `step PLAN --write` changes drives, and only with the user's approval of
exactly that plan (tuning/approval.py), and starts no motion. `auto` does both for A alone (guide/auto_a.py). Everything else leaves the drives, HAL and LinuxCNC alone.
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
EXPLAIN = {"see": "Finding", "cause": "Cause in the loop", "why": "Why turn this", "after": "What to see or hear afterwards"}      # required for every proposal of Claude
# What a parameter does, in plain words. Printed with every plan that changes it.
KNOBS = {
    "P1.037": "Tells the drive how heavy the axis is compared with the motor. Too small: the axis is softer than calculated. Too large: acts like too much P2.004.",
    "P2.004": "How hard the motor corrects a wrong speed. Higher: stiffer, and P2.000 may rise with it. Too high: whistling or humming.",
    "P2.006": "Removes the rest that P2.004 leaves, mainly from friction. Too high: the axis keeps swinging afterwards.",
    "P2.000": "How hard a wrong position is corrected. Higher: disturbances and friction deflect less. Too high compared with P2.004: overshoot, slow rocking.",
    "P2.089": "How fast the axis follows the command. Higher: less lag. Too high: overshoot at the stop. X and Y must lag equally, otherwise circles become oval.",
    "P2.025": "Filter against resonance. Small value: less delay, the loop has more margin, but high tones pass more easily.",
    "P2.049": "Filter of the measured speed. Small value: less delay, the loop has more margin, but more noise in the motor current.",
    "P1.062": "Extra torque against friction at the reversal. Higher: smaller bump. Too high: bump to the other side.",
    "P2.002": "Gives the position loop the speed in advance, only without 2DOF. Higher: less lag. Too high: overshoot.",
    "P2.003": "Smooths the feed-forward P2.002. Smaller: it comes earlier, less overshoot at the stop. Too small: rough running, noise.",
    "P2.091": "Feed-forward with 2DOF. Smaller: calmer at start and stop, but more lag.",
    "P2.092": "Feed-forward with 2DOF. Smaller: calmer at start and stop, but more lag.",
    "P2.094": "Switches 2DOF, among other things: following the command and correcting disturbances can then be set separately.",
    "P2.026": "Suppresses disturbances such as friction, only active without 2DOF. Higher: disturbances deflect less. Too high: the axis keeps swinging afterwards.",
    "P2.032": "Mode of the gains. 0 = by hand: the drive changes nothing by itself any more.",
}


class Refused(Exception):
    """Text for the user; nothing was stored."""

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


ALL = (*DRIVES, *engine.SOLO)
MODE_NAME = {"2dof": "2DOF", "feedforward": "feed-forward, 2DOF off"}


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
            raise Refused(f"The last line of {self.path} is incomplete (crash or power failure while writing). The entry "
                          "was never confirmed. 'guide/tune.py repair' puts the rest aside, then repeat the last command.")
        out, prev = [], FIRST
        for n, ln in enumerate(lines, 1):
            try:
                ev = json.loads(ln)
                h = ev.pop("hash")
            except (ValueError, KeyError, AttributeError):
                raise Refused(f"Line {n} of {self.path} is damaged. Please restore it from the backup (git).") from None
            if ev.get("prev") != prev or h != sha(canonical(ev)) or ev.get("n") != n:
                raise Refused(f"Line {n} of {self.path} was changed or moved afterwards. The ledger is no longer valid.")
            out.append(ev)
            prev = h
        self.prev = prev
        return out

    def start(self):
        """The first event: what kind of session this is."""
        return self.raw()[0]

    def drives(self):
        return engine.MEMBERS[a] if (a := self.start().get("axis")) else DRIVES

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
                    raise Refused(f"The evaluation {p} is missing. Please restore it from the backup (git).") from None
                if sha(text) != ev["metrics_sha256"]:
                    raise Refused(f"The evaluation {p} was changed afterwards. Please restore it from the backup (git).")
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
                   "prev": self.prev if evs else FIRST, "asked": sha(canonical(engine.essence(before["step"]))) if before else None}
        stored["hash"] = sha(canonical(stored))
        data = (canonical(stored) + "\n").encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            size = os.fstat(fd).st_size
            if os.write(fd, data) != len(data):
                os.ftruncate(fd, size)
                raise Refused("The entry could not be written completely (disk full?). Nothing was stored.")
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
        raise Refused("No session is selected. Begin a new one: guide/tune.py new <name>, switch: guide/tune.py use <name>.")
    return s


def check_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}", name):
        raise Refused("The name may only contain letters, digits, - and _.")
    return name


def rel(path):
    """Inside the repository relative, so that a copy on another computer still finds it."""
    p, base = Path(path).resolve(), HERE.parent
    return str(p.relative_to(base)) if p.is_relative_to(base) else str(p)


def csv_path(ev):
    return HERE.parent / ev["csv"]          # an absolute path stays absolute


def evaluate(path, motor=None):
    import metrics
    try:
        return metrics.evaluate(str(path), motor)
    except metrics.Unusable as e:
        raise Refused(f"RECORDING UNUSABLE: {e}\nNothing was stored. Please repeat the same recording.\n"
                      "If the machine whistled loudly or shook: don't repeat it, but guide/tune.py abort --reason \"...\"", 2) from None


# ------------------------------------------------------------------ texts

def table(rows, head):
    rows = [[str(c) for c in r] for r in [head] + rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return ["  " + "  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip() for r in rows]


def set_rows(change):
    """[(who, param, old, new, meaning)], Y1 and Y2 in one line where they are the same."""
    out = []
    for d in ALL:
        for p, (a, b) in change.get(d, {}).items():
            if d == "y2" and change.get("y1", {}).get(p) == [a, b]:
                continue
            who = "Y1 + Y2" if d == "y1" and change.get("y2", {}).get(p) == [a, b] else NAME[d]
            out.append((who, p, show(p, a), show(p, b), PARAMS[p][3]))
    return out


def reason_text(reason):
    """An explained proposal with one line per part, any other reason as it is."""
    for label in (*EXPLAIN.values(), "Prediction", "The fixed rules would"):
        reason = reason.replace(f" {label}: ", f"\n  {label}: ")
    return "Reason: " + reason


def knobs_text(params):
    rows = [f"  {p}  {KNOBS[p]}" for p in PARAMS if p in params and p in KNOBS]
    return ["", "What these parameters do:"] + rows if rows else []


def params_command(change):
    out, done = [], set()
    for d in ALL:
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
        out += ["With Claude: guide/tune.py plan  (shows values, travel and the command to approve)", "", "By hand:"]
    if k == "SET":
        change = step["set"]
        y = any(d in change for d in ("y1", "y2"))
        out += ["1. Machine OFF.", "2. Enter these values in the drives:", ""]
        out += table(set_rows(change), ("Drive", "Parameter", "old", "new", "Meaning"))
        out += knobs_text({p for c in change.values() for p in c})
        out += ["", "3. Read the values back from the drives (machine stays off):", "", "     guide/tune.py read", "",
                "   If that doesn't work, read them off in the drive software and report them:", ""] + ["     " + c for c in params_command(change)]
        out += [""]
        if y:
            out += ["   CAUTION, gantry: the machine stays OFF until Y1 AND Y2 are both finished."]
            if len([d for d in ("y1", "y2") if d in change]) == 1:
                d = "y1" if "y1" in change else "y2"
                out += [f"   Still open: {NAME[d]}."]
        if not step["record"]:
            out += ["4. The machine stays OFF. One more step follows: guide/tune.py next"]
        else:
            out += ["4. Only when no deviation is shown: machine ON."]
            out += [f"5. Then a recording with program '{step['record']}' follows."]
    elif k == "RECORD":
        p = step["record"]
        out += ["1. Start the recording in a second terminal:", "", f"     cd {HERE.parent}", f"     ./record.sh {p}", "",
                f"2. In LinuxCNC (started with ./run-{p[0] if p[0] in engine.SOLO else 'xy'}.sh) load and start nc/guide_{p}.ngc. Feed override 100 %. Hand on the E-stop.",
                "3. Listen: does anything whistle or hum? On loud whistling or shaking E-stop, then: guide/tune.py abort --reason \"...\"", "4. Evaluate after the end of the program:", "",
                "     guide/tune.py add <file> --noise yes|no"]
    elif k == "ANALYSIS":
        out += ["1. Close LinuxCNC. E-stop within reach: the analysis briefly excites the motor itself, X must stand free, near the middle.",
                "2. Connect ASDA-Soft to the drive of X, open System Analysis.",
                "3. Analysis Type '[1]: Speed Open-loop', tick 'Enable Low Frequency Analysis', Rated Current 50 %, then Run.",
                "4. Screenshot of the whole window: the parameters on the left (A-Line), both curves on the right, Gain Margin and Phase Margin at the bottom.",
                "5. Useful once, not required: screenshot of the 'Inertia (Weight) Estimation' of X (JL/JM), as a cross-check of the recording.", "",
                "     guide/tune.py analysis x --image <image> --gm <dB> --pm <deg> --fc <Hz> --fp <Hz> --shown P2.004=.. P2.006=.. P1.037=.. [--peak 2700:-15] [--inertia 38.3]",
                "", "gm = Gain Margin, pm = Phase Margin, fc = Gain Crossover Frequency, fp = Phase Crossover Frequency.",
                "Without a screenshot: guide/tune.py analysis x --skip \"reason\""]
    elif k == "READ":
        out += ["Leave the machine OFF.", "", "     guide/tune.py read", "", "reads all drives over EtherCAT. Missing:", ""]
        out += ["  " + c for c in step["checks"]]
        out += ["", "If that doesn't work: read them off in the drive software and report them, for example: guide/tune.py params x P2.000=56 P2.004=226 P1.037=37.7 P2.094=0x1090",
                "y means Y1 and Y2 together, but only if both drives really show the same value."]
    elif k == "PROPOSE":
        out += lead_text(step["lead"])
    if k in ("STOP", "GATE", "DONE", "WAIT", "PROPOSE"):
        out += ["  - " + c for c in step["checks"]]
    if k == "GATE":
        g = step["gate"]
        out += ["", "Decide with:"] + [f"     guide/tune.py approve {g['name']} {c}" for c in g["choices"]]
    if k == "DONE":
        out += [""]
    return out


def rule_text(rule):
    """The proposal of the fixed rules in one line."""
    rows = "; ".join(f"{who} {p} {a} -> {b}" for who, p, a, b, _ in set_rows(rule["set"]))
    return rows or rule["title"]


def lead_text(lead):
    rows = [(NAME[g], p, show(p, lead["base"][g][p]), f"{show(p, lo)} to {show(p, hi)}", PARAMS[p][3])
            for g, c in lead["range"].items() for p, (lo, hi) in c.items()]
    c = lead.get("steps") or engine.LEAD
    calc = []
    if lead.get("calc"):
        k, g = lead["calc"], lead["part"]
        calc = [f"Calculated next step (real speed bandwidth {de(k['bw'][0])} -> {de(k['bw'][1])} Hz): "
                + ", ".join(f"{p} {show(p, lead['base'][g][p])} -> {show(p, v)}" for p, v in k["set"][g].items())
                + "".join(f"; expected {n} = {de(v)} ms" for n, v in k["predict"].items()) + ".",
                "  The speed loop is one knob here, the other values follow it by the rules of the manual. Take it, change it or ignore it:",
                f"     guide/tune.py propose {' '.join(f'{g}:{p}={show(p, v)}' for p, v in k['set'][g].items())}"
                + "".join(f" --predict {n}={v:g}" for n, v in k["predict"].items()) + " --see ... --cause ... --why ... --after ...", ""]
    return ["Allowed in this step:", ""] + table(rows, ("Axis", "Parameter", "now", "allowed", "Meaning")) + [
        "", f"At most {c['params']} parameters per step (P2.025 and P2.049 count as one). P2.004 × (1 + P1.037) rises by at most {de(100 * c['gain'] - 100, 0)} %"
        + "".join(f", {NAME[g]} to at most {de(v, 0)}" for g, v in lead["gain_max"].items() if v < 1e8) + ".",
        f"Clean recordings to go back to: {', '.join(map(str, lead['proven']))}. Trouble still allowed: {lead['trouble_left']}.", "",
        *calc, "The fixed rules would: " + rule_text(lead["rule"]), "  Reason: " + lead["rule"]["reason"], "",
        f"     guide/tune.py propose {(g := next(iter(lead['base'])))}:P2.004=... --predict lag_{g}=... --see \"finding\" --cause \"cause\" --why \"why this parameter\" --after \"what to see or hear afterwards\"",
        f"     Predictions: {', '.join(engine.predictable(lead['base']))} (ms, {engine.UM.get(next(iter(lead['base'])), 'µm')}, %{', % of the goal' if 'x' in lead['base'] else ''})",
        "     guide/tune.py propose --back <recording> | --done, each with --reason" + ("" if lead["part"] != "xy" else ", or --two-dof on|off, explained like values"), ""]


def param_table(params):
    rows = []
    for p, spec in PARAMS.items():
        v = [params[d].get(p) for d in params]
        if v == [None] * len(v) and (p in engine.FF_ONLY or any(p in engine.ABSENT.get(d, ()) for d in params)):
            continue
        rows.append((p, *[show(p, x) for x in v], spec[3] + ("   <-- Y1 and Y2 differ!" if "y1" in params and v[1] != v[2] else "")))
    return table(rows, ("Parameter", *[NAME[d] for d in params], "Meaning"))


def record_text(t, goals):
    """Key figures of one recording."""
    m, rows = t["metrics"], []
    for d in ALL:
        a = (m.get("axes") or {}).get(d)
        if a:
            rows.append((NAME[d], de(a["lag_ms"], 2), de(a.get("overshoot_um")), de(a["vib_pct"]), de(a["peak_torque_pct"], 0),
                         de(a.get("friction_pct")), de(a.get("inertia_ratio"))))
    um = engine.UM.get(t["program"][0], "µm")
    out = [f"Recording {t['n']}, program {t['program']}"]
    if rows:
        out += table([[c if c != "?" else "-" for c in r] for r in rows],
                     ("Axis", "Lag ms", f"Overshoot {um}", "Vibration %", "Peak torque %", "Friction %", "Inertia"))
    solo = t["program"][0]
    z = (m.get("axes") or {}).get(solo) or {}
    if z.get("gravity_pct") is not None:
        out.append(f"  {'Plus / minus' if solo == 'a' else 'Up / down'}: torque {de(z['torque_up_pct'])} / {de(z['torque_down_pct'])} %, lag {de(z['lag_up_ms'], 2)} / {de(z['lag_down_ms'], 2)} ms, "
                   f"overshoot {de(z['overshoot_up_um'])} / {de(z['overshoot_down_um'])} {um}."
                   + (f" The weight of the spindle takes {de(z['gravity_pct'])} %." if solo == "z" else ""))
    y = m.get("gantry") or {}
    if y.get("skew_um") is not None:
        out.append(f"  Gantry: Y1 and Y2 drift up to {de(y['skew_um'])} µm apart.")
    if y.get("fight_pct") is not None:
        out.append(f"  Gantry: Y1 and Y2 push against each other with {de(abs(y['fight_pct']))} %."
                   + (" That is mechanics (alignment, HOME_OFFSET), not a gain." if abs(y["fight_pct"]) > 15 else ""))
    items = [(i, engine.goal_for(i["feed"], goals)) for i in engine.contour_items(m)]
    if items:
        sc, worst = engine.score(m, goals)
        for g in goals:
            v = [i for i, h in items if h == g]
            if v:
                w = max(v, key=lambda i: i["um"])
                out.append(f"  Contour error up to F{g['feed']}: {de(w['um'])} µm, goal {de(g['um'], 0)} µm"
                           + (" reached" if w["um"] <= g["um"] else f" NOT reached ({w['what']})"))
    out += ["  TROUBLE: " + x for x in t["trouble"]] or ["  No trouble."]
    for n in m.get("notes") or []:
        out.append("  Note from the evaluation: " + str(n))
    return out


def deviations(before, after, drives, given):
    """(lines, bad) after `params`: every value against the proposal that was open."""
    step, out, bad = before["step"], [], False
    for d in drives:
        for p, v in given.items():
            old, want = before["params"][d].get(p), step["set"].get(d, {}).get(p)
            if want:
                ok = v == want[1]
                txt = "as planned" if ok else (f"still the old value, planned is {show(p, want[1])}" if v == want[0] else
                                                   f"DEVIATION, planned is {show(p, want[1])}")
            elif old is None or step["kind"] == "READ":
                ok, txt = True, "entered"
            elif old == v:
                ok, txt = True, "unchanged"
            else:
                target = step["kind"] == "WAIT"
                ok, txt = target, f"changed, before {show(p, old)}" + ("" if target else ". That was NOT planned")
            bad |= not ok
            out.append((NAME[d], p, show(p, v), ("" if ok else "!! ") + txt))
    lines = table(out, ("Drive", "Parameter", "Value", "")) if out else []
    y1, y2 = (after["params"].get(d, {}) for d in ("y1", "y2"))
    diff = [p for p in PARAMS if p in y1 and p in y2 and y1[p] != y2[p]]
    if diff:
        bad = bad or not any(d in after["step"]["set"] for d in ("y1", "y2"))
        lines += ["", "!! Y1 AND Y2 DIFFER: " + ", ".join(
            f"{p} ({show(p, after['params']['y1'][p])} / {show(p, after['params']['y2'][p])})" for p in diff),
            "!! LEAVE THE MACHINE OFF until both are equal."]
    if after["step"]["kind"] == "WAIT":
        bad = True
        lines += ["", "!! " + after["step"]["title"] + ".", "!! " + after["step"]["reason"]]
    return lines, bad


# ------------------------------------------------------------------ commands: return (lines, data for --json, exit code)

def cmd_new(o):
    s = Session(check_name(o.name))
    if s.dir.exists():
        raise Refused(f"The session '{o.name}' already exists. Switch with: guide/tune.py use {o.name}")
    if (o.lag or o.motor) and not o.axis:
        raise Refused("--lag and --motor only belong to a session for one axis (--axis z).")
    if o.axis in engine.ABSENT:
        o.mode = "feedforward"                    # that drive has no 2DOF
    motor = None
    if o.motor:
        m = re.fullmatch(r"([\d.]+):([\d.]+(?:e-?\d+)?)", o.motor.lower())
        motor = [float(m[1]), float(m[2])] if m else [0, 0]
        if not 0.1 <= motor[0] <= 20 or not 1e-6 <= motor[1] <= 1e-2:
            raise Refused("Write the motor data as rated torque in Nm : rotor inertia in kg m2, for example 2.39:1.18e-4")
    limits = json.loads((HERE / "limits.json").read_text(encoding="utf-8"))
    (s.dir / "metrics").mkdir(parents=True)
    if not (SESSIONS / ".gitignore").exists():
        write_file(SESSIONS / ".gitignore", IGNORE)
    _, t = s.append([], {"type": "init", "engine": engine.ENGINE, "limits": limits, **({} if o.rules else {"lead": "claude"} | ({"steps": o.steps} if o.steps else {})),
                         **({"mode": o.mode} if o.mode != "2dof" else {}),
                         **({"axis": o.axis} if o.axis else {}), **({"lag": o.lag} if o.lag else {}), **({"motor": motor} if motor else {})})
    write_file(SESSIONS / ".current", o.name + "\n")
    return [f"Session '{o.name}' created.", "", *step_text(t["step"])], {"session": o.name, "step": t["step"]}, 0


def cmd_use(o):
    s = Session(check_name(o.name))
    if not s.path.exists():
        have = sorted(p.parent.name for p in SESSIONS.glob("*/events.jsonl"))
        raise Refused(f"There is no session '{o.name}'. Available: {', '.join(have) or 'none'}.")
    write_file(SESSIONS / ".current", o.name + "\n")
    return [f"Session '{o.name}' is now active."], {"session": o.name}, 0


def cmd_status(o):
    s = current()
    t = engine.trace(engine.fold(s.events()))
    step = t["step"]
    out = [f"Session {s.name} ({MODE_NAME[t['mode']]}), stage {step['stage']}, next step: {step['title']}",
           "Goals: " + ", ".join(f"{de(g['um'], 0)} µm up to F{g['feed']}" for g in t["goals"]) if "x" in t["params"] else
           f"Wanted lag: {de(w)} ms" if (w := s.start().get("lag")) else "No wanted lag given.", "", *param_table(t["params"])]
    last = {}
    for r in t["timeline"]:
        if r["type"] == "record":
            last[r["program"]] = r
    for r in last.values():
        out += ["", *record_text(r, t["goals"])]
    for g, c in t["caps"].items():
        names = {"gain": "P2.004 × (1 + P1.037)"}
        out += [f"Limit {NAME[g]}: {names.get(k, k)} below {de(v, 0)}" for k, v in c.items()]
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
            raise Refused(f"The file {o.file} can't be read.") from None
        values += ["=".join(re.split(r"\s*[=;:\s]\s*", ln.split("#")[0].strip(), maxsplit=1)) for ln in lines if ln.split("#")[0].strip()]
    if not values:
        raise Refused("No values given. Write them as P2.004=226, or --file with one line per parameter.")
    for a in values:
        m = re.fullmatch(r"[Pp](\d)[.-](\d{1,3})=(.+)", a)
        if not m:
            raise Refused(f"I don't understand '{a}'. Write it as P2.004=226")
        p = f"P{m[1]}.{int(m[2]):03d}"
        if p in given:
            raise Refused(f"{p} is given twice.")
        given[p] = engine.parse_value(p, m[3])
    with s.lock():
        evs = s.events()
        ev = {"type": "params", "drive": o.drive, "values": given}
        if o.note:
            ev["note"] = o.note
        before, after = s.append(evs, ev)
    lines, bad = deviations(before, after, engine.MEMBERS.get(o.drive, (o.drive,)), given)
    step = after["step"]
    if after["timeline"][-1:] and any(t["type"] == "restart" for t in after["timeline"][len(before["timeline"]):]):
        lines += ["", "Entered as a deliberate deviation. The measurement begins again with these values."]
    if step["kind"] == "SET":
        lines += ["", "Still open: " + ", ".join(f"{NAME[d]} {p} = {show(p, v[1])}" for d, c in step["set"].items() for p, v in c.items()),
                  "Leave the machine OFF."]
    elif not bad:
        lines += ["", "No deviation." + (" The machine may be switched on." if step["kind"] == "RECORD" else "")]
    return lines + ["Continue with: guide/tune.py next"], {"deviates": bad, "step": step}, 3 if bad else 0


READER_UNIT = {"P2.091": 10, "P2.092": 10, "P2.090": 1000, "P1.008": 0.1}      # ledger = reader * this: %, %, -, ms there; raw steps here


def from_reader(doc, mode="2dof", drives=DRIVES):
    """Output of ../read_params.py --json -> ledger values (raw drive units where the ledger uses them), as far as this mode keeps them."""
    out, missing = {}, []
    for d in drives:
        got = (doc.get("drives") or {}).get(d) or {}
        out[d] = {}
        for p in engine.names(mode, d):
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


def read_drives(save=None, mode="2dof", drives=DRIVES):
    """Values of the drives now. Refused with code 4 if they can't be read. Only reads (`ethercat upload`)."""
    script = os.environ.get("TUNE_READER") or str(HERE.parent / "read_params.py")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "params.json"
        try:
            r = subprocess.run([sys.executable, script, *drives, "--json", str(f)], capture_output=True, text=True, timeout=120)
            text = f.read_text(encoding="utf-8")
            out = from_reader(json.loads(text), mode, drives)
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            why = (r.stderr.strip() or str(e)) if isinstance(e, FileNotFoundError) and "r" in locals() else str(e)
            raise Refused(f"The drives can't be read: {why}\nReport the values with 'guide/tune.py params' instead.", 4) from None
    if save:
        write_file(Path(save), text)
    return out


def ledger_rows(ledger, drives):
    """Values in the drives that differ from the ledger."""
    return [f"{NAME[d]} {p}: {show(p, v)} in the drive, {show(p, ledger[d].get(p))} in the ledger"
            for d in drives for p, v in drives[d].items() if ledger[d].get(p) != v]


def cmd_read(o):
    try:
        mode, on = current().mode(), current().drives()
    except Refused:
        if not o.check:
            raise
        mode, on = "2dof", DRIVES
    drives, missing = read_drives(o.save, mode, on)
    pairs = [p for p in PARAMS if "y1" in drives and p in drives["y1"] and p in drives["y2"] and drives["y1"][p] != drives["y2"][p]]
    lines = ["!! Y1 AND Y2 DIFFER: " + ", ".join(f"{p} ({show(p, drives['y1'][p])} / {show(p, drives['y2'][p])})" for p in pairs),
             "!! LEAVE THE MACHINE OFF until both are equal."] if pairs else []
    if o.check:                                   # before a recording: change nothing
        try:
            ledger = engine.fold(current().events())["params"]
        except Refused:
            return lines + ["No active session, only Y1 against Y2 was checked."], {"differences": pairs}, 3 if pairs else 0
        rows = ledger_rows(ledger, drives)
        lines += ["!! " + r for r in rows]
        if rows:
            lines += ["The drives hold other values than the ledger. First: guide/tune.py read"]
        if missing:
            lines += ["Not readable: " + ", ".join(missing)]
        bad = bool(rows or pairs)
        return lines or ["Drives checked: values as in the ledger" + (", Y1 and Y2 equal." if "y1" in drives else ".")], {"differences": rows + pairs}, 3 if bad else 4 if missing else 0
    s = current()
    with s.lock():
        evs = s.events()
        state = engine.fold(evs)
        kind = engine.decide(state)["kind"]
        if kind not in ("READ", "SET", "WAIT") and not ledger_rows(state["params"], drives):
            return ["Unchanged, the drives hold what is in the ledger.", "Continue with: guide/tune.py next"], {"deviates": False}, 0
        given = {d: v for d, v in drives.items() if v}
        if not given:
            raise Refused("Not a single value came back.", 4)
        ev = {"type": "params", "drives": given, "source": "ethercat"}
        if o.note:
            ev["note"] = o.note
        before, after = s.append(evs, ev)
    bad, rows = False, []
    for d in given:
        ls, b = deviations(before, after, (d,), given[d])
        bad |= b
        rows += [x for x in ls if "planned" in x or "changed" in x or "old value" in x]
    lines = rows + lines
    step = after["step"]
    if step["kind"] == "WAIT":
        lines += ["", "!! " + step["title"] + ".", "!! " + step["reason"]]
    if missing:
        lines += ["", "Not readable, please report with 'guide/tune.py params': " + ", ".join(missing)]
    if not rows and not bad:
        lines = [f"All values of {len(given)} drives entered."] + lines
    if step["kind"] == "RECORD" and not bad and not pairs:
        lines += ["", "No deviation. The machine may be switched on."]
    else:
        lines += ["", "Leave the machine OFF."]
    return lines + ["Continue with: guide/tune.py next"], {"deviates": bad, "step": step}, 3 if bad else 0


def sound_text(csv):
    """What the microphone heard in this round (sound/), if one is set up. It never stops the tuning."""
    if not csv.with_suffix(".mic.json").is_file():
        return []
    try:
        r = subprocess.run(["nice", "-n", "19", sys.executable, str(HERE.parent / "sound" / "analyze_sound.py"), str(csv)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [f"Sound not evaluated: {e}"]
    return (r.stdout.rstrip() or r.stderr.rstrip()).splitlines()


def cmd_add(o):
    s, path = current(), Path(o.csv)
    if not path.is_file():
        raise Refused(f"There is no file {path}.")
    with s.lock():
        evs = s.events()
        digest = file_sha(path)
        void = {e["index"] for e in evs if e["type"] == "void"}
        for e in evs:
            if e["type"] == "record" and e["sha256"] == digest and e["n"] not in void:
                raise Refused(f"This file is already entered as recording {e['n']}. Every recording must be a run of its own.")
        # the file name carries the start time: a recording from before the last change shows other values
        when = re.search(r"(\d{8}-\d{6})\.csv$", path.name)
        changed = next((e["t"] for e in reversed(evs) if e["type"] == "params"), None)
        if when and changed:
            made = datetime.datetime.strptime(when[1], "%Y%m%d-%H%M%S")
            if made < datetime.datetime.fromisoformat(changed).replace(tzinfo=None):
                raise Refused("The recording is older than the last report of parameters, so it isn't certain that it belongs to the present "
                              "values. Please record again.")
        side = path.with_suffix(".params.json")   # written by record.sh right before the recording
        if side.is_file():
            rows = ledger_rows(engine.fold(evs)["params"], from_reader(json.loads(side.read_text(encoding="utf-8")), s.mode(), s.drives())[0])
            if rows:
                raise Refused("During the recording the drives held other values than the ledger:\n  " + "\n  ".join(rows)
                              + "\nFirst 'guide/tune.py read', then record again.")
        m = evaluate(path, s.start().get("motor"))
        if m["sha256"] != digest:
            raise Refused("The file changed during the evaluation. Is the recording still running?")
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
    return [*record_text(r, goals), *([sent] if sent else []), *sound_text(path), "", "Continue with: guide/tune.py next"], \
        {"n": r["n"], "trouble": r["trouble"], "metrics": m, "step": after["step"]}, 0


def reader_text(p, v):
    """Ledger value the way read_params.py prints it and write_params.py takes it."""
    if PARAMS[p][2].startswith("hex") or p == "P2.032":
        return f"0x{v:04X}"
    return f"{v / READER_UNIT.get(p, 1):g}"


def make_plan(step):
    """(changes, everything) for the open SET. The drive may recalculate gains with P2.032, so that one goes alone:
    to manual mode before the others, to an automatic mode after them."""
    todo = [(d, p, a, b) for d in ALL for p, (a, b) in step["set"].get(d, {}).items()]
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
        raise Refused(f"There is nothing to plan now, but: {step['title']}. See guide/tune.py next")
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
    out += table(set_rows({d: {p: [a, b] for q, p, a, b in now if q == d} for d in ALL}), ("Drive", "Parameter", "old", "new", "Meaning")) \
        if now else ["No value is changed."]
    out += knobs_text({p for _, p, _, _ in now})
    if run:
        a = run["area_abs_mm"]
        out += ["", f"Then ONE test run: {run['program']}, moves {run['axes']}, at most {run['max_feed']}.",
                "Permitted area, machine coordinates: " + ", ".join(f"{k.upper()} {lo:g} to {hi:g}" for k, (lo, hi) in a.items() if k != "z" or len(a) == 1) + ("°" if "a" in a else "")
                + ("." if len(a) == 1 else ", Z stays at the top."),
                f"Before: {run['before']}.", "",
                *(["1. Close LinuxCNC (otherwise nothing is written)."] if now else []),
                f"{'2' if now else '1'}. Approve this command:"]
        cmd = f"./guide/tune.py step {name} --write"
    else:
        out += ["", "The machine stays OFF afterwards." + ("" if full else " The rest of this step follows with the next plan."), "",
                "1. Close LinuxCNC.", "2. Approve this command:"]
        cmd = f"./write_params.py --plan {name} --write"
    alone = None
    if s.start().get("axis") == "a":
        import auto_a
        alone = auto_a.not_allowed(plan)
        if not alone:
            cmd = f"./guide/tune.py auto {name}"
            cut = next(i for i, ln in enumerate(out) if ln.startswith(("Before: ", "1. Close LinuxCNC")))
            return [*out[:cut], *([f"Before: {run['before']}."] if run else []), "", "X, Y and Z are locked in tune-a.ini, so this runs without the user. LinuxCNC must be closed:", "",
                    "     " + cmd], {"plan": name, "command": cmd, "changes": changes, "run": run}, 0
        out += ["", f"Not automatic: {alone}"]
    out += ["", "     " + cmd, ""]
    if run:
        out += [f"3. {'Then ' if now else ''}YOU start LinuxCNC with ./run-{runner.config(program)}.sh, F1, F2, Home All. The program is then loaded, and you start it."]
    else:
        out += ["3. guide/tune.py read"]
    return out, {"plan": name, "command": cmd, "changes": changes, "run": run}, 0


def cmd_auto(o):
    """One plan of A without the user: values, LinuxCNC, homing, program, evaluation, LinuxCNC closed."""
    import auto_a
    import runner
    if o.resume:
        sys.path.insert(0, str(HERE.parent))
        import approval
        if not auto_a.STOPPED.exists():
            return ["The automatic mode isn't stopped."], {"ok": True}, 0
        if not approval.take("resume", ["resume"]):
            raise Refused("Only the user can release this. Run the command exactly like this and on its own, with Claude Code started in the root folder of the repository.")
        auto_a.STOPPED.unlink()
        return ["The automatic mode for A is released again.", "Continue with: guide/tune.py next"], {"ok": True}, 0
    if not o.plan:
        raise Refused("Which plan? guide/tune.py plan shows the command.")
    s = current()
    if s.start().get("axis") != "a":
        raise Refused("The automatic mode is for A alone. For X, Y and Z the user starts LinuxCNC and every program.")
    try:
        no = auto_a.not_allowed(json.loads(Path(o.plan).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, runner.Problem) as e:
        raise Refused(f"The plan {o.plan} can't be used: {e}") from None
    if no:
        raise Refused(no)
    return cmd_step(argparse.Namespace(plan=o.plan, write=True), auto_a)


def cmd_step(o, auto_a=None):
    import runner
    s, path = current(), Path(o.plan)
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        program = Path(plan["run"]["program"]).stem.removeprefix("guide_") if plan.get("run") else None
        changes = plan["changes"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"The plan {path} can't be read: {e!r}") from None
    if program not in runner.REACH and not (auto_a and program is None):
        raise Refused("This plan contains no test run. ./write_params.py --plan only writes values.")
    evs = s.events()
    step = engine.decide(engine.fold(evs))
    if plan.get("session") != s.name or plan.get("decision") != sha(canonical(step)):
        raise Refused("The plan no longer fits the open step. Plan again: guide/tune.py plan")

    def say(text):
        print(text, file=sys.stderr, flush=True)
    auto = auto_a.Auto(say) if auto_a else None
    try:
        if program:
            runner.check_run_block(program, plan["run"])
        if auto and program:
            auto.ready()
        if changes and runner.Mill.running():
            raise Refused("LinuxCNC is still running. Close it first, then the same command again. Nothing was written.")
        if not o.write:
            return ["Plan checked, it fits the open step. Nothing was written and nothing was moved."], {"ok": True}, 0
        if not runner.approved(path):
            raise Refused("No approval. Run the command exactly like this and on its own, with Claude Code started in the root folder of the repository.")
        if changes:
            out = path.with_suffix(".written.json")
            say(runner.write_values(path, out))
            lines, data, code = cmd_read(argparse.Namespace(save=None, check=False, note=None))
            if not program:
                return lines, data, code
            say("\n".join(lines[:-1]))
            if code or data["step"]["kind"] != "RECORD" or data["step"]["record"] != program:
                raise Refused("After writing, the drives don't hold the planned values. No run. Continue with: guide/tune.py next", 3)
    except runner.Problem as e:
        raise Refused(str(e)) from None
    base = {"type": "run", "plan": plan, "plan_sha256": file_sha(path), "program": program, **({"auto": True} if auto else {})}

    def note(**kw):
        with s.lock():
            s.append(s.events(), {**base, **kw})
    if auto:                            # stays if this process is killed; removed below when the run has ended in an expected way
        write_file(auto_a.STOPPED, "A run has ended without a result (killed or crashed).\n")
    try:
        csv = runner.execute(program, plan["run"]["area_abs_mm"], s.name, say, auto)
    except runner.Problem as e:
        if auto and e.trip not in (1, 2, 3):        # E-stop, F2, a moved axis: not again without the user
            write_file(auto_a.STOPPED, str(e) + "\n")
        elif auto:
            auto_a.STOPPED.unlink()
        note(ok=False, moved=e.moved, trip=e.trip, text=str(e))
        if e.trip in (1, 2, 3):                     # the machine showed that these values don't work
            with s.lock():
                s.append(s.events(), {"type": "abort", "program": program, "reason": str(e)})
            raise Refused(f"{e}\nThis counts as trouble and is entered. {'LinuxCNC is closed. Continue with' if auto else 'Close LinuxCNC, then'}: guide/tune.py next", 2) from None
        if auto:
            raise Refused(f"{e}\nThe values stay. The automatic mode is stopped until the user has agreed to go on: ./guide/tune.py auto --resume", 2) from None
        raise Refused(f"{e}\nThe values stay, the run needs a new approval: guide/tune.py plan", 2) from None
    if auto:
        auto_a.STOPPED.unlink()
    note(ok=True, csv=rel(csv), csv_sha256=file_sha(csv))
    lines, data, code = cmd_add(argparse.Namespace(csv=str(csv), noise="no"))
    return [f"Run finished and evaluated, {'nobody was asked about noise' if auto else 'no noise reported'}.", "", *lines, "If it whistled or hummed: guide/tune.py observe --noise yes"], data, code


def cmd_analysis(o):
    s = current()
    if o.skip:
        return simple({"type": "analysis", "drive": o.drive, "values": None, "reason": o.skip}, "Going on without a System Analysis, entered.")
    if not o.image or None in (o.gm, o.pm, o.fc, o.fp) or not o.shown:
        raise Refused("Missing: --image, --gm, --pm, --fc, --fp and --shown (or --skip \"reason\").")
    img = Path(o.image)
    if not img.is_file() or img.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise Refused(f"{img} is not an image (.png or .jpg).")
    shown = {}
    for a in o.shown:
        k, _, v = a.partition("=")
        shown[k.upper()] = engine.parse_value(k.upper(), v)
    for k in ("P2.004", "P2.006", "P1.037"):
        if k not in shown:
            raise Refused(f"--shown needs at least P2.004, P2.006 and P1.037, as shown in the screenshot. {k} is missing.")
    peaks = []
    for a in o.peak or []:
        m = re.fullmatch(r"([\d.]+):(-?[\d.]+)", a)
        if not m:
            raise Refused("Please give --peak as frequency:dB, for example 2700:-15")
        peaks.append([float(m[1]), float(m[2])])
    with s.lock():
        evs = s.events()
        now = engine.fold(evs)["params"][o.drive]
        bad = [f"{k}: {show(k, v)} in the image, {show(k, now.get(k))} in the ledger" for k, v in shown.items() if now.get(k) != v]
        if bad:
            raise Refused("The screenshot belongs to other values than the present ones: " + "; ".join(bad) + ". Please measure again.")
        name = f"analysis/{len(evs) + 1:03d}-{o.drive}{img.suffix.lower()}"
        ev = {"type": "analysis", "drive": o.drive, "image": name, "image_sha256": file_sha(img), "shown": shown,
              "values": {"gm": o.gm, "pm": o.pm, "fc": o.fc, "fp": o.fp, "peaks": peaks, "inertia": o.inertia}}
        no = engine.admissible(engine.fold(evs), ev)
        if no:
            raise Refused(no)
        (s.dir / "analysis").mkdir(exist_ok=True)
        (s.dir / name).write_bytes(img.read_bytes())
        _, after = s.append(evs, ev)
    return ["System Analysis entered and image stored.", "Continue with: guide/tune.py next"], {"step": after["step"]}, 0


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
            "approval": run and {"by": "Operator, approved in Claude Code", "at": run["t"], "text": run["plan"]["reason"]},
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
        return f"toolcrib: {done} round(s) sent."
    except Exception as e:                       # noqa: BLE001 - offline, wrong token, wrong file: only worth a line
        return f"toolcrib: not sent ({e}). Kept here, later: guide/tune.py upload"


def cmd_upload(o):
    text = upload(current())
    return [text or "toolcrib is not set up (~/.config/groot/toolcrib.json with url and token)."], {"result": text}, 0


def simple(ev, text):
    s = current()
    with s.lock():
        _, after = s.append(s.events(), ev)
    return [text, "Continue with: guide/tune.py next"], {"step": after["step"]}, 0


def cmd_observe(o):
    return simple({"type": "observe", "noise": o.noise == "yes", "note": o.note or ""}, "Observation entered.")


def cmd_abort(o):
    step = engine.decide(engine.fold(current().events()))
    if step["kind"] != "RECORD":
        raise Refused(f"No recording is due now, but: {step['title']}.")
    return simple({"type": "abort", "program": step["record"], "reason": o.reason},
                  "Abort entered. Leave the machine OFF until you have read the next step.")


def cmd_goal(o):
    return simple({"type": "goal", "um": o.um, "feed": o.feed}, f"Goal entered: {de(o.um)} µm up to F{o.feed}.")


def cmd_approve(o):
    return simple({"type": "approve", "gate": o.gate, "choice": o.choice}, f"Decision '{o.gate}' = '{o.choice}' entered.")


def cmd_lead(o):
    if o.steps and o.who != "claude":
        raise Refused("--steps belongs to 'lead claude': the fixed rules have their own steps.")
    return simple({"type": "lead", "who": o.who} | ({"steps": o.steps} if o.steps else {}),
                  "From the next part on " + ("Claude chooses the values." if o.who == "claude" else "the script chooses the values by fixed rules.")
                  + ({"large": " On a single axis it may take large steps, from the next proposal on.", "small": " It takes small steps again."}.get(o.steps, "")))


def cmd_propose(o):
    s, new, predict = current(), {}, {}
    for a in o.values:
        m = re.fullmatch(r"([xyzaXYZA]):[Pp](\d)[.-](\d{1,3})=(.+)", a)
        if not m:
            raise Refused(f"I don't understand '{a}'. Write it as x:P2.004=250 or y:P2.089=60 (y = Y1 and Y2)")
        g, p = m[1].lower(), f"P{m[2]}.{int(m[3]):03d}"
        if p in new.setdefault(g, {}):
            raise Refused(f"{g}:{p} is given twice.")
        new[g][p] = engine.parse_value(p, m[4])
    for a in o.predict or []:
        k, _, v = a.partition("=")
        try:
            predict[k] = float(v.replace(",", "."))
        except ValueError:
            raise Refused(f"I don't understand '{a}'. Write it as lag_x=14") from None
    reason = " ".join((o.reason or "").split())
    if new or o.two_dof:
        parts = {k: " ".join((getattr(o, k) or "").split()) for k in EXPLAIN}
        missing = [f"--{k} ({EXPLAIN[k]})" for k, v in parts.items() if not v]
        if missing:
            raise Refused("This proposal lacks an explanation: " + ", ".join(missing) + ".")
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
    return ["Proposal within the limits, entered. Nothing has changed in the drives yet.", "Continue with: guide/tune.py "
            + ("plan" if after["step"]["kind"] in ("SET", "RECORD") else "next")], {"step": after["step"]}, 0


def cmd_void(o):
    return simple({"type": "void", "index": o.n, "reason": o.reason}, f"Recording {o.n} is void and no longer used.")


def cmd_report(o):
    import report
    s = current()
    evs = s.events()
    path = s.dir / "report.html"
    write_file(path, report.render(s.name, evs, csv_path))
    return [f"Report written: {path}"], {"report": str(path)}, 0


def cmd_replay(o):
    s = current()
    bad, old, evs = [], 0, s.events()
    state = None
    for ev in evs:
        n = ev["n"]
        if state is None:
            if ev.get("engine") not in engine.ENGINES:
                bad.append(f"The session was made with rule version {ev.get('engine')}, now {engine.ENGINE} applies.")
        else:
            if "asked" not in ev:                     # until Dec 23, 2026 the hash covered the German wording as well
                old += 1
            elif sha(canonical(engine.essence(engine.decide(state)))) != ev["asked"]:
                bad.append(f"Event {n}: the step proposed before it comes out differently today.")
            no = engine.admissible(state, ev)
            if no:
                bad.append(f"Event {n}: not admissible. {no}")
        if ev["type"] == "record":
            p = csv_path(ev)
            if not p.is_file():
                bad.append(f"Recording {n}: the file {p} is missing, the evaluation can't be recalculated.")
            elif file_sha(p) != ev["sha256"]:
                bad.append(f"Recording {n}: the file {p} was changed.")
            else:
                try:
                    if canonical({**evaluate(p, evs[0].get("motor")), "file": 0}) != canonical({**ev["metrics"], "file": 0}):
                        bad.append(f"Recording {n}: the evaluation gives other numbers today.")
                except Refused as e:
                    bad.append(f"Recording {n}: {e}")
        state = engine.apply(state, ev, n)
    out = ["!! " + b for b in bad] or [f"{len(evs)} events recalculated, no difference."]
    if old:
        out.append(f"{old} older events were stored with the German wording of their step: only that they were admissible was checked.")
    return out, {"events": len(evs), "differences": bad}, 1 if bad else 0


def cmd_repair(o):
    s = current()
    with s.lock():
        data = s.path.read_bytes()
        keep, _, tail = data.rpartition(b"\n")
        if not tail:
            s.raw()
            return ["The ledger is in order."], {"repaired": False}, 0
        k = 1
        while (aside := s.dir / f"events.broken-{k}").exists():
            k += 1
        aside.write_bytes(tail)
        with open(s.path, "r+b") as f:
            f.truncate(len(keep) + 1 if keep else 0)
            os.fsync(f.fileno())
    s.raw()
    return [f"Incomplete line moved to {aside.name}. Please repeat the last command."], {"repaired": True}, 0


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="output for programs")
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = q.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, **kw):
        c = sub.add_parser(name, parents=[common], **kw)
        c.set_defaults(fn=fn)
        return c
    c = add("new", cmd_new)
    c.add_argument("name")
    c.add_argument("--mode", choices=engine.MODES, default="2dof", help="feedforward: 2DOF off, feed-forward P2.002; gets a session of its own")
    c.add_argument("--axis", choices=engine.SOLO, type=str.lower, help="a session for this axis alone")
    c.add_argument("--lag", type=float, metavar="MS", help="with --axis: the lag X and Y have, so that surfaces fit")
    c.add_argument("--motor", metavar="NM:KGM2", help="with --axis: rated torque and rotor inertia (with brake) from the data sheet; without it the inertia ratio isn't measured")
    c.add_argument("--rules", action="store_true", help="the fixed rules choose the values, not Claude")
    c.add_argument("--steps", choices=engine.STEPS, help="large: on a single axis Claude may change the speed loop as one knob in steps of up to 60 %")
    add("use", cmd_use).add_argument("name")
    add("status", cmd_status)
    add("next", cmd_next)
    c = add("read", cmd_read)
    c.add_argument("--note", help="reason for a deliberate deviation; the measurement then begins again")
    c.add_argument("--check", action="store_true", help="only compare with the ledger, enter nothing")
    c.add_argument("--save", metavar="FILE", help="also store the values read as JSON")
    c = add("params", cmd_params)
    c.add_argument("drive", choices=["x", "y", *ALL[1:]], type=str.lower)
    c.add_argument("values", nargs="*", metavar="P2.004=226")
    c.add_argument("--file", help="text file with one line per parameter: P2.004 226")
    c.add_argument("--note", help="reason for a deliberate deviation; the measurement then begins again")
    c = add("add", cmd_add)
    c.add_argument("csv")
    c.add_argument("--noise", choices=["yes", "no"], required=True, help="whistling or humming heard?")
    add("abort", cmd_abort).add_argument("--reason", required=True, help="What was heard or seen?")
    c = add("observe", cmd_observe)
    c.add_argument("--noise", choices=["yes", "no"], required=True)
    c.add_argument("--note")
    c = add("goal", cmd_goal)
    c.add_argument("--um", type=lambda s: float(s.replace(",", ".")), required=True)
    c.add_argument("--feed", type=int, required=True)
    c = add("approve", cmd_approve)
    c.add_argument("gate")
    c.add_argument("choice")
    c = add("lead", cmd_lead)
    c.add_argument("who", choices=["claude", "rules"])
    c.add_argument("--steps", choices=engine.STEPS, help="with claude: size of its steps on a single axis; only the user decides this")
    c = add("propose", cmd_propose)
    c.add_argument("values", nargs="*", metavar="x:P2.004=250")
    c.add_argument("--predict", nargs="+", metavar="lag_x=14")
    c.add_argument("--back", type=int, metavar="RECORDING")
    c.add_argument("--two-dof", choices=["on", "off"])
    c.add_argument("--done", action="store_true")
    c.add_argument("--reason", help="for --back and --done")
    for k, label in EXPLAIN.items():
        c.add_argument("--" + k, help=label)
    c = add("void", cmd_void)
    c.add_argument("n", type=int)
    c.add_argument("--reason", required=True)
    add("plan", cmd_plan)
    c = add("step", cmd_step)
    c.add_argument("plan")
    c.add_argument("--write", action="store_true", help="carry it out after the approval, otherwise only check")
    c = add("auto", cmd_auto)
    c.add_argument("plan", nargs="?")
    c.add_argument("--resume", action="store_true", help="only the user: go on after an unexpected end")
    c = add("analysis", cmd_analysis)
    c.add_argument("drive", choices=["x"], type=str.lower)
    for k, h in (("gm", "Gain Margin (dB)"), ("pm", "Phase Margin (deg)"), ("fc", "Gain Crossover Frequency (Hz)"),
                 ("fp", "Phase Crossover Frequency (Hz)"), ("inertia", "JL/JM from the Inertia Estimation")):
        c.add_argument("--" + k, type=lambda t: float(t.replace(",", ".")), help=h)
    c.add_argument("--image")
    c.add_argument("--shown", nargs="+", metavar="P2.004=226", help="parameters as they are in the screenshot")
    c.add_argument("--peak", nargs="+", metavar="2700:-15", help="resonance peaks above 100 Hz")
    c.add_argument("--skip", metavar="REASON")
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
