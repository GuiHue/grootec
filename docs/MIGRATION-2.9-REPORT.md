# groot EtherCAT mill: config review, LinuxCNC 2.9.10 cleanup and system update report

Date: 2026-12-21 · Branch: `claude/project-thread-zd8tgf` · Base: `main` @ `a2638f4`

Target: **LinuxCNC 2.9.10 (stable)**, current Probe Basic, current IgH EtherCAT master + linuxcnc-ethercat.
An earlier revision of this branch targeted 2.10; that was dropped because 2.10 is still a pre-release
(`v2.10.0-pre2`, no release date announced). Nothing 2.10-only is left on the branch.

Confidence tags: **[Certain]** = checked against source code, docs or a compile run ·
**[Likely]** = strong inference from upstream docs/code · **[Guessing]** = could not be verified from here.

---

## 1. Bottom line (read this first)

1. **Nothing here has run on the machine.** Verification was static: diffs against upstream sources, a compile of
   `groot_error.comp` against the v2.9.10 headers, a HAL cross-reference lint, XML parse, shellcheck and a script
   dry-run. **Treat the first start as commissioning** (section 7).
2. **The current `main` config does not start with the current Probe Basic.** [Certain] `custom_probebasic.py`
   accesses `flood_button`/`mist_button`, which no longer exist in `probe_basic.ui` → `AttributeError` at GUI start.
   Fixed with guarded access; the rest of the GUI customizing is left for you on the machine.
3. **Several safety bugs exist on `main` today**, independent of any version: PB probe macros carried on after a
   failed probe, a failed tool length measurement still wrote an offset, the drawbar interlock could open on a
   coasting spindle, the gantry allowed 200 mm following error, and `on_abort.ngc` was broken. All fixed.
4. **Two safety trips are still disabled** (air pressure, spindle over-temperature) and **homing has no search
   bound on 2.9** (home switch = limit switch, limits ignored while homing). Both stay open: they need the
   machine (section 3.2, S5/S7).
5. **Refactor:** the live HAL is ~230 lines shorter. Unused PID loops (CSP closes the loop in the drive), 46 unused
   component instances and the Mesa-era carousel/MQL/console parts are gone from the live config; the latter are
   in `archive/` with revival notes. The error/E-stop chain now loads before the GUI.

---

## 2. Versions (Dec 2026)

| Component | Installed per repo | Target | Source |
|---|---|---|---|
| LinuxCNC | 2.9.2 (README) / "2.9 pre" | **2.9.10** (latest stable) | `git ls-remote` LinuxCNC/linuxcnc tags |
| linuxcnc-ethercat | unknown | **v1.49.0** (2026-12-04), plain build (not `+getset`, that one is for 2.10) | linuxcnc-ethercat tags, `debian/changelog` |
| IgH EtherCAT master | openSUSE `science:EtherLab` (2.9 ISO) | `ethercat-master` 1:1.6.x from the linuxcnc-ethercat apt repo (upstream 1.6.14) | lcec README, gitlab.com/etherlab.org/ethercat |
| QtPyVCP | "pb dev" | current `python3-qtpyvcp` (git tag v6.0.7) | kcjengr/qtpyvcp |
| Probe Basic | "pb dev" (Jul 2024) | current `python3-probe-basic` (main @ `8fc1c41`, README: "LinuxCNC 2.9, 2.10pre") | kcjengr/probe_basic |

Package sources used by the script:
- LinuxCNC: `deb https://www.linuxcnc.org/ <codename> base 2.9-uspace` (already on the 2.9 ISO); if missing, the
  official `linuxcnc-install.sh`. [Certain] Debian trixie's own archive has an older 2.9 (2.9.4); the script warns
  if that one is installed instead of 2.9.10. [Likely]
- EtherCAT: `https://linuxcnc-ethercat.github.io/apt/` — the recommended source now; it supersedes the openSUSE
  repo of the 2.9 ISO (DC-sync cold-start fixes etc.). [Certain, lcec README]
