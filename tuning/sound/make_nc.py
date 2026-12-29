#!/usr/bin/env python3
"""Writes the NC programs for the sound recordings, nc/sound_*.ngc.

    sound/make_nc.py standard                       the four fixed programs sound_x, sound_y, sound_z, sound_a
    sound/make_nc.py z --name fast --from -20 --to -150 --feeds 4500,5000,5500,6000 [--strokes 3] [--pause 0.7]
                                                    a program of its own: nc/sound_z_fast.ngc
    sound/make_nc.py check nc/sound_z_fast.ngc      is the file exactly what this script writes? (sound.sh asks that before every recording)

One axis moves back and forth between two positions, a few strokes at every feed, with a pause at each end. Before and after that the axis
stands still for a few seconds with the motors on: that is the background, which toolcrib compares every tone with.
Two recordings only compare if the program is the same, so don't edit the files: make one with a new name.

Refused: positions outside the travel of tune-*.ini minus a margin, feeds above those of the guided tuning, strokes too short to hear
anything at constant speed, and programs longer than 10 minutes.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TUNING = HERE.parent
VERSION = 1             # goes into the recording. Raise it when the text below changes what the axis does
NUMBER = {"x": 31, "y": 32, "z": 33, "a": 34}           # as in record.sh
CONFIG = {"x": "xy", "y": "xy", "z": "z", "a": "a"}
MARGIN = {"x": 40, "y": 40, "z": 10, "a": 5}            # as MARGIN and MARGINS in guide/runner.py
TOP = {"x": 9000, "y": 9000, "z": 6000, "a": 12000}     # highest feed of the guided tuning, REACH in guide/runner.py
UNIT = {"x": "mm", "y": "mm", "z": "mm", "a": "deg"}
STILL = 4               # s standing still, before and after
STEADY = 0.35           # s at constant speed that every stroke needs, for the spectrum
LONGEST = 600           # s
MIN_FEED, MAX_FEEDS, MAX_STROKES = 200, 12, 10
STANDARD = {
    "x": dict(lo=236, hi=436, feeds=(1500, 3000, 4500, 6000, 7500, 9000), strokes=3, pause=0.7),
    "y": dict(lo=527, hi=727, feeds=(1500, 3000, 4500, 6000, 7500, 9000), strokes=3, pause=0.7),
    "z": dict(lo=-20, hi=-90, feeds=(1500, 2250, 3000, 3750, 4500, 5250, 6000), strokes=3, pause=0.7),
    "a": dict(lo=0, hi=360, feeds=(1500, 3000, 6000, 9000, 12000), strokes=2, pause=0.7),
}
MOVES = {
    "x": ("first X to 336 and Y to 50, then only X", "start run-xy.sh, Home All - Z goes up first -, check that Z is up. The whole table must be clear."),
    "y": ("first X to 336 and Y to 627, then only the gantry Y", "start run-xy.sh, Home All - Z goes up first -, check that Z is up. The whole table must be clear."),
    "z": ("only Z", "start run-z.sh, Home All - Z goes up. No tool in the spindle, nothing under the spindle nose."),
    "a": ("only A", "start run-a.sh, Home All. Chuck as normally used, no workpiece, jaws closed, nothing that can catch, tool well clear."),
}
START = {"x": "F3000\nG53 G1 X336 Y50\n", "y": "F3000\nG53 G1 X336 Y627\n", "z": "F1000\n", "a": "F1800\n"}
DEF = re.compile(r"^\( DEF axis=(\w) name=([a-z0-9_]*) from=(-?[\d.]+) to=(-?[\d.]+) feeds=([\d,]+) strokes=(\d+) pause=([\d.]+) \)$", re.M)


class Refused(Exception):
    pass


def ini(axis):
    """(lower limit, upper limit, acceleration) of the axis in its tuning configuration"""
    text = (TUNING / f"tune-{CONFIG[axis]}.ini").read_text(encoding="utf-8")
    body = re.search(rf"^\[AXIS_{axis.upper()}\]\n(.*?)(?=^\[|\Z)", text, re.M | re.S)[1]
    return tuple(float(re.search(rf"^\s*{k}\s*=\s*(\S+)", body, re.M)[1]) for k in ("MIN_LIMIT", "MAX_LIMIT", "MAX_ACCELERATION"))


def steady(way, feed, acc):
    """Seconds at constant speed in one stroke"""
    v = feed / 60
    return max(0.0, (way - v * v / acc) / v)


def seconds(d):
    acc, way = ini(d["axis"])[2], abs(d["hi"] - d["lo"])
    return 2 * STILL + 10 + sum(2 * d["strokes"] * (way / (f / 60) + f / 60 / acc + d["pause"]) + 1 for f in d["feeds"])


def checked(axis, lo, hi, feeds, strokes, pause, name=""):
    low, high, acc = ini(axis)
    A, u, m = axis.upper(), UNIT[axis], MARGIN[axis]
    if not re.fullmatch(r"[a-z0-9_]{0,20}", name):
        raise Refused("The name may only have small letters, digits and _, at most 20.")
    if min(lo, hi) < low + m or max(lo, hi) > high - m:
        raise Refused(f"{A} from {lo:g} to {hi:g} is not allowed: at least {low + m:g}, at most {high - m:g} ({m} {u} away from the limits).")
    if not feeds or len(feeds) > MAX_FEEDS or list(feeds) != sorted(set(feeds)):
        raise Refused(f"1 to {MAX_FEEDS} feeds, rising, none twice.")
    if feeds[0] < MIN_FEED or feeds[-1] > TOP[axis]:
        raise Refused(f"Feeds from {MIN_FEED} to {TOP[axis]} {u}/min are allowed for {A}. More was never driven in the guided tuning.")
    if not 1 <= strokes <= MAX_STROKES or not 0.5 <= pause <= 5:
        raise Refused(f"1 to {MAX_STROKES} strokes, pause 0.5 to 5 s.")
    for f in feeds:
        if steady(abs(hi - lo), f, acc) < STEADY:
            raise Refused(f"At {f} {u}/min a stroke of {abs(hi - lo):g} {u} has only {steady(abs(hi - lo), f, acc):.2f} s at constant speed, "
                          f"{STEADY} s are needed. Longer way or lower feed.")
    d = dict(axis=axis, name=name, lo=lo, hi=hi, feeds=tuple(feeds), strokes=strokes, pause=pause)
    if seconds(d) > LONGEST:
        raise Refused(f"That would take {seconds(d) / 60:.0f} minutes, at most {LONGEST // 60} are allowed: fewer feeds or strokes.")
    return d


def program(d):
    return f"sound_{d['axis']}" + (f"_{d['name']}" if d["name"] else "")


def text(d):
    axis, name = d["axis"], program(d)
    A, u = axis.upper(), UNIT[axis]
    moves, before = MOVES[axis]
    lo, hi = f"{d['lo']:g}", f"{d['hi']:g}"
    out = f"""( Sound recording of {A}, program {NUMBER[axis]} "{name}", version {VERSION}. Written by sound/make_nc.py, don't edit it )
( WHAT MOVES: {moves} between {lo} and {hi}, up to {d['feeds'][-1]} {u}/min. Machine coordinates. )
( BEFORE: {before} Hand on the E-stop. Spindle, air and extraction off. )
( FIRST TIME: run it once at 10 to 20 % feed override without recording and watch it to the end. )
( RECORDING: sound/sound.sh run {name[6:]}  in a second terminal, then this program at exactly 100 % feed override. About {seconds(d) / 60:.1f} minutes. )
( DEF axis={axis} name={d['name']} from={lo} to={hi} feeds={','.join(str(f) for f in d['feeds'])} strokes={d['strokes']} pause={d['pause']:g} )

G17 G21 G40 G49 G61 G80 G90 G94
M68 E0 Q0          ( segment 0 = not measured )
M68 E2 Q{VERSION}          ( program version )
M68 E1 Q{NUMBER[axis]}         ( program number )

{START[axis]}G53 G1 {A}{lo}

( --- 1: standing still, motors on: the background --- )
G4 P1
M68 E0 Q1
G4 P{STILL}
M68 E0 Q0
"""
    for k, f in enumerate(d["feeds"], 1):
        out += f"""
( --- {10 + k}: {f} {u}/min, {d['strokes']} times there and back --- )
F{f}
G4 P0.5
M68 E0 Q{10 + k}
#<n> = 0
o{100 + k} while [#<n> LT {d['strokes']}]
  G53 G1 {A}{hi}
  G4 P{d['pause']:g}
  G53 G1 {A}{lo}
  G4 P{d['pause']:g}
  #<n> = [#<n> + 1]
o{100 + k} endwhile
M68 E0 Q0
"""
    return out + f"""
( --- 2: standing still once more --- )
G4 P0.5
M68 E0 Q2
G4 P{STILL}

M68 E0 Q0          ( tells record.sh that the program is finished )
M68 E1 Q0
M2
"""


def definition(path):
    """The definition in the file. Refused if the file isn't exactly what this script writes for it, or no longer allowed."""
    path = Path(path)
    try:
        found = path.read_text(encoding="utf-8")
    except OSError:
        raise Refused(f"{path} doesn't exist. Make it with sound/make_nc.py.") from None
    m = DEF.search(found)
    if not m:
        raise Refused(f"{path.name} was not written by sound/make_nc.py.")
    d = checked(m[1], float(m[3]), float(m[4]), [int(f) for f in m[5].split(",")], int(m[6]), float(m[7]), m[2])
    if found != text(d) or path.name != program(d) + ".ngc":
        raise Refused(f"{path.name} was changed by hand or comes from another version of sound/make_nc.py. Make it again.")
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", help="standard, check, or the axis x, y, z, a")
    ap.add_argument("file", nargs="?", help="only for check")
    ap.add_argument("--name", help="small letters, digits, _")
    ap.add_argument("--from", dest="lo", type=float, help="start position, machine coordinates")
    ap.add_argument("--to", dest="hi", type=float)
    ap.add_argument("--feeds", type=lambda s: [int(v) for v in s.split(",")], help="for example 3000,4500,6000 (mm/min or deg/min)")
    ap.add_argument("--strokes", type=int)
    ap.add_argument("--pause", type=float, help="s at each end")
    o = ap.parse_args(argv)
    try:
        if o.what == "check":
            print(f"{program(definition(o.file or ''))}: ok")
            return 0
        if o.what == "standard":
            todo = [checked(a, **v) for a, v in STANDARD.items()]
        elif o.what in STANDARD:
            if not o.name:
                raise Refused("A program of its own needs a --name. The fixed ones are written by 'standard'.")
            given = {k: v for k, v in (("lo", o.lo), ("hi", o.hi), ("feeds", o.feeds), ("strokes", o.strokes), ("pause", o.pause)) if v is not None}
            todo = [checked(o.what, **{**STANDARD[o.what], **given}, name=o.name)]
        else:
            raise Refused("What? standard, check, x, y, z or a")
        for d in todo:
            f = TUNING / "nc" / f"{program(d)}.ngc"
            new = text(d)
            if d["name"] and f.exists() and f.read_text(encoding="utf-8") != new:
                raise Refused(f"nc/{f.name} exists with other values. Take a new name, otherwise its recordings no longer compare.")
            f.write_text(new, encoding="utf-8")
            u = UNIT[d["axis"]]
            print(f"nc/{f.name}: {d['axis'].upper()} {d['lo']:g} to {d['hi']:g} {u}, {len(d['feeds'])} feeds {d['feeds'][0]} to {d['feeds'][-1]} {u}/min, "
                  f"{d['strokes']} strokes each, about {seconds(d) / 60:.1f} minutes")
    except Refused as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
