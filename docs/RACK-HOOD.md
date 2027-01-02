# Hood of the tool rack: ESP32 and stepper driver

State: Dec 27, 2026. **Design only.** The control was tested against a simulated motor and hood, the firmware was built and started in
an emulator. No board, motor or switch has been tried.

| File | Content |
|---|---|
| `firmware/rack_hood/main/hood.h` | state machine, ramp and step generator, no ESP32 code |
| `firmware/rack_hood/main/main.cpp`, `tmc2209.h` | pins, timer, watchdog, driver over UART (ESP-IDF 5.5) |
| `firmware/rack_hood/test/test_hood.cpp` | test with simulated hood and faults |
| `lib/rack-chain/rack_chain.hal` | proposed channels and signals |

## Signals

| Signal | Meaning |
|---|---|
| open, close (to the rack) | Level signals. The hood moves while one is on, and stops with a ramp when both are off. |
| is open, is closed (from the rack) | Hood stands still, controller agrees, **and the end switch is on**. |
| ok (from the rack) | HIGH = no error. A broken wire, no supply or a dead ESP32 reads as an error. |

Board Rev A and B: a gate on the board (74LVC1G08) combines the controller's signal with the end switch, so a software fault
cannot report "open" while the switch is off. Board Rev C has no such gate (decided Dec 27, 2026, to make room): there only the
firmware ties "is open" and "is closed" to the end switch. A switch that is stuck on is found by the firmware when the hood leaves
it, not before.

## Board revisions and sensors

`REV_C` in `main.cpp` selects the board. One binary does not fit both.

| | Rev A, B | Rev C |
|---|---|---|
| Inputs at the ESP32 | inverted by a Schmitt trigger, LOW = 24 V on the wire | dividers, HIGH = 24 V on the wire, no pull in the chip |
| Sensor kind | PNP, normally open, fixed | plug-in jumpers on the front: J2 "NPN \| PNP", J3 "Öffner \| Schließer" (normally closed \| normally open) |
| Commands open, close | GPIO4, GPIO5 | GPIO38, GPIO39 |
| GPIO18 | free | reads J3: HIGH = normally closed. No jumper reads as normally open |
| GPIO9 | free | reads J2 over a divider: HIGH = pull resistors at 24 V = NPN |
| GPIO8 | free | output POL: HIGH = invert the place sensors (NPN xor normally closed) |

On the 9 place board the two hood switches are always PNP and have their own jumper J4 "Haube Schliesser | Oeffner"
(GPIO10, HIGH = normally closed; `HOOD_JUMPER` in main.cpp). J4 does not choose the kind: that is fixed in the firmware
(`HOOD_SWITCHES_NC`, normally closed), and J4 is only compared with it. A missing or wrong jumper gives error 7. Until Jan 2, 2027
the jumper chose the kind, and a missing one reported "open" with the hood closed and no error. For other switches change
`HOOD_SWITCHES_NC` and J4 together. With normally closed switches
(Omron TL-W3MB2) a broken wire reads as "actuated"; the firmware reports an error once both switches are on for 50 ms, so a
break at the far switch shows at once and a break at the near switch when the hood arrives at the other end.

J2 and J3 apply to the nine place inputs together (on the 8 place board also to the 2 hood switches), and each is set to what is printed on the
sensor: no thinking about levels. J2 switches the pull resistors in hardware. The firmware reads both jumpers and works out
whether "actuated" is HIGH or LOW on the wire. For the places it tells the XOR gates in front of the shift register and the
green LEDs through POL, so `rack_chain` always sees "tool is there" as 1; for the hood switches it inverts by itself. Until the
firmware runs, a resistor holds POL low (PNP normally open). Without a jumper on J2 the inputs float and nothing is valid.

With normally closed sensors (PNP or NPN) a broken wire or a sensor without supply reads as "on": a place then reports a tool that is not there,
and a hood switch reports its end. Both hood switches dead give error 2; one dead switch is found when the hood should leave it
(error 3) or reports the end too early. With normally open sensors a broken wire reads as "off" (error 4 at the hood).

