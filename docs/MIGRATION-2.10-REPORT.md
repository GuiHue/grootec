# groot EtherCAT mill: LinuxCNC 2.10 review and migration report

Date: 2026-12-21 · Branch: `claude/project-thread-zd8tgf` · Base: `main` @ `a2638f4`

Confidence tags: **[Certain]** = checked against source code, docs or a compile run ·
**[Likely]** = strong inference from upstream docs/code · **[Guessing]** = could not be verified from here.

---

## 1. Bottom line (read this first)

1. **LinuxCNC 2.10 is not released.** [Certain] The newest tag is `v2.10.0-pre2` (2026-09-28); master is at
   `2.10.0~pre2` and still moving. The latest *released* LinuxCNC is **2.9.10**. "Move to 2.10" therefore means
   running buildbot packages of a development branch on a 4 kW machine. The branch and the script support it,
   but you are the release tester.
2. **The current config does not start on 2.10.** [Certain] Three hard blockers, all fixed on the branch:
   `groot_error.comp` does not compile (2.10 HAL API), five `conv_*` components no longer exist, and the vendored
   `python/stdglue.py` calls `emccanon.CHANGE_TOOL()` with the old signature (every M6 would fail).
3. **The current config also does not start with the current Probe Basic.** [Certain] `custom_probebasic.py`
   accesses `flood_button`/`mist_button`, which no longer exist in `probe_basic.ui` → `AttributeError` at GUI start.
4. **2.10 changed the HAL binary interface in pre2.** [Certain] linuxcnc-ethercat ships a separate `+getset`
   build for it, compiled against the pre2 tag. The buildbot packages follow master, so an ABI change after pre2
   would make `lcec` fail to load. [Likely risk] The script detects this and has a `--lcec-from-source` fallback.
5. **This branch is a one-way door to 2.10.** [Certain] The renamed `conv_*` components do not exist in 2.9, so
   the branch HAL files will not load on 2.9. Rollback = `main` branch + `--linuxcnc 2.9`.
6. Nothing here has run on the machine. Verification was static (diffs against upstream sources, a compile of
   `groot_error.comp` against the real 2.10 and 2.9.10 headers, XML parse, shellcheck, a script dry-run).
   **Treat the first start as commissioning** (section 7).
7. Several findings are bugs **today on 2.9** and are independent of 2.10: the Probe Basic probe macros carried on
   after a failed probe, a failed tool length measurement still wrote an offset, the drawbar interlock could open
   on a coasting spindle, the gantry allowed 200 mm following error, and `on_abort.ngc` was broken.

---

## 2. Versions found (Dec 2026)

| Component | Installed per repo | Current | Source |
|---|---|---|---|
| LinuxCNC | 2.9.2 (README) / "2.9 pre" | **2.9.10** stable · **2.10.0~pre2** pre-release | `git ls-remote` LinuxCNC/linuxcnc tags |
| linuxcnc-ethercat | unknown | **v1.49.0** (2026-12-04) | linuxcnc-ethercat/linuxcnc-ethercat tags, `debian/changelog` |
| IgH EtherCAT master | unknown | **1.6.14** upstream; linuxcnc-ethercat apt repo ships a patched `1:1.6.x` | gitlab.com/etherlab.org/ethercat tags, lcec README |
| QtPyVCP | "pb dev" | **v6.0.7** (git tag) | kcjengr/qtpyvcp tags |
| Probe Basic | "pb dev" (Jul 2024) | main @ `8fc1c41` (2026-09-11), README: "LinuxCNC 2.9, 2.10pre" | kcjengr/probe_basic |

Package sources used by the script:
- LinuxCNC 2.10: `deb http://buildbot2.highlab.com/debian/ <codename> master-uspace` (LinuxCNC forum).
  [Likely] — the host was not reachable from the review environment; the script verifies key + version.
- EtherCAT: `https://linuxcnc-ethercat.github.io/apt/` — now the recommended source; it supersedes the openSUSE
  `science:EtherLab` repo shipped with the 2.9 ISO (fixes for DC-sync cold start etc.). [Certain, lcec README]
- Probe Basic: `curl -fsSL https://repository.qtpyvcp.com/install.sh | sudo sh` then
  `apt install python3-qtpyvcp python3-probe-basic`. [Certain, Probe Basic docs]

---

## 3. Findings

Severity: **B** = blocks 2.10/new PB · **S** = safety · **F** = functional bug · **C** = cleanup/info.
Status: **Fixed** on the branch · **Open** = needs your decision or hardware.

