#!/usr/bin/env python3
"""Adds the parameters of the laser tool sensor to linuxcnc.var. Run once, while LinuxCNC is stopped:

    scripts/laser-parameters.py [path of linuxcnc.var]

LinuxCNC only keeps numbered parameters that are already in the file. Existing values stay as they are.
#4100 = 1 (marker), #4101 to #4499 tip correction of T1 to T399, #4500 to #4503 calibration.
"""
import os
import subprocess
import sys

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "linuxcnc.var")

if subprocess.run(["pgrep", "-x", "milltask"], capture_output=True).returncode == 0:
    sys.exit("LinuxCNC is running. It would overwrite the file when it ends. Stop it first.")

with open(path) as f:
    values = {int(line.split()[0]): line.split()[1] for line in f if line.strip()}
added = 0
for number in range(4100, 4504):
    if number not in values:
        values[number] = "0.000000"
        added += 1
values[4100] = "1.000000"

with open(path + ".tmp", "w") as f:
    for number in sorted(values):
        f.write(f"{number}\t{values[number]}\n")
os.replace(path + ".tmp", path)
print(f"{path}: {added} parameters added")
