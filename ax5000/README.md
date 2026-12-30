# AX5000 bench test

Smallest LinuxCNC config that can turn one axis with a Beckhoff AX5000: the drive alone on the bus, one rotary axis A
(CHA-32A-50, gear 50). The mill's config is not touched and must not run at the same time.

**State:** runs in LinuxCNC 2.9.10 with the real lcec driver and a *simulated* drive. Never run on hardware.
No motor data are in here yet, so it does not start on purpose.

## Which drive

| | Motor CHA-32A-50 | AX5103 | **AX5106** | AX5206, per channel |
|---|---|---|---|---|
| continuous | 3.2 A | 3 A | 6 A (4.5 A on one phase) | 6 A |
| peak | 9.8 A | 7.5 A | 13 A | 13 A |

AX5106 is the smallest one that covers the motor. AX5103 would run it at about 94 % continuous and 77 % peak current.
AX5206 figures are from its class (6 A), check the type plate. `ax5206.ini` expects the motor on channel A.
230 V single phase is enough for full speed (EMF 37 V per 1000 rpm, 4800 rpm = 178 V).
The motor allows 680 V DC at most; the drive's default limit P-0-0216 is 875 V, so it has to be lowered.

## How the parameters get to the drive

The AX5000 does not keep the motor data, the master sends them at every bus start. `ethercat-ax5106.xml` does that with
`<initCmds filename="ax-startup.xml"/>`: lcec sends each entry in PREOP, before the drive goes to SAFEOP.
`ax-startup.xml` is written by `startup.py` and is missing until the list is complete. Then LinuxCNC refuses to start.

Two inputs, same format:

1. **Startup list exported from TwinCAT** (preferred). It contains everything, including the encoder block.
   `./startup.py export.xml --mains 230`
2. **`ax-startup.template.xml`**, every value `TODO`, for entering by hand. `./startup.py ax-startup.template.xml` lists what is
   missing and prints the raw value for the data sheet figures.

`startup.py` compares the list with the CHA-32A-50 data sheet, so a list of another motor (LynxDrive!) is refused. It then sets
what lcec needs (telegram, velocity mode, 1 ms) and limits the first tests to 500 rpm at the motor (60 deg/s) and 3.2 A.
Remove the limits later with `--no-limits`.

### What is needed

| IDN | Value | Known |
|---|---|---|
| S-0-0109 | motor peak current | 9.8 A |
| S-0-0111 | motor stall current | 3.2 A |
| S-0-0113 | max motor speed | 4800 rpm |
| P-0-0051 | pole pairs | 6 |
| P-0-0055 | EMF | 37 mV/rpm |
| P-0-0066 | winding R and L, phase to phase | 3.7 Ohm, 6.0 mH |
| P-0-0216 | max DC link voltage | 680 V at most |
| P-0-0201, P-0-0204 | mains voltage, power management (phase monitoring!) | depends on the supply |
| P-0-0150 | **encoder block, 228 bytes, HIPERFACE** | **only from TwinCAT**, layout not published |
| P-0-0057 | **commutation offset** | **only measured** (P-0-0160 / P-0-0166 in TwinCAT) |
| S-0-0106, S-0-0107 | current loop gain, integral time | TwinCAT calculates |
| S-0-0100, S-0-0101 | velocity loop gain, integral time | TwinCAT calculates |
| P-0-0060, P-0-0072, S-0-0206, S-0-0207 | brake and its delays | opens in 110 ms, closes in 70 ms, 24 V, 0.9 A |
| P-0-0053, P-0-0054, P-0-0092, P-0-0093 | motor and drive name, channel currents | TwinCAT |
| P-0-0010 | feature flags, change the meaning of other values | same export |

Motor figures: Harmonic Drive data sheet of the CHA-32A with C1024 encoder. The M1024 variant is not listed there.

## Test steps

A wrong commutation offset can make the motor run away. First runs: motor bolted down, nothing on the output, no hand near it,
hardware E-stop that cuts the mains contactor or STO. The E-stop button on the screen is software only.

1. **Bus only, no mains, 24 V on, LinuxCNC closed:** `./read-drive.sh` (reads only). Note drive type and firmware.
2. **TwinCAT:** jog the motor there first, with brake, then export the startup list of the drive.
3. `./startup.py export.xml --mains 230` until it writes `ax-startup.xml`.
4. **LinuxCNC without mains:** `linuxcnc ax5106.ini`. `lcec.0.ax.slave-oper` must become TRUE.
   Turn the output by hand if the brake allows it: `lcec.0.ax.enc-pos-abs` shows degrees.
5. **With mains:** E-stop off, machine on. `srv-enabled` TRUE, brake clicks, the motor holds.
6. Home (takes the position as 0, nothing moves), jog 0.1 deg, then 1 deg. "Following error" at once = wrong direction
   (try negative `SCALE`) or wrong commutation.
7. `test.ngc`.

If it fails: `srv-diag` (S-0-0390) and `./read-drive.sh` show the drive's error, `dmesg` the EtherCAT side.
On the forum an AX5206 stayed in SAFEOP until the state change timeout in the IgH master was raised to 10 s (2019).

## Known limits

- The lcec driver only commands velocity, so the position loop (P 10, feed forward 1) is in LinuxCNC. The mill's Delta drives close
  it in the drive.
- The driver reads the scaling (S-0-0079, S-0-0045, S-0-0046) *before* the startup list is sent. If the list changes one of
  these, restart LinuxCNC once and check that 10 deg are 10 deg.
- `<idnConfig>` written directly into the XML is rejected by lcec 1.49 (parser bug, reproduced). Use the file.
- AX5206: whether it reaches OP without a motor on channel B is open.
- Homing on a sensor is not part of this test.

## Sources

- AX5000 data: [electrical data](https://infosys.beckhoff.com/content/1033/ax5000_system_doku_hw2/578907659.html),
  [IDN list](https://infosys.beckhoff.com/content/1033/ax5000_idn_description/2083941387.html),
  [third-party motors](https://infosys.beckhoff.com/content/1033/ax5000_function_doku_hw2/19981666699.html)
- Driver: `src/devices/lcec_class_ax5.c` and `examples/initcmds` in linuxcnc-ethercat
- Forum: [AX5106 running with LinuxCNC](https://forum.linuxcnc.org/ethercat/53274-linuxcnc-and-beckhoff-ax5000-servo-drives) (timing taken
  from there), [SAFEOP problem](https://forum.linuxcnc.org/ethercat/37643-ethercat-ax5206-stuck-in-safeop)
