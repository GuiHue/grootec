#!/usr/bin/env python3
"""Change tuning parameters of the servo drives over EtherCAT, after a human has approved it.

    ./write_params.py x:P2.004=226:271                        check and show the plan, writes nothing
    ./write_params.py x:P2.004=226:271 --write                write it
    ./write_params.py y1:P2.031=19:20 y2:P2.031=19:20 --write gantry: always both drives
    ./write_params.py --plan plan.json --write                the "changes" of a plan file (list of strings as above)
    ./write_params.py save y1 y2 --write                      keep the present values after a power cycle
    ./write_params.py set feedforward --write                 all drives to a stored set (sets.py save), 2DOF or feed-forward

drive:parameter=old:new, values as read_params.py prints them. Options: --json FILE saves all values
read back. Exit code: 0 done, 1 refused and nothing written, 2 failed midway (see the message).

Approval: in a terminal you type "yes". Claude Code has no terminal; there the permission prompt for the
command is the approval, enforced by .claude/hooks/guard_params.py. Without that hook it refuses.
For a plan file the approval holds for exactly this content and is given once, together with the test run.

The drive of A is an ASDA-A2: fewer parameters, manual mode only, never together with another axis. Writing to it was never tried on the real drive.

Writes only with LinuxCNC closed and all servos off, only the parameters in LIMITS and only within
them. Reads back every value; if that fails, it puts the old values back.

Changes are temporary: P2.030 = 5 keeps them out of the EEPROM (Delta requires this for repeated writes),
so a power cycle restores the last saved values. That also holds for changes made in ASDA-Soft meanwhile.

A gain that reads 0 (the drive clears gains when P2.032 goes to manual) has no step to measure from. It may go
back at once, up to the last value other than 0 that the current tuning session read from this drive, not above it.

A set may differ by more than one step from the present values. Its X and Y values are taken from the ledger of its
session and only if a clean recording of X and Y together was made with exactly them.
"""
import argparse
import datetime
import json
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import approval
import read_params as rp

GAIN_STEP = 1.25  # a gain may rise by this factor per call
# parameter: (lowest, highest, largest factor upwards per call or None)
# or for hex parameters: (allowed values of the changeable bits, mask of these bits)
LIMITS = {
    "P1.037": (0.5, 60, 2),
    "P2.031": (1, 35, GAIN_STEP),
    "P2.000": (5, 150, GAIN_STEP),
    "P2.004": (20, 1000, GAIN_STEP),
    "P2.006": (0, 300, GAIN_STEP),
    "P2.089": (5, 150, GAIN_STEP),
    "P2.053": (0, 50, None),
    "P2.026": (0, 300, None),
    "P2.002": (0, 100, None),
    "P2.003": (2, 50, None),
    "P2.007": (0, 100, None),
    "P2.091": (0, 100, None),
    "P2.092": (0, 100, None),
    "P2.025": (0, 5, None),
    "P2.049": (0, 5, None),
    "P1.008": (0, 100, None),
    "P1.036": (0, 100, None),
    "P1.068": (0, 100, None),
    "P1.062": (0, 30, None),
    "P2.032": ({0x0, 0x3}, 0xFFFF),
    "P2.047": ({0x0, 0x1}, 0xF),
    "P2.094": ({0x0, 0x1000, 0x100, 0x1100}, 0x1100),   # bit 12: two degrees of freedom; bit 8: vibration elimination 1 (P1.089 to P1.091)
    "P3.018": ({0x0, 0x100000}, 0x00F00000),  # digit B: how 0x60F4 is calculated
}
# A plan of a tuning session in which the user has allowed large steps (guide/tune.py lead claude --steps large) may go further per call.
# P1.037 counts as 1 + P1.037 there, and P2.004 x (1 + P1.037), the gain the machine really sees, is limited as well.
LARGE_STEP = {"P1.037": 3, "P2.000": 1.6, "P2.004": 1.6, "P2.006": 1.6, "P2.089": 2}
LARGE_GAIN = 1.6
for _freq, _depth in (("023", "024"), ("043", "044"), ("045", "046"), ("098", "099"), ("101", "102")):
    LIMITS[f"P2.{_freq}"] = (150, 5000, None)
    LIMITS[f"P2.{_depth}"] = (0, 40, None)

