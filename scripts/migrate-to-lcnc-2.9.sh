#!/usr/bin/env bash
# =====================================================================================
#  groot EtherCAT mill - bring the controller to the current STABLE stack:
#  LinuxCNC 2.9.x (2.9.10 as of Dec 2026) + current Probe Basic + current IgH EtherCAT
#  master / linuxcnc-ethercat
#
#  Run from a checkout of this repository on the machine controller:
#
#      sudo ./scripts/migrate-to-lcnc-2.9.sh --dry-run      # show what would happen
#      sudo ./scripts/migrate-to-lcnc-2.9.sh                # do it (asks before each phase)
#
#  Options
#      --config-dir DIR      LinuxCNC config to migrate (default: the repository this script is in)
#      --user NAME           desktop user that runs LinuxCNC (default: $SUDO_USER)
#      --skip-linuxcnc | --skip-ethercat | --skip-probe-basic | --skip-config
#      --lcec-from-source    build linuxcnc-ethercat from its latest release tag against the
#                            installed LinuxCNC instead of using the apt package
#      --remove-pip-installs remove pip/dev installs of qtpyvcp / probe_basic that shadow the apt packages
#      --yes                 do not ask for confirmation between phases
#      --dry-run             print the commands, change nothing
#
#  What it does (each phase asks first unless --yes):
#      0. pre-flight checks (Debian release, RT kernel, LinuxCNC not running, network, tool table)
#      1. backup of apt sources, EtherCAT config, the LinuxCNC config and package state
#      2. LinuxCNC 2.9.x from linuxcnc.org incl. -dev (needed for halcompile)
#      3. EtherCAT master + linuxcnc-ethercat from the linuxcnc-ethercat apt repository,
#         keeping /etc/ethercat.conf
#      4. QtPyVCP + Probe Basic from the official repository.qtpyvcp.com apt repository
#      5. config: stdglue.py from the installed LinuxCNC, compile + install groot_error.comp,
#         permissions of m_codes/, sanity checks
#      6. smoke test: EtherCAT bus, HAL components load
#
#  Everything is logged to /var/log/grootec-migration-<timestamp>.log
#  Rollback: see the "Rollback" section of docs/MIGRATION-2.9-REPORT.md and the backup dir printed below.
# =====================================================================================
set -Eeuo pipefail

# ------------------------------------------------------------------ defaults
LCNC_MIN_VERSION="2.9.10"     # oldest acceptable linuxcnc-uspace version
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RUN_USER="${SUDO_USER:-}"
DO_LCNC=1; DO_EC=1; DO_PB=1; DO_CFG=1
LCEC_FROM_SOURCE=0
REMOVE_PIP=0
ASSUME_YES=0
DRY_RUN=0
EXPECTED_EC_SLAVES=16          # must match lib/ethercat-conf.xml and groot-error.ec-slaves in lib/estop.hal

# Package sources (verified Dec 2026, see report for references)
LCNC_ORG_INSTALLER_URL="https://www.linuxcnc.org/linuxcnc-install.sh"
LCEC_APT_URL="https://linuxcnc-ethercat.github.io/apt/"
LCEC_APT_KEY_URL="https://linuxcnc-ethercat.github.io/apt/linuxcnc-ethercat-apt.gpg"
LCEC_GIT_URL="https://github.com/linuxcnc-ethercat/linuxcnc-ethercat.git"
QTPYVCP_REPO_INSTALLER="https://repository.qtpyvcp.com/install.sh"

TS="$(date +%Y%m%d-%H%M%S)"
LOG="/var/log/grootec-migration-$TS.log"

# ------------------------------------------------------------------ helpers
c_red=$'\e[31m'; c_grn=$'\e[32m'; c_yel=$'\e[33m'; c_bld=$'\e[1m'; c_off=$'\e[0m'
log()  { echo "${c_bld}==>${c_off} $*"; }
ok()   { echo "${c_grn}  ok${c_off} $*"; }
warn() { echo "${c_yel}WARN${c_off} $*"; WARNINGS+=("$*"); }
die()  { echo "${c_red}FAIL${c_off} $*" >&2; exit 1; }
WARNINGS=()

