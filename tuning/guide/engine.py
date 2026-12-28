"""Decisions of the guided XY tuning (rules: SPEC.md, numbers: limits.json).

    state = fold(events)        events of a session -> state (plain data)
    step  = decide(state)       state -> the one next step

Both are pure: no clock, no files, no randomness. decide() runs the whole procedure from the start and feeds it with the
session's log; where the log ends, the request that finds no answer is the next step. So there is no second place where a
"current stage" is stored that could disagree with the log.

Texts are English, they also go to toolcrib. [x.y] = section of the DELTA ASDA-A3-EP manual.
"""
import copy
import json
import math

ENGINE = 2                       # raise when a rule changes. A session keeps the rules of the version in its `init`, so `replay` of an older one shows no difference
ENGINES = (1, 2)                 # 2 (Dec 28, 2026): overshoot is judged against the scatter seen so far, not against the best value; Claude's change that
#                                  is taken back needs no control run; overshoot alone doesn't limit the speed gain. Reason: session xy-3, see SPEC.md
PROGRAM_VERSION = 2              # version of nc/guide_*.ngc the rules were written for
DRIVES = ("x", "y1", "y2")
GROUPS = {"x": ("x",), "y": ("y1", "y2")}
SOLO = ("z", "a")               # axes with a session of their own (tune.py new --axis)
MEMBERS = {**GROUPS, **{a: (a,) for a in SOLO}}
NAME = {"x": "X", "y": "Y1 and Y2", "y1": "Y1", "y2": "Y2", "z": "Z", "a": "A"}
PROGRAMS = {"x": 1, "y": 2, "xy": 3, "validate": 4, "x_large": 5, "y_large": 6, "z": 7, "z_large": 8, "a": 9, "a_large": 10}
SINGLE = {"x": ("x",), "y": ("y1", "y2"), "x_large": ("x",), "y_large": ("y1", "y2"), "z": ("z",), "z_large": ("z",), "a": ("a",), "a_large": ("a",)}      # one axis alone
SOLO_LARGE = {"z": (-180, -20), "a": (0, 720)}   # strokes of the _large program, machine coordinates
SOLO_LAG = 0.5                   # ms, how close the lag must come to the wanted one
GOAL_FEEDS = (1500, 6000, 8000)
KINDS = ("READ", "PROPOSE", "SET", "RECORD", "ANALYSIS", "GATE", "STOP", "WAIT", "DONE")

# name: (low, high, format, meaning). Ranges: manual chapter 7.
PARAMS = {
    "P1.008": (0, 1000, "int", "Command low-pass (10 ms)"),
    "P1.036": (0, 65500, "int", "S-curve (ms)"),
    "P1.037": (0, 200, "dec", "Load inertia ratio"),
    "P1.062": (0, 100, "int", "Friction compensation (%)"),
    "P1.063": (1, 1000, "int", "Friction compensation time constant (%)"),
    "P1.068": (0, 100, "int", "Command moving filter (ms)"),
    "P2.000": (0, 2047, "int", "Position gain"),
    "P2.002": (0, 100, "int", "Position feed-forward (%)"),
    "P2.003": (0, 100, "int", "Position feed-forward smoothing (ms)"),      # only in sessions with mode "feedforward", see names()
    "P2.004": (0, 8191, "int", "Speed gain"),
    "P2.006": (0, 1023, "int", "Speed integral"),
    "P2.007": (0, 100, "int", "Speed feed-forward (%)"),
    "P2.023": (50, 5000, "int", "Notch 1 frequency (Hz)"),
    "P2.024": (0, 40, "int", "Notch 1 depth (-dB)"),
    "P2.025": (0, 100, "dec", "Resonance low-pass (1000/x Hz)"),
    "P2.026": (0, 1023, "int", "Disturbance rejection"),
    "P2.031": (1, 50, "int", "Bandwidth level"),
    "P2.032": (0, 6, "int", "Gain adjustment mode"),
    "P2.043": (50, 5000, "int", "Notch 2 frequency (Hz)"),
    "P2.044": (0, 40, "int", "Notch 2 depth (-dB)"),
    "P2.045": (50, 5000, "int", "Notch 3 frequency (Hz)"),
    "P2.046": (0, 40, "int", "Notch 3 depth (-dB)"),
    "P2.047": (0, 0x01F2, "hex4", "Automatic resonance suppression"),
    "P2.049": (0, 100, "dec", "Speed detection filter (1000/x Hz)"),
    "P2.053": (0, 1023, "int", "Position integral"),
    "P2.089": (1, 2000, "int", "Command response (2DOF)"),
    "P2.090": (500, 1999, "int", "Disturbance rejection (2DOF)"),
    "P2.091": (0, 3000, "int", "Position feed-forward (2DOF, 0.1 %)"),
    "P2.092": (0, 3000, "int", "Speed feed-forward (2DOF, 0.1 %)"),
    "P2.094": (0, 0xF3F6, "hex4", "Special bits 3 (bit 12 = 2DOF)"),
    "P2.098": (50, 5000, "int", "Notch 4 frequency (Hz)"),
    "P2.099": (0, 40, "int", "Notch 4 depth (-dB)"),
    "P2.101": (50, 5000, "int", "Notch 5 frequency (Hz)"),
    "P2.102": (0, 40, "int", "Notch 5 depth (-dB)"),
    "P3.018": (0, 0x01112211, "hex8", "EtherCAT special functions"),
}
# A is an ASDA-A2: these don't exist there, or mean something else (P2.049 is a code from 0x00 to 0x1F, P2.031 has no effect in manual mode). They count as
# switched off, are never asked for and never changed. Without P2.094 there is no 2DOF. [ASDA-A2 manual, chapter 8]
ABSENT = {"a": {"P2.031": 1, "P2.049": 0.0, "P2.089": 1, "P2.090": 500, "P2.091": 0, "P2.092": 0, "P2.094": 0, "P2.098": 1000, "P2.099": 0,
                "P2.101": 1000, "P2.102": 0, "P3.018": 0}}
UM = {"a": "0.001°"}              # what the metrics call um on a rotary axis: at a radius of 57 mm it is 1 um
NOTCHES = (("P2.023", "P2.024"), ("P2.043", "P2.044"), ("P2.045", "P2.046"), ("P2.098", "P2.099"), ("P2.101", "P2.102"))
# What the drive calculates itself while P2.032 is not 0 [table 7.2.15]. P2.089 only in mode 2.
AUTO = ("P2.000", "P2.004", "P2.006", "P2.025", "P2.049") + tuple(p for pair in NOTCHES for p in pair)
TWO_DOF = 0x1000
NOT_WRITABLE = ("P1.063", "P2.090", "P2.094", "P3.018")      # ../write_params.py changes none or only single bits of these
NEVER_ZERO = ("P2.000", "P2.004", "P2.089")      # with one of these at 0 an axis doesn't hold its position
# What shapes the speed open loop: a System Analysis of ASDA-Soft is valid as long as these stay the same.
LOOP = ("P1.037", "P2.004", "P2.006", "P2.025", "P2.049") + tuple(p for pair in NOTCHES for p in pair)
MARGINS = {"gm": (-60, 100), "pm": (-180, 180), "fc": (0.1, 5000), "fp": (0.1, 5000)}      # dB, deg, Hz, Hz
MIN_WINS = ("P1.008", "P1.036", "P1.037", "P1.062", "P1.068", "P2.000", "P2.002", "P2.004", "P2.006", "P2.007", "P2.026",
            "P2.031", "P2.032", "P2.053", "P2.089")


# Claude leads (stage LEAD): it picks the values, these limits hold for every single step. Up / down = largest factor per step. Down is 1 / 1.25,
# so that write_params.py (at most + 25 %) can always take a step back in one go. "add" = largest change in the unit of the parameter.
LEAD = {
    "up": {"P1.037": 1.25, "P2.004": 1.2, "P2.006": 1.2, "P2.000": 1.25, "P2.089": 1.25, "P2.025": 1.25, "P2.049": 1.25, "P2.026": 1.2},     # P1.037: of 1 + P1.037
    "down": 1.25,
    "add": {"P1.062": 2, "P2.002": 25, "P2.003": 3, "P2.091": 100, "P2.092": 100},
    "low": {"P1.037": 0.5, "P2.004": 20, "P2.000": 5, "P2.089": 5, "P2.091": 500, "P2.092": 500, "P2.025": 0.1, "P2.049": 0.1, "P2.006": 1, "P2.003": 2},
    "high": {"P2.000": 150, "P2.006": 300, "P2.025": 5, "P2.049": 5, "P2.091": 1000, "P2.092": 1000, "P1.037": 60, "P2.026": 300, "P2.003": 50},
    "gain": 1.25,                # P2.004 * (1 + P1.037) per step
    "params": 3,                 # changed per step, X and Y counted apart
    "inertia": 0.2,              # at the end (1 + P1.037) within this of the measured one
    "rounds": {"x": 15, "y": 15, "xy": 20, "z": 15, "a": 15},
    "trouble": 4,                # recordings with trouble per part, then it ends with the best clean values
}
# Large steps (event `lead` with "steps": "large"), on a single axis only; the common part XY keeps LEAD. The speed loop is treated as ONE knob,
# the real gain P2.004 * (1 + P1.037), and everything else follows it by the rules of the manual, so more values may change at once.
# "gain" 1.6 is what the fixed rules have always taken per round (limits.json, inertia_step). It holds while the recording before was calm
# (vibration at most "calm" * vib_pct) and the result stays below "fine" * speed_bw_target_hz of real bandwidth; else LEAD["gain"].
# P1.037 may go straight to the measured value: with P2.004 lowered in the same step the machine sees the same gain. P2.089 is outside the
# loop (it shapes the command), its limits are 2 x P2.000 and overshoot, so it may double.
LARGE = {
    "up": {"P1.037": 3.0, "P2.004": 1.6, "P2.006": 1.6, "P2.000": 1.6, "P2.089": 2.0, "P2.025": 1.6, "P2.049": 1.6, "P2.026": 1.6},
    "down": 1.6,
    "gain": 1.6,
    "params": 6,
    "fine": 0.65,
    "calm": 0.5,
    "crg": 3.3,                  # calc() only: P2.089 at most real P2.004 / this, the ratio X runs with cleanly (295 / 90, overshoot 0.5 um)
}
STEPS = ("small", "large")
LEAD_AXIS = ("P1.037", "P2.004", "P2.006", "P2.025", "P2.049", "P2.000", "P2.089")
SAME = ("P2.002", "P2.091", "P2.092")                 # the same on all drives, or the contour is distorted [5.8.3]
MODES = ("2dof", "feedforward")
FF_ONLY = ("P2.003",)                                # sessions with 2DOF were made without it and must stay as they are
FF_AXIS = ("P2.002", "P2.003", "P2.026")             # what Claude may also change on a single axis without 2DOF
PREDICT = ("lag_x", "lag_y", "overshoot_x", "overshoot_y", "vib_x", "vib_y", "error")      # ms, um, %, % of the goal


def predictable(groups):
    """What can be predicted for a session with these axes."""
    return [k for k in PREDICT if k[-2:] in ("_x", "_y") or k == "error"] if "x" in groups else [f"{k}_{g}" for k in ("lag", "overshoot", "vib") for g in groups]


def names(mode, drive="x"):
    """The parameters a session with this mode keeps track of."""
    return [p for p in PARAMS if (mode == "feedforward" or p not in FF_ONLY) and p not in ABSENT.get(drive, ())]


class StateError(ValueError):
    """An event that can't be applied. The text goes to the user."""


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
    """Number for the texts: 15.3"""
    if x is None:
        return "?"
    if not math.isfinite(x):
        return "infinite"
    s = f"{x:.{digits}f}"
    if float(s) == 0:
        s = s.lstrip("-")
    return s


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
        raise StateError(f"{name} is not one of the parameters asked for.")
    lo, hi, f, _ = PARAMS[name]
    t = str(text).strip().replace(",", ".")
    try:
        if f.startswith("hex"):
            if not t.lower().startswith("0x"):
                raise StateError(f"Please enter {name} in hexadecimal with 0x, for example {show(name, 0x1090)}.")
            v = int(t, 16)
        else:
            v = float(t)
    except StateError:
        raise
    except ValueError:
        raise StateError(f"{name}: '{text}' is not a number.") from None
    return check_value(name, v)


