#!/usr/bin/env python3
"""Evaluate a capture.sh recording of ONE axis, always with the same method.

    ./analyze_axis.py capture-x-093224.csv --param P1.037=37.7 --param P2.089=56 --param P2.000=56
    ./analyze_axis.py new.csv --compare results/x-baseline-2026-12-22.json --param ...

The axis comes from the file name (or --axis). Scaling comes from tune-<axis>.ini.
--param takes the values that were in the drive during the recording. They are only stored and
used for the checks that need them; a missing value is reported as unknown, never guessed.
Writes <csv>.json with all numbers. Needs python3-numpy.
Exit code: 0 = evaluated, 2 = recording not usable (nothing is concluded from it).
For the gantry (Y1+Y2 together) use capture-gantry.sh and analyze_gantry.py.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

METHOD = 1            # raise when a definition below changes: results of different methods don't compare
HERE = Path(__file__).resolve().parent
DT = 1e-3             # s, servo period
COLS = ["sample", "pos_cmd", "pos_fb", "ferr_drive", "vel_rpm", "torque_pct"]
# joint, drive counts per motor rev, (rated torque Nm, rotor inertia kg m^2 without brake) if known
AXES = {
    "x": (0, 16777216, (1.27, 0.277e-4)),
    "y1": (1, 16777216, (1.27, 0.277e-4)),
    "y2": (2, 16777216, (1.27, 0.277e-4)),
    "z": (3, 16777216, None),
    "a": (4, 1280000, None),
}
BAND = 0.01           # settling band, mm or deg
# limits for the assessment
MAX_OVER = 0.03       # overshoot at a stop, mm or deg
MAX_OSC = 3.0         # % rated torque in one line above 8 Hz that is no multiple of the motor speed
MAX_PEAK = 200.0      # % rated torque
MAX_JDEV = 0.15       # P1.037 may differ this much, relative to total inertia


class Unusable(Exception):
    pass


def smooth(x, n):
    """Zero-phase moving average, applied twice. n odd."""
    k = np.ones(n) / n
    for _ in range(2):
        x = np.convolve(np.pad(x, n // 2, mode="edge"), k, mode="valid")
    return x


def runs(mask, minlen):
    """[start, end) index pairs where mask is true for at least minlen samples."""
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return [(a, b) for a, b in zip(np.where(d == 1)[0], np.where(d == -1)[0]) if b - a >= minlen]


def read_table(path, cols, made_by):
    """The recording as an array with one column per name in cols. Raises Unusable if samples are missing."""
    lines = [ln.split() for ln in Path(path).read_text(errors="replace").splitlines() if ln.strip()]
    if not lines or lines[0] != cols:
        raise Unusable(f"not a {made_by} file: the header must be '{' '.join(cols)}'")
    # halsampler prints the word "overrun" when samples were lost; an interrupted run can end in half a line
    if any(r[0] == "overrun" for r in lines[1:]):
        raise Unusable("samples were lost (overrun)")
    try:
        a = np.array([r for r in lines[1:] if len(r) == len(cols)], dtype=float)
    except ValueError as e:
        raise Unusable(f"unreadable number: {e}")
    if len(a) < 2000:
        raise Unusable(f"only {len(a)} samples, at least 2000 needed")
    if np.any(np.diff(a[:, 0]) != 1):
        raise Unusable("gap in the sample numbers")
    return a


def load(path):
    a = read_table(path, COLS, "capture.sh")
    if not a[:, 1:].any():
        raise Unusable("every value is zero: wrong axis name in capture.sh, or the signals were not connected")
    d = {n: a[:, i] for i, n in enumerate(COLS)}
    notes = []
    # The command can't step by more than a few hundred mm/s: a jump is the recorder being connected
    # (start of the file) or machine off / abort (command jumps to the actual position).
    jumps = np.where(np.abs(np.diff(d["pos_cmd"], 2)) / DT > 20)[0]
    head = jumps[jumps < 500]
    lo = head[-1] + 20 if len(head) else 0
    tail = jumps[jumps >= 500]
    hi = tail[0] - 5 if len(tail) else len(a)
    if len(tail):
        notes.append(f"command jumps at {tail[0] * DT:.1f} s (machine off or abort): only the data before it is used")
    if hi - lo < 2000:
        raise Unusable("too little data before the command jump")
    return {k: v[lo:hi] for k, v in d.items()}, notes


def inertia_ok(r):
    """Is the inertia ratio of an analyse() result good enough to set P1.037 to it?"""
    j = r["inertia_ratio"]
    return bool(r["torque_fit_r2"] > 0.8 and 0 < j and r["inertia_ratio_se"] < 0.25 * (1 + j))


def analyse(d, upr, motor, keep=None, poly=0, ferr_sign=None):
    """All definitions of the method. upr = machine units per motor revolution.
    keep: evaluate only the samples where it is True (d stays one gapless recording, so nothing is
    differentiated across a cut). poly: degree of the position polynomial in the torque fit; a gantry needs 4,
    because Y1 and Y2 push against each other with a force that changes along the travel.
    ferr_sign: +1 if ferr_drive is command - feedback, -1 if reversed; None = the sign that makes the lag positive."""
    if keep is None:
        keep = np.ones(len(d["pos_cmd"]), dtype=bool)
    v_raw = np.gradient(d["pos_cmd"], DT)
    v = smooth(v_raw, 5)
    acc = smooth(np.gradient(v, DT), 5)
    if np.ptp(d["pos_cmd"][keep]) < 1:
        raise Unusable("the axis was not commanded to move during the recording")
    cv = runs((np.abs(acc) < 5) & (np.abs(v) > 2) & keep, 400)
    if not cv:
        raise Unusable("no move with at least 0.4 s of constant speed")
    err = d["pos_cmd"] - d["pos_fb"]

    # --- scaling: motor speed from the drive against motor speed from position
    fast = keep & (np.abs(v) > 0.5 * np.abs(v[keep]).max())
    rpm_pos = np.gradient(smooth(d["pos_fb"], 5), DT) / upr * 60
    scale = float(np.polyfit(rpm_pos[fast], d["vel_rpm"][fast], 1)[0])
    if not 0.95 < abs(scale) < 1.05:
        raise Unusable(f"drive speed is {scale:.3f} x the speed from position: check scaling / axis first")

    # --- following error at constant speed: mean over the last half of each window
    legs = []
    for a, b in cv:
        s = slice((a + b) // 2, b - 20)
        legs.append((v[s].mean(), d["ferr_drive"][s].mean(), err[s].mean()))
    legs = np.array(legs)
    if ferr_sign is None:         # negative: drive counts feedback - command
        ferr_sign = -1 if np.sum(legs[:, 0] * legs[:, 1]) < 0 else 1
    legs[:, 1] *= ferr_sign
    speeds = []
    for sp in sorted({round(abs(x), 1) for x in legs[:, 0]}):
        m = np.abs(np.abs(legs[:, 0]) - sp) < 0.06
        pos, neg = m & (legs[:, 0] > 0), m & (legs[:, 0] < 0)
        speeds.append(dict(
            speed=float(sp), n=int(m.sum()),
            ferr=float(np.abs(legs[m, 1]).mean()),
            lag_ms=float(1e3 * np.mean(legs[m, 1] / legs[m, 0])),
            lcnc_lag_ms=float(1e3 * np.mean(legs[m, 2] / legs[m, 0])),
            direction_diff=float(abs(np.abs(legs[pos, 1]).mean() - np.abs(legs[neg, 1]).mean()))
            if pos.any() and neg.any() else None))

    # --- stops: from the last commanded movement, worst stop counts
    over, tset, n_stop = 0.0, 0.0, 0
    for a, b in runs((np.abs(v_raw) < 1e-3) & keep, 250):
        sgn = np.sign(v[a - 15]) if a >= 20 else 0
        if sgn == 0:
            continue
        n_stop += 1
        e = -err[a:b]
        over = max(over, float((sgn * e).max()))
        out = np.where(np.abs(e) > BAND)[0]
        if len(out):
            tset = max(tset, float("inf") if out[-1] >= b - a - 5 else float(out[-1] + 1))

    # --- vibration: strongest torque line at constant speed, multiples of the motor speed left out
    osc = dict(hz=None, pct=0.0, speed=None)
    for a, b in cv:
        a += 150
        n = min(b - a, 4096)
        if n < 512:
            continue
        i = np.arange(n)
        x = d["torque_pct"][b - n:b]
        x = x - np.polyval(np.polyfit(i, x, 1), i)
        w = np.hanning(n)
        X = np.abs(np.fft.rfft(x * w)) * 2 / w.sum()
        f = np.fft.rfftfreq(n, DT)
        rev, width = abs(v[(a + b) // 2]) / upr, max(1.0, 2 / (n * DT))
        ok = f > 8
        for k in range(1, 9):
            ok &= np.abs(f - k * rev) > width
        if ok.any() and X[ok].max() > osc["pct"]:
            j = int(np.argmax(np.where(ok, X, 0)))
            osc = dict(hz=float(f[j]), pct=float(X[j]), speed=float(abs(v[(a + b) // 2])))

    # --- torque = inertia * acceleration + viscous * speed + friction * direction + offset, while moving.
    # Speed and torque go through the same smoothing, so the ramps are compared like for like.
    n = 11
    w = smooth(np.gradient(d["pos_fb"], DT), n) / upr * 2 * np.pi
    al = smooth(np.gradient(w, DT), n)
    tq = smooth(smooth(d["torque_pct"], n), n)
    m = keep & (np.abs(w) > 0.05 * np.abs(w[keep]).max())
    p = d["pos_fb"]
    u = 2 * (p - p[keep].min()) / np.ptp(p[keep]) - 1
    A = np.column_stack([al, w, np.sign(w)] + [u ** k for k in range(poly + 1)])[m]
    x, *_ = np.linalg.lstsq(A, tq[m], rcond=None)
    r = tq[m] - A @ x
    J_pct = float(x[0])                                       # % rated torque per rad/s^2
    se = float(np.sqrt(np.linalg.inv(A.T @ A)[0, 0] * r.var() * 4 * n))
    top = float(np.abs(w[keep]).max())
    res = dict(
        rpm_scale=scale, speeds=speeds, stops=n_stop, overshoot=over, settle_ms=tset, vibration=osc,
        max_accel=float(np.abs(acc[keep]).max()),
        peak_torque_pct=float(np.abs(d["torque_pct"][keep]).max()),
        rms_torque_pct=float(np.sqrt(np.mean(d["torque_pct"][keep] ** 2))),
        friction_pct=float(x[2] + x[1] * top),                # at the highest speed of the run
        torque_fit_r2=float(1 - r.var() / tq[m].var()),
        inertia_pct_per_rad_s2=J_pct, inertia_ratio=None, inertia_ratio_se=None)
    if motor:
        tr, jm = motor
        res["inertia_ratio"] = J_pct / 100 * tr / jm - 1
        res["inertia_ratio_se"] = se / 100 * tr / jm
    return res


def assess(r, p, target):
    """[(status, text)] with status OK / ACTION / OPEN."""
    out = []

    def add(ok, text):
        out.append(("OK" if ok else "ACTION", text))
    o = r["vibration"]
    ringing = o["pct"] > MAX_OSC
    add(not ringing, f"vibration {o['pct']:.1f} % (limit {MAX_OSC:.0f} %)" +
        (f" at {o['hz']:.0f} Hz: raise no gain, notch it or go back" if ringing else ""))
    if not r["stops"]:
        out.append(("OPEN", "overshoot: no stop with 0.25 s of dwell in the recording"))
    else:
        add(r["overshoot"] <= MAX_OVER, f"overshoot {1000 * r['overshoot']:.1f} um (limit {1000 * MAX_OVER:.0f} um)")
        add(np.isfinite(r["settle_ms"]), "settles inside the band" if np.isfinite(r["settle_ms"])
            else f"never settles inside {BAND} during the dwell")
    add(r["peak_torque_pct"] <= MAX_PEAK, f"peak torque {r['peak_torque_pct']:.0f} % (limit {MAX_PEAK:.0f} %)")
    bus = np.mean([s["lcnc_lag_ms"] - s["lag_ms"] for s in r["speeds"]])
    add(0 < bus < 4, f"LinuxCNC sees {bus:.1f} ms more lag than the drive (0 to 4 is normal)" +
        ("" if 0 < bus < 4 else ": check P3.018 digit B = 0"))
    j = r["inertia_ratio"]
    if j is None:
        out.append(("OPEN", "inertia ratio: motor data unknown, pass --trated and --jm"))
    elif not inertia_ok(r):
        out.append(("OPEN", "inertia ratio: torque fit not trustworthy, keep P1.037"))
    elif "P1.037" not in p:
        out.append(("OPEN", f"inertia ratio {j:.1f} measured, P1.037 of the drive not given"))
    else:
        ok = abs(j - p["P1.037"]) <= MAX_JDEV * (1 + p["P1.037"])
        add(ok, f"P1.037 = {p['P1.037']:g}, measured {j:.1f}" + ("" if ok else ": change it on its own, first"))
    lag = r["speeds"][-1]["lag_ms"]
    if target is None:
        out.append(("OPEN", f"lag {lag:.2f} ms: no target given (--target-lag, X and Y must match)"))
    else:
        add(abs(lag - target) <= 0.05 * target, f"lag {lag:.2f} ms, target {target:g} ms +-5 %")
    if "P2.089" in p and "P2.000" in p:
        add(p["P2.089"] <= 2 * p["P2.000"], f"P2.089 = {p['P2.089']:g}, limit 2 x P2.000 = {2 * p['P2.000']:g}")
    return out


def compare(new, old):
    if old.get("method") != new["method"] or old.get("axis") != new["axis"]:
        return ["NOT COMPARABLE: other axis or other method version. Re-evaluate the old CSV with this script."]
    a, b = old["result"], new["result"]
    sa, sb = [s["speed"] for s in a["speeds"]], [s["speed"] for s in b["speeds"]]
    if len(sa) != len(sb) or any(abs(x - y) > 0.2 for x, y in zip(sa, sb)) or \
            abs(a["max_accel"] - b["max_accel"]) > 0.05 * a["max_accel"]:
        return [f"NOT COMPARABLE: other test move (speeds {sa} / {sb}, "
                f"acceleration {a['max_accel']:.0f} / {b['max_accel']:.0f}). Repeat the same program."]
    if not a["stops"] or not b["stops"]:
        return ["NOT COMPARABLE: one recording has no complete stop."]
    out = [f"{'':32}{'before':>10}{'after':>10}"]
    row = lambda n, x, y, f: out.append(f"{n:<32}{x:>10{f}}{y:>10{f}}")
    row("lag, drive [ms]", a["speeds"][-1]["lag_ms"], b["speeds"][-1]["lag_ms"], ".2f")
    row("overshoot [um]", 1000 * a["overshoot"], 1000 * b["overshoot"], ".1f")
    row("settling [ms]", float(a["settle_ms"]), float(b["settle_ms"]), ".0f")
    row("vibration [% rated]", a["vibration"]["pct"], b["vibration"]["pct"], ".2f")
    row("peak torque [% rated]", a["peak_torque_pct"], b["peak_torque_pct"], ".0f")
    if a["inertia_ratio"] and b["inertia_ratio"]:
        row("inertia ratio", a["inertia_ratio"], b["inertia_ratio"], ".1f")
    ch = [f"{k} {old['params'].get(k, '?')} -> {new['params'].get(k, '?')}"
          for k in sorted(set(old["params"]) | set(new["params"])) if old["params"].get(k) != new["params"].get(k)]
    out.append("changed parameters: " + (", ".join(ch) or "none given"))
    if len(ch) > 1:
        out.append("WARNING: more than one change, the effect can't be assigned to one of them")
    return out


def param(s):
    m = re.fullmatch(r"[Pp](\d)\.(\d{3})=([-\d.]+)", s)
    if not m:
        raise argparse.ArgumentTypeError(f"'{s}': write it like P2.089=56")
    return f"P{m[1]}.{m[2]}", float(m[3])


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("csv")
    q.add_argument("--axis", choices=AXES)
    q.add_argument("--param", type=param, action="append", default=[], metavar="P2.089=56")
    q.add_argument("--target-lag", type=float, metavar="MS", help="lag the axis must reach to match the others")
    q.add_argument("--compare", metavar="JSON", help="result of an earlier recording")
    q.add_argument("--trated", type=float, help="rated motor torque [Nm]")
    q.add_argument("--jm", type=float, help="rotor inertia [kg m^2]")
    q.add_argument("-o", "--out", help="result file (default: <csv>.json)")
    o = q.parse_args()

    ax = o.axis
    if not ax:
        m = re.search(r"capture-(x|y1|y2|z|a)-", Path(o.csv).name)
        if not m:
            q.error("axis not in the file name (capture-<axis>-<time>.csv): pass --axis")
        ax = m[1]
    if (o.trated is None) != (o.jm is None):
        q.error("--trated and --jm belong together")
    joint, cpr, motor = AXES[ax]
    if o.trated:
        motor = (o.trated, o.jm)
    ini = (HERE / f"tune-{ax[0]}.ini").read_text()
    upr = cpr / float(re.search(rf"^COUNTS_J{joint}\s*=\s*(\S+)", ini, re.M)[1])
    u, fine = ("deg", "mdeg") if ax == "a" else ("mm", "um")

    try:
        d, notes = load(o.csv)
        r = analyse(d, upr, motor)
    except Unusable as e:
        print(f"UNUSABLE RECORDING: {e}\nNothing can be concluded from it. Repeat the recording.")
        sys.exit(2)
    p = dict(o.param)
    res = dict(method=METHOD, axis=ax, file=Path(o.csv).name, params=p, unit=u, notes=notes, result=r)

    print(f"{Path(o.csv).name}: axis {ax.upper()}, {len(d['sample']) * DT:.0f} s, method {METHOD}, "
          f"{upr:.3f} {u} per motor rev")
    print("drive parameters given: " + (", ".join(f"{k}={v:g}" for k, v in p.items()) or "none"))
    for n in notes:
        print("NOTE: " + n)
    print("\nMEASURED")
    for s in r["speeds"]:
        dd = "one direction only" if s["direction_diff"] is None else \
            f"directions differ by {1000 * s['direction_diff']:.1f} {fine}"
        print(f"  {s['speed']:6.1f} {u}/s, {s['n']:2d} legs: following error {s['ferr']:.3f} {u} = {s['lag_ms']:.2f} ms "
              f"(LinuxCNC {s['lcnc_lag_ms']:.2f} ms), {dd}")
    print(f"  stops: {r['stops']}, overshoot {1000 * r['overshoot']:.1f} {fine}, "
          f"inside {BAND} {u} after {r['settle_ms']:.0f} ms")
    o_ = r["vibration"]
    print(f"  strongest vibration {o_['pct']:.2f} % rated" + (f" at {o_['hz']:.0f} Hz" if o_["hz"] else ""))
    print(f"  torque: peak {r['peak_torque_pct']:.0f} %, RMS {r['rms_torque_pct']:.0f} %, friction {r['friction_pct']:.1f} %")
    if r["inertia_ratio"] is not None:
        print(f"  inertia ratio {r['inertia_ratio']:.1f} +- {r['inertia_ratio_se']:.1f} (scatter only, real about 10 %), "
              f"fit R2 {r['torque_fit_r2']:.2f}")
    print(f"  0x606C scale {r['rpm_scale']:.4f}")
    print("\nASSESSMENT")
    res["assessment"] = assess(r, p, o.target_lag)
    for s, t in res["assessment"]:
        print(f"  {s:<7} {t}")
    if o.compare:
        print("\nCOMPARISON with " + Path(o.compare).name)
        for ln in compare(res, json.loads(Path(o.compare).read_text())):
            print("  " + ln)
    out = Path(o.out or str(o.csv).removesuffix(".csv") + ".json")
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
