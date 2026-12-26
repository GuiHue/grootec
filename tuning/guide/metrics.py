#!/usr/bin/env python3
"""Metrics of one guided-tuning recording (record.sh), section "Metrics" of SPEC.md.

    ./metrics.py rec-xy-start-20261222-101500.csv [--json]
    ./metrics.py rec-load-test.csv --free [--json]      only the distance to the commanded path, any program

evaluate(path) -> dict, contour_free(path) -> dict, both raise Unusable with the reason.
Same file = same numbers: no clock, no options that change a result. Needs python3-numpy.
Exit code: 0 = evaluated, 2 = recording not usable (nothing is concluded from it).

Signs. Angles are those of the feedback point around the commanded centre, x = R cos(theta), y = R sin(theta).
With a lag Tx and Ty the point is at x + Tx*v*sin(theta), y - Ty*v*cos(theta) on a G3 circle, so
    e_r = +v*(Tx - Ty)/2 * sin(2 theta)   counter-clockwise (G3)
    e_r = -v*(Tx - Ty)/2 * sin(2 theta)   clockwise (G2, v changes sign)
lag2 is multiplied by the direction and is therefore positive in both when X lags more than Y.
amp2 (cos 2 theta) is positive in both directions when the circle is larger in X than in Y.
X reverses at 0 and 180 deg, Y at 90 and 270 deg. An axis that sticks after its reversal stays at its
largest distance from the centre: an outward bump, +, behind that angle in the direction of travel.
"""
import argparse
import hashlib
import json
import sys
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import analyze_axis as axis          # noqa: E402
import analyze_gantry as gantry      # noqa: E402
from analyze_axis import DT, Unusable, runs, smooth      # noqa: E402

METHOD = 1            # raise when a definition below or in analyze_axis.py changes
AXES = ("x", "y1", "y2")
SIGNALS = ("pos_cmd", "pos_fb", "ferr_drive", "vel_rpm", "torque_pct")
COLS = ["sample", "prog", "ver", "seg"] + [f"{a}_{s}" for a in AXES for s in SIGNALS]
COLS_SOLO = {a: ["sample", "prog", "ver", "seg"] + [f"{a}_{s}" for s in SIGNALS] for a in ("z", "a")}       # recordings of one axis alone
UPR = {"x": 440 / 56, "y1": 10.0, "y2": 10.0, "z": 200 / 52, "a": 9.0}      # mm per motor rev, A: deg. So for A every "mm" below is a degree and every "um" 0.001 deg
VERSIONS = {1: 2, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 2}    # program number: version these definitions belong to
NAMES = {1: "x", 2: "y", 3: "xy", 4: "validate", 5: "x_large", 6: "y_large", 7: "z", 8: "z_large", 9: "a", 10: "a_large"}
MOVING = {1: ("x",), 2: ("y1", "y2"), 3: AXES, 4: AXES, 5: ("x",), 6: ("y1", "y2"), 7: ("z",), 8: ("z",), 9: ("a",), 10: ("a",)}

SPEED_TOL = 0.02      # relative, feed override
SPAN_TOL = 0.5        # mm
SYNC_TOL = 0.002      # mm, Y1 against Y2 command
JUMP = 20             # mm/s in one ms, as in analyze_axis.py
SETTLE = 200          # ms of constant speed before the contour counts: the lag has to build up first
BUS = (-0.1, 4)       # ms, possible delay of the bus: LinuxCNC's lag minus the drive's lag
QUAD = 15.0           # deg behind a reversal
BACK, AHEAD = 150, 5  # ms of commanded path in which the nearest point is searched

# --- what the programs do (SPEC.md "Programs")
STROKES = {_p: {10: (_mm, 3000), 21: (_mm, 2250), 22: (_mm, 4500), 23: (_mm, 6750), 24: (_mm, 9000), 30: (40, 9000), 40: (2, 200)}
           for _p, _mm in ((1, 200), (2, 200), (5, 470), (6, 850))}      # {program: {segment: (mm, feed)}}
STROKES.update({_p: {10: (_mm, 1200), 21: (_mm, 1500), 22: (_mm, 3000), 23: (_mm, 4500), 24: (_mm, 6000), 30: (30, 6000), 40: (2, 200)}
                for _p, _mm in ((7, 70), (8, 160))})