def check_value(name, v):
    if name not in PARAMS:
        raise StateError(f"{name} is not one of the parameters asked for.")
    lo, hi, f, _ = PARAMS[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise StateError(f"{name}: '{v}' is not a number.")
    if not lo <= v <= hi:
        raise StateError(f"{name} = {v:g} is outside the range {show(name, lo)} to {show(name, hi)}.")
    if f == "dec":
        if abs(v * 10 - round(v * 10)) > 1e-6:
            raise StateError(f"{name} has only one decimal place, the drive can't hold {v:g}.")
        return round(v * 10) / 10
    if v != int(v):
        raise StateError(f"{name} is an integer, the drive can't hold {v:g}.")
    return int(v)


def check_read(name, v):
    """A value found in a drive. The drive clears gains when it changes to manual mode, so 0 occurs below the range too."""
    return 0 if name in PARAMS and not isinstance(v, bool) and v == 0 else check_value(name, v)


def bw(kvp):
    """Speed loop bandwidth in Hz, real only while P1.037 is right [5.6]."""
    return kvp / (2 * math.pi)


# ------------------------------------------------------------------ events -> state

def check_metrics(program, m):
    """Raise StateError if a metrics dict lacks what the rules need for this program."""
    def bad(what):
        raise StateError(f"The evaluation is incomplete ({what}). Repeat the recording.")
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if not isinstance(m, dict) or m.get("program") != program:
        bad("program")
    need = SINGLE.get(program, DRIVES)
    keys = ["lag_ms", "vib_pct", "peak_torque_pct"]
    if program in SINGLE:
        keys += ["overshoot_um", "friction_pct"]
    for a in need:
        ax = (m.get("axes") or {}).get(a) or bad(f"axis {a.upper()} is missing")
        for k in keys:
            if not num(ax.get(k)):
                bad(f"{a.upper()} {k}")
        if program in SINGLE and ax.get("inertia_ok") and not num(ax.get("inertia_ratio")):
            bad(f"{a.upper()} inertia_ratio")
    if program in ("xy", "validate"):
        c = m.get("contour") or bad("contour is missing")
        if not c.get("lines") or not c.get("circles"):
            bad("lines or circles are missing")
        for ln in c["lines"]:
            if not num(ln.get("max_um")) or not num(ln.get("feed")):
                bad("line")
        for k in c["circles"]:
            if not all(num(k.get(n)) for n in ("max_um", "min_um", "feed", "quad_x_um", "quad_y_um")):
                bad("circle")


def check_goal(um, feed):
    if feed not in GOAL_FEEDS:
        raise StateError(f"A goal can only be set for a feed of {', '.join(map(str, GOAL_FEEDS))} mm/min.")
    if isinstance(um, bool) or not isinstance(um, (int, float)) or not 1 <= um <= 1000:
        raise StateError("The goal must be between 1 and 1000 µm.")


def steps_of(ev):
    """{"steps": ...} if this `init` or `lead` event chooses the size of Claude's steps. Events without it change nothing: older sessions decide as before."""
    if ev.get("steps") is None:
        return {}
    if ev["steps"] not in STEPS:
        raise StateError(f"Steps are {' or '.join(STEPS)}.")
    return {"steps": ev["steps"]}


def apply(state, ev, n):
    """state after event number n (1 = first). Doesn't change the state it gets."""
    t = ev.get("type")
    if state is None:
        if t != "init":
            raise StateError("The session doesn't begin with 'init'.")
        if ev.get("mode", "2dof") not in MODES:
            raise StateError(f"There is no mode '{ev['mode']}'.")
        if ev.get("axis") and ev["axis"] not in SOLO:
            raise StateError(f"There is no session for the axis '{ev['axis']}' alone.")
        if ev.get("axis") in ABSENT and ev.get("mode") != "feedforward":
            raise StateError(f"The drive of {NAME[ev['axis']]} has no 2DOF. The session needs the mode feedforward.")
        steps_of(ev)
        if ev.get("engine") not in ENGINES:
            raise StateError(f"This session was made with rule version {ev.get('engine')}, known are {', '.join(map(str, ENGINES))}.")
        want = ev.get("lag")
        if want is not None and (isinstance(want, bool) or not isinstance(want, (int, float)) or not 1 <= want <= 100):
            raise StateError("The wanted lag must be between 1 and 100 ms.")
        return {"lag": want, "engine": ev["engine"], "mode": ev.get("mode", "2dof"), "limits": copy.deepcopy(ev["limits"]), "goals": copy.deepcopy(ev["limits"]["goals"]),
                "params": {d: {} for d in (MEMBERS[ev["axis"]] if ev.get("axis") else DRIVES)}, "log": [{"k": "lead", "n": n, "on": True} | steps_of(ev)] if ev.get("lead") == "claude" else [], "n": n}
    s = {**state, "log": list(state["log"]), "n": n}
    log = s["log"]
    if t == "params":
        # "drives": all drives read at once over EtherCAT; otherwise typed in for one drive or for y = both sides
        raw = ev["drives"] if "drives" in ev else {ev["drive"]: ev["values"]}
        given = {}
        for d, vals in raw.items():
            if any(q not in state["params"] for q in MEMBERS.get(d, (d,))):
                raise StateError(f"There is no drive '{d}' here ({', '.join(state['params'])}).")
            vals = {k: check_read(k, v) for k, v in vals.items()}
            if other := [k for k in vals if k not in names(s["mode"])]:
                raise StateError(f"{', '.join(other)} only belongs to feed-forward sessions.")
            if other := [k for k in vals if k in ABSENT.get(d, ())]:
                raise StateError(f"{', '.join(other)} of {NAME[d]} is not used here, that drive is an ASDA-A2.")
            if not vals:
                raise StateError("No values given.")
            given.update({q: dict(vals) for q in MEMBERS.get(d, (d,))})
        s["params"] = {d: dict(v) for d, v in state["params"].items()}
        changed = any(s["params"][d].get(k) != v for d in given for k, v in given[d].items())
        for d in given:
            s["params"][d].update(given[d])
        log.append({"k": "params", "n": n, "given": given, "note": ev.get("note") or "", "changed": changed})
    elif t == "record":
        if ev["program"] not in PROGRAMS:
            raise StateError(f"Program '{ev['program']}' is unknown.")
        check_metrics(ev["program"], ev["metrics"])
        log.append({"k": "record", "n": n, "program": ev["program"], "version": ev["version"], "metrics": ev["metrics"],
                    "noise": bool(ev["noise"])})
    elif t == "abort":
        # stopped by the user (loud noise, shaking): there is no usable recording, but it counts as trouble
        if ev["program"] not in PROGRAMS or not str(ev.get("reason") or "").strip():
            raise StateError("Please give a reason for the abort.")
        log.append({"k": "record", "n": n, "program": ev["program"], "version": PROGRAM_VERSION, "noise": False,
                    "metrics": {"program": ev["program"], "axes": {}, "contour": None, "gantry": None, "notes": []},
                    "abort": ev["reason"]})
    elif t == "analysis":
        if "x" not in state["params"]:
            raise StateError("This session works without a System Analysis, that is for X only.")
        if ev["drive"] != "x":
            raise StateError("This procedure uses a System Analysis for X only. On Y1/Y2 one motor alone would work against the "
                             "other, and the manual says nothing about gantries.")
        v = ev.get("values")
        if v is None:
            if not str(ev.get("reason") or "").strip():
                raise StateError("Please give a reason for skipping.")
        else:
            for k, (lo, hi) in MARGINS.items():
                x = v.get(k)
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
                    raise StateError(f"System Analysis: {k} is missing or outside {lo} to {hi}.")
            jl = v.get("inertia")
            if jl is not None and (isinstance(jl, bool) or not isinstance(jl, (int, float)) or not 0 <= jl <= 200):
                raise StateError("The inertia from ASDA-Soft must be between 0 and 200.")
            for f, _db in v.get("peaks") or []:
                if not 1 <= f <= 5000:
                    raise StateError("System Analysis: the resonance frequency must be between 1 and 5000 Hz.")
        log.append({"k": "analysis", "n": n, "drive": ev["drive"], "values": v, "reason": ev.get("reason") or ""})
    elif t == "lead":
        if ev.get("who") not in ("claude", "rules"):
            raise StateError("Only 'claude' or 'rules' can lead.")
        log.append({"k": "lead", "n": n, "on": ev["who"] == "claude"} | steps_of(ev))
    elif t == "propose":
        if not str(ev.get("reason") or "").strip():
            raise StateError("A proposal needs a reason.")
        what = [k for k in ("set", "back", "two_dof", "done") if ev.get(k) is not None]
        if len(what) != 1:
            raise StateError("Give exactly one: values, --back, --two-dof or --done.")
        e = {"k": "propose", "n": n, "what": what[0], "reason": ev["reason"], "predict": dict(ev.get("predict") or {}), "rule": ev.get("rule")}
        if what[0] == "set":
            if not ev["set"] or any(g not in MEMBERS or MEMBERS[g][0] not in state["params"] or not c for g, c in ev["set"].items()):
                raise StateError("Values are given for x and y. y always means Y1 and Y2 together." if "x" in state["params"]
                                 else f"This session only tunes {', '.join(NAME[d] for d in state['params'])}.")
            e["set"] = {g: {p: check_value(p, v) for p, v in c.items()} for g, c in ev["set"].items()}
        else:
            e[what[0]] = ev[what[0]]
        if what[0] in ("set", "two_dof") and not e["predict"]:
            raise StateError("A proposal needs a prediction, for example --predict lag_x=14 vib_x=1.")
        for k, v in e["predict"].items():
            if k not in predictable(state["params"]) or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise StateError(f"Prediction '{k}' is not possible. Possible: {', '.join(predictable(state['params']))}, each with a number.")
        log.append(e)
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
                            + [{"name": old["name"] if old else "own goal", "um": ev["um"], "feed": ev["feed"]}],
                            key=lambda g: g["feed"])
        log.append({"k": "goal", "n": n, "goals": s["goals"]})
    elif t == "void":
        i = next((i for i, e in enumerate(log) if e["n"] == ev["index"]), None)
        if i is None or log[i]["k"] != "record":
            raise StateError(f"Event {ev['index']} is not a valid recording. Only recordings can be voided; "
                             "parameters are corrected by entering them again.")
        if not str(ev.get("reason") or "").strip():
            raise StateError("Please give a reason.")
        if any(e["k"] == "params" and e["changed"] for e in log[i:]):
            raise StateError(f"Values that build on recording {ev['index']} have been changed since. "
                             "It stays valid. If it really was wrong: begin a new session with the present values.")
        del log[i]
    else:
        raise StateError(f"Unknown event '{t}'.")
    return s


def _last_record(log):
    for i in range(len(log) - 1, -1, -1):
        if log[i]["k"] == "record":
            return i
        if log[i]["k"] == "params" and log[i]["changed"]:
            break
    raise StateError("There is no recording with the present values that this observation could belong to.")


def fold(events):
    state = None
    for n, ev in enumerate(events, 1):
        state = apply(state, ev, n)
    if state is None:
        raise StateError("The session is empty.")
    return state


def admissible(state, ev):
    """Why this event must not be added now, or None."""
    try:
        apply(state, ev, state["n"] + 1)
    except StateError as e:
        return str(e)
    step, t = decide(state), ev["type"]
    if t in ("record", "abort"):
        if step["kind"] != "RECORD":
            return f"No recording is due now, but: {step['title']}."
        if step["record"] != ev["program"]:
            return f"A recording of program '{step['record']}' is expected, this one is of '{ev['program']}'."
        if t == "record" and ev["version"] != PROGRAM_VERSION:
            return (f"The recording was made with program version {ev['version']}, the valid one is {PROGRAM_VERSION}. "
                    "Please load the current program and record again.")
    elif t == "approve":
        g = step.get("gate")
        if not g:
            return f"No decision is open. Next step: {step['title']}."
        if g["name"] != ev["gate"] or ev["choice"] not in g["choices"]:
            return f"The open decision is '{g['name']}' with the choices: {', '.join(g['choices'])}."
    elif t == "propose":
        if step["kind"] != "PROPOSE":
            return f"No proposal is due now, but: {step['title']}."
        bad = check_proposal(step["lead"], ev)
        if bad:
            return "Refused, nothing was entered. " + " ".join(bad)
    elif t == "lead" and step["kind"] in ("SET", "WAIT"):
        return f"Finish the open step first: {step['title']}."
    elif t == "lead" and ev["who"] == "claude" and step["stage"] in ("POSITION", "MATCH", "RESPONSE", "CHECK", "FRICTION", "FF", "VALIDATE"):
        return "The common part XY already runs with the fixed rules. Claude can only take over at the start of a part."
    elif t == "analysis" and step["kind"] in ("READ", "SET", "WAIT"):
        return f"Finish the open step first: {step['title']}."
    elif t == "goal" and step["kind"] in ("SET", "WAIT"):
        return "Finish the open step first, then change the goal."
    return None


# ------------------------------------------------------------------ Claude's proposals