- Probe Basic: `curl -fsSL https://repository.qtpyvcp.com/install.sh | sudo sh`, then
  `apt install python3-qtpyvcp python3-probe-basic`. [Certain, Probe Basic stable and develop docs agree]

---

## 3. Findings

Severity: **P** = Probe Basic compatibility · **S** = safety · **F** = functional bug · **R** = refactor/cleanup.
Status: **Fixed** on the branch · **Open** = needs your decision or the machine.

### 3.1 Probe Basic / stack compatibility

| # | Finding | Conf. | Status |
|---|---|---|---|
| P1 | `custom_probebasic.py` uses `self.flood_button` / `self.mist_button`; not in current `probe_basic.ui` → GUI crash. Also removed the ATC tab by hand, which PB now does via `ATC_TAB_DISPLAY`. | Certain | **Fixed**: guarded widget access, ATC tab via INI. Kept minimal: you customize PB on the machine. |
| P2 | Current PB `go_to_zero.ngc`/`go_to_home.ngc` read `#<_ini[traj]axes>` and fail without it. | Certain | **Fixed**: `[TRAJ]AXES = 4`. "Go to zero/home" now also moves **A to 0**. |
| P3 | `[RS274NGC]FEATURES=30` has been ignored since 2.8, so `OWORD_NARGS`/`NO_DOWNCASE_OWORD` were off. Current PB requires both. | Certain | **Fixed**: explicit keys. Four PB macros defined mixed-case subs (`o<Probe_back_top_side>`) that break with `NO_DOWNCASE_OWORD=1` → lower-cased. |
| P4 | PB required INI keys missing: `DRO_DISPLAY`, `OFFSET_COLUMNS`, `TOOL_TABLE_COLUMNS`, `KEYBOARD_JOG`, `ATC_TAB_DISPLAY`. | Certain | **Fixed**. |
| P5 | All `lcec` pin names used (`DeASDA`, `DeASDA3`, `DeMS300`, `EL1xxx`, `EL3064`, `EL2809`, `EL7031`, `slaves-responding`, …) exist in v1.49.0. | Certain | No change needed. |
| P6 | `python/stdglue.py` was a trimmed copy. | Certain | Replaced by the unmodified **v2.9.10** file (superset; same functions). The script re-syncs it with the installed LinuxCNC. |
| P7 | `groot_error.comp` writes outputs through `name_set()` with a local shim. | Certain | Compiles on 2.9.10 (checked) and will also compile on 2.10 later without edits. |

### 3.2 Safety

| # | Finding | Conf. | Status |
|---|---|---|---|
| S1 | Manual drawbar button and status light used `spindle-is-running` = VFD *operation enabled* only. That drops when `spindle.0.on` goes low while the spindle coasts for up to `RAMP_DOWN` = 8 s → the drawbar could open on a turning spindle. | Likely | **Fixed**: `spindle-is-running` = op-enabled **OR** `vel-fb-rpm-abs` > 30 rpm (`comp`, 5 rpm hysteresis). Only more restrictive. |
| S2 | `JOINT_1/2 FERROR = 200` mm: a faulted side of the gantry could rack up to 200 mm before LinuxCNC stops. | Certain | **Fixed**: 10 mm (same as X/Z). Raise only if you get following errors at rapid. |
| S3 | `tool_touch_off.ngc`: a failed probe only printed `(MSG,…)`, then wrote a tool length from a stale `#5063`. | Certain | **Fixed**: `(abort, …)`. |
| S4 | PB probe macros were the 2024 versions: on "probe tool not in spindle" / "no probe data" they printed and returned, so the program carried on. | Certain | **Fixed**: 56 PB macros updated to current upstream, 4 added. Your own macros kept. |
| S5 | Home switch = negative limit switch with `HOME_IGNORE_LIMITS = YES`: a dead switch drives the joint into the hard stop at `HOME_SEARCH_VEL`. 2.9 has no search-distance bound (`HOME_SEARCH_DIST` is 2.10-only). | Certain | **Open**. On 2.9 the realistic guard is in the drive: torque limit / position-deviation alarm on the A3, or drive-side software limits. Test once with the switch unplugged at low `HOME_SEARCH_VEL`. |
| S6 | `on_abort.ngc` had its `sub` line commented out, so the abort handler itself errored; it also left the TLS input armed. | Certain | **Fixed**: valid sub, merged with PB's version (`M50 P1`), disarms TLS input and air blast, restores the WCS. |
| S7 | Air-pressure and spindle-overtemperature trips are disabled (`setp groot-error.air-ok 1`, `setp groot-error.spindle-temp-err 0`). Also `SPINDLE-temp` was never connected to `comp.temp.in1`, so re-enabling the line alone would not have worked. | Certain | **Partly fixed**: `comp.temp` now gets the temperature; the trip itself stays off until the NTC wiring is checked (TODO in spindle.hal). Air trip **Open**. |
| S8 | `ethercat-conf.xml` drives used `sync0Shift="0"`. linuxcnc-ethercat docs: setpoints applied one cycle early/late at shift 0; recommends 50 %. | Certain (doc) | **Fixed**: 500000 ns (50 % of 1 ms). Revert if the drives complain. |
| S9 | The error/E-stop chain (`lib/estop.hal`) was sourced from the POSTGUI file, so it only existed once Probe Basic had started. | Certain | **Fixed**: now a normal `HALFILE`. Behaviour is the same once running; it no longer depends on the GUI starting. |
| S10 | Drive faults reach `joint.N.amp-fault-in` (stops motion) but are not routed through `groot_error`. | Certain | Info. |

