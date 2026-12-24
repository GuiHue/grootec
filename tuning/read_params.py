#!/usr/bin/env python3
"""Read the tuning parameters of the servo drives over EtherCAT.

    ./read_params.py                      X, Y1, Y2 and Z side by side
    ./read_params.py y1 y2                only these drives
    ./read_params.py a                    A, an ASDA-A2: only by itself, it has other parameters
    ./read_params.py --json before.json   also save the values

READ ONLY: the only command it runs is `ethercat upload`. Needs the EtherCAT master, not LinuxCNC.
Reading was confirmed on all four drives with LinuxCNC closed (PREOP). Standard library only.

Parameter Pa.bcd is object 0x2aBC, BC = bcd in hex. The A3 answers there although it does not list
these objects (Dec 22, 2026). Units and scaling are from Delta's A3-EP manual.

The ASDA-A2 of A lists the same addresses in its object dictionary (../docs/drives/asda-a2-sdos.txt); units from the ASDA-A2
manual, chapter 8. Reading it was never tried on the real drive: compare the first values with ASDA-Soft.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

CONF = Path(__file__).resolve().parent.parent / "lib" / "ethercat-conf.xml"
AXES = ("x", "y1", "y2", "z")
VENDOR, PRODUCT = 0x1DD, 0x6010  # Delta, ASDA-A3-E
A2, PRODUCT_A2 = "a", 0x10305070  # the axis with an ASDA-A2-E

# P2.025 and P2.049 are no time constants although Delta gives them in ms: the cutoff is 1000/x Hz (A3-EP manual
# 5.7.2 for P2.025). With that for both, X (P2.004 226, P2.006 36, both 3.4) calculates to the phase margin of
# 67 degrees that System Analysis measured; as time constants it would be 7 degrees.
# parameter: (format, unit, name); format is a scale, or "hex". None of them can be negative.
PARAMS = {
    "P0.000": (1, "", "firmware"),
    "P1.037": (0.1, "x", "inertia ratio"),
    "P2.032": ("hex", "", "gain adjustment mode"),
    "P2.031": (1, "", "bandwidth level"),
    "P2.000": (1, "rad/s", "position gain KPP"),
    "P2.004": (1, "rad/s", "speed gain KVP"),
    "P2.006": (1, "rad/s", "speed integral KVI"),
    "P2.089": (1, "rad/s", "command response gain"),
    "P2.094": ("hex", "", "special bits (bit 12 = 2DOF)"),
    "P2.091": (0.1, "%", "2DOF position feed forward"),
    "P2.092": (0.1, "%", "2DOF speed feed forward"),
    "P2.090": (0.001, "", "2DOF anti-interference"),
    "P2.002": (1, "%", "position feed forward"),
    "P2.003": (1, "ms", "feed forward smoothing"),
    "P2.007": (1, "%", "speed feed forward"),
    "P2.053": (1, "rad/s", "position integral"),
    "P2.025": (0.1, "(cutoff = 1000/x Hz)", "resonance low-pass"),
    "P2.026": (1, "rad/s", "anti-interference gain"),
    "P2.049": (0.1, "(cutoff = 1000/x Hz)", "speed detection filter"),
    "P1.062": (1, "%", "friction compensation"),
    "P1.063": (1, "%", "friction compensation time"),
    "P2.047": ("hex", "", "auto resonance suppression"),
    "P2.023": (1, "Hz", "notch 1 frequency"),
    "P2.024": (1, "-dB", "notch 1 depth"),
    "P2.043": (1, "Hz", "notch 2 frequency"),
    "P2.044": (1, "-dB", "notch 2 depth"),
    "P2.045": (1, "Hz", "notch 3 frequency"),
    "P2.046": (1, "-dB", "notch 3 depth"),
    "P2.098": (1, "Hz", "notch 4 frequency"),
    "P2.099": (1, "-dB", "notch 4 depth"),
    "P2.101": (1, "Hz", "notch 5 frequency"),
    "P2.102": (1, "-dB", "notch 5 depth"),
    "P1.008": (10, "ms", "command low-pass"),
    "P1.036": (1, "ms", "S-curve"),
    "P1.068": (1, "ms", "command moving filter"),
    "P1.044": (1, "", "E-gear numerator"),
    "P1.045": (1, "", "E-gear denominator"),
    "P3.018": ("hex", "", "EtherCAT special functions"),
    "P2.030": (1, "", "5 = changes are temporary"),
}
# What the A2 doesn't have or gives another meaning. P2.049 is a code there (0x00 = 2500 Hz to 0x1F), no time; P2.031 is in Hz.
NOT_A2 = {"P2.031", "P2.049", "P2.089", "P2.090", "P2.091", "P2.092", "P2.094", "P2.098", "P2.099", "P2.101", "P2.102", "P3.018"}


def params(axis):
    """The parameters of the drive of this axis."""
    return {p: v for p, v in PARAMS.items() if axis != A2 or p not in NOT_A2}


def index(param):
    group, number = param[1:].split(".")
    return 0x2000 + int(group) * 0x100 + int(number)


def positions():
    """Bus position per axis, from the main config."""
    xml = re.sub(r"<!--.*?-->", "", CONF.read_text(), flags=re.S)
    found = {}
    for tag in re.findall(r"<slave\s[^>]*>", xml):
        attr = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        name = attr.get("name", "").removesuffix("-axis")
        if (name in AXES and attr.get("type") == "DeASDA3") or (name == A2 and attr.get("type") == "DeASDA"):
            found[name] = int(attr["idx"])
    return found


def upload(position, idx, sub=0):
    """Raw bytes of one object. Raises RuntimeError with the reason."""
    cmd = ["ethercat", "upload", "-p", str(position), "-t", "raw", f"0x{idx:04x}", str(sub)]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        sys.exit("command 'ethercat' not found - run this on the LinuxCNC computer")
    except subprocess.TimeoutExpired:
        raise RuntimeError("timeout") from None
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or f"exit code {run.returncode}")
    try:
        return bytes(int(b, 16) for b in run.stdout.split())
    except ValueError:
        raise RuntimeError(f"unexpected output {run.stdout.strip()!r}") from None


def read(position, param):
    fmt = PARAMS[param][0]
    raw = upload(position, index(param))
    if len(raw) not in (2, 4):  # 16 or 32 bit, the drive decides
        raise RuntimeError(f"unexpected length: {raw.hex(' ')!r}")
    value = int.from_bytes(raw, "little")
    return f"0x{value:0{len(raw) * 2}X}" if fmt == "hex" else round(value * fmt, 3)


def check_identity(pos, axes):
    """Exit unless every position really holds the expected drive."""
    for axis in axes:
        try:
            ident = tuple(int.from_bytes(upload(pos[axis], 0x1018, s), "little") for s in (1, 2))
        except RuntimeError as err:
            sys.exit(f"{axis} (position {pos[axis]}): {err}")
        if ident != (VENDOR, PRODUCT_A2 if axis == A2 else PRODUCT):
            sys.exit(f"position {pos[axis]} should be the {'A2' if axis == A2 else 'A3'} of {axis}, but is "
                     f"vendor 0x{ident[0]:x} product 0x{ident[1]:x}. Compare `ethercat slaves` with {CONF.name}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("axis", nargs="*", help="x y1 y2 z (default: these four), or a alone")
    ap.add_argument("--json", metavar="FILE", help="also save the values")
    args = ap.parse_args()
    axes = args.axis or list(AXES)
    pos = positions()
    for axis in axes:
        if axis not in pos:
            ap.error(f"no drive '{axis}' in {CONF.name}, known: {' '.join(pos)}")

    if A2 in axes and len(axes) > 1:
        ap.error("read a by itself, its parameters differ from those of the others")
    check_identity(pos, axes)
    values, errors, unequal = {axis: {} for axis in axes}, [], []
    print(f"{'':37}" + "".join(f"{a:>12}" for a in axes))
    print(f"{'bus position':37}" + "".join(f"{pos[a]:>12}" for a in axes))
    for param, (_, unit, name) in params(axes[0]).items():
        for axis in axes:
            try:
                values[axis][param] = read(pos[axis], param)
            except RuntimeError as err:
                values[axis][param] = None
                errors.append(f"{axis} {param}: {err}")
        row = [values[a][param] for a in axes]
        cells = "".join(f"{'?' if v is None else f'{v:g}' if isinstance(v, float) else v:>12}" for v in row)
        y1, y2 = (values.get(a, {}).get(param) for a in ("y1", "y2"))
        differ = None not in (y1, y2) and y1 != y2
        if differ:
            unequal.append(param)
        print(f"{param} {name:30}{cells}  {unit}{'  <- Y1 and Y2 differ' if differ else ''}".rstrip())

    if unequal:
        print(f"\nWARNING: Y1 and Y2 share one gantry but differ in {', '.join(unequal)}")
    for line in errors:
        print("NOT READ", line, file=sys.stderr)
    if args.json:
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        Path(args.json).write_text(json.dumps({"read_at": now, "drives": values}, indent=2) + "\n")
        print("written", args.json)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
