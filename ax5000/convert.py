#!/usr/bin/env python3
"""Turn a TwinCAT export of an AX5000 into the two files lcec needs.

  ./convert.py export/hw1.xml hw1     writes ethercat-hw1.xml and startup-hw1.xml

Input: TwinCAT 3, EtherCAT master > "Export Configuration File" (EtherCATConfig). The startup list of the
drive alone (EtherCATMailbox/SoE/InitCmds) works too, the DC times are then defaults.

The parameters go through unchanged and in the same order, except for what lcec needs differently:
  S-0-0015/16/24 telegram, S-0-0032 velocity mode, S-0-0001/2 1 ms cycle
and, for the first tests (--no-limits keeps the value of the export):
  S-0-0091 speed limit 500 rpm at the motor
"""
import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET

RPM = 2**30 / 60000          # S-0-0091 is in rev / (2^30 ms)
TEST_RPM = 500
CYCLE = 1_000_000            # ns, SERVO_PERIOD in common.inc
# device types of the lcec driver, pin prefix of channel A
TYPES = {**dict.fromkeys(('AX5101', 'AX5103', 'AX5106', 'AX5112', 'AX5118'), 'lcec.0.ax'),
         **dict.fromkeys(('AX5203', 'AX5206'), 'lcec.0.ax.ch0')}
BLOCK = 8192                 # read size of lcec_conf


def idn(name):
    kind, pset, num = name.split('-')
    return (0x8000 if kind == 'P' else 0) | int(pset) << 12 | int(num)


def name(n):
    return f"{'P' if n & 0x8000 else 'S'}-{n >> 12 & 7}-{n & 0xfff:04d}"


def le(value, size):
    return int(value).to_bytes(size, 'little')


def idn_list(*numbers):
    data = b''.join(le(n, 2) for n in numbers)
    return le(len(data), 2) * 2 + data


# Motor data CHA-32A-50 (Harmonic Drive data sheet, CHA-32A with C1024 encoder, same winding).
# name: (text, unit, factor to raw, bytes, expected, how to compare)
MOTOR = {
    'S-0-0109': ('Motor peak current', 'A', 1000, 4, 9.8, 'max'),
    'S-0-0111': ('Motor continuous stall current', 'A', 1000, 4, 3.2, 'max'),
    'S-0-0113': ('Maximum motor speed', 'rpm', 1, 4, 4800, 'max'),
    'P-0-0051': ('Number of pole pairs', '', 1, 2, 6, 'equal'),
    'P-0-0055': ('Motor EMF', 'mV/rpm', 10, 2, 37.0, 'near'),
    'P-0-0216': ('Max DC link voltage', 'V', 10, 2, 680, 'warn'),
}
# Needed, but only TwinCAT (or a measurement) can deliver the value.
NEEDED = {
    'P-0-0053': 'Configured motor type', 'P-0-0054': 'Configured drive type',
    'P-0-0057': 'Electrical commutation offset', 'P-0-0060': 'Motor brake',
    'P-0-0066': 'Electric motor model (R, L)', 'P-0-0092': 'Configured channel peak current',
    'P-0-0093': 'Configured channel current', 'P-0-0150': 'Feedback 1 type (HIPERFACE encoder)',
    'P-0-0201': 'Nominal mains voltage', 'P-0-0204': 'Power management control word',
    'S-0-0100': 'Velocity loop gain', 'S-0-0101': 'Velocity loop integral time',
    'S-0-0106': 'Current loop gain', 'S-0-0107': 'Current loop integral time',
}


def text(cmd, tag):
    for child in cmd:
        if child.tag.split('}')[-1] == tag:
            return (child.text or '').strip()
    return ''


def slave_of(path):
    """The AX5000 in the export: XML element that holds its startup commands"""
    root = ET.parse(path).getroot()
    drives = [x for x in root.iter('Slave') if 'AX5' in (x.findtext('Info/ProductRevision') or x.findtext('Info/Name') or '')]
    if len(drives) > 1:
        sys.exit(f'{path}: {len(drives)} AX5000 in the export, export a bus with only one')
    if root.tag == 'EtherCATConfig' and not drives:
        sys.exit(f'{path}: no AX5000 in this export')
    return drives[0] if drives else root