LIMITS_A2 = {p: v for p, v in LIMITS.items() if p not in rp.NOT_A2} | {"P2.032": ({0x0}, 0xFFFF)}   # there 1 and 2 are automatic modes
for _p in ("P2.023", "P2.043", "P2.045"):
    LIMITS_A2[_p] = (150, 2000, None)
for _p in ("P2.024", "P2.044", "P2.046"):
    LIMITS_A2[_p] = (0, 32, None)

# In mode 3 the drive calculates these itself (A3-EP manual, table 7.2.15)
AUTO_IN_MODE_3 = {"P2.000", "P2.004", "P2.006", "P2.025", "P2.049"} | {
    p for p in LIMITS if re.fullmatch(r"P2\.(02[34]|04[3-6]|09[89]|10[12])", p)}

CHANGE = re.compile(r"(x|y1|y2|z|a):(P\d\.\d{3})=([0-9.]+|0x[0-9A-Fa-f]+):([0-9.]+|0x[0-9A-Fa-f]+)")


# With one of these at 0 an axis doesn't hold its position
NEVER_ZERO = ("P2.000", "P2.004", "P2.089")


def limits(axis):
    return LIMITS_A2 if axis == rp.A2 else LIMITS


class Refused(Exception):
    """Nothing was written."""


class Failed(Exception):
    """Something went wrong after the first write."""


# ------------------------------------------------------------------ approval

def set_file(args):
    """The approval of a set counts for the content of its file, like that of a plan."""
    if args.what[:1] != ["set"]:
        return None
    import sets
    return sets.path(args.what[1])


def approve(args):
    if sys.stdin.isatty():
        if input('Type "yes" to write: ').strip().lower() != "yes":
            raise Refused("not approved")
    elif not approval.take("write", Path(args.plan) if args.plan else set_file(args) or sys.argv[1:]):
        raise Refused("no approval. Run this command by itself as one Bash call, with Claude Code started in the "
                      "repo root, or type it in a terminal")


# ------------------------------------------------------------------ drive access

def number(param, text):
    """Raw integer of a value written as read_params.py prints it."""
    fmt = rp.PARAMS[param][0]
    if fmt == "hex":
        if not text.startswith("0x"):
            raise Refused(f"{param} is a hex value, e.g. 0x0003")
        return int(text, 16)
    try:
        value = float(text)
    except ValueError:
        raise Refused(f"{param}: {text!r} is not a number") from None
    raw = round(value / fmt)
    if abs(raw * fmt - value) > 1e-9:
        raise Refused(f"{param} only takes steps of {fmt}, not {text}")
    return raw


def shown(param, raw):
    fmt, unit, _ = rp.PARAMS[param]
    return f"0x{raw:04X}" if fmt == "hex" else f"{raw * fmt:g} {unit}".strip()


def get(pos, param):
    """Raw integer and size in bytes."""
    raw = rp.upload(pos, rp.index(param))
    if len(raw) not in (2, 4):
        raise RuntimeError(f"unexpected length: {raw.hex(' ')!r}")
    return int.from_bytes(raw, "little"), len(raw)


def put(pos, param, raw, size):
    """Write one value and read it back."""
    run = subprocess.run(["ethercat", "download", "-p", str(pos), "-t", f"uint{size * 8}",
                          f"0x{rp.index(param):04x}", "0", str(raw)],
                         capture_output=True, text=True, timeout=10)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or f"exit code {run.returncode}")
    back, _ = get(pos, param)
    if back != raw:
        raise RuntimeError(f"wrote {raw}, read back {back}")