def broken_rules(v, two_dof):
    """{rule: (how far beyond, text)} of what these values of one group break. Rules of the manual that don't depend on a single step."""
    b, out = bw(v["P2.004"]), {}

    def check(rule, value, limit, text):
        if value > limit + 1e-9:
            out[rule] = value / limit, text
    check("kpp", v["P2.000"], max(1, v["P2.004"] / 4), f"P2.000 may be at most P2.004 / 4 = {down(v['P2.004'] / 4)} [5.6].")
    if two_dof:
        check("crg", v["P2.089"], 2 * v["P2.000"], f"P2.089 may be at most 2 × P2.000 = {2 * v['P2.000']}.")
    check("kvi", v["P2.006"], max(1, 1.5 * b), f"P2.006 may be at most 1.5 × bandwidth = {down(1.5 * b)} [5.6].")
    for p in ("P2.025", "P2.049"):
        check(p, v[p], max(0.1, 1000 / (6 * b)), f"{p} may be at most 1000 / (6 × bandwidth) = {de(down(1000 / (6 * b), 0.1))} [5.6].")
    return out


def check_proposal(lead, ev):
    """Why this proposal is refused, [] = allowed. lead = step["lead"]: everything needed is in there."""
    if ev.get("done"):
        return list(lead["open"])
    if ev.get("back") is not None:
        return [] if ev["back"] in lead["proven"] else [f"Going back is only possible to a clean recording of this part: {', '.join(map(str, lead['proven'])) or 'none'}."]
    if ev.get("two_dof") is not None:
        if "P2.003" in next(iter(lead["base"].values())):
            return ["This session tunes without 2DOF. 2DOF has a session of its own, write_params.py set switches between them."]
        if lead["part"] != "xy":
            return ["2DOF can only be switched in the common part XY."]
        if bool(ev["two_dof"]) == lead["two_dof"]:
            return ["2DOF is already set like that."]
        return [] if lead["base"]["x"]["P2.000"] == lead["base"]["y"]["P2.000"] else ["P2.000 must be equal on all axes before that [5.8.3]."]
    c = lead.get("steps") or LEAD
    bad, new = [], {g: {**lead["base"][g], **ev["set"].get(g, {})} for g in lead["base"]}
    changed = {(g, p) for g, c in ev["set"].items() for p, v in c.items() if v != lead["base"][g][p]}
    if not changed:
        return ["Nothing would change."]
    for g, p in sorted(changed):
        r = lead["range"].get(g, {}).get(p)
        if r is None:
            bad.append(f"{p} of {NAME[g]} is not released in this part.")
        elif not r[0] <= new[g][p] <= r[1]:
            bad.append(f"{NAME[g]} {p} = {show(p, new[g][p])}: in this step only {show(p, r[0])} to {show(p, r[1])}.")
    if len({p if p in SAME else (g, "filter" if p in ("P2.025", "P2.049") else p) for g, p in changed}) > c["params"]:
        bad.append(f"At most {c['params']} parameters per step, otherwise nobody can tell what had the effect.")
    for g in new:
        old = lead["base"][g]
        gain = new[g]["P2.004"] * (1 + new[g]["P1.037"]) / (old["P2.004"] * (1 + old["P1.037"]))
        if gain > c["gain"] * (1 + 1e-9):
            bad.append(f"{NAME[g]}: P2.004 × (1 + P1.037) rises by {de(100 * gain - 100, 0)} %, allowed are {de(100 * c['gain'] - 100, 0)} %.")
        if gain > 1 and new[g]["P2.004"] * (1 + new[g]["P1.037"]) > lead["gain_max"][g]:
            bad.append(f"{NAME[g]}: according to the measurements so far, P2.004 × (1 + P1.037) may be at most {de(lead['gain_max'][g], 0)}.")
        if lead.get("steps"):      # judge the old values at the new inertia value: (P1.037, P2.004) with the same product are the same loop
            old = {**old, "P2.004": old["P2.004"] * (1 + old["P1.037"]) / (1 + new[g]["P1.037"])}
        had = broken_rules(old, lead["two_dof"])
        bad += [f"{NAME[g]}: {text}" for rule, (far, text) in broken_rules(new[g], lead["two_dof"]).items() if far > had.get(rule, (1, ""))[0] + 1e-9]
    for g, m in (lead.get("inner") or {}).items():       # from the inside out: speed loop, then position loop, then command response
        old, n = lead["base"][g], new[g]
        if (n["P2.000"] > old["P2.000"] or n.get("P2.089", 0) > old.get("P2.089", 0)) and m is not None and abs(n["P1.037"] - m) > LEAD["inertia"] * (1 + m):
            bad.append(f"{NAME[g]}: the speed loop comes first. P1.037 = {show('P1.037', n['P1.037'])} is too far from the measured inertia {de(m)}; "
                       "until it fits, P2.000 and P2.089 are not raised [5.6.2, 5.7.5.1].")
        if n.get("P2.089", 0) > old.get("P2.089", 0) and n["P2.000"] > n["P2.004"] / 4 + 1e-9:
            bad.append(f"{NAME[g]}: the position loop comes before the command response. P2.000 = {n['P2.000']} is more than P2.004 / 4 = "
                       f"{down(n['P2.004'] / 4)}; until that fits, P2.089 is not raised [5.6].")
    if len(new) == 2:
        bad += [f"{p} must be equal on all axes [5.8.3]." for p in SAME + (() if lead["two_dof"] else ("P2.000", *FF_ONLY)) if new["x"].get(p) != new["y"].get(p)]
    if new in lead["failed"]:
        bad.append("Exactly these values have already caused trouble.")
    return bad


# ------------------------------------------------------------------ judging a recording

def trouble(m, noise, lim, over=None):
    """Reasons why this recording is not acceptable, [] = clean. over = overshoot allowed per axis where the machine
    was already above the limit before anything was changed."""
    out = ["whistling or humming heard"] if noise else []
    for a in (*DRIVES, *SOLO):
        ax = (m.get("axes") or {}).get(a)
        if not ax:
            continue
        v = ax.get("vib_pct")
        if v is not None and v > lim["vib_pct"]:
            hz = f" at {de(ax['vib_hz'], 0)} Hz" if ax.get("vib_hz") else ""
            out.append(f"{NAME[a]}: vibration {de(v)} %{hz} (limit {de(lim['vib_pct'])} %)")
        v = ax.get("overshoot_um")
        top = max(lim["overshoot_um"], (over or {}).get(a, 0))
        if v is not None and v > top:
            out.append(f"{NAME[a]}: overshoot {de(v)} {UM.get(a, 'µm')} (limit {de(top, 0)} {UM.get(a, 'µm')})")
        v = ax.get("peak_torque_pct")
        if v is not None and v > lim["peak_torque_pct"]:
            out.append(f"{NAME[a]}: peak torque {de(v, 0)} % (limit {de(lim['peak_torque_pct'], 0)} %)")
    return out


def goal_for(feed, goals):
    """The goal with the smallest feed that is not below this feed, None = information only."""
    g = [g for g in goals if g["feed"] >= feed * 0.99]
    return min(g, key=lambda g: g["feed"]) if g else None