run() {          # run a command (or just print it with --dry-run)
    if (( DRY_RUN )); then echo "  [dry-run] $*"; else echo "  \$ $*"; "$@"; fi
}
run_sh() {       # same for a shell snippet
    if (( DRY_RUN )); then echo "  [dry-run] $1"; else echo "  \$ $1"; bash -c "$1"; fi
}
as_user() {      # run a command as the LinuxCNC user (with a login-ish environment)
    if (( DRY_RUN )); then echo "  [dry-run as $RUN_USER] $*"; else sudo -u "$RUN_USER" -H "$@"; fi
}
confirm() {
    (( ASSUME_YES || DRY_RUN )) && return 0
    local a; read -r -p "${c_bld}?${c_off} $* [y/N] " a
    [[ "$a" == [yY]* ]]
}
apt_install() {  # keep existing conffiles (e.g. /etc/ethercat.conf) on upgrade
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y \
        -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"
}
pkg_version() { dpkg-query -W -f='${Version}' "$1" 2>/dev/null || true; }
fetch() {        # fetch URL to file, fail loudly
    if (( DRY_RUN )); then echo "  [dry-run] download $1 -> $2"; : > "$2"; return 0; fi
    curl -fsSL --retry 3 --connect-timeout 15 -o "$2" "$1" || die "download failed: $1"
}
trap 'echo "${c_red}Aborted at line $LINENO (exit $?). Log: $LOG${c_off}" >&2' ERR

# ------------------------------------------------------------------ args
while (( $# )); do
    case "$1" in
        --config-dir)          CONFIG_DIR="$(cd "${2:?}" && pwd)"; shift ;;
        --user)                RUN_USER="${2:?}"; shift ;;
        --skip-linuxcnc)       DO_LCNC=0 ;;
        --skip-ethercat)       DO_EC=0 ;;
        --skip-probe-basic)    DO_PB=0 ;;
        --skip-config)         DO_CFG=0 ;;
        --lcec-from-source)    LCEC_FROM_SOURCE=1 ;;
        --remove-pip-installs) REMOVE_PIP=1 ;;
        --yes|-y)              ASSUME_YES=1 ;;
        --dry-run|-n)          DRY_RUN=1 ;;
        -h|--help)             sed -n '2,40p' "$0"; exit 0 ;;
        *) die "unknown option $1 (see --help)" ;;
    esac
    shift
done
ver_ge() { dpkg --compare-versions "$1" ge "$2"; }   # ver_ge A B: A >= B (Debian version rules)

# log everything (not in dry-run, which may run without root)
if (( ! DRY_RUN )); then
    [[ $EUID -eq 0 ]] || die "run with sudo (or use --dry-run)"
    exec > >(tee -a "$LOG") 2>&1
fi
[[ -n "$RUN_USER" && "$RUN_USER" != "root" ]] || die "cannot tell which user runs LinuxCNC - pass --user NAME"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
[[ -d "$RUN_HOME" ]] || die "home of $RUN_USER not found"
INI="$(ls "$CONFIG_DIR"/*.ini 2>/dev/null | head -1)"
[[ -f "$INI" ]] || die "no .ini in $CONFIG_DIR"
BACKUP_DIR="$RUN_HOME/grootec-migration-backup-$TS"

log "groot migration -> LinuxCNC 2.9 (>= $LCNC_MIN_VERSION) | config: $CONFIG_DIR | user: $RUN_USER | dry-run: $DRY_RUN"

# =====================================================================================
# 0. PRE-FLIGHT
# =====================================================================================
log "Phase 0: pre-flight checks"
. /etc/os-release
CODENAME="${VERSION_CODENAME:-unknown}"
ARCH="$(dpkg --print-architecture)"
case "$CODENAME" in
    bookworm|trixie) ok "Debian $CODENAME ($ARCH)";;
    *) die "unsupported release '$CODENAME' (bookworm or trixie needed)";;