def load(slave):
    """List of [transition, drive, idn, comment, bytes]"""
    cmds = []
    for el in slave.iter('InitCmd'):
        if not text(el, 'IDN'):
            continue
        what = f"{name(int(text(el, 'IDN'), 0))} {text(el, 'Comment')}"
        trans = [t.text for t in el.findall('Transition')]
        if len(trans) != 1 or trans[0] not in ('IP', 'PS', 'SO'):
            sys.exit(f'{what}: transition {trans} is not supported by lcec')
        if text(el, 'OpCode') not in ('', '3'):
            continue                                     # a read, nothing to send
        try:
            raw = bytes.fromhex(re.sub(r'\s', '', text(el, 'Data')))
        except ValueError:
            sys.exit(f"{what}: data is not hex: {text(el, 'Data')[:40]}")
        if not raw:
            sys.exit(f'{what}: no data')
        cmds.append([trans[0], int(text(el, 'DriveNo') or 0), int(text(el, 'IDN'), 0), text(el, 'Comment'), raw])
    if not cmds:
        sys.exit('no SoE startup commands (InitCmd with IDN) found')
    return cmds


def dc_of(slave):
    """AssignActivate, SYNC0 cycle and shift as TwinCAT writes them to the drive (registers 0x980, 0x9A0)"""
    regs = {text(c, 'Ado'): bytes.fromhex(text(c, 'Data')) for c in slave.iter('InitCmd')
            if text(c, 'Ado') in ('2432', '2464') and [t.text for t in c.findall('Transition')] == ['PS']}
    if len(regs) < 2:
        print('WARNING no DC times in this file, using 0x0730 and 250 us')
        return 0x730, 250000, 0
    assign, sync0 = int.from_bytes(regs['2432'][:2], 'little'), int.from_bytes(regs['2464'][:4], 'little')
    if not assign & 0x100 or not assign & 0x200 or not sync0 or CYCLE % sync0:
        sys.exit(f'DC setting not usable: AssignActivate {assign:#06x}, SYNC0 {sync0} ns')
    return assign, sync0, int(slave.findtext('DC/ShiftTime') or 0)


def find(cmds, drive, n):
    hits = [c for c in cmds if c[1] == drive and c[2] == idn(n)]
    return hits[-1] if hits else None


def put(cmds, drive, n, comment, raw):
    hits = [c for c in cmds if c[1] == drive and c[2] == idn(n)]
    for cmd in hits:
        cmd[4] = raw
    if not hits:
        cmds.append(['PS', drive, idn(n), comment, raw])


def num(cmd):
    return int.from_bytes(cmd[4], 'little')


def check(cmds, drive_type):
    errors, warnings = [], []
    print('Motor data against the CHA-32A-50 data sheet (channel A):')
    for n, (label, unit, factor, size, want, how) in MOTOR.items():
        cmd = find(cmds, 0, n)
        target = f'data sheet {want} {unit} = {le(round(want * factor), size).hex()}'
        if cmd is None:
            errors.append(f'{n} {label}: missing ({target})')
            continue
        got = num(cmd) / factor
        bad = {'max': got > want * 1.001, 'warn': got > want * 1.001, 'equal': got != want, 'near': abs(got / want - 1) > 0.1}[how]
        print(f"  {n} {label:31} {got:g} {unit}{'   <-- ' + target if bad else ''}")
        if bad:
            (warnings if how == 'warn' else errors).append(f'{n} {label}: {got:g} {unit}, {target}')
    for n, label in NEEDED.items():
        cmd = find(cmds, 0, n)
        if cmd is None:
            errors.append(f'{n} {label}: missing')

    def raw(n):
        cmd = find(cmds, 0, n)
        return cmd[4] if cmd else None

    if raw('P-0-0053'):
        print('  motor name:', raw('P-0-0053')[4:].rstrip(b'\0').decode('latin1'))
    if raw('P-0-0054'):
        drive = raw('P-0-0054')[4:].rstrip(b'\0').decode('latin1')
        print('  drive name:', drive)
        if not drive.startswith(drive_type):
            errors.append(f'P-0-0054: list is for {drive}, the drive in the export is {drive_type}')
    if raw('P-0-0150') and len(raw('P-0-0150')) != 228:
        errors.append(f"P-0-0150: {len(raw('P-0-0150'))} bytes, 228 expected")
    if raw('P-0-0057'):
        print(f"  commutation offset: {int.from_bytes(raw('P-0-0057'), 'little') / 100:g} deg")
    if raw('P-0-0201'):
        print(f"  mains voltage the drive expects: {int.from_bytes(raw('P-0-0201'), 'little') / 10:g} V")
    if raw('P-0-0060') and not any(raw('P-0-0060')):
        warnings.append('P-0-0060 = 0: the drive does not control the holding brake')
    return errors, warnings


