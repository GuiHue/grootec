#!/usr/bin/env python3
"""How much reserve does the control loop of an axis have? Evaluates a recording of nc/loop_*.ngc.

    loop/analyze_loop.py rec-loop_x-run-....csv [--png loop.png] [--compare earlier.json]

Replaces the System Analysis of ASDA-Soft for X and does the same for Y, Z and A, where ASDA-Soft must not be used.

While the axis moves slowly, components/loop_probe.comp adds a small known torque d to the motor torque. The loop answers, and the drive
reports the whole torque T. With the open loop L of the drive (speed and position controller, filters, motor, mechanics):

    T / d = 1 / (1 + L)          so          L = d / T - 1

 peak  largest |T / d| = how much the loop enlarges a disturbance at its worst frequency (sensitivity peak). Read directly from the
       recording, no assumption in it. This is the figure to tune by. It guarantees a gain margin of at least peak / (peak - 1) and a
       phase margin of at least 2 asin(1 / (2 peak)).
 fc, pm  gain crossover and phase margin of the speed loop, as ASDA-Soft shows them: the position controller (P2.000) is taken out.
 gm    gain margin. LESS CERTAIN, because it depends on the delay between sending d and measuring T, which is estimated from the recording
       itself. In tests with the real loops of X (.dit files) it was up to 5 dB too low and never more than 3 dB too high.

Reads files only. Needs python3-numpy, the picture python3-matplotlib.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

METHOD = 1              # raise when a definition below changes
N = 4096                # servo cycles per repetition of the signal, as in components/loop_probe.comp
DT = 0.001
PROGRAMS = {41: ("x", ("x",)), 42: ("y", ("y1", "y2")), 43: ("z", ("z",)), 44: ("a", ("a",))}
WAIT = 500              # cycles at constant speed before the first repetition that counts: fading in and the start of the move
DELAY_FROM = 200.0      # Hz: above it the loop is so weak that the phase of T / d is only the delay
MOST_DELAY = 0.006      # s
GOOD, EDGE = 1.7, 2.0   # peak: up to GOOD there is reserve, above EDGE there is too little. Usual rule: 1.3 to 2
NOISY = 0.25            # a line whose scatter is larger than this share of the value is left out
FEWEST = 3              # repetitions


class Unusable(Exception):
    pass


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        names = f.readline().split()
        if names[:4] != ["sample", "prog", "ver", "seg"] or names[-1:] != ["loop_signal"]:
            raise Unusable("not a recording of record.sh loop_x, loop_y, loop_z or loop_a")
        try:
            a = np.loadtxt(f, ndmin=2)
        except ValueError as e:
            raise Unusable(f"not readable, or samples were lost: {e}") from None
    if a.shape[1] != len(names) or len(a) < N or not np.isfinite(a).all() or np.any(np.diff(a[:, 0]) != 1):
        raise Unusable("the recording is incomplete")
    return dict(zip(names, a.T))


def windows(d, drive, seg):
    """[(first, last)] whole repetitions of the signal while the axis moves at constant speed"""
    v = np.diff(d[f"{drive}_pos_cmd"], prepend=d[f"{drive}_pos_cmd"][0]) / DT
    on = (np.rint(d["seg"]) == seg) & (np.abs(v) > 0.1)
    if not on.any():
        return []
    top = np.median(np.abs(v[on]))
    ok = on & (np.abs(np.abs(v) / top - 1) < 0.02)
    edge = np.flatnonzero(np.diff(np.r_[0, ok.astype(np.int8), 0]))
    out = []
    for a, b in zip(edge[::2], edge[1::2]):
        out += [(s, s + N) for s in range(a + WAIT, b - N + 1, N)]
    return out


def answer(d, drive, seg, sign=1):
    """(frequency, T / d, relative scatter, repetitions) at the frequencies the signal contains"""
    where = windows(d, drive, seg)
    if len(where) < FEWEST:
        raise Unusable(f"only {len(where)} repetitions of the signal at constant speed, at least {FEWEST} are needed: program stopped, or feed override not 100 %?")
    ref = np.array([np.fft.rfft(d["loop_signal"][a:b]) for a, b in where]) * sign
    if np.abs(d["loop_signal"][where[0][0]:where[0][1]]).max() < 1:
        raise Unusable("there was no test signal: was LinuxCNC started with run-loop.sh?")
    tq = np.array([np.fft.rfft((d[f"{drive}_torque_pct"][a:b] - d[f"{drive}_torque_pct"][a:b].mean())) for a, b in where])
    k = np.flatnonzero(np.abs(ref).mean(0) > 0.2 * np.abs(ref).mean(0).max())
    each = tq[:, k] / ref[:, k]
    s = each.mean(0)
    scatter = each.std(0, ddof=1) / np.sqrt(len(where)) / np.abs(s)
    return k / (N * DT), s, scatter, len(where)


def smooth(y):
    """Mean of three neighbours, by which single noisy lines lose their weight"""
    p = np.r_[y[:1], y, y[-1:]]
    return (p[:-2] + p[1:-1] + p[2:]) / 3


def delay(f, s):
    """Seconds between d and T, from the phase at high frequencies where the loop hardly acts"""
    m = f > DELAY_FROM
    t = np.arange(0, MOST_DELAY, 1e-5)
    return float(t[np.argmin([np.sum(np.angle(s[m] * np.exp(2j * np.pi * f[m] * q)) ** 2) for q in t])])


def cross(f, loop):
    """fc, pm, fp, gm of an open loop given at a few dozen frequencies. None where it isn't in the range."""
    mag, out = 20 * np.log10(np.abs(loop)), dict(fc=None, pm=None, fp=None, gm=None)
    down = np.flatnonzero((mag[:-1] >= 0) & (mag[1:] < 0))
    if not len(down):
        return out
    k = int(down[-1])
    w = mag[k] / (mag[k] - mag[k + 1])
    out["fc"] = float(np.exp(np.log(f[k]) + w * np.log(f[k + 1] / f[k])))
    ph = np.unwrap(np.angle(loop[k:]))
    if ph[0] > 0:
        ph -= 2 * np.pi                         # the phase of an open loop at its crossover lies between -360 and 0
    out["pm"] = float(180 + np.degrees(ph[0] + w * (ph[1] - ph[0])))
    under = np.flatnonzero((ph[:-1] > -np.pi) & (ph[1:] <= -np.pi))
    if len(under):
        i = int(under[0])
        q = (ph[i] + np.pi) / (ph[i] - ph[i + 1])
        out["fp"] = float(f[k + i] + q * (f[k + i + 1] - f[k + i]))
        out["gm"] = float(-(mag[k + i] + q * (mag[k + i + 1] - mag[k + i])))
    return out


