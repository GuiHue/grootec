#!/usr/bin/env python3
"""Which tones does an axis make, at which feed and in which direction? Evaluates a recording with sound.

Once a microphone is set up (sound/sound.sh mic), record.sh records the sound beside every sound_* and guided program. It calls this for sound_*,
guide/tune.py add for the guided ones:

    sound/analyze_sound.py rec-sound_z-run-....csv [--png z.png] [--compare earlier.sound.json] [--no-send]

Next to rec-....csv it needs rec-....wav and rec-....mic.json. It writes rec-....sound.json and sends it with the WAV to toolcrib.

How it works: the positions say when an axis drives alone at a constant feed. The sound of all these moments gives one spectrum per axis,
feed and direction, bands of 1/24 octave. A tone is a band that stands at least 7 dB out of its surroundings and 6 dB above the standstill.
What a tone does with the feed says where it comes from:

 fixed      the same frequency at several feeds, both directions. A resonance or a control loop that oscillates. The only kind the servo values
            can cause, but not every one of them is
 one-way    the same, but only in one direction: friction (nut, bearing, seal, lubrication). Servo values don't cure that
 turns      the frequency grows with the feed: something that turns (ball, screw, belt, motor poles). Mechanics
 single     only seen at one feed, can't be told yet
 still      also there at standstill: drives, fan, compressor. If a servo whistles at standstill, it is among these

--compare (without it: the latest recording of the same program with the same microphone settings) lists what is new, louder or gone.
Only that decides about a change of servo values. Levels are dB below the full scale of the microphone, no sound pressure.

Only reads the recording. Needs python3-numpy, the picture python3-matplotlib. About 5 seconds for 3 minutes.
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
import wave
from pathlib import Path

for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(k, "1")           # one core at most on the computer that runs the machine
import numpy as np  # noqa: E402

METHOD = 1                  # raise when a definition below changes
N, HOP = 8192, 4096         # samples per spectrum and step, at 48 kHz 171 and 85 ms
LOW, HIGH = 60.0, 20000.0   # Hz
PER_OCTAVE = 24
FROM = 100.0                # Hz, tones below are not looked for: rumble
OUT_DB, STILL_DB = 7.0, 6.0
SHARE = 0.3                 # of the moments in which the tone must be there: some come and go
LOUDER_DB = 6.0
MOVING = 0.5                # mm/s or deg/s: below it an axis stands
FEWEST = 3                  # spectra per feed and direction
MARGIN = 1.0                # s kept before and after the program. The rest is deleted, it may hold speech
AXES = {"x": "x", "y1": "y", "z": "z", "a": "a"}
CONFIG = Path.home() / ".config" / "groot" / "toolcrib.json"
KIND = {"fixed": "fixed frequency", "one-way": "fixed frequency, one direction", "turns": "grows with the feed",
        "single": "only at one feed", "still": "also at standstill"}
MEANS = {"fixed": "resonance or control loop. Servo values can cause such a tone, but don't have to", "one-way": "friction, mechanics: servo values don't cure it",
         "turns": "something that turns, mechanics", "single": "can't be told yet", "still": "drives or surroundings"}


class Unusable(Exception):
    pass


# ------------------------------------------------------------------ reading

def motion(path):
    """(seconds since the sampler started, {axis: speed in mm/s}, program number, version)"""
    with open(path, encoding="utf-8", errors="replace") as f:
        names = f.readline().split()
        if names[:4] != ["sample", "prog", "ver", "seg"]:
            raise Unusable(f"{path} is no recording of record.sh")
        use = [i for i, n in enumerate(names) if n in ("sample", "prog", "ver") or n[:-8] in AXES and n.endswith("_pos_cmd")]
        try:
            a = np.loadtxt(f, usecols=use, ndmin=2)
        except ValueError as e:
            raise Unusable(f"not readable, or samples were lost: {e}") from None
    if len(a) < 1000:
        raise Unusable("the recording is empty")
    d = dict(zip([names[i] for i in use], a.T))
    speed = {}
    for k, ax in AXES.items():
        if f"{k}_pos_cmd" in d:
            v = np.gradient(d[f"{k}_pos_cmd"]) * 1000
            speed[ax] = np.convolve(v, np.ones(20) / 20, "same")
    return d["sample"] / 1000, speed, int(np.max(d["prog"])), int(np.max(d["ver"]))


def sound(path):
    """(samples per second, 16 bit samples x channels)"""
    try:
        with wave.open(str(path)) as w:
            if w.getsampwidth() != 2 or w.getframerate() < 40000:
                raise Unusable(f"{path}: needs 16 bit and at least 44.1 kHz")
            return w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())
    except (wave.Error, EOFError, ValueError) as e:
        raise Unusable(f"{path}: no readable WAV file ({e})") from None


def trim(csv):
    """Cuts the WAV to the program, one channel. Keeps in .mic.json where the first sample lies on the time axis of the recording."""
    wav, side = csv.with_suffix(".wav"), csv.with_suffix(".mic.json")
    mic = json.loads(side.read_text(encoding="utf-8"))
    if "offset" in mic:
        return mic
    t = motion(csv)[0]
    rate, x = sound(wav)
    first = mic["mic_started"] - mic["sampler_started"]         # of the WAV on the sampler's clock
    a = max(0, int((t[0] - MARGIN - first) * rate))
    b = int((t[-1] + MARGIN - first) * rate)
    x = x[a:b]
    if len(x) < (t[-1] - t[0]) * rate * 0.98:
        raise Unusable(f"the sound is shorter than the program ({len(x) / rate:.0f} of {t[-1] - t[0]:.0f} s): was the microphone unplugged?")
    x = x[:, int(np.argmax([np.square(c[::7].astype(np.float32)).mean() for c in x.T]))]
    tmp = wav.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(x.tobytes())
    os.replace(tmp, wav)
    mic["offset"] = first + a / rate
    side.write_text(json.dumps(mic, indent=1) + "\n", encoding="utf-8")
    return mic


# ------------------------------------------------------------------ spectra

def bands(rate):
    """(middle frequencies, first and last FFT line of each band)"""
    c = LOW * 2 ** (np.arange(int(np.log2(HIGH / LOW) * PER_OCTAVE) + 1) / PER_OCTAVE)
    half = 2 ** (0.5 / PER_OCTAVE)
    lo = np.maximum(1, np.rint(c / half * N / rate).astype(int))
    hi = np.maximum(lo + 1, np.rint(c * half * N / rate).astype(int))
    return c, lo, hi


def spectra(x, rate):
    """Power per band and time, and the times of the middles. A full-scale sine is 1 (0 dB)."""
    c, lo, hi = bands(rate)
    n = (len(x) - N) // HOP + 1
    win = np.hanning(N).astype(np.float32)
    scale = 2 / (np.square(win).sum() * N * 32768.0 ** 2) * 2
    fine, out = np.empty((n, N // 2 + 1), np.float32), np.empty((n, len(c)), np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, N)[::HOP]
    for a in range(0, n, 256):
        p = np.square(np.abs(np.fft.rfft(frames[a:a + 256] * win, axis=1))).astype(np.float32) * scale
        fine[a:a + 256] = p
        s = np.cumsum(p, axis=1, dtype=np.float64)
        out[a:a + 256] = s[:, hi - 1] - s[:, lo - 1]
    return c, fine, np.maximum(out, 1e-15), (np.arange(n) * HOP + N / 2) / rate


def align(t_audio, power, freq, t_move, speed):
    """Seconds the sound is later than the clocks say. Driving is louder than standing, so both must fit. 0 if they show nothing."""
    m = (freq > 300) & (freq < 8000)
    loud = np.log(power[:, m].sum(1))
    total = np.sum([np.abs(v) for v in speed.values()], axis=0)
    lags = np.arange(-1, 1.01, 0.02)
    fit = []
    for lag in lags:
        v = np.sqrt(np.interp(t_audio - lag, t_move, total, 0, 0))
        fit.append(0 if v.std() == 0 or loud.std() == 0 else np.corrcoef(loud, v)[0, 1])
    k = int(np.argmax(fit))
    zero = fit[len(lags) // 2]
    return (float(lags[k]), float(fit[k])) if fit[k] > 0.4 and fit[k] > zero + 0.01 else (0.0, float(zero))


def moments(t_audio, t_move, speed, rate):
    """{(axis, feed per minute, direction) or "still": indices of the spectra}. Only one axis moving, constant for the whole spectrum."""
    half, out = N / rate / 2, {}
    a, b = np.searchsorted(t_move, t_audio - half), np.searchsorted(t_move, t_audio + half)
    for i, (p, q) in enumerate(zip(a, b)):
        if t_audio[i] - half < t_move[0] or t_audio[i] + half > t_move[-1]:
            continue
        v = {k: s[p:q] for k, s in speed.items()}
        moving = [k for k, s in v.items() if np.abs(s).max() > MOVING]
        if not moving:
            out.setdefault("still", []).append(i)
        elif len(moving) == 1:
            s = v[moving[0]]
            mean = s.mean()
            if np.abs(s - mean).max() < 0.03 * abs(mean) + 0.05:
                feed = abs(mean) * 60
                out.setdefault((moving[0], int(round(feed / 10) * 10) if feed >= 100 else round(feed), "+" if mean > 0 else "-"), []).append(i)
    return {k: v for k, v in out.items() if len(v) >= FEWEST}


# ------------------------------------------------------------------ tones

def around(db):
    """Median level of the half octave on both sides of each band, without the band and its neighbours"""
    r = PER_OCTAVE // 2
    out = np.empty_like(db)
    for i in range(db.shape[-1]):
        near = [k for k in range(max(0, i - r), min(db.shape[-1], i + r + 1)) if abs(k - i) > 2]
        out[..., i] = np.median(db[..., near], axis=-1)
    return out


def peaks(freq, frames_db, mean_db, still_db):
    """Bands that stand out: [(band, how far, share of the moments)]"""
    base, each = around(mean_db), frames_db - around(frames_db)
    found = []
    for i in np.flatnonzero((freq >= FROM) & (mean_db - base >= OUT_DB)):
        near = slice(max(0, i - 2), i + 3)
        share = float((each[:, near].max(1) >= OUT_DB - 2).mean())
        if mean_db[i] == mean_db[near].max() and share >= SHARE:
            found.append((int(i), float(mean_db[i] - base[i]), share, still_db is None or mean_db[i] - still_db[near].max() >= STILL_DB))
    return found


def exact(fine, rate, f):
    """Frequency of the tone in the band around f, from the full spectrum"""
    k = np.arange(max(1, int(f / 1.04 * N / rate)), int(f * 1.04 * N / rate) + 2)
    p = fine[k]
    top = np.abs(k - k[int(np.argmax(p))]) <= 2
    return float((k[top] * p[top]).sum() / p[top].sum() * rate / N)


def group(seen, feeds):
    """Puts the tones of one axis at all feeds together. seen = [{hz, feed, dir, db, out, share, above}]"""
    tones, left = [], []
    todo = sorted((s for s in seen if s["above"]), key=lambda s: -s["out"])
    # with the feed: same frequency per speed at three feeds or more, and not simply the same frequency
    while todo:
        first = todo[0]
        same = [s for s in todo if abs(s["hz"] / first["hz"] - 1) < 0.04]
        turns = [s for s in todo if abs(s["hz"] / s["feed"] / (first["hz"] / first["feed"]) - 1) < 0.025]
        n_same, n_turns = len({s["feed"] for s in same}), len({s["feed"] for s in turns})
        if n_turns >= 3 and n_turns > n_same:
            members, kind = turns, "turns"
        elif n_same >= 2:
            members, kind = same, "fixed"
        else:
            members, kind = same, "single"
        todo = [s for s in todo if not any(s is m for m in members)]
        tones.append((kind, members))
    for s in seen:
        if not s["above"]:
            left.append(s)
    while left:
        same = [s for s in left if abs(s["hz"] / left[0]["hz"] - 1) < 0.04]
        left = [s for s in left if not any(s is m for m in same)]
        if not any(k != "turns" and abs(m[0]["hz"] / same[0]["hz"] - 1) < 0.04 for k, m in tones):
            tones.append(("still", same))
    return tones


def analyze(csv, mic):
    t_move, speed, prog, ver = motion(csv)
    rate, x = sound(csv.with_suffix(".wav"))
    x = x[:, 0]
    top = int(np.abs(x.astype(np.int32)).max())
    if top < 30:
        raise Unusable("the microphone heard nothing. Check it with sound/sound.sh test")
    notes = []
    clipped = float((np.abs(x.astype(np.int32)) > 32600).mean())
    if clipped > 1e-5:
        notes.append("The microphone was overdriven: false tones are possible. Set it lower with sound/sound.sh mic --volume")
    freq, fine, power, t = spectra(x, rate)
    t = t + mic["offset"]
    lag, fit = align(t, power, freq, t_move, speed)
    t = t - lag
    if fit < 0.4:
        notes.append("Sound and movement hardly fit together: is the microphone near the axis?")
    where = moments(t, t_move, speed, rate)
    if not [k for k in where if k != "still"]:
        raise Unusable("no part of the recording where one axis drives alone at a constant feed")
    db = 10 * np.log10(power)
    still = 10 * np.log10(power[where["still"]].mean(0)) if "still" in where else None
    if still is None:
        notes.append("There is no standstill in the recording, so tones of the surroundings can't be told apart")
    groups, seen = [], {}
    for k in sorted((k for k in where if k != "still"), key=lambda k: (k[0], k[1], k[2] == "-")):
        ax, feed, way = k
        i = where[k]
        mean = 10 * np.log10(power[i].mean(0))
        groups.append({"axis": ax, "feed": feed, "dir": way, "spectra": len(i), "level": round(float(10 * np.log10(power[i][:, freq >= FROM].sum(1).mean())), 1),
                       "db": [round(float(v), 1) for v in mean]})
        average = fine[i].mean(0)
        for b, out, share, above in peaks(freq, db[i], mean, still):
            seen.setdefault(ax, []).append({"hz": exact(average, rate, freq[b]), "feed": feed, "dir": way, "db": round(float(mean[b]), 1), "out": round(out, 1),
                                            "share": round(share, 2), "above": above})
    tones = []
    for ax, s in seen.items():
        mine = [g for g in groups if g["axis"] == ax]
        for kind, members in group(s, {g["feed"] for g in mine}):
            best = max(members, key=lambda m: m["db"])
            ways = {m["dir"] for m in members}
            if kind in ("fixed", "single") and len(ways) == 1 and one_way(mine, members, freq):
                kind = "one-way" if kind == "fixed" or len(mine) > 2 else kind
            hz = [m["hz"] for m in members]
            tone = {"axis": ax, "kind": kind, "hz": round(best["hz"]), "hz_from": round(min(hz)), "hz_to": round(max(hz)), "db": best["db"], "out": max(m["out"] for m in members),
                    "dirs": "".join(sorted(ways)), "feeds": sorted({m["feed"] for m in members}), "at": [{**{k: m[k] for k in ("feed", "dir", "db", "out", "share")}, "hz": round(m["hz"])} for m in
                                                                                                         sorted(members, key=lambda m: (m["feed"], m["dir"]))]}
            if kind == "turns":
                tone["per_unit"] = round(best["hz"] / (best["feed"] / 60), 3)       # per mm or degree
            tones.append(tone)
    order = list(KIND)
    tones.sort(key=lambda q: (order.index(q["kind"]) == 4, -q["out"]))
    m = re.match(r"rec-(.+?)-(.+)-(\d{8}-\d{6})$", csv.stem)
    name, label, stamp = m.groups() if m else (csv.stem, "", None)
    at = dt.datetime.fromtimestamp(mic["sampler_started"] + float(t_move[0])).astimezone()
    return {"method": METHOD, "program": name, "number": prog, "version": ver, "label": label, "at": at.isoformat(timespec="seconds"), "file": csv.name,
            "mic": {k: mic.get(k) for k in ("name", "gain", "place")}, "rate": rate, "seconds": round(len(x) / rate, 1), "shift_s": round(lag, 2),
            "peak_db": round(20 * np.log10(top / 32768), 1), "clipped": clipped > 1e-5, "notes": notes, "freq": [round(float(f), 1) for f in freq],
            "still": None if still is None else [round(float(v), 1) for v in still], "groups": groups, "tones": tones, "picture": picture(t, db, freq, t_move, speed, mic["offset"] - lag)}


def one_way(groups, members, freq):
    """True if the other direction at the same feeds is clearly quieter at this frequency"""
    diff = []
    for m in members:
        i = int(np.argmin(np.abs(freq - m["hz"])))
        other = next((g for g in groups if g["feed"] == m["feed"] and g["dir"] != m["dir"]), None)
        if other:
            diff.append(m["db"] - max(other["db"][max(0, i - 2):i + 3]))
    return bool(diff) and float(np.median(diff)) >= STILL_DB


def picture(t, db, freq, t_move, speed, start):
    """The spectrogram for toolcrib: 1/12 octave, half a dB per step, one byte each. t0 = place of the first sample of the WAV"""
    wide = np.maximum(db[:, 0:-1:2], db[:, 1::2]) if db.shape[1] % 2 == 0 else np.maximum(db[:, :-1:2], db[:, 1::2])
    step = max(1, int(np.ceil(len(t) / 1500)))
    n = len(t) // step
    wide = wide[:n * step].reshape(n, step, -1).max(1)
    at = t[:n * step].reshape(n, step).mean(1)
    return {"t0": round(float(at[0] - start), 3), "dt": round(float(at[1] - at[0]), 5), "columns": n, "freq": [round(float(f), 1) for f in freq[:2 * wide.shape[1]:2]],
            "db0": -120, "db_step": 0.5, "data": base64.b64encode(np.clip(np.rint((wide + 120) * 2), 0, 255).astype(np.uint8).tobytes()).decode(),
            "speed": {k: [round(float(q) * 60) for q in np.interp(at, t_move, v, 0, 0)] for k, v in speed.items() if np.abs(v).max() > MOVING}}


# ------------------------------------------------------------------ comparing

def comparable(new, old):
    return all(new[k] == old.get(k) for k in ("method", "program", "version", "mic", "rate"))


def compare(new, old):
    """Tones that are new, louder or gone. Same feed and direction, at least LOUDER_DB, and present most of the time."""
    def hear(a, b, word):
        out = []
        freq = np.array(a["freq"])
        for t in a["tones"]:
            hits = []
            for m in t["at"]:
                g = next((g for g in b["groups"] if (g["axis"], g["feed"], g["dir"]) == (t["axis"], m["feed"], m["dir"])), None)
                if g and m["share"] >= 0.5:
                    i = int(np.argmin(np.abs(freq - m["hz"])))
                    diff = m["db"] - max(g["db"][max(0, i - 1):i + 2])
                    if diff >= LOUDER_DB:
                        hits.append((diff, m))
            if hits:
                diff, m = max(hits, key=lambda h: h[0])
                was = any(q["axis"] == t["axis"] and any(abs(n["hz"] / m["hz"] - 1) < 0.04 and (n["feed"], n["dir"]) == (m["feed"], m["dir"]) for n in q["at"]) for q in b["tones"])
                out.append({"axis": t["axis"], "kind": t["kind"], "hz": m["hz"], "change": word[was], "by_db": round(diff, 1), "feed": m["feed"], "dir": m["dir"], "feeds": sorted({h[1]["feed"] for h in hits})})
        return out
    freq_ok = new["freq"] == old["freq"]
    if not freq_ok:
        return None
    return {"file": old["file"], "at": old["at"], "changes": hear(new, old, ("new", "louder")) + hear(old, new, ("gone", "quieter"))}


def earlier(csv, new):
    """The latest comparable result before this one, in the same folder"""
    best = None
    for f in csv.parent.glob(f"rec-{new['program']}-*.sound.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("at", "") < new["at"] and "groups" in d and comparable(new, d) and (best is None or d["at"] > best["at"]):
            best = d
    return best


def alarms(c):
    """What may come from changed servo values: a new or louder tone that doesn't follow the feed"""
    return [q for q in (c or {}).get("changes", []) if q["change"] in ("new", "louder") and q["kind"] != "turns"]


