#!/bin/sh
# Servo tuning, axis Z. If a step of guide/tune.py waits for its test run, its program is loaded at the start.
# It is only loaded: wait for "Recording ready" before you start it.
cd "$(dirname "$0")" || exit 1
if [ $# -eq 0 ] && [ -s .waiting-program ] && ! flock -n .waiting-program true; then
    read -r prog < .waiting-program
    case "$prog" in
        *[!a-z_.]*) ;;
        guide_z*.ngc) [ -f "nc/$prog" ] && set -- "nc/$prog" ;;
        guide_a*) echo "The waiting step tunes A. Start ./run-a.sh instead." >&2; exit 1 ;;
        guide_*) echo "The waiting step tunes X and Y. Start ./run-xy.sh instead." >&2; exit 1 ;;
    esac
fi
exec linuxcnc tune-z.ini "$@"
