# BT30 tool rack as a parametric Fusion model

- `quellen/`: part sources of the rack (from the project's 3D model), one text file per part.
- `compile.py`, `make.py`: translate the sources into build steps, `python3 make.py quellen rack.json`.
- `bau.py`: runs inside Fusion and builds one component per part from `rack.json` (sketches, features, user parameters).
- `ref.json`: volume, bounding box and positions of every part from the rack STEP, used to place and check the result.