def fix(cmds, drive_type, limits):
    for ch in range(2 if drive_type.startswith('AX52') else 1):
        put(cmds, ch, 'S-0-0015', 'Telegram type', le(7, 2))
        # must match lcec: status word (implicit), position 51, torque 84
        put(cmds, ch, 'S-0-0016', 'AT list', idn_list(51, 84))
        put(cmds, ch, 'S-0-0024', 'MDT list', idn_list(36))
        put(cmds, ch, 'S-0-0032', 'Operation mode: velocity', le(2, 2))
    put(cmds, 0, 'S-0-0001', 'Tncyc 1 ms', le(1000, 2))
    put(cmds, 0, 'S-0-0002', 'Tscyc 1 ms', le(1000, 2))
    if limits:
        limit = round(TEST_RPM * RPM)
        cmd = find(cmds, 0, 'S-0-0091')
        put(cmds, 0, 'S-0-0091', 'Bipolar velocity limit', le(min(limit, num(cmd)) if cmd else limit, 4))


def write_startup(cmds, path, source):
    out = ('<?xml version="1.0" encoding="ISO-8859-1"?>\n'
           f'<!-- GENERATED by convert.py from {os.path.basename(source).replace("--", "__")}, do not edit -->\n'
           '<EtherCATMailbox><SoE><InitCmds>\n')
    for trans, drive, n, comment, raw in cmds:
        comment = re.sub(r'[^\w .,:()/+-]', ' ', comment, flags=re.ASCII)
        item = (f'<InitCmd><Transition>{trans}</Transition><Comment>{name(n)} {comment}</Comment>'
                f'<Timeout>0</Timeout><OpCode>3</OpCode><DriveNo>{drive}</DriveNo><IDN>{n}</IDN>'
                f'<Elements>64</Elements><Attribute>0</Attribute><Data>{raw.hex()}</Data></InitCmd>\n')
        # lcec_conf reads blocks of 8192 bytes and would cut a number or hex string in two at the border
        room = BLOCK - len(out) % BLOCK
        if len(item) > room:
            out += ' ' * (room - 1) + '\n'
        out += item
    with open(path, 'w', encoding='latin1') as f:
        f.write(out + '</InitCmds></SoE></EtherCATMailbox>\n')


def write_conf(drive_type, dc, path, startup, source):
    assign, sync0, shift = dc
    with open(path, 'w') as f:
        f.write(f"""<masters>
  <!-- GENERATED by convert.py from {os.path.basename(source).replace("--", "__")}, do not edit.
       Bench test: the drive is the ONLY slave on this bus. Not for the mill (its config expects 16 slaves). -->
  <master idx="0" appTimePeriod="{CYCLE}" refClockSyncCycles="-1">
    <slave idx="0" type="{drive_type}" name="ax">
      <!-- motor, feedback and controller data, sent at every bus start -->
      <initCmds filename="{startup}"/>
      <!-- assignActivate is hex. sync1Cycle is the 1 ms cycle minus sync0Cycle. -->
      <dcConf assignActivate="{assign:x}" sync0Cycle="{sync0}" sync0Shift="{shift}" sync1Cycle="{CYCLE - sync0}" sync1Shift="0"/>
    </slave>
  </master>
</masters>
""")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('export')
    ap.add_argument('name', help='ending of the two output files')
    ap.add_argument('--no-limits', dest='limits', action='store_false', help='keep the speed limit of the export')
    args = ap.parse_args()
    conf, startup = f'ethercat-{args.name}.xml', f'startup-{args.name}.xml'
    for f in (conf, startup):
        if os.path.exists(f):
            os.remove(f)      # never leave an old list behind when the new one is refused
    slave = slave_of(args.export)
    cmds = load(slave)
    revision = slave.findtext('Info/ProductRevision') or ''
    if not revision and find(cmds, 0, 'P-0-0054'):
        revision = find(cmds, 0, 'P-0-0054')[4][4:].decode('latin1')
    drive_type = revision[:6]
    print(f'Drive: {revision}')
    if drive_type not in TYPES:
        sys.exit(f'"{drive_type}" is not in the lcec driver ({", ".join(TYPES)})')
    errors, warnings = check(cmds, drive_type)
    for w in warnings:
        print('WARNING', w)
    if errors:
        print(f'\nNOT written, {len(errors)} open point(s):')
        for e in errors:
            print('  ' + e)
        return 1
    dc = dc_of(slave)
    before = {(c[1], c[2]): c[4] for c in cmds}
    fix(cmds, drive_type, args.limits)
    print('Changed for lcec, everything else as exported:')
    for _, ch, n, comment, raw in cmds:
        old = before.get((ch, n))
        if old != raw:
            print(f"  ch{ch} {name(n)} {comment:26} {old.hex() if old else '-'} -> {raw.hex()}")
    write_startup(cmds, startup, args.export)
    write_conf(drive_type, dc, conf, startup, args.export)
    print(f'\n{startup}: {len(cmds)} parameters\n{conf}: DC {dc[0]:#06x}, SYNC0 {dc[1]} ns, shift {dc[2]} ns'
          f'\nPIN in the ini: {TYPES[drive_type]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
