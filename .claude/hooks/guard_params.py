#!/usr/bin/env python3
"""PreToolUse hook: drive parameters and test runs only after the user's approval.

- `write_params.py ... --write` and `tune.py step PLAN.json --write` as a command of its own: always ask the
  user, showing the values, the reason and the run. Leaves the ticket (tuning/approval.py) without which the
  scripts refuse, so they can't write in a session where this hook is not active.
- the same inside a longer command, and `ethercat` commands that write: denied.
- moving the machine past these scripts, changes to these safeguards, or a file that contains such an
  `ethercat` command: ask the user.

This stops mistakes and shortcuts. It is no barrier against a program that hides what it does.
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WRITER = ROOT / "tuning" / "write_params.py"
RUNNER = ROOT / "tuning" / "guide" / "tune.py"
GUARDED = ("write_params.py", "read_params.py", "approval.py", "sets.py", "guard_params.py", "settings.json",
           "settings.local.json")
RAW_WRITE = re.compile(r"ethercat\b[^|;&\n]{0,80}?\b(download|reg_write|sii_write|foe_write|soe_write|alias)\b")
MOTION = re.compile(r"linuxcnc\.command|axis-remote|linuxcncrsh")
OURS = re.compile(r"write_params|tune\.py\s+step")
CLEAN = re.compile(r"(?:cd (?P<dir>[\w./-]+) && )?(?P<script>[\w./-]+\.py)(?P<args>(?: [\w.:=/-]+)+)")
CHANGE = re.compile(r"(\w+):(P\d\.\d{3})=([^:]+):([^:]+)")

sys.path.insert(0, str(ROOT / "tuning"))
import approval  # noqa: E402


def answer(decision, reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                             "permissionDecisionReason": reason}}))
    sys.exit(0)


def describe(changes):
    lines = []
    for change in changes:
        c = CHANGE.fullmatch(change)
        lines.append(f"{c[1].upper()} {c[2]}: {c[3]} -> {c[4]}" if c else f"UNREADABLE: {change!r}")
    return "\n".join(lines) or "no values are changed"


def describe_plan(path, with_run):
    plan = json.loads(path.read_text())
    text = f"{describe(plan['changes'])}\nReason: {plan['reason']}"
    if with_run:
        run = "\n".join(f"  {k}: {v if isinstance(v, str) else json.dumps(v)}" for k, v in plan["run"].items())
        text += f"\nTHEN YOU START THE TEST RUN YOURSELF. Hand on the E-stop.\n{run}"
    return text


def describe_set(path):
    doc = json.loads(path.read_text())
    name = path.stem
    show = ("P2.094", "P2.000", "P2.002", "P2.003", "P2.004", "P2.006", "P2.089", "P1.037")
    return (f"WRITE A WHOLE SET OF DRIVE PARAMETERS: {name} ({doc['mode']}, session {doc['session']})\n"
            + "\n".join(f"{d.upper()}: " + ", ".join(f"{p} = {v[p]}" for p in show if p in v) for d, v in doc["drives"].items()))


def check_bash(command, cwd):
    approval.clear()
    if RAW_WRITE.search(command):
        answer("deny", "Drive and slave settings are only written through tuning/write_params.py.")
    if not OURS.search(command):
        if MOTION.search(command):
            answer("ask", "This command can move the machine without an approved plan.")
        return
    if "--write" not in command:
        if re.search(r"(import|from)\s+write_params", command):
            answer("deny", "Call tuning/write_params.py as a command, don't import it.")
        return
    m = CLEAN.fullmatch(command.strip())
    base = Path(cwd) / (m["dir"] or "") if m else None
    script = (base / m["script"]).resolve() if m else None
    if script not in (WRITER, RUNNER):
        answer("deny", "Run write_params.py ... --write or tune.py step PLAN.json --write as one command of its own, "
                       "started directly, nothing before, after or around it (only `cd tuning && ` is fine), so that "
                       "the user sees exactly what happens.")
    args = shlex.split(m["args"])
    if script == RUNNER:
        if len(args) != 3 or args[0] != "step" or args[2] != "--write":
            answer("deny", "The form is: tune.py step PLAN.json --write")
        plan = base / args[1]
        text = describe_plan(plan, True)
        approval.grant("run", plan)
        if json.loads(plan.read_text())["changes"]:
            approval.grant("write", plan)
        answer("ask", text)
    if "--plan" in args:
        plan = base / args[args.index("--plan") + 1]
        text = "WRITE DRIVE PARAMETERS\n" + describe_plan(plan, False)
        approval.grant("write", plan)
    elif args[0] == "set":
        if len(args) != 3 or args[2] != "--write" or not re.fullmatch(r"[\w-]+", args[1]):
            answer("deny", "The form is: write_params.py set NAME --write")
        path = Path(os.environ.get("TUNE_SETS") or ROOT / "tuning" / "sets") / f"{args[1]}.json"
        text = describe_set(path)
        approval.grant("write", path)
    else:
        approval.grant("write", args)
        text = (f"SAVE PERMANENTLY: {' '.join(args[1:-1])}" if args[0] == "save" else
                "WRITE DRIVE PARAMETERS\n" + describe([a for a in args if CHANGE.fullmatch(a)]))
    answer("ask", text)


def main():
    call = json.load(sys.stdin)
    given = call.get("tool_input", {})
    if call.get("tool_name") == "Bash":
        check_bash(given.get("command", ""), call.get("cwd", "."))
        return
    path = Path(given.get("file_path") or "")
    if path.name in GUARDED:
        answer("ask", f"{path.name} is part of the protection for drive parameters.")
    if RAW_WRITE.search(str(given.get("content", "")) + str(given.get("new_string", ""))):
        answer("ask", "This text contains an ethercat command that writes to a slave.")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # a broken guard must not let anything pass
        print(f"guard_params.py failed: {err!r}", file=sys.stderr)
        sys.exit(2)
