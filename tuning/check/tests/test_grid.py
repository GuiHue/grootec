#!/usr/bin/env python3
"""Tests of the grid with the simulated mill: python3 -m unittest discover -s tuning/check/tests"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import concurrent.futures
import contextlib
import io
import json
import re
import tempfile
import unittest
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent), str(TUNING / "guide")]
import check  # noqa: E402
import grid  # noqa: E402
import metrics  # noqa: E402
import sim  # noqa: E402
import travel  # noqa: E402
from test_play import moves  # noqa: E402

STAMP = "20261228-120000"


def make(job):
    axis, folder = job
    return axis, sim.simulate(f"grid_{axis}", out=Path(folder) / f"rec-grid_{axis}-check-{STAMP}.csv")


class Program(unittest.TestCase):
    def test_moves(self):
        """The programs stay in the allowed travel and drive exactly what the evaluation and the simulated mill expect."""
        for axis, (number, _, lo, hi, _, first, apart, n) in grid.PROGRAMS.items():
            text, letter = (TUNING / "nc" / f"check_grid_{axis}.ngc").read_text(), axis.upper()
            got = moves(text)
            for a, low, high in (("X", 40, 630), ("Y", 40, 1210)):               # Guido's limits
                way = [t for _, b, t, _ in got if b == a]
                self.assertEqual((min(way), max(way)), (low, high))
            self.assertEqual(max(f for *_, f in got), 9000)
            lines = [first + apart * i for i in range(n)]
            self.assertEqual(lines[-1], 1210 if axis == "x" else 630)
            for i in range(n):
                for k, feed in enumerate(grid.FEEDS, 1):
                    self.assertEqual([m[1:] for m in got if m[0] == 10 * (i + 1) + k], [(letter, hi, feed), (letter, lo, feed)])
            other = [m for m in got if m[1] != letter]
            self.assertEqual([t for _, _, t, _ in other], [627 if axis == "x" else 336, *lines, 627 if axis == "x" else 336])
            self.assertEqual({(s, f) for s, _, _, f in other}, {(0, 3000)})      # from line to line slowly and not measured
            self.assertIn(f"M68 E1 Q{number} ", text)
            self.assertIn(f"M68 E2 Q{grid.VERSION} ", text)
            self.assertIn(f"grid_{axis}) num={number} ;;", (TUNING / "record.sh").read_text())
            path, marks = sim.trajectory(f"grid_{axis}")
            limit = int(re.search(r"^run_s=(\d+)", (TUNING / "record.sh").read_text(), re.M)[1])
            self.assertLess(len(path) / 1000, 0.75 * limit)
            for i in range(n):
                still = path[marks[:, 2] // 10 == i + 1][:, 1 - "xy".index(axis)]
                self.assertEqual((still.min(), still.max()), (lines[i], lines[i]))


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        with concurrent.futures.ProcessPoolExecutor(2) as pool:      # every simulation uses two cores
            cls.csv = dict(pool.map(make, [(a, cls.tmp.name) for a in grid.PROGRAMS]))

    def test_lag_per_line(self):
        for axis, count in (("x", 28), ("y", 20)):
            m = grid.evaluate(self.csv[axis])
            self.assertEqual((m["program"], len(m["lines"])), (f"grid_{axis}", count))
            for a, v in m["axes"].items():
                lags = [q["lag_ms"][a] for q in m["lines"]]
                self.assertAlmostEqual(v["lag_ms"], np.mean(lags), delta=0.01)
                self.assertLess(np.ptp(lags), 0.2)

    def test_run_keeps_and_sends(self):
        runs, calls, out = Path(self.tmp.name) / "runs", [], io.StringIO()

        def call(method, path, data, kind, length=None):
            calls.append((method, path, data if isinstance(data, bytes) else data.read()))
            return {"result": {"verdict": "no_reference", "reasons": [], "param_changes": [], "items": []}}
        folder = Path(self.tmp.name) / "work"
        folder.mkdir()
        csv = folder / f"rec-grid_x-check-{STAMP}.csv"
        csv.write_bytes(Path(self.csv["x"]).read_bytes())
        csv.with_suffix(".params.json").write_text(json.dumps({"drives": {d: {"P2.089": 30.0, "P2.030": 5} for d in ("x", "y1", "y2")}}))
        with mock.patch.object(check, "RUNS", runs), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            with mock.patch.object(check, "record", lambda axis: csv), mock.patch.object(check, "call", side_effect=check.Failed("offline")):
                self.assertEqual(grid.main(["run", "x", "--note", "neu"]), 3)
            self.assertFalse(csv.exists())
            with mock.patch.object(check, "call", call):
                self.assertEqual(grid.main(["send"]), 0)
                self.assertEqual(grid.main(["send"]), 0)                     # nothing left
        self.assertIn("Y 1210", out.getvalue())
        self.assertEqual([c[:2] for c in calls], [("POST", "/api/axis/runs"), ("PUT", f"/api/axis/runs/grid-x-{STAMP}/files/recording.csv.gz")])
        doc = json.loads(calls[0][2])
        self.assertEqual((doc["note"], doc["program"]["name"], doc["params"]), ("neu", "grid_x", {d: {"P2.089": 30.0} for d in ("x", "y1", "y2")}))

    def test_unusable(self):
        d = travel.read(self.csv["x"])
        slow = {k: np.repeat(v, 2) for k, v in d.items()}                    # 50 % feed override
        for k in ("x_pos_cmd", "y1_pos_cmd", "y2_pos_cmd"):
            slow[k][1:-1:2] = (slow[k][:-2:2] + slow[k][2::2]) / 2
        cut = {k: v[:len(v) // 2] for k, v in d.items()}
        beside = {**d, "y1_pos_cmd": np.where(d["seg"] // 10 == 3, d["y1_pos_cmd"] + 1, d["y1_pos_cmd"])}
        for broken, why in ((slow, "Override"), (cut, "abgebrochen"), (beside, "nicht auf ihrer Linie"), ({**d, "prog": d["prog"] * 0 + 21}, "anderes Programm"),
                            ({k: np.repeat(v, 2) for k, v in d.items()}, "gleichmäßig")):
            with mock.patch.object(travel, "read", return_value=broken), self.assertRaisesRegex(metrics.Unusable, why):
                grid.evaluate("x")


if __name__ == "__main__":
    unittest.main()
