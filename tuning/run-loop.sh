#!/bin/sh
# Loop measurement: LinuxCNC as with run-xy.sh, run-z.sh or run-a.sh, plus the small torque signal of components/loop_probe.comp.
#   ./run-loop.sh xy|z|a        the signal only runs inside nc/loop_*.ngc. See loop/README.md
cd "$(dirname "$0")" || exit 1
case "${1:-}" in xy|z|a) ;; *) echo "usage: $0 xy|z|a" >&2; exit 1 ;; esac
# loadrt would fail in the middle of the start otherwise
find /usr/lib/linuxcnc/modules -name loop_probe.so 2>/dev/null | grep -q . ||
    { echo "loop_probe is not installed. Once: sudo halcompile --install ../components/loop_probe.comp" >&2; exit 1; }
cfg=$1; shift
exec linuxcnc "loop-$cfg.ini" "$@"