# ------------------------------------------------------------------ output

def hz(v):
    return f"{v} Hz" if v < 1000 else f"{v / 1000:.2f} kHz"


def show(r):
    unit = lambda a: "deg/min" if a == "a" else "mm/min"  # noqa: E731
    print(f"\nSound of {r['program']} {r['label']}, {r['at'][:16].replace('T', ' ')}, loudest {r['peak_db']:g} dB")
    top = [t for t in r["tones"] if t["kind"] != "still"]
    for t in top[:8]:
        where = f"at {', '.join(map(str, t['feeds']))} {unit(t['axis'])}, " + {"+": "towards +", "-": "towards -"}.get(t["dirs"], "both directions")
        span = f" ({hz(t['hz_from'])} to {hz(t['hz_to'])})" if t["kind"] == "turns" else ""
        print(f"  {t['axis'].upper()} {hz(t['hz']):>9}{span}  +{t['out']:.0f} dB  {KIND[t['kind']]}, {where}")
    if len(top) > 8:
        print(f"  and {len(top) - 8} weaker ones, see toolcrib")
    for k in dict.fromkeys(t["kind"] for t in top[:8]):
        print(f"  {KIND[k]} = {MEANS[k]}")
    rest = [hz(t["hz"]) for t in r["tones"] if t["kind"] == "still"]
    if not len(r["tones"]) - len(rest):
        print("  no tone stands out while driving")
    if rest:
        print("  also at standstill: " + ", ".join(dict.fromkeys(rest)))
    for n in r["notes"]:
        print("  Note:", n)
    c = r.get("compared")
    if c is None:
        print("  Nothing to compare with yet: this is the first recording of this program with this microphone.")
        return
    print(f"  Compared with {c['at'][:16].replace('T', ' ')} ({c['file']}):" + ("" if c["changes"] else " no tone is new, louder or gone"))
    for q in c["changes"]:
        print(f"    {q['change']:8} {q['axis'].upper()} {hz(q['hz'])}, by {q['by_db']:.0f} dB at {q['feed']} {unit(q['axis'])} towards {q['dir']} ({KIND[q['kind']]})")
    a = alarms(c)
    if a and not r["program"].startswith("sound_"):
        text = ", ".join(f"{q['axis'].upper()} {q['change']} {hz(q['hz'])} +{q['by_db']:.0f} dB at {q['feed']}" for q in a[:4])
        print("  !! If servo values were changed since then and nothing else explains it (compressor, voices, tool in the spindle), enter it:")
        print(f"     guide/tune.py observe --noise yes --note \"Microphone: {text}\"")


