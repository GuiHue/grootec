"""Rules of engine.py and the ledger of tune.py, with made-up metrics instead of recordings.

    python3 -m unittest discover -s tuning/guide/tests
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import copy
import importlib
import io
import json
import math
import os
import random
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import engine                    # noqa: E402
from engine import DRIVES, GROUPS, NOTCHES, PARAMS, TWO_DOF      # noqa: E402

LIMITS = json.loads((HERE.parent / "limits.json").read_text(encoding="utf-8"))
MAX_STEPS = 400


def drive_params(x=None, y=None):
    base = {p: 0 for p in engine.names("2dof")}
    base |= {"P1.063": 100, "P2.031": 19, "P2.032": 3, "P2.090": 850, "P2.091": 1000, "P2.092": 1000, "P2.047": 1, "P2.094": 0x1090,
             "P3.018": 0x2000, **{hz: 1000 for hz, _ in NOTCHES}}
    x = {**base, "P1.037": 37.7, "P2.000": 56, "P2.004": 226, "P2.006": 36, "P2.089": 56, "P2.025": 3.4, "P2.049": 3.4,
         **(x or {})}
    y = {**base, "P1.037": 3.2, "P2.000": 40, "P2.004": 163, "P2.006": 26, "P2.089": 30, "P2.025": 4.8, "P2.049": 4.8,
         **(y or {})}
    return {"x": x, "y1": dict(y), "y2": dict(y)}


class Plant:
    """Closed formulas instead of a simulation. Everything a test wants to provoke is an attribute."""

    def __init__(self, **kw):
        self.j = {"x": 36.9, "y": 5.5}
        self.max_gain = {"x": math.inf, "y": math.inf}      # real speed gain above which it rings
        self.max_crg = {"x": math.inf, "y": math.inf}       # P2.089 above which it overshoots
        self.max_kpp = math.inf                             # P2.000 above which it rings
        self.max_pfg = 101
        self.friction = {"x": 14.0, "y": 11.0}
        self.bump = {"x": 0.0, "y": 0.0}                    # um without compensation
        self.k = {"x": 855.0, "y": 855.0}                   # lag = k / P2.089
        self.extra = 0.0                                    # contour error no gain can change, um
        self.place3 = 0.0
        self.noise = lambda program, params: False
        self.jitter = lambda: 0.0
        self.inertia_ok = True
        for k, v in kw.items():
            getattr(self, k)
            setattr(self, k, v)

    def lag(self, g, p):
        if p["P2.094"] & TWO_DOF:
            return self.k[g] / p["P2.089"]
        return 10 * (100 - p["P2.002"]) / max(p["P2.000"], 1)

    def __call__(self, program, params):
        on = engine.SINGLE.get(program, DRIVES)
        axes, t = {}, {}
        for d in on:
            g, p = d[0], params[d]
            gain = p["P2.004"] * (1 + p["P1.037"]) / (1 + self.j[g])
            dof = p["P2.094"] & TWO_DOF
            ring = gain > self.max_gain[g] or p["P2.000"] > self.max_kpp or (not dof and p["P2.002"] > self.max_pfg)
            t[d] = self.lag(g, p) + self.jitter()
            axes[d] = {"lag_ms": t[d], "vib_pct": 8.0 if ring else 0.5 + abs(self.jitter()), "vib_hz": 180.0, "peak_torque_pct": 80.0,
                       "rms_torque_pct": 20.0}
            if program in engine.SINGLE:
                axes[d] |= {"overshoot_um": 50.0 if dof and p["P2.089"] > self.max_crg[g] else 5.0, "settle_ms": 40.0,
                            "friction_pct": self.friction[g], "inertia_ratio": self.j[g] * (1 + self.jitter() / 10),
                            "inertia_se": 0.1, "inertia_ok": self.inertia_ok}
        m = {"method": 1, "program": program, "version": 2, "file": "x.csv", "sha256": "0" * 64, "duration_s": 100.0, "notes": [],
             "axes": axes, "gantry": None, "contour": None}
        if program in ("xy", "validate"):
            tx, ty = t["x"], (t["y1"] + t["y2"]) / 2
            q = {g: self.bump[g] * (1 - params[GROUPS[g][0]]["P1.062"] / self.friction[g]) for g in GROUPS}
            lines, circles = [], []
            for add in (0,) if program == "xy" else (1000, 2000, 3000):
                e0 = self.extra + (self.place3 if add == 3000 else 0)
                for seg, ang, f in ((110, 45, 6000), (111, -45, 6000), (112, 45, 1500)):
                    e = f / 60 / 2 * (tx - ty) + e0
                    lines.append({"seg": add + seg, "place": add // 1000 or None, "angle": ang, "feed": f, "max_um": e, "rms_um": abs(e)})
                for seg, r, f in ((203, 25, 1500), (204, 25, 1500), (205, 25, 6000), (207, 50, 6000)):
                    v, tm = f / 60, (tx + ty) / 2000
                    shrink = -1000 * v * v * tm * tm / 2 / r
                    el = v / 2 * abs(tx - ty)
                    circles.append({"seg": add + seg, "place": add // 1000 or None, "radius": r, "feed": f, "dir": "G3" if seg % 2 else "G2",
                                    "max_um": shrink + el + e0 + max(q["x"], q["y"], 0), "min_um": shrink - el, "rms_um": 1.0,
                                    "mean_um": shrink, "roundness_um": 2 * el, "lag2_um": el, "amp2_um": 0.0,
                                    "quad_x_um": q["x"], "quad_y_um": q["y"]})
            m["contour"] = {"lines": lines, "circles": circles, "square": {"max_um": 100.0}}
        return m


class Session:
    """Follows the steps like a user who types in exactly what is proposed."""

    def __init__(self, params=None, plant=None, choices=None, limits=None, mode=None):
        self.p, self.plant = copy.deepcopy(params or drive_params()), plant or Plant()
        self.choices = {"ff": "accept", "goal": "accept", "large": "run", "squared": "done"} | (choices or {})
        self.ev = [{"type": "init", "engine": engine.ENGINE, "limits": limits or LIMITS} | ({"mode": mode} if mode else {})]
        self.state = engine.fold(self.ev)
        self.steps, self.known = [], (None, None)
        self.after_set = lambda s: None
        gain = drive_params()["x"]["P2.004"] * 38.7
        self.margins = lambda x: {"gm": 18.7 - 20 * math.log10(x["P2.004"] * (1 + x["P1.037"]) / gain), "pm": 67.0, "fc": 35.4, "fp": 151.9}

    def add(self, ev):
        no = engine.admissible(self.state, ev)
        if no:
            raise AssertionError(no)
        self.ev.append(ev)
        self.state = engine.apply(self.state, ev, len(self.ev))

    def params(self, d, vals, note=None):
        for q in GROUPS.get(d, (d,)):
            self.p[q].update(vals)
        self.add({"type": "params", "drive": d, "values": vals} | ({"note": note} if note else {}))

    def record(self, noise=None):
        s = self.step()
        self.add({"type": "record", "program": s["record"], "version": 2, "metrics": self.plant(s["record"], self.p),
                  "noise": self.plant.noise(s["record"], self.p) if noise is None else noise})

    def step(self):
        if self.known[0] is not self.state:
            self.known = self.state, engine.decide(self.state)
        return copy.deepcopy(self.known[1])

    def once(self):
        s = self.step()
        self.steps.append(s)
        k = s["kind"]
        if k == "READ":
            for d in DRIVES:
                self.add({"type": "params", "drive": d, "values": dict(self.p[d])})
        elif k == "SET":
            for d, c in s["set"].items():
                self.params(d, {p: v[1] for p, v in c.items()})
            self.after_set(self)
        elif k == "RECORD":
            self.record()
        elif k == "ANALYSIS":
            self.add({"type": "analysis", "drive": "x", "values": self.margins(self.p["x"])})
        elif k == "GATE":
            g = s["gate"]
            self.add({"type": "approve", "gate": g["name"], "choice": self.choices[g["name"]]})
        return s

    def run(self, until=None):
        for _ in range(MAX_STEPS):
            s = self.step()
            if s["kind"] in ("STOP", "WAIT", "DONE") or (until and until(s)):
                return s
            self.once()
        raise AssertionError("doesn't end")

    def sets(self, stage=None):
        return [s for s in self.steps if s["kind"] == "SET" and stage in (None, s["stage"])]

    def proposed(self, drive, param, stage=None):
        return [s["set"][drive][param][1] for s in self.sets(stage) if param in s["set"].get(drive, {})]

    def notes(self):
        return " ".join(t["text"] for t in engine.trace(self.state)["timeline"] if t["type"] == "note")


def stage(name):
    return lambda s: s["stage"] == name


def y_stage(name):
    """X goes through the same stages first."""
    return lambda s: s["stage"] == name and "y1" in s["set"]


class Setup(unittest.TestCase):
    def test_asks_for_everything_first(self):
        s = Session().step()
        self.assertEqual((s["kind"], s["stage"]), ("READ", "SETUP"))
        self.assertEqual(len(s["checks"]), 3)
        self.assertIn("P2.094", s["checks"][0])

    def test_one_item_per_step(self):
        p = drive_params(x={"P3.018": 0x00102000, "P1.068": 5, "P2.053": 7})
        p["y2"] |= {"P2.089": 28, "P1.037": 3.0}
        for d in DRIVES:
            p[d]["P2.094"] = 0x0090
        s = Session(p)
        end = s.run(stage("BASELINE"))
        self.assertEqual(end["kind"], "RECORD")
        titles = [x["title"] for x in s.sets()]
        self.assertEqual(len(titles), 5, titles)
        self.assertEqual(s.p["y1"], s.p["y2"])
        self.assertEqual((s.p["y1"]["P2.089"], s.p["y1"]["P1.037"]), (28, 3.0))          # the smaller one
        self.assertEqual(s.p["x"]["P3.018"], 0x2000)                                      # only digit B
        self.assertTrue(all(s.p[d]["P2.094"] == 0x1090 and s.p[d]["P1.068"] == 0 and s.p[d]["P2.053"] == 0 for d in DRIVES))

    def test_calculated_values_that_differ_need_manual_mode(self):
        p = drive_params()
        p["y2"]["P2.004"] = 170
        s = Session(p)
        s.run(stage("BASELINE"))
        self.assertEqual((s.p["y1"]["P2.004"], s.p["y2"]["P2.004"], s.p["y1"]["P2.032"], s.p["y2"]["P2.032"]), (163, 163, 0, 0))

    def test_deeper_notch_wins_as_a_pair(self):
        p = drive_params(y={"P2.032": 0}, x={"P2.032": 0})
        p["y2"] |= {"P2.023": 480, "P2.024": 12}
        s = Session(p)
        s.run(stage("BASELINE"))
        self.assertEqual([(s.p[d]["P2.023"], s.p[d]["P2.024"]) for d in ("y1", "y2")], [(480, 12)] * 2)

    def test_automatic_modes_are_left(self):
        s = Session(drive_params(x={"P2.032": 1}))
        s.run(stage("BASELINE"))
        self.assertEqual({s.p[d]["P2.032"] for d in DRIVES}, {0})


class Baseline(unittest.TestCase):
    def test_trouble_stops_and_void_goes_on(self):
        s = Session()
        s.run(lambda t: t["kind"] == "RECORD")
        s.record(noise=True)
        self.assertEqual(s.step()["kind"], "STOP")
        self.assertIn("whistling", s.step()["reason"])
        s.add({"type": "void", "index": len(s.ev), "reason": "Schraube fest"})
        self.assertEqual((s.step()["kind"], s.step()["record"]), ("RECORD", "x"))

    def test_disagreeing_runs_stop(self):
        s = Session()
        n = iter(range(100))
        s.plant.jitter = lambda: next(n) * 0.1
        self.assertEqual((s.run()["kind"], s.step()["stage"]), ("STOP", "BASELINE"))
        self.assertIn("don't match", s.step()["title"])

    def test_overshoot_of_the_untuned_machine_is_no_stop(self):
        s = Session(drive_params(x={"P2.089": 60}), Plant(max_crg={"x": 59, "y": math.inf}))
        self.assertNotEqual(s.run(stage("INERTIA"))["kind"], "STOP")

    def test_first_of_two_can_be_voided_and_the_second_counts(self):
        s = Session()
        s.run(lambda t: t["record"] == "y")
        n = len(s.ev)
        s.add({"type": "void", "index": n - 2, "reason": "x"})      # n - 1 is the answer that the gantry is square
        self.assertEqual(s.step()["record"], "x")
        s.record()
        self.assertEqual(s.step()["record"], "y")


class Manual(unittest.TestCase):
    def test_changed_gains_are_typed_back(self):
        s = Session()

        def drive(me):                    # the drive changes P2.004 when the mode changes
            if me.steps[-1]["stage"] == "MANUAL" and "P2.032" in me.steps[-1]["set"].get("x", {}):
                me.p["x"]["P2.004"] = 200
        s.after_set = drive
        s.run(lambda t: t["kind"] == "RECORD" and t["stage"] == "MANUAL")
        self.assertEqual(s.p["x"]["P2.004"], 226)
        self.assertEqual(s.sets("MANUAL")[-1]["set"], {"x": {"P2.004": [200, 226]}})

    def test_cleared_gains_are_typed_back(self):
        """The A3 of groot clears values when it changes to manual mode (Dec 22, 2026)."""
        for g, on in (("x", ("x",)), ("y", ("y1", "y2"))):
            s, before = Session(), {}

            def drive(me):
                for d in on:
                    if me.steps[-1]["stage"] == "MANUAL" and "P2.032" in me.steps[-1]["set"].get(d, {}):
                        before[d] = dict(me.p[d])
                        me.p[d].update({p: 0 for p in me.p[d] if p not in ("P2.032", "P2.047") + engine.NOT_WRITABLE})
                if "P2.032" in str(me.steps[-1]["set"]):
                    me.add({"type": "params", "drives": {q: dict(me.p[q]) for q in DRIVES}})
            s.after_set = drive
            end = s.run(lambda t: t["kind"] == "RECORD" and t["stage"] == "MANUAL" and t["record"] == g)
            self.assertEqual(end["kind"], "RECORD", end["reason"])
            for d in on:
                self.assertEqual({**s.p[d], "P2.031": 0}, {**before[d], "P2.031": 0})
                self.assertGreater(s.sets("MANUAL")[-1]["set"][d]["P2.004"][1], 0)

    def test_no_run_while_a_gain_is_0(self):
        s = Session()
        s.run(lambda t: t["kind"] == "RECORD")
        good = dict(s.p["x"])
        s.params("x", {"P2.000": 0, "P2.004": 0, "P2.089": 0}, note="so gelassen")
        end = s.step()
        self.assertEqual(end["kind"], "STOP")
        self.assertIn("X P2.004", end["reason"])
        s.params("x", good)
        self.assertEqual(s.step()["kind"], "RECORD")

    def test_other_lag_stops(self):
        s = Session()
        s.after_set = lambda me: me.plant.k.update(x=900.0)
        end = s.run()
        self.assertEqual((end["kind"], end["stage"]), ("STOP", "MANUAL"))
        self.assertIn("Lag of X", end["reason"])

    def test_trouble_goes_back_to_the_old_mode_and_stops(self):
        s = Session()
        s.plant.noise = lambda prog, p: p["x"]["P2.032"] == 0
        self.assertEqual((s.run()["kind"], s.p["x"]["P2.032"], s.p["y2"]["P2.032"]), ("STOP", 3, 3))

    def test_back_to_the_old_mode_restores_the_level(self):
        s = Session()
        level = s.p["x"]["P2.031"]
        s.plant.noise = lambda prog, p: p["x"]["P2.032"] == 0

        def drive(me):
            if "P2.032" in me.steps[-1]["set"].get("x", {}):
                me.params("x", {"P2.031": 1})
        s.after_set = drive
        self.assertEqual((s.run()["kind"], s.p["x"]["P2.032"], s.p["x"]["P2.031"]), ("STOP", 3, level))


class NoMotion(unittest.TestCase):
    def test_no_script_starts_motion(self):
        """Guido starts LinuxCNC and every program himself. Only exception (his decision, Dec 28, 2026): A alone, in auto_a.py, see test_auto.py."""
        for f in [*HERE.parent.glob("*.py"), *HERE.parents[1].glob("*.sh")]:
            if f.name == "auto_a.py":
                continue
            self.assertNotRegex(f.read_text(encoding="utf-8"), r"AUTO_RUN|\.mdi\(|\.jog\(|\bc\.home\(|STATE_ON|program\.run\b.*setp", f.name)


class Order(unittest.TestCase):
    def test_x_then_y_then_both(self):
        s = Session()
        s.run()
        seen = [x["record"] for x in s.steps if x["kind"] == "RECORD"]
        first = {p: seen.index(p) for p in ("x", "y", "xy", "validate")}
        self.assertEqual(sorted(first, key=first.get), ["x", "y", "xy", "validate"])
        self.assertEqual(set(seen[:first["y"]]), {"x"})
        k = next(i for i, x in enumerate(s.steps) if x["record"] == "y")
        self.assertEqual([x["gate"]["name"] for x in s.steps[:k] if x["gate"]], ["squared"])      # Guido, Dec 22: square first
        self.assertEqual(set(seen[first["y"]:first["xy"]]), {"y"})
        for x in s.sets():
            if x["stage"] in ("MANUAL", "INERTIA", "SPEED"):
                self.assertIn(set(x["set"]), ({"x"}, {"y1", "y2"}))


class Analysis(unittest.TestCase):
    def asked(self, s):
        return [(i, x["stage"]) for i, x in enumerate(s.steps) if x["kind"] == "ANALYSIS"]

    def test_asked_at_the_start_and_when_the_loop_has_changed(self):
        s = Session()
        self.assertEqual(s.run()["kind"], "DONE")
        self.assertEqual([x for _, x in self.asked(s)], ["BASELINE", "SPEED"])           # P2.089 and friction need no new one

    def test_not_for_the_gantry(self):
        s = Session()
        s.run(lambda t: t["kind"] == "ANALYSIS")
        self.assertIn("X only", engine.admissible(s.state, {"type": "analysis", "drive": "y1", "values": None, "reason": "x"}))

    def test_gain_margin_limits_the_speed_gain(self):
        s = Session()
        gain = 226 * 38.7
        s.margins = lambda x: {"gm": 11.0 - 20 * math.log10(x["P2.004"] * (1 + x["P1.037"]) / gain), "pm": 60.0, "fc": 35.0, "fp": 150.0}
        s.run(y_stage("SPEED"))
        self.assertAlmostEqual(s.p["x"]["P2.004"], 226 * 10 ** (1 / 20), delta=1)         # 1 dB left

    def test_small_phase_margin_takes_gain_back_and_then_stops(self):
        s = Session()
        s.margins = lambda x: {"gm": 20.0, "pm": 60.0 if x["P2.004"] < 260 else 30.0, "fc": 35.0, "fp": 150.0}
        s.run(y_stage("SPEED"))
        self.assertLess(s.p["x"]["P2.004"], 260)
        s = Session()
        s.margins = lambda x: {"gm": 20.0, "pm": 20.0, "fc": 35.0, "fp": 150.0}
        end = s.run()
        self.assertEqual((end["kind"], end["stage"]), ("STOP", "SPEED"))
        self.assertIn("phase margin 20", end["reason"])

    def test_skipping_goes_on(self):
        s = Session()
        s.margins = lambda x: None
        add = s.add
        s.add = lambda ev: add(ev | {"reason": "no laptop"} if ev["type"] == "analysis" else ev)
        self.assertEqual(s.run()["kind"], "DONE")

    def test_inertia_of_the_drive_software_is_only_compared(self):
        for jl, text in ((38.3, "fit together"), (25.0, "a difference of")):
            s, base = Session(), Session().margins
            s.margins = lambda x: base(x) | {"inertia": jl}
            s.run(y_stage("SPEED"))
            self.assertIn(text, s.notes())
            self.assertAlmostEqual(s.p["x"]["P1.037"], 37.7, delta=0.1)


class Inertia(unittest.TestCase):
    def test_steps_are_limited(self):
        s = Session(drive_params(y={"P1.037": 0.5}))
        s.run(y_stage("SPEED"))
        v = [0.5] + s.proposed("y1", "P1.037", "INERTIA")
        self.assertGreater(len(v), 2)
        for a, b in zip(v, v[1:]):
            self.assertLessEqual((1 + b) / (1 + a), LIMITS["inertia_step"] + 1e-9)
        self.assertLessEqual(abs(v[-1] - 5.5), 0.15 * (1 + v[-1]))

    def test_real_bandwidth_never_jumps_over_the_target(self):
        p = drive_params(x={"P1.037": 2.0, "P2.004": 500, "P2.000": 35, "P2.006": 50})
        s = Session(p)
        s.run(stage("SPEED"))
        self.assertGreater(s.p["x"]["P1.037"], 30)
        self.assertLessEqual(s.p["x"]["P2.004"] * (1 + s.p["x"]["P1.037"]) / 37.9, 315)

    def test_unsure_measurement_keeps_the_value(self):
        s = Session(plant=Plant(inertia_ok=False))
        s.run(stage("SPEED"))
        self.assertEqual(s.sets("INERTIA"), [])
        self.assertIn("can't be measured reliably", s.notes())

    def test_trouble_reverts_and_then_keeps_the_real_gain(self):
        s = Session(plant=Plant(max_gain={"x": math.inf, "y": 120.0}))
        s.run(y_stage("SPEED"))
        self.assertAlmostEqual(s.p["y1"]["P1.037"], 5.5, delta=1.0)
        self.assertLessEqual(s.p["y1"]["P2.004"] * (1 + s.p["y1"]["P1.037"]) / 6.5, 120)


class Speed(unittest.TestCase):
    def test_reaches_the_target_in_steps(self):
        s = Session()
        s.run(stage("POSITION"))
        v = [226] + s.proposed("x", "P2.004", "SPEED")
        self.assertEqual(v[-1], 314)
        self.assertTrue(all(b <= a * 1.2 + 1e-9 for a, b in zip(v, v[1:])))
        for d in DRIVES:
            self.assertEqual(s.p[d]["P2.006"], 50)
            self.assertLessEqual(s.p[d]["P2.025"], 1000 / (8 * engine.bw(314)))
            self.assertLessEqual(s.p[d]["P2.049"], 1000 / (8 * engine.bw(314)))

    def test_backoff_after_the_limit(self):
        s = Session(plant=Plant(max_gain={"x": math.inf, "y": 250.0}))
        s.run(stage("POSITION"))
        v = s.proposed("y1", "P2.004", "SPEED")
        bad = max(v)
        self.assertGreater(bad, 250)
        self.assertEqual(v[-1], max(163, math.floor(0.7 * bad)))
        self.assertEqual(v.count(bad), 1)
        self.assertEqual(s.p["x"]["P2.004"], 314)               # X is not affected

    def test_start_value_is_the_floor(self):
        s = Session(plant=Plant(max_gain={"x": 230.0, "y": math.inf}))
        s.run(stage("POSITION"))
        self.assertEqual({p: s.p["x"][p] for p in ("P2.004", "P2.006", "P2.025", "P2.049")},
                         {"P2.004": 226, "P2.006": 36, "P2.025": 3.4, "P2.049": 3.4})

    def test_notch_limits_the_bandwidth(self):
        s = Session(drive_params(x={"P2.023": 80, "P2.024": 10}))
        s.run(stage("POSITION"))
        self.assertLessEqual(2 * engine.bw(s.p["x"]["P2.004"]), 80)

    def test_too_much_integral_is_reduced(self):
        s = Session(drive_params(x={"P2.004": 320, "P2.006": 200}))
        s.run(stage("POSITION"))
        self.assertEqual((s.p["x"]["P2.004"], s.p["x"]["P2.006"]), (320, 51))

    def test_persisting_trouble_stops(self):
        s = Session()
        s.plant.noise = lambda prog, p: any(x["stage"] == "SPEED" for x in s.steps)
        end = s.run()
        self.assertEqual((end["kind"], end["stage"]), ("STOP", "SPEED"))
        self.assertIn("although the change was taken back", end["title"])


class Position(unittest.TestCase):
    def test_same_on_all_drives_and_a_quarter(self):
        s = Session()
        s.run(stage("MATCH"))
        self.assertEqual({(s.p[d]["P2.000"], s.p[d]["P2.089"]) for d in DRIVES}, {(78, 78)})
        v = [40] + s.proposed("y1", "P2.000", "POSITION")
        self.assertTrue(all(b <= a * 1.3 + 1e-9 for a, b in zip(v, v[1:])))

    def test_limit_keeps_the_last_clean_value(self):
        s = Session(plant=Plant(max_kpp=60))
        s.run(stage("MATCH"))
        self.assertLessEqual(s.p["x"]["P2.000"], 60)
        bad = [v for v in s.proposed("x", "P2.000") if v > 60]
        self.assertEqual(len(bad), 1)


class MatchAndResponse(unittest.TestCase):
    def test_slower_group_is_raised(self):
        s = Session(plant=Plant(k={"x": 855.0, "y": 1000.0}))
        s.run(stage("VALIDATE"))
        up = s.sets("MATCH")[0]
        self.assertEqual(set(up["set"]), {"y1", "y2"})
        self.assertLessEqual(abs(855 / s.p["x"]["P2.089"] - 1000 / s.p["y1"]["P2.089"]), 0.5)

    def test_faster_group_is_lowered_at_the_cap(self):
        s = Session(drive_params(), Plant(k={"x": 855.0, "y": 2500.0}, extra=0.0))
        s.run()
        self.assertLess(min(s.proposed("x", "P2.089", "MATCH")), 78)
        self.assertLessEqual(s.p["y1"]["P2.089"], 2 * s.p["y1"]["P2.000"])

    def test_tolerance(self):
        self.assertAlmostEqual(engine.lag_tolerance(LIMITS["goals"], LIMITS), 0.5)

    def test_judging(self):
        g = LIMITS["goals"]
        self.assertEqual([(engine.goal_for(f, g) or {}).get("um") for f in (1500, 1501, 3000, 6000, 8000)], [30, 30, 100, 100, None])

    def test_response_raises_until_the_goal(self):
        s = Session(limits={**LIMITS, "goals": [{"name": "a", "um": 6, "feed": 6000}]})
        s.run(stage("VALIDATE"))
        self.assertTrue(s.sets("RESPONSE"))
        self.assertTrue(all(s.p[d]["P2.089"] <= 2 * s.p[d]["P2.000"] for d in DRIVES))

    def test_overshoot_is_found_by_the_single_axis_programs(self):
        s = Session(plant=Plant(max_crg={"x": 70, "y": math.inf}))
        end = s.run()
        self.assertEqual(end["kind"], "DONE")
        self.assertLessEqual(s.p["x"]["P2.089"], 70)
        self.assertTrue(s.sets("CHECK"))


class Gate(unittest.TestCase):
    def hard(self, choice, **kw):
        lim = {**LIMITS, "goals": [{"name": "a", "um": 3, "feed": 6000}]}
        s = Session(plant=Plant(**kw), choices={"ff": choice, "goal": "accept"}, limits=lim)
        return s, s.run()

    def test_accept(self):
        s, end = self.hard("accept")
        self.assertEqual((end["kind"], end["title"]), ("DONE", "Finished, goal not reached"))
        self.assertTrue(s.p["x"]["P2.094"] & TWO_DOF)

    def test_feedforward_reaches_it(self):
        s, end = self.hard("try-ff")
        self.assertEqual((end["kind"], end["title"]), ("DONE", "Finished"))
        self.assertFalse(any(s.p[d]["P2.094"] & TWO_DOF for d in DRIVES))
        self.assertEqual({s.p[d]["P2.026"] for d in DRIVES}, {s.p["x"]["P2.006"]})
        self.assertEqual({s.p[d]["P2.094"] & 0xFFF for d in DRIVES}, {0x090})            # the other bits stay

    def test_worse_feedforward_goes_back(self):
        s, end = self.hard("try-ff", max_pfg=60)
        self.assertEqual(end["kind"], "DONE")
        self.assertTrue(all(s.p[d]["P2.094"] & TWO_DOF and s.p[d]["P2.002"] == 0 and s.p[d]["P2.026"] == 0 for d in DRIVES))

    def test_wrong_answers_are_refused(self):
        lim = {**LIMITS, "goals": [{"name": "a", "um": 3, "feed": 6000}]}
        s = Session(limits=lim)
        s.run(lambda t: t["kind"] == "GATE" and t["stage"] != "SQUARE")
        for gate, choice in (("ff", "ja"), ("goal", "accept")):
            self.assertIsNotNone(engine.admissible(s.state, {"type": "approve", "gate": gate, "choice": choice}))

    def test_easier_goal_opens_the_gate(self):
        lim = {**LIMITS, "goals": [{"name": "a", "um": 3, "feed": 6000}]}
        s = Session(limits=lim)
        s.run(lambda t: t["kind"] == "GATE" and t["stage"] != "SQUARE")
        s.add({"type": "goal", "um": 80, "feed": 6000})
        self.assertEqual(s.step()["stage"], "VALIDATE")

    def test_goal_at_any_time(self):
        full = Session()
        full.run()
        for n in range(1, len(full.ev) + 1):                # after every event of a session
            s = Session()
            while len(s.ev) < n and s.step()["kind"] != "DONE":
                s.once()
            ev = {"type": "goal", "um": 8, "feed": 6000}
            if engine.admissible(s.state, ev):
                self.assertEqual(s.step()["kind"], "SET")
                continue
            s.add(ev)
            self.assertEqual(s.run()["kind"], "DONE")

    def test_stricter_goal_after_done(self):
        s = Session()
        self.assertEqual(s.run()["kind"], "DONE")
        s.add({"type": "goal", "um": 5, "feed": 6000})
        self.assertEqual(s.step()["stage"], "RESPONSE")
        self.assertIn(s.run()["kind"], ("DONE",))


class Friction(unittest.TestCase):
    def test_raised_until_the_bump_is_gone(self):
        s = Session(plant=Plant(bump={"x": 30.0, "y": 0.0}))
        self.assertEqual(s.run()["kind"], "DONE")
        self.assertEqual(s.proposed("x", "P1.062"), [7, 9, 11])
        self.assertEqual(s.proposed("y1", "P1.062"), [])

    def test_no_gain_goes_one_step_back(self):
        p = Plant(bump={"x": 0.0, "y": 0.0})
        p.friction["y"] = 11.0
        orig = p.__class__.__call__

        class Stuck(Plant):
            def __call__(self, program, params):
                m = orig(self, program, params)
                for c in (m["contour"] or {}).get("circles", []):
                    c["quad_y_um"] = 20.0
                return m
        s = Session(plant=Stuck())
        self.assertEqual(s.run()["kind"], "DONE")
        self.assertEqual(s.p["y1"]["P1.062"], 0)
        self.assertEqual(s.proposed("y1", "P1.062"), [6, 0])

    def test_never_above_measured_friction(self):
        s = Session(plant=Plant(bump={"x": 90.0, "y": 90.0}, friction={"x": 40.0, "y": 8.0}))
        s.run()
        self.assertLessEqual(max(s.proposed("x", "P1.062")), 25)
        self.assertLessEqual(max(s.proposed("y1", "P1.062")), 8)


class Validate(unittest.TestCase):
    def test_done_with_defaults(self):
        s = Session()
        self.assertEqual((s.run()["kind"], s.step()["title"]), ("DONE", "Finished"))
        self.assertLess(len(s.ev), 70)

    def test_large_range_only_after_a_clean_small_one_and_a_yes(self):
        s = Session(choices={"large": "skip"})
        gate = s.run(lambda t: (t["gate"] or {}).get("name") == "large")
        self.assertNotIn("validate", [x["record"] for x in s.steps])
        self.assertIn("±100", gate["reason"])
        end = s.run()
        self.assertEqual((end["kind"], [x for x in s.steps if x["record"] == "validate"]), ("DONE", []))
        self.assertIn("in the middle", end["reason"])

    def test_large_range_one_axis_after_the_other_then_both(self):
        s = Session()
        s.run(lambda t: (t["gate"] or {}).get("name") == "large")
        k = len(s.steps)
        self.assertFalse([x for x in s.steps if "large" in (x["record"] or "")])
        self.assertEqual(s.run()["kind"], "DONE")
        seen = [x["record"] for x in s.steps[k:] if x["kind"] == "RECORD"]
        self.assertEqual(seen, ["x_large", "y_large", "validate", "validate"])

    def test_trouble_in_the_large_range_stops_before_the_next_program(self):
        s = Session()
        s.run(lambda t: t["record"] == "y_large")
        s.plant.max_gain["y"] = 0
        end = s.run()
        self.assertEqual((end["kind"], end["stage"]), ("STOP", "VALIDATE"))
        self.assertNotIn("validate", [x["record"] for x in s.steps])

    def test_one_bad_place_asks(self):
        s = Session(plant=Plant(place3=95.0))
        end = s.run(lambda t: t["kind"] == "GATE" and t["gate"]["name"] not in ("large", "squared"))
        self.assertEqual(end["gate"]["name"], "goal")
        self.assertIn("(520, 1000)", end["reason"])


class Ledger(unittest.TestCase):
    def test_deviation_waits_and_note_starts_again(self):
        s = Session()
        s.run(stage("SPEED"))
        self.assertEqual(s.step()["kind"], "SET")
        s.params("x", {"P2.004": 300})
        w = s.step()
        self.assertEqual(w["kind"], "WAIT")
        self.assertIn("300", w["reason"])
        s.params("x", {"P2.004": 271})
        self.assertEqual(s.step()["kind"], "SET")           # the rest of the package is still open
        s.params("x", {"P2.004": 300}, note="on purpose")
        self.assertEqual((s.step()["stage"], s.step()["record"]), ("BASELINE", "x"))
        self.assertEqual(s.run()["kind"], "DONE")

    def test_unasked_change_waits(self):
        s = Session()
        s.run(lambda t: t["kind"] == "RECORD")
        s.params("y1", {"P2.089": 31})
        self.assertEqual(s.step()["kind"], "WAIT")
        s.params("y1", {"P2.089": 30})
        self.assertEqual(s.step()["kind"], "RECORD")

    def test_one_gantry_side_is_not_enough(self):
        s = Session()
        s.run(lambda t: t["stage"] == "INERTIA" and t["kind"] == "SET")
        new = s.step()["set"]["y1"]["P1.037"][1]
        s.params("y1", {"P1.037": new})
        left = s.step()
        self.assertEqual((left["kind"], list(left["set"])), ("SET", ["y2"]))

    def test_void_only_while_nothing_was_built_on_it(self):
        s = Session()
        s.run(stage("SPEED"))
        with self.assertRaises(engine.StateError):
            engine.apply(s.state, {"type": "void", "index": 5, "reason": "x"}, 99)

    def test_other_program_version(self):
        s = Session()
        s.run(lambda t: t["kind"] == "RECORD")
        ev = {"type": "record", "program": "x", "version": 1, "metrics": s.plant("x", s.p), "noise": False}
        self.assertIn("program version", engine.admissible(s.state, ev))
        self.assertEqual(engine.decide(engine.apply(s.state, ev, 99))["kind"], "WAIT")

    def test_values_outside_the_manual_are_refused(self):
        for p, v in (("P2.000", "2048"), ("P2.089", "0"), ("P2.090", "499"), ("P2.004", "1.5"), ("P1.037", "1.55"), ("P2.094", "1090"),
                     ("P2.023", "49"), ("P9.999", "1"), ("P2.004", "nan")):
            with self.assertRaises(engine.StateError, msg=p):
                engine.parse_value(p, v)
        self.assertEqual(engine.parse_value("P1.037", "37,7"), 37.7)
        self.assertEqual(engine.parse_value("P2.094", "0x1090"), 0x1090)


class Abort(unittest.TestCase):
    """The user stopped the run because of noise or shaking: no recording, but the change must come back."""

    def test_change_is_taken_back(self):
        s = Session()
        s.run(lambda t: t["stage"] == "SPEED" and t["kind"] == "RECORD")
        bad = s.p["x"]["P2.004"]
        s.add({"type": "abort", "program": "x", "reason": "loud"})
        t = s.step()
        self.assertEqual((t["kind"], t["record"]), ("SET", "x"))
        self.assertIn("loud", t["reason"])
        self.assertLess(t["set"]["x"]["P2.004"][1], bad)
        self.assertEqual(s.run()["kind"], "DONE")
        self.assertLess(s.p["x"]["P2.004"], bad)

    def test_at_every_place(self):
        done = Session()
        done.run()
        n = sum(x["kind"] == "RECORD" for x in done.steps)
        for k in range(n):
            s, seen = Session(), 0
            while True:
                t = s.step()
                if t["kind"] == "RECORD":
                    if seen == k:
                        s.add({"type": "abort", "program": t["record"], "reason": "loud"})
                        break
                    seen += 1
                s.once()
            last = s.steps[-1]["kind"] if s.steps else None
            self.assertIn(s.step()["kind"], ("SET",) if last == "SET" and s.step()["stage"] != "MANUAL" else ("SET", "STOP"), k)
            self.assertIn(s.run()["kind"], ("DONE", "STOP"), k)

    def test_only_while_a_recording_is_due(self):
        self.assertIn("No recording", engine.admissible(Session().state, {"type": "abort", "program": "x", "reason": "loud"}))


class ReviewFindings(unittest.TestCase):
    def test_machine_stays_off_until_the_gains_are_read_again(self):
        s = Session()
        s.run(stage("MANUAL"))
        t = s.step()
        self.assertEqual(t["set"]["x"]["P2.047"], [1, 0])
        self.assertIsNone(t["record"])                          # no program follows directly: tune.py must not say "on"

    def test_auto_notch_is_switched_off_in_manual_mode(self):
        s = Session(drive_params(x={"P2.032": 0}, y={"P2.032": 0}))
        s.once()
        t = s.step()
        self.assertEqual((t["stage"], [c for c in t["set"]["y1"]]), ("SETUP", ["P2.047"]))
        s.once()
        self.assertEqual(s.step()["kind"], "READ")

    def test_2dof_is_not_switched_on_with_a_wild_response_gain(self):
        s = Session(drive_params(x={"P2.032": 0, "P2.047": 0, "P2.094": 0x90, "P2.089": 400}, y={"P2.032": 0, "P2.047": 0}))
        s.run(stage("BASELINE"))
        self.assertEqual(s.p["x"]["P2.089"], 56)

    def test_known_limit_of_p2089_holds_in_position(self):
        s = Session()
        s.run(stage("POSITION"))
        run = engine.Run(s.state)
        run.cur, run.caps = copy.deepcopy(s.p), {"x": {"P2.089": 78}, "y": {}}
        got = []
        run.try_change = lambda st, ti, re, ch, pr, **kw: (got.append(ch), [run.cur[d].update(c) for d, c in ch.items()])
        run.position()
        self.assertTrue(got)
        self.assertLess(max(c["P2.089"] for ch in got for c in ch.values()), 78)
        self.assertEqual({run.cur[d]["P2.000"] for d in DRIVES}, {78})

    def test_words_of_the_abort_reason_do_not_matter(self):
        out = []
        for why in ("Loud shaking", "shaking, strong overshoot"):
            s = Session()
            s.run(lambda t: t["stage"] == "CHECK" and t["kind"] == "RECORD")
            s.add({"type": "abort", "program": s.step()["record"], "reason": why})
            out.append(s.step()["set"])
        self.assertEqual(out[0], out[1])
        self.assertIn("P2.000", out[0]["x"])


class Random(unittest.TestCase):
    """Thousands of steps on random machines: ranges, step limits, Y1 = Y2, nothing twice, always an end."""

    def check(self, s, step, before, bad):
        """before = values in the drives when the step was proposed, bad = values that had caused trouble."""
        after = copy.deepcopy(before)
        for d, c in step["set"].items():
            for p, (a, b) in c.items():
                self.assertEqual(before[d][p], a)
                self.assertNotEqual(a, b)
                self.assertEqual(engine.check_value(p, b), b)
                after[d][p] = b
        apart = {p for p in s.p["x"] if after["y1"][p] != after["y2"][p]}
        if step["stage"] == "SETUP":                       # may still be about to remove a difference that was there
            apart -= {p for p in s.p["x"] if before["y1"][p] != before["y2"][p] and p not in step["set"].get("y1", {})}
        self.assertEqual(apart, set(), step["title"])
        self.assertRegex(step["reason"], r"\w")
        if step["stage"] in ("SETUP", "MANUAL"):
            return
        self.assertEqual(step["set"].get("y1"), step["set"].get("y2"))
        back = any(all(after[d] == old[d] for d in DRIVES) for old in s.seen)
        for d in DRIVES:
            b, a, g = before[d], after[d], d[0]
            gain = (a["P2.004"] * (1 + a["P1.037"])) / (b["P2.004"] * (1 + b["P1.037"]))
            self.assertLessEqual(gain, LIMITS["inertia_step"] * (1 + 1e-9) + 1 / b["P2.004"])
            if step["stage"] == "SPEED":
                self.assertLessEqual(a["P2.004"], max(b["P2.004"] * LIMITS["speed_step"] + 1e-9, b["P2.004"] + 1))
            if back:
                continue
            self.assertLessEqual(a["P2.000"], max(1, a["P2.004"] / 4) if a["P2.000"] != b["P2.000"] or a["P2.004"] < b["P2.004"] else 9999)
            if a["P2.089"] > b["P2.089"]:
                self.assertLessEqual(a["P2.089"], 2 * a["P2.000"])
                self.assertLessEqual(a["P2.089"], max(b["P2.089"] * 1.3 + 1e-9, b["P2.089"] + 1))
            if a["P2.004"] > b["P2.004"]:
                self.assertTrue(all(a[hz] >= 2 * engine.bw(a["P2.004"]) - 1e-6 for hz, db in NOTCHES if a[db]))
                self.assertLess(a["P2.004"] * (1 + a["P1.037"]), bad.get((g, "gain"), math.inf))
            for p in ("P1.062", "P2.000", "P2.089", "P2.002"):
                if a[p] > b[p]:
                    self.assertLess(a[p], bad.get((g, p), math.inf), (p, step["title"]))

    def one(self, rnd):
        kvp = {g: rnd.randint(20, 900) for g in GROUPS}
        ini = {g: {"P2.004": kvp[g], "P2.000": rnd.randint(5, 200), "P2.006": rnd.randint(5, 300), "P2.089": rnd.randint(5, 300),
                   "P1.037": rnd.randint(0, 600) / 10, "P2.032": rnd.choice([0, 0, 2, 3, 3, 3, 1]), "P1.062": rnd.choice([0, 0, 5]),
                   "P2.025": rnd.randint(0, 60) / 10, "P2.049": rnd.randint(0, 60) / 10,
                   "P2.023": rnd.randint(50, 1500), "P2.024": rnd.choice([0, 0, 10])} for g in GROUPS}
        p = drive_params(**ini)
        if rnd.random() < 0.3:
            p["y2"]["P2.004"] += 7
        lose = rnd.choice([0, 0, 0, 0.02])

        def big():
            return rnd.choice([math.inf, math.inf, rnd.uniform(30, 400)])
        plant = Plant(j={"x": rnd.uniform(0, 80), "y": rnd.uniform(0, 30)}, max_gain={"x": big(), "y": big()},
                      max_crg={"x": big(), "y": big()}, max_kpp=big(), max_pfg=rnd.choice([40, 60, 80, 95, 101]),
                      friction={"x": rnd.uniform(2, 40), "y": rnd.uniform(2, 40)}, bump={"x": rnd.uniform(-30, 60), "y": rnd.uniform(-30, 60)},
                      k={"x": rnd.uniform(500, 1500), "y": rnd.uniform(500, 1500)}, extra=rnd.choice([0, 0, 20, 60]),
                      jitter=lambda: rnd.uniform(-0.04, 0.04), noise=lambda *_: rnd.random() < lose, inertia_ok=rnd.random() < 0.9)
        s = Session(p, plant, {"ff": rnd.choice(["accept", "try-ff"]), "goal": "accept"})
        s.seen, bad = [], {}
        for n in range(MAX_STEPS):
            before = copy.deepcopy(s.p)
            step = s.step()
            self.assertIn(step["kind"], engine.KINDS)
            if step["kind"] in ("DONE", "STOP"):
                return s, step
            self.assertNotEqual(step["kind"], "WAIT", step["reason"])
            if step["kind"] == "SET":
                self.check(s, step, before, bad)
            s.once()
            if step["kind"] == "RECORD":
                r = [t for t in engine.trace(s.state)["timeline"] if t["type"] == "record"]
                if r and r[-1]["trouble"] and len(s.steps) > 1 and s.steps[-2]["kind"] == "SET":
                    last = s.steps[-2]
                    for d, c in last["set"].items():
                        ups = {p: b for p, (a, b) in c.items() if b > a and p in ("P1.062", "P2.000", "P2.089", "P2.002")}
                        if len(ups) == 1:
                            k, v = next(iter(ups.items()))
                            bad[d[0], k] = min(v, bad.get((d[0], k), math.inf))
                        if last["stage"] == "SPEED" and c.get("P2.004", [0, 0])[1] > c.get("P2.004", [0, 0])[0]:
                            v = c["P2.004"][1] * (1 + s.p[d]["P1.037"])
                            bad[d[0], "gain"] = min(v, bad.get((d[0], "gain"), math.inf))
                else:
                    s.seen.append(copy.deepcopy(s.p))
        self.fail("no end after %d steps: %s" % (MAX_STEPS, [x["title"] for x in s.steps[-12:]]))

    def test_random_machines(self):
        rnd = random.Random(20261222)
        ends, steps, longest = {}, 0, 0
        for _ in range(int(os.environ.get("GUIDE_RANDOM", 120))):
            s, end = self.one(rnd)
            ends[end["kind"]] = ends.get(end["kind"], 0) + 1
            steps += len(s.steps)
            longest = max(longest, len(s.steps))
        self.assertGreater(steps, 3000)
        self.assertGreater(ends.get("DONE", 0), 20, ends)
        self.assertGreater(ends.get("STOP", 0), 5, ends)
        self.assertLess(longest, 200)

    def test_same_events_same_decisions(self):
        a, b = (Session(plant=Plant(bump={"x": 30.0, "y": 25.0})) for _ in range(2))
        a.run()
        b.run()
        self.assertEqual([engine.canonical(x) for x in a.steps], [engine.canonical(x) for x in b.steps])
        state = None
        for n, ev in enumerate(json.loads(json.dumps(a.ev)), 1):       # stepwise, from JSON
            state = engine.apply(state, ev, n)
        self.assertEqual(engine.canonical(engine.decide(state)), engine.canonical(a.step()))


class Lead(unittest.TestCase):
    """Claude picks the values. The stand-ins here follow the rules, propose at random, or try to break the limits."""

    def session(self, plant=None, params=None, who=None):
        s = Session(params, plant)
        s.ev = [{**s.ev[0], "lead": "claude"}]
        s.state, s.who, s.refused = engine.fold(s.ev), who or self.follow, 0
        once = s.once

        def step():
            t = s.step()
            if t["kind"] != "PROPOSE":
                return once()
            s.steps.append(t)
            s.add({"type": "propose", "reason": "Test", **s.who(s, t["lead"])})
            return t
        s.once = step
        return s

    @staticmethod
    def follow(s, lead):
        """What the rules say, as far as it is allowed in one step."""
        new = {g: {p: min(max(v[1], lead["range"][g][p][0]), lead["range"][g][p][1]) for p, v in lead["rule"]["set"].get(GROUPS[g][0], {}).items()
                   if p in lead["range"][g]} for g in lead["base"]}
        ev = {"set": {g: c for g, c in new.items() if c}, "predict": {"lag_x": 15}}
        if ev["set"] and not engine.check_proposal(lead, ev):
            return ev
        return {"done": True} if not lead["open"] else {"set": {lead["part"]: {"P1.037": lead["range"][lead["part"]]["P1.037"][lead["base"][lead["part"]]["P1.037"] < s.plant.j[lead["part"]]]}},
                                                        "predict": {"vib_y": 1}}

    def test_reaches_the_end(self):
        s = self.session()
        end = s.run()
        self.assertEqual(end["kind"], "DONE", end["reason"])
        self.assertIn("Claude proposed", " ".join(end["checks"]))
        self.assertEqual({x["stage"] for x in s.sets()} & {"INERTIA", "SPEED", "POSITION", "MATCH", "RESPONSE", "FF", "FRICTION"}, set())
        parts = [x["lead"]["part"] for x in s.steps if x["kind"] == "PROPOSE"]
        self.assertEqual(sorted(parts, key=["x", "y", "xy"].index), parts)
        self.assertTrue(all(x["lead"]["rule"]["title"] for x in s.steps if x["kind"] == "PROPOSE"))

    def first(self, part="x"):
        s = self.session()
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == part)
        return s, s.step()["lead"]

    def refuse(self, lead, new, text, **ev):
        out = " ".join(engine.check_proposal(lead, {"set": new, **ev}))
        self.assertIn(text, out)

    def test_limits_per_step(self):
        s, lead = self.first()
        b = lead["base"]["x"]
        for p, f in (("P2.004", 1.21), ("P2.006", 1.3), ("P2.000", 1.3), ("P2.089", 1.3), ("P2.004", 0.7), ("P2.089", 0.7)):
            self.refuse(lead, {"x": {p: math.ceil(b[p] * f) if f > 1 else int(b[p] * f)}}, "only")
        self.refuse(lead, {"y": {"P2.004": 100}} if "y" in lead["base"] else {"x": {"P1.062": 2}}, "not released")
        self.refuse(lead, {"x": {p: lead["range"]["x"][p][0] for p in ("P2.004", "P2.006", "P2.000", "P2.089")}}, "At most 3")
        self.refuse(lead, {"x": {"P2.004": b["P2.004"]}}, "Nothing would change")
        self.assertIsNotNone(engine.admissible(s.state, {"type": "propose", "reason": "x", "set": {"x": {"P2.004": 900}}, "predict": {"lag_x": 1}}))
        self.assertIsNotNone(engine.admissible(s.state, {"type": "propose", "reason": "x", "set": {"x": {"P2.004": b["P2.004"] + 1}}}))      # no prediction
        self.assertIsNotNone(engine.admissible(s.state, {"type": "propose", "reason": " ", "set": {"x": {"P2.004": b["P2.004"] + 1}}, "predict": {"lag_x": 1}}))

    def test_gain_product(self):
        lead = copy.deepcopy(self.first("y")[1])
        b = lead["base"]["y"]
        b.update({"P1.037": 3.0, "P2.004": 100, "P2.000": 20, "P2.089": 20, "P2.006": 10, "P2.025": 1.0, "P2.049": 1.0})
        lead["range"]["y"].update({"P1.037": [2.2, 4.0], "P2.004": [80, 120]})
        lead["gain_max"]["y"] = 1e9
        self.assertEqual(engine.check_proposal(lead, {"set": {"y": {"P2.004": 120}}}), [])
        self.refuse(lead, {"y": {"P2.004": 120, "P1.037": 3.8}}, "rises by")
        lead["gain_max"]["y"] = 420
        self.refuse(lead, {"y": {"P2.004": 110}}, "at most 420")

    def test_trouble_goes_back_and_isnt_tried_again(self):
        s = self.session(plant=Plant(max_gain={"x": 240, "y": math.inf}))
        s.run(lambda t: t["kind"] == "SET" and "ake Claude's change back" in t["title"])
        bad = {p: v[0] for p, v in s.step()["set"]["x"].items()}
        s.run(lambda t: t["kind"] == "PROPOSE")
        lead = s.step()["lead"]
        self.assertEqual(lead["trouble_left"], engine.LEAD["trouble"] - 1)
        self.assertTrue(engine.check_proposal(lead, {"set": {"x": bad}}))
        self.assertEqual(s.run()["kind"], "DONE")

    def test_random_proposals_never_leave_the_limits(self):
        sys.path.insert(0, str(HERE.parents[1]))
        import tune
        import write_params
        rnd = random.Random(7)

        def wild(s, lead):
            for _ in range(200):
                g = rnd.choice(list(lead["base"]))
                names = rnd.sample(list(lead["range"][g]), rnd.randint(1, 3))
                new = {}
                for p in names:
                    lo, hi = lead["range"][g][p]
                    new[p] = round(rnd.uniform(lo * 0.5, hi * 1.5 + 1), 1) if PARAMS[p][2] == "dec" else rnd.randint(int(lo * 0.5), int(hi * 1.5) + 1)
                    if rnd.random() < 0.8:
                        new[p] = rnd.choice([lo, hi])
                ev = {"type": "propose", "reason": "wild", "set": {g: new}, "predict": {"lag_x": 10}}
                if rnd.random() < 0.1:
                    ev = {"type": "propose", "reason": "back", "back": rnd.choice(lead["proven"])}
                if rnd.random() < 0.05 and lead["part"] == "xy":
                    ev = {"type": "propose", "reason": "um", "two_dof": not lead["two_dof"], "predict": {"error": 90}}
                if engine.admissible(s.state, ev) is None:
                    return ev
                s.refused += 1
            return {"done": True} if not lead["open"] else {"back": lead["proven"][-1]}
        ends, refused = [], 0
        for k in range(int(os.environ.get("GUIDE_RANDOM", 12))):
            big = lambda: rnd.choice([math.inf, rnd.uniform(60, 400)])
            s = self.session(Plant(max_gain={"x": big(), "y": big()}, max_crg={"x": big(), "y": big()}, max_kpp=big(), jitter=lambda: rnd.uniform(-0.03, 0.03)), who=wild)
            for _ in range(400):
                t = s.step()
                if t["kind"] in ("DONE", "STOP", "WAIT"):
                    break
                if t["kind"] == "SET" and t["stage"] == "LEAD":
                    self.assertEqual(t["set"].get("y1"), t["set"].get("y2"))
                    for d, c in t["set"].items():
                        for p, (a, b) in c.items():
                            if p in write_params.LIMITS:       # nothing the writer would refuse later
                                write_params.check_limits(p, *(write_params.number(p, tune.reader_text(p, v)) for v in (a, b)))
                s.once()
            self.assertIn(t["kind"], ("DONE", "STOP"), t["title"])
            ends.append(t["kind"])
            refused += s.refused
        self.assertIn("DONE", ends)
        self.assertGreater(refused, 100)

    def test_ends_with_the_best_clean_values(self):
        n = iter(range(99))

        def worse(s, lead):
            if lead["part"] != "xy":
                return self.follow(s, lead)
            if next(n) > 3:
                return {"done": True}
            return {"set": {g: {"P2.089": lead["range"][g]["P2.089"][0]} for g in GROUPS}, "predict": {"error": 200}}
        s = self.session(who=worse)
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        start = copy.deepcopy(s.p)
        s.run(lambda t: t["stage"] == "VALIDATE" or t["kind"] in ("DONE", "GATE") and t["stage"] == "LEAD")
        self.assertEqual(s.p["x"]["P2.089"], start["x"]["P2.089"])

    def test_handing_over(self):
        s = self.session()
        s.run(lambda t: t["kind"] == "PROPOSE")
        s.add({"type": "lead", "who": "rules"})
        self.assertNotEqual(s.step()["kind"], "PROPOSE")
        s.run(lambda t: t["stage"] == "SQUARE")
        s.add({"type": "lead", "who": "claude"})
        self.assertEqual(s.run(lambda t: t["kind"] == "PROPOSE")["lead"]["part"], "y")
        self.assertEqual(s.run()["kind"], "DONE")

    def test_old_session_stays_with_the_rules(self):
        s = Session()
        s.run()
        self.assertFalse([x for x in s.steps if x["kind"] == "PROPOSE"])


class Large(Lead):
    """Large steps on a single axis: the user's choice, with a calculated proposal."""

    @staticmethod
    def take(s, lead):
        """Claude takes what was calculated, and ends the part when nothing is calculated any more."""
        if lead.get("calc"):
            return {"set": lead["calc"]["set"], "predict": lead["calc"]["predict"] or {f"vib_{lead['part']}": 1}}
        return Lead.follow(s, lead)

    def large(self, plant=None, **kw):
        if plant is None:
            plant = Plant(j={"x": 36.9, "y": 7.6})
            plant.lag = lambda g, p: 1000 / p["P2.089"] + 1.95          # what groot shows
        s = self.session(plant, who=self.take, **kw)
        s.ev = [{**s.ev[0], "steps": "large"}]
        s.state = engine.fold(s.ev)
        return s

    def rounds(self, s, part):
        return [t["lead"] for t in s.steps if t["kind"] == "PROPOSE" and t["lead"]["part"] == part and t["lead"].get("calc")]

    def test_sessions_without_the_choice_are_as_before(self):
        lead = self.first("y")[1]
        self.assertNotIn("steps", lead)
        self.assertNotIn("calc", lead)

    def test_y_arrives_in_few_rounds(self):
        s = self.large()
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        y, first = s.p["y1"], self.rounds(s, "y")[0]
        self.assertLessEqual(len(self.rounds(s, "y")), 5)
        self.assertEqual(first["calc"]["set"]["y"]["P1.037"], 7.6)                 # straight to the measured value ...
        self.assertLess(first["calc"]["set"]["y"]["P2.004"], first["base"]["y"]["P2.004"])        # ... with P2.004 lowered along
        self.assertEqual(first["calc"]["bw"], [12.7, 20.2])
        self.assertEqual(y["P2.089"], s.p["x"]["P2.089"])
        self.assertEqual((y["P1.037"], y["P2.004"], y["P2.000"]), (7.6, 314, 78))
        self.assertEqual(s.p["y1"], s.p["y2"])
        gains = [t["set"]["y1"] for t in s.sets("LEAD") if "y1" in t["set"]]
        real = [163 * 4.2] + [g["P2.004"][1] * (1 + g.get("P1.037", [0, 7.6])[1]) for g in gains if "P2.004" in g]
        self.assertTrue(all(b <= a * 1.6 * (1 + 1e-9) for a, b in zip(real, real[1:])), real)

    def test_small_steps_need_more_rounds(self):
        small = self.session(Plant(j={"x": 36.9, "y": 7.6}))
        small.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        large = self.large()
        large.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        count = lambda s: len([t for t in s.steps if t["kind"] == "RECORD" and t["record"] == "y"])
        self.assertLess(count(large), count(small))

    def test_the_lag_is_calculated(self):
        s = self.large()
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        for v in engine.trace(s.state)["verdicts"]:
            if "lag_y" in v["predict"]:
                self.assertAlmostEqual(v["predict"]["lag_y"], v["got"]["lag_y"], delta=0.06)
        self.assertTrue(any("lag_y" in v["predict"] for v in engine.trace(s.state)["verdicts"]))

    def test_restless_axis_keeps_the_small_gain_step(self):
        s = self.large(Plant(j={"x": 36.9, "y": 7.6}, jitter=lambda: 3.0))
        lead = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")["lead"]
        self.assertEqual(lead["steps"]["gain"], engine.LEAD["gain"])

    def test_near_the_target_the_gain_step_is_small(self):
        s = self.large()
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        last = self.rounds(s, "y")[-1]
        self.assertEqual(last["steps"]["gain"], engine.LEAD["gain"])
        self.assertEqual(self.rounds(s, "y")[0]["steps"]["gain"], engine.LARGE["gain"])

    def test_limits_still_hold(self):
        s = self.large()
        lead = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")["lead"]
        b = lead["base"]["y"]
        self.refuse(lead, {"y": {"P2.004": lead["range"]["y"]["P2.004"][1] + 1}}, "only")
        self.refuse(lead, {"y": {"P1.037": 7.6}}, "rises by")
        self.refuse(lead, {"y": {"P2.089": 2 * b["P2.089"] + 1}}, "only")
        self.refuse(lead, {"y": {"P2.089": 2 * b["P2.089"], "P2.000": 25}}, "2 × P2.000")
        self.assertEqual(engine.check_proposal(lead, {"set": {"y": {"P1.037": 7.6, "P2.004": 110}}}), [])

    def test_unsure_inertia_keeps_the_small_step_of_p1037(self):
        s = self.large(Plant(j={"x": 36.9, "y": 7.6}, inertia_ok=False))
        lead = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")["lead"]
        self.assertEqual(lead["range"]["y"]["P1.037"][1], 4.2)
        self.assertNotIn("P1.037", (lead.get("calc") or {"set": {"y": {}}})["set"]["y"])

    def test_not_in_the_common_part(self):
        s = self.large()
        lead = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")["lead"]
        self.assertNotIn("steps", lead)
        self.assertNotIn("calc", lead)

    def test_switched_in_a_running_session(self):
        s = self.session(Plant(j={"x": 36.9, "y": 7.6}))
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")
        self.assertNotIn("steps", s.step()["lead"])
        s.add({"type": "lead", "who": "claude", "steps": "large"})
        self.assertEqual(s.step()["lead"]["steps"], {"params": 6, "gain": 1.6})
        s.add({"type": "lead", "who": "claude", "steps": "small"})
        self.assertNotIn("steps", s.step()["lead"])
        self.assertIn("Steps are", engine.admissible(s.state, {"type": "lead", "who": "claude", "steps": "huge"}))

    def test_trouble_is_taken_back(self):
        s = self.large(Plant(j={"x": 36.9, "y": 7.6}, max_gain={"x": math.inf, "y": 150}))
        end = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "xy")
        self.assertEqual(end["kind"], "PROPOSE", end["reason"])
        self.assertLess(s.p["y1"]["P2.004"] * 8.6 / 8.6, 150)
        self.assertIn("Take Claude's change back", " ".join(t["title"] for t in s.sets("LEAD")))


