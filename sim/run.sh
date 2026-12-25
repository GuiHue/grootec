#!/bin/bash
# Start grootec.ini with Probe Basic against the simulated EtherCAT bus (lcec_sim.c).
# For a development computer only. See README.md.
#   sim/run.sh [directory for the working copy, default a new one in /tmp]
#   LASER=1     laser tool sensor released, at the position lcec_sim.c simulates (for test_laser.py): beam along Y,
#               a tool rack beside it. LASER=2: beam along X, no rack
#   HEADLESS=1  without Probe Basic, for a computer without a screen. The pendant part of the
#               stop chain is loaded, the pages are not
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"

# The real bus or the real driver present: this is the mill. Do not start there.
if [ -e /dev/EtherCAT0 ] || [ -e /usr/lib/linuxcnc/modules/lcec.so ]; then
    echo "This computer has the real EtherCAT driver. The simulation does not run on the mill." >&2
    exit 1
fi

work="${1:-$(mktemp -d /tmp/groot-sim.XXXXXX)}"
mkdir -p "$work"
# Work on a copy: LinuxCNC writes linuxcnc.var, position.txt and tool.tbl.
tar -C "$repo" --exclude=.git --exclude=tuning -cf - . | tar -C "$work" -xf -
cd "$work"

halcompile --install sim/lcec_sim.c >/dev/null
for comp in components/*.comp; do halcompile --install "$comp" >/dev/null; done

# Swap the driver for the simulation and leave out what needs USB or the bus.
sed -i -E \
    -e 's/^loadrt[[:space:]]+lcec[[:space:]]*$/loadrt lcec_sim/' \
    -e '/^loadusr.*lcec_conf/d' lib/realtimecomponents.hal
sed -i -E 's#^PROGRAM_PREFIX = .*#PROGRAM_PREFIX = ./#' grootec.ini

if [ "${LASER:-0}" != 0 ]; then
    set_laser() { sed -i -E "/^\\[LASER\\]/,/^\\[MTC_POS\\]/s/^$1 .*/$1 = $2/" grootec.ini; }
    set_laser RELEASED 1
    set_laser Z -119.2
    if [ "$LASER" = 1 ]; then # the 0.6 and 0.8 mm: the INI only knows the rough position
        set_laser X 500.6; set_laser Y 1150; set_laser ENTRY_SIDE 1; set_laser LANE_Y 990
        set_laser SPACE_MIN 440; set_laser SPACE_MAX 600
    else
        set_laser BEAM_ALONG_Y 0; set_laser X 336; set_laser Y 600.6; set_laser ENTRY_SIDE -1; set_laser LANE_Y 500
        set_laser SPACE_MIN 540; set_laser SPACE_MAX 660
    fi
    scripts/laser-parameters.py linuxcnc.var
fi
if [ "${HEADLESS:-0}" = 1 ]; then
    printf '#!/bin/sh\nhalcmd -i grootec.ini -f lib/pendant_whb.hal\nexec sleep infinity\n' > sim/no-display
    chmod +x sim/no-display
    sed -i -E -e "s#^DISPLAY = .*#DISPLAY = $work/sim/no-display#" -e '/^POSTGUI_HALFILE/d' grootec.ini
fi

echo "working copy: $work"
exec linuxcnc grootec.ini