def plot(path, r):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    p = r["picture"]
    img = np.frombuffer(base64.b64decode(p["data"]), np.uint8).reshape(p["columns"], -1).T * p["db_step"] + p["db0"]
    t = np.arange(p["columns"]) * p["dt"] + p["t0"]
    fig, ax = plt.subplots(2, 1, figsize=(13, 8), sharex=True, layout="constrained", height_ratios=(1, 4))
    for k, v in p["speed"].items():
        ax[0].plot(t, np.array(v) / 1000, label=k.upper())
    ax[0].set(ylabel="Feed (1000/min)", title=f"Sound of {r['program']} {r['label']}, {r['at'][:16].replace('T', ' ')}")
    ax[0].legend(loc="upper right")
    m = ax[1].pcolormesh(t, p["freq"], img, shading="nearest", vmin=np.percentile(img, 5), vmax=img.max(), cmap="magma", rasterized=True)
    ax[1].set(yscale="log", ylabel="Frequency (Hz)", xlabel="Time (s)")
    fig.colorbar(m, ax=ax[1], label="dB")
    fig.savefig(path, dpi=120)


# ------------------------------------------------------------------ toolcrib

def document(csv, r):
    """The run as toolcrib stores it. The curves stay in the file sound.json."""
    try:
        params = json.loads(csv.with_suffix(".params.json").read_text(encoding="utf-8"))["drives"]
    except (OSError, ValueError, KeyError):
        params = {}
    return {"schema": 1, "id": f"sound-{r['program']}-{r['label']}-{r['at'][:19].replace(':', '')}"[:100].rstrip(".-"), "machine": "groot", "kind": "sound", "at": r["at"],
            "program": {"name": r["program"][:40], "version": r["version"]}, "params": params, "note": r.get("note", ""),
            "metrics": {"method": METHOD, "axes": {}, "sound": {"label": r["label"], "seconds": r["seconds"], "mic": r["mic"], "clipped": r["clipped"],
                                                                "tones": [{k: t[k] for k in ("axis", "kind", "hz", "out", "dirs", "feeds")} for t in r["tones"][:40]]}}}


