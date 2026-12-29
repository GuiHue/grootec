#!/bin/sh
# Record X, Y1 and Y2 while one of the guided tuning programs runs (LinuxCNC started with ./run-xy.sh), or Z or A alone (./run-z.sh, ./run-a.sh).
#   ./record.sh x|y|xy|validate|x_large|y_large|z|z_large|a|a_large|play|travel_x|travel_y|grid_x|grid_y [label]   -> rec-<program>-<label>-<time>.csv   (1 row per servo cycle = 1 ms)
# (play = nc/check_play.ngc, started by check/play.py; travel_x, travel_y = nc/check_travel_*.ngc, started by check/travel.py; grid_x, grid_y = nc/check_grid_*.ngc, started by check/grid.py)
# Start it FIRST, then run nc/guide_<program>.ngc in LinuxCNC at 100 % feed override. It stops by itself when the
# program ends. Ctrl-C ends it early and still cleans up. It only adds the HAL component "sampler", nothing else.
set -eu
usage="usage: $0 x|y|xy|validate|x_large|y_large|z|z_large|a|a_large|play|travel_x|travel_y|grid_x|grid_y [label]"
prog="${1:-}"; label="${2:-run}"
wait_s=900      # the program must start within this time ...
run_s=1200      # ... and be finished within this time (at 100 % the longest, grid_y, takes 13 minutes)

die() { echo "$*" >&2; exit 1; }
case "$prog" in
    x) num=1 ;; y) num=2 ;; xy) num=3 ;; validate) num=4 ;; x_large) num=5 ;; y_large) num=6 ;; z) num=7 ;; z_large) num=8 ;; a) num=9 ;; a_large) num=10 ;; play) num=20 ;; travel_x) num=21 ;; travel_y) num=22 ;; grid_x) num=23 ;; grid_y) num=24 ;;
    *) die "unknown program '$prog' - $usage" ;;
esac
case "$prog" in
    z*) run=z; joints=z; cfg=ffffffff ;;
    a*) run=a; joints=a; cfg=ffffffff ;;
    *) run=xy; joints="x y1 y2"; cfg=ffffffffffffffffff ;;
esac
case "$label" in *[!A-Za-z0-9._-]*|'') die "label: only letters, digits, dot, _ and - ($usage)" ;; esac
from=$PWD
case "$prog" in play|travel_*|grid_*) file="check_$prog.ngc" ;; *) file="guide_$prog.ngc" ;; esac
cd "$(dirname "$0")"
here=$PWD
if [ "$from" = "$here" ]; then dir=""; else dir="$here/"; fi

# --- is the right config running? -----------------------------------------------------------------------------------
getp() { halcmd getp "$1" 2>/dev/null; }
above1() { awk -v v="$1" 'BEGIN { exit !(v + 0 > 1) }'; }
num() { awk -v v="${1:-0}" 'BEGIN { printf "%d", v + 0.5 }'; }

command -v halsampler >/dev/null || die "halsampler not found - run this on the LinuxCNC computer"
getp motion.analog-out-00 >/dev/null || die "LinuxCNC is not running. Start it with ./run-$run.sh"
sigs=""
for j in $joints; do
    for s in pos-cmd pos-fb ferr-drive vel-rpm torque-pct; do sigs="$sigs $j-$s"; done
done
for s in $sigs; do   # halcmd net silently creates a signal that doesn't exist: that would record only zeros
    halcmd gets "$s" >/dev/null 2>&1 || die "HAL signal $s is missing. Start LinuxCNC with ./run-$run.sh (tune-$run.ini)"
done
# all tune-*.ini share the same HAL; the pinned axes have a soft limit of 0.001
if [ "$run" = z ]; then      # Z moves downwards from 0
    low=$(getp ini.z.min_limit || echo 0)
    above1 "${low#-}" || die "Z is pinned in the running config. Start LinuxCNC with ./run-z.sh (tune-z.ini)"
elif [ "$run" = a ]; then
    above1 "$(getp ini.a.max_limit || echo 0)" || die "A is pinned in the running config. Start LinuxCNC with ./run-a.sh (tune-a.ini)"
else
    for a in x y; do
        above1 "$(getp ini.$a.max_limit || echo 0)" ||
            die "axis $a is pinned in the running config. Start LinuxCNC with ./run-xy.sh (tune-xy.ini)"
    done
fi
[ "$(getp halui.program.is-idle)" = TRUE ] || die "a program is already running. Start record.sh first, then the program."
if halcmd show comp 2>/dev/null | grep -qw sampler; then
    echo "sampler is already loaded: another recording is running, or one was killed. To clear it:" >&2
    echo "  halcmd delf sampler.0 servo-thread; halcmd unloadrt sampler" >&2
    exit 1
fi

