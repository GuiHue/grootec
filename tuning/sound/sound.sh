#!/bin/bash
# Record the sound of an axis with the USB microphone on the mill's computer.
#   sound/sound.sh mic [--volume 60] [--place "Z motor, 10 cm"] [--card NAME]   once: choose and set up the microphone
#   sound/sound.sh test [seconds]                                               how loud is it? Keeps nothing
#   sound/sound.sh run sound_x|sound_y|sound_z|sound_a|sound_z_<name> [--note "after ..."]
#                                                                               then start nc/<program>.ngc in LinuxCNC. Records, evaluates, sends to toolcrib
#   sound/sound.sh send                                                         send again what toolcrib doesn't have yet
#   sound/sound.sh list                                                         all recordings with their tones
#   sound/sound.sh off                                                          no sound any more beside the tuning recordings
# After "mic" record.sh also records the sound beside every other program, so every tuning round has its sound.
# This script starts no movement. The programs come from sound/make_nc.py.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
conf="${SOUND_CONFIG:-$HOME/.config/groot/sound.conf}"
die() { echo "$*" >&2; exit 1; }
get() { sed -n "s/^$1=//p" "$conf" 2>/dev/null | head -1; }

controls() {        # sets the volume, no automatic gain: otherwise two recordings can't be compared
    local card=$1 volume=$2 name
    command -v amixer >/dev/null || { echo "amixer is missing (package alsa-utils), volume not set" >&2; return 0; }
    { amixer -c "$card" scontrols 2>/dev/null || true; } | sed -n "s/^Simple mixer control '\(.*\)',[0-9]*$/\1/p" | while IFS= read -r name; do
        case "$name" in
            *[Aa]uto*[Gg]ain*|*AGC*) amixer -q -c "$card" sset "$name" off 2>/dev/null || true ;;
            *) if amixer -c "$card" sget "$name" 2>/dev/null | grep -q 'cvolume\|Capture [0-9]'; then
                   amixer -q -c "$card" sset "$name" capture "$volume%" cap 2>/dev/null || amixer -q -c "$card" sset "$name" "$volume%" 2>/dev/null || true
               fi ;;
        esac
    done
}

record() {          # record <file> <seconds>
    arecord -q -D "$(get device)" -f S16_LE -r "$(get rate)" -c "$(get channels)" -d "$2" "$1"
}