def send(csv):
    """Sends result and WAV. Returns a text for the user."""
    conf = Path(os.environ.get("TOOLCRIB_CONFIG") or CONFIG)
    try:
        c = json.loads(conf.read_text(encoding="utf-8"))
        url, token = c["url"].rstrip("/"), c["token"]
    except (OSError, ValueError, KeyError):
        return "toolcrib is not set up (~/.config/groot/toolcrib.json), nothing sent."
    side = csv.with_suffix(".sound.json")
    doc = document(csv, json.loads(side.read_text(encoding="utf-8")))

    def call(method, path, data, kind, length=None):
        q = urllib.request.Request(url + path, data=data, method=method, headers={"Authorization": f"Bearer {token}", "Content-Type": kind})
        if length is not None:
            q.add_header("Content-Length", str(length))
        with urllib.request.urlopen(q, timeout=30) as a:
            a.read()
    try:
        call("POST", "/api/axis/runs", json.dumps(doc).encode(), "application/json")
        call("PUT", f"/api/axis/runs/{doc['id']}/files/sound.json", side.read_bytes(), "application/json")
        wav = csv.with_suffix(".wav")
        with open(wav, "rb") as f:
            call("PUT", f"/api/axis/runs/{doc['id']}/files/sound.wav", f, "audio/wav", wav.stat().st_size)
    except urllib.error.HTTPError as e:
        return f"NOT SENT, toolcrib answered {e.code}: {e.read()[:200].decode(errors='replace')}" + (" (does toolcrib already know sound recordings?)" if e.code == 422 else "")
    except (OSError, urllib.error.URLError) as e:
        return f"NOT SENT: {e}. Later: sound/sound.sh send"
    csv.with_suffix(".sound.sent").touch()
    return f"In toolcrib: {url}/axes/{doc['machine']}/sound?run={doc['id']}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path, help="rec-....csv")
    ap.add_argument("--compare", type=Path, help=".sound.json of an earlier recording")
    ap.add_argument("--png", type=Path)
    ap.add_argument("--note", default="", help="e.g. what was changed since the last recording")
    ap.add_argument("--no-send", action="store_true")
    ap.add_argument("--only-trim", action="store_true", help="for record.sh: keep only the program, one channel")
    ap.add_argument("--only-send", action="store_true", help="for sound/sound.sh send")
    o = ap.parse_args(argv)
    try:
        if o.only_send:
            print(send(o.file))
            return 0
        if o.only_trim:
            trim(o.file)
            return 0
        r = analyze(o.file, trim(o.file))
        old = json.loads(o.compare.read_text(encoding="utf-8")) if o.compare else earlier(o.file, r)
        if old and not comparable(r, old):
            print("--compare: another program, version or microphone setting. Levels can't be compared.", file=sys.stderr)
            old = None
    except (OSError, ValueError, KeyError, Unusable) as e:
        print(f"Sound not evaluated: {e}", file=sys.stderr)
        return 1
    r["note"] = o.note
    r["compared"] = compare(r, old) if old else None
    o.file.with_suffix(".sound.json").write_text(json.dumps(r) + "\n", encoding="utf-8")
    show(r)
    if o.png:
        plot(o.png, r)
        print(f"Picture: {o.png}")
    if not o.no_send:
        print(send(o.file))
    return 0


if __name__ == "__main__":
    sys.exit(main())
