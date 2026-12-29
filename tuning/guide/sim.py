#!/usr/bin/env python3
"""Simulated mill: writes recordings in the format of record.sh, so the workflow can be tested without the machine.

THIS IS A TEST BENCH, NOT A PREDICTION OF THE REAL MACHINE. Only the X lag (15.28 ms at P2.089 = 56), the X inertia
ratio (36.9) and the X friction (12.5 %) come from a measurement. Everything else (resonances, Y friction, gantry
coupling, noise, how the drive works inside) is assumed. Never take a gain from here to the machine.

    ./sim.py xy --params params.json --plant plant.json --seed 1 -o out.csv
    ./sim.py x --plant ringing -o out.csv        (a name from VARIANTS instead of a file)
    ./sim.py --dump-params > params.json         ./sim.py --dump-plant stiff > plant.json

params.json: {"x": {"P2.004": 226, "P2.094": "0x1090", ...}, "y1": {...}, "y2": {...}}, missing values = default_params().
plant.json:  same nesting as default_plant(), missing values = default_plant().
Same program, parameters, plant and seed = same file. Needs python3-numpy.

Model, per axis: command interpolated from 1 ms -> P1.068, P1.008 -> with 2DOF (P2.094 bit 12) a critically damped second
order command model with lag LAG_K / P2.089 (fits lag and settling of the X baseline) and feedforward P2.091/P2.092,
without 2DOF feedforward P2.002/P2.007 and the disturbance observer P2.026 -> position P (P2.000) -> speed PI (P2.004,
P2.006) scaled with 1 + P1.037, speed detection filter P2.049 -> friction compensation P1.062/P1.063 -> notches ->
torque filter P2.025 -> torque limit -> 0.75 ms delay -> two masses with a spring, presliding + Coulomb + Stribeck + viscous friction.
Ignored: P2.031, P2.032 (the drive doesn't recalculate gains here), P2.047, P2.053, P2.090, P1.036.
"""
import argparse
import copy
import json
import math
import multiprocessing
import sys

import numpy as np

AXES = ("x", "y1", "y2")
COLS = ["sample", "prog", "ver", "seg"] + [f"{a}_{c}" for a in AXES
                                           for c in ("pos_cmd", "pos_fb", "ferr_drive", "vel_rpm", "torque_pct")]
SOLO = ("z", "a")                            # recorded alone
PROGRAMS = {"x": 1, "y": 2, "xy": 3, "validate": 4, "x_large": 5, "y_large": 6, "z": 7, "z_large": 8, "a": 9, "a_large": 10, "play": 20, "travel_x": 21, "travel_y": 22, "grid_x": 23, "grid_y": 24}
VERSION = 2
MS = 1e-3
SUB = 4                                  # inner steps per ms
DT = MS / SUB
UPR = {"x": 440 / 56, "y1": 10.0, "y2": 10.0, "z": 200 / 52, "a": 9.0}     # mm per motor rev, A: deg
ACC = (1000.0, 750.0)                    # mm/s^2, X and Y
ACC_SOLO = {"z": 1250.0, "a": 5000.0}
OFFSET = {"x": 0.5, "y1": 1.285, "y2": 0.1, "z": 1.5, "a": 1.0}       # mm, motor - machine coordinates
TRATED, JM = 1.27, 0.277e-4              # Nm, kg m^2
CMD_DELAY, FB_DELAY = 3, 1               # samples; one of them is the row itself, so LinuxCNC sees 3 ms more lag than the drive
DST_SHARE = 0.4                          # effect of P2.026 as bandwidth of a disturbance observer, assumed
LAG_K = 15.28e-3 * 56                    # lag = LAG_K / P2.089, from the X baseline


# ---------------------------------------------------------------- parameters and plants