class Version2(Lead):
    """Rules of engine version 2, found in session xy-3: overshoot against the scatter, no control run, no gain limit from overshoot."""

    def scatter(self, engine_version):
        """Y overshoots 25 to 40 um with nothing changed, more than the 30 um limit, as on groot. Claude raises P1.037 once."""
        shots = iter([40, 25, 35, 34, 38, 37, 36, 35, 34, 33])
        plant = Plant(j={"x": 36.9, "y": 7.6})
        inner = plant.__call__

        def measure(program, params):
            m = inner(program, params)
            if program == "y":
                o = next(shots)
                for d in ("y1", "y2"):
                    m["axes"][d]["overshoot_um"] = o
            return m
        s = self.session(params=drive_params(y={"P2.032": 0}), who=lambda s, lead: Lead.follow(s, lead) if lead["part"] == "x" else {"set": {"y": {"P1.037": 4.2}}, "predict": {"vib_y": 1}})
        s.plant = measure
        s.plant.noise, s.plant.j = plant.noise, plant.j
        s.ev = [{**s.ev[0], "engine": engine_version}]
        s.state = engine.fold(s.ev)
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")
        s.once()                                    # the proposal
        s.run(lambda t: t["kind"] == "PROPOSE" or t["kind"] == "STOP")
        return s

    def test_scatter_is_no_trouble(self):
        s = self.scatter(2)
        self.assertNotIn("Take Claude's change back", " ".join(t["title"] for t in s.sets()))
        self.assertEqual(s.step()["lead"]["gain_max"]["y"], 1e9)

    def test_version_1_decides_as_before(self):
        s = self.scatter(1)
        self.assertIn("Take Claude's change back", " ".join(t["title"] for t in s.sets()))
        self.assertIn("Check after taking back", " ".join(t["title"] for t in s.steps))
        self.assertLess(0.7 * engine.trace(s.state)["caps"]["y"]["gain"], 163 * 5.2)        # the trap of xy-3: Y may never get stiffer again

    def test_no_control_run_after_taking_back(self):
        s = self.session(Plant(j={"x": 36.9, "y": 3.3}, max_crg={"x": math.inf, "y": 33}),
                         who=lambda s, lead: Lead.follow(s, lead) if lead["part"] == "x" else {"set": {"y": {"P2.089": 37 if lead["base"]["y"]["P2.089"] == 30 and not lead["failed"] else 32}}, "predict": {"vib_y": 1}})
        s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")
        runs = lambda: len([t for t in s.steps if t["kind"] == "RECORD"])
        s.once()
        before = runs()
        s.run(lambda t: t["kind"] == "PROPOSE")
        back = s.sets()[-1]
        self.assertEqual((back["title"], back["record"]), ("Take Claude's change back", None))
        self.assertEqual(runs() - before, 1)                         # the run with trouble, nothing after it
        self.assertEqual(s.step()["lead"]["base"]["y"]["P2.089"], 30)
        self.assertEqual(len(s.step()["lead"]["failed"]), 1)
        s.once()                                                     # another value follows at once
        s.run(lambda t: t["kind"] == "PROPOSE")
        self.assertEqual(s.p["y1"]["P2.089"], 32)

    def test_from_the_inside_out(self):
        s = self.session(Plant(j={"x": 36.9, "y": 7.6}))
        lead = s.run(lambda t: t["kind"] == "PROPOSE" and t["lead"]["part"] == "y")["lead"]
        self.assertEqual(lead["inner"], {"y": 7.6})
        self.refuse(lead, {"y": {"P2.089": 37}}, "speed loop comes first")
        self.refuse(lead, {"y": {"P2.000": 41}}, "speed loop comes first")
        self.assertEqual(engine.check_proposal(lead, {"set": {"y": {"P1.037": 4.2}}}), [])
        lead["inner"] = {"y": 3.2}                      # the inertia value fits, but the position loop is too sharp for the speed loop
        lead["base"]["y"]["P2.000"] = 45
        self.refuse(lead, {"y": {"P2.089": 37}}, "position loop comes before")
        self.assertEqual(engine.check_proposal(lead, {"set": {"y": {"P2.089": 37, "P2.000": 40}}}), [])

    def test_unknown_version_is_refused(self):
        with self.assertRaises(engine.StateError):
            engine.fold([{"type": "init", "engine": 3, "limits": LIMITS}])