### 3.3 Functional bugs

| # | Finding | Conf. | Status |
|---|---|---|---|
| F1 | `halui.hal`: `z-is-homed` read `halui.joint.2` (= Y2). | Certain | **Fixed** → joint 3. |
| F2 | Pendant reads `a-is-homed` and drives `axis-select-a`; neither was connected. | Certain | **Fixed**. |
| F3 | `M130`–`M133` set `DO-ATC-…-auto`; the signals had been renamed to `DO-SPINDLE-…`. | Certain | **Fixed**. |
| F4 | `[HALUI]` MDI 04 calls `o<go_to_mtc>`, 08 calls `o<pdnt_probe_z>`; neither file existed. | Certain | **Fixed** `go_to_mtc.ngc`. Probe-z: placeholder message, **Open**. |
| F5 | `tool_touch_off.ngc` exited with `o<toolchange> endsub [1]` (wrong sub) *after* switching to G59.3/G49. | Certain | **Fixed**. |
| F6 | `atc_tctemp.ngc` used `O10 return` / `endsub` + `M2` inside an IF. | Certain | **Fixed**. |
| F7 | `JOINT_3 SRV_PPREV = 872415323`; 16777216 × 52 = **872415232** (digit swap). | Certain | **Fixed**. |
| F8 | README says X/Y/Z motors are **EMCA0604 (A2 series)** on A3 drives; lcec docs give 1,280,000 counts/rev for that pairing, but `SRV_PPREV` uses 16,777,216. | Guessing | **Open**: measure a 100 mm move with a dial indicator. |
| F9 | Duplicate tool numbers **T253, T260, T269** in `tool.tbl`. LinuxCNC only ever uses the first line of each. | Certain | **Fixed**: second lines deleted (EMRW 50 mm face mill, 2nd 3.3 mm drill, 6 mm drill). Tool table to be rebuilt anyway. |
| F10 | `[KINS] kinstype = both` (as INI key), `[TRAJ]MAX_VELOCITY`, `[EMCIO]EMCIO`, `[RS274NGC]PROGRAM_PREFIX` are not read; `MDI_COMMAND=… # comment` put the comment into the MDI text. | Certain | Cleaned up. `kinstype=both` is now passed on the KINEMATICS line (needed for single-joint homing with duplicate Y). `[EMCIO]CYCLE_TIME` kept: 2.9 still reads it (first machine start warned). |
| F11 | Spindle RPM widget in PB was not connected. | Certain | **Fixed**. |
| F12 | `[SPINDLE_0]` limits added (24000 fwd / 300 rev), mirroring `limit1.spindle`. | Certain | Done. |
| F13 | `lcec.0.spindle.quick-stop` was netted to `estop-soft-trigger`, which nothing drives; the DeMS300 driver ignores that pin anyway (quick-stop bit follows `fault-reset`). | Certain | Dead net removed, comment added. |
| F14 | HMI tower lights (`DO-HMI-light-*`) are computed but not mapped to any EtherCAT output (Mesa-era). No positive limit switches are wired (`*-pos-limit` signals had no driver). | Certain | Info / **Open** if you want them. |

