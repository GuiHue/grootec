#!/bin/sh
# Servo tuning, axes X and Y. If a step of guide/tune.py waits for its test run, its program is loaded at the start.
# It is only loaded: wait for "Aufzeichnung bereit" before you start it.
cd "$(dirname "$0")" || exit 1
if [ $# -eq 0 ] && [ -s .waiting-program ] && ! flock -n .waiting-program true; then
    read -r prog < .waiting-program
    case "$prog" in
        *[!a-z_.]*) ;;
        guide_*.ngc) [ -f "nc/$prog" ] && set -- "nc/$prog" ;;
    esac
fi
exec linuxcnc tune-xy.ini "$@"
