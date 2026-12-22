#!/bin/sh
# Record BOTH gantry drives (Y1 + Y2) in the same servo cycles while LinuxCNC (tune-y.ini) is running.
#   ./capture-gantry.sh [seconds] [label]   -> capture-gantry-<label>-<time>.csv   (1 sample per ms)
# Start it, then run nc/tune_y_gantry.ngc. Ctrl-C ends the recording early and still cleans up.
# Put the parameter set in the label, e.g.  ./capture-gantry.sh 200 lvl19-p2089-30
# Then: ./analyze_gantry.py <file>
set -eu
sec="${1:-200}"; label="${2:-run}"
out="capture-gantry-$label-$(date +%Y%m%d-%H%M%S).csv"
sigs="y1-pos-cmd y1-pos-fb y1-ferr-drive y1-vel-rpm y1-torque-pct y2-pos-cmd y2-pos-fb y2-ferr-drive y2-vel-rpm y2-torque-pct"

if halcmd show comp 2>/dev/null | grep -qw sampler; then
    echo "sampler is already loaded (another capture running?)" >&2; exit 1
fi
cleanup() {
    trap - EXIT INT TERM
    halcmd delf sampler.0 servo-thread 2>/dev/null || true
    halcmd unloadrt sampler 2>/dev/null || true
}
trap cleanup EXIT
trap : INT TERM      # Ctrl-C stops halsampler only; the script carries on to cleanup

halcmd loadrt sampler depth=20000 cfg=ffffffffff
i=0
for s in $sigs; do halcmd net "$s" "sampler.0.pin.$i"; i=$((i + 1)); done
echo "sample $(echo "$sigs" | tr - _)" > "$out"
halcmd addf sampler.0 servo-thread
echo "recording ${sec} s to $out - start nc/tune_y_gantry.ngc now (Ctrl-C to stop early)"
halsampler -c 0 -n $((sec * 1000)) -t >> "$out" || true
over=$(halcmd getp sampler.0.overruns 2>/dev/null || echo 0)
[ "$over" = 0 ] || echo "WARNING: $over samples lost"
echo "written $out ($(($(wc -l < "$out") - 1)) samples)"