class Feedforward(unittest.TestCase):
    """Sessions without 2DOF."""

    def params(self):
        p = drive_params(x={"P2.032": 0, "P2.000": 73, "P2.089": 90, "P2.006": 47}, y={"P2.032": 0, "P2.000": 60, "P2.006": 38})
        for d, v in zip(DRIVES, (5, 7, 7)):
            p[d]["P2.003"] = v
        return p

    def test_starts_without_2dof_and_with_equal_values(self):
        s = Session(self.params(), mode="feedforward")
        s.run(lambda t: t["record"] == "xy")
        for d in DRIVES:
            self.assertFalse(s.p[d]["P2.094"] & TWO_DOF)
            self.assertEqual((s.p[d]["P2.002"], s.p[d]["P2.003"], s.p[d]["P2.026"]), (0, 5, 47 if d == "x" else 38))
        self.assertEqual(len({s.p[d]["P2.000"] for d in DRIVES}), 1)
        self.assertFalse([t for t in s.steps if (t["set"] or {}).get("x", {}).get("P2.094", [0, 0])[1] & TWO_DOF])

    def test_rules_reach_the_end(self):
        s = Session(self.params(), mode="feedforward")
        s.run()
        self.assertFalse(s.p["x"]["P2.094"] & TWO_DOF)
        self.assertEqual({v["x"]["P2.002"][1] for v in (t["set"] for t in s.steps if t["stage"] == "FF") if "P2.002" in v.get("x", {})}, {50, 75, 90, 100})
        self.assertGreater(s.p["x"]["P2.002"], 0)
        self.assertEqual({s.p[d]["P2.089"] for d in DRIVES}, {90, 30})                  # without effect, so left alone

    def test_claude_leads(self):
        s = Session(self.params(), mode="feedforward")
        s.add({"type": "lead", "who": "claude"})
        s.run(lambda t: t["kind"] == "PROPOSE")
        lead = s.step()["lead"]
        self.assertIn("P2.003", lead["range"]["x"])
        self.assertNotIn("P2.089", lead["range"]["x"])
        self.assertTrue(engine.check_proposal(lead, {"two_dof": True, "set": {}}))
        self.assertFalse(engine.check_proposal(lead, {"set": {"x": {"P2.002": 25}}}))

    def test_ledgers_stay_apart(self):
        s = Session()
        self.assertIn("feed-forward", engine.admissible(s.state, {"type": "params", "drive": "x", "values": {"P2.003": 5}}))


