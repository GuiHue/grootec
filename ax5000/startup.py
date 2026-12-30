#!/usr/bin/env python3
"""Turn a drive startup list into ax-startup.xml, which lcec sends to the AX5000 at every bus start.

  ./startup.py ax-startup.template.xml     what is still missing (TODO)
  ./startup.py twincat-export.xml          check, set the bus-side values, write ax-startup.xml
  options: --drive AX5106|AX5206   --mains 230|400

Input is the TwinCAT startup list (EtherCATMailbox/SoE/InitCmds) or the filled-in template, same format.
Overwritten in every case, because lcec needs exactly this:
  S-0-0015/16/24 telegram, S-0-0032 velocity mode, S-0-0001/2 1 ms cycle
Lowered for the first tests (remove with --no-limits once the axis runs):
  S-0-0091 speed limit 500 rpm at the motor, P-0-0092/93 current limit 3.2 A
"""
import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET

OUT = 'ax-startup.xml'
RPM = 2**30 / 60000          # S-0-0091 is in rev / (2^30 ms)
TEST_RPM, TEST_MA = 500, 3200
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
    'P-0-0216': ('Max DC link voltage', 'V', 10, 2, 680, 'max'),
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


def load(path):
    """List of [transition, drive, idn, comment, bytes or None for TODO]"""
    cmds = []
    for el in ET.parse(path).iter():
        if el.tag.split('}')[-1] != 'InitCmd' or not text(el, 'IDN'):
            continue
        data = re.sub(r'\s', '', text(el, 'Data'))
        what = f"{name(int(text(el, 'IDN'), 0))} {text(el, 'Comment')}"
        trans = text(el, 'Transition')
        if trans not in ('IP', 'PS', 'SO'):
            sys.exit(f'{what}: transition "{trans}" is not supported by lcec')
        try:
            raw = None if data.upper() == 'TODO' else bytes.fromhex(data)
        except ValueError:
            sys.exit(f'{what}: data is not hex: {data[:40]}')
        if raw == b'':
            sys.exit(f'{what}: no data')
        cmds.append([trans, int(text(el, 'DriveNo') or 0), int(text(el, 'IDN'), 0), text(el, 'Comment'), raw])
    if not cmds:
        sys.exit(f'{path}: no SoE startup commands (InitCmd with IDN) found')
    return cmds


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


def check(cmds, args):
    errors, warnings = [], []
    print('Motor data against the CHA-32A-50 data sheet (channel A):')
    for n, (label, unit, factor, size, want, how) in MOTOR.items():
        cmd = find(cmds, 0, n)
        target = f'data sheet {want} {unit} = {le(round(want * factor), size).hex()}'
        if cmd is None or cmd[4] is None:
            errors.append(f'{n} {label}: missing ({target})')
            continue
        got = num(cmd) / factor
        bad = {'max': got > want * 1.001, 'equal': got != want, 'near': abs(got / want - 1) > 0.1}[how]
        print(f"  {n} {label:31} {got:g} {unit}{'   <-- ' + target if bad else ''}")
        if bad:
            errors.append(f'{n} {label}: {got:g} {unit}, {target}. Other motor?')
    for n, label in NEEDED.items():
        cmd = find(cmds, 0, n)
        if cmd is None or cmd[4] is None:
            errors.append(f'{n} {label}: missing')
    for c in cmds:
        if c[4] is None and name(c[2]) not in MOTOR and not (c[1] == 0 and name(c[2]) in NEEDED):
            errors.append(f'{name(c[2])} {c[3]} (drive {c[1]}): still TODO, fill in or delete the entry')

    def raw(n):
        cmd = find(cmds, 0, n)
        return cmd[4] if cmd and cmd[4] else None

    if raw('P-0-0053'):
        print('  motor name:', raw('P-0-0053')[4:].rstrip(b'\0').decode('latin1'))
    if raw('P-0-0054'):
        drive = raw('P-0-0054')[4:].rstrip(b'\0').decode('latin1')
        print('  drive name:', drive)
        if not drive.startswith(args.drive):
            errors.append(f'P-0-0054: list is for {drive}, not for {args.drive} (option --drive)')
    if raw('P-0-0150') and len(raw('P-0-0150')) != 228:
        errors.append(f"P-0-0150: {len(raw('P-0-0150'))} bytes, 228 expected")
    if raw('P-0-0057'):
        print(f"  commutation offset: {int.from_bytes(raw('P-0-0057'), 'little') / 100:g} deg")
    if raw('P-0-0201'):
        volt = int.from_bytes(raw('P-0-0201'), 'little') / 10
        if volt != args.mains:
            errors.append(f'P-0-0201: list says {volt:g} V mains, you said --mains {args.mains}')
    if raw('P-0-0060') and not any(raw('P-0-0060')):
        warnings.append('P-0-0060 = 0: the drive does not control the holding brake')
    if not find(cmds, 0, 'P-0-0010'):
        warnings.append('P-0-0010 feature flags missing: they set the meaning of other values, take them from the same export')
    return errors, warnings


def fix(cmds, args):
    for ch in range(2 if args.drive.startswith('AX52') else 1):
        put(cmds, ch, 'S-0-0015', 'Telegram type', le(7, 2))
        # must match lcec: status word (implicit), position 51, torque 84, diagnostic number 390
        put(cmds, ch, 'S-0-0016', 'AT list', idn_list(51, 84, 390))
        put(cmds, ch, 'S-0-0024', 'MDT list', idn_list(36))
        put(cmds, ch, 'S-0-0032', 'Operation mode: velocity', le(2, 2))
    put(cmds, 0, 'S-0-0001', 'Tncyc 1 ms', le(1000, 2))
    put(cmds, 0, 'S-0-0002', 'Tscyc 1 ms', le(1000, 2))
    if args.limits:
        limit = round(TEST_RPM * RPM)
        cmd = find(cmds, 0, 'S-0-0091')
        put(cmds, 0, 'S-0-0091', 'Bipolar velocity limit', le(min(limit, num(cmd)) if cmd else limit, 4))
        for n in ('P-0-0092', 'P-0-0093'):
            cmd = find(cmds, 0, n)
            cmd[4] = le(min(TEST_MA, num(cmd)), len(cmd[4]))


def write(cmds, source):
    out = ('<?xml version="1.0" encoding="ISO-8859-1"?>\n'
           f'<!-- GENERATED by startup.py from {os.path.basename(source).replace("--", "__")}, do not edit -->\n'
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
    with open(OUT, 'w', encoding='latin1') as f:
        f.write(out + '</InitCmds></SoE></EtherCATMailbox>\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('list')
    ap.add_argument('--drive', default='AX5106', choices=['AX5106', 'AX5206'])
    ap.add_argument('--mains', type=float, default=230, help='mains voltage the drive is connected to')
    ap.add_argument('--no-limits', dest='limits', action='store_false', help='keep speed and current limits of the list')
    args = ap.parse_args()
    if os.path.abspath(args.list) == os.path.abspath(OUT):
        sys.exit(f'{OUT} is the output, give the original list')
    if os.path.exists(OUT):
        os.remove(OUT)      # never leave an old list behind when the new one is refused
    cmds = load(args.list)
    errors, warnings = check(cmds, args)
    for w in warnings:
        print('WARNING', w)
    if errors:
        print(f'\nNOT written, {len(errors)} open point(s):')
        for e in errors:
            print('  ' + e)
        return 1
    fix(cmds, args)
    write(cmds, args.list)
    print(f'\n{OUT} written: {len(cmds)} parameters' +
          (f', limited to {TEST_RPM} rpm and {TEST_MA / 1000:g} A for the first tests' if args.limits else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