STROKES.update({_p: {10: (_deg, 1800), 21: (_deg, 3000), 22: (_deg, 6000), 23: (_deg, 9000), 24: (_deg, 12000), 30: (30, 12000), 40: (2, 200)}
                for _p, _deg in ((9, 90), (10, 720))})
TRIPS = {10: 1, 21: 2, 22: 2, 23: 2, 24: 2, 30: 10, 40: 5}       # there and back
LINES = {110: (45, 6000), 111: (-45, 6000), 112: (45, 1500), 120: (30, 6000), 121: (60, 6000)}      # deg, feed
CIRCLES = {201: (10, 1500), 203: (25, 1500), 205: (25, 6000), 207: (50, 6000), 209: (50, 8000)}     # R, feed
CIRCLES.update({k + 1: v for k, v in CIRCLES.items()})                                              # even = G2
SQUARE = {300: (50, 3000)}
LINE_LEN, TURNS = 100, 3
VALIDATE = (110, 111, 112, 203, 204, 205, 206, 207, 208)
EXPECTED = {**{_p: sorted(_s) for _p, _s in STROKES.items()}, 3: sorted([*LINES, *CIRCLES, *SQUARE]),
            4: [1000 * p + s for p in (1, 2, 3) for s in VALIDATE]}


def feed_of(prog, seg):
    if prog in STROKES:
        return STROKES[prog][seg][1]
    s = seg % 1000
    return {**LINES, **CIRCLES, **SQUARE}[s][1]


