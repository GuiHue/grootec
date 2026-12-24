#!/bin/bash
# Start grootec.ini with Probe Basic against the simulated EtherCAT bus (lcec_sim.c).
# For a development computer only. See README.md.
#   sim/run.sh [directory for the working copy, default a new one in /tmp]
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
for comp in components/groot_error.comp components/mql.comp; do halcompile --install "$comp" >/dev/null; done

# Swap the driver for the simulation and leave out what needs USB or the bus.
sed -i -E \
    -e 's/^loadrt[[:space:]]+lcec[[:space:]]*$/loadrt lcec_sim/' \
    -e '/^loadusr.*lcec_conf/d' lib/realtimecomponents.hal
sed -i -E 's#^PROGRAM_PREFIX = .*#PROGRAM_PREFIX = ./#' grootec.ini

echo "working copy: $work"
exec linuxcnc grootec.ini