def one(d, drive, seg, sign, kpp):
    f, s, scatter, n = answer(d, drive, seg, sign)
    ok = scatter < NOISY
    if ok.sum() < 0.6 * len(f):
        raise Unusable(f"{drive.upper()}: the answer to the signal is lost in noise at {int((~ok).sum())} of {len(f)} frequencies")
    f, s, scatter = f[ok], s[ok], scatter[ok]
    size = smooth(np.abs(s))
    i = int(np.argmax(size))
    tau = delay(f, s)
    full = smooth(1 / (s * np.exp(2j * np.pi * f * tau)) - 1)
    out = {"repetitions": n, "peak": round(float(size[i]), 3), "peak_hz": round(float(f[i]), 1), "delay_ms": round(tau * 1000, 2),
           "scatter_pct": round(float(100 * np.median(scatter)), 1)}
    p = out["peak"]
    if p > 1.02:
        out |= {"gm_at_least": round(20 * np.log10(p / (p - 1)), 1), "pm_at_least": round(2 * np.degrees(np.arcsin(min(1, 1 / (2 * p)))), 0)}
    speed = full / (1 + kpp / (2j * np.pi * f)) if kpp else full
    out |= {k: None if v is None else round(v, 1) for k, v in cross(f, speed).items()}
    out["curve"] = {"hz": [round(float(v), 2) for v in f], "answer": [round(float(v), 4) for v in np.abs(s)],
                    "loop_db": [round(float(v), 2) for v in 20 * np.log10(np.abs(speed))], "loop_deg": [round(float(v), 1) for v in np.degrees(np.angle(speed))]}
    return out


def evaluate(path, params=None):
    d = read(path)
    if not d["seg"].any():
        raise Unusable("the program never switched the signal on")
    prog = set(np.rint(d["prog"][d["seg"] != 0]).astype(int))
    if len(prog) != 1 or next(iter(prog)) not in PROGRAMS:
        raise Unusable("not one of the programs nc/loop_*.ngc")
    axis, drives = PROGRAMS[prog.pop()]
    params = params or {}
    out = {"method": METHOD, "axis": axis, "file": Path(path).name, "params": params, "drives": {}, "against": {}, "notes": []}
    for a in drives:
        kpp = params.get(a, {}).get("P2.000")
        if not kpp:
            out["notes"].append(f"{a.upper()}: P2.000 is not known, so the phase margin is that of speed and position loop together and too low")
        out["drives"][a] = one(d, a, 50, 1, kpp)
        if axis == "y":
            try:
                out["against"][a] = one(d, a, 51, 1 if a == "y1" else -1, kpp)
            except Unusable as e:
                out["notes"].append(f"Y1 against Y2 not evaluated: {e}")
    return out


