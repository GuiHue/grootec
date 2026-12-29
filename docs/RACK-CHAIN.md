# Tool rack on shift registers (ordinary digital terminals)

State: Dec 26, 2026. **Design only.** The driver was tested against a model of the board, no board, cable or terminal has been
tried. Nothing here is loaded by an ini file.

| File | Content |
|---|---|
| `components/rack_chain.comp` | realtime component: clocks the chain, checks every frame |
| `components/test/` | board model with faults, and the test |
| `lib/rack-chain/rack_chain.hal` | proposed channels and signals |

## Idea

- **Green** = tool in place. The place sensor switches it on the board. It works without LinuxCNC.
- **Red** = the one active place, set by `rack-chain.active` (1 to 8, 0 = none). An occupied active place shows both colours.
- The 8 sensors and 8 red LEDs go through two shift registers: 3 outputs, 1 input.
- The hood has its own wires and its own controller, see [RACK-HOOD.md](RACK-HOOD.md). A fault in the chain cannot report a wrong hood
  position.

## Cable, D-Sub 15, 1:1

| Pin | Signal | Proposed channel |
|---|---|---|
| 1 | clock | DO1 (EL2809) `dout-9` |
| 2 | data to the rack | DO1 `dout-10` |
| 3 | latch | DO1 `dout-11` |
| 4 | open the hood | DO1 `dout-12` |
| 5 | close the hood | DO1 `dout-13` |
| 6 | hood is open | DI1 (EL1018) `din-6` |
| 7 | hood is closed | DI1 `din-7` |
| 8 | data from the rack | DI1 `din-5` |
| 9, 10, 11 | 0 V | |
| 12 | hood without error | DI4 (EL1008) `din-3` |
| 13 | free | |
| 14, 15 | +24 V, fused, about 1 A | |

The channels are free in the configuration files. **Check at the machine** that nothing is wired to them, and that the E-stop
does not cut the 24 V of DO1: the link would drop with it. The rack and the terminals need the same 0 V.

## Speed

One bit takes 8 ms because of the 3 ms input filter of an EL1008. A frame takes 0.2 s and two frames must agree, so a sensor
arrives after 0.4 to 0.6 s (simulated). Place sensors do not need more. **Never use them to stop an axis.**

## Rules for macros and HAL

- `occupied-N` and `empty-N` are **both FALSE** without a link. Ask for the one that is needed, never for "not occupied".
- A broken wire between a sensor and the board reads as *empty*, as with direct wiring. After putting a tool down, wait for
  *occupied*.
- `link-ok` drops at most about 0.4 s after any of the four wires breaks, the return wire touches 24 V, or the rack loses its
  supply (simulated, all seven faults with four sensor patterns).

## Why not a decoder (one of eight)

It needs 3 address wires, enable and 1 return, one wire and one output more. A broken address wire reads the wrong place and
nothing notices it. The address would also be shared between scanning and the red LED, which then flickers.
