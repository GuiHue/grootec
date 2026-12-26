# Tool rack on RS232 (alternative to the 37-pole cable)

State: Dec 26, 2026. **Design only.** Driver and firmware were tested against each other in a simulation, with the real
firmware on a simulated ATmega328P. No terminal, no board and no cable has been tried. Nothing here is loaded by an ini file:
the new EK1100 and its terminals stay out of HAL and XML until they are fitted.

| File | Content |
|---|---|
| `components/rack_link.comp` | realtime component: EL6001 handshake and rack protocol |
| `firmware/rack_link/rack_link.ino` | firmware for the Arduino Nano on the rack's board |
| `firmware/rack_link/test/` | test of both, with faults (needs simavr, see the head of the file) |
| `lib/rack-serial/el6001.xml` | slave entry to copy into `ethercat-conf.xml` later |
| `lib/rack-serial/rack_serial.hal` | wiring terminal, component, signals |

## What goes over the serial line, and what does not

| Signal | Way |
|---|---|
| 8 place sensors, 8 two-colour LEDs | serial |
| cylinder Z1, Z2 and hood arms HL, HR | own wires to an EL1008, not through the controller |
| hood valve | stays at DO1 in the cabinet |

A fault in the firmware or on the serial line can therefore not report a wrong hood position. It can cost the
place information, and then a tool change must not start.

## Rules for macros and HAL

- `DI-RACK-occupied-N` and `DI-RACK-empty-N` are **both FALSE** without a link. Ask for the one that is needed: *empty* before a
  tool is put down, *occupied* before one is fetched. Never use "not occupied" as "empty".
- A broken sensor wire still reads as *empty*, exactly as with direct wiring. After putting a tool down, wait for *occupied*.
- `link-ok` needs fresh answers from the rack, so it covers both directions. It drops about 0.1 s after the wire rack to PC
  breaks, about 0.2 s after the wire PC to rack breaks (simulated).
- Rack without PC: all places blink red.

## Why not the ready-made driver

lcec 1.49 has a driver `EL6001`. It creates a serial port `/dev/lcec-...`, and a program outside of realtime would have to read
it. Its code was written without hardware; a later commit is called "hardware test fixes for Modbus". Here the terminal is a
`generic` slave with its fixed 22 byte process image, and `rack_link` does the handshake in the servo thread. No change to lcec
is needed.

## Terminal

The EL6001 comes **with RTS/CTS switched on** and then waits for wires that do not exist here. `el6001.xml` switches it off
(0x8000:01 = 0), and sets 38400 baud (0x8000:11 = 8) and 8N1 (0x8000:15 = 3). The baud rate must match `BAUD` in the firmware.
38400 because a 16 MHz Nano hits it within 0.2 %, 115200 only within 2 %. One telegram takes 1.8 ms, one is sent every 10 ms.

## Cable, D-Sub 15, 1:1

| Pin | Signal | In the cabinet |
|---|---|---|
| 1 | rack sends | EL6001 contact 5 (RxD) |
| 2 | rack receives | EL6001 contact 1 (TxD) |
| 3 | signal ground | EL6001 contact 3 (GND) |
| 4 | HR hood arm right | EL1008 |
| 5, 6 | Z1, Z2 cylinder | EL1008 |
| 7 | HL hood arm left | EL1008 |
| 9, 10, 11 | 0 V | 0 V |
| 14, 15 | +24 V | +24 V, fused |
| 8, 12, 13 | free | |

D-Sub 15 and not 9, so that the 24 V can never be plugged into the serial port of a PC. Plug and unplug without power only.
The end with contacts under voltage must be female.

## Firmware

Arduino IDE, board "Arduino Nano", processor "ATmega328P" (cheap copies: "Old Bootloader"). **Pull jumper JP1 for the upload**,
put it back afterwards: the RS232 chip and the USB chip share the Nano's receive pin.

## First start, later

1. Board alone on 24 V: 5 V at the Nano, all LEDs blink red.
2. Terminal fitted, slave and HAL file added: `halcmd show pin rack-link`, `state` = 3 and `link-ok` = TRUE.
   `state` stays 1: the terminal does not confirm the start. `telegrams` stands still: pins 1 and 2 swapped, baud rate, or JP1.
3. Hold steel in front of each sensor and compare the numbers. Check each LED.
4. Unplug the cable (power off), start again: `link-ok` = FALSE, no place occupied and none empty.