def contour_items(m):
    """[{seg, place, what, feed, um}] with the largest deviation of each line and circle."""
    c = m.get("contour") or {}
    out = [{"seg": ln["seg"], "place": ln.get("place"), "feed": ln["feed"], "um": abs(ln["max_um"]),
            "what": f"Line {de(ln.get('angle'), 0)}° F{de(ln['feed'], 0)}"} for ln in c.get("lines", [])]
    return out + [{"seg": k["seg"], "place": k.get("place"), "feed": k["feed"], "um": max(abs(k["max_um"]), abs(k["min_um"])),
                   "what": f"Circle R{de(k.get('radius'), 0)} F{de(k['feed'], 0)} {k.get('dir', '')}".strip()}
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
    v = [m["axes"][d]["lag_ms"] for d in MEMBERS[group]]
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
        self.v2 = state["engine"] >= 2
        self.drives = tuple(state["params"])
        self.groups = {g: on for g, on in MEMBERS.items() if on[0] in self.drives}
        self.solo = self.drives[0] if self.drives[0] in SOLO else None        # a session for this axis alone
        self.target = state["lag"]
        self.ff = state["mode"] == "feedforward"
        self.names = names(state["mode"], self.drives[0])
        self.goals = self.L["goals"]             # later goals come from the log, at the place where they were set
        self.log, self.i = state["log"], 0
        self.cur = {d: dict(ABSENT.get(d, {})) for d in self.drives}
        self.given = {d: set() for d in self.drives}
        self.caps = {g: {} for g in self.groups}           # values that caused trouble; survive a restart
        self.timeline = []
        self.jl_noted = self.squared = self.bearing = self.lead = self.large = False
        self.verdicts = []                       # what Claude predicted and what came out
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
            raise Pending(step() if callable(step) else step)
        self.i += 1
        e = self.log[self.i - 1]
        if e["k"] == "approve" and e["gate"] == "bearing":
            self.bearing = True
        if e["k"] == "approve" and e["gate"] == "squared":      # stays true when an older recording is voided later
            self.squared = True
        if e["k"] == "lead":
            self.lead = e["on"]
            self.note("From here on Claude chooses the values." if self.lead else "From here on the fixed rules choose the values.")
            if "steps" in e:
                self.large = e["steps"] == "large"
                self.note("On a single axis Claude may take large steps: the speed loop as one knob, P1.037 straight to the measured value."
                          if self.large else "Claude takes small steps again.")
        if e["k"] == "analysis":
            self.ana = {"loop": self.loop(), "v": e["values"], "gain": self.v("x", "P2.004") * (1 + self.v("x", "P1.037"))}
            self.timeline.append({"type": "analysis", "stage": "LEAD" if callable(step) else step["stage"], "n": e["n"], "drive": e["drive"], "values": e["values"],
                                  "text": e["reason"]})
        return e

    def absorb(self, e):
        for d, vals in e["given"].items():
            self.cur[d].update(vals)
            self.given[d].update(vals)

    def goal(self, e):
        self.goals, self.goal_flag = e["goals"], True
        self.note("Goal changed: " + ", ".join(f"{de(g['um'], 0)} µm up to F{g['feed']}" for g in self.goals))

    def note(self, text, stage=""):
        self.timeline.append({"type": "note", "stage": stage, "text": text})

    @staticmethod
    def listing(rows):
        return "; ".join(f"{NAME[d]} {p}: {show(p, have)} in the drive, planned {show(p, want)}" for d, p, have, want in rows)

    def wait_values(self, stage, rows):
        return make_step(stage, "WAIT", "Entered values differ from the proposal",
                         self.listing(rows) + ". Either enter the planned value in the drive and read again with "
                         "'guide/tune.py read', or confirm the deviation with 'guide/tune.py read --note \"reason\"'. The measurement then begins again with the "
                         "new values.", checks=["Leave the machine off until the values are right."])

    def read(self, stage, title, reason, names, drives=None):
        """Ask until every one of these parameters has been read back since the last change."""
        while True:
            missing = {d: [p for p in names if p not in self.given[d] and p not in ABSENT.get(d, ())] for d in drives or self.drives}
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
        self.given = {d: set() for d in self.drives}
        full = {d: {p: [old[d][p], v] for p, v in c.items()} for d, c in changes.items()}
        while True:
            left = {d: {p: v for p, v in c.items() if self.cur[d][p] == v[0]} for d, c in full.items()}
            left = {d: c for d, c in left.items() if c}
            rows = [(d, p, self.cur[d][p], v[1]) for d, c in full.items() for p, v in c.items() if self.cur[d][p] not in v]
            rows += [(d, p, v, old[d][p]) for d in self.drives for p, v in self.cur[d].items()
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
                        for d in self.drives for p in self.cur[d] if p not in loose or p in full.get(d, {})):
                    self.timeline.append({"type": "restart", "stage": stage, "text": e["note"]})
                    raise Restart
            elif e["k"] == "goal":
                self.goal(e)
        self.timeline.append({"type": "set", "stage": stage, "title": title, "reason": reason, "set": full})
        return True

    def idle(self, step, safe=False):
        """Wait at a point where no value may change. Returns the next record or approval.
        safe = nothing is half done here, so a new goal may restart the contour part. step may be a function: made when it is needed."""
        base, stage = snap(self.cur), "LEAD" if callable(step) else step["stage"]
        while True:
            rows = [(d, p, v, base[d][p]) for d in self.drives for p, v in self.cur[d].items() if v != base[d][p]]
            if safe and self.in_contour and self.goal_flag and not rows:
                raise GoalChanged
            e = self.pull(self.wait_values(stage, rows) if rows else step)
            if e["k"] == "params":
                self.absorb(e)
                if e["note"] and self.cur != base:
                    self.timeline.append({"type": "restart", "stage": stage, "text": e["note"]})
                    raise Restart
            elif e["k"] == "goal":
                self.goal(e)
            elif not rows:
                return e

    # ---- requests

    def no_zeros(self, stage):
        while rows := [f"{NAME[d]} {p}" for d in self.drives for p in NEVER_ZERO if self.cur[d][p] == 0]:
            e = self.pull(make_step(stage, "STOP", "Stop: a gain is 0", ", ".join(rows) + ". The axis doesn't hold its position like this.",
                                    checks=["Leave the machine OFF.", "Switch the control cabinet off and on: the drives then load their saved values. "
                                            "Then: guide/tune.py read"]))
            if e["k"] == "params":
                self.absorb(e)
            elif e["k"] == "goal":
                self.goal(e)

    def record(self, stage, program, title, reason, safe=False):
        self.no_zeros(stage)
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
                    raise Pending(make_step(stage, "WAIT", "Recording of another program version",
                                            f"Recording {e['n']} was made with program version {e['version']}, the valid one is {PROGRAM_VERSION}. "
                                            f"Please void it with 'guide/tune.py void {e['n']} --reason \"...\"' and record again."))
                if e["program"] != program:
                    self.pool.append(e)
                    continue
            bad = [f"Run aborted: {e['abort']}"] if e.get("abort") else []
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
            return {d: math.inf for d in self.drives}
        seen = [r["m"]["axes"] for r in self.recs if r["program"] == program and not r["trouble"]]
        return {d: (max if self.v2 else min)(a[d]["overshoot_um"] for a in seen) + self.L["repeat_contour_um"] for d in self.drives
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
            r = self.record(stage, program, title + (f" ({k} of {count})" if count > 1 else ""), reason, safe=True)
            if r["trouble"]:
                self.stop_trouble(stage, r)
        return self.clean(program)[-count:]

    def stop(self, stage, title, reason, checks=()):
        while True:
            self.idle(make_step(stage, "STOP", title, reason, checks=checks))

    def stop_trouble(self, stage, r, taken_back=False):
        self.stop(stage, "Stop: the trouble remains although the change was taken back" if taken_back else "Stop: trouble without a change before it",
                  "; ".join(r["trouble"]) + f" (recording {r['n']}). " + (
                      "The last change has already been taken back, so it wasn't the cause. " if taken_back else
                      "Nothing was changed before it that could be taken back. ") + "The cause is in the mechanics or a missing notch filter and can't be solved with the gains.",
                  ["Check couplings, belts, spindle bearings, guides and screws.",
                   f"Then: 'guide/tune.py void {r['n']} --reason \"...\"' and repeat the same recording.",
                   "If you set a notch filter yourself: 'guide/tune.py read --note \"...\"' afterwards, the measurement then begins again."])

    # ---- System Analysis of ASDA-Soft, X only

    def loop(self):
        return {p: self.cur["x"].get(p) for p in LOOP}

    def analysis(self, stage, reason):
        """The margins of the present speed loop, None if the user skipped it. Asks only if the loop has changed since the last one."""
        while not self.ana or self.ana["loop"] != self.loop():
            self.idle(make_step(stage, "ANALYSIS", "System Analysis of X, please as a screenshot", reason))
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
            v = self.analysis(s, "The speed loop of X has changed. The analysis shows how far it is from instability; "
                                 "no recording from LinuxCNC can show that.")
            if not v or (v["gm"] >= L["gain_margin_db"] - 0.5 and v["pm"] >= L["phase_margin_deg"]):
                return
            why = (f"Gain margin {de(v['gm'])} dB (at least {de(L['gain_margin_db'], 0)}), phase margin {de(v['pm'], 0)}° "
                   f"(at least {de(L['phase_margin_deg'], 0)}).")
            if k == 3:
                break
            kvp = self.v("x", "P2.004")
            new = max(1, down(kvp * min(0.8, 10 ** ((v["gm"] - L["gain_margin_db"]) / 20))))
            self.cap("x", "gain", kvp * (1 + self.v("x", "P1.037")))
            if self.try_change(s, f"X: P2.004 = {new} for more margin", why, self.both("x", self.legal("x", {
                    "P2.004": new, "P2.006": max(1, min(self.v("x", "P2.006"), half_up(bw(new))))})), "x") is None:
                break
        self.stop(s, "Stop: X has too little margin", why + " A lower gain didn't help.",
                  ["Look at the resonance peak in the System Analysis: a notch filter is probably missing there.",
                   "If you set it: 'guide/tune.py read --note \"...\"' afterwards, the measurement then begins again."])

    def gate(self, stage, name, choices, title, reason, checks=()):
        while True:
            e = self.idle(make_step(stage, "GATE", title, reason, checks=checks, gate={"name": name, "choices": choices}), safe=True)
            if e["k"] == "approve" and e["gate"] == name and e["choice"] in choices:
                self.note(f"Decision '{name}': {e['choice']}", stage)
                return e["choice"]

    def try_change(self, stage, title, reason, changes, program, on_trouble=None, restore=None):
        """Change, record, and take it back if the recording shows trouble. Returns the recording or None (taken back)."""
        old = snap(self.cur)
        if not self.set(stage, title, reason, changes, then=program):
            return self.ensure(stage, program, 1, "Recording", "There is no recording with the present values yet.")[-1]
        r = self.record(stage, program, "Record the effect of the change", f"Last change: {title}.")
        if not r["trouble"]:
            return r
        if on_trouble:
            on_trouble()
        why = "; ".join(r["trouble"]) + f" (recording {r['n']})."
        if restore:                                          # further back than the old values
            t, why2, back = restore()
        else:
            t, why2 = "Take the change back", ("The last values without trouble apply again; the rejected value isn't "
                                                "proposed again.")
            back = {d: {p: old[d][p] for p in self.names if self.cur[d][p] != old[d][p]} for d in self.drives}
        self.set(stage, t, why + " " + why2, back, then=program)
        r = self.record(stage, program, "Check after taking back", "Checks whether the trouble is gone.")
        if r["trouble"]:
            self.stop_trouble(stage, r, taken_back=True)
        return None

    # ---- helpers on values

    def v(self, group, p):
        return self.cur[self.groups[group][0]][p]

    def both(self, group, vals):
        return {d: dict(vals) for d in self.groups[group]}

    def everywhere(self, vals):
        return {d: dict(vals) for d in self.drives}

    def auto(self):
        """Parameters the drives calculate themselves in the present mode."""
        modes = {self.cur[d]["P2.032"] for d in self.drives}
        return () if modes == {0} else AUTO + (("P2.089",) if modes - {0, 3} or self.ff else ())      # mode 3 without 2DOF works like mode 2

    def two_dof(self):
        return bool(self.cur[self.drives[0]]["P2.094"] & TWO_DOF)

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
        self.read("SETUP", f"Read the parameters of {NAME[self.solo]}" if self.solo else "Read the parameters of all three drives",
                  "Without the present values nothing can be compared or taken back. Please enter them exactly as they are in "
                  "the drive.", self.names)
        if self.solo == "a":
            self.gate("SETUP", "compared", ["done"], "Compare the values of A with ASDA-Soft, chuck free",
                      "Reading the ASDA-A2 over EtherCAT was never tried on the real drive. With a wrong scale every later value would be wrong too. After this answer "
                      "Claude starts LinuxCNC and A by itself, as long as X, Y and Z are locked in tune-a.ini.",
                      [", ".join(f"{p} = {show(p, self.cur['a'][p])}" for p in ("P1.037", "P2.000", "P2.002", "P2.004", "P2.006", "P2.025")) + ": the same in ASDA-Soft?",
                       "No workpiece in the chuck, jaws closed, everything free to turn, tool well clear. It has to stay like that until the tuning of A is finished: A then turns without a further question.",
                       "done: the values are the same and the chuck is free."])
        while True:
            try:
                self.setup()
                for g in self.groups:                 # X alone, then Y1 + Y2, then both together
                    if g == "y":
                        self.square_gantry()
                    if g == "z":
                        self.check_bearing()
                    self.baseline(g)
                    if g == "x":
                        self.analysis("BASELINE", "Initial state of the speed loop: margins and resonances. They show how far P2.004 "
                                                  "may rise without a new analysis after every step.")
                    self.manual(g)
                    if self.lead:
                        self.lead_axis(g)
                    if not self.lead:            # may have been handed over in between
                        self.inertia(g)
                        self.speed(g)
                    if g == "x":
                        self.margins()
                if self.solo:
                    self.finish_solo(self.solo)
                if self.ff:
                    self.level()
                self.baseline("xy")
                if not self.lead:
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
        odd = [d for d in self.drives if self.cur[d]["P2.032"] not in ((0,) if d in ABSENT else (0, 2, 3))]
        if odd:
            self.set(s, "Gain adjustment mode to 0 (manual)", "In this mode the drive changes inertia or gains by itself "
                     "while we measure. Two recordings would then not be comparable.",
                     self.everywhere({"P2.032": 0}), loose=AUTO + ("P1.037", "P2.089"))
            self.read(s, "Read the gains again", "The drive may have changed values with the mode.",
                      AUTO + ("P1.037", "P2.089"))
        if not self.auto():
            self.no_auto_notch(s)
        for _ in range(4):
            diff = [p for p in self.names if self.cur["y1"][p] != self.cur["y2"][p]] if not self.solo else []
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
            self.set(s, "Set Y1 and Y2 to the same values", "Both sides of the gantry are connected mechanically. Different values "
                     "make them work against each other. For gains the lower value applies.",
                     {"y1": new, "y2": new}, loose=loose if auto or "P2.032" in new else ())
            if auto or "P2.032" in new:
                self.read(s, "Read Y1 and Y2 again", "The drive may have calculated other values after that.", AUTO,
                          ("y1", "y2"))
        else:
            self.stop(s, "Stop: Y1 and Y2 can't be made equal", "After four attempts there are still different values in the "
                      "drives.", ["Check that both drives have the same type and the same firmware."])
        if not self.auto():                       # the mode may have changed just now
            self.no_auto_notch(s)
        auto = self.auto()
        self.set(s, "P3.018 digit B to 0", "Only then 0x60F4 shows the whole following error against the command (manual 7-86). "
                 "Digit B is the third of the eight hex digits from the left.",
                 {d: {"P3.018": self.cur[d]["P3.018"] & ~(15 << 20)} for d in self.drives}, loose=auto)
        if self.ff:
            self.no_2dof(s)
        elif self.set(s, "P2.094 bit 12 = 1 (2DOF on)", "Contouring needs the same setting on all axes [5.8.3]; "
                    "the procedure begins with 2DOF.", {d: {"P2.094": self.cur[d]["P2.094"] | TWO_DOF}
                     | ({"P2.089": max(1, min(self.cur[d]["P2.089"], self.cur[d]["P2.000"]))}      # had no effect until now
                        if self.cur[d]["P2.032"] in (0, 3) and not self.cur[d]["P2.094"] & TWO_DOF else {}) for d in self.drives},
                    loose=auto) and auto:
            self.read(s, "Read the gains again", "With 2DOF the drive may have calculated other values.", AUTO)
        for p in ("P1.008", "P1.036", "P1.068", "P2.002", "P2.091", "P2.092") + (FF_ONLY if self.ff else ()):
            v = [self.cur[d][p] for d in self.drives]
            if p in ("P1.008", "P1.036", "P1.068") and min(v) > 0:
                self.note(f"{p} is not 0 on any axis. This command filter costs accuracy; the procedure leaves it as it is.", s)
            self.set(s, f"{p} equal on all axes", "For contours, filters and feed-forward must be equal on all axes, otherwise "
                     "the contour is distorted [5.8.3].",
                     self.everywhere({p: v[0] if len(set(v)) == 1 else 1000 if p in ("P2.091", "P2.092") else min(v)}), loose=auto)
        self.set(s, "P2.053 to 0", "An integral in the position loop causes overshoot and hides the following error.",
                 self.everywhere({"P2.053": 0}), loose=auto)

    def no_2dof(self, s):
        """Feed-forward sessions: 2DOF off on all drives before the baseline, P2.002 starts at 0 and is raised in steps."""
        loose = AUTO + ("P2.089",) if any(self.cur[d]["P2.032"] for d in self.drives) else ()
        if self.set(s, "P2.094 bit 12 = 0 (2DOF off)", "This session tunes with feed-forward instead of 2DOF. Both together are not possible: with 2DOF, P2.002 has no "
                    "effect. Feed-forward begins at 0 and only rises once the loops are right. Without 2DOF, P2.026 is active again.",
                    {d: {"P2.094": self.cur[d]["P2.094"] & ~TWO_DOF, "P2.026": self.cur[d]["P2.006"], "P2.007": 0, "P2.002": 0}
                     if self.cur[d]["P2.094"] & TWO_DOF else {} for d in self.drives}, loose=loose) and loose:
            self.read(s, "Read the gains again", "Without 2DOF the drive may have calculated other values.", loose)

    def level(self):
        """Feed-forward sessions, before the first run of X and Y together: without 2DOF these must be the same everywhere [5.8.3]."""
        v = {p: [self.cur[d][p] for d in self.drives] for p in ("P2.000", "P2.002", "P2.003")}
        self.set("POSITION", "Position gain and feed-forward equal on all axes", "Without 2DOF, P2.000, P2.002 and P2.003 must be equal on all axes for contours, "
                 "otherwise the contour is distorted [5.8.3]. The slower axis decides.",
                 self.everywhere({"P2.000": min(v["P2.000"]), "P2.002": min(v["P2.002"]), "P2.003": max(v["P2.003"])}))

    def no_auto_notch(self, s):
        """P2.047 digit X = 0: otherwise each drive looks for resonances and changes its own notch filters [p. 7-58]."""
        notch = tuple(p for pair in NOTCHES for p in pair)
        if self.set(s, "P2.047 last digit to 0", "Otherwise each drive looks for resonances and changes its notch filters by itself "
                    "while we measure. Filters it has already found are kept (manual 7-58).",
                    {d: {"P2.047": self.cur[d]["P2.047"] & ~15} for d in self.drives}, loose=notch):
            self.read(s, "Read the notch filters again", "When this is switched off, the drive stores the filters it has found.", notch)

    def same(self, stage, a, b):
        """STOP if two runs with the same values disagree."""
        out, L = [], self.L
        for d in self.drives:
            if a["m"]["axes"].get(d) and b["m"]["axes"].get(d):
                x, y = a["m"]["axes"][d]["lag_ms"], b["m"]["axes"][d]["lag_ms"]
                if abs(x - y) > L["repeat_lag_ms"]:
                    out.append(f"lag of {NAME[d]} {de(x, 2)} and {de(y, 2)} ms (allowed difference {de(L['repeat_lag_ms'], 2)} ms)")
        one = {i["seg"]: i for i in contour_items(a["m"])}
        for i in contour_items(b["m"]):
            j = one.get(i["seg"])
            # an untuned machine is off by several 100 um: there a fixed limit in um would only measure friction noise
            ok = max(L["repeat_contour_um"], L["min_gain_percent"] / 100 * max(i["um"], j["um"])) if j else math.inf
            if j and abs(i["um"] - j["um"]) > ok:
                out.append(f"{i['what']} (segment {i['seg']}) {de(j['um'])} and {de(i['um'])} µm (allowed difference {de(ok)} µm)")
        if out:
            self.stop(stage, "Stop: two equal recordings don't match",
                      f"Recordings {a['n']} and {b['n']}: " + "; ".join(out[:4]) + (f"; and {len(out) - 4} more" if len(out) > 4 else "")
                      + ". So it is impossible to tell whether a change has an effect.",
                      ["Check for loose parts, play, lubrication, cable drag and temperature.",
                       f"Then void the wrong one of the two ('guide/tune.py void {a['n']} --reason \"...\"' or the same with {b['n']}) and record again."])

    def square_gantry(self):
        """Before the first Y run. Asked once: a restart of the tuning doesn't bend the gantry."""
        if not self.squared:
            self.gate("SQUARE", "squared", ["done"], "Square the gantry before Y moves",
                      "If the gantry isn't square, Y1 and Y2 push against each other. Every Y recording then includes this force. The home positions must be right "
                      "before Y is tuned.",
                      ["Set the home positions of Y1 and Y2 (HOME_OFFSET) by hand and check them once against the reference square.",
                       "Change HOME_OFFSET in grootec.ini (JOINT_1 and JOINT_2), then python3 tuning/gen.py: this carries the values over to tune-xy.ini. Enter the same values in grootec-axes.ini.",
                       "done: the gantry is square and checked."])
            self.squared = True

    def check_bearing(self):
        """Before the first Z run. Asked once. X and Y2 had loose fixed bearings, and what was tuned with one has to be tuned again."""
        if not self.bearing:
            self.gate("BEARING", "bearing", ["done"], "Check the fixed bearing of Z before Z moves",
                      "X and Y2 had loose fixed bearings. With a loose one Z has play, and values tuned like that don't fit any more once it is tight. "
                      "The weight of the spindle hangs on this bearing, and the brake sits on the motor: it holds the screw from turning, not a loose bearing.",
                      ["First support the spindle from below (a block of wood on the table), so that it rests there. Then switch the machine and the control cabinet off.",
                       "Check the fixed bearing of the Z screw and its lock nut, tighten if needed. Then the screws of the nut bracket.",
                       "Take the support away before the machine moves again.",
                       "done: the fixed bearing of Z is tight and the support is gone."])
            self.bearing = True

    def baseline(self, p):
        a, b = self.ensure("BASELINE", p, 2, f"Initial state, program {p}",
                           "The program runs twice without a change. This shows the present state and how well the measurement "
                           "repeats.")
        self.same("BASELINE", a, b)

    def manual(self, g):
        s, on = "MANUAL", self.groups[g]
        modes = {d: self.cur[d]["P2.032"] for d in on}
        if not any(modes.values()):
            return
        base = [r["m"] for r in self.recs if r["program"] == g][-2:]
        # Beyond what the manual lists, the A3 of this machine clears further values. P2.031 has no effect in mode 0 and can't be written there.
        names = tuple(p for p in self.names if p not in ("P2.032", "P2.047", "P2.031") + NOT_WRITABLE)
        old = {d: {p: self.cur[d][p] for p in names} for d in on}
        level = {d: {"P2.031": self.cur[d]["P2.031"]} for d in on}
        self.set(s, f"{NAME[g]}: gain adjustment mode to 0 (manual)", "In the present mode the drive calculates the gains itself. For deliberate "
                 "single changes they have to be fixed values. " + ("2DOF stays off." if self.ff else "2DOF stays on [5.7.5.3].") + " P2.047 to 0, so that the "
                 "drive doesn't change its notch filters by itself.",
                 {d: {"P2.032": 0, "P2.047": self.cur[d]["P2.047"] & ~15} for d in on}, loose=names + ("P2.031",))
        self.read(s, "Read the gains again", "Checks whether the drive changed values with the mode.", names,
                  [d for d in on if modes[d]])
        self.set(s, "Set the gains back to the old values", "The change of mode altered values or set them to 0. With the old "
                 "values the behaviour stays the same.", old)
        for p in ("P2.047",) + tuple(p for pair in NOTCHES for p in pair):
            if g == "y" and self.cur["y1"][p] != self.cur["y2"][p]:
                self.set(s, f"{p} equal on Y1 and Y2", "Both sides of the gantry must have the same settings.",
                         {"y2": {p: self.cur["y1"][p]}})
        r = self.record(s, g, "Check after the change of mode", "The machine must behave exactly as before.")
        if r["trouble"]:
            self.set(s, "Set the gain adjustment mode back", "; ".join(r["trouble"]) + f" (recording {r['n']}).",
                     {d: {"P2.032": m} for d, m in modes.items()}, loose=names + ("P2.031",))
            self.set(s, "Set the remaining values back", "The change of mode had altered them. The drive calculates the gains itself again.",
                     {d: {p: v for p, v in old[d].items() if p not in AUTO} | level[d] for d in on}, loose=AUTO)
            self.stop(s, "Stop: manual mode doesn't run cleanly", "With the same gains, manual mode shows: "
                      + "; ".join(r["trouble"]) + ". The old mode is set again.",
                      ["Compare all values in the drive with the saved parameter file."])
        for d in on:
            was, now = sum(m["axes"][d]["lag_ms"] for m in base) / len(base), r["m"]["axes"][d]["lag_ms"]
            if abs(now - was) > self.L["mode_change_lag_dev"] * abs(was):
                self.stop(s, "Stop: behaviour differs after the change of mode",
                          f"Lag of {NAME[d]} before {de(was, 2)} ms, now {de(now, 2)} ms (allowed difference {de(100 * self.L['mode_change_lag_dev'], 0)} %). "
                          "So the drive works with other values than it shows.",
                          ["Read all gains in the drives once more and compare.",
                           "If the drive holds something else than was entered: correct it with 'guide/tune.py read --note \"misread\"'."])

    def inertia(self, g):
        s, L, failed = "INERTIA", self.L, 0
        for _ in range(16):
            ax = [self.last(g)["m"]["axes"][d] for d in self.groups[g]]
            if not all(a.get("inertia_ok") for a in ax):
                self.note(f"{NAME[g]}: inertia can't be measured reliably, P1.037 stays at {show('P1.037', self.v(g, 'P1.037'))}.", s)
                return
            m, cur, kvp = sum(a["inertia_ratio"] for a in ax) / len(ax), self.v(g, "P1.037"), self.v(g, "P2.004")
            jl = (self.ana or {}).get("v") and self.ana["v"].get("inertia") if g == "x" else None
            if jl is not None and not self.jl_noted:
                self.jl_noted, off = True, abs(jl - m) / (1 + m)
                self.note(f"X: inertia from ASDA-Soft {de(jl)}, from the recording {de(m)}. " + (
                    "Both fit together." if off <= L["inertia_check_dev"] else
                    f"That is a difference of {de(100 * off, 0)} %. The recording counts; check the belt tension and the clamping of the pulleys."), s)
            goal = min(max(half_up(m * 10) / 10, 0), PARAMS["P1.037"][1])
            if abs(m - cur) <= L["inertia_dev"] * (1 + cur) or goal == cur:
                return
            if failed == 2:
                self.note(f"{NAME[g]}: P1.037 = {show('P1.037', cur)} stays although {de(m)} was measured: every change caused "
                          "trouble.", s)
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
                more = " P2.004 falls in the same step, so that the effective gain doesn't jump past the target."
            r = self.try_change(
                s, f"{NAME[g]}: inertia ratio P1.037 = {show('P1.037', new)}",
                f"Measured {de(m)}, set {show('P1.037', cur)}. So the drive calculates with a wrong gain"
                + (f"; at most a factor of {de(f)} per round." if new != goal else ".") + more,
                self.both(g, self.legal(g, vals)), g,
                on_trouble=(lambda: self.cap(g, "gain", vals.get("P2.004", kvp) * (1 + new))) if new > cur else None)
            if r is None:
                failed += 1
        self.stop(s, f"Stop: the inertia of {NAME[g]} can't be measured consistently", "After 16 rounds the measured inertia still differs "
                  "from the set value.", ["Check the mechanics for binding and slip."])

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
                return (f"{NAME[g]}: P2.004 with some distance below the limit", f"Limit found at P2.004 = {new}. With margin, "
                        f"{de(L['speed_backoff'], 1)} × {new} applies, at least the starting value {start['P2.004']}.",
                        self.both(g, start) if b == start["P2.004"] else package(b))
            r = self.try_change(
                s, f"{NAME[g]}: speed gain P2.004 = {new}",
                f"Bandwidth now {de(bw(kvp))} Hz, new {de(bw(new))} Hz, target {de(bw(ceiling))} Hz. P2.006 = bandwidth [5.5.9.3]; "
                "the filters P2.025 and P2.049 must not be too slow for it [5.7.2, 5.7.3].",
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
            self.try_change(s, f"{NAME[g]}: adapt the loop to the rules of the manual",
                            f"At a bandwidth of {de(bw(lower))} Hz: P2.006 at most 1.5 × bandwidth [5.6], P2.025 and P2.049 at most "
                            f"{de(1000 / 8 / bw(lower))} [5.7.2, 5.7.3], active notch filters "
                            "at least at twice the bandwidth [5.7.1].", self.both(g, self.legal(g, vals)), g)

    def position(self):
        s, L = "POSITION", self.L
        target = min(PARAMS["P2.000"][1], max(1, down(min(self.v(g, "P2.004") for g in self.groups) / L["kvp_kpp_ratio"])))
        lim = min(self.caps[g].get("P2.000", math.inf) for g in self.groups)
        if lim < math.inf:
            target = min(target, max(1, down(lim / L["position_step"])))
        # P2.089 has its own limit after trouble; the same for all axes, MATCH does the rest
        crg_top = max(1, min(target, *(self.caps[g].get("P2.089", math.inf) - 1 for g in self.groups)))
        want = {"P2.000": target, "P2.089": crg_top}
        if not self.two_dof():                   # P2.089 has no effect then
            del want["P2.089"]
        step = L["position_step"]
        for _ in range(60):
            new = {}
            for g in self.groups:
                kpp, crg = self.v(g, "P2.000"), self.v(g, "P2.089")
                k = min(target, max(kpp + 1, down(kpp * step)))
                new[g] = {"P2.000": k, "P2.089": min(k, crg_top, max(crg + 1, down(crg * step))) if "P2.089" in want else crg}
            if all(self.v(g, p) == w for g in self.groups for p, w in want.items()):
                return
            old = {g: {p: self.v(g, p) for p in new[g]} for g in self.groups}

            def mark(new=new, old=old):
                for g in self.groups:
                    raised = [p for p in ("P2.000", "P2.089") if new[g][p] > old[g][p]]
                    if raised:                             # P2.089 is only blamed where the position loop stayed
                        self.cap(g, raised[0], new[g][raised[0]])
            r = self.try_change(
                s, "Position loop: " + ", ".join(f"{NAME[g]} P2.000 = {c['P2.000']}, P2.089 = {c['P2.089']}" for g, c in new.items()),
                f"The position gain may be at most a quarter of the speed gain [5.6]: target {target}, equal on all axes in the end "
                f"[5.8.3]; at most a factor of {de(step)} up per round.",
                {d: new[g] for g in self.groups for d in self.groups[g]}, "xy", on_trouble=mark)
            if r is None:
                self.note("Position loop: the next step caused trouble, so the last clean value stays.", s)
                return

    # ---- one axis alone (Z)

    def position_solo(self, g):
        """Position gain to a quarter of the speed gain [5.6], command response to the wanted lag or, without one, like the position gain."""
        s, L, tol = "POSITION", self.L, 0.2
        for _ in range(40):
            t = lag(self.ensure(s, g, 1, f"Record program {g}", "There is no recording with the present values yet.")[-1]["m"], g)
            kpp, crg, cap = self.v(g, "P2.000"), self.v(g, "P2.089"), self.caps[g]
            top = max(1, min(down(self.v(g, "P2.004") / L["kvp_kpp_ratio"]), LEAD["high"]["P2.000"], cap.get("P2.000", math.inf) - 1))
            k = min(max(kpp, top), max(kpp + 1, down(kpp * L["position_step"])))
            want = crg
            if self.two_dof():
                goal = k if not self.target else crg if abs(t - self.target) <= tol or t <= 0 else max(1, half_up(crg * t / self.target))
                want = min(goal, max(crg + 1, down(crg * L["p2089_step"])), max(1, down(k * L["p2089_kpp_max"])), L["p2089_max"], cap.get("P2.089", math.inf) - 1)
            if (k, want) == (kpp, crg):
                break
            r = self.try_change(
                s, f"{NAME[g]}: P2.000 = {k}" + (f", P2.089 = {want}" if self.two_dof() else ""),
                f"The position gain may be at most a quarter of the speed gain [5.6]. Lag now {de(t)} ms"
                + (f", wanted {de(self.target)} ms so that {NAME[g]} fits X and Y." if self.target else "."), self.both(g, {"P2.000": k, "P2.089": want}), g,
                on_trouble=lambda: self.cap(g, "P2.000" if k > kpp else "P2.089", k if k > kpp else want))
            if r is None:
                self.note("Position loop: the next step caused trouble, so the last clean value stays.", s)
                break

    def finish_solo(self, g):
        """End of a session for one axis: check with long strokes, then done."""
        if not self.lead:
            self.position_solo(g)
        s = "VALIDATE"
        lo, hi = SOLO_LARGE[g]
        self.ensure(s, g, 1, f"Record program {g}", "There is no recording with the present values yet.")
        large = self.gate(s, "large", ["run", "skip"], "Decision: check with long strokes", "The short strokes are clean. So far " + ("A only turned by 90°." if g == "a" else f"{NAME[g]} only moved in the upper part."),
                          ["run: check the same values with two full turns, A0 to A720, with its own approval. Everything must be able to turn freely.",
                           "skip: stop here. Whether it is just as good over whole turns stays open."] if g == "a" else [f"run: check the same values between {NAME[g]}{hi} and {NAME[g]}{lo} (machine coordinates), with its own approval. Nothing may be in the way of the spindle down to {NAME[g]}{lo - 10}.",
                           "skip: stop here. Whether it is just as good further down stays open."])
        if large == "run":
            self.ensure(s, f"{g}_large", 1, f"{NAME[g]} with long strokes", "The same values as with short strokes. Shows whether the axis also stays calm on long travel.")
        t, checks = lag(self.clean(g)[-1]["m"], g), []
        text = f"Lag of {NAME[g]}: {de(t)} ms"
        off = self.target and abs(t - self.target) > SOLO_LAG
        if self.target:
            text += f", wanted {de(self.target)} ms" + ("." if off and g == "a" else f". The difference shifts the path in 3D surfaces, at 6 m/min by {de(100 * abs(t - self.target), 0)} µm on a 45° slope between passes "
                                                         "in opposite directions" if off else "")
        else:
            checks.append("No wanted lag was given. That only matters when A turns while X, Y or Z cut: then it must lag like them." if g == "a" else
                          "No wanted lag was given. For 3D surfaces Z must lag like X and Y: compare with their last recording, then adapt P2.089.")
        if self.ff_untried():
            checks.append("Feed-forward P2.002 was never tried above 0 in this session.")
        step = make_step(s, "DONE", "Finished" + (", lag not reached" if off else ""), text + ".", checks=checks + [
            f"Save the values permanently: ./write_params.py save {g} --write", f"In the drive software, save the parameters of {NAME[g]} to a file.",
            "Switch the machine off and on once and check that the axis holds its position."]
            + ["The encoder sits on the motor: the play of the gearbox doesn't show here. Check it with a dial gauge on the chuck."] * (g == "a") + self.solo_summary())
        while True:
            self.idle(step, safe=True)

    def solo_summary(self):
        return [f"Claude proposed {len(self.verdicts)} changes, {sum(v['clean'] for v in self.verdicts)} of them ran cleanly."] if self.verdicts else []

    # ---- contour part, may run again after a new goal

    def xy(self, stage="MATCH"):
        return self.ensure(stage, "xy", 1, "Record contours, program xy", "There is no recording of the contours with the present values yet.")[-1]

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
            t = {g: lag(r["m"], g) for g in self.groups}
            d = abs(t["x"] - t["y"])
            if full == 3:
                self.note(f"The lag difference of {de(d, 2)} ms remains after three rounds (allowed {de(tol, 2)} ms).", s)
                break
            if d <= tol or min(t.values()) <= 0:
                return r
            slow, fast = ("x", "y") if t["x"] > t["y"] else ("y", "x")
            a, b = self.v(slow, "P2.089"), self.v(fast, "P2.089")
            want = half_up(a * t[slow] / t[fast])
            up = min(want, max(a + 1, down(a * L["p2089_step"])))
            full += up == want or up > self.crg_cap(slow)
            low = max(1, half_up(b * t[fast] / t[slow]))
            why = (f"Lag of X {de(t['x'], 2)} ms, Y {de(t['y'], 2)} ms, difference {de(d, 2)} ms (allowed {de(tol, 2)} ms). Different "
                   "lag shifts diagonal lines and distorts circles.")
            if a < up <= self.crg_cap(slow):
                if self.try_change(s, f"{NAME[slow]}: P2.089 = {up}", why + " The slower axis becomes faster.",
                                   self.both(slow, {"P2.089": up}), "xy", on_trouble=lambda: self.cap(slow, "P2.089", up)) is None:
                    continue
            elif up > a and low < b:
                if self.try_change(s, f"{NAME[fast]}: P2.089 = {low}", why + " The slower axis is at its limit, so the faster one becomes "
                                   "slower.", self.both(fast, {"P2.089": low}), "xy") is None:
                    break
            else:
                self.note(f"The lag difference of {de(d, 2)} ms remains: whole numbers in P2.089 don't allow a smaller one.", s)
                break
        r = self.xy()
        self.matched = snap(self.cur)
        return r

    def score(self, r=None):
        return score((r or self.xy("RESPONSE"))["m"], self.goals)

    @staticmethod
    def worst(item):
        return f"{item['what']}: {de(item['um'])} µm, goal {de(item['goal'], 0)} µm" if item else "no judged segment"

    def response(self, may_raise):
        s, L = "RESPONSE", self.L
        gain = L["min_gain_percent"] / 100
        for _ in range(8):
            sc, item = self.score(self.match())
            if sc <= 1 or not may_raise:
                return
            f = min([L["p2089_step"]] + [self.crg_cap(g) / self.v(g, "P2.089") for g in self.groups])
            if f < 1 + gain:
                return
            old = snap(self.cur)
            new = {g: max(1, down(self.v(g, "P2.089") * f)) for g in self.groups}
            if all(new[g] <= self.v(g, "P2.089") for g in self.groups):
                return

            def mark(new=new):
                for g in self.groups:
                    self.cap(g, "P2.089", new[g])
            r = self.try_change(
                s, f"Raise P2.089: X {new['x']}, Y1 and Y2 {new['y']}",
                f"Goal not reached yet: {self.worst(item)}. Less lag on all axes makes circles more accurate.",
                {d: {"P2.089": new[g]} for g in self.groups for d in self.groups[g]}, "xy", on_trouble=mark)
            if r is None:
                return
            after, _i = self.score(self.match())
            if after > sc * (1 + gain):
                mark()
                self.set(s, "Set P2.089 back", f"The contour got worse: before {de(100 * sc, 0)} %, now "
                         f"{de(100 * after, 0)} % of the goal.", {d: {"P2.089": old[d]["P2.089"]} for d in self.drives})
                return

    def moves(self):
        """Programs x and y with the present values: only they show overshoot. Returns the recording with trouble or None."""
        for p in ("x", "y"):
            if not self.clean(p, strict=True):
                r = self.record("CHECK", p, f"Check the single axis, program {p}",
                                "Overshoot and torque only show in the single-axis programs. Before going on they have to be checked with the "
                                "present values and be clean.")
                if r["trouble"]:
                    return r
        return None

    def friction(self):
        """[5.8.3.3]. Returns True if anything was changed for good."""
        s, L, before = "FRICTION", self.L, snap(self.cur)
        for g in self.groups:
            for _ in range(60):
                q = quad(self.xy(s)["m"], g, self.goals)
                if q <= L["quadrant_um"]:
                    if q < -L["quadrant_um"]:
                        self.note(f"{NAME[g]}: the path is pulled inwards at the reversal ({de(q)} µm).", s)
                    break
                fr = [self.last(g)["m"]["axes"][d]["friction_pct"] for d in self.groups[g]]
                fr = sum(fr) / len(fr)
                cur = self.v(g, "P1.062")
                top = min(L["friction_max_pct"], down(fr), self.caps[g].get("P1.062", math.inf) - 1)
                new = cur + L["friction_step_pct"] if cur else max(1, half_up(L["friction_start_share"] * fr))
                if new > top:
                    self.note(f"{NAME[g]}: the reversal bump of {de(q)} µm remains, P1.062 is at its limit with {cur} %.", s)
                    break
                r = self.try_change(
                    s, f"{NAME[g]}: friction compensation P1.062 = {new}",
                    f"Bump at the reversal {de(q)} µm (limit {de(L['quadrant_um'], 0)} µm), measured friction {de(fr)} %. "
                    "P1.062 compensates it [5.8.3.3].", self.both(g, {"P1.062": new}), "xy", on_trouble=lambda: self.cap(g, "P1.062", new))
                if r is None:
                    break
                q2 = quad(r["m"], g, self.goals)
                if q2 < -L["quadrant_um"] or (q2 > L["quadrant_um"] and q2 > q * (1 - L["min_gain_percent"] / 100)):
                    self.cap(g, "P1.062", new)
                    self.set(s, f"{NAME[g]}: P1.062 one step back to {cur}", f"Bump before {de(q)} µm, now {de(q2)} µm: "
                             + ("too much compensation." if q2 < 0 else "no further gain."), self.both(g, {"P1.062": cur}))
                    break
        if self.cur == before:
            return
        r = self.moves()
        if r:
            for g in self.groups:
                if self.v(g, "P1.062") != before[self.groups[g][0]]["P1.062"]:
                    self.cap(g, "P1.062", self.v(g, "P1.062"))
            self.set(s, "Take the friction compensation back", "; ".join(r["trouble"]) + f" (recording {r['n']}).",
                     {d: {"P1.062": before[d]["P1.062"]} for d in self.drives})
            self.verify(s)

    def verify(self, stage):
        """After taking something back because of programs x / y: is the trouble gone?"""
        r = self.record(stage, self.recs[-1]["program"], "Check after taking back", "Checks whether the trouble is gone.")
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
            both = r["abort"] or any("overshoot" not in t for t in r["trouble"])
            ch = {}
            for g in self.groups:
                self.cap(g, "P2.089", self.v(g, "P2.089"))
                vals = {"P2.089": max(1, down(self.v(g, "P2.089") / f))}
                if both:
                    self.cap(g, "P2.000", self.v(g, "P2.000"))
                    vals["P2.000"] = max(1, down(self.v(g, "P2.000") / f))
                ch.update(self.both(g, self.legal(g, vals)))
            if not self.set("CHECK", "All axes one step slower", "; ".join(r["trouble"]) + f" (recording {r['n']}).", ch):
                break
        self.stop_trouble("CHECK", r)

    def feedforward(self):
        """[5.6.2] 2DOF off, P2.002 in steps. Keeps the best clean result; everything goes back if 2DOF was better."""
        s, L = "FF", self.L
        start, best0 = snap(self.cur), self.score()[0]
        tried = []
        now = -1 if self.two_dof() else self.cur["x"]["P2.002"]
        for pfg in [p for p in L["ff_steps_pct"] if p > now and p < self.caps["x"].get("P2.002", math.inf)]:
            kpp = min(self.cur[d]["P2.000"] for d in self.drives)      # without 2DOF it must be the same everywhere [5.8.3]

            def mark(pfg=pfg):
                for g in self.groups:
                    self.cap(g, "P2.002", pfg)
            r = self.try_change(
                s, f"2DOF off, feed-forward P2.002 = {pfg} %",
                f"Without 2DOF the lag is about (1 - P2.002) / P2.000 = {de(10 * (100 - pfg) / kpp)} ms on all axes.",
                {d: {"P2.094": self.cur[d]["P2.094"] & ~TWO_DOF, "P2.026": self.cur[d]["P2.006"], "P2.007": 0, "P2.002": pfg,
                     "P2.000": kpp} for d in self.drives},
                "xy", on_trouble=mark)
            if r is None:
                break
            tried.append((self.score(r)[0], snap(self.cur)))
            if tried[-1][0] <= 1 and not self.ff:         # a feed-forward session looks for the best share, not the first good one
                break
        names = ("P2.000", "P2.094", "P2.026", "P2.007", "P2.002")
        while tried:
            sc, vals = min(tried, key=lambda t: t[0])
            if sc >= best0:
                break
            self.set(s, f"Best feed-forward P2.002 = {vals['x']['P2.002']} %", f"Largest contour error with it: {de(100 * sc, 0)} % of the goal.",
                     {d: {p: vals[d][p] for p in names} for d in self.drives})
            r = self.moves()
            if not r:
                return True
            for g in self.groups:
                self.cap(g, "P2.002", vals["x"]["P2.002"])
            self.note(f"P2.002 = {vals['x']['P2.002']} % rejected: " + "; ".join(r["trouble"]), s)
            tried = [t for t in tried if t[1]["x"]["P2.002"] < vals["x"]["P2.002"]]
        moved = self.set(s, "Back to the values before the attempt", "Feed-forward was no better than the setting before.",
                         {d: {p: start[d][p] for p in names} for d in self.drives})
        if moved and self.recs[-1]["trouble"]:
            self.verify(s)
        return False

    # ---- Claude leads: it proposes, check_proposal() limits, the recording judges

    def lead_range(self, g, part):
        """{param: [low, high]} for the next step of this group."""
        L, b, c, out = LEAD, self.cur[self.groups[g][0]], self.caps[g], {}
        if self.large and part != "xy":
            L = {**LEAD, "down": LARGE["down"],
                 "up": LARGE["up"] if self.measured_inertia(g) is not None else {**LARGE["up"], "P1.037": LEAD["up"]["P1.037"]}}
        names = LEAD_AXIS + (("P1.062",) if part == "xy" else ())
        if part == "xy":
            names += ("P2.091", "P2.092") if self.two_dof() else ("P2.002", "P2.026")
        if self.ff:
            names = tuple(dict.fromkeys(names + FF_AXIS))
        if not self.two_dof():
            names = tuple(p for p in names if p != "P2.089")
        names = tuple(p for p in names if p not in ABSENT.get(self.groups[g][0], ()))
        for p in names:
            v, unit = b[p], 0.1 if PARAMS[p][2] == "dec" else 1
            if p in L["add"]:
                lo, hi = v - L["add"][p], v + L["add"][p]
            elif p == "P1.037":
                lo, hi = up1((1 + v) / L["down"] - 1), down((1 + v) * L["up"][p] - 1, 0.1)
            else:
                lo, hi = -down(-v / L["down"], unit), max(v + unit, down(v * L["up"][p], unit))
            top = min(L["high"].get(p, math.inf), PARAMS[p][1])
            if p == "P2.004":
                top = min(half_up(2 * math.pi * self.L["speed_bw_target_hz"]), self.notch_cap(g))
            elif p == "P2.089":
                top = min(self.L["p2089_max"], c.get(p, math.inf) - 1)
            elif p in ("P2.000", "P2.002"):
                top = min(top, c.get(p, math.inf) - 1)
            elif p == "P1.062":
                fr = [self.last(g)["m"]["axes"][d]["friction_pct"] for d in self.groups[g]]
                top = min(self.L["friction_max_pct"], max(0, down(sum(fr) / len(fr))), c.get(p, math.inf) - 1)
            elif p == "P1.037":
                m = self.measured_inertia(g)
                top = top if m is None else min(top, down((1 + m) * (1 + L["inertia"]) - 1, 0.1))
            lo = max(lo, L["low"].get(p, 0))
            out[p] = [half_up(min(lo, v) * 10) / 10 if unit == 0.1 else int(min(lo, v)),
                      half_up(max(v, min(hi, top)) * 10) / 10 if unit == 0.1 else int(max(v, min(hi, top)))]        # what is in the drive now may always stay
        return out

    def measured_inertia(self, g):
        ax = [self.last(g)["m"]["axes"][d] for d in self.groups[g]]
        return sum(a["inertia_ratio"] for a in ax) / len(ax) if all(a.get("inertia_ok") for a in ax) else None

    def gain_step(self, g):
        """Largest factor for P2.004 * (1 + P1.037) in a large step: LARGE["gain"] while the last recording was calm and the real
        bandwidth stays in the lower part of the way, else the small one."""
        now, m = self.clean(g)[-1]["m"]["axes"], self.measured_inertia(g)
        if any(now[d]["vib_pct"] > LARGE["calm"] * self.L["vib_pct"] for d in self.groups[g]):
            return LEAD["gain"]
        fine = LARGE["fine"] * 2 * math.pi * self.L["speed_bw_target_hz"] * (1 + (self.v(g, "P1.037") if m is None else m))
        return round(max(LEAD["gain"], min(LARGE["gain"], fine / (self.v(g, "P2.004") * (1 + self.v(g, "P1.037"))))), 4)

    def dead_time(self, g):
        """ms the lag has on top of 1000 / P2.089 with 2DOF, mean over the clean recordings of this axis; None if unknown.
        On groot X and Y both show 1.95 ms at every P2.089 tried (30, 75, 90)."""
        d = self.groups[g][0]
        t = [lag(r["m"], g) - 1000 / r["values"][d]["P2.089"] for r in self.recs
             if r["program"] == g and not r["trouble"] and r["m"]["axes"] and r["values"][d]["P2.094"] & TWO_DOF]
        return sum(t) / len(t) if t else None

    def calc(self, g, rng, gain):
        """The next step by calculation. One knob, the real gain P2.004 * (1 + P1.037), goes up by `gain` towards speed_bw_target_hz; the rest
        follows: P1.037 = measured, P2.006 = bandwidth [5.5.9.3], filters 1000 / (8 bw) [5.7.2], P2.000 = P2.004 / kvp_kpp_ratio [5.6], and
        P2.089 from the lag that is wanted (a session for one axis: its target; Y: the lag of X), as far as 2 * P2.000 and LARGE["crg"] allow,
        and only once P2.000 fits the speed loop. P2.000 is not lowered on the way up: on Y that made the stop worse (xy-3, recording 37).
        Returns {"set", "predict", "bw": [real bandwidth now, then]}; Claude may take it, change it or ignore it."""
        v, m, unit = {p: self.v(g, p) for p in rng if p in LEAD_AXIS}, self.measured_inertia(g), lambda p: 0.1 if PARAMS[p][2] == "dec" else 1
        clip = lambda p, x: min(max(x, rng[p][0]), rng[p][1])
        j = v["P1.037"] if m is None else clip("P1.037", half_up(m * 10) / 10)
        true, real = 1 + (v["P1.037"] if m is None else m), v["P2.004"] * (1 + v["P1.037"])
        want = min(real * gain, 2 * math.pi * self.L["speed_bw_target_hz"] * true, self.gain_cap(g), self.gm_cap(g))
        kvp = clip("P2.004", int(want / (1 + j) + 1e-9))
        while kvp * (1 + j) > real * gain and j > v["P1.037"] and j - 0.1 >= rng["P1.037"][0] - 1e-9:      # P2.004 can't fall far enough in one step
            j = half_up((j - 0.1) * 10) / 10
        b = bw(kvp)
        new = {"P1.037": j, "P2.004": kvp, "P2.006": clip("P2.006", min(max(v["P2.006"], half_up(b)), down(1.5 * b))),
               **{p: clip(p, x) for p, x in self.filters(kvp, v).items()}}
        quarter = max(1, down(kvp / self.L["kvp_kpp_ratio"]))
        new["P2.000"] = clip("P2.000", quarter if want < real else max(v["P2.000"], quarter))      # never softer while the speed loop gets stiffer
        t0, out = self.dead_time(g), {}
        if "P2.089" in rng:
            x = self.last("x") if g == "y" and "x" in self.groups and any(r["program"] == "x" and r["m"]["axes"] for r in self.recs) else None
            goal = self.target or (lag(x["m"], "x") if x and x["values"]["x"] == self.cur["x"] else None)
            crg = 1000 / (goal - t0) if goal and t0 is not None and goal - t0 > 1 else self.v("x", "P2.089") if g == "y" and "x" in self.groups else v["P2.089"]
            stiff = kvp * (1 + j) / true                  # P2.004 as it would read with the right inertia value
            if new["P2.000"] > stiff / self.L["kvp_kpp_ratio"] + 1e-9:      # the position loop is still too sharp for the speed loop: a sharper command only adds overshoot
                crg = v["P2.089"]
            crg = max(min(half_up(crg), down(stiff / LARGE["crg"])), min(v["P2.089"], half_up(crg)))
            new["P2.089"] = clip("P2.089", min(crg, max(1, down(self.L["p2089_kpp_max"] * new["P2.000"]))))
            if t0 is not None:
                out = {f"lag_{g}": half_up(10 * (1000 / new["P2.089"] + t0)) / 10}
        return {"set": {g: {p: x for p, x in new.items() if x != v[p]}}, "predict": out,
                "bw": [half_up(10 * bw(real / true)) / 10, half_up(10 * bw(kvp * (1 + j) / true)) / 10]}

    def rule_proposal(self, part):
        """What the fixed rules would do now: they run on a copy up to their first request."""
        c = copy.copy(self)
        c.cur, c.given, c.caps, c.timeline = snap(self.cur), {d: set() for d in self.drives}, copy.deepcopy(self.caps), []
        c.recs, c.pool, c.log, c.i, c.lead, c.goal_flag = list(self.recs), [], [], 0, False, False
        try:
            if part == "xy":
                c.position()
                c.contour()
            else:
                c.inertia(part)
                c.speed(part)
                if c.solo:
                    c.position_solo(part)
        except Pending as p:
            if p.step["kind"] == "SET":
                return {k: p.step[k] for k in ("title", "reason", "set")}
            if p.step["kind"] == "RECORD":
                return {"title": f"check with program {p.step['record']} first, change nothing", "reason": p.step["reason"], "set": {}}
        return {"title": "change nothing more", "reason": "By the fixed rules this part is finished.", "set": {}}

    def lead_step(self, part, proven, failed, rounds, bad):
        groups = tuple(self.groups) if part == "xy" else (part,)
        now, open_ = self.clean(part)[-1], []
        for g in groups:
            m, v = self.measured_inertia(g), self.v(g, "P1.037")
            if part != "xy" and m is not None and abs(v - m) > LEAD["inertia"] * (1 + m):
                open_.append(f"P1.037 = {show('P1.037', v)} is still too far from the measured inertia {de(m)}.")
        if part in ("xy", self.solo) and self.ff_untried():
            open_.append(f"This session is meant to try feed-forward, but there is no {part.upper()} recording with P2.002 above 0 yet.")
        names = tuple(dict.fromkeys(LEAD_AXIS + ("P1.062", "P2.026") + SAME + (FF_ONLY if self.ff else ())))
        lead = {"part": part, "round": rounds + 1, "rounds": LEAD["rounds"][part], "trouble_left": LEAD["trouble"] - bad, "recording": now["n"],
                "two_dof": self.two_dof(), "base": {g: {p: self.v(g, p) for p in names} for g in groups},
                "range": {g: self.lead_range(g, part) for g in groups},
                "gain_max": {g: min(self.gain_cap(g), self.gm_cap(g), 1e9) for g in groups},
                "proven": [r["n"] for r in proven], "failed": [{g: {p: f[self.groups[g][0]][p] for p in names} for g in groups} for f in failed],
                "rule": self.rule_proposal(part), "open": open_}
        if self.v2 and part != "xy":
            lead["inner"] = {part: None if (m := self.measured_inertia(part)) is None else half_up(m * 100) / 100}
        if self.large and part != "xy":
            lead["steps"] = {"params": LARGE["params"], "gain": self.gain_step(part)}
            calc = self.calc(part, lead["range"][part], lead["steps"]["gain"])
            if calc["set"][part] and not check_proposal(lead, calc):
                lead["calc"] = calc
        if self.target:
            lead["lag"] = self.target
        text = f"Round {rounds + 1} of at most {LEAD['rounds'][part]}. "
        if part == "xy":
            best = min(proven, key=lambda r: score(r["m"], self.goals)[0])
            lead["best"] = best["n"]
            sc, item = self.score(now)
            text += f"Largest error now {self.worst(item)}, that is {de(100 * sc, 0)} % of the goal; the best clean state is recording {best['n']}."
        else:
            text += "On a single axis, lag, overshoot, vibration and inertia count. Claude decides which values fit."
            if self.target:
                text += f" Wanted lag {de(self.target)} ms, now {de(lag(now['m'], part))} ms."
        return {**make_step("LEAD", "PROPOSE", f"Claude's proposal, {'X and Y together' if part == 'xy' else NAME[part]}", text,
                            checks=open_), "lead": lead}

    def figure(self, m, key):
        """The measured counterpart of a prediction, None if this program doesn't show it."""
        if key == "error":
            return 100 * score(m, self.goals)[0] if m.get("contour") else None
        name, g = key.split("_")
        v = [(m["axes"].get(d) or {}).get({"lag": "lag_ms", "overshoot": "overshoot_um", "vib": "vib_pct"}[name]) for d in self.groups[g]]
        return None if None in v else sum(v) / len(v) if name == "lag" else max(v)

    def go_to(self, stage, title, reason, values):
        """Back to values that ran cleanly. Upwards the writer takes at most 25 % at once: in between the machine stays off."""
        for _ in range(20):
            if self.cur == values:
                return
            hop = {d: {p: v if p not in LEAD["up"] or v <= self.cur[d][p] else min(v, max(self.cur[d][p] + (0.1 if PARAMS[p][2] == "dec" else 1),
                                                                                          down(self.cur[d][p] * 1.25, 0.1 if PARAMS[p][2] == "dec" else 1)))
                       for p, v in values[d].items()} for d in self.drives}
            self.set(stage, title, reason, {d: {p: half_up(v * 10) / 10 if PARAMS[p][2] == "dec" else v for p, v in c.items()} for d, c in hop.items()})

    def lead_loop(self, part):
        """Returns the clean recordings of this part. The drives hold clean values whenever Claude is asked."""
        s, failed, rounds, bad = "LEAD", [], 0, 0
        proven = [self.ensure(s, part, 1, f"Starting point, program {part}", "There is no recording with the present values yet.")[-1]]
        while self.lead and rounds < LEAD["rounds"][part] and bad < LEAD["trouble"]:
            e = self.idle(lambda: self.lead_step(part, proven, failed, rounds, bad), safe=True)
            if e["k"] != "propose":
                continue
            if e["what"] == "done":
                self.note(f"Claude ends the part {part}: {e['reason']}", s)
                break
            if e["what"] == "back":
                r = next(r for r in proven if r["n"] == e["back"])
                self.go_to(s, f"Back to the values of recording {r['n']}", e["reason"], r["values"])
                continue
            old = snap(self.cur)
            if e["what"] == "two_dof":
                ch = {d: {"P2.094": self.cur[d]["P2.094"] | TWO_DOF} if e["two_dof"] else
                      {"P2.094": self.cur[d]["P2.094"] & ~TWO_DOF, "P2.026": self.cur[d]["P2.006"], "P2.007": 0, "P2.002": 0} for d in self.drives}
                title = "2DOF " + ("on" if e["two_dof"] else "off, feed-forward begins at 0")
            else:
                ch = {d: c for g, c in e["set"].items() for d in self.both(g, c)}
                title = "; ".join(f"{NAME[g]}: " + ", ".join(f"{p} = {show(p, v)}" for p, v in c.items()) for g, c in e["set"].items())
            says = ", ".join(f"{k} = {de(v)}" for k, v in sorted(e["predict"].items()))
            rule = f" The fixed rules would: {e['rule']}." if e["rule"] else ""
            self.set(s, title, f"Claude: {e['reason']} Prediction: {says}.{rule}", ch, then=part)
            r = self.record(s, part, "Record the effect of Claude's proposal", f"Last change: {title}. Prediction: {says}.")
            rounds += 1
            got = {k: self.figure(r["m"], k) for k in e["predict"]} if not r["abort"] else {}
            self.verdicts.append({"n": r["n"], "part": part, "title": title, "predict": e["predict"], "got": got, "clean": not r["trouble"], "rule": e["rule"]})
            self.note(f"Recording {r['n']}, prediction against measurement: " + ", ".join(
                f"{k} {de(v)} / {de(got[k]) if got.get(k) is not None else '–'}" for k, v in sorted(e["predict"].items())), s)
            if not r["trouble"]:
                proven.append(r)
                continue
            bad += 1
            failed.append(snap(self.cur))
            for g in self.groups:
                a, b = old[self.groups[g][0]], self.cur[self.groups[g][0]]
                raised = [p for p in b if p in LEAD["up"] | LEAD["add"] and b[p] > a[p]]
                if b["P2.004"] * (1 + b["P1.037"]) > a["P2.004"] * (1 + a["P1.037"]):
                    if not (self.v2 and all("overshoot" in t for t in r["trouble"])):      # overshoot is no sign of a loop near its limit
                        self.cap(g, "gain", b["P2.004"] * (1 + b["P1.037"]))
                elif len(raised) == 1 and raised[0] in ("P2.000", "P2.089", "P1.062", "P2.002"):
                    self.cap(g, raised[0], b[raised[0]])
            if self.v2:        # the old values have a clean recording already: running them again shows nothing new and costs a round
                self.set(s, "Take Claude's change back", "; ".join(r["trouble"]) + f" (recording {r['n']}). The last clean values apply again. "
                         "They were recorded before, so no control run follows; the next proposal starts from them.", old)
                continue
            self.set(s, "Take Claude's change back", "; ".join(r["trouble"]) + f" (recording {r['n']}). The last clean values apply again.",
                     old, then=part)
            v = self.record(s, part, "Check after taking back", "Checks whether the trouble is gone.")
            if v["trouble"]:
                self.stop_trouble(s, v, taken_back=True)
        else:
            if self.lead:
                self.note(f"Part {part} ends: " + ("too much trouble." if bad >= LEAD["trouble"] else "all rounds used."), s)
        return proven

    def lead_axis(self, g):
        self.lead_loop(g)
        m, v = self.measured_inertia(g), self.v(g, "P1.037")
        if self.lead and m is not None and abs(v - m) > LEAD["inertia"] * (1 + m):
            self.note(f"{NAME[g]}: P1.037 = {show('P1.037', v)} still differs from the measured inertia {de(m)}.", "LEAD")

    def lead_contour(self):
        """X and Y together. Ends with the best clean values that programs x and y confirm as well."""
        s, left = "LEAD", self.lead_loop("xy")
        if not self.lead:
            return
        r = None
        while left:
            best = min(left, key=lambda r: score(r["m"], self.goals)[0])
            self.go_to(s, f"Set the best values (recording {best['n']})", f"Largest contour error with them: {de(100 * score(best['m'], self.goals)[0], 0)} % of the goal.",
                       best["values"])
            self.margins()
            r = self.moves()
            if not r:
                break
            self.note(f"Values of recording {best['n']} rejected: " + "; ".join(r["trouble"]), s)
            left = [q for q in left if q["values"] != best["values"]]
        else:
            self.stop_trouble(s, r)
        sc, item = self.score()
        self.accepted = None
        if sc > 1:
            self.gate_goal(s, sc, item)
            self.accepted = sc

    def contour(self):
        if self.lead:
            self.lead_contour()
            if self.lead:
                self.validate()
            self.position()                      # handed over to the fixed rules
        if self.two_dof():
            self.tune_2dof()
        else:
            r = self.moves()
            if r:
                self.stop_trouble("CHECK", r)
        self.friction()
        sc, item = self.score()
        if sc > 1 or self.ff_untried():
            choice = "try-ff"
            if self.two_dof():
                choice = self.gate(
                    "FF", "ff", ["accept", "try-ff"], "Decision: goal not reached with 2DOF",
                    f"P2.089 can't do more. Largest error: {self.worst(item)}.",
                    ["accept: keep the result and check it at three places of the machine.",
                     "try-ff: switch 2DOF off and raise feed-forward P2.002 in steps. Less lag, but more tendency to "
                     "overshoot. If it is worse, everything goes back.",
                     "Or change the goal: guide/tune.py goal --um ... --feed ..."])
            if choice == "try-ff" and self.feedforward():
                self.friction()
            sc, item = self.score()
            if sc > 1 and choice == "try-ff":
                self.gate_goal("FF", sc, item)
            self.accepted = sc if sc > 1 else None
        self.validate()

    def ff_untried(self):
        """A feed-forward session must at least have tried feed-forward before it ends."""
        return self.ff and not any(r["program"] == (self.solo or "xy") and r["values"][self.drives[0]]["P2.002"] > 0 for r in self.recs)

    def gate_goal(self, stage, sc, item):
        self.gate(stage, "goal", ["accept"], "Decision: goal not reached",
                  f"This procedure has no means left. Largest error: {self.worst(item)}.",
                  ["accept: keep the result like this.", "Or change the goal: guide/tune.py goal --um ... --feed ..."])

    def validate(self):
        s = "VALIDATE"
        sc, item = self.score()                  # clean in the middle with these values, otherwise we wouldn't be here
        large = self.gate(s, "large", ["run", "skip"], "Decision: check in the large range",
                          f"In the middle everything is clean, largest error: {self.worst(item)}. So far X and Y only moved ±100 mm around the middle.",
                          ["run: check the same values in the large range, X 100 to 570 and Y 200 to 1050. First X alone, then Y alone, then both at three places. "
                           "Every run with its own approval. The table must be clear everywhere in that range.",
                           "skip: stop here. Whether it is just as good near the ends stays open."])
        if large == "run":
            sc, item = self.validate_large(s)
        self.analysis(s, "The speed loop of X has changed since the last analysis. It belongs to the final state.")
        step = make_step(
            s, "DONE", "Finished" if sc <= 1 else "Finished, goal not reached",
            f"Largest error: {self.worst(item)}." + (" The goal is reached " + ("at all three places" if large == "run" else "in the middle") + "."
                                                      if sc <= 1 else " The result was accepted like this."),
            checks=["Save the values permanently: ./write_params.py save x --write and ./write_params.py save y1 y2 --write",
                    "In the drive software, save the parameters of X, Y1 and Y2 to a file each.",
                    "Finally mill and measure a real part: cutting load, belt stretch and backlash are not included in these "
                    "measurements."] + self.lead_summary())
        while True:
            self.idle(step, safe=True)

    def lead_summary(self):
        if not self.verdicts:
            return []
        n, clean = len(self.verdicts), sum(v["clean"] for v in self.verdicts)
        off = [abs(v["got"][k] - p) / max(abs(v["got"][k]), 1e-9) for v in self.verdicts for k, p in v["predict"].items()
               if v["got"].get(k) and k.startswith(("lag", "error"))]
        first = next(r for r in self.recs if r["program"] == "xy")
        return [f"Claude proposed {n} changes, {clean} of them ran cleanly."
                + (f" For lag and contour error the prediction was off by {de(100 * sum(off) / len(off), 0)} % on average." if off else ""),
                f"Largest contour error: {de(100 * score(first['m'], self.goals)[0], 0)} % of the goal in the first XY recording, now {de(100 * self.score()[0], 0)} %."]

    def validate_large(self, s):
        for g, name, way in (("x", "X", "100 to 570"), ("y", "Y1 + Y2", "200 to 1050")):
            self.ensure(s, f"{g}_large", 1, f"{name} in the large range", f"{name} alone over {way} mm, with the same values as in the middle. Shows whether "
                        "the axis also stays calm on long travel and at a sustained 9 m/min.")
        a, b = self.ensure(s, "validate", 2, "Acceptance at three places, program validate",
                           "Shows whether the result holds in the whole work area and repeats.")
        self.same(s, a, b)
        sc, item = max((self.score(a), self.score(b)), key=lambda t: t[0])
        if sc > 1 and not (self.accepted and sc <= self.accepted * (1 + self.L["min_gain_percent"] / 100)):
            place = {1: "(150, 250)", 2: "(336, 627)", 3: "(520, 1000)"}.get(item["seg"] // 1000, "?")
            self.gate(s, "goal", ["accept"], "Decision: goal not reached in the acceptance",
                      f"Largest error at place X/Y {place}: {self.worst(item)}. It was better in the middle, which points to the mechanics "
                      "at this place.", ["accept: keep the result like this.", "Or change the goal: guide/tune.py goal --um ... --feed ...",
                                               f"Or, after a repair, void both recordings (guide/tune.py void {a['n']} --reason \"...\", then {b['n']}) and record again."])
        return sc, item


def trace(state):
    """The next step plus everything the report shows: timeline, limits found, values."""
    run = Run(state)
    try:
        run.run()
    except Pending as p:
        step = p.step
    return {"step": step, "timeline": run.timeline, "caps": run.caps, "params": state["params"], "goals": state["goals"],
            "lead": run.lead, "verdicts": run.verdicts, "mode": state["mode"]}


def decide(state):
    return trace(state)["step"]


def essence(step):
    """What a step asks for, without its texts: a new wording doesn't make an old session look different."""
    lead = step.get("lead")
    return {k: step[k] for k in ("stage", "kind", "set", "record", "gate")} | (
        {"lead": {k: v for k, v in lead.items() if k not in ("rule", "open")} | {"rule": lead["rule"]["set"], "open": len(lead["open"])}} if lead else {})


def canonical(obj):
    """One spelling per content: the base of every hash in a session."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