### 3.1 Blockers for LinuxCNC 2.10 / current Probe Basic

| # | Finding | Conf. | Status |
|---|---|---|---|
| B1 | `components/groot_error.comp` writes output pins by assignment. 2.10 pins are accessed through getters/setters; `emc_enable_out = …` is now `lvalue required` (reproduced with 2.10 halcompile + headers). | Certain | **Fixed**: values computed in locals, written with `name_set()`. A `#ifndef name_set` shim keeps it compiling on 2.9. Compile-checked against master and v2.9.10 headers. |
| B2 | `conv_bit_float`, `conv_float_u32`, `conv_float_s32`, `conv_s32_float`, `conv_u32_bit` no longer exist (2.10 renamed to `conv_bool_real`, `conv_real_uint`, `conv_real_sint`, `conv_sint_real`, `conv_uint_bool`; also in pre2). | Certain | **Fixed** in `lib/realtimecomponents.hal`; instance names kept, so no other file changes. |
| B3 | `python/stdglue.py` (2.9 copy) calls `emccanon.CHANGE_TOOL(self.selected_pocket)`; 2.10 master takes no argument and changed `current_pocket`/`selected_pocket` to pocket numbers. The M6 remap (`atc_tctemp`) uses it. | Certain | **Fixed**: replaced by LinuxCNC master's stdglue.py; the script re-copies the one shipped with the installed LinuxCNC so they always match. |
| B4 | `custom_probebasic.py` uses `self.flood_button` / `self.mist_button`; not in current `probe_basic.ui` → GUI crash. Also removed the ATC tab by hand, which PB now does via `ATC_TAB_DISPLAY`. | Certain | **Fixed**: all widget access guarded; ATC tab handled by INI. The MQL/Air renaming is a no-op until you find the new widget names (or use `USER_BUTTONS_PATH`). |
| B5 | Current PB `go_to_zero.ngc`/`go_to_home.ngc` read `#<_ini[traj]axes>` and fail without it. | Certain | **Fixed**: `[TRAJ]AXES = 4`. Note: "go to zero/home" now also moves **A to 0**. |
| B6 | `[RS274NGC]FEATURES=30` has been ignored since 2.8, so `OWORD_NARGS`/`NO_DOWNCASE_OWORD` were off. Current PB requires both on. | Certain | **Fixed**: explicit keys. Four PB macros define mixed-case subs (`o<Probe_back_top_side>`), which break with `NO_DOWNCASE_OWORD=1` → lower-cased. |
| B7 | linuxcnc-ethercat must be the `+getset` build (2.10 HAL API). | Certain | Script checks the package version; `--lcec-from-source` builds v1.49.0 against the installed LinuxCNC. |
| B8 | All `lcec` pin names used (`DeASDA`, `DeASDA3`, `DeMS300`, `EL1xxx`, `EL3064`, `EL2809`, `EL7031`, `slaves-responding`, …) still exist in v1.49.0. | Certain | No change needed. |
| B9 | 2.10 tool table: duplicate tool numbers keep the **first** line; the others are **deleted** at the next write. `tool.tbl` has duplicates **T253, T260, T269** (e.g. T253 = EMRC19 *and* the 50 mm EMRW face mill). | Certain | **Open** — renumbering changes your CAM library mapping, your call. Script warns. |

### 3.2 Safety