def default_params(solo=None):
    """The present machine, solo = only this axis. Values not known from it are the defaults of the manual."""
    rest = {"P1.008": 0, "P1.036": 0, "P1.062": 0, "P1.063": 100, "P1.068": 0, "P2.002": 0, "P2.003": 5, "P2.007": 0, "P2.026": 0,
            "P2.031": 19, "P2.032": 3, "P2.053": 0, "P2.090": 850, "P2.091": 1000, "P2.092": 1000,
            "P2.047": 0x0001, "P2.094": 0x1090, "P3.018": 0,
            "P2.023": 1000, "P2.024": 0, "P2.043": 1000, "P2.044": 0, "P2.045": 1000, "P2.046": 0,
            "P2.098": 1000, "P2.099": 0, "P2.101": 1000, "P2.102": 0}
    x = {**rest, "P1.037": 37.7, "P2.000": 56, "P2.004": 226, "P2.006": 36, "P2.089": 56, "P2.025": 3.4, "P2.049": 3.4,
         "P2.023": 546, "P2.024": 40, "P2.031": 25}
    y = {**rest, "P1.037": 3.2, "P2.000": 40, "P2.004": 163, "P2.006": 26, "P2.089": 30, "P2.025": 4.8, "P2.049": 4.8}
    z = {**y, "P1.037": 24.7, "P2.000": 59, "P2.004": 236, "P2.006": 38, "P2.089": 59, "P2.025": 3.3, "P2.049": 3.3}      # P2.004 = 4 x P2.000 as mode 3 sets it on X and Y; P2.006 and filters assumed from it
    a = {**rest, "P1.037": 1.0, "P2.000": 35, "P2.004": 200, "P2.006": 40, "P2.025": 0.2, "P2.002": 0, "P2.032": 0,            # assumed
         "P2.031": 1, "P2.049": 0.0, "P2.089": 1, "P2.090": 500, "P2.091": 0, "P2.092": 0, "P2.094": 0}                   # not in an ASDA-A2, see engine.ABSENT
    return {solo: {"z": z, "a": a}[solo]} if solo else {"x": x, "y1": y, "y2": dict(y)}


def default_plant():
    y = {"ratio": 5.5, "coulomb_pct": 3.2, "stribeck_pct": 0.3, "stribeck_mm_s": 1.0, "viscous_pct": 0.02,
         "presliding_mm": 0.006, "res_hz": 150.0, "res_zeta": 0.007, "res_mass": 0.36, "res_soft_pct": 40.0,
         "ripple_pct": 0.8, "torque_noise_pct": 0.25, "rumble_pct": 0.1, "run_spread": 0.02, "torque_limit_pct": 300.0,
         "play_mm": 0.0, "play_range": None, "motor_coulomb_pct": 0.0, "spots": []}
    x = {**y, "ratio": 36.9, "coulomb_pct": 11.8, "stribeck_pct": 1.5, "viscous_pct": 0.02, "res_hz": 187.0, "res_mass": 0.47, "rumble_pct": 0.4}
    return {
        "x": x,             # ratio = load / rotor inertia; viscous_pct per mm/s; res_mass = mass behind / in front of the spring;
                            # res_soft_pct = torque amplitude from which the damping of the resonance grows (else ringing
                            # would always end in the torque limit)
                            # play_mm = free travel between motor and load; motor_coulomb_pct = friction in front of it, which stays
                            # play_range = [from, to]: the play is only there (mm, machine), fading out over 20 mm; None = everywhere
                            # spots = [[at, width, pct], ...]: more friction in places (mm, mm, % rated torque), a bell curve
        "y1": y, "y2": dict(y),
        # everything about Z is assumed, the motor is taken to be the same as on X; gravity_pct = torque that only holds the spindle
        "z": {**y, "ratio": 24.0, "coulomb_pct": 8.0, "res_hz": 210.0, "gravity_pct": 25.0},
        "a": {**y, "ratio": 2.0, "coulomb_pct": 8.0, "res_hz": 180.0, "viscous_pct": 0.01},      # assumed too; gearbox and chuck
        # racking stiffness between the sides as a frequency; torque of the sides against each other as a
        # polynomial over the travel, u = -1..1 (constant, linear, quadratic), % rated torque
        "gantry": {"rack_hz": 8.0, "rack_zeta": 0.1, "fight_pct": [2.0, 3.0, -4.0]},
    }


def _change(**kw):
    """Same change on all axes; a tuple is (x, y)."""
    return {a: {k: (v if not isinstance(v, tuple) else v[a != "x"]) for k, v in kw.items()} for a in AXES}


VARIANTS = {
    "default": {},
    "ringing": _change(res_mass=(0.95, 0.75)),
    "friction": _change(coulomb_pct=(24.0, 3.5), stribeck_pct=(5.0, 0.3)),
    "sticky": _change(coulomb_pct=(24.0, 12.0), stribeck_pct=(5.0, 3.0)),     # Y overshoots with the present gains
    "noisy": _change(rumble_pct=(25.0, 4.0), torque_noise_pct=0.6, run_spread=0.2),     # contour doesn't repeat
    "inertia": _change(ratio=(60.0, 12.0)),
    "stiff": _change(res_hz=420.0, res_zeta=0.05),
}