# --- are the right values in the drives? (read only, over EtherCAT) ---------------------------------------------------
values=$(mktemp)
rc=0; python3 guide/tune.py read --check --save "$values" || rc=$?
case $rc in
    0) ;;
    3) rm -f "$values"; die "No recording: the drives don't hold the values of the ledger, or Y1 and Y2 differ. MACHINE OFF first." ;;
    *) echo "WARNING: drive values not checked (see above). Make sure that Y1 and Y2 are identical." >&2 ;;
esac

# --- recording ------------------------------------------------------------------------------------------------------
pid=""; tmpsigs=""
cleanup() {
    trap - EXIT
    trap '' INT TERM HUP
    if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    halcmd delf sampler.0 servo-thread 2>/dev/null || true
    halcmd unloadrt sampler 2>/dev/null || true
    for s in $tmpsigs; do halcmd delsig "$s" 2>/dev/null || true; done
}
stopped=""
trap cleanup EXIT
trap 'stopped="interrupted"' INT TERM HUP

halcmd loadrt sampler depth=20000 cfg=$cfg
# prog, version and segment come from motion.analog-out pins. Use the signal on the pin if there is one,
# otherwise add one that is deleted again at the end.
i=0
for p in 01:prog 02:ver 00:seg; do
    pin="motion.analog-out-${p%%:*}"; new="guide-${p##*:}"
    sig=$(halcmd -s show pin "$pin" | awk -v p="$pin" '{ for (k = 1; k < NF; k++) if ($k == p && $(k+1) == "==>") print $(k+2) }')
    if [ -z "$sig" ] || [ "$sig" = "$new" ]; then     # "$new" already there: left over from a killed record.sh
        tmpsigs="$tmpsigs $new"
        halcmd net "$new" "$pin" "sampler.0.pin.$i"
    else
        halcmd net "$sig" "sampler.0.pin.$i"
    fi
    i=$((i + 1))
done
for s in $sigs; do halcmd net "$s" "sampler.0.pin.$i"; i=$((i + 1)); done

out="rec-$prog-$label-$(date +%Y%m%d-%H%M%S).csv"
[ -s "$values" ] && cp "$values" "${out%.csv}.params.json"
rm -f "$values"
echo "sample prog ver seg$(echo "$sigs" | tr - _)" > "$out"
halcmd addf sampler.0 servo-thread
halsampler -c 0 -t >> "$out" &
pid=$!
echo "recording to $dir$out"
echo ">>> now run nc/$file in LinuxCNC, feed override 100 % (Ctrl-C here to give up)"

started=""; other=0; t0=$(date +%s)
while [ -z "$stopped" ]; do
    sleep 0.2 || true
    kill -0 "$pid" 2>/dev/null || { [ -n "$stopped" ] || stopped="halsampler ended unexpectedly"; break; }
    now=$(date +%s)
    # order matters: read idle before prog, so that a program that ends in between counts as finished
    idle=$(getp halui.program.is-idle) || { stopped="LinuxCNC was closed"; break; }
    p=$(num "$(getp motion.analog-out-01)")
    if [ -z "$started" ]; then
        if [ "$idle" = FALSE ] && [ "$p" != "$num" ]; then
            # an aborted program leaves its old number on the pin, so give the new one time to set its own
            other=$((other + 1))
            [ "$other" -lt 15 ] || stopped="the running program isn't $file"
        elif [ "$idle" = FALSE ]; then
            started=1; t0=$now
            echo "program is running ..."
            awk -v v="$(getp halui.feed-override.value || echo 1)" 'BEGIN { exit !(v < 0.999 || v > 1.001) }' &&
                echo "WARNING: feed override is not 100 %. This recording can't be evaluated." >&2
        elif [ $((now - t0)) -gt "$wait_s" ]; then stopped="no program started within $wait_s s"
        fi
    elif [ "$p" = 0 ]; then break                                       # the program's last lines
    elif [ "$idle" = TRUE ]; then stopped="the program was aborted"
    elif [ $((now - t0)) -gt "$run_s" ]; then stopped="time limit of $run_s s reached"
    fi
done
over=$(getp sampler.0.overruns || echo 0)
cleanup
lost=$(grep -c overrun "$out" || true)

# An aborted earlier program leaves its number and segment on the pins until the new program sets them.
# Drop those rows (and the waiting time) so that they can't be taken for a measurement.
if [ -z "$stopped" ]; then
    awk -v n="$num" 'NR == 1 || ok || ($2 == n && $4 == 0) { if (NR > 1) ok = 1; print }' "$out" > "$out.tmp"
    mv "$out.tmp" "$out"
fi

# --- result ---------------------------------------------------------------------------------------------------------
echo "written $dir$out ($(($(wc -l < "$out") - 1)) rows)"
[ -z "$stopped" ] || die "NOT USABLE: $stopped. Delete the file and record again."
[ "$over" = 0 ] && [ "$lost" = 0 ] || die "NOT USABLE: samples were lost (overrun $over). Delete the file and record again."
echo "Did you hear whistling or humming? Next command:"
echo "  ${dir}guide/tune.py add $dir$out --noise yes|no"