| # | Finding | Conf. | Status |
|---|---|---|---|
| S1 | Manual drawbar button and status light used `spindle-is-running` = VFD *operation enabled* only. That drops when `spindle.0.on` goes low, while the spindle coasts for up to `RAMP_DOWN` = 8 s → the drawbar could open on a turning spindle. | Likely | **Fixed**: `spindle-is-running` = op-enabled **OR** `vel-fb-rpm-abs` > 30 rpm (`comp`, 5 rpm hysteresis). Only more restrictive. |
| S2 | `JOINT_1/2 FERROR = 200` mm: a faulted side of the gantry could rack up to 200 mm before LinuxCNC stops. | Certain | **Fixed**: 10 mm (same as X/Z). Raise only if you get following errors at rapid. |
| S3 | `tool_touch_off.ngc`: a failed probe only printed `(MSG,…)`, then wrote a tool length from a stale `#5063`. | Certain | **Fixed**: `(abort, …)`. |
| S4 | The PB probe macros in `subroutines/` were the 2024 versions: on "probe tool not in spindle" or "no probe data" they printed and `return`ed, so the program carried on. Current PB aborts. | Certain | **Fixed**: 56 PB macros updated to current upstream; 4 new ones added. Your custom ones were kept. |
| S5 | Home switch = limit switch with `HOME_IGNORE_LIMITS = YES`: a dead switch drives the joint into the hard stop. | Certain | **Fixed** with the new 2.10 `HOME_SEARCH_DIST` (X 700, Y 1280, Z 230, A 400). 2.9 ignores the key. |
| S6 | `on_abort.ngc` had its `sub` line commented out (`;O<on_abort> sub`), so the abort handler itself errored. It also left the TLS input armed after an aborted touch-off. | Certain | **Fixed**: valid sub, merged with PB's version (`M50 P1`), disarms TLS input and air blast. 3D-probe pin left on (crash detection). |
| S7 | Air-pressure and spindle-overtemperature trips are disabled: `setp groot-error.air-ok 1`, `setp groot-error.spindle-temp-err 0` (estop.hal, "TODO"). | Certain | **Open** — wiring/sensor check needed first (TODO.md). |
| S8 | `ethercat-conf.xml` drives used `sync0Shift="0"`. linuxcnc-ethercat measured setpoints used one cycle early/late at shift 0 (audible ticks); none at 50–75 %. | Certain (doc) | **Fixed**: 500000 ns (50 % of 1 ms). Revert if the drives complain. |
| S9 | Drive faults are not routed through `groot_error` (commented out); they do reach `joint.N.amp-fault-in`, which stops motion. | Certain | Info. |

### 3.3 Functional bugs

| # | Finding | Conf. | Status |
|---|---|---|---|
| F1 | `halui.hal`: `z-is-homed` read `halui.joint.2` (= Y2). Pendant showed Z homed when Y2 was. | Certain | **Fixed** → joint 3. |
| F2 | Pendant reads `a-is-homed` and drives `axis-select-a`; neither was connected to halui. | Certain | **Fixed**. |
| F3 | `M130`–`M133` set `DO-ATC-drawbar-actuator-auto` / `DO-ATC-cone-clean-auto`; the signals were renamed to `DO-SPINDLE-…`. The M-codes failed. | Certain | **Fixed**. |
| F4 | `[HALUI]` MDI 04 calls `o<go_to_mtc>` and 08 calls `o<pdnt_probe_z>`; neither file exists (pendant w-home / probe-z). | Certain | **Fixed** `go_to_mtc.ngc` (Z0 → MTC XY → MTC Z). probe-z: placeholder message, **Open**. |
| F5 | `tool_touch_off.ngc` exited with `o<toolchange> endsub [1]` (wrong sub) and did so *after* switching to G59.3, `G49`. | Certain | **Fixed**: `o<tool_touch_off> return`, checks moved before any state change; `#5209` cleared at the end so a later abort can't switch your WCS. |
| F6 | `atc_tctemp.ngc` used `O10 return` / `endsub` + `M2` inside an IF. | Certain | **Fixed**: `o<atc_tctemp> return`. |
| F7 | `JOINT_3 SRV_PPREV = 872415323`; 16777216 × 52 = **872415232** (digit swap). Error 1·10⁻⁷ (0.02 µm over Z travel). | Certain | **Fixed**. |
| F8 | README says the X/Y/Z motors are **EMCA0604 (A2 series)** on A3 drives. lcec docs: an x2 motor on an X3 drive has 1,280,000 counts/rev, but `SRV_PPREV` uses 16,777,216. Since the axes "work", the drive probably scales — please confirm with a dial indicator. | Guessing | **Open** — measure a 100 mm move. |
| F9 | `[KINS] kinstype = both` is not an INI key (it is a trivkins module parameter) and was ignored. | Certain | Removed. Behaviour unchanged (IDENTITY; no single-joint gantry jogging). |
| F10 | `[TRAJ]MAX_VELOCITY`, `[EMCIO]EMCIO`, `[EMCIO]CYCLE_TIME`, `[RS274NGC]PROGRAM_PREFIX` are not read. `MDI_COMMAND=… # comment` puts the comment into the MDI text. | Certain | Cleaned up. |
| F11 | Spindle RPM widget in PB was not connected. | Certain | **Fixed**: `spindle-fb-rpm-abs → qtpyvcp.spindle-encoder-rpm.in`. |
| F12 | Added `[SPINDLE_0]` limits (24000 fwd / 300 rev) so motion clamps S words, mirroring `limit1.spindle`. | Certain | Done. |

### 3.4 Cleanup / information (not changed)