**This is not a safety function.** LinuxCNC must check "is open" before the spindle moves over the rack, and "ok" as well.

## Behaviour

- Power-on: the motor stays off and nothing moves. The first command starts it.
- About 3.6 s per swing: ramp, braking 8 degrees before the end, slowly onto the switch, motor off after 0.3 s. Gravity holds the
  hood at both ends.
- Commands off on the way (for example E-stop switches DO1 off): stops within about 0.6 s and **holds with half the current**. If the
  24 V go as well, the hood falls to the nearer end.
- Power-on in the middle: runs slowly to the switch, because the position is unknown.

## Errors

The LED counts the number. Reset: both commands off for 0.2 s after the cause is gone. A command that is still on does not start the
hood again.

| Blinks | Cause |
|---|---|
| 1 | open and close at the same time |
| 2 | both end switches on |
| 3 | start switch is on again after 13 degrees: wrong direction, blocked, motor unplugged or switch stuck |
| 4 | end switch did not come: blocked, steps lost or cable broken |
| 5 | driver too hot, short circuit, or no answer (module missing, wrong type, UART on pin 5) |
| 6 | hood does not stay at its end switch |
| 7 | jumper J4 is missing or does not match the switches set in the firmware (9 place board) |

A blocked hood is noticed only when the switch is late. Until then the motor pushes with its full torque, at most about 5 s.

## Driver module

The TMC2209 sits on a plug-in module (StepStick format, 2 x 8 pins). Seen from the component side: EN top left, VM top right.

- **Never plug it in turned by 180 degrees.** 24 V then reach the DIR pin. This destroys the module; resistors in EN, STEP, DIR and
  UART are meant to protect the ESP32. Check with a multimeter first: the pin next to VM must be GND.
- Modules put the UART on pin 4 or pin 5 of the left row, depending on maker and solder jumpers. The board uses pin 4. For pin 5
  bridge JP1 on the back. Wrong pin = error 5, nothing breaks.
- Sense resistors must be 0.11 Ohm (marked R110 or R11), else the current is wrong. The potentiometer has no effect.
- The firmware accepts only a chip that reports version 0x21 (TMC2209, TMC2226). A TMC2208, A4988 or DRV8825 gives error 5.
- DIAG and INDEX pins at the end of the module stay free.
- Plug and unplug only without power.

## First start

1. Program the board on the bench: USB cable at the 4-pin header (5 V, D-, D+, 0 V), without 24 V.
   `python -m esptool --chip esp32s3 write_flash 0x0 rack-hood-firmware.bin`
2. Plug in the driver module with its heat sink, without power.
3. Motor current is 1.0 A rms (`RUN` in `main.cpp`). For a motor rated lower, set it lower.
4. Swing the hood by hand: "is open" and "is closed" must come at the ends.
5. Hood closed, command "open". Error 3 at once means the wrong direction: swap the wires A1 and A2, without power.
6. **Before the gantry passes over the rack:** command "close", wait until the motor is off, and check by hand that the hood
   lies on its closed stop. The switches trip about 1 to 3 degrees before the stops; the motor stops there and gravity must
   do the rest (calculated: about 0.5 Nm against 0.2 to 0.3 Nm of detent torque and friction, brushes not included, nothing
   measured). 3 degrees short lift the front roof edge by about 5 mm, and only 6.5 mm are free under the gantry. If the hood
   hangs, do not run the gantry over it: the firmware then needs an overtravel with low current and a fixed step count.
   Driving into the stop at 1 A is not released (the 6 mm belt is the weak point).

## Build and test

    cd firmware/rack_hood
    g++ -std=c++17 -O2 -Wall -Wextra -o /tmp/test_hood test/test_hood.cpp && /tmp/test_hood
    idf.py build