class Cli(unittest.TestCase):
    """tune.py with a stand-in for metrics.py: a "recording" is a small JSON file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        fake = types.ModuleType("metrics")
        fake.Unusable = type("Unusable", (Exception,), {})

        def evaluate(path, motor=None):
            data = Path(path).read_bytes()
            if b"overrun" in data:
                raise fake.Unusable("samples were lost")
            import hashlib
            return {**json.loads(data), "file": Path(path).name, "sha256": hashlib.sha256(data).hexdigest()}
        fake.evaluate = evaluate
        self.enterContext(mock.patch.dict(sys.modules, {"metrics": fake}))
        self.enterContext(mock.patch.dict(os.environ, {"TUNE_SESSIONS": str(self.dir / "sessions")}))
        import tune
        self.tune = importlib.reload(tune)
        self.p, self.plant, self.n = drive_params(), Plant(), 0

    def cli(self, *a, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            got = self.tune.main([str(x) for x in a])
        self.assertEqual(got, code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def recording(self, program):
        self.n += 1
        f = self.dir / f"rec{self.n}.csv"
        f.write_text(json.dumps({**self.plant(program, self.p), "run": self.n}))
        return f

    def follow(self, steps):
        for _ in range(steps):
            s = json.loads(self.cli("next", "--json"))
            if s["kind"] == "READ":
                for d in DRIVES:
                    self.cli("params", d, *[f"{p}={engine.show(p, v)}" for p, v in self.p[d].items()])
            elif s["kind"] == "SET":
                for d, c in s["set"].items():
                    self.p[d].update({p: v[1] for p, v in c.items()})
                    self.cli("params", d, *[f"{p}={engine.show(p, v[1])}" for p, v in c.items()])
            elif s["kind"] == "RECORD":
                self.cli("add", self.recording(s["record"]), "--noise", "no")
            elif s["kind"] == "ANALYSIS":
                self.screenshot()
            elif s["kind"] == "GATE" and s["gate"]["name"] in ("large", "squared"):
                self.cli("approve", s["gate"]["name"], s["gate"]["choices"][0])
            else:
                return s
        return s

    def test_screenshot_must_show_the_present_values(self):
        self.cli("new", "a", "--rules")
        while json.loads(self.cli("next", "--json"))["kind"] != "ANALYSIS":
            self.follow(1)
        self.assertIn("37.0 in the image", self.screenshot(code=1, P1_037=37.0))
        self.screenshot()
        self.assertTrue(list((self.dir / "sessions/a/analysis").glob("*.png")))

    def plan(self):
        d = json.loads(self.cli("plan", "--json"))
        return d, json.loads((HERE.parents[1] / d["plan"]).read_text(encoding="utf-8"))

    def test_claude_proposes(self):
        self.cli("new", "a")
        for _ in range(20):
            if json.loads(self.cli("next", "--json"))["kind"] == "PROPOSE":
                break
            self.follow(1)
        text = self.cli("next")
        self.assertIn("The fixed rules would", text)
        why = ("--see", "Bump after the reversal", "--cause", "Friction.", "--why", "More integral against friction", "--after", "smaller bump, no whistling")
        self.assertIn("only", self.cli("propose", "x:P2.004=900", "--predict", "lag_x=10", *why, code=1))
        self.assertIn("prediction", self.cli("propose", "x:P2.004=230", *why, code=1))
        self.assertIn("--after", self.cli("propose", "x:P2.004=230", "--predict", "lag_x=10", *why[:6], code=1))
        self.assertIn("--see", self.cli("propose", "x:P2.004=230", "--predict", "lag_x=10", "--reason", "just so", code=1))
        self.assertIn("reason", self.cli("propose", "--done", code=1))
        lead = json.loads(self.cli("next", "--json"))["lead"]
        hi = lead["range"]["x"]["P2.006"][1]
        self.cli("propose", f"x:P2.006={hi}", "--predict", "lag_x=15", "vib_x=0,5", *why)
        step = json.loads(self.cli("next", "--json"))
        self.assertEqual((step["kind"], step["set"]["x"]["P2.006"][1], step["record"]), ("SET", hi, "x"))
        for part in ("More integral", "vib_x = 0.5", "The fixed rules would"):
            self.assertIn(part, step["reason"])
        text = self.cli("plan")
        for part in ("\n  Finding: Bump after the reversal.\n", "\n  Cause in the loop: Friction.\n", "\n  What to see or hear afterwards: ", "\n  Prediction: ", "P2.006  " + self.tune.KNOBS["P2.006"]):
            self.assertIn(part, text)
        self.follow(2)
        self.assertIn("prediction against measurement", " ".join(t.get("text", "") for t in engine.trace(engine.fold(self.tune.current().events()))["timeline"]))
        self.cli("propose", "--back", lead["recording"], "--reason", "for comparison")
        self.assertEqual(json.loads(self.cli("next", "--json"))["set"]["x"]["P2.006"][1], lead["base"]["x"]["P2.006"])
        self.cli("replay")

    def test_every_knob_is_explained(self):
        self.assertLessEqual({*engine.LEAD["up"], *engine.LEAD["add"]}, {*self.tune.KNOBS})
        self.assertLessEqual({*self.tune.KNOBS}, {*engine.PARAMS})

    def test_plans(self):
        import runner
        self.cli("new", "a", "--rules")
        self.assertIn("nothing to plan", self.cli("plan", code=1))
        while (s := json.loads(self.cli("next", "--json")))["kind"] != "RECORD":
            self.follow(1)
        d, p = self.plan()                                                       # baseline: no values, one run
        self.assertEqual((p["changes"], p["run"]), ([], runner.run_block("x")))
        self.assertRegex(d["command"], r"^\./guide/tune\.py step [\w./-]+ --write$")
        self.assertIn("it fits", self.cli("step", d["plan"]))
        while not (s := json.loads(self.cli("next", "--json")))["set"].get("x", {}).get("P2.032"):
            self.follow(1)
        self.assertIn("no longer fits", self.cli("step", d["plan"], code=1))
        d, p = self.plan()                                                       # the mode change goes alone, without a run
        self.assertEqual((p["changes"], "run" in p), (["x:P2.032=0x0003:0x0000"], False))
        self.assertTrue(d["command"].startswith("./write_params.py --plan"))
        while not (s["stage"] == "SPEED" and s["set"].get("y1")):
            self.follow(1)
            s = json.loads(self.cli("next", "--json"))
        d, p = self.plan()
        self.assertTrue(all(c.replace("y1:", "y2:") in p["changes"] for c in p["changes"] if c.startswith("y1:")))
        self.assertIn("nc/guide_y.ngc", p["run"]["program"])
        self.assertEqual(p["run"]["area_abs_mm"], {"x": [326, 346], "y": [517, 737], "z": [-0.5, 0.5]})

    def test_the_writer_accepts_every_change(self):
        """write_params.py has its own ranges and allows gains only 25 % up per call."""
        sys.path.insert(0, str(HERE.parents[1]))
        import write_params
        seen = 0
        for kw in ({}, {"max_gain": {"x": 250.0, "y": 120.0}}, {"max_crg": {"x": 60, "y": 60}}, {"bump": {"x": 60.0, "y": 60.0}},
                   {"extra": 90.0}, {"j": {"x": 60, "y": 12}}):
            s = Session(drive_params(x={"P1.037": 38.2, "P2.031": 26, "P2.000": 64, "P2.089": 75}), Plant(**kw),
                        {"ff": "try-ff", "goal": "accept"})
            s.run()
            for step in s.sets():
                for _d, p, a, b in self.tune.make_plan(step)[0]:
                    write_params.check_limits(p, *(write_params.number(p, self.tune.reader_text(p, v)) for v in (a, b)))
                    seen += 1
        self.assertGreater(seen, 100)

    def test_step_needs_the_yes_and_stores_the_run(self):
        import runner
        self.cli("new", "a", "--rules")
        while json.loads(self.cli("next", "--json"))["kind"] != "RECORD":
            self.follow(1)
        d, _ = self.plan()
        with mock.patch.object(runner, "approved", return_value=False), mock.patch.object(runner, "execute") as ex:
            self.assertIn("No approval", self.cli("step", d["plan"], "--write", code=1))
            ex.assert_not_called()
        with mock.patch.object(runner, "approved", return_value=True):
            with mock.patch.object(runner, "execute", side_effect=runner.Problem("E-stop", moved=True)):
                self.assertIn("new approval", self.cli("step", d["plan"], "--write", code=2))
            self.assertEqual(json.loads(self.cli("next", "--json"))["kind"], "RECORD")
            d, _ = self.plan()
            csv = self.recording("x")
            with mock.patch.object(runner, "execute", return_value=csv):
                self.assertIn("observe --noise yes", self.cli("step", d["plan"], "--write"))       # evaluated by itself
            doc = json.loads(next((self.dir / "sessions/a/rounds").glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual((doc["schema"], doc["program"]["name"], doc["params"]["x"]["P2.091"]), (1, "x", 100))
            self.assertIn("program x", doc["approval"]["text"])
            d, _ = self.plan()
            with mock.patch.object(runner, "execute", side_effect=runner.Problem("axis oscillates X", moved=True, trip=3)):
                self.assertIn("trouble", self.cli("step", d["plan"], "--write", code=2))
        self.assertEqual(json.loads(self.cli("next", "--json"))["kind"], "STOP")
        self.assertIn("no difference", self.cli("replay"))

    def test_changed_program_is_refused_without_a_run(self):
        import runner
        text = runner.program_file("x").read_text(encoding="utf-8")
        f = self.dir / "p.ngc"
        with mock.patch.object(runner, "program_file", lambda _p: f):
            for old, new, word in ((None, None, None), ("G53 G1 X334", "G53 G1 X90", "registered"), ("G53 G1 X334", "G0 X334", "can't be checked"),
                                   ("F600\n", "F20000\n", "feed"), ("G53 G1 X10 Y10", "G53 G1 X10 Y10 Z-5", "last lines")):
                with self.subTest(new=new):
                    self.assertIn(old or "", text)
                    f.write_text(text.replace(old, new) if old else text, encoding="utf-8")
                    if word:
                        with self.assertRaisesRegex(runner.Problem, word):
                            runner.check_program("x")
                    else:
                        runner.check_program("x")

    def test_programs_stay_in_the_area(self):
        import runner
        try:
            import sim
        except ImportError:
            self.skipTest("numpy")
        for name, (reach, _feed) in runner.REACH.items():
            xy, _ = sim.trajectory(name)
            a = runner.area(name)
            for i, ax in enumerate(reach):
                inside = xy[((xy[:, i] >= reach[ax][0] - 1e-6) & (xy[:, i] <= reach[ax][1] + 1e-6)).argmax():, i]
                self.assertLessEqual(inside.max(), reach[ax][1] + 1e-6)
                self.assertLess(a[ax][0], reach[ax][0])
                self.assertGreater(a[ax][1], reach[ax][1])

    def screenshot(self, code=0, **shown):
        f = self.dir / "shot.png"
        f.write_bytes(b"png")
        x = self.p["x"] | {k.replace("_", "."): v for k, v in shown.items()}
        gm = 18.7 - 20 * math.log10(x["P2.004"] * (1 + x["P1.037"]) / (226 * 38.7))
        return self.cli("analysis", "x", "--image", f, "--gm", f"{gm:.1f}", "--pm", "67", "--fc", "35,4", "--fp", "151.9", "--peak", "2700:-15",
                        "--inertia", "38.3", "--shown", *[f"{p}={engine.show(p, x[p])}" for p in ("P2.004", "P2.006", "P1.037")], code=code)

    def test_whole_session_and_replay(self):
        self.cli("new", "a", "--rules")
        self.assertEqual(self.follow(100)["kind"], "DONE")
        self.assertIn("no difference", self.cli("replay"))
        self.assertIn("Save the values", self.cli("next"))
        self.cli("status")
        self.cli("report")
        html = (self.dir / "sessions/a/report.html").read_text(encoding="utf-8")
        self.assertNotRegex(html, r"(src|href)=[\"']?(http|//)")

    def reader(self, change=None):
        """Stand-in for ../read_params.py with the values of self.p, in its units."""
        sys.path.insert(0, str(HERE.parents[1]))
        import read_params

        def shown(p, v):
            fmt, raw = read_params.PARAMS[p][0], round(v * 10) if engine.PARAMS[p][2] == "dec" else v
            return f"0x{raw:04X}" if fmt == "hex" else round(raw * fmt, 3)
        drives = {d: {p: shown(p, v) for p, v in {**self.p[d], **(change or {}).get(d, {})}.items()} for d in DRIVES}
        f = self.dir / "reader.py"
        f.write_text("import sys\nopen(sys.argv[sys.argv.index('--json') + 1], 'w').write(" + repr(json.dumps({"drives": drives})) + ")\n")
        os.environ["TUNE_READER"] = str(f)

    def test_read_from_the_drives(self):
        self.cli("new", "a", "--rules")
        self.reader({"y2": {"P1.037": 4.0, "P2.031": 25}})                       # as found on the mill on Dec 22
        self.assertIn("Y1 AND Y2 DIFFER", self.cli("read"))
        step = json.loads(self.cli("next", "--json"))
        self.assertEqual((step["kind"], step["set"]["y2"]), ("SET", {"P1.037": [4.0, 3.2], "P2.031": [25, 19]}))
        self.assertIn("P1.037", self.cli("read", "--check", code=3))
        self.reader()
        self.assertIn("may be switched on", self.cli("read"))
        self.assertEqual(json.loads(self.cli("next", "--json"))["kind"], "RECORD")   # everything was read again at once
        self.assertIn("as in the ledger", self.cli("read", "--check"))
        self.assertIn("Unchanged", self.cli("read"))
        self.cli("replay")
        # a recording made with other values than the ledger is refused
        f = self.recording("x")
        f.with_suffix(".params.json").write_text(json.dumps({"drives": {d: {"P2.089": 99} for d in DRIVES}}))
        self.assertIn("other values", self.cli("add", f, "--noise", "no", code=1))
        os.environ["TUNE_READER"] = str(self.dir / "missing.py")
        self.cli("read", code=4)

    def test_abort_and_parameter_file(self):
        self.cli("new", "a", "--rules")
        for d in DRIVES:
            f = self.dir / f"{d}.txt"
            f.write_text("# ausgelesen\n" + "\n".join(f"{p}  {engine.show(p, v)}" for p, v in self.p[d].items()) + "\n")
            self.cli("params", d, "--file", f)
        self.assertEqual(json.loads(self.cli("next", "--json"))["kind"], "RECORD")
        for _ in range(60):
            if self.follow(1)["kind"] == "SET" and json.loads(self.cli("next", "--json"))["stage"] == "POSITION":
                break
        self.cli("abort", "--reason", "Gantry shakes")
        self.assertIn("Gantry shakes", self.cli("next"))
        self.cli("status")
        self.cli("report")
        self.assertIn("Gantry shakes", (self.dir / "sessions/a/report.html").read_text(encoding="utf-8"))
        self.assertEqual(self.follow(100)["kind"], "DONE")
        self.cli("replay")

    def test_report_escapes_what_the_user_typed(self):
        self.cli("new", "a", "--rules")
        self.follow(3)
        self.cli("params", "x", "P2.089=33", "--note", "<script>alert(1)</script>", code=3)
        self.cli("report")
        html = (self.dir / "sessions/a/report.html").read_text(encoding="utf-8")
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;", html)

    def test_new_wording_is_no_difference(self):
        self.cli("new", "a", "--rules")
        self.follow(4)
        real = engine.decide
        with mock.patch.object(engine, "decide", lambda s: {**real(s), "title": "other", "reason": "words", "checks": ["x"]}):
            self.assertIn("no difference", self.cli("replay"))
        with mock.patch.object(engine, "decide", lambda s: {**real(s), "stage": "OTHER"}):
            self.assertIn("comes out differently", self.cli("replay", code=1))

    def test_tampering_is_found(self):
        self.cli("new", "a", "--rules")
        self.follow(4)
        rec = self.dir / "rec1.csv"
        good = rec.read_text()
        rec.write_text(good.replace("0.5", "0.6"))
        self.assertIn("was changed", self.cli("replay", code=1))
        rec.unlink()
        self.assertIn("is missing", self.cli("replay", code=1))
        rec.write_text(good)
        self.cli("replay")
        path = self.dir / "sessions/a/events.jsonl"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace('"P2.089":56', '"P2.089":57', 1), encoding="utf-8")
        self.assertIn("changed", self.cli("replay", code=1))
        self.cli("next", code=1)
        path.write_text(text, encoding="utf-8")
        m = next((self.dir / "sessions/a/metrics").iterdir())
        m.write_text(m.read_text(encoding="utf-8").replace("180.0", "181.0"), encoding="utf-8")
        self.assertIn("changed afterwards", self.cli("replay", code=1))

    def test_broken_last_line(self):
        self.cli("new", "a", "--rules")
        path = self.dir / "sessions/a/events.jsonl"
        good = path.read_bytes()
        path.write_bytes(good + b'{"n":2,"type":"par')
        self.assertIn("incomplete", self.cli("next", code=1))
        self.cli("repair")
        self.assertEqual(path.read_bytes(), good)
        self.cli("next")

    def test_refusals_store_nothing(self):
        self.cli("new", "a", "--rules")
        path = self.dir / "sessions/a/events.jsonl"
        f = self.recording("x")
        self.cli("add", f, "--noise", "no", code=1)                # nothing to record yet
        self.follow(2)
        n = len(path.read_bytes())
        self.cli("add", self.dir / "rec2.csv", "--noise", "no", code=1)       # the same file twice
        self.cli("add", self.recording("y"), "--noise", "no", code=1)         # other program
        lost = self.dir / "lost.csv"
        lost.write_text("overrun")
        self.cli("add", lost, "--noise", "no", code=2)
        self.cli("params", "x", "P2.000=99999", code=1)
        self.cli("params", "x", "P2.000=1", "P2.000=2", code=1)
        self.cli("approve", "ff", "accept", code=1)
        self.cli("goal", "--um", "20", "--feed", "1234", code=1)
        self.cli("new", "../b", code=1)
        self.cli("new", "a", code=1)
        self.assertEqual(len(path.read_bytes()), n)

    def test_old_recording_is_refused(self):
        self.cli("new", "a", "--rules")
        self.follow(1)
        f = self.recording("x")
        old = f.rename(self.dir / "rec-x-run-20200101-120000.csv")
        self.assertIn("older", self.cli("add", old, "--noise", "no", code=1))

    def test_loud_warnings(self):
        self.cli("new", "a", "--rules")
        self.follow(1)
        self.assertIn("Y1 AND Y2 DIFFER", self.cli("params", "y1", "P2.089=33", code=3))
        self.cli("params", "y1", "P2.089=30")
        self.assertIn("NOT planned", self.cli("params", "x", "P2.089=33", code=3))

    def test_set_text_has_the_order(self):
        self.cli("new", "a", "--rules")
        while not (s := json.loads(self.cli("next", "--json")))["set"].get("y1"):
            self.follow(1)
        text = self.cli("next")
        order = [text.index(w) for w in ("achine OFF", "Enter these", "Read the values back", "guide/tune.py read", "guide/tune.py params", "Y1 AND Y2", "machine stays OFF. One more")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