- `lib/_post_console.hal`, `lib/_mql.hal` reference the old Mesa `hm2_7i76e`; not sourced. M178–M180 (MQL) and M111–M120 (carousel) set signals that only exist in those/commented files and fail if called.
- `MDI_COMMAND = M13` (17) only works with `REMAP=M13` (carousel disabled).
- `atc_tctemp.ngc` runs `G92.1` (clears any G92 offset at every tool change) and `G53 G0 Z0 X0` before going to the MTC position (unneeded X move).
- PID components are computed every cycle but unused in CSP (harmless).
- `components/carousel.comp` will need `halcompupdate` before it can be built on 2.10 (not built today).
- Runtime files were committed (`__pycache__`, `lib/grootec.log`); now ignored. `.vcp_persistent_data.pickle`, `linuxcnc.var`, `tool.tbl`, `position.txt` stay tracked on purpose (untracking would delete them on pull).
- Possible next steps on 2.10: `HOME_LATCH_DIST`, S-curve planning (`[TRAJ]MAX_LINEAR_JERK`), drive-internal homing / drive software limits in lcec (`enableHM`, `srv-sw-limit-*`).

---

## 4. Changes on the branch

| File | Change |
|---|---|
| `grootec.ini` | PB keys (`DRO_DISPLAY`, `OFFSET_COLUMNS`, `TOOL_TABLE_COLUMNS`, `KEYBOARD_JOG = false`, `ATC_TAB_DISPLAY = 0`), `[TRAJ]AXES = 4`, explicit RS274NGC options instead of `FEATURES`, `[SPINDLE_0]`, Y `FERROR` 10, `HOME_SEARCH_DIST`, Z `SRV_PPREV`, obsolete keys removed, MDI 04/08 |
| `lib/realtimecomponents.hal` | `conv_*` renames, `comp.spindlemoving`, `or.spindlebusy` |
| `lib/spindle.hal` | drawbar/status interlock on speed feedback |
| `lib/halui.hal` | Z is-homed fix, A is-homed + A select |
| `lib/postgui.hal` | spindle RPM to Probe Basic |
| `lib/ethercat-conf.xml` | `sync0Shift` 500 µs on the five servo drives |
| `components/groot_error.comp` | 2.10 `_set()` API with 2.9 fallback, missing init |
| `python/stdglue.py` | LinuxCNC master version |
| `custom_probebasic.py` | guarded widget access |
| `subroutines/` | 56 PB macros updated, 4 added, `on_abort`, `tool_touch_off`, `atc_tctemp` fixed, `go_to_mtc` new |
| `m_codes/M130–M133` | signal names |
| `scripts/migrate-to-lcnc-2.10.sh` | system migration script (section 5) |
| `.gitignore`, `README.md` | |

Kept unchanged on purpose: `atc_tctemp.ngc` logic, `m13.ngc` (your pin P3), `spindle_*.ngc`, `tool.tbl`, all homing offsets/velocities, PID values, all E-stop logic.

---

## 5. Migration script

```
git fetch && git checkout claude/project-thread-zd8tgf
sudo ./scripts/migrate-to-lcnc-2.10.sh --dry-run     # review
sudo ./scripts/migrate-to-lcnc-2.10.sh               # asks before each phase
```

