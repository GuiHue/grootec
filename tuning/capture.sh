#!/bin/sh
# Record servo data of one drive while LinuxCNC (tune-*.ini) is running.
#   ./capture.sh x [samples]      -> capture-x-<time>.csv   (1 sample per servo cycle = 1 ms)
# Columns: sample, pos-cmd, pos-fb, following-error (drive 0x60F4), velocity rpm, torque %
# Start it, then run the test move (nc/tune_<axis>.ngc). It stops after <samples> samples;
# Ctrl-C ends the recording early and still cleans up.
set -eu
usage="usage: $0 x|y1|y2|z|a [samples]"
j="${1:-}"; n="${2:-10000}"
# halcmd net silently creates a signal that doesn't exist, so a typo would record only zeros
case "$j" in x|y1|y2|z|a) ;; *) echo "unknown axis '$j' - $usage" >&2; exit 1 ;; esac
case "$n" in ''|*[!0-9]*) echo "samples must be a number - $usage" >&2; exit 1 ;; esac
out="capture-$j-$(date +%H%M%S).csv"

if halcmd show comp 2>/dev/null | grep -qw sampler; then
    echo "sampler is already loaded: another capture is running, or one was interrupted. To clear it:" >&2
    echo "  halcmd delf sampler.0 servo-thread; halcmd unloadrt sampler" >&2
    exit 1
fi
cleanup() {
    trap - EXIT INT TERM
    halcmd delf sampler.0 servo-thread 2>/dev/null || true
    halcmd unloadrt sampler 2>/dev/null || true
}
trap cleanup EXIT
trap : INT TERM      # Ctrl-C stops halsampler only; the script carries on to cleanup

halcmd loadrt sampler depth=20000 cfg=fffff
i=0
for s in pos-cmd pos-fb ferr-drive vel-rpm torque-pct; do
    halcmd net "$j-$s" "sampler.0.pin.$i"; i=$((i + 1))
done
echo "sample pos_cmd pos_fb ferr_drive vel_rpm torque_pct" > "$out"
halcmd addf sampler.0 servo-thread
echo "recording $n samples ($((n / 1000)) s) to $out - start the test move now"
halsampler -c 0 -n "$n" -t >> "$out" || true
echo "written $out ($(($(wc -l < "$out") - 1)) samples)"