def rounded(x):
    """4 significant decimals, nothing below 0.0001: rounding noise must not depend on the machine."""
    if isinstance(x, dict):
        return {k: rounded(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [rounded(v) for v in x]
    if isinstance(x, (float, np.floating)):
        if not np.isfinite(x):
            raise ValueError("a metric is not finite")
        return float(f"{round(float(x), 4):.4g}") + 0.0      # + 0.0: no "-0.0"
    return x


# ---------------------------------------------------------------- reading and checking

def jumps(d):
    """Samples at which the command of X or Y steps: recorder connected, machine off, abort."""
    j = [np.where(np.abs(np.diff(d[f"{a}_pos_cmd"], 2)) / DT > JUMP)[0] for a in (*AXES, *COLS_SOLO) if f"{a}_pos_cmd" in d]
    return np.unique(np.concatenate(j))


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        head = f.readline().split()
    cols = next((c for c in COLS_SOLO.values() if c == head), COLS)
    a = axis.read_table(path, cols, "record.sh")
    if not np.isfinite(a).all():
        raise Unusable("a value is not a finite number")
    d = {n: a[:, i] for i, n in enumerate(cols)}
    if not a[:, 4:].any():
        raise Unusable("every value is zero: the signals were not connected")
    return d


def path_xy(d):
    """Command and feedback of the tool in the plane: the gantry is where the middle of both sides is. An axis recorded
    alone is a path along the first coordinate."""
    solo = next((a for a in COLS_SOLO if f"{a}_pos_cmd" in d), None)
    if solo:
        flat = np.zeros(len(d["seg"]))
        return d[f"{solo}_pos_cmd"], flat, d[f"{solo}_pos_fb"], flat
    return (d["x_pos_cmd"], (d["y1_pos_cmd"] + d["y2_pos_cmd"]) / 2,
            d["x_pos_fb"], (d["y1_pos_fb"] + d["y2_pos_fb"]) / 2)


def segments(d):
    """(program number, {segment: (start, end)}) of a complete recording of exactly one program run."""
    seg = np.rint(d["seg"]).astype(int)
    if np.abs(d["seg"] - seg).max() > 1e-3 or (seg < 0).any():
        raise Unusable("the segment number is not a whole number")
    edges = np.concatenate(([0], np.where(np.diff(seg) != 0)[0] + 1, [len(seg)]))
    found = [(int(seg[a]), int(a), int(b)) for a, b in zip(edges[:-1], edges[1:]) if seg[a] != 0]
    if not found:
        raise Unusable("no measured segment: the program did not run, or its M68 outputs are not recorded")
    on = seg != 0
    progs, vers = np.unique(d["prog"][on]), np.unique(d["ver"][on])
    if len(progs) != 1 or len(vers) != 1:
        raise Unusable("program number or version changes during the measurement")
    if progs[0] not in NAMES:
        raise Unusable(f"unknown program number {progs[0]:g}")
    prog = int(progs[0])
    if f"{MOVING[prog][0]}_pos_cmd" not in d:
        raise Unusable(f"program {NAMES[prog]}, but the recording doesn't hold this axis")
    if vers[0] != VERSIONS[prog]:
        raise Unusable(f"program version {vers[0]:g} is unknown, this evaluation is for version {VERSIONS[prog]}")
    out = {}
    for s, a, b in found:
        if s not in EXPECTED[prog]:
            raise Unusable(f"segment {s} does not belong to program {NAMES[prog]}")
        if s in out:
            raise Unusable(f"segment {s} appears more than once: more than one program run in the recording?")
        out[s] = (a, b)
    if found[-1][2] == len(seg):
        raise Unusable(f"the recording ends inside segment {found[-1][0]}")
    missing = [s for s in EXPECTED[prog] if s not in out]
    if missing:
        raise Unusable("segments are missing (program or recording stopped early): " + ", ".join(map(str, missing)))
    return prog, out


def trim(d, segs):
    """Only the program: without homing and the zeros before the recorder was connected."""
    first, last = min(a for a, b in segs.values()), max(b for a, b in segs.values())
    j = jumps(d)
    bad = j[(j >= first - 5) & (j <= last)]
    if len(bad):
        raise Unusable(f"the command jumps at {bad[0] * DT:.1f} s (machine off or abort)")
    before, after = j[j < first - 5], j[j > last]
    lo = max(0, first - 500, min(first, before[-1] + 20) if len(before) else 0)
    hi = min(len(d["seg"]), last + 500, max(last, after[0] - 5) if len(after) else last + 500)
    return {k: x[lo:hi] for k, x in d.items()}, {s: (a - lo, b - lo) for s, (a, b) in segs.items()}


def check_motion(d, prog, segs):
    """Do the commands do what the program says? Returns the constant-speed windows of the path per segment."""
    on = np.zeros(len(d["seg"]), dtype=bool)
    for a, b in segs.values():
        on[a:b] = True
    for a in MOVING[prog]:
        for s in SIGNALS:
            if not d[f"{a}_{s}"][on].any():
                raise Unusable(f"{a}_{s} is always zero: signal not connected")
    if len(MOVING[prog]) > 1:
        dy = (d["y1_pos_cmd"] - d["y2_pos_cmd"])[on]
        if np.ptp(dy) > SYNC_TOL:
            raise Unusable(f"the commands of Y1 and Y2 do not move together ({np.ptp(dy):.3f} mm apart)")
    still = [a for a in AXES if a not in MOVING[prog] and f"{a}_pos_cmd" in d]
    for a in still:
        if np.ptp(d[f"{a}_pos_cmd"][on]) > SYNC_TOL:
            raise Unusable(f"{a} moves during the measurement of program {NAMES[prog]}")

    cx, cy, _, _ = path_xy(d)
    vx, vy = smooth(np.gradient(cx, DT), 5), smooth(np.gradient(cy, DT), 5)
    v = np.hypot(vx, vy)
    at = smooth(np.gradient(v, DT), 5)
    const = {}
    for s, (a, b) in segs.items():
        feed = feed_of(prog, s) / 60
        # The move starts in the very millisecond of the segment number, so the standstill is before it.
        before, after = slice(max(0, a - 50), max(1, a - 2)), slice(b - 50, b)
        if max(np.ptp(c[w]) for c in (cx, cy) for w in (before, after)) > 0.001:
            raise Unusable(f"segment {s} is truncated: the axes move at its start or end")
        kind = s % 1000
        span = np.ptp(cx[a:b]), np.ptp(cy[a:b])
        if prog in STROKES:
            want = (STROKES[prog][s][0], 0) if MOVING[prog] != ("y1", "y2") else (0, STROKES[prog][s][0])
            least = 2 * TRIPS[s] * max(want)
        elif kind in LINES:
            w = np.radians(LINES[kind][0])
            want = LINE_LEN * np.cos(w), LINE_LEN * abs(np.sin(w))
            least = 2 * LINE_LEN
        elif kind in CIRCLES:
            want = (2 * CIRCLES[kind][0],) * 2
            least = 2 * np.pi * CIRCLES[kind][0] * TURNS
        else:
            want = (SQUARE[kind][0],) * 2
            least = 4 * SQUARE[kind][0]
        if max(abs(p - q) for p, q in zip(span, want)) > SPAN_TOL:
            raise Unusable(f"segment {s} moves {span[0]:.1f} x {span[1]:.1f} mm instead of "
                           f"{want[0]:.1f} x {want[1]:.1f}: truncated or another program")
        length = np.hypot(np.diff(cx[a:b]), np.diff(cy[a:b])).sum()
        if length < 0.99 * least - 0.1:
            raise Unusable(f"segment {s} is truncated: {length:.0f} mm of path instead of {least:.0f}")
        ok = np.zeros(len(v), dtype=bool)
        ok[a:b] = (np.abs(at[a:b]) < 5) & (v[a:b] > 1)
        const[s] = runs(ok, 50)
        for i, j in const[s]:
            m = float(np.median(v[i:j]))
            if abs(m / feed - 1) > SPEED_TOL:
                raise Unusable(f"segment {s} runs at {m * 60:.0f} instead of {feed * 60:.0f} mm/min: "
                               "feed override must be 100 %")
        if not const[s] and not (prog in STROKES and s == 30):      # the short moves may be all ramp
            raise Unusable(f"segment {s} never reaches a constant speed")
    return on, const


# ---------------------------------------------------------------- axes

def analyse(one, ax, windows, motor=None):
    """analyze_axis.analyse() with the sign of 0x60F4 decided so that a negative lag (feedforward a little too
    strong) stays negative. The drives report command - feedback (baseline of Dec 22, 2026: LinuxCNC's lag minus the
    drive's lag is exactly the bus delay of 3 cycles). Only if that sign gives an impossible bus delay and the other
    one a possible one, the drive counts the other way round."""
    def run(sign):
        r = axis.analyse(one, UPR[ax], motor or axis.AXES[ax][2], keep=windows, poly=4 if ax in ("y1", "y2") else 0, ferr_sign=sign)
        s = r["speeds"][-1]
        return r, BUS[0] < s["lcnc_lag_ms"] - s["lag_ms"] < BUS[1]
    r, possible = run(1)
    if not possible:
        other, possible = run(-1)
        if possible or r["speeds"][-1]["lag_ms"] < 0:
            r = other
    return r


def axis_metrics(d, ax, full, windows, on, notes, motor=None):
    """windows: samples in which moves of this axis at constant speed can be found, on: all measured samples."""
    one = {"sample": d["sample"], **{s: d[f"{ax}_{s}"] for s in SIGNALS}}
    try:
        r = analyse(one, ax, windows, motor)
    except (Unusable, np.linalg.LinAlgError) as e:
        raise Unusable(f"{ax}: {e}")
    top, osc, tq = r["speeds"][-1], r["vibration"], one["torque_pct"][on]
    m = dict(lag_ms=top["lag_ms"], lcnc_lag_ms=top["lcnc_lag_ms"],
             lag_by_speed=[dict(speed=s["speed"], lag_ms=s["lag_ms"]) for s in r["speeds"]],
             overshoot_um=None, settle_ms=None, vib_pct=osc["pct"], vib_hz=osc["hz"],
             peak_torque_pct=float(np.abs(tq).max()), rms_torque_pct=float(np.sqrt(np.mean(tq ** 2))),
             friction_pct=None, inertia_ratio=None, inertia_se=None, inertia_ok=None)
    bus = m["lcnc_lag_ms"] - m["lag_ms"]
    if m["lag_ms"] < -0.05:
        notes.append(f"{ax}: the drive runs ahead of its command (negative lag)")
    if not BUS[0] < bus < BUS[1]:
        notes.append(f"{ax}: LinuxCNC sees {bus:.1f} ms more lag than the drive, 0 to 4 is normal: check P3.018 digit B = 0")
    if full:
        if not r["stops"]:
            raise Unusable(f"{ax}: no stop with 0.25 s of dwell")
        m["overshoot_um"] = 1000 * r["overshoot"]
        if np.isfinite(r["settle_ms"]):
            m["settle_ms"] = r["settle_ms"]
        else:
            notes.append(f"{ax}: does not settle inside {1000 * axis.BAND:.0f} um during a dwell")
        m.update(friction_pct=r["friction_pct"], inertia_ratio=r["inertia_ratio"], inertia_se=r["inertia_ratio_se"],
                 inertia_ok=r["inertia_ratio"] is not None and axis.inertia_ok(r))
        if r["inertia_ratio"] is None:
            notes.append(f"{ax}: motor data not given, so the inertia ratio can't be calculated")
    return m


def up_down(d, ax, segs, const, scale):
    """Z carries the spindle, so the two directions are judged apart (on A: plus and minus, a chuck out of balance shows there). Positive torque = the motor pushes in the direction of travel.
    Torque and lag from the strokes at the highest feed: up = friction + weight, down = friction - weight. Overshoot from every stop."""
    v = smooth(np.gradient(d[f"{ax}_pos_cmd"], DT), 5)
    err = d[f"{ax}_pos_fb"] - d[f"{ax}_pos_cmd"]
    tq, lag, over = {1: [], -1: []}, {1: [], -1: []}, {1: 0.0, -1: 0.0}
    for a, b in const[24]:
        if b - a < 200:
            continue
        s = slice((a + b) // 2, b - 20)
        way = 1 if v[s].mean() > 0 else -1
        tq[way].append(float(d[f"{ax}_torque_pct"][s].mean()) * way * np.sign(scale))
        lag[way].append(1e3 * float(d[f"{ax}_ferr_drive"][s].mean() / v[s].mean()))
    if not tq[1] or not tq[-1]:
        raise Unusable("segment 24 has no constant speed in both directions")
    on = np.zeros(len(v), dtype=bool)
    for a, b in segs.values():
        on[a:b] = True
    for a, b in runs((np.abs(np.gradient(d[f"{ax}_pos_cmd"], DT)) < 1e-3) & on, 250):
        way = int(np.sign(v[a - 15])) if a >= 20 else 0
        if way:
            over[way] = max(over[way], 1000 * float((way * err[a:b]).max()))
    up, down = np.mean(tq[1]), np.mean(tq[-1])
    return dict(torque_up_pct=float(up), torque_down_pct=float(down), gravity_pct=float(up - down) / 2,
                lag_up_ms=abs(float(np.mean(lag[1]))), lag_down_ms=abs(float(np.mean(lag[-1]))), overshoot_up_um=over[1], overshoot_down_um=over[-1])


def moving_average(x, n=5):
    return np.convolve(np.pad(x, n // 2, mode="edge"), np.ones(n) / n, mode="valid")


def gantry_metrics(d, on, scan):
    """skew: largest difference of the two following errors. fight: largest half torque difference in the scan."""
    skew = (d["y1_pos_fb"] - d["y1_pos_cmd"]) - (d["y2_pos_fb"] - d["y2_pos_cmd"])
    out = dict(skew_um=1000 * float(np.abs(moving_average(skew))[on].max()), fight_pct=None)
    if scan:
        a, b = scan
        s = {k: x[a:b] for k, x in d.items()}
        gantry.prepare(s)
        f = gantry.fight(s)
        if f is None:
            raise Unusable("segment 10 is no slow scan there and back")
        out["fight_pct"] = float(np.abs(f[1]).max())
    return out


# ---------------------------------------------------------------- contour

def line(d, seg, windows):
    angle, feed = LINES[seg % 1000]
    cx, cy, fx, fy = path_xy(d)
    e, ways = [], set()
    for a, b in windows:
        if b - a < 2 * SETTLE:
            continue
        dx, dy = cx[b - 1] - cx[a], cy[b - 1] - cy[a]
        n = np.hypot(dx, dy)
        dx, dy = dx / n, dy / n
        is_angle = np.degrees(np.arctan2(dy * np.sign(dx), abs(dx)))
        if abs(is_angle - angle) > 0.5:
            raise Unusable(f"segment {seg} runs at {is_angle:.1f} deg instead of {angle}")
        if np.abs((cy[a:b] - cy[a]) * dx - (cx[a:b] - cx[a]) * dy).max() > 0.005:
            raise Unusable(f"the commanded path of segment {seg} is not straight")
        s = slice(a + SETTLE, b - 20)
        e.append((fy[s] - cy[a]) * dx - (fx[s] - cx[a]) * dy)
        ways.add(dx > 0)
    if len(ways) < 2:
        raise Unusable(f"segment {seg} is truncated: a line has to be driven there and back")
    e = np.concatenate(e)
    return dict(seg=seg, place=seg // 1000, angle=angle, feed=feed,
                max_um=1000 * float(np.abs(e).max()), rms_um=1000 * float(np.sqrt(np.mean(e ** 2))))


def fit_circle(x, y):
    """Centre and radius, least squares."""
    mx, my = x.mean(), y.mean()
    u, w = x - mx, y - my
    (p, q, k), *_ = np.linalg.lstsq(np.column_stack([2 * u, 2 * w, np.ones(len(u))]), u * u + w * w, rcond=None)
    return p + mx, q + my, float(np.sqrt(k + p * p + q * q))


def circle(d, seg, windows):
    radius, feed = CIRCLES[seg % 1000]
    way = 1 if seg % 2 else -1                  # odd = G3 = counter-clockwise = angle rises
    a, b = max(windows, key=lambda w: w[1] - w[0])
    cx, cy, fx, fy = (s[a:b] for s in path_xy(d))
    mx, my, R = fit_circle(cx, cy)
    if abs(R - radius) > 0.05 or np.abs(np.hypot(cx - mx, cy - my) - R).max() > 0.01:
        raise Unusable(f"the commanded path of segment {seg} is not a circle of radius {radius}")
    turned = np.unwrap(np.arctan2(cy - my, cx - mx))
    if (turned[-1] - turned[0]) * way <= 0:
        raise Unusable(f"segment {seg} turns the wrong way")

    e = np.hypot(fx - mx, fy - my) - R
    es = moving_average(e)
    # p = angle of the feedback point, counted in the direction of travel, in turns of 2 pi
    p = way * np.unwrap(np.arctan2(fy - my, fx - mx))
    cut = slice(SETTLE, b - a - 20)
    e, es, p = e[cut], es[cut], np.maximum.accumulate(p[cut])
    n = int((p[-1] - p[0]) / (2 * np.pi)) if len(p) else 0
    if n < 1:
        raise Unusable(f"segment {seg} is truncated: no whole turn at constant speed")
    whole = slice(int(np.searchsorted(p, p[-1] - 2 * np.pi * n)), None)

    # 0th and 2nd harmonic. The stretches behind the reversals are left out: a friction bump would bend the
    # curve that it is measured against, and would look like a lag difference.
    pw, ew = p[whole], e[whole]
    free = np.mod(pw, np.pi / 2) > np.radians(QUAD)
    base = lambda q: np.column_stack([np.ones(len(q)), way * np.sin(2 * q), np.cos(2 * q)])      # noqa: E731
    k, *_ = np.linalg.lstsq(base(pw[free]), ew[free], rcond=None)
    # A pure lag difference draws an ellipse, which over the feedback angle is lag2 * sin(2 theta)
    # - lag2^2 / R * (5/4 + 3/4 cos(4 theta)). With 13 ms difference the last term is 10 um right at the reversals.
    ell = lambda q: -0.75 * k[1] ** 2 / R * np.cos(4 * q)      # noqa: E731
    k4 = np.linalg.lstsq(base(pw[free]), ew[free] - ell(pw[free]), rcond=None)[0]
    # p = way * theta, so sin(2 theta) = way * sin(2 p); lag2 = way * (coefficient of sin(2 theta))
    lag2, amp2 = way * k[1], k[2]
    dev = es - ell(p) - base(p) @ k4

    def quad(first):
        """Mean bump over the reversals at first, first + 180 deg: the profiles are averaged, then the largest
        value counts, so noise and what differs between the two sides does not add up."""
        q = np.radians(QUAD)
        lo, hi = np.ceil((p[0] - first) / np.pi), np.floor((p[-1] - q - first) / np.pi)
        at = first + np.pi * np.arange(lo, hi + 1)
        at = at[-2 * max(1, len(at) // 2):]        # as many reversals on one side as on the other
        if not len(at):
            raise Unusable(f"segment {seg}: no complete reversal")
        grid = np.linspace(0, q, 61)
        prof = np.mean([np.interp(r + grid, p, dev) for r in at], axis=0)
        return float(prof[np.argmax(np.abs(prof))])

    um = 1000.0
    return dict(seg=seg, place=seg // 1000, radius=radius, feed=feed, dir="G3" if way > 0 else "G2",
                max_um=um * float(ew.max()), min_um=um * float(ew.min()), rms_um=um * float(np.sqrt(np.mean(ew ** 2))),
                mean_um=um * float(ew.mean()), roundness_um=um * float(np.ptp(es[whole])),
                lag2_um=um * float(lag2), amp2_um=um * float(amp2),
                quad_x_um=um * quad(0.0), quad_y_um=um * quad(np.pi / 2))


def path_distance(cx, cy, fx, fy, back=BACK, ahead=AHEAD):
    """Distance of every feedback point to the nearest point ON the commanded path (between the samples too)
    out of the last `back` ms. A window, because the path may cross itself and come back later."""
    n = len(cx)
    dx, dy = np.diff(cx), np.diff(cy)
    l2 = dx * dx + dy * dy
    inv = np.divide(1.0, l2, out=np.zeros_like(l2), where=l2 > 1e-14)
    best = np.full(n, np.inf)
    for k in range(-back, ahead + 1):
        i0, i1 = max(0, -k), min(n, n - 1 - k)          # feedback samples with a path piece j = i + k
        if i1 <= i0:
            continue
        i, j = slice(i0, i1), slice(i0 + k, i1 + k)
        ux, uy = fx[i] - cx[j], fy[i] - cy[j]
        t = np.clip((ux * dx[j] + uy * dy[j]) * inv[j], 0, 1)
        q = (ux - t * dx[j]) ** 2 + (uy - t * dy[j]) ** 2
        np.minimum(best[i], q, out=best[i])
    return np.sqrt(best)


def contour_metrics(d, segs, const):
    lines, circles, square = [], [], None
    for s in sorted(segs):
        if s % 1000 in LINES:
            lines.append(line(d, s, const[s]))
        elif s % 1000 in CIRCLES:
            circles.append(circle(d, s, const[s]))
        else:
            a, b = segs[s]
            square = dict(max_um=1000 * float(path_distance(*(x[a:b] for x in path_xy(d))).max()))
    return dict(lines=lines, circles=circles, square=square)


# ---------------------------------------------------------------- the two entry points

def evaluate(path, motor=None):
    """motor = (rated torque Nm, rotor inertia kg m^2) where analyze_axis.py doesn't know it (Z)."""
    raw = Path(path).read_bytes()
    d = read(path)
    duration = len(d["seg"]) * DT
    notes = []
    prog, segs = segments(d)
    d, segs = trim(d, segs)
    on, const = check_motion(d, prog, segs)
    full = prog in STROKES
    windows = on
    if not full:                    # on a circle an axis is at constant speed only for a moment
        windows = np.zeros(len(on), dtype=bool)
        for s, (a, b) in segs.items():
            windows[a:b] = s % 1000 in LINES
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")       # numpy: polyfit of a dead signal, analyse() rejects it itself
        axes = {a: axis_metrics(d, a, full, windows, on, notes, motor) for a in MOVING[prog]}
        if MOVING[prog][0] in COLS_SOLO:
            a = MOVING[prog][0]
            speed, rpm = (np.gradient(smooth(d[f"{a}_pos_fb"], 5), DT), d[f"{a}_vel_rpm"])
            axes[a].update(up_down(d, a, segs, const, float(np.sum(speed[on] * rpm[on]))))
    if not full:
        bus = {a: m["lcnc_lag_ms"] - m["lag_ms"] for a, m in axes.items()}
        dif = bus["x"] - (bus["y1"] + bus["y2"]) / 2
        if abs(dif) > 0.2:
            notes.append(f"the feedback of X is {dif:.1f} ms older than that of Y: the contour shows an error "
                         "of the bus that the machine does not have")
    return rounded(dict(
        method=METHOD, program=NAMES[prog], range="large" if prog in (4, 5, 6, 8, 10) else "small", version=VERSIONS[prog], file=Path(path).name,
        sha256=hashlib.sha256(raw).hexdigest(), duration_s=duration, notes=notes, axes=axes,
        gantry=gantry_metrics(d, on, segs.get(10)) if "y1" in MOVING[prog] else None,
        contour=None if full else contour_metrics(d, segs, const)))


def contour_free(path):
    """Largest and RMS distance between feedback and commanded path in XY, for any recording. Information only."""
    raw = Path(path).read_bytes()
    d = read(path)
    n, notes = len(d["seg"]), []
    j = jumps(d)
    head, tail = j[j < 500], j[j >= 500]
    lo = head[-1] + 20 if len(head) else 0
    hi = tail[0] - 5 if len(tail) else n
    if len(tail):
        notes.append(f"command jumps at {tail[0] * DT:.1f} s (machine off or abort): only the data before it is used")
    if hi - lo < 2000:
        raise Unusable("too little data before the command jump")
    d = {k: x[lo:hi] for k, x in d.items()}
    if np.ptp(d["y1_pos_cmd"] - d["y2_pos_cmd"]) > SYNC_TOL:
        raise Unusable("the commands of Y1 and Y2 do not move together")
    cx, cy, fx, fy = path_xy(d)
    if max(np.ptp(cx), np.ptp(cy)) < 1:
        raise Unusable("X and Y were not commanded to move during the recording")
    if not (np.ptp(fx) or np.ptp(fy)):
        raise Unusable("the feedback never moves: signal not connected")
    e = path_distance(cx, cy, fx, fy)
    step = np.concatenate(([0], np.hypot(np.diff(cx), np.diff(cy)) > 1e-5)).astype(int)
    went = np.cumsum(step)
    moving = went > np.concatenate((np.zeros(BACK, dtype=int), went[:-BACK]))      # standing still would dilute the RMS
    return rounded(dict(method=METHOD, file=Path(path).name, sha256=hashlib.sha256(raw).hexdigest(),
                        duration_s=n * DT, notes=notes, max_um=1000 * float(e.max()),
                        rms_um=1000 * float(np.sqrt(np.mean(e[moving] ** 2)))))


def show(r):
    f = lambda x, u="": "-" if x is None else f"{x:g}{u}"      # noqa: E731
    out = [f"{r['file']}: {r['duration_s']:g} s, method {r['method']}"
           + (f", program {r['program']} version {r['version']}" if "program" in r else "")]
    out += ["NOTE: " + n for n in r["notes"]]
    if "axes" not in r:
        return out + [f"distance to the commanded path: largest {r['max_um']:g} um, RMS {r['rms_um']:g} um"]
    for a, m in r["axes"].items():
        out.append(f"{a.upper():<3} lag {f(m['lag_ms'])} ms (LinuxCNC {f(m['lcnc_lag_ms'])}), vibration {f(m['vib_pct'])} % at "
                   f"{f(m['vib_hz'])} Hz, torque peak {f(m['peak_torque_pct'])} % RMS {f(m['rms_torque_pct'])} %")
        if m["inertia_ok"] is not None:
            out.append(f"    overshoot {f(m['overshoot_um'])} um, settling {f(m['settle_ms'])} ms, friction "
                       f"{f(m['friction_pct'])} %, inertia ratio {f(m['inertia_ratio'])} +- {f(m['inertia_se'])}"
                       + ("" if m["inertia_ok"] else " NOT TRUSTWORTHY"))
    if r["gantry"]:
        out.append(f"gantry: skew {f(r['gantry']['skew_um'])} um, Y1 against Y2 {f(r['gantry']['fight_pct'])} %")
    if r["contour"]:
        for c in r["contour"]["lines"]:
            out.append(f"{c['seg']:>5} line {c['angle']:>3} deg F{c['feed']}: max {c['max_um']:g} um, RMS {c['rms_um']:g}")
        for c in r["contour"]["circles"]:
            out.append(f"{c['seg']:>5} {c['dir']} R{c['radius']} F{c['feed']}: {c['min_um']:g} .. {c['max_um']:g} um, "
                       f"mean {c['mean_um']:g}, roundness {c['roundness_um']:g}, lag2 {c['lag2_um']:g}, amp2 {c['amp2_um']:g}, "
                       f"reversal X {c['quad_x_um']:g} Y {c['quad_y_um']:g}")
        if r["contour"]["square"]:
            out.append(f"      square: max {r['contour']['square']['max_um']:g} um")
    return out


def main(argv=None):
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("csv")
    q.add_argument("--json", action="store_true", help="print the metrics as JSON")
    q.add_argument("--free", action="store_true", help="only the distance to the commanded path, any program")
    o = q.parse_args(argv)
    try:
        r = (contour_free if o.free else evaluate)(o.csv)
    except Unusable as e:
        print(json.dumps({"unusable": str(e)}, indent=1) if o.json
              else f"UNUSABLE RECORDING: {e}\nNothing can be concluded from it. Repeat the recording.")
        return 2
    print(json.dumps(r, indent=1) if o.json else "\n".join(show(r)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