Phases: pre-flight (Debian bookworm/trixie, PREEMPT_RT, LinuxCNC not running, pending reboot, duplicate tools,
source-built EtherCAT master, pip installs shadowing apt) → backup (`~/grootec-migration-backup-<ts>`: `/etc/apt`,
`/etc/ethercat.conf`, config tarball, package list, `ethercat slaves -v`) → LinuxCNC (buildbot `master-uspace`,
key fingerprint shown and confirmed, apt pin so Debian's own 2.9.4 cannot win; `-dev` for halcompile) →
EtherCAT (`ethercat-master` + `linuxcnc-ethercat` from the lcec repo, old openSUSE source disabled,
`MASTER0_DEVICE`/`DEVICE_MODULES` preserved, udev rule) → Probe Basic (official repo installer, then apt) →
config (stdglue sync, `halcompile --install groot_error.comp`, M-code permissions, INI checks) →
smoke test (16 EtherCAT slaves, HAL modules load).

Options: `--linuxcnc 2.9` (latest stable instead; use `main` config), `--lcec-from-source`,
`--remove-pip-installs`, `--skip-*`, `--yes`, `--config-dir`, `--user`. Log in `/var/log/grootec-migration-*.log`.

Tested: `bash -n`, shellcheck (no warnings), full `--dry-run` on a simulated bookworm host. **Not** run against
real repositories (the review environment cannot reach buildbot2, the lcec apt repo or repository.qtpyvcp.com).

---

## 6. What was verified, and how

| Check | Result |
|---|---|
| `groot_error.comp` through LinuxCNC **master** halcompile + `gcc -fsyntax-only` with master headers | compiles; original fails with `lvalue required` |
| same with **v2.9.10** halcompile + headers | compiles |
| `conv_*` names in master and pre2 `src/hal/components/Submakefile` | renamed in both |
| halui / motion / xhc-whb04b-6 / ilowpass pin names and types in master | match the config |
| lcec v1.49.0 pin names for every device used | all present |
| PB required INI keys, widget names, macro diffs | against probe_basic main @ 8fc1c41 |
| Every `subroutines/*.ngc` sub name equals its file name | yes (m23/m26 are empty upstream files) |
| Every HAL pin prefix belongs to a loaded instance | yes |
| `ethercat-conf.xml` well-formed | yes |

Not verified: running HAL, the GUI, pin *types* between qtpyvcp and 2.10 components (e.g. `time.pb.*` are `uint`
in 2.10) [Guessing — PB uses the same nets in its own config], anything on the machine.

---

## 7. Commissioning checklist (first start on 2.10)

1. `ethercat slaves` → 16 slaves, all OP after LinuxCNC starts; `halcmd show pin lcec.0.dc-sync-converged` true.
2. Start from a terminal; no HAL errors. E-stop: external, pendant reset button, EtherCAT cable pull → machine off.
3. Home each axis once by hand with a finger on E-stop; then home-all. Check Y squaring (`HOME_OFFSET` unchanged).
4. Following error: jog Y at full rapid; with `FERROR = 10` there must be no f-error. `halcmd show pin joint.1.f-error`.
5. Dial indicator: command X/Y/Z 100.000 mm, compare (finding F8).
6. Spindle: M3 S6000, M5; during coast-down the drawbar button must **not** open; status light off until < 30 rpm.
7. Tool length: T<n> M6 with a tool; then deliberately with no contact → must abort, offset unchanged.
8. Probe macros: one X- probe on a block; then probe with no part → must abort.
9. Abort a running program in G55 → still G55 afterwards.
10. Pendant: w-home → MTC position; Z/A homed LEDs correct.
11. Fix tool numbers T253/T260/T269 before the tool table is saved for the first time.

## 8. Rollback

```
sudo systemctl stop ethercat
sudo tar -C / -xzf ~/grootec-migration-backup-<ts>/etc-apt.tgz     # old apt sources
sudo rm -f /etc/apt/sources.list.d/linuxcnc-buildbot.list /etc/apt/preferences.d/90-linuxcnc-buildbot.pref
sudo apt update && sudo apt install --allow-downgrades linuxcnc-uspace=<old version from package-versions.txt> linuxcnc-uspace-dev=<same>
git checkout main && sudo halcompile --install components/groot_error.comp
```
or: keep a `main` checkout in a second directory and run this branch's script against it:
`sudo ./scripts/migrate-to-lcnc-2.10.sh --linuxcnc 2.9 --config-dir ~/linuxcnc/configs/grootec-main --skip-probe-basic`
(installs the latest 2.9.x and the legacy lcec build; the INI-key warnings in phase 5 are expected there).

## 9. Sources

- LinuxCNC tags/branches: https://github.com/LinuxCNC/linuxcnc (v2.10.0-pre2, v2.9.10)
- Updating notes 2.10 (master): `docs/src/getting-started/updating-linuxcnc.adoc`
- HAL API migration: `docs/src/hal/comp.adoc` ("Migrating to the new HAL API"), `src/hal/utils/halcompile.g`
- INI reference / homing: `docs/src/config/ini-config.adoc`, `ini-homing.adoc`; trivkins: `docs/src/man/man9/kins.9.adoc`
- 2.10 buildbot apt line: https://www.forum.linuxcnc.org/9-installing-linuxcnc/55729-script-to-update-2-9-x-iso-to-use-linuxcnc-version-2-10-master-branch
- linuxcnc-ethercat: https://github.com/linuxcnc-ethercat/linuxcnc-ethercat (README install, `documentation/deasda.md`, `documentation/changes.md`, `.github/workflows/release.yml`)
- EtherLab master: https://gitlab.com/etherlab.org/ethercat
- Probe Basic: https://github.com/kcjengr/probe_basic (`configs/probe_basic/pb_required_ini_settings.ini`, `docs_src/source/probe_basic_apt_*_install.rst`), https://kcjengr.github.io/probe_basic/
