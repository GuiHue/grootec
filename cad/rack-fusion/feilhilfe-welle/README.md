# Filing jig for the hood shaft (12 mm, 660 mm, three flats 1 mm deep)

Three printed blocks sit on the 80 mm face of the rack's own 40x80 profile and press the shaft onto it. The file strokes across the shaft on two hardened dowel pins 5x20 per block (DIN 6325), so the pins and not the print limit the depth. All blocks stay screwed down until all three flats are done, so the flats lie on one side.

- `gen.py` writes the part sources, `mk.py` (needs `../9-plaetze/compile.py` and `occ.py` beside it) builds `feil.json`, `chk.py` checks clearances. `../bau.py` builds it in Fusion.
- Numbers: thickness over the flat 11.0 mm, flats 0-20.8, 312.6-333.4 and 639.2-660 mm from the left end. Not printed, not tried.