esac
[[ "$ARCH" == amd64 || "$ARCH" == arm64 ]] || die "unsupported architecture $ARCH"

if grep -q 'PREEMPT_RT' <<< "$(uname -v)"; then ok "PREEMPT_RT kernel $(uname -r)"
else warn "running kernel $(uname -r) is not PREEMPT_RT - EtherCAT DC sync will not be reliable"; fi

if [[ ! -d "/lib/modules/$(uname -r)/build" ]]; then
    warn "kernel headers for $(uname -r) missing - will install linux-headers-$(uname -r) (needed by the ethercat DKMS module)"
fi
if [[ -f /var/run/reboot-required ]]; then
    die "a reboot is pending (new kernel?). Reboot first, otherwise the ethercat DKMS module is built for the wrong kernel."
fi

if pgrep -x milltask >/dev/null || pgrep -x rtapi_app >/dev/null || pgrep -f 'linuxcnc .*\.ini' >/dev/null; then
    die "LinuxCNC is running - close it first"
fi
ok "LinuxCNC not running"

curl -fsS --connect-timeout 10 -o /dev/null https://deb.debian.org/ || die "no internet connection"
ok "network"

# tool table: with duplicate tool numbers LinuxCNC only ever uses the first line of each
TT="$CONFIG_DIR/$(sed -n 's/^\s*TOOL_TABLE\s*=\s*//p' "$INI" | head -1)"
if [[ -f "$TT" ]]; then
    dups="$(awk '/^[ \t]*T[0-9]+/{print $1}' "$TT" | sort | uniq -d | tr '\n' ' ')"
    if [[ -n "$dups" ]]; then
        warn "duplicate tool numbers in $(basename "$TT"): $dups- LinuxCNC uses only the FIRST line of each (offsets of the others are silently ignored). Fix before running the machine."
    else ok "tool table has no duplicate tool numbers"; fi
fi

# a LinuxCNC master/2.10 package or the buildbot source would have to be downgraded first
LCNC_NOW="$(pkg_version linuxcnc-uspace)"
if [[ -n "$LCNC_NOW" && "$LCNC_NOW" == *2.10* ]]; then
    die "linuxcnc-uspace $LCNC_NOW (2.10/master) is installed. This config targets 2.9. Remove it ('apt-get remove linuxcnc-uspace linuxcnc-uspace-dev') and the buildbot apt source, then re-run."
fi
if grep -rqs 'buildbot2\?\.highlab\.com\|master-uspace' /etc/apt/sources.list /etc/apt/sources.list.d/; then
    warn "a LinuxCNC buildbot/master apt source is configured - Phase 2 disables it so 2.9 packages are used"
fi

echo "  installed before migration:"
for p in linuxcnc-uspace linuxcnc-uspace-dev ethercat-master etherlabmaster linuxcnc-ethercat python3-qtpyvcp python3-probe-basic; do
    printf "    %-22s %s\n" "$p" "$(pkg_version $p || true)"
done

# EtherCAT master installed from source? (then apt packages would conflict)
EC_FROM_SOURCE=0
if command -v ethercat >/dev/null && ! dpkg -S "$(command -v ethercat)" >/dev/null 2>&1; then
    EC_FROM_SOURCE=1
    warn "EtherCAT master at $(command -v ethercat) is NOT from a package (source build). Phase 3 will stop unless you remove it first ('make uninstall' in its build dir) - two masters on one system do not work."
fi

