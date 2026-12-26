# Hood of the tool rack: ESP32 and stepper driver

State: Dec 26, 2026. **Design only.** The control was tested against a simulated motor and hood, the firmware was built and started in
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

A gate on the board (74LVC1G08) combines the controller's signal with the end switch. A software fault can therefore not report
"open" while the switch is off. A switch that is stuck on is found by the firmware when the hood leaves it, not before.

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
| 5 | driver too hot, short circuit, or no answer |
| 6 | hood does not stay at its end switch |

A blocked hood is noticed only when the switch is late. Until then the motor pushes with its full torque, at most about 5 s.

## First start

1. Program the board on the bench: USB cable at the 4-pin header (5 V, D-, D+, 0 V), without 24 V.
   `python -m esptool --chip esp32s3 write_flash 0x0 rack-hood-firmware.bin`
2. Motor current is 1.0 A rms (`RUN` in `main.cpp`). For a motor rated lower, set it lower.
3. Swing the hood by hand: "is open" and "is closed" must come at the ends.
4. Hood closed, command "open". Error 3 at once means the wrong direction: swap the wires A1 and A2, without power.

## Build and test

    cd firmware/rack_hood
    g++ -std=c++17 -O2 -Wall -Wextra -o /tmp/test_hood test/test_hood.cpp && /tmp/test_hood
    idf.py build