def check_standstill(pos):
    try:
        out = subprocess.run(["ethercat", "master"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired) as err:
        raise Refused(f"can't ask the EtherCAT master: {err}") from None
    active = re.findall(r"Active:\s*(yes|no)", out)
    if active != ["no"]:
        raise Refused("LinuxCNC is using the EtherCAT master, close it first" if "yes" in active
                      else "can't tell from `ethercat master` whether LinuxCNC is running")
    for axis, p in pos.items():
        status = int.from_bytes(rp.upload(p, 0x6041), "little")
        if status & 0x4:  # CiA 402 "operation enabled"
            raise Refused(f"servo of {axis} is on (statusword 0x{status:04X})")


def snapshot(pos, axes):
    values = {}
    for axis in axes:
        values[axis] = {}
        for param in rp.params(axis):
            try:
                values[axis][param] = rp.read(pos[axis], param)
            except RuntimeError:
                values[axis][param] = None
    return values


# ------------------------------------------------------------------ checks

def parse(texts):
    """List of (axis, parameter, old, new) in raw integers."""
    changes = []
    for text in texts:
        m = CHANGE.fullmatch(str(text))
        if not m:
            raise Refused(f"can't read {text!r}, expected e.g. x:P2.004=226:271")
        axis, param, old, new = m.groups()
        if param not in limits(axis):
            raise Refused(f"{param} is not a parameter this script may change")
        changes.append((axis, param, number(param, old), number(param, new)))
    new = {(axis, param): n for axis, param, _, n in changes}
    if len({a == rp.A2 for a, _ in new}) > 1:
        raise Refused("change a by itself")
    if len(new) != len(changes):
        raise Refused("a parameter is named twice for one drive")
    for (axis, param), value in new.items():
        other = {"y1": "y2", "y2": "y1"}.get(axis)
        if other and new.get((other, param)) != value:
            raise Refused(f"y1 and y2 must both get the same {param}")
    if "P2.032" in {p for _, p in new} and len({p for _, p in new}) > 1:
        raise Refused("change P2.032 on its own: the drive may recalculate other values")
    if all(o == n for _, _, o, n in changes):
        raise Refused("nothing to change")
    return changes


def references(plan, zeros):
    """{(axis, param): raw}: the last value other than 0 that `guide/tune.py read` found in each of these. From the
    ledger of the session the plan belongs to, else of the current one; its hash chain is checked."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / "guide"))
    import tune
    try:
        if plan:
            session = tune.Session(tune.check_name(json.loads(Path(plan).read_text())["session"]))
        else:
            session = tune.current()
        events = session.raw()
    except (tune.Refused, OSError, KeyError, TypeError, ValueError) as err:
        raise Refused(f"{', '.join(f'{a} {p}' for a, p in zeros)} is 0 and there is no session with the value from "
                      f"before: {err}") from None
    found = {}
    for event in events:
        if event["type"] == "params" and event.get("source") == "ethercat":
            for axis, param in zeros:
                value = event["drives"].get(axis, {}).get(param)
                if value:
                    found[axis, param] = number(param, f"{value:g}")
    return found


def large_steps(plan):
    """Has the user allowed large steps in the session this plan belongs to? Read from its ledger, not from the plan."""
    if not plan:
        return False
    sys.path.insert(0, str(Path(__file__).resolve().parent / "guide"))
    import tune
    try:
        events = tune.Session(tune.check_name(json.loads(Path(plan).read_text())["session"])).raw()
    except (tune.Refused, OSError, KeyError, TypeError, ValueError):
        return False
    steps = [e["steps"] for e in events if e.get("type") in ("init", "lead") and e.get("steps")]
    return steps[-1:] == ["large"]


def check_steps(changes, plan, large=False):
    zeros = [(a, p) for a, p, old, new in changes if old == 0 and new > 0 and rp.PARAMS[p][0] != "hex" and LIMITS[p][2]]
    known = references(plan, zeros) if zeros else {}
    for axis, param, old, new in changes:
        if (axis, param) in zeros:
            if (axis, param) not in known:
                raise Refused(f"{axis} {param} is 0 and the session knows no earlier value of this drive")
            check_limits(param, max(old, new), new, axis=axis)  # the absolute range still holds
            if new > known[axis, param]:
                raise Refused(f"{axis} {param} is 0, it may only go back to at most {shown(param, known[axis, param])}, "
                              "the last value read before")
        else:
            check_limits(param, old, new, axis=axis, large=large)


def check_limits(param, old, new, step=True, axis="x", large=False):
    if rp.PARAMS[param][0] == "hex":
        allowed, mask = limits(axis)[param]
        if (old ^ new) & ~mask:
            raise Refused(f"{param}: only the bits 0x{mask:X} may change")
        if new & mask not in allowed:
            raise Refused(f"{param}: allowed for these bits: {', '.join(f'0x{v:X}' for v in sorted(allowed))}")
        return
    low, high, factor = limits(axis)[param]
    fmt = rp.PARAMS[param][0]
    if not low <= round(new * fmt, 3) <= high:
        raise Refused(f"{param} = {shown(param, new)} is outside {low} to {high}")
    if large and param in LARGE_STEP:
        factor, base = LARGE_STEP[param], round(1 / fmt) if param == "P1.037" else 0
        if step and base + new > max(base + old + 1, (base + old) * factor) + 1e-9:
            raise Refused(f"{param}: at most {shown(param, int(max(old + 1, (base + old) * factor - base)))} in one large step "
                          f"from {shown(param, old)}")
    elif step and factor and new > max(old + 1, old * factor):
        raise Refused(f"{param}: at most {shown(param, int(max(old + 1, old * factor)))} in one step "
                      f"from {shown(param, old)}")


def check_drives(changes, pos, large=False):
    """The checks that need values from the drives. Returns the size of every parameter."""
    sizes = {}
    for axis in dict.fromkeys(a for a, p, _, _ in changes if large and p in ("P1.037", "P2.004")):
        was, now = ({p: next((c[i] for c in changes if c[:2] == (axis, p)), None) for p in ("P1.037", "P2.004")} for i in (2, 3))
        for v in was, now:
            v.update({p: get(pos[axis], p)[0] for p in v if v[p] is None})
        before, after = (v["P2.004"] * (10 + v["P1.037"]) for v in (was, now))
        if before and after > before * LARGE_GAIN * (1 + 1e-9):
            raise Refused(f"{axis}: P2.004 x (1 + P1.037) would rise by {100 * after / before - 100:.0f} %, "
                          f"at most {100 * LARGE_GAIN - 100:.0f} % in one large step")
    for axis, param, old, _ in changes:
        present, sizes[axis, param] = get(pos[axis], param)
        if present != old:
            raise Refused(f"{axis} {param} is {shown(param, present)} in the drive, not {shown(param, old)}")
    for axis in dict.fromkeys(a for a, _, _, _ in changes):
        new = {p: n for a, p, _, n in changes if a == axis}
        mode = get(pos[axis], "P2.032")[0]
        if "P2.031" in new and mode == 0:
            raise Refused(f"{axis}: P2.031 has no effect in mode 0 (P2.032)")
        if mode != 0 and AUTO_IN_MODE_3 & set(new):
            raise Refused(f"{axis}: the drive calculates {', '.join(sorted(AUTO_IN_MODE_3 & set(new)))} itself in "
                          f"mode {mode}, switch P2.032 to 0x0000 first")
        special = 0 if axis == rp.A2 else new["P2.094"] if "P2.094" in new else get(pos[axis], "P2.094")[0]
        if {"P2.000", "P2.089", "P2.094"} & set(new) and special & 0x1000:       # without 2DOF P2.089 has no effect
            kpp, response = (new[p] if p in new else get(pos[axis], p)[0] for p in ("P2.000", "P2.089"))
            if response > 2 * kpp:
                raise Refused(f"{axis}: P2.089 = {response} would exceed 2 x P2.000 = {2 * kpp}")
        aux = get(pos[axis], "P2.030")[0]
        if aux not in (0, 5, 8, 0xFFFF, 0xFFFB, 0xFFFA):  # the last three: -1, -5, -6 = functions 1, 5, 6 switched off
            raise Refused(f"{axis}: P2.030 is {aux}, expected 0, 5, 8, -1, -5 or -6")
    return sizes


# ------------------------------------------------------------------ actions

def write_all(changes, pos, sizes):
    """Write and verify everything; on any trouble put the old values back."""
    touched = []
    try:
        for axis in dict.fromkeys(a for a, _, _, _ in changes):  # all drives first, before any value changes
            if get(pos[axis], "P2.030")[0] != 5:
                put(pos[axis], "P2.030", 5, 2)
        for axis, param, old, new in changes:
            if old != new:
                touched.append((axis, param, old))
                put(pos[axis], param, new, sizes[axis, param])
    except BaseException as err:  # also Ctrl-C and SIGTERM
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        reason = str(err) or type(err).__name__
        if not touched:
            raise Failed(f"{reason}. No tuning value was changed, only P2.030 may be 5 now") from None
        stuck = []
        for axis, param, old in reversed(touched):
            try:
                put(pos[axis], param, old, sizes[axis, param])
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as again:
                stuck.append(f"{axis} {param} should be {shown(param, old)}: {again}")
        if stuck:
            raise Failed(f"{reason}. OLD VALUE NOT RESTORED, do not switch the servos on: {'; '.join(stuck)}") from None
        raise Failed(f"{reason}. The old values are back") from None


def change(args, pos):
    changes = parse(args.what)
    large = large_steps(args.plan)
    check_steps(changes, args.plan, large)
    carry_out(changes, args, pos, large)


def use_set(args, pos):
    """All drives to a stored set. What is in the drives now doesn't matter, except the gain mode."""
    import sets
    if len(args.what) != 2:
        raise Refused("set NAME")
    try:
        doc, target = sets.proven(args.what[1])
    except sets.Problem as err:
        raise Refused(str(err)) from None
    changes, stuck = [], []
    for axis, values in target.items():
        for param, text in values.items():
            new, old = number(param, text), get(pos[axis], param)[0]
            if new == old or param == "P2.031":  # the level has no effect in manual mode and can't be written there
                continue
            if param == "P2.032":
                raise Refused(f"{axis} is not in manual mode (P2.032 = {shown(param, old)}). Change that first: {axis}:P2.032={shown(param, old)}:0x0000")
            if param not in LIMITS or rp.PARAMS[param][0] == "hex" and (old ^ new) & ~LIMITS[param][1]:
                stuck.append(f"{axis} {param}: {shown(param, old)} in the drive, {shown(param, new)} in the set")
                continue
            check_limits(param, old, new, step=axis == "z")
            changes.append((axis, param, old, new))
    if stuck:
        raise Refused(f"this script may not change {'; '.join(stuck)}. Set it in ASDA-Soft first")
    changes.sort(key=lambda c: c[1] != "P2.094")  # 2DOF first, in case the drive reacts to it
    print(f"Set {doc['name']}: {doc['mode']}, session {doc['session']}, recording {doc['recording']}, drives {', '.join(target)}")
    if not changes:
        print("The drives already hold this set.")
        return
    after = carry_out(changes, args, pos)
    if after:
        wrong = [f"{a} {p}" for a, values in target.items() for p, text in values.items()
                 if p != "P2.031" and number(p, text) != get(pos[a], p)[0]]
        if wrong:
            raise Failed(f"the drive changed {', '.join(wrong)} by itself. Leave the machine off and run the same command again")
        print(f"Next: guide/tune.py use {doc['session']}, so that the guide compares with the right session")


def carry_out(changes, args, pos, large=False):
    """Show, approve, write, read back. Returns the values afterwards, None without --write."""
    check_drives(changes, pos, large)
    for axis, param, old, new in changes:
        print(f"  {axis:3} position {pos[axis]}  {param} {rp.PARAMS[param][2]:30} "
              f"{shown(param, old)} -> {shown(param, new)}")
    if not args.write:
        print("Checked, nothing written. Add --write to write it.")
        return None
    approve(args)
    check_standstill(pos)  # again: the approval may have taken a while
    sizes = check_drives(changes, pos, large)
    axes = list(dict.fromkeys(a for a, _, _, _ in changes))
    before = snapshot(pos, axes)
    write_all(changes, pos, sizes)
    after = snapshot(pos, axes)
    print("Written and read back. Temporary until `save`: a power cycle restores the saved values.")
    asked = {(a, p) for a, p, _, _ in changes}
    for axis in axes:
        for p in rp.params(axis):
            if (axis, p) not in asked and p != "P2.030" and before[axis][p] != after[axis][p]:
                print(f"  {axis}: the drive also changed {p} from {before[axis][p]} to {after[axis][p]}")
    report(args, axes, after)
    return after


def save(args, pos):
    axes = args.what[1:]
    if set(axes) not in ({"x"}, {"z"}, {"a"}, {"y1", "y2"}) or len(axes) != len(set(axes)):
        raise Refused("save x, save z, save a or save y1 y2")
    print(f"Save the present values of {' and '.join(axes)} permanently (P2.030 = 8)")
    before = snapshot(pos, axes)
    zero = [f"{a} {p}" for a in axes for p in (*NEVER_ZERO, "P1.037", "P2.006") if p in limits(a) and not before[a][p]]
    if zero:
        raise Refused(f"{', '.join(zero)} is 0 or can't be read. Saving would make that permanent")
    if len(axes) == 2:
        differ = [p for p in LIMITS if before["y1"][p] != before["y2"][p]]
        if differ:
            raise Refused(f"y1 and y2 differ in {', '.join(differ)}")
    if not args.write:
        print("Checked, nothing saved. Add --write to save.")
        return
    approve(args)
    check_standstill(pos)
    for axis in axes:
        run = subprocess.run(["ethercat", "download", "-p", str(pos[axis]), "-t", "uint16",
                              f"0x{rp.index('P2.030'):04x}", "0", "8"], capture_output=True, text=True, timeout=30)
        if run.returncode:
            raise Failed(f"{axis}: {run.stderr.strip()}. Not saved on this drive")
    time.sleep(3)
    after = snapshot(pos, axes)
    changed = [f"{a} {p}" for a in axes for p in limits(a) if before[a][p] != after[a][p]]
    if changed:
        raise Failed(f"values changed while saving: {', '.join(changed)}")
    print("The drives accepted the save command. Proof is a power cycle followed by ./read_params.py")
    report(args, axes, after)


def report(args, axes, after):
    for axis in axes:
        zero = [p for p in NEVER_ZERO if after[axis].get(p) == 0]
        if zero:
            print(f"WARNING: {axis} still has {', '.join(zero)} = 0 and can't hold its position. Leave the machine off")
    if {"y1", "y2"} <= set(axes):
        differ = [p for p in LIMITS if after["y1"][p] != after["y2"][p]]
        if differ:
            print(f"WARNING: Y1 and Y2 share one gantry but differ in {', '.join(differ)}")
    if args.json:
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        Path(args.json).write_text(json.dumps({"read_at": now, "drives": after}, indent=2) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("what", nargs="*", metavar="drive:Pn.nnn=old:new", help="or: save x | save z | save a | save y1 y2 | set NAME")
    ap.add_argument("--plan", metavar="FILE", help="take the changes from this JSON file")
    ap.add_argument("--write", action="store_true", help="write after approval; without it only check")
    ap.add_argument("--json", metavar="FILE", help="save the values read back")
    args = ap.parse_args()
    if bool(args.what) == bool(args.plan):
        ap.error("give either changes or --plan FILE")
    if args.plan:
        try:
            args.what = json.loads(Path(args.plan).read_text())["changes"]
        except (OSError, ValueError, KeyError, TypeError) as err:
            ap.exit(1, f"REFUSED: can't read the changes in {args.plan}: {err!r}\n")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        pos = rp.positions()
        if args.what == ["save", rp.A2] or any(str(w).startswith(f"{rp.A2}:") for w in args.what):
            if rp.A2 not in pos:
                raise Refused(f"no drive '{rp.A2}' in {rp.CONF.name}")
        else:
            pos.pop(rp.A2, None)             # has nothing to do with the others and may be missing
        if not set(rp.AXES) <= set(pos):
            raise Refused(f"expected the drives {', '.join(rp.AXES)} in {rp.CONF.name}")
        rp.check_identity(pos, list(pos))
        check_standstill(pos)
        ({"save": save, "set": use_set}.get(args.what[0], change) if args.what and not args.plan else change)(args, pos)
    except Failed as err:
        print("FAILED:", err, file=sys.stderr)
        return 2
    except (Refused, RuntimeError) as err:
        print("REFUSED:", err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