def verdict(peak):
    return "reserve" if peak <= GOOD else "at the edge" if peak <= EDGE else "TOO LITTLE RESERVE"


def num(v, unit=""):
    return "-" if v is None else f"{v:g}{unit}"


def show(r, old=None):
    print(f"Loop measurement of {r['axis'].upper()}, {r['file']}")
    for title, group in (("", "drives"), (" (Y1 against Y2)", "against")):
        for a, v in r[group].items():
            was = (old or {}).get(group, {}).get(a)
            print(f"  {a.upper()}{title}: peak {v['peak']:.2f} at {v['peak_hz']:g} Hz, {verdict(v['peak'])}" + (f" (before: {was['peak']:.2f} at {was['peak_hz']:g} Hz)" if was else ""))
            print(f"      speed loop: phase margin {num(v['pm'], ' deg')} at {num(v['fc'], ' Hz')}, gain margin about {num(v['gm'], ' dB')} at {num(v['fp'], ' Hz')}"
                  f" (certain: at least {num(v.get('gm_at_least'), ' dB')})")
            print(f"      {v['repetitions']} repetitions, scatter {v['scatter_pct']:g} %, delay {v['delay_ms']:g} ms")
            if v["scatter_pct"] > 8:
                print("      !! much scatter, repeat the measurement before you decide anything by it")
    for n in r["notes"]:
        print("  Note:", n)


def plot(path, r):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(3, 1, figsize=(10, 9), sharex=True, layout="constrained")
    for group, style in (("drives", "-"), ("against", "--")):
        for a, v in r[group].items():
            c, label = v["curve"], a.upper() + (" against the other" if group == "against" else "")
            ax[0].semilogx(c["hz"], c["answer"], style, label=f"{label}: peak {v['peak']:.2f} at {v['peak_hz']:g} Hz")
            ax[1].semilogx(c["hz"], c["loop_db"], style, label=f"{label}: phase margin {num(v['pm'], ' deg')} at {num(v['fc'], ' Hz')}")
            ax[2].semilogx(c["hz"], c["loop_deg"], style)
    ax[0].axhline(EDGE, color="0.4", ls=":")
    ax[1].axhline(0, color="0.4", lw=0.8)
    ax[0].set(ylabel="Answer T / d", title=f"Loop measurement {r['axis'].upper()}: how much a disturbance is enlarged (dotted: limit {EDGE:g})")
    ax[1].set(ylabel="Speed loop, gain (dB)")
    ax[2].set(ylabel="Speed loop, phase (deg)", xlabel="Frequency (Hz)", ylim=(-180, 180), yticks=range(-180, 181, 60))
    for a in ax:
        a.grid(alpha=0.3, which="both")
    ax[0].legend()
    ax[1].legend()
    fig.savefig(path, dpi=130)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    ap.add_argument("--png", type=Path, help="picture of the curves, also for guide/tune.py analysis")
    ap.add_argument("--compare", type=Path, help=".loop.json of an earlier measurement")
    o = ap.parse_args(argv)
    try:
        try:
            params = json.loads(o.file.with_suffix(".params.json").read_text(encoding="utf-8"))["drives"]
        except (OSError, ValueError, KeyError):
            params = {}
        r = evaluate(o.file, params)
        old = json.loads(o.compare.read_text(encoding="utf-8")) if o.compare else None
    except (OSError, ValueError, Unusable) as e:
        print(f"{o.file}: {e}", file=sys.stderr)
        return 1
    if old and (old.get("method"), old.get("axis")) != (METHOD, r["axis"]):
        print("--compare: another axis or another method, not compared", file=sys.stderr)
        old = None
    show(r, old)
    out = o.file.with_suffix(".loop.json")
    out.write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
    print(f"Kept in {out}")
    if o.png:
        plot(o.png, r)
        print(f"Picture: {o.png}")
    x, p = r["drives"].get("x"), params.get("x", {})
    if x and x["gm"] is not None and x["pm"] is not None and all(k in p for k in ("P2.004", "P2.006", "P1.037")):
        print(f"\nFor the tuning session, instead of a System Analysis:\n  guide/tune.py analysis x --image {o.png or 'PICTURE (run again with --png)'} --gm {x['gm']:g} --pm {x['pm']:g} --fc {x['fc']:g} --fp {x['fp']:.0f} "
              f"--shown P2.004={p['P2.004']:g} P2.006={p['P2.006']:g} P1.037={p['P1.037']:g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