# pip/dev installs of qtpyvcp / probe_basic shadow the apt packages
PIP_SHADOW=""
for mod in qtpyvcp probe_basic; do
    loc="$(sudo -u "$RUN_USER" -H python3 -c "import $mod,os;print(os.path.dirname($mod.__file__))" 2>/dev/null || true)"
    if [[ -n "$loc" && "$loc" != /usr/lib/python3/dist-packages/* ]]; then
        PIP_SHADOW+="$mod:$loc "
        warn "$mod is imported from $loc (pip/dev install). It would shadow the apt package. Use --remove-pip-installs or remove it by hand."
    fi
done

confirm "Pre-flight done. Continue with backup?" || exit 0

# =====================================================================================
# 1. BACKUP
# =====================================================================================
log "Phase 1: backup -> $BACKUP_DIR"
run mkdir -p "$BACKUP_DIR"
run tar -C / -czf "$BACKUP_DIR/etc-apt.tgz" etc/apt
for f in /etc/ethercat.conf /etc/sysconfig/ethercat /etc/default/ethercat /etc/udev/rules.d/99-ethercat.rules; do
    if [[ -e "$f" ]]; then run cp -a "$f" "$BACKUP_DIR/"; fi
done
run tar -C "$(dirname "$CONFIG_DIR")" -czf "$BACKUP_DIR/config-$(basename "$CONFIG_DIR").tgz" "$(basename "$CONFIG_DIR")"
run_sh "dpkg --get-selections > '$BACKUP_DIR/dpkg-selections.txt'"
run_sh "dpkg-query -W -f='\${Package} \${Version}\n' > '$BACKUP_DIR/package-versions.txt'"
if command -v ethercat >/dev/null; then run_sh "ethercat slaves -v > '$BACKUP_DIR/ethercat-slaves-before.txt' 2>&1 || true"; fi
run chown -R "$RUN_USER": "$BACKUP_DIR" 2>/dev/null || true
ok "backup written"

# remember the EtherCAT master settings so they survive a package that ships a new conffile
EC_CONF=/etc/ethercat.conf
EC_MASTER0_DEVICE=""; EC_DEVICE_MODULES=""
if [[ -f $EC_CONF ]]; then
    EC_MASTER0_DEVICE="$(sed -n 's/^MASTER0_DEVICE="\?\([^"]*\)"\?/\1/p' $EC_CONF | head -1)"
    EC_DEVICE_MODULES="$(sed -n 's/^DEVICE_MODULES="\?\([^"]*\)"\?/\1/p' $EC_CONF | head -1)"
    echo "  current EtherCAT master: MASTER0_DEVICE='$EC_MASTER0_DEVICE' DEVICE_MODULES='$EC_DEVICE_MODULES'"
fi

# =====================================================================================
# 2. LINUXCNC
# =====================================================================================
if (( DO_LCNC )) && confirm "Phase 2: install/update LinuxCNC 2.9 (stable)?"; then
    log "Phase 2: LinuxCNC 2.9"
    run mkdir -p "$BACKUP_DIR/apt-disabled"
    # buildbot (master/2.10) sources must not win over the stable 2.9 repository
    for f in /etc/apt/sources.list.d/*buildbot* /etc/apt/preferences.d/*buildbot*; do
        if [[ -e "$f" ]]; then run mv "$f" "$BACKUP_DIR/apt-disabled/"; fi
    done
    if ! grep -rqs 'linuxcnc.org' /etc/apt/sources.list /etc/apt/sources.list.d/; then
        # The 2.9 ISO already has 'deb https://www.linuxcnc.org/ <codename> base 2.9-uspace'.
        # Otherwise use the official installer, which adds that source and its key.
        log "no linuxcnc.org apt source found - running the official installer to add it"
        tmpinst="$(mktemp)"; fetch "$LCNC_ORG_INSTALLER_URL" "$tmpinst"
        echo "  $LCNC_ORG_INSTALLER_URL downloaded to $tmpinst ($(wc -l < "$tmpinst") lines) - review it if you like."
        confirm "Run the LinuxCNC installer now?" || die "stopped before LinuxCNC installer"
        run bash "$tmpinst"
    fi
    run apt-get update
    apt_install "linux-headers-$(uname -r)" build-essential git
    apt_install linuxcnc-uspace linuxcnc-uspace-dev
    LCNC_VER="$(pkg_version linuxcnc-uspace)"
    ok "linuxcnc-uspace $LCNC_VER"
    if (( ! DRY_RUN )); then
        [[ "$LCNC_VER" == *2.9.* ]] || die "expected LinuxCNC 2.9.x, got '$LCNC_VER' - check 'apt-cache policy linuxcnc-uspace'"
        # Debian trixie's own archive carries an older 2.9 (2.9.4); the linuxcnc.org build must win.
        ver_ge "${LCNC_VER#*:}" "$LCNC_MIN_VERSION" || warn "linuxcnc-uspace $LCNC_VER is older than $LCNC_MIN_VERSION - probably the Debian archive build. Check 'apt-cache policy linuxcnc-uspace' and install the linuxcnc.org version."
    fi
fi

# =====================================================================================
# 3. ETHERCAT MASTER + linuxcnc-ethercat
# =====================================================================================
if (( DO_EC )) && confirm "Phase 3: update EtherCAT master and linuxcnc-ethercat?"; then
    log "Phase 3: EtherCAT"
    (( EC_FROM_SOURCE )) && die "source-built EtherCAT master found (see pre-flight warning). Uninstall it, then re-run with --skip-linuxcnc."
    if systemctl is-active --quiet ethercat; then run systemctl stop ethercat; fi

    # old openSUSE (science:EtherLab) source from the 2.9 ISO: superseded by the linuxcnc-ethercat repo
    run mkdir -p "$BACKUP_DIR/apt-disabled"
    for f in /etc/apt/sources.list.d/ighvh.sources /etc/apt/sources.list.d/*EtherLab*; do
        if [[ -e "$f" ]]; then run mv "$f" "$BACKUP_DIR/apt-disabled/"; fi
    done
    fetch "$LCEC_APT_KEY_URL" /tmp/linuxcnc-ethercat-apt.gpg
    run install -m 0644 /tmp/linuxcnc-ethercat-apt.gpg /usr/share/keyrings/linuxcnc-ethercat-apt.gpg
    run_sh "echo 'deb [signed-by=/usr/share/keyrings/linuxcnc-ethercat-apt.gpg] $LCEC_APT_URL $CODENAME main' > /etc/apt/sources.list.d/linuxcnc-ethercat.list"
    run apt-get update
    apt_install "linux-headers-$(uname -r)" ethercat-master
    if (( LCEC_FROM_SOURCE )); then
        apt_install libexpat1-dev libfuse3-dev
        apt_install libethercat-dev || apt_install etherlabmaster-dev || warn "EtherCAT master dev headers not found as a package - the build will tell"
        if dpkg -s linuxcnc-ethercat >/dev/null 2>&1; then run apt-get remove -y linuxcnc-ethercat; fi
        LCEC_TAG="$(git ls-remote --tags --refs "$LCEC_GIT_URL" | awk -F/ '{print $3}' | sort -V | tail -1)"
        log "building linuxcnc-ethercat $LCEC_TAG from source"
        run rm -rf /usr/local/src/linuxcnc-ethercat
        run git clone --depth 1 --branch "$LCEC_TAG" "$LCEC_GIT_URL" /usr/local/src/linuxcnc-ethercat
        run make -C /usr/local/src/linuxcnc-ethercat
        run make -C /usr/local/src/linuxcnc-ethercat install
    else
        apt_install linuxcnc-ethercat
        v="$(pkg_version linuxcnc-ethercat)"
        ok "linuxcnc-ethercat $v"
        # The repo also ships a "+getset" build for LinuxCNC 2.10 (new HAL API). It does not load on 2.9.
        if [[ "$v" == *getset* && $DRY_RUN -eq 0 ]]; then
            warn "linuxcnc-ethercat '$v' is the 2.10 (+getset) build - it will not load on 2.9. Install the plain build ('apt-cache policy linuxcnc-ethercat') or re-run with --skip-linuxcnc --lcec-from-source."
        fi
    fi

    # keep the configured NIC / driver, even if the package replaced the conffile
    if [[ -n "$EC_MASTER0_DEVICE" && -f $EC_CONF ]]; then
        run sed -i "s|^#\?MASTER0_DEVICE=.*|MASTER0_DEVICE=\"$EC_MASTER0_DEVICE\"|" $EC_CONF
        run sed -i "s|^#\?DEVICE_MODULES=.*|DEVICE_MODULES=\"$EC_DEVICE_MODULES\"|" $EC_CONF
    elif [[ -z "$EC_MASTER0_DEVICE" ]]; then
        warn "MASTER0_DEVICE was not set before - edit /etc/ethercat.conf (MAC of the EtherCAT NIC, DEVICE_MODULES=\"generic\") before starting LinuxCNC"
    fi
    # /dev/EtherCAT0 must be accessible for the LinuxCNC user
    if [[ ! -f /etc/udev/rules.d/99-ethercat.rules ]] && ! ls /lib/udev/rules.d/*ethercat* >/dev/null 2>&1; then
        run_sh "echo 'KERNEL==\"EtherCAT[0-9]*\", MODE=\"0666\"' > /etc/udev/rules.d/99-ethercat.rules"
        run udevadm control --reload-rules
    fi
    run systemctl enable ethercat
    run systemctl restart ethercat
    ok "EtherCAT master $(ethercat version 2>/dev/null | head -1 || echo '?')"
fi

# =====================================================================================
# 4. QTPYVCP + PROBE BASIC
# =====================================================================================
if (( DO_PB )) && confirm "Phase 4: install/update QtPyVCP and Probe Basic (apt)?"; then
    log "Phase 4: Probe Basic"
    if [[ -n "$PIP_SHADOW" ]]; then
        if (( REMOVE_PIP )); then
            for mod in qtpyvcp probe_basic probe-basic; do
                as_user python3 -m pip uninstall -y --break-system-packages "$mod" 2>/dev/null || true
                run python3 -m pip uninstall -y --break-system-packages "$mod" 2>/dev/null || true
            done
        else
            die "pip/dev installs shadow the apt packages ($PIP_SHADOW). Re-run with --remove-pip-installs or remove them by hand."
        fi
    fi
    # Official installer of the Probe Basic apt repo. It picks the suite matching this Debian
    # release/Qt version and installs the signing key (adding the repo by hand is discouraged upstream).
    tmppb="$(mktemp)"; fetch "$QTPYVCP_REPO_INSTALLER" "$tmppb"
    echo "  repository.qtpyvcp.com install.sh downloaded to $tmppb ($(wc -l < "$tmppb") lines) - review it if you like."
    confirm "Run the Probe Basic repository installer now?" || die "stopped before Probe Basic installer"
    run sh "$tmppb"
    run apt-get update
    apt_install python3-qtpyvcp python3-probe-basic
    ok "python3-qtpyvcp $(pkg_version python3-qtpyvcp), python3-probe-basic $(pkg_version python3-probe-basic)"
fi

# =====================================================================================
# 5. CONFIG
# =====================================================================================
if (( DO_CFG )) && confirm "Phase 5: update config files in $CONFIG_DIR and build groot_error.comp?"; then
    log "Phase 5: config"
    # 5a stdglue.py should match the installed LinuxCNC (the repo carries the v2.9.10 copy)
    SG="$(find /usr/share/linuxcnc /usr/share/doc/linuxcnc* -path '*python-stdglue/stdglue.py' 2>/dev/null | head -1 || true)"
    if [[ -n "$SG" ]]; then
        if ! cmp -s "$SG" "$CONFIG_DIR/python/stdglue.py"; then
            run cp -a "$CONFIG_DIR/python/stdglue.py" "$CONFIG_DIR/python/stdglue.py.pre-migration"
            run cp "$SG" "$CONFIG_DIR/python/stdglue.py"
            ok "python/stdglue.py replaced by the copy shipped with LinuxCNC ($SG)"
        else ok "python/stdglue.py already matches $SG"; fi
    else
        warn "stdglue.py of the installed LinuxCNC not found - keeping the copy from the repository (LinuxCNC v2.9.10)"
    fi

    # 5b custom realtime component
    command -v halcompile >/dev/null || (( DRY_RUN )) || die "halcompile not found - linuxcnc-uspace-dev missing"
    run halcompile --install "$CONFIG_DIR/components/whb_wheel.comp"
    # (the carousel component is archived in archive/components/ and not built)
    run halcompile --install "$CONFIG_DIR/components/groot_error.comp"
    run halcompile --install "$CONFIG_DIR/components/mql.comp"
    run halcompile --install "$CONFIG_DIR/components/panel_mux.comp"

    # 5c user M-codes must be executable
    run chmod 0755 "$CONFIG_DIR"/m_codes/M1[0-9][0-9]
    run chown -R "$RUN_USER": "$CONFIG_DIR"

    # 5d static checks
    for k in OWORD_NARGS NO_DOWNCASE_OWORD ATC_TAB_DISPLAY AXES; do
        grep -q "^\s*$k\s*=" "$INI" && ok "INI has $k" || warn "INI lacks $k (needed by Probe Basic) - are you on the migrated branch?"
    done
    if grep -q '^\s*FEATURES' "$INI"; then warn "INI still has FEATURES= (ignored since 2.8)"; fi
    if grep -qE 'loadrt\s+conv_(bool|real|sint|uint)_' "$CONFIG_DIR"/lib/*.hal; then
        warn "lib/*.hal loads 2.10 converter names (conv_bool_real etc.) - these do not exist in 2.9 (use this branch's HAL files)"
    fi
    if grep -qs '^\s*HOME_SEARCH_DIST' "$INI"; then warn "INI has HOME_SEARCH_DIST - a 2.10-only key, ignored by 2.9"; fi
fi

# =====================================================================================
# 6. SMOKE TEST
# =====================================================================================
log "Phase 6: smoke test"
if command -v ethercat >/dev/null && (( ! DRY_RUN )); then
    n="$(ethercat slaves 2>/dev/null | wc -l || echo 0)"
    if [[ "$n" -eq "$EXPECTED_EC_SLAVES" ]]; then ok "EtherCAT: $n slaves on the bus"
    else warn "EtherCAT: $n slaves found, $EXPECTED_EC_SLAVES expected (is the cabinet powered?)"; fi
    ethercat slaves 2>/dev/null | sed 's/^/    /' || true
fi
if (( ! DRY_RUN )) && command -v halrun >/dev/null; then
    smoke="$(mktemp --suffix=.hal)"
    cat > "$smoke" <<'HAL'
loadrt groot_error
loadrt conv_bit_float names=t.cbf
loadrt conv_float_u32 names=t.cfu
loadrt conv_u32_bit names=t.cub
loadrt conv_s32_float names=t.csf
loadrt lcec
HAL
    chmod 0644 "$smoke"
    # lcec without a lcec_conf instance only proves that the module links against this LinuxCNC
    if as_user halrun -f "$smoke" >/tmp/grootec-smoke.log 2>&1; then ok "HAL components load (groot_error, conv_*, lcec)"
    else
        if grep -qiE 'undefined symbol|cannot open shared object|invalid ELF|version' /tmp/grootec-smoke.log; then
            warn "a HAL module does not load against this LinuxCNC (ABI mismatch?) - see /tmp/grootec-smoke.log; for lcec try --lcec-from-source"
        else
            warn "HAL smoke test reported errors (some are expected for lcec without a lcec_conf instance) - see /tmp/grootec-smoke.log"
        fi
    fi
    as_user halrun -U >/dev/null 2>&1 || true
fi

echo
log "Done. Backup: $BACKUP_DIR   Log: ${LOG}"
if ((${#WARNINGS[@]})); then
    echo "${c_yel}Warnings:${c_off}"; for w in "${WARNINGS[@]}"; do echo "  - $w"; done
fi
cat <<EOF

Next steps (by hand, machine powered, E-stop in reach):
  1. Reboot if a kernel or the ethercat DKMS module was installed.
  2. 'ethercat slaves' must list $EXPECTED_EC_SLAVES slaves in PREOP/OP.
  3. Start: linuxcnc $INI   - watch the terminal for HAL errors.
  4. Commissioning checklist in docs/MIGRATION-2.9-REPORT.md (homing, E-stop chain, spindle, probe, tool change).
EOF