### 3.4 Refactor (structure)

| # | Change | Why |
|---|---|---|
| R1 | `lib/axis.hal` rewritten: one identical block per joint, no PID, duplicate `amp-enable` nets removed, header documents the CSP signal flow. | PID loops were computed every cycle but their output went nowhere (CSP: the drive closes the loop). |
| R2 | P/I/D/FF0/FF1/FF2/BIAS/DEADBAND/MAX_OUTPUT removed from all `[JOINT_n]` (45 keys). | Only read by the removed PID blocks. |
| R3 | 46 unused component instances + their `addf` removed from `lib/realtimecomponents.hal` (offset/toggle/lowpass/mux/and/or/conv/message/limit2/scale/oneshot/pid…). | Only used by unsourced Mesa-era files. List in `archive/README.md`. |
| R4 | `archive/`: `lib/_post_console.hal`, `lib/_mql.hal`, carousel block of `atc.hal`, `components/carousel.comp`, M111–M115/M120 (carousel), M178–M180 (MQL), `[ATC]` stepgen/carousel keys and `[MQL]` (as `legacy-ini-sections.ini`). | Nothing live loads them; they confused the review. Revival notes included. |
| R5 | `lib/estop.hal` moved from POSTGUI to `[HAL]HALFILE`. | See S9. |
| R6 | Not done on purpose: renaming signals to one naming scheme. | Signal names are used by halshow presets, the pendant file and your memory of the machine; churn without benefit before recommissioning. |

Kept unchanged on purpose: `atc_tctemp.ngc` logic, `m13.ngc`, `spindle_*.ngc`, `tool.tbl`, homing offsets/velocities,
E-stop logic, `.vcp_persistent_data.pickle`, `linuxcnc.var`, `position.txt` (untracking would delete them on pull).

---

## 4. File map after the change

```
grootec.ini                 main INI ([HAL] lists the HAL files in load order)
lib/realtimecomponents.hal  every loadrt + addf (TWOPASS is off: each component loaded once, here)
lib/io.hal                  EtherCAT terminals -> DI-*/DO-*/AI-* signals
lib/axis.hal                5 CSP joints
lib/halui.hal, spindle.hal, atc.hal, probe.hal, estop.hal
lib/postgui.hal             Probe Basic pins, sources pendant_whb.hal
lib/ethercat-conf.xml       16 slaves, DC sync
components/groot_error.comp error/E-stop chain
subroutines/, m_codes/, python/, user_tabs/
scripts/migrate-to-lcnc-2.9.sh
archive/                    not loaded
```

---

## 5. Migration script

```
git fetch && git checkout claude/project-thread-zd8tgf
sudo ./scripts/migrate-to-lcnc-2.9.sh --dry-run     # review
sudo ./scripts/migrate-to-lcnc-2.9.sh               # asks before each phase
```

Phases: pre-flight (Debian bookworm/trixie, PREEMPT_RT, LinuxCNC not running, pending reboot, refuses if a 2.10/master
build is installed, duplicate tools, source-built EtherCAT master, pip installs shadowing apt) → backup
(`~/grootec-migration-backup-<ts>`: `/etc/apt`, `/etc/ethercat.conf`, config tarball, package list,
`ethercat slaves -v`) → LinuxCNC 2.9 (linuxcnc.org `2.9-uspace`, buildbot sources disabled, checks ≥ 2.9.10, `-dev`
for halcompile) → EtherCAT (`ethercat-master` + `linuxcnc-ethercat` from the lcec repo, old openSUSE source
disabled, `MASTER0_DEVICE`/`DEVICE_MODULES` preserved, udev rule, warns on a `+getset` build) → Probe Basic
(official repo installer, then apt) → config (stdglue sync, `halcompile --install groot_error.comp`, M-code
permissions, INI checks) → smoke test (16 EtherCAT slaves, HAL modules load).