cmd=${1:-}; [ $# -gt 0 ] && shift
case "$cmd" in
mic)
    volume=60; place=""; card=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --volume) volume=${2:?}; shift 2 ;; --place) place=${2:?}; shift 2 ;; --card) card=${2:?}; shift 2 ;;
            *) die "unknown: $1" ;;
        esac
    done
    [[ $volume =~ ^[0-9]+$ ]] && [ "$volume" -ge 1 ] && [ "$volume" -le 100 ] || die "--volume: 1 to 100"
    command -v arecord >/dev/null || die "arecord is missing. Once: sudo apt install alsa-utils"
    if [ -z "$card" ]; then
        found=()
        for d in /proc/asound/card[0-9]*; do
            [ -e "$d/usbid" ] && ls "$d"/pcm*c >/dev/null 2>&1 && found+=("$(cat "$d/id")")
        done
        [ ${#found[@]} -gt 0 ] || die "No USB microphone found. arecord -l shows:
$(LC_ALL=C arecord -l 2>&1)"
        [ ${#found[@]} -eq 1 ] || die "More than one: ${found[*]}. Choose with --card NAME"
        card=${found[0]}
    fi
    device="hw:CARD=$card,DEV=0"
    hw=$(LC_ALL=C arecord -D "$device" --dump-hw-params -d 1 /dev/null 2>&1 || true)
    grep -q '^RATE' <<<"$hw" || die "The microphone doesn't answer:
$hw"
    grep '^FORMAT' <<<"$hw" | grep -q S16_LE || device="plughw:CARD=$card,DEV=0"       # e.g. 24 bit only: ALSA converts
    top=$(sed -n 's/^RATE: //p' <<<"$hw" | tr -d '[]()' | awk '{ print $NF }')
    low=$(sed -n 's/^RATE: //p' <<<"$hw" | tr -d '[]()' | awk '{ print $1 }')
    rate=48000
    if [ "$top" -lt 48000 ]; then rate=44100; fi
    [ "$top" -ge 44100 ] || die "This microphone only records up to $top Hz, so nothing above $((top / 2)) Hz. It needs at least 44100."
    [ "$low" -le "$rate" ] || device="plughw:CARD=$card,DEV=0"
    channels=$(sed -n 's/^CHANNELS: //p' <<<"$hw" | tr -d '[]()' | awk '{ print $1 }')
    controls "$card" "$volume"
    mkdir -p "$(dirname "$conf")"
    printf 'card=%s\ndevice=%s\nrate=%s\nchannels=%s\nvolume=%s\nplace=%s\n' "$card" "$device" "$rate" "$channels" "$volume" "$place" > "$conf"
    echo "Microphone $card, $rate Hz, $channels channel(s), volume $volume %. Stored in $conf"
    echo "Leave volume and place as they are from now on, otherwise recordings can't be compared. Next: sound/sound.sh test" ;;

test)
    [ -n "$(get device)" ] || die "No microphone set up. First: sound/sound.sh mic"
    controls "$(get card)" "$(get volume)"
    tmp=$(mktemp --suffix=.wav); trap 'rm -f "$tmp"' EXIT
    echo "Recording ${1:-5} s ..."
    record "$tmp" "${1:-5}" || die "The microphone doesn't record. Is another program using it?"
    python3 - "$tmp" <<'P'
import sys, wave
import numpy as np
with wave.open(sys.argv[1]) as w:
    x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
if not len(x) or np.abs(x).max() < 0.0005:
    sys.exit("It hears nothing. Is it muted, or the volume 0?")
top = 20 * np.log10(np.abs(x).max())
print(f"loudest {top:.0f} dB, average {10 * np.log10(np.square(x).mean()):.0f} dB")
print("Too loud: lower --volume" if top > -1 else "Good, if the axis was moving fast. Otherwise test again while it moves: loudest should be between -20 and -6 dB")
P
    ;;

run)
    prog=${1:-}; [ -n "$prog" ] && shift || die "which program? sound_x, sound_y, sound_z, sound_a or one of your own from sound/make_nc.py"
    note=""
    if [ "${1:-}" = --note ]; then note=${2:?}; shift 2; fi
    [ $# -eq 0 ] || die "unknown: $1"
    case "$prog" in sound_[xyza]|sound_[xyza]_*) ;; *) die "only programs sound_...: the others are recorded by record.sh, with sound" ;; esac
    [ -n "$(get device)" ] || die "No microphone set up. First: sound/sound.sh mic"
    cd "$here"
    python3 sound/make_nc.py check "nc/$prog.ngc" || die "nc/$prog.ngc is not as sound/make_nc.py wrote it. Make it again."
    SOUND_NOTE="$note" exec ./record.sh "$prog" ;;

send)
    cd "$here"; n=0
    for f in rec-*.sound.json; do
        base=${f%.sound.json}
        if [ ! -e "$f" ] || [ -e "$base.sound.sent" ]; then continue; fi
        n=$((n + 1)); echo "$base"; python3 sound/analyze_sound.py "$base.csv" --only-send
    done
    [ $n -gt 0 ] || echo "nothing to send" ;;

list)
    cd "$here"
    python3 - <<'P'
import json
from pathlib import Path
for f in sorted(Path(".").glob("rec-*.sound.json"), key=lambda p: p.stat().st_mtime):
    d = json.loads(f.read_text())
    tones = [f"{t['axis'].upper()} {t['hz']} Hz ({t['kind']})" for t in d["tones"] if t["kind"] != "still"][:4]
    print(d["at"][:16].replace("T", " "), d["program"], d["label"], d.get("note", ""), "|", ", ".join(tones) or "no tones", "" if Path(str(f).replace(".sound.json", ".sound.sent")).exists() else "| not sent")
P
    ;;

off) rm -f "$conf"; echo "Microphone removed from the setup. Recordings go on without sound." ;;

*) sed -n '2,/^set /p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
esac
