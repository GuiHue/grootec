#!/bin/bash
# Start grootec.ini with Probe Basic against the simulated EtherCAT bus (lcec_sim.c).
# For a development computer only. See README.md.
#   sim/run.sh [directory for the working copy, default a new one in /tmp]
#   LASER=1     laser tool sensor released, at the position lcec_sim.c simulates (for test_laser.py)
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

if [ "${LASER:-0}" = 1 ]; then
    sed -i -E '/^\[LASER\]/,/^\[MTC_POS\]/{s/^RELEASED .*/RELEASED = 1/;s/^X .*/X = 336/;s/^Y .*/Y = 600.6/;s/^Z .*/Z = -119.2/;s/^X_CLEAR .*/X_CLEAR = 200/}' grootec.ini
    scripts/laser-parameters.py linuxcnc.var
fi
if [ "${HEADLESS:-0}" = 1 ]; then
    printf '#!/bin/sh\nhalcmd -i grootec.ini -f lib/pendant_whb.hal\nexec sleep infinity\n' > sim/no-display
    chmod +x sim/no-display
    sed -i -E -e "s#^DISPLAY = .*#DISPLAY = $work/sim/no-display#" -e '/^POSTGUI_HALFILE/d' grootec.ini
fi

echo "working copy: $work"
exec linuxcnc grootec.ini