def _merge(base, over, what):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k not in out:
            raise ValueError(f"unknown {what} '{k}', known: {', '.join(out)}")
        if isinstance(out[k], dict):
            out[k] = _merge(out[k], v, what)
        else:
            out[k] = v
    return out


def plant_variant(name):
    return _merge(default_plant(), VARIANTS[name], "plant value")


def _num(v):
    if isinstance(v, str):
        v = v.strip().replace(",", ".")
        return int(v, 16) if v.lower().startswith("0x") else float(v)
    return v


# ---------------------------------------------------------------- programs

class Path:
    """Commanded path in machine coordinates, one row per ms."""

    def __init__(self, x=0.0, y=0.0, acc=ACC):
        self.acc = acc
        self.p = (x, y)
        self.prog = self.ver = self.seg = 0
        self.rows, self.marks = [], []

    def _add(self, xy):
        self.rows.append(xy)
        self.marks.append(np.tile([self.prog, self.ver, self.seg], (len(xy), 1)))

    def dwell(self, s):
        self._add(np.tile(self.p, (round(s * 1000), 1)))

    @staticmethod
    def _trapezoid(length, v, a):
        v = min(v, math.sqrt(length * a))
        ta, total = v / a, length / v + v / a
        t = np.arange(1, math.ceil(total * 1000 - 1e-6) + 1) * MS
        s = np.where(t < ta, a * t * t / 2, v * (t - ta / 2))
        left = np.maximum(total - t, 0)
        return np.where(left < ta, length - a * left * left / 2, s)

    def line(self, x, y, feed):
        dx, dy = x - self.p[0], y - self.p[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return
        a = min(lim / abs(d) * length for lim, d in zip(self.acc, (dx, dy)) if abs(d) > 1e-9)
        s = self._trapezoid(length, feed / 60, a)[:, None] / length
        self._add(np.array(self.p) + s * [dx, dy])
        self.p = (x, y)
        self.rows[-1][-1] = self.p

    def circle(self, cx, cy, turns, direction, feed):
        """Full turns from the current point, direction +1 = G3. Acceleration as LinuxCNC limits it on arcs."""
        r, start = math.hypot(self.p[0] - cx, self.p[1] - cy), math.atan2(self.p[1] - cy, self.p[0] - cx)
        a = min(ACC)
        v = min(feed / 60, math.sqrt(math.sqrt(0.75) * a * r))
        s = self._trapezoid(2 * math.pi * r * turns, v, math.sqrt(a * a - (v * v / r) ** 2))
        phi = start + direction * s / r
        self._add(np.column_stack([cx + r * np.cos(phi), cy + r * np.sin(phi)]))

    def test(self, seg, start, *moves, approach=6000, end=0.5):
        """The order around every test move, see SPEC.md. end = dwell after the last move that isn't in it yet."""
        self.line(*start, approach)
        self.dwell(0.5)
        self.seg = seg
        for m in moves:
            m()
        self.dwell(end)
        self.seg = 0


def _single(p, y_axis, a, b):
    def at(q):
        return (336.0, q) if y_axis else (q, 50.0)

    def there_and_back(a, b, feed, n, dwell):
        def go():
            for i in range(n):
                for q in (b, a):
                    p.line(*at(q), feed)
                    if dwell:
                        p.dwell(dwell)
        return go
    p.line(336.0, 627.0 if y_axis else 50.0, 3000)
    p.test(10, at(a), there_and_back(a, b, 3000, 1, 0.5), approach=3000, end=0)
    for seg, feed in zip((21, 22, 23, 24), (2250, 4500, 6750, 9000)):
        p.test(seg, at(a), there_and_back(a, b, feed, 2, 0.5), approach=3000, end=0)
    p.test(30, at(a), there_and_back(a, a + 40, 9000, 10, 0.3), end=0.2)
    p.test(40, at(a), there_and_back(a, a + 2, 200, 5, 0))


def _play(p):
    """nc/check_play.ngc"""
    def swing(at, a, b, feed, n, dwell):
        def go():
            for _ in range(n):
                for q in (b, a):
                    p.line(*at(q), feed)
                    if dwell:
                        p.dwell(dwell)
        return go
    p.line(336.0, 627.0, 3000)
    for add, mid, at in ((100, 336.0, lambda q: (q, 627.0)), (200, 627.0, lambda q: (336.0, q))):
        swing(at, mid - 100, mid + 100, 4500, 4, 0)()
        for k, c in enumerate((mid - 80, mid, mid + 80), 1):
            p.test(add + k, at(c - 2), swing(at, c - 2, c + 2, 120, 7, 0), approach=3000)
        p.test(add + 10, at(mid - 15), swing(at, mid - 15, mid + 15, 4500, 10, 0.3), approach=3000)
        p.line(336.0, 627.0, 3000)


def _travel(p, y_axis):
    """nc/check_travel_x.ngc, check_travel_y.ngc"""
    lo, hi, first, step, n = (40.0, 1210.0, 50.0, 187.0, 7) if y_axis else (40.0, 630.0, 50.0, 107.0, 6)

    def swing(a, b, feed, n, dwell):
        def go():
            for _ in range(n):
                for q in (b, a):
                    p.line(*((336.0, q) if y_axis else (q, 627.0)), feed)
                    p.dwell(dwell)
        return go
    at = (lambda q: (336.0, q)) if y_axis else (lambda q: (q, 627.0))
    p.line(336.0, 627.0, 3000)
    p.line(*at(lo), 3000)
    swing(lo, hi, 4500, 2, 0)()
    p.test(1, at(lo), swing(lo, hi, 1200, 2, 0.5), end=0)
    for k in range(n):
        c = first + step * k
        p.test(11 + k, at(c - 2), swing(c - 2, c + 2, 120, 5, 0), approach=3000)
    p.line(336.0, 627.0, 3000)
    p.dwell(0.5)


def _grid(p, y_axis):
    """nc/check_grid_x.ngc, check_grid_y.ngc"""
    lo, hi, lines = (40.0, 1210.0, [40 + 147.5 * i for i in range(5)]) if y_axis else (40.0, 630.0, [40.0 + 195 * i for i in range(7)])

    def at(q, line):
        return (line, q) if y_axis else (q, line)

    def there_and_back(line, feed):
        def go():
            for q in (hi, lo):
                p.line(*at(q, line), feed)
                p.dwell(0.5)
        return go
    mid = 336.0 if y_axis else 627.0
    p.line(336.0, 627.0, 3000)
    p.line(*at(lo, mid), 3000)
    for _ in range(2):
        p.line(*at(hi, mid), 4500)
        p.line(*at(lo, mid), 4500)
    for i, line in enumerate(lines, 1):
        for k in (1, 2, 3, 4):
            p.test(10 * i + k, at(lo, line), there_and_back(line, 2250 * k), approach=3000, end=0)
    p.line(336.0, 627.0, 3000)
    p.dwell(0.5)


def _solo(p, a, b, mid, scan, vmax):
    """guide_z*.ngc, guide_a*.ngc; the axis is the first coordinate of the path."""
    way = 1 if b > a else -1
    def there_and_back(b, feed, n, dwell):
        def go():
            for _ in range(n):
                for q in (b, a):
                    p.line(q, 0.0, feed)
                    if dwell:
                        p.dwell(dwell)
        return go
    p.line(mid, 0.0, 1000)
    p.test(10, (a, 0.0), there_and_back(b, scan, 1, 0.5), approach=scan, end=0)
    for k in (1, 2, 3, 4):
        p.test(20 + k, (a, 0.0), there_and_back(b, vmax * k // 4, 2, 0.5), end=0)
    p.test(30, (a, 0.0), there_and_back(a + 30 * way, vmax, 10, 0.3), end=0.2)
    p.test(40, (a, 0.0), there_and_back(a + 2 * way, 200, 5, 0))


LINES = {110: (45, 6000), 111: (-45, 6000), 120: (30, 6000), 121: (60, 6000), 112: (45, 1500)}
CIRCLES = {201: (10, 1500), 203: (25, 1500), 205: (25, 6000), 207: (50, 6000), 209: (50, 8000)}


def _contour(p, seg, cx, cy, add=0):
    if seg in LINES:
        angle, feed = LINES[seg]
        dx, dy = 50 * math.cos(math.radians(angle)), 50 * math.sin(math.radians(angle))
        a, b = (cx - dx, cy - dy), (cx + dx, cy + dy)
        p.test(add + seg, a, lambda: p.line(*b, feed), lambda: p.dwell(0.5), lambda: p.line(*a, feed))
    else:
        r, feed = CIRCLES[seg - (seg % 2 == 0)]
        p.test(add + seg, (cx + r, cy), lambda: p.circle(cx, cy, 3, 1 if seg % 2 else -1, feed))


def trajectory(program):
    """(xy[n, 2], marks[n, 3] = prog, ver, seg)"""
    p = Path(acc=(ACC_SOLO[program[0]],) * 2) if program[0] in SOLO else Path()
    p.dwell(1.0)
    p.prog, p.ver = PROGRAMS[program], 1 if program == "play" or program.startswith(("travel", "grid")) else VERSION
    ends = {"x": (236.0, 436.0), "y": (527.0, 727.0), "x_large": (100.0, 570.0), "y_large": (200.0, 1050.0)}
    if program[0] == "z":
        _solo(p, -20.0, {"z": -90.0, "z_large": -180.0}[program], -55.0, 1200, 6000)
    elif program[0] == "a":
        _solo(p, 0.0, {"a": 90.0, "a_large": 720.0}[program], 45.0, 1800, 12000)
    elif program in ends:
        _single(p, program[0] == "y", *ends[program])
    elif program == "play":
        _play(p)
    elif program.startswith("travel"):
        _travel(p, program == "travel_y")
    elif program.startswith("grid"):
        _grid(p, program == "grid_y")
    elif program == "xy":
        p.line(336.0, 627.0, 3000)
        for seg in (110, 111, 120, 121, 112, *range(201, 211)):
            _contour(p, seg, 336.0, 627.0)
        c = [(311.0, 602.0), (361.0, 602.0), (361.0, 652.0), (311.0, 652.0)]
        p.test(300, c[0], *[lambda q=q: p.line(*q, 3000) for q in c[1:] + c[:1]])
    else:
        for add, cx, cy in ((1000, 150.0, 250.0), (2000, 336.0, 627.0), (3000, 520.0, 1000.0)):
            for seg in (110, 111, 112, 203, 204, 205, 206, 207, 208):
                _contour(p, seg, cx, cy, add)
    p.prog = p.ver = p.seg = 0
    p.dwell(0.5)
    return np.vstack(p.rows), np.vstack(p.marks)


# ---------------------------------------------------------------- drive

def _fir(x, h):
    """Causal filter that starts settled on x[0]."""
    return np.convolve(np.concatenate([np.full(len(h) - 1, x[0]), x]), h, mode="valid")


def _lowpass(x, tau):
    """First order with unit gain and a ramp delay of exactly tau."""
    if tau < DT / 4:
        return x
    q = tau / (tau + DT)
    h = (1 - q) * q ** np.arange(int(18 * (tau / DT + 1)) + 1)
    return _fir(x, h / h.sum())


def _diff(x):
    return np.diff(x, prepend=x[0]) / DT


def references(cmd, p):
    """Everything in the drive that doesn't depend on feedback, from the command [rad] on the inner grid:
    position reference, speed feedforward, acceleration feedforward (unscaled), friction compensation (-1..1)."""
    if p["P1.068"] > 0:
        n = int(p["P1.068"] * SUB)
        cmd = _fir(cmd, np.ones(n) / n)
    cmd = _lowpass(cmd, p["P1.008"] * 10e-3)
    if int(p["P2.094"]) >> 12 & 1:
        tau = LAG_K / p["P2.089"] / 2
        ref = _lowpass(_lowpass(cmd, tau), tau)
        v = _diff(ref)
        vff, aff, vsign = v * p["P2.091"] / 1000, _diff(v) * p["P2.092"] / 1000, v
    else:
        ref, v = cmd, _lowpass(_diff(cmd), p["P2.003"] * 1e-3 / 2.2)     # how P2.003 filters is assumed
        vff, aff = v * p["P2.002"] / 100, _lowpass(_diff(v), 0.5e-3) * p["P2.007"] / 100
        vsign = _lowpass(v, max(0.0, 1 - p["P2.002"] / 100) / max(p["P2.000"], 1))
    # sign of the speed, kept while standing; P1.063 sets how fast it is reached (4 ms at 100 % is assumed)
    s = np.where(np.abs(vsign) > 0.02, np.sign(vsign), 0)
    last = np.maximum.accumulate(np.where(s != 0, np.arange(len(s)), 0))
    ref = np.concatenate([ref[:1], ref[:-1]])         # the loop compares with the position of the previous step
    return ref, vff, aff, _lowpass(s[last], 4e-3 * p["P1.063"] / 100)


def notches(p):
    """Biquad coefficients of the notches with an attenuation > 0."""
    out = []
    for f, d in (("P2.023", "P2.024"), ("P2.043", "P2.044"), ("P2.045", "P2.046"), ("P2.098", "P2.099"),
                 ("P2.101", "P2.102")):
        hz, db = float(p[f]), float(p[d])
        if db <= 0 or hz >= 0.45 / DT:
            continue
        k, wide = math.tan(math.pi * hz * DT), 0.25      # damping of the poles = width of the notch, assumed
        deep = wide * 10 ** (-db / 20)
        n = 1 + 2 * wide * k + k * k
        out.append(((1 + 2 * deep * k + k * k) / n, 2 * (k * k - 1) / n, (1 - 2 * deep * k + k * k) / n,
                    (1 - 2 * wide * k + k * k) / n))
    return out


def _axis(p, m, start, refs, dist, w_mm):
    """One axis as a generator: receives the torque [Nm] on the load from the other gantry side, runs 1 ms, yields
    motor position, motor speed, torque, load position, load speed. Torque in Nm, angles in rad."""
    j = JM * (1 + m["ratio"])
    j1 = j / (1 + m["res_mass"])
    j2 = j - j1
    wr = 2 * math.pi * m["res_hz"]
    stiff, damp = wr * wr * j1 * j2 / j, 2 * m["res_zeta"] * wr * j1 * j2 / j
    soft = (j1 * wr / (m["res_soft_pct"] * TRATED / 100)) ** 2
    coul, strib = (m[k] * TRATED / 100 for k in ("coulomb_pct", "stribeck_pct"))
    visc = m["viscous_pct"] * TRATED / 100 * w_mm        # per rad/s
    vs2 = (m["stribeck_mm_s"] / w_mm) ** 2
    slide = w_mm / m["presliding_mm"]
    full_gap, where = m["play_mm"] / 2 / w_mm, m["play_range"]
    gap, coul1, z1 = full_gap, m["motor_coulomb_pct"] * TRATED / 100, 0.0
    lim = m["torque_limit_pct"] * TRATED / 100

    js = JM * (1 + p["P1.037"])
    kpp, kvp, kvi, dst = p["P2.000"], js * p["P2.004"], js * p["P2.004"] * p["P2.006"] * DT, 0.0
    if not int(p["P2.094"]) >> 12 & 1:
        dst = DST_SHARE * p["P2.026"]
    a_tq = 1 - math.exp(-DT / max(p["P2.025"] * 1e-3, 1e-5))
    # "the filter bandwidth is 1000 / P2.049" [table 7.2.21], taken as Hz
    a_sp = 1 - math.exp(-DT / max(p["P2.049"] * 1e-3 / (2 * math.pi), 1e-5))
    bq = [[c, 0.0, 0.0] for c in notches(p)]
    fc = p["P1.062"] / 100 * TRATED
    ref, vff, aff, comp = refs
    rows = np.stack([ref, vff, js * aff + fc * comp], axis=1).reshape(-1, SUB, 3).tolist()

    p1 = p2 = start
    w1 = w2 = wf = tq = d1 = d2 = tm = integ = obs = z = 0.0
    ext = yield
    for block, d in zip(rows, dist):
        d -= ext
        if where:
            gap = full_gap * max(0.0, min(1.0, (min(p1 * w_mm - where[0], where[1] - p1 * w_mm)) / 20 + 1))
        for r, vf, tf in block:
            wf += a_sp * (w1 - wf)
            e = kpp * (r - p1) + vf - wf
            u = kvp * e + integ + tf
            if dst:
                base = u
                u += dst * (obs - js * wf)
            for s in bq:
                (b0, b1, b2, a2), s1, s2 = s
                y = b0 * u + s1
                s[1] = b1 * (u - y) + s2
                s[2] = b2 * u - a2 * y
                u = y
            tq += a_tq * (u - tq)
            if -lim < tq < lim:
                integ += kvi * e
                if dst:
                    obs += base * DT
            elif tq > 0:
                tq = lim
            else:
                tq = -lim
            tm, d2, d1 = d2, d1, tq         # 0.75 ms computing and current loop, assumed
            dw = w1 - w2
            sh = stiff * (p1 - p2) + damp * dw * (1 + min(20.0, soft * dw * dw))
            if gap:
                off = p1 - p2
                if -gap < off < gap:
                    sh = 0.0
                else:
                    sh -= stiff * (gap if off > 0 else -gap)
            if coul1:
                dz = w1 * DT * slide
                z1 = max(-1.0, min(1.0, z1 + (dz * (1 - z1) if dz > 0 else dz * (1 + z1))))
                sh += z1 * coul1
                w2_drive = sh - z1 * coul1
            else:
                w2_drive = sh
            dz = w2 * DT * slide
            z += dz * (1 - z) if dz > 0 else dz * (1 + z)
            if z > 1:
                z = 1.0
            elif z < -1:
                z = -1.0
            w1 += DT * (tm - sh) / j1
            w2 += DT * (w2_drive - z * (coul + strib / (1 + w2 * w2 / vs2)) - visc * w2 - d) / j2
            p1 += DT * w1
            p2 += DT * w2
        ext = yield p1, w1, tm, p2, w2


def _disturbance(m, rng, pos, cmd_rev, fight):
    """Load torque per ms [Nm]: noise, slow random forces, ripple per motor rev, gantry sides against each other."""
    n = len(pos)
    f = np.fft.rfftfreq(n, MS)
    spec = np.fft.rfft(rng.standard_normal(n)) * ((f > 0.5) & (f < 6))
    rumble = np.fft.irfft(spec, n)
    a = 2 * np.pi * cmd_rev
    moving = np.sign(np.gradient(pos))
    for at, width, pct in m["spots"]:
        fight = fight + moving * pct * np.exp(-0.5 * ((pos - at) / (width / 2)) ** 2)
    return (m["torque_noise_pct"] * rng.standard_normal(n) + m["rumble_pct"] * rumble / rumble.std()
            + m["ripple_pct"] * (np.sin(a + 0.7) + 0.4 * np.sin(2 * a)) + fight) * TRATED / 100


def _run_group(axes, cmd, params, plant, seed):
    """cmd: machine position [mm] per ms, shared by the axes. Returns {axis: columns[n, 5]}."""
    n, gens, seen, demand, final = len(cmd), {}, {}, {}, {}
    late = np.concatenate([np.full(CMD_DELAY, cmd[0]), cmd])[:n + 1]
    late = np.append(late, [late[-1]] * (n + 1 - len(late)))
    # the drive goes linearly from one setpoint to the next
    fine = np.interp(np.arange(1, n * SUB + 1) / SUB, np.arange(n + 1), late)
    u = 2 * cmd / 1254 - 1
    g = plant["gantry"]
    shape = np.polynomial.polynomial.polyval(u, g["fight_pct"])
    for a in axes:
        rng = np.random.default_rng([int(seed), (*AXES, *SOLO).index(a)])
        m = dict(plant[a])
        m["coulomb_pct"] *= max(0.3, 1 + m["run_spread"] * float(rng.standard_normal()))
        p = {k: _num(v) for k, v in params[a].items()}
        w_mm = UPR[a] / (2 * math.pi)
        refs = references(fine / w_mm, p)
        dist = _disturbance(m, rng, cmd, cmd / UPR[a], {"x": 0, "y1": shape, "y2": -shape, "z": plant["z"]["gravity_pct"], "a": 0}[a])
        gens[a] = _axis(p, m, float(cmd[0]) / w_mm, refs, dist.tolist(), w_mm)
        next(gens[a])
        # digit B of P3.018 = 1: assumed to compare with the filtered command and so to hide the lag
        demand[a] = (refs[0] * w_mm if int(p["P3.018"]) >> 20 & 15 else fine)[SUB - 1::SUB]
        seen[a] = rng
    if len(axes) == 1:
        send = gens[axes[0]].send
        final[axes[0]] = [send(0.0)[:3] for _ in range(n)]
    else:
        a, b = axes
        j = JM * (1 + min(plant[a]["ratio"], plant[b]["ratio"]))
        w = 2 * math.pi * g["rack_hz"]
        k, c = w * w * j / 2, 2 * g["rack_zeta"] * w * j / 2
        sa, sb, ra, rb, ext = gens[a].send, gens[b].send, [], [], 0.0
        for _ in range(n):
            pa, wa, ta, la, va = sa(ext)
            pb, wb, tb, lb, vb = sb(-ext)
            ext = k * (lb - la) + c * (vb - va)
            ra.append((pa, wa, ta))
            rb.append((pb, wb, tb))
        final = {a: ra, b: rb}
    out = {}
    for a in axes:
        r, rng = np.array(final[a]), seen[a]
        w_mm = UPR[a] / (2 * math.pi)
        pos = np.round(r[:, 0] * w_mm / UPR[a] * 2 ** 24) * UPR[a] / 2 ** 24
        rpm = np.round(r[:, 1] * 60 / (2 * math.pi) + 0.1 * rng.standard_normal(n), 1)
        pct = np.round(r[:, 2] / TRATED * 100 + 0.1 * rng.standard_normal(n), 1)
        fb = np.column_stack([pos + OFFSET[a], demand[a] - pos, rpm, pct])
        fb = np.vstack([np.repeat(fb[:1], FB_DELAY, axis=0), fb[:n - FB_DELAY]])
        out[a] = np.column_stack([cmd + OFFSET[a], fb])
    return out


def _child(conn, *args):
    try:
        conn.send(_run_group(*args))
    except Exception as e:           # hand it to the parent, which raises it
        conn.send(e)
    conn.close()


def columns(program):
    return [c for c in COLS if c[1:2] != "_" and c[2:3] != "_"] + [f"{program[0]}_{c.split('_', 1)[1]}" for c in COLS if c.startswith("x_")] if program[0] in SOLO else COLS


def run(program, params=None, plant=None, seed=1):
    """The recording as an array with the columns of columns(program)."""
    solo = program[0] if program[0] in SOLO else None
    params = _merge(default_params(solo), params, "parameter")
    plant = _merge(default_plant(), plant, "plant value")
    xy, marks = trajectory(program)
    if solo:
        res = _run_group((solo,), xy[:, 0], params, plant, seed)
        return np.column_stack([np.arange(len(xy)), marks, res[solo]])
    jobs = [(("x",), xy[:, 0], params, plant, seed), (("y1", "y2"), xy[:, 1], params, plant, seed)]
    if "fork" in multiprocessing.get_all_start_methods():
        # X and the gantry don't touch each other: two processes, half the time, same result
        ctx = multiprocessing.get_context("fork")
        here, there = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_child, args=(there, *jobs[0]))
        proc.start()
        there.close()
        res = _run_group(*jobs[1])
        x = here.recv()
        proc.join()
        if isinstance(x, Exception):
            raise x
        res.update(x)
    else:
        res = {**_run_group(*jobs[0]), **_run_group(*jobs[1])}
    return np.column_stack([np.arange(len(xy)), marks] + [res[a] for a in AXES])


def simulate(program, params=None, plant=None, seed=1, out="out.csv"):
    """Simulate a program and write the recording to `out` (a path). Returns the path."""
    a = run(program, params, plant, seed) + 0.0        # + 0.0: no "-0.000000"
    cols = columns(program)
    fmt = " ".join(["%d"] + ["%.6f"] * (len(cols) - 1)) + "\n"
    with open(out, "w") as f:
        f.write(" ".join(cols) + "\n")
        f.writelines(fmt % tuple(r) for r in a.tolist())
    return out


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("program", nargs="?", choices=PROGRAMS)
    q.add_argument("--params", metavar="JSON", help="drive parameters (default: the present machine)")
    q.add_argument("--plant", metavar="JSON|NAME", default="default", help="plant file or " + ", ".join(VARIANTS))
    q.add_argument("--seed", type=int, default=1)
    q.add_argument("-o", "--out", metavar="CSV")
    q.add_argument("--dump-params", action="store_true", help="print the default parameters and exit")
    q.add_argument("--dump-plant", choices=VARIANTS, help="print a plant and exit")
    o = q.parse_args()
    if o.dump_params or o.dump_plant:
        print(json.dumps(default_params() if o.dump_params else plant_variant(o.dump_plant), indent=1))
        return
    if not o.program or not o.out:
        q.error("program and -o are required")

    def read(path):
        with open(path) as f:
            return json.load(f)
    try:
        params = read(o.params) if o.params else None
        plant = plant_variant(o.plant) if o.plant in VARIANTS else read(o.plant)
        print("written " + str(simulate(o.program, params, plant, o.seed, o.out)))
    except (OSError, ValueError) as e:
        sys.exit(f"sim.py: {e}")


if __name__ == "__main__":
    main()
