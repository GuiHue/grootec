"""Tests of metrics.py against signals whose answer is known analytically. Run:
    python3 -m unittest discover -s tuning/guide/tests -p test_metrics.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import metrics as M      # noqa: E402

DT = 1e-3
OFFSET = {"x": -371.8, "y1": 12.5, "y2": -3.25}      # motor coordinates - machine coordinates
J_RATIO, FRICTION, VISCOUS = 6.0, 9.0, 0.02          # -, % rated, % per rad/s


class Program:
    """Commanded path as a function of continuous time, trapezoidal speed, exact stops."""

    def __init__(self, prog, start, ver=2, speed=1.0, acc=750.0):
        self.prog, self.ver, self.speed, self.acc = prog, ver, speed, acc
        self.t, self.p, self.start, self.moves, self.segs = 0.0, start, start, [], []
        self.dwell(0.6)

    def dwell(self, s):
        self.t += s

    def _add(self, length, feed, xy, end):
        v = feed / 60 * self.speed
        ta = min(v / self.acc, np.sqrt(length / self.acc))
        v = ta * self.acc
        tc = length / v - ta
        dur = 2 * ta + tc

        def s(t):
            t = np.clip(t, 0, dur)
            return np.where(t < ta, self.acc * t * t / 2, np.where(
                t < ta + tc, v * (t - ta / 2), length - self.acc * (dur - t) ** 2 / 2))
        self.moves.append((self.t, dur, lambda t: xy(s(t))))
        self.t += dur
        self.p = end

    def line(self, x, y, feed):
        x0, y0 = self.p
        n = np.hypot(x - x0, y - y0)
        if n > 0:
            self._add(n, feed, lambda s: (x0 + (x - x0) * s / n, y0 + (y - y0) * s / n), (x, y))

    def turns(self, r, feed, way, n=3):
        cx, cy = self.p[0] - r, self.p[1]             # starts at theta = 0
        self._add(2 * np.pi * r * n, feed, lambda s: (cx + r * np.cos(s / r), cy + way * r * np.sin(s / r)), self.p)

    def seg(self, number, moves, start):
        self.line(*start, 6000)
        self.dwell(0.5)
        a = self.t
        moves()
        self.dwell(0.5)
        self.segs.append((number, a, self.t))
        self.dwell(0.05)

    def xy(self, t):
        x, y = np.full_like(t, self.start[0]), np.full_like(t, self.start[1])
        for t0, dur, f in self.moves:
            m = t >= t0
            x[m], y[m] = f(t[m] - t0)
        return x, y


def strokes(prog, **kw):
    at = (lambda q: (q, 600.0)) if prog in (1, 5) else (lambda q: (336.0, q))
    p = Program(prog, at(50), **kw)

    def go(points, feed, dwell):
        def f():
            for q in points:
                p.line(*at(q), feed)
                p.dwell(dwell)
        return f
    a, b = {1: (236, 436), 2: (527, 727), 5: (100, 570), 6: (200, 1050)}[prog]
    lo, hi, c = a, b, a + 40
    p.seg(10, go([hi, lo], 3000, 0.0), at(lo))
    for s, f in zip((21, 22, 23, 24), (2250, 4500, 6750, 9000)):
        p.seg(s, go([b, a, b, a], f, 0.5), at(a))
    p.seg(30, go([c, a] * 10, 9000, 0.3), at(a))
    p.seg(40, go([a + 2, a] * 5, 200, 0.0), at(a))
    return p


def contour_moves(p, s, x, y):
    k = s % 1000
    if k in M.LINES:
        w = np.radians(M.LINES[k][0])
        dx, dy = 50 * np.cos(w), 50 * np.sin(w)
        f = M.LINES[k][1]
        p.seg(s, lambda: (p.line(x + dx, y + dy, f), p.line(x - dx, y - dy, f)), (x - dx, y - dy))
    elif k in M.CIRCLES:
        r, f = M.CIRCLES[k]
        p.seg(s, lambda: p.turns(r, f, 1 if k % 2 else -1), (x + r, y))
    else:
        c = [(x + 25, y - 25), (x + 25, y + 25), (x - 25, y + 25), (x - 25, y - 25)]
        p.seg(s, lambda: [p.line(*q, 3000) for q in c], c[-1])


def contours(prog, **kw):
    p = Program(prog, (336.0, 600.0), **kw)
    place = {0: (336, 600), 1: (150, 250), 2: (336, 627), 3: (520, 1000)}
    for s in M.EXPECTED[prog]:
        contour_moves(p, s, *place[s // 1000])
    return p


@lru_cache(maxsize=None)
def program(name, **kw):
    return {"x": lambda: strokes(1, **kw), "y": lambda: strokes(2, **kw), "x_large": lambda: strokes(5, **kw), "y_large": lambda: strokes(6, **kw),
            "xy": lambda: contours(3, **kw), "validate": lambda: contours(4, **kw)}[name]()


def first_order(u, T):
    """Exact response of 1 / (1 + T s) to u, linear between the samples."""
    k, y = np.exp(-DT / T), np.empty_like(u)
    y[0], c = u[0], T / DT * (1 - k)
    for i in range(1, len(u)):
        y[i] = k * y[i - 1] + (c - k) * u[i - 1] + (1 - c) * u[i]
    return y


def record(p, T=(0.015, 0.015), bus=0.003, sign=1, first=False, change=None, noise=0.0, dT2=0.0):
    """Array with the columns of record.sh. T = pure delay (or first-order time constant) of X and Y in s.
    change(axis, t, cmd, fb) -> fb modifies the feedback. dT2 = extra delay of Y2."""
    t = np.arange(int((p.t + 0.5) / DT)) * DT
    cmd = dict(zip("xy", p.xy(t)))
    rng = np.random.default_rng(1)
    cols = {"sample": np.arange(len(t)), "prog": np.full(len(t), p.prog), "ver": np.full(len(t), p.ver), "seg": 0 * t}
    for n, a, b in p.segs:
        cols["seg"][(t >= a) & (t < b)] = n
    cols["prog"][t >= p.t] = 0
    for ax in M.AXES:
        k = "xy".index(ax[0])
        delay = T[k] + (dT2 if ax == "y2" else 0)
        c = cmd[ax[0]]
        if first:
            fb = first_order(p.xy(t - bus)[k], delay) if delay else p.xy(t - bus)[k]
            ferr = p.xy(t - bus)[k] - fb
        else:
            fb = p.xy(t - bus - delay)[k]
            ferr = p.xy(t - bus / 2)[k] - p.xy(t - bus / 2 - delay)[k]
        if change:
            fb = change(ax, t, c, fb)
        w = np.gradient(fb, DT) / M.UPR[ax] * 2 * np.pi
        rated, jm = M.axis.AXES[ax][2]
        torque = (J_RATIO + 1) * jm / rated * 100 * np.gradient(w, DT) + VISCOUS * w + FRICTION * np.sign(np.round(w, 6))
        cols.update({f"{ax}_pos_cmd": c + OFFSET[ax], f"{ax}_pos_fb": fb + OFFSET[ax] + noise * rng.standard_normal(len(t)),
                     f"{ax}_ferr_drive": sign * ferr, f"{ax}_vel_rpm": w * 60 / 2 / np.pi, f"{ax}_torque_pct": torque})
    return np.column_stack([cols[c] for c in M.COLS])


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)

    def write(self, a, name="rec.csv", header=None, extra=""):
        f = Path(self.tmp.name) / name
        with open(f, "w") as o:
            o.write((header or " ".join(M.COLS)) + "\n")
            np.savetxt(o, a, fmt=["%d"] + ["%.6f"] * (a.shape[1] - 1))
            o.write(extra)
        return f

    def ev(self, p, **kw):
        return M.evaluate(self.write(record(p, **kw)))

    def near(self, got, want, tol, msg=None):
        self.assertAlmostEqual(got, want, delta=tol, msg=msg)


def by_seg(r, kind):
    return {c["seg"]: c for c in r["contour"][kind]}


class Contour(Base):
    def test_delay_difference(self):
        """X 16 ms, Y 13 ms: e = v sin(a) cos(a) dT on lines, lag2 = v dT / 2 with the same sign on G2 and G3."""
        for T, dT in (((0.016, 0.013), 0.003), ((0.0135, 0.0155), -0.002)):
            r = self.ev(program("xy"), T=T)
            for s, c in by_seg(r, "lines").items():
                w, v = np.radians(c["angle"]), c["feed"] / 60
                want = 1000 * abs(v * np.sin(w) * np.cos(w) * dT)
                self.near(c["max_um"], want, 0.02, s)
                self.near(c["rms_um"], want, 0.02, s)
            self.assertEqual(len(r["contour"]["circles"]), 10)
            for s, c in by_seg(r, "circles").items():
                v = c["feed"] / 60
                e = 1000 * v * dT / 2
                self.assertEqual(c["dir"], "G3" if s % 2 else "G2")
                self.near(c["lag2_um"], e, 0.06, s)
                twist = np.sin(v / c["radius"] * abs(dT))         # exact: r / R = sqrt(1 +- sin(w dT))
                self.near(c["max_um"], 1000 * c["radius"] * (np.sqrt(1 + twist) - 1), 0.06, s)
                self.near(c["min_um"], 1000 * c["radius"] * (np.sqrt(1 - twist) - 1), 0.06, s)
                self.near(c["roundness_um"], 2 * abs(e), 0.2, s)
                self.near(c["rms_um"], abs(e) / np.sqrt(2), 0.1, s)
                self.near(c["mean_um"], -1000 * c["radius"] * twist ** 2 / 16, 0.05, s)
                for k in ("amp2_um", "quad_x_um", "quad_y_um"):
                    self.near(c[k], 0, 0.1, (s, k))
            self.near(r["axes"]["x"]["lag_ms"], 1000 * T[0], 0.01)
            self.near(r["axes"]["y1"]["lag_ms"], 1000 * T[1], 0.01)
            self.near(r["axes"]["x"]["lcnc_lag_ms"], 1000 * T[0] + 3, 0.01)

    def test_large_lag_difference_is_no_quadrant_error(self):
        """13 ms as on the machine today: the ellipse alone must not look like friction."""
        r = self.ev(program("xy"), T=(0.0153, 0.0285))
        for s, c in by_seg(r, "circles").items():
            self.near(c["quad_x_um"], 0, 1.0, s)
            self.near(c["quad_y_um"], 0, 1.0, s)

    def test_bus_delay_does_not_matter(self):
        a = self.ev(program("xy"), T=(0.016, 0.015), bus=0.0)
        b = self.ev(program("xy"), T=(0.016, 0.015), bus=0.0037)
        for k in ("lines", "circles"):
            for c, d in zip(a["contour"][k], b["contour"][k]):
                for m in c:
                    if m.endswith("_um"):
                        self.near(c[m], d[m], 0.03, (c["seg"], m))
        self.assertNotEqual(a["axes"]["x"]["lcnc_lag_ms"], b["axes"]["x"]["lcnc_lag_ms"])
        self.assertEqual(a["notes"], [])

    def test_equal_first_order_lag_shrinks_circles(self):
        T = 0.015
        r = self.ev(program("xy"), T=(T, T), first=True)
        for s, c in by_seg(r, "circles").items():
            w = c["feed"] / 60 / c["radius"]
            exact = 1000 * c["radius"] * (1 / np.sqrt(1 + (w * T) ** 2) - 1)
            self.near(c["mean_um"], exact, 0.05, s)
            self.near(exact, -1000 * (c["feed"] / 60 * T) ** 2 / 2 / c["radius"], 0.02 * abs(exact))
            for k in ("lag2_um", "amp2_um", "quad_x_um", "quad_y_um"):
                self.near(c[k], 0, 0.05, (s, k))
        for s, c in by_seg(r, "lines").items():
            self.near(c["max_um"], 0, 0.02, s)

    def test_amplitude(self):
        """Circle 20 um too large in X, 10 um too small in Y: mean 5, amp2 +15."""
        centre = {"x": 336.0, "y": 600.0}
        p = Program(3, (336.0, 600.0))
        for s in M.EXPECTED[3]:                          # circle centres are the programmed centre
            contour_moves(p, s, 336, 600)

        def change(ax, t, c, fb):
            k = {"x": 0.020, "y": -0.010}[ax[0]]
            return fb + k * (fb - centre[ax[0]]) / 25
        r = self.ev(p, change=change)
        for s in (203, 204, 205, 206):
            c = by_seg(r, "circles")[s]
            self.near(c["mean_um"], 5, 0.05, s)
            self.near(c["amp2_um"], 15, 0.05, s)
            self.near(c["lag2_um"], 0, 0.05, s)

    def test_quadrant_bumps(self):
        """X stays 12 um outside after its reversal, Y goes 7 um inside: signs and axes, both directions."""
        height = {"x": 0.012, "y": -0.007}

        def change(ax, t, c, fb):
            v = np.gradient(fb, DT)
            out = fb.copy()
            for n, a, b in program("xy").segs:
                if n % 1000 not in M.CIRCLES:
                    continue
                r, f = M.CIRCLES[n % 1000]
                i = np.where((t >= a) & (t < b))[0]
                mid = (fb[i].max() + fb[i].min()) / 2
                q = np.degrees(np.arccos(np.clip(np.abs(fb[i] - mid) / r, 0, 1)))    # angle to the extreme point
                back = v[i] * (fb[i] - mid) < 0                                      # already on the way back
                bump = np.where(back & (q < 10), np.sin(np.pi * q / 10) ** 2, 0)
                out[i] += height[ax[0]] * np.sign(fb[i] - mid) * bump
            return out
        r = self.ev(program("xy"), T=(0.016, 0.015), change=change)
        for s, c in by_seg(r, "circles").items():
            if c["radius"] == 10:
                continue
            self.near(c["quad_x_um"], 12 * np.cos(np.radians(5)), 0.35, s)
            self.near(c["quad_y_um"], -7 * np.cos(np.radians(5)), 0.35, s)
            self.near(c["lag2_um"], 1000 * c["feed"] / 60 * 0.001 / 2, 0.1, s)       # not bent by the bumps

    def test_friction_really_gives_an_outward_bump(self):
        """Simulated drive (position P, speed PI) with Coulomb friction: + without, - with too much compensation."""
        def drive(u, comp, kp=56.0, kv=226.0, ki=36.0, sub=10, fc=300.0):
            h, x, v, integ, out = DT / sub, u[0], 0.0, 0.0, np.empty_like(u)
            du = np.gradient(u, DT)
            for i in range(len(u)):
                for _ in range(sub):
                    ev = kp * (u[i] - x) - v
                    integ += ki * ev * h
                    a = kv * (ev + integ) + comp * fc * np.sign(du[i]) - fc * np.tanh(v / 0.02)
                    v += a * h
                    x += v * h
                out[i] = x
            return out
        R, feed = 25, 1500
        w = feed / 60 / R
        t = np.arange(int(2.6 * 2 * np.pi / w / DT)) * DT
        for seg, way in ((203, 1), (204, -1)):
            x, y = R * np.cos(w * t), way * R * np.sin(w * t)
            for comp, sign in ((0.0, 1), (2.0, -1)):
                fx, fy = drive(x, comp), first_order(y, 1 / 56)
                d = {"x_pos_cmd": x, "x_pos_fb": fx, "y1_pos_cmd": y, "y2_pos_cmd": y, "y1_pos_fb": fy, "y2_pos_fb": fy}
                c = M.circle(d, seg, [(0, len(t))])
                self.assertGreater(sign * c["quad_x_um"], 5, (seg, comp))
                self.assertLess(abs(c["quad_y_um"]), 0.2 * abs(c["quad_x_um"]))

    def test_encoder_noise(self):
        r = self.ev(program("xy"), T=(0.016, 0.015), noise=0.001)
        c = by_seg(r, "circles")[205]
        self.near(c["lag2_um"], 50, 0.15)
        self.near(c["mean_um"], 0, 0.15)
        self.near(c["quad_x_um"], 0, 0.8)
        self.near(by_seg(r, "lines")[110]["rms_um"], 50, 0.15)
        self.assertLess(by_seg(r, "lines")[110]["max_um"], 55)

    def test_validate_places(self):
        r = self.ev(program("validate"), T=(0.016, 0.015))
        self.assertEqual([c["place"] for c in r["contour"]["lines"]], [1] * 3 + [2] * 3 + [3] * 3)
        self.assertEqual(len(r["contour"]["circles"]), 18)
        self.assertIsNone(r["contour"]["square"])
        for c in r["contour"]["circles"]:
            self.near(c["lag2_um"], 1000 * c["feed"] / 60 * 0.001 / 2, 0.03)

    def test_nearest_point_is_on_the_path_not_on_a_sample(self):
        t = np.arange(3000) * DT
        c = 100 * t                                                  # 0.1 mm per sample
        f = 100 * (t - 0.0155)
        e = M.path_distance(c, c, f, f + 0.01)
        self.near(e[500:].max(), 0.01 / np.sqrt(2), 1e-9)
        self.near(e[500:].min(), 0.01 / np.sqrt(2), 1e-9)

    def test_square(self):
        """Pure equal delay stays on the path; a side shifted outwards by 30 um is 30 um away."""
        self.near(self.ev(program("xy"))["contour"]["square"]["max_um"], 0, 0.05)

        def change(ax, t, c, fb):
            return fb + (0.03 if ax == "x" else 0)
        self.near(self.ev(program("xy"), change=change)["contour"]["square"]["max_um"], 30, 0.05)


class Axes(Base):
    def test_x(self):
        r = self.ev(program("x"))
        self.assertEqual(list(r["axes"]), ["x"])
        self.assertIsNone(r["gantry"])
        self.assertIsNone(r["contour"])
        m = r["axes"]["x"]
        self.near(m["lag_ms"], 15, 0.01)
        self.near(m["lcnc_lag_ms"], 18, 0.01)
        self.assertEqual([s["speed"] for s in m["lag_by_speed"]], [3.3, 37.5, 50, 75, 112.5, 150])
        self.near(m["overshoot_um"], 0, 0.001)
        self.near(m["inertia_ratio"], J_RATIO, 0.15)
        self.assertIs(m["inertia_ok"], True)
        self.near(m["friction_pct"], FRICTION + VISCOUS * 150 / M.UPR["x"] * 2 * np.pi, 0.2)

    def test_large_range(self):
        for name, axes in (("x_large", ["x"]), ("y_large", ["y1", "y2"])):
            r = self.ev(program(name))
            self.assertEqual((r["program"], r["range"], list(r["axes"])), (name, "large", axes))
            for m in r["axes"].values():
                self.near(m["lag_ms"], 15, 0.01)
        self.assertEqual(self.ev(program("x"))["range"], "small")

    def test_y_gantry(self):
        """Y2 lags 1 ms more: skew = v dT. Y1 and Y2 push against each other with 6 % at the end of the strokes."""
        a = record(program("y"), dT2=0.001)
        i, j = M.COLS.index("y1_torque_pct"), M.COLS.index("y2_torque_pct")
        u = (a[:, M.COLS.index("y1_pos_cmd")] - OFFSET["y1"] - 627) / 100
        a[:, i] += 6 * u ** 2
        a[:, j] -= 6 * u ** 2
        r = M.evaluate(self.write(a))
        self.assertEqual(list(r["axes"]), ["y1", "y2"])
        self.near(r["gantry"]["skew_um"], 150, 0.5)
        self.near(r["gantry"]["fight_pct"], 6 * 0.93 ** 2, 0.15)       # seen up to about 7 mm before the end
        self.near(r["axes"]["y2"]["lag_ms"] - r["axes"]["y1"]["lag_ms"], 1, 0.01)
        for m in r["axes"].values():
            self.near(m["inertia_ratio"], J_RATIO, 0.15)

    def test_sign_of_0x60F4(self):
        """A reversed polarity is found, and a lag that feedforward made negative stays negative."""
        for T, sign in ((0.015, 1), (0.015, -1), (0.0004, 1), (-0.0004, 1), (-0.0015, 1)):
            r = self.ev(program("x"), T=(T, T), sign=sign)
            self.near(r["axes"]["x"]["lag_ms"], 1000 * T, 0.01, (T, sign))
            self.assertEqual(len(r["notes"]), int(T < 0))

    def test_overshoot_and_vibration(self):
        def change(ax, t, c, fb):                    # 25 um, decaying, after every stop
            out, v = fb.copy(), np.gradient(fb, DT)
            for i in np.where((np.abs(v[:-1]) > 1e-3) & (np.abs(v[1:]) <= 1e-3))[0]:
                n = min(250, len(fb) - i - 1)
                k = np.arange(n) * DT
                out[i + 1:i + 1 + n] += np.sign(v[i]) * 0.025 * np.sin(np.pi * np.minimum(k / 0.04, 1))
            return out
        a = record(program("x"), change=change)
        t = a[:, 0] * DT
        a[:, M.COLS.index("x_torque_pct")] += 4 * np.sin(2 * np.pi * 83 * t)
        m = M.evaluate(self.write(a))["axes"]["x"]
        self.near(m["overshoot_um"], 25, 0.3)
        self.near(m["vib_hz"], 83, 1)
        self.near(m["vib_pct"], 4, 0.3)

    def test_real_recording_is_still_reproduced(self):
        csv = Path("/mnt/project-files/servo-tuning/capture-x-baseline-p2089-56.csv")
        if not csv.exists():
            self.skipTest("recording not here")
        old = json.loads((HERE.parent.parent / "results" / "x-baseline-2026-12-22.json").read_text())
        d, notes = M.axis.load(csv)
        new = M.axis.analyse(d, 16777216 / 2135282.036364, M.axis.AXES["x"][2])

        def same(a, b, where=""):                  # another numpy may differ in the last digits
            if isinstance(b, dict):
                self.assertEqual(list(a), list(b), where)
                for k in b:
                    same(a[k], b[k], f"{where}.{k}")
            elif isinstance(b, list):
                self.assertEqual(len(a), len(b), where)
                for i, (x, y) in enumerate(zip(a, b)):
                    same(x, y, f"{where}[{i}]")
            else:
                self.near(a, b, 1e-9 * max(1, abs(b)), where)
        same(json.loads(json.dumps(new)), old["result"])


class Reject(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.good = record(program("xy"))

    def bad(self, text, a, f=M.evaluate, **kw):
        path = self.write(a, **kw)
        with self.assertRaisesRegex(M.Unusable, text):
            f(path)

    def col(self, name):
        return M.COLS.index(name)

    def at(self, seg):
        return np.where(self.good[:, 3] == seg)[0]

    def test_files(self):
        a = self.good
        self.bad("header", a, header=" ".join(M.COLS[:-1] + ["torque"]))
        self.bad("overrun", a, extra="overrun\n")
        self.bad("gap", np.delete(a, 5000, axis=0))
        self.bad("ends inside segment", a[:self.at(207)[4000]])
        self.bad("missing.*209, 210, 300", a[:self.at(208)[-1] + 100])
        self.bad("only 1500 samples", a[:1500])
        z = a.copy()
        z[:, 4:] = 0
        self.bad("every value is zero", z)
        n = a.copy()
        n[9000, 7] = np.nan
        self.bad("finite", n)

    def test_half_last_line_is_fine(self):
        f = self.write(self.good, extra="123456 3.0 1.0")
        self.assertEqual(M.evaluate(f)["program"], "xy")

    def test_program(self):
        for col, val, text in (("prog", 99, "unknown program"), ("prog", 7, "doesn't hold this axis"), ("ver", 1, "version 1"), ("seg", 21, "does not belong")):
            b = self.good.copy()
            i = b[:, 3] > 0
            b[i, self.col(col)] = val
            self.bad(text, b)
        b = self.good.copy()
        b[:, 3] = 0
        self.bad("no measured segment", b)
        b = self.good.copy()
        b[self.at(111), 3] = 110
        self.bad("more than once", b)
        b = self.good.copy()
        b[self.at(205)[:1000], 3] = 0
        self.bad("segment 205 is truncated", b)

    def test_feed_override(self):
        self.bad("runs at 5820 instead of 6000", record(program("xy", speed=0.97)))
        M.evaluate(self.write(record(program("xy", speed=0.99))))

    def test_commands(self):
        b = self.good.copy()
        b[self.at(203)[3000]:, self.col("x_pos_cmd")] += 0.3
        self.bad("command jumps", b)
        b = self.good.copy()
        i = self.at(203)
        b[i, self.col("y2_pos_cmd")] += 0.05 * np.sin(np.linspace(0, np.pi, len(i)))
        self.bad("Y1 and Y2 do not move together", b)
        b = self.good.copy()
        b[:, self.col("y1_torque_pct")] = 0
        self.bad("y1_torque_pct is always zero", b)

    def test_jump_before_the_program_is_fine(self):
        b = self.good.copy()
        b[:50, 1:] = 0
        self.assertEqual(M.evaluate(self.write(b))["contour"], M.evaluate(self.write(self.good))["contour"])


class Output(Base):
    def test_deterministic(self):
        f = self.write(record(program("xy"), T=(0.0163, 0.0151), noise=0.0005))
        out = []
        for _ in range(2):
            s = io.StringIO()
            with contextlib.redirect_stdout(s):
                self.assertEqual(M.main([str(f), "--json"]), 0)
            out.append(s.getvalue())
        self.assertEqual(*out)
        r = json.loads(out[0])
        self.assertEqual(list(r), ["method", "program", "range", "version", "file", "sha256", "duration_s", "notes",
                                   "axes", "gantry", "contour"])
        self.assertEqual(r["sha256"], hashlib.sha256(f.read_bytes()).hexdigest())
        self.assertEqual(r, M.evaluate(f))
        with contextlib.redirect_stdout(io.StringIO()) as s:
            M.main([str(f)])
        self.assertIn("lag2", s.getvalue())

    def test_rounding(self):
        self.assertEqual(M.rounded({"a": [1.23456, 123456.7, -1e-9, None, True, 7]}),
                         {"a": [1.235, 123500.0, 0.0, None, True, 7]})
        self.assertEqual(str(M.rounded(-1e-9)), "0.0")

    def test_contour_free(self):
        a = record(program("xy"), T=(0.016, 0.015))
        a[:, 1:4] = 0                                  # no segments needed
        r = M.contour_free(self.write(a))
        self.assertGreater(r["max_um"], 1000 * 8000 / 60 * 0.001 / 2 - 0.2)      # R50 at F8000
        self.assertLess(r["max_um"], 75)
        r = M.contour_free(self.write(record(program("xy"))))
        self.near(r["max_um"], 0, 0.01)

    def test_unusable_exit_code(self):
        f = self.write(record(program("x"))[:1000])
        with contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(M.main([str(f), "--json"]), 2)
        self.assertIn("unusable", json.loads(s.getvalue()))


if __name__ == "__main__":
    unittest.main()