Options: `--lcec-from-source`, `--remove-pip-installs`, `--skip-linuxcnc|ethercat|probe-basic|config`, `--yes`,
`--config-dir`, `--user`. Log in `/var/log/grootec-migration-*.log`.

Tested: `bash -n`, shellcheck (no warnings), full `--dry-run` on a simulated bookworm host. **Not** run against the
real repositories (the review environment cannot reach linuxcnc.org, the lcec apt repo or repository.qtpyvcp.com).

---

## 6. What was verified, and how

| Check | Result |
|---|---|
| `groot_error.comp` through **v2.9.10** halcompile + `gcc -fsyntax-only` with v2.9.10 headers | compiles, 0 errors |
| `python/stdglue.py` | byte-identical to v2.9.10 `nc_files/remap_lib/python-stdglue/stdglue.py` |
| HAL lint over all live HAL files in load order | every pin prefix belongs to a loaded instance or a known component; no pin in two signals; every `halcmd sets` in `m_codes/` names an existing signal |
| lcec v1.49.0 pin names for every device used | all present |
| PB required INI keys, widget names, macro diffs | against probe_basic main @ 8fc1c41 |
| `ethercat-conf.xml` well-formed | yes |

Not verified: running HAL, the GUI, anything on the machine.

---

## 7. Commissioning checklist (first start)

1. `ethercat slaves` → 16 slaves, all OP after LinuxCNC starts; `halcmd show pin lcec.0.dc-sync-converged` true.
2. Start from a terminal; no HAL errors. E-stop: external, pendant, EtherCAT cable pull → machine off.
3. Homing (S5): first with low `HOME_SEARCH_VEL` and a finger on E-stop; once with a home switch unplugged to see
   what stops the axis. Then home-all; check Y squaring.
4. Following error: jog Y at full rapid; with `FERROR = 10` there must be no f-error (`halcmd show pin joint.1.f-error`).
5. Dial indicator: command X/Y/Z 100.000 mm, compare (F8).
6. Spindle: M3 S6000, M5; during coast-down the drawbar button must **not** open.
7. Tool length: T<n> M6 with a tool; then deliberately with no contact → must abort, offset unchanged.
8. Probe macros: one X- probe on a block; then probe with no part → must abort.
9. Abort a running program in G55 → still G55 afterwards.
10. Pendant: w-home → MTC position; Z/A homed LEDs correct.
11. Rebuild the tool table.
12. Then do the Probe Basic customizing.

## 8. Rollback

```
sudo systemctl stop ethercat
sudo tar -C / -xzf ~/grootec-migration-backup-<ts>/etc-apt.tgz     # old apt sources
sudo apt update && sudo apt install --allow-downgrades <pkg>=<old version from package-versions.txt> ...
git checkout main && sudo halcompile --install components/groot_error.comp
```

## 9. Sources

- LinuxCNC: https://github.com/LinuxCNC/linuxcnc (tag v2.9.10; `docs/src/config/ini-config.adoc`, `ini-homing.adoc`, `docs/src/man/man9/kins.9.adoc`)
- linuxcnc-ethercat: https://github.com/linuxcnc-ethercat/linuxcnc-ethercat (README install, `documentation/deasda.md`, `src/devices/lcec_dems300.c`)
- EtherLab master: https://gitlab.com/etherlab.org/ethercat
- Probe Basic: https://github.com/kcjengr/probe_basic (`configs/probe_basic/pb_required_ini_settings.ini`, `docs_src/source/probe_basic_apt_*_install.rst`), https://kcjengr.github.io/probe_basic/
