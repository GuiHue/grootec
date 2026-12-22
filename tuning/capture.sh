#!/bin/sh
# Record servo data of one drive while LinuxCNC (tune-*.ini) is running.
#   ./capture.sh x [samples]      -> capture-x-<time>.csv   (1 sample per servo cycle = 1 ms)
# Columns: sample, pos-cmd, pos-fb, following-error (drive 0x60F4), velocity rpm, torque %
# Start it, then run the test move (nc/tune_<axis>.ngc). It stops after <samples> samples.
set -e
j="${1:?axis: x | y1 | y2 | z | a}"; n="${2:-10000}"
out="capture-$j-$(date +%H%M%S).csv"
halcmd loadrt sampler depth=20000 cfg=fffff
# Always unload the sampler again, also after Ctrl-C; otherwise the next loadrt fails.
cleanup() {
  halcmd delf sampler.0 servo-thread || true
  halcmd unload sampler || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
halcmd addf sampler.0 servo-thread
halcmd net "$j-pos-cmd"    sampler.0.pin.0
halcmd net "$j-pos-fb"     sampler.0.pin.1
halcmd net "$j-ferr-drive" sampler.0.pin.2
halcmd net "$j-vel-rpm"    sampler.0.pin.3
halcmd net "$j-torque-pct" sampler.0.pin.4
echo "sample pos_cmd pos_fb ferr_drive vel_rpm torque_pct" > "$out"
halsampler -c 0 -n "$n" -t >> "$out" || true
echo "written $out"
