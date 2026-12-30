# AX5000 bench test

Smallest LinuxCNC config that can turn the CHA-32A-50 on a Beckhoff AX5206: the drive alone on the bus, one rotary axis A
(gear 50). The mill's config is not touched and must not run at the same time.

**State:** runs in LinuxCNC 2.9.10 with the real lcec driver and a *simulated* drive. Never run on hardware.
The parameters are Guido's own TwinCAT exports from August 2025 (GuiHue/linuxcnctests, `TC3tests`). Guido says the motor turned in
TwinCAT; which of the six exports that was is not recorded.

| Start | Drive | Export |
|---|---|---|
| `linuxcnc ax5206-hw1.ini` | AX5206-0000-0011 (hardware 1) | `export/hw1.xml` = CHA32A-AX5206-Gen1-Velo-1ms-C1D |
| `linuxcnc ax5206-hw2.ini` | AX5206-0000-02xx (hardware 2) | `export/hw2.xml` = CHA32A-HWv2-velo2, taken from a -0215 |

Take the one that matches the type plate. Motor and encoder on channel A. Both lists expect **400 V mains**.

## Why the motor did not turn in August 2025

Found in the files that the TwinCAT to lcec converter had written (`TC3tests/*/ethercat-conf.xml` and `initCmds/`):

1. **The drive never got its parameters.** The startup files have an extra `<InitCmds>` around everything. lcec cannot read that:
   `lcec_conf` crashes (reproduced with lcec 1.49). Only `CHA32-Gen1-velo/ethercat-conf.xml` starts, because it has no startup file
   at all. Then the drive has no motor data, no encoder and no operation mode.
2. **No sync signals.** `assignActivate="1000"`, but TwinCAT writes 0x0730. The value is hex. 0x1000 switches SYNC0 and SYNC1 off.
3. **Nobody operates the drive.** `type="generic"` only passes the control word through. The sync bit (bit 10) must toggle every cycle,
   and bits 13 to 15 must be set. The `AX5206` driver of lcec does that, a generic slave needs its own HAL logic for it.

Points 1 and 2 are certain for these files. Which of them was live in the last test is not recorded.

## From TwinCAT to LinuxCNC

`./convert.py export/hw1.xml hw1` writes `ethercat-hw1.xml` and `startup-hw1.xml` (both are in the repo already).
For a new export: TwinCAT 3, EtherCAT master, "Export Configuration File". Position or velocity mode does not matter.

- The parameters go through unchanged and in the same order. The script prints every value it changes: telegram and velocity mode
  (the lcec driver only commands velocity), 1 ms cycle, and a speed limit of 500 rpm at the motor (60 deg/s) for the first tests.
  `--no-limits` keeps the exported speed limit. The current limits stay as exported (up to 9.4 A peak).
- DC times and `assignActivate` come from the export.
- It compares the motor data with the CHA-32A data sheet and refuses the list of another motor (LynxDrive).
- hw2 allows 875 V on the DC link, the motor data sheet says 680 V at most; hw1 has 680 V. Left as exported, only a warning.

The AX5000 does not keep the motor data. lcec sends the list at every bus start, before the drive goes to SAFEOP.

## Test steps

The first run can jump or run away. Motor bolted down, nothing on the output, no hand near it, hardware E-stop that cuts the
mains contactor or STO. The E-stop button on the screen is software only.

1. **Bus only, no mains, 24 V on, LinuxCNC closed:** `./read-drive.sh` (reads only). Note drive type and firmware.
2. **LinuxCNC without mains:** start the matching ini. `lcec.0.ax.slave-oper` must become TRUE.
   If not: `dmesg` and `./read-drive.sh`, which also works while LinuxCNC runs.
3. **With mains:** E-stop off, machine on. `lcec.0.ax.ch0.srv-enabled` TRUE, brake clicks, the motor holds.
4. Home (takes the position as 0, nothing moves), jog 0.1 deg, then 1 deg. "Following error" at once = wrong direction
   (try negative `SCALE`) or wrong commutation.
5. `test.ngc`.

## Known limits

- The position loop (P 10, feed forward 1) is in LinuxCNC. The mill's Delta drives close it in the drive.
- The driver reads the scaling (S-0-0079, S-0-0045, S-0-0046) *before* the startup list is sent. Check once that 10 deg are 10 deg.
- P-0-2000 (safety option) is 1 in hw1 and not set in hw2. It must match the card in the drive, otherwise the drive reports
  FDD4. An AX5801 card needs 3 and wired STO inputs.
- On the forum an AX5206 stayed in SAFEOP until the state change timeout in the IgH master was raised to 10 s (2019).
- `<idnConfig>` written directly into the XML is rejected by lcec 1.49 (parser bug, reproduced). Use the file.
- Homing on a sensor is not part of this test.

## Sources

- Driver: `src/devices/lcec_class_ax5.c` and `examples/initcmds` in linuxcnc-ethercat
- [S-0-0134 control word](https://infosys.beckhoff.com/content/1033/ax5000_idn_description/994816011.html)
- Forum: [AX5106 and AX5203 running, AX5125 not yet](https://forum.linuxcnc.org/ethercat/53274-linuxcnc-and-beckhoff-ax5000-servo-drives),
  [SAFEOP problem](https://forum.linuxcnc.org/ethercat/37643-ethercat-ax5206-stuck-in-safeop),
  [AX5801 card](https://www.mail-archive.com/etherlab-users@etherlab.org/msg03349.html)
