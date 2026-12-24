# archive/

Files moved out of the live config during the LinuxCNC 2.9.10 cleanup. Nothing here is loaded.
They are kept so the features can be revived without digging through git history.

| File | Was | Why archived |
|---|---|---|
| lib/post_console.hal | lib/_post_console.hal | Mesa-era operator console (7i76e pins). Not sourced. |
| lib/mql.hal | lib/_mql.hal | MQL pump on a Mesa stepgen. Replaced by lib/mql.hal + components/mql.comp, see docs/MQL.md. |
| lib/atc-carousel.hal | tail of lib/atc.hal | Commented-out carousel + Mesa stepgen block. |
| components/carousel.comp | components/carousel.comp | Carousel component; its loadrt was commented out. |
| m_codes/M111..M115, M120 | m_codes/ | Drive `carousel_*` signals that no longer exist. |
| m_codes/M178..M180 | m_codes/ | Drive `mql-*` signals that no longer exist. |
| legacy-ini-sections.ini | grootec.ini | [ATC] stepgen/carousel keys and the whole [MQL] section. |

The program start/pause/resume/stop part of post_console.hal is live again in lib/console.hal (pendant only).
The panel keys, knobs and lights are not, see docs/PROBE-BASIC.md.

## Reviving post_console.hal or mql.hal

TWOPASS is off, so every component may be loaded only once, in lib/realtimecomponents.hal.
These instances were removed from it because nothing live used them. Add them back to the
matching `loadrt ... names=` line and add an `addf ... servo-thread` for each:

- post_console: toggle.machineon, toggle.externalprogram, toggle2nist.machineon, toggle2nist.externalprogram,
  lowpass.feed, lowpass.spindle, offset.feed, offset.spindle, offset.rapid, conv-float-s32.feed,
  conv-float-s32.spindle, timedelay.atcledfast, timedelay.ledgreen, timedelay.stepsig, mux4.ledgreen,
  not.atcledfast, not.ledgreen, not.estoplight, and.atcledfast, and.pauseresume1, and.pauseresume2,
  and.runstep1, and.runstep2, and.ledgreen, or.externalprogram, conv_bit_float.atcstatusled-fast,
  conv_bit_float.runon, conv_bit_float.ledgreen, conv_bit_float.estopsignal, conv_bit_float.warningsignal,
  conv_flu32.ledgreen, conv_u32b.ledgreen
- mql: toggle.mql, timedelay.mql, mux2.mqlvol, mux4.mql, or.floodin, or.mistflood, limit2.mql,
  scale.mql, scale.mqlvolover, oneshot.mql

Both files also use Mesa (hm2_*) pins, which do not exist on this EtherCAT-only machine.
They need re-mapping to lcec pins before they can work.
