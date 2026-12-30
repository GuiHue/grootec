#!/bin/bash
# Step 1, read only: is the drive there, which one is it, what does it say? LinuxCNC must be closed.
# Usage: ./read-drive.sh [bus position, default 0]
p=${1:-0}
ethercat slaves -v -p "$p" | grep -E '^===|State|Vendor|Product|Revision|Serial|Order|Device name|SoE|Drives' || exit 1
rd() { printf '%-9s %-34s ' "$1" "$2"; ethercat soe_read -p "$p" -t "$3" 0 "$1" 2>&1 | tr -cd '[:print:]\n' | head -1; }
rd S-0-0030 "firmware"                        string
rd S-0-0140 "controller type"                 string
rd S-0-0095 "diagnostic message"              string
rd S-0-0390 "diagnostic number"               uint32
rd S-0-0079 "counts per motor turn"           uint32
rd S-0-0045 "velocity scaling factor"         uint16
rd S-0-0046 "velocity scaling exponent"       int16
rd S-0-0032 "operation mode"                  uint16
rd P-0-0053 "motor stored in the drive"       string
rd P-0-0054 "drive type stored in the drive"  string
