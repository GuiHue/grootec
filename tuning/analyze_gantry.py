#!/usr/bin/env python3
"""Evaluate a capture-gantry.sh recording of the Y1/Y2 gantry and suggest the next drive settings.

    ./analyze_gantry.py capture-gantry-lvl19-*.csv
    ./analyze_gantry.py new.csv --kpp 56 --kvp 226 --kvi 36 --jratio 5.5 --p2089 56

The options are the values that were in BOTH drives during the recording (default: Dec 2026 screenshot).
In mode 3 (two degree of freedom control on) P2.002 has no effect and P2.089 sets the lag. Only for drives
running with P2.094 bit 12 = 0 add --no-2dof and --pfg <P2.002>.
Needs python3-numpy. With python3-matplotlib it also writes <file>.png.
"""
import argparse
import sys

import numpy as np

PITCH = 10.0          # mm per motor rev (direct drive 1610)
JM = 0.277e-4         # kg m^2, ECMA-Cx0604 without brake (0.30e-4 with brake: use --jm)
TRATED = 1.27         # Nm, 100 % of 0x6077
DT = 1e-3             # s, servo period
AX = ("y1", "y2")
TWO_PI = 2 * np.pi


def smooth(x, n):
    """Zero-phase moving average, applied twice."""
    k = np.ones(n) / n
    for _ in range(2):
        x = np.convolve(np.pad(x, n // 2, mode="edge"), k, mode="valid")
    return x


def runs(mask, minlen):
    """[start, end) index pairs where mask is true for at least minlen samples."""
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return [(a, b) for a, b in zip(np.where(d == 1)[0], np.where(d == -1)[0]) if b - a >= minlen]


def load(path):
    with open(path) as f:
        names = f.readline().split()
        # halsampler prints the word "overrun" instead of data when samples were lost
        lines = [ln for ln in f if ln.strip()]
    lost = sum("overrun" in ln for ln in lines)
    rows = [ln.split() for ln in lines if "overrun" not in ln]
    rows = [r for r in rows if len(r) == len(names)]
    if len(rows) < 2000:
        sys.exit(f"{path}: only {len(rows)} usable samples")
    a = np.array(rows, dtype=float)
    d = {n: a[:, i] for i, n in enumerate(names)}
    lost += int(np.sum(np.diff(d["sample"]) != 1))
    # machine off / abort makes the command jump to the actual position: use only the data before it
    jump = np.where(np.abs(np.diff(d["y1_pos_cmd"], 2)) / DT > 20)[0]
    if len(jump):
        cut = jump[0] - 5
        print(f"WARNING: command jumps at {cut * DT:.1f} s (machine off or sample gap). Using only the data before it.")
        if cut < 2000:
            sys.exit("too little data before the jump, repeat the recording")
        d = {k: x[:cut] for k, x in d.items()}
    return d, lost


def prepare(d):
    """Command velocity/acceleration (mm/s, mm/s^2) and constant-speed windows."""
    v = np.gradient(d["y1_pos_cmd"], DT)
    d["v"] = smooth(v, 5)
    d["a"] = smooth(np.gradient(d["v"], DT), 5)
    d["cv"] = runs((np.abs(d["a"]) < 5) & (np.abs(d["v"]) > 2), 400)
    d["stops"] = runs(np.abs(v) < 1e-3, 250)


def lag(d, ax):
    """Following error per speed in ms, from constant-speed windows (last half of each)."""
    vs, es, es_lcnc = [], [], []
    for a, b in d["cv"]:
        s = slice((a + b) // 2, b - 20)
        vs.append(d["v"][s].mean())
        es.append(d[f"{ax}_ferr_drive"][s].mean())
        es_lcnc.append((d[f"{ax}_pos_cmd"][s] - d[f"{ax}_pos_fb"][s]).mean())
    vs, es, es_lcnc = map(np.array, (vs, es, es_lcnc))
    if len(vs) < 3 or np.ptp(np.abs(vs)) < 10:
        sys.exit("not enough constant-speed moves at different speeds: run nc/tune_y_gantry.ngc")
    A = np.column_stack([vs, np.sign(vs)])
    t, c = np.linalg.lstsq(A, es, rcond=None)[0]
    t2, _ = np.linalg.lstsq(A, es_lcnc, rcond=None)[0]
    if t2 * t < 0 and abs(t) > 1e-3:      # drive counts fb-cmd instead of cmd-fb
        t, c = -t, -c
    return dict(ms=t * 1e3, const=c, lcnc_ms=t2 * 1e3)


def inertia(d, ax, jm):
    """T = J*alpha + B*omega + Tc*sign + polynomial(position) by least squares while moving.
    The polynomial takes up Y1 and Y2 pushing against each other, which changes along the travel."""
    n = 11
    w = smooth(np.gradient(d[f"{ax}_pos_fb"], DT), n) / PITCH * TWO_PI        # rad/s
    al = np.gradient(w, DT)
    al, tq = smooth(al, n), smooth(smooth(d[f"{ax}_torque_pct"], n), n) * TRATED / 100
    m = np.abs(w) > 5.0
    y = d[f"{ax}_pos_fb"]
    u = 2 * (y - y.min()) / np.ptp(y) - 1
    A = np.column_stack([al, w, np.sign(w)] + [u ** k for k in range(5)])[m]
    x, *_ = np.linalg.lstsq(A, tq[m], rcond=None)
    r = tq[m] - A @ x
    cov = np.linalg.inv(A.T @ A) * r.var()
    # samples are correlated by the smoothing: scale the error up accordingly
    se = np.sqrt(cov[0, 0] * 4 * n)
    return dict(J=x[0], se=se, visc=x[1], coul=x[2], ratio=x[0] / jm - 1, ratio_se=se / jm)


def settling(d, ax, band=0.01):
    """Overshoot beyond the target and time until the error stays inside band, worst stop."""
    over, tset = [0.0], [0.0]
    for a, b in d["stops"]:
        if a < 20:
            continue
        sgn = np.sign(d["v"][a - 15])
        if sgn == 0:
            continue
        e = d[f"{ax}_pos_fb"][a:b] - d[f"{ax}_pos_cmd"][a:b]
        over.append((sgn * e).max())
        out = np.where(np.abs(e) > band)[0]
        # still outside at the end of the dwell: never settled
        tset.append(0 if len(out) == 0 else np.inf if out[-1] >= b - a - 5 else out[-1] + 1)
    return dict(over=max(over), ms=max(tset))


def vibration(d, ax):
    """Strongest torque line at constant speed that is not a multiple of the screw speed."""
    best = dict(hz=0.0, amp=0.0, v=0.0, rev=0.0)
    for a, b in d["cv"]:
        a = a + 150
        if b - a < 512:
            continue
        x = d[f"{ax}_torque_pct"][a:b]
        n = min(len(x), 4096)
        x = x[-n:] - np.polyval(np.polyfit(np.arange(n), x[-n:], 1), np.arange(n))
        win = np.hanning(n)
        X = np.abs(np.fft.rfft(x * win)) * 2 / win.sum()
        f = np.fft.rfftfreq(n, DT)
        rev = abs(d["v"][(a + b) // 2]) / PITCH
        width = max(1.0, 2 / (n * DT))
        near = np.abs(f - rev) < width
        best["rev"] = max(best["rev"], X[near].max() if near.any() else 0.0)
        ok = f > 8
        for k in range(1, 9):
            ok &= np.abs(f - k * rev) > width
        if ok.any() and X[ok].max() > best["amp"]:
            i = np.argmax(np.where(ok, X, 0))
            best.update(hz=f[i], amp=X[i], v=abs(d["v"][(a + b) // 2]))
    return best


def fight(d):
    """Half torque difference Y1-Y2 over position in the long slow scan, both directions averaged."""
    y = d["y1_pos_cmd"]
    long = sorted(d["cv"], key=lambda r: abs(y[r[1] - 1] - y[r[0]]), reverse=True)[:2]
    if len(long) < 2 or d["v"][long[0][0] + 50] * d["v"][long[1][0] + 50] > 0:
        return None
    lo = max(min(y[a], y[b - 1]) for a, b in long) + 5
    hi = min(max(y[a], y[b - 1]) for a, b in long) - 5
    if hi - lo < 100:
        return None
    grid = np.linspace(lo, hi, int((hi - lo) / 10) + 1)
    out = []
    for a, b in long:
        h = smooth((d["y1_torque_pct"][a:b] - d["y2_torque_pct"][a:b]) / 2, 201)
        i = np.argsort(y[a:b])
        out.append(np.interp(grid, y[a:b][i], h[i]))
    return grid, (out[0] + out[1]) / 2


def advise(p, L, I, S, V, F):
    """One iteration of settings. Returns [(parameter, now, next, reason)] and notes."""
    rows, notes = [], []
    jr = float(np.mean([I[a]["ratio"] for a in AX]))
    jse = max(I[a]["ratio_se"] for a in AX)
    lag_ms = float(np.mean([L[a]["ms"] for a in AX]))
    osc = max((V[a] for a in AX), key=lambda x: x["amp"])
    over = max(S[a]["over"] for a in AX)
    good_j = 0 < jr < 30 and jse < 0.25 * (1 + jr)
    bw = p.kvp / TWO_PI
    bw_eff = bw * (1 + p.jratio) / (1 + jr) if good_j else bw

    ringing = osc["amp"] > p.osc
    if not good_j:
        notes.append("Inertia estimate not trustworthy (error bar too large). Keep P1.037 and repeat the run.")
    if ringing:
        notes.append(f"Oscillation at {osc['hz']:.0f} Hz, {osc['amp']:.1f} % torque (at {osc['v']:.0f} mm/s). "
                     "Do not raise any gain. " +
                     ("Set a notch (P2.023/P2.024, or auto resonance suppression) at this frequency on both drives, "
                      "or go back 2 levels." if osc["hz"] >= 50 else
                      "Below 50 Hz a notch cannot reach it: go back 2 levels."))
        rows.append(("P2.031 level", "-", "2 lower", "ringing"))
        return rows, notes, bw_eff
    if good_j and abs(jr - p.jratio) > 0.15 * (1 + p.jratio):
        rows.append(("P1.037", f"{p.jratio:.1f}", f"{jr:.1f}",
                     f"measured. Real speed bandwidth is {bw_eff:.0f} Hz, not the {bw:.0f} Hz the drive shows. "
                     "Changing it changes the real gain"))
        notes.append("Change P1.037 on its own first. In mode 3 the drive then recalculates its gains: "
                     "read P2.000/P2.004/P2.006 again and pass the new values with the next recording.")
        return rows, notes, bw_eff
    p2089_max = 2 * p.kpp               # A3-EP manual 5.7.5.3
    if over > p.max_over:
        why = f"overshoot {over * 1000:.0f} um at the stops"
        if p.dof2 and p.p2089 > 1.05 * p.kpp:
            rows.append(("P2.089", f"{p.p2089:.0f}", f"{max(p.kpp, p.p2089 / 1.25):.0f}", why + ", same value on X"))
        elif not p.dof2 and p.pfg > 0:
            rows.append(("P2.002", f"{p.pfg:.0f} %", f"{max(0, p.pfg - 20):.0f} %", why))
        else:
            notes.append(f"{why[0].upper()}{why[1:]} although the command gain is not raised: the speed loop is too slow "
                         "for the position loop. Check P1.037, then raise P2.031.")
        if rows or bw >= p.target_bw - 2:
            return rows, notes, bw_eff
    if bw < p.target_bw - 2:
        nb = min(bw * 1.35, p.target_bw)
        kvp = TWO_PI * nb
        rows.append(("P2.031 level", "-", f"raise until {nb:.0f} Hz shown", f"no ringing found at {bw:.0f} Hz"))
        rows.append(("  = P2.004", f"{p.kvp:.0f}", f"{kvp:.0f}", "2*pi*bandwidth (drive sets it in mode 3)"))
        rows.append(("  = P2.000", f"{p.kpp:.0f}", f"{kvp / 4:.0f}", "P2.004 / 4 (drive sets it in mode 3)"))
        rows.append(("  = P2.006", f"{p.kvi:.0f}", f"{nb:.0f}", "bandwidth (drive sets it in mode 3)"))
        rows.append(("P2.089", f"{p.p2089:.0f}", f"{kvp / 4:.0f}", "same as P2.000 (A3 manual 5.7.5.3), limit is 2 x"))
        return rows, notes, bw_eff
    room = over < 0.8 * p.max_over      # otherwise the next step would only bounce back over the limit
    if p.dof2:
        if room and p.p2089 < 0.98 * p2089_max:
            rows.append(("P2.089", f"{p.p2089:.0f}", f"{min(p.p2089 * 1.25, p2089_max):.0f}",
                         f"{lag_ms:.1f} ms lag left, limit is 2 x P2.000 = {p2089_max:.0f}. Same value on X"))
            return rows, notes, bw_eff
        notes.append(f"Stop here with {lag_ms:.1f} ms lag. Give X the same P2.089: equal lag keeps the contour.")
        return rows, notes, bw_eff
    if abs(lag_ms) > 1.5 and p.pfg < 100 and room:
        rows.append(("P2.002", f"{p.pfg:.0f} %", f"{min(100, p.pfg + (50 if p.pfg < 50 else 20)):.0f} %",
                     f"{lag_ms:.1f} ms lag left at constant speed. Same value on X"))
        return rows, notes, bw_eff
    notes.append("Stop here, targets met. Or raise --target-bw if the machine needs more stiffness.")
    return rows, notes, bw_eff


def plot(path, d, F):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    t = np.arange(len(d["v"])) * DT
    fig, ax = plt.subplots(4, 1, figsize=(13, 13))
    ax[0].plot(t, d["v"], "k", lw=.7)
    ax[0].set_ylabel("command speed [mm/s]")
    for a, c in zip(AX, ("tab:blue", "tab:orange")):
        ax[1].plot(t, d[f"{a}_ferr_drive"], c, lw=.7, label=a.upper())
        ax[2].plot(t, d[f"{a}_torque_pct"], c, lw=.5, label=a.upper())
    ax[1].set_ylabel("drive following error [mm]")
    ax[2].set_ylabel("torque [% rated]")
    ax[2].set_xlabel("time [s]")
    if F is not None:
        ax[3].plot(F[0], F[1], "tab:red")
        ax[3].axhline(0, color="k", lw=.5)
    ax[3].set_xlabel("Y position [mm, motor coordinates]")
    ax[3].set_ylabel("fighting: (Y1-Y2)/2 [% rated]")
    for x in ax[:3]:
        x.sharex(ax[0])
    for x in ax:
        x.grid(alpha=.3)
    ax[1].legend(loc="upper right")
    fig.tight_layout()
    out = path.rsplit(".", 1)[0] + ".png"
    fig.savefig(out, dpi=110)
    return out


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("csv")
    q.add_argument("--kpp", type=float, default=40, help="P2.000 [rad/s]")
    q.add_argument("--kvp", type=float, default=163, help="P2.004 [rad/s]")
    q.add_argument("--kvi", type=float, default=26, help="P2.006")
    q.add_argument("--pfg", type=float, default=0, help="P2.002 [%%], only used with --no-2dof")
    q.add_argument("--no-2dof", dest="dof2", action="store_false", help="P2.094 bit 12 is 0 in the drives")
    q.add_argument("--p2089", type=float, default=30, help="P2.089 [rad/s]")
    q.add_argument("--jratio", type=float, default=3.2, help="P1.037")
    q.add_argument("--jm", type=float, default=JM, help="rotor inertia [kg m^2]")
    q.add_argument("--target-bw", type=float, default=36, help="speed loop bandwidth to aim for [Hz]")
    q.add_argument("--osc", type=float, default=3.0, help="torque line counted as ringing [%% rated]")
    q.add_argument("--max-over", type=float, default=0.03, help="allowed overshoot at a stop [mm]")
    p = q.parse_args()

    d, lost = load(p.csv)
    prepare(d)
    L = {a: lag(d, a) for a in AX}
    I = {a: inertia(d, a, p.jm) for a in AX}
    S = {a: settling(d, a) for a in AX}
    V = {a: vibration(d, a) for a in AX}
    F = fight(d)

    print(f"{p.csv}: {len(d['v']) * DT:.0f} s, max {np.abs(d['v']).max():.0f} mm/s, "
          f"max accel {np.abs(d['a']).max():.0f} mm/s^2" + (f", {lost} GAPS (samples lost)" if lost else ""))
    for a in AX:      # plausibility of the 0x606C scale
        fast = np.abs(d["v"]) > 20
        k = np.polyfit(np.gradient(d[f"{a}_pos_fb"], DT)[fast] / PITCH * 60, d[f"{a}_vel_rpm"][fast], 1)[0]
        if not 0.95 < abs(k) < 1.05:
            print(f"WARNING {a}: rpm from 0x606C is {k:.2f} x the rpm from position: check scaling first")

    print(f"\n{'':34}{'Y1':>10}{'Y2':>10}")

    def line(name, fmt, f):
        print(f"{name:<34}" + "".join(f"{f(a):>10{fmt}}" for a in AX))
    line("following error per speed [ms]", ".2f", lambda a: L[a]["ms"])
    line("  same, as seen by LinuxCNC [ms]", ".2f", lambda a: L[a]["lcnc_ms"])
    line("  max during run, drive [mm]", ".3f", lambda a: np.abs(d[f"{a}_ferr_drive"]).max())
    line("load/motor inertia ratio", ".2f", lambda a: I[a]["ratio"])
    line("  +/- (scatter only, real ~10 %)", ".2f", lambda a: I[a]["ratio_se"])
    line("friction, constant part [% rated]", ".1f", lambda a: 100 * I[a]["coul"] / TRATED)
    line("friction at 100 mm/s [% rated]", ".1f",
         lambda a: 100 * (I[a]["coul"] + I[a]["visc"] * TWO_PI * 100 / PITCH) / TRATED)
    line("peak torque [% rated]", ".0f", lambda a: np.abs(d[f"{a}_torque_pct"]).max())
    line("RMS torque [% rated]", ".0f", lambda a: np.sqrt(np.mean(d[f"{a}_torque_pct"] ** 2)))
    line("overshoot at stop [um]", ".0f", lambda a: 1000 * S[a]["over"])
    line("settling to 0.01 mm [ms]", ".0f", lambda a: S[a]["ms"])
    line("strongest vibration [Hz]", ".0f", lambda a: V[a]["hz"])
    line("  amplitude [% rated]", ".1f", lambda a: V[a]["amp"])
    line("once-per-screw-turn torque [%]", ".1f", lambda a: V[a]["rev"])

    s1 = d["y1_pos_fb"] - d["y1_pos_cmd"]
    s2 = d["y2_pos_fb"] - d["y2_pos_cmd"]
    print(f"\ngantry skew while moving, max      {1000 * np.abs(s1 - s2).max():.0f} um")
    if F is not None:
        i = np.argmax(np.abs(F[1]))
        n = F[1][i] / 100 * TRATED * TWO_PI / (PITCH / 1000)
        print(f"static fighting Y1 against Y2      {F[1].min():+.1f} ... {F[1].max():+.1f} % rated, "
              f"worst at Y={F[0][i]:.0f} ({abs(n):.0f} N per screw)")
        if np.abs(F[1]).max() > 15:
            print("  -> above 15 %: squaring (HOME_OFFSET), screw alignment or lead error. Tuning will not fix this.")

    T = float(np.mean([L[a]["ms"] for a in AX]))
    ff = 1 if p.dof2 else 1 - p.pfg / 100
    bus = float(np.mean([L[a]["lcnc_ms"] for a in AX])) - T
    if not 0 < bus < 4:
        print(f"\nWARNING: LinuxCNC sees {bus:.1f} ms more lag than the drive reports, about 2 ms is normal. "
              "Check P3.018 digit B = 0, otherwise 0x60F4 can leave out the lag of the command filter.")
    print(f"\nlag per speed: measured {T:.1f} ms; expected {1000 * ff / p.kpp:.1f} ms if P2.000 rules it, "
          f"{1000 * ff / p.p2089:.1f} ms if P2.089 rules it")
    rows, notes, bw_eff = advise(p, L, I, S, V, F)
    print("\nNEXT STEP (same values in both drives, both servos off while they differ)")
    for r in rows:
        print(f"  {r[0]:<14}{r[1]:>8}  ->  {r[2]:<26}{r[3]}")
    for n in notes:
        print("  " + n)
    out = plot(p.csv, d, F)
    if out:
        print(f"\nplot: {out}")


if __name__ == "__main__":
    main()
