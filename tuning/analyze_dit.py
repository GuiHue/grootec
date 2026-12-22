#!/usr/bin/env python3
"""Open loop of the speed controller from a System Analysis file of ASDA-Soft (.dit): curve, margins, resonances.

    ./analyze_dit.py analysis/x-baseline.dit [--png curve.png]

Reads only. Needs analysis type [1]: Speed Open-loop. The .txt export of ASDA-Soft V7.2.16.0 is not enough: it holds
410 of the 32768 points of the low frequency sweep and lacks the first 205 points of the high one.

File (little endian, found by comparing a file with its screenshot): chunk table at 0x90, 16 bytes each: uint16 number, uint32 offset.
Chunk 1 input, 3 parameters (uint16 group, uint16 number, int32 value), 4 four blocks of 2^n int32 plus 4 zeros:
output and input of the high sweep, output and input of the low sweep. Open loop = FFT(output) / FFT(input).
"""
import argparse
import struct
import sys
from pathlib import Path

import numpy as np

RATE = 16000                    # samples/s of the high sweep, stored in the file; the low sweep has half of it
SPLIT = 100.0                   # Hz: ASDA-Soft draws the low sweep below and the high sweep above
LOW, HIGH = 1.0, 4000.0         # Hz, range of the sweeps
TENTHS = ("P1.037", "P2.025", "P2.049")


class BadFile(Exception):
    pass


def read(data):
    """{"params", "rate", "loop": (frequency, complex open loop)}"""
    if data.startswith(b"[Header]"):
        raise BadFile("das ist der .txt-Export, darin fehlt fast der ganze langsame Durchlauf. Bitte die .dit nehmen")
    try:
        if data[0x10:0x12] != b"V7" or b"ASDA_Soft" not in data[0x10:0x40]:
            raise BadFile("keine .dit-Datei aus ASDA-Soft V7")
        chunk = {}
        for k in range(1, 6):
            number, offset = struct.unpack_from("<HI", data, 0x90 + 16 * k)
            chunk[number] = offset
        kind, _, _, _, power = struct.unpack_from("<5i", data, chunk[1] + 0x10)
        if kind != 1:
            raise BadFile("Analysis Type ist nicht [1]: Speed Open-loop")
        rate, *_ = struct.unpack_from("<i", data, chunk[2] + 0x30)
        params = {}
        for at in range(chunk[3] + 0x20, chunk[4], 8):
            group, number, value = struct.unpack_from("<HHi", data, at)
            if group in (1, 2) and number:
                name = f"P{group}.{number:03d}"
                params[name] = value / 10 if name in TENTHS else value
            elif (group, number) == (2, 0):
                params["P2.000"] = value
        n = 2 ** power
        raw = np.frombuffer(data, "<i4", 4 * (n + 4), chunk[4] + 0x10).astype(float).reshape(4, n + 4)[:, :n]
    except (struct.error, KeyError, ValueError) as e:
        raise BadFile(f"unerwarteter Aufbau: {e}") from None
    if rate != RATE:
        raise BadFile(f"Abtastrate {rate} statt {RATE}, dafür ist das Skript nicht geprüft")
    if not raw[2].any() or not raw[3].any():
        raise BadFile("ohne niedrige Frequenzen aufgenommen, Haken bei 'Enable Low Frequency Analysis' setzen")
    spec = np.fft.rfft(raw)
    bins = np.arange(spec.shape[1]) * rate / n
    high, low = spec[0] / np.where(spec[1] == 0, np.nan, spec[1]), spec[2] / np.where(spec[3] == 0, np.nan, spec[3])
    a, b = (bins / 2 >= LOW) & (bins / 2 < SPLIT), (bins >= SPLIT) & (bins <= HIGH)
    return {"params": params, "rate": rate, "loop": (np.r_[bins[a] / 2, bins[b]], np.r_[low[a], high[b]])}


def db(x):
    return 20 * np.log10(np.abs(x))


def margins(f, loop):
    """Gain crossover and phase margin; every crossing of -180 deg. The curve is ragged there, so the smallest reserve counts."""
    mag, phase = db(loop), np.degrees(np.angle(loop))
    k = int(np.flatnonzero((mag[:-1] >= 0) & (mag[1:] < 0))[-1])
    fc = f[k] + (f[k + 1] - f[k]) * mag[k] / (mag[k] - mag[k + 1])
    pm = 180 + np.degrees(np.angle(loop[k] + loop[k + 1]))
    wrap = np.flatnonzero((np.abs(np.diff(phase)) > 180) & (f[:-1] > fc))
    crossings = [(float(f[i]), float(-max(mag[i], mag[i + 1]))) for i in wrap]
    fp, gm = min(crossings, key=lambda c: c[1]) if crossings else (None, None)
    return {"fc": float(fc), "pm": float(pm), "fp": fp, "gm": gm}


def peak(f, loop, start=1000.0):
    """The highest resonance above `start` Hz."""
    m = f >= start
    k = int(np.argmax(db(loop[m])))
    return float(f[m][k]), float(db(loop[m][k]))


def plot(path, f, loop, m, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 1, figsize=(11, 7), sharex=True, layout="constrained")
    ax[0].semilogx(f, db(loop), lw=0.8)
    ax[1].semilogx(f, np.degrees(np.angle(loop)), lw=0.8)
    ax[0].axhline(0, color="0.4", lw=0.8)
    ax[0].set(ylabel="Verstärkung (dB)", title=title)
    ax[1].set(ylabel="Phase (Grad)", xlabel="Frequenz (Hz)", ylim=(-180, 180), yticks=range(-180, 181, 60))
    for a in ax:
        a.grid(alpha=0.3)
        for x in (m["fc"], m["fp"]):
            if x:
                a.axvline(x, color="0.4", lw=0.8, ls=":")
    fig.savefig(path, dpi=130)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    ap.add_argument("--png", type=Path)
    o = ap.parse_args()
    try:
        d = read(o.file.read_bytes())
    except (OSError, BadFile) as e:
        sys.exit(f"{o.file}: {e}")
    f, loop = d["loop"]
    m, p, (fr, top) = margins(f, loop), d["params"], peak(f, loop)
    print("Werte bei der Messung: " + ", ".join(f"{k} = {p[k]:g}" for k in ("P1.037", "P2.000", "P2.004", "P2.006", "P2.025", "P2.049", "P2.089")))
    print(f"Phase Margin {m['pm']:.1f} Grad bei {m['fc']:.1f} Hz (Gain Crossover)")
    if m["gm"] is None:
        print("Keine -180 Grad im gemessenen Bereich, kein Gain Margin.")
    else:
        print(f"Gain Margin {m['gm']:.1f} dB bei {m['fp']:.0f} Hz (kleinste Reserve an einem -180-Grad-Durchgang, vorsichtig)")
        print("\nguide/tune.py analysis x --image BILD "
              f"--gm {m['gm']:.1f} --pm {m['pm']:.1f} --fc {m['fc']:.1f} --fp {m['fp']:.0f} --shown P2.004={p['P2.004']} P2.006={p['P2.006']} P1.037={p['P1.037']:g} --peak {fr:.0f}:{top:.1f}")
    print(f"Höchste Spitze ab 1 kHz: {top:.1f} dB bei {fr:.0f} Hz")
    if o.png:
        plot(o.png, f, loop, m, f"{o.file.name}: Gain Margin {m['gm']:.1f} dB, Phase Margin {m['pm']:.1f} Grad" if m["gm"] is not None else o.file.name)
        print(f"Bild: {o.png}")


if __name__ == "__main__":
    main()
