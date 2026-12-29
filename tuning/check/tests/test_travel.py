#!/usr/bin/env python3
"""Tests of the travel test with the simulated mill: python3 -m unittest discover -s tuning/check/tests"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import concurrent.futures
import contextlib
import io
import json
import tempfile
import unittest
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent), str(TUNING / "guide")]
import check  # noqa: E402
import metrics  # noqa: E402
import sim  # noqa: E402
import travel  # noqa: E402
from test_play import moves  # noqa: E402

X = {"motor_coulomb_pct": 4.0, "coulomb_pct": 7.8}
Y = {"motor_coulomb_pct": 1.6, "coulomb_pct": 3.2, "res_mass": 1.6, "res_zeta": 0.05}
STAMP = "20261228-120000"
CASES = {
    "sound": ("x", {"x": X}),
    "spot, worn in the middle": ("x", {"x": {**X, "spots": [[152, 8, 3.5]], "play_mm": 0.2, "play_range": [230, 400]}}),
    "loose, tight end": ("x", {"x": {**X, "spots": [[640, 150, 8]], "play_mm": 0.25}}),
    "gantry": ("y", {"y1": Y, "y2": {**Y, "spots": [[800, 15, 3]]}, "gantry": {"rack_hz": 15.0, "fight_pct": [18, 0, 0]}}),
    "rails not parallel": ("y", {"y1": Y, "y2": Y, "gantry": {"rack_hz": 15.0, "fight_pct": [18, 8, 0]}}),
}


def make(job):
    name, folder = job
    axis, plant = CASES[name]
    path = Path(folder) / name.replace(" ", "-") / f"rec-travel_{axis}-check-{STAMP}.csv"
    path.parent.mkdir()
    return name, sim.simulate(f"travel_{axis}", plant=plant, out=path)


class Program(unittest.TestCase):
    def test_moves(self):
        """The programs stay in the allowed travel and drive exactly what the evaluation and the simulated mill expect."""
        for axis, (number, _, lo, hi, first, apart, n) in travel.PROGRAMS.items():
            text, letter = (TUNING / "nc" / f"check_travel_{axis}.ngc").read_text(), axis.upper()
            got = moves(text)
            way = [t for _, a, t, _ in got if a == letter]
            self.assertEqual((min(way), max(way)), (lo, hi))
            self.assertEqual({t for _, a, t, _ in got if a != letter}, {627 if axis == "x" else 336})
            self.assertLessEqual(max(f for *_, f in got), 4500)
            self.assertEqual([m[1:] for m in got if m[0] == 1], [(letter, q, 1200) for q in (hi, lo) * 2])
            for k in range(n):
                c = first + apart * k
                self.assertEqual([m[1:] for m in got if m[0] == 11 + k], [(letter, c + 2, 120), (letter, c - 2, 120)] * 5)
            angles = sorted((first + apart * k) % 10 for k in range(n))
            self.assertGreaterEqual(min(np.diff(angles)), 1)                 # the screw stands at another angle at each place
            self.assertIn(f"M68 E1 Q{number} ", text)
            self.assertIn(f"M68 E2 Q{travel.VERSION} ", text)
            self.assertIn(f"travel_{axis}) num={number} ;;", (TUNING / "record.sh").read_text())
            path, _ = sim.trajectory(f"travel_{axis}")
            path = path[:, "xy".index(axis)]
            turns = path[1:-1][(np.diff(path)[:-1] > 0) != (np.diff(path)[1:] > 0)]
            self.assertTrue(set(np.round(turns, 3)) <= {*way, 0.0})


class Findings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        with concurrent.futures.ProcessPoolExecutor(2) as pool:      # every simulation uses two cores
            cls.csv = dict(pool.map(make, [(n, cls.tmp.name) for n in CASES]))

    def result(self, name):
        r = travel.evaluate(self.csv[name])
        self.assertEqual(len(r["notes"]), max(1, len(r["findings"])))
        return r, r["findings"]

    def test_sound(self):
        r, found = self.result("sound")
        self.assertEqual(found, [])
        x = r["axes"]["x"]
        self.assertAlmostEqual(x["friction_pct"], 12.3, delta=0.5)
        self.assertEqual((len(x["map_pct"]), x["map_from_mm"], x["play_mm"]), (290, 46, 0))
        self.assertLess(x["spot_pct"], 0.5)

    def test_spot_and_worn_screw(self):
        r, found = self.result("spot, worn in the middle")
        self.assertEqual([level for level, _ in found], ["odd", "bad"])
        x = r["axes"]["x"]
        self.assertAlmostEqual(x["spot_at_mm"], 152, delta=3)            # machine coordinates, not those of the motor
        self.assertGreater(x["spot_pct"], 2)
        self.assertEqual([p["at_mm"] for p in x["places"] if p["play_mm"]], [264, 371])
        self.assertAlmostEqual(x["play_mm"], 0.2, delta=0.03)
        self.assertIn("depends on the place", r["notes"][1])

    def test_loose_everywhere_and_tight_end(self):
        r, found = self.result("loose, tight end")
        self.assertEqual([level for level, _ in found], ["odd", "bad"])
        self.assertRegex(r["notes"][0], "^X: heavier from X 5")
        self.assertIn("at all 6 places", r["notes"][1])

    def test_gantry(self):
        """A constant force between the sides comes from squaring and is no place on the axis; a tight spot belongs to its side."""
        r, found = self.result("gantry")
        self.assertEqual(len(found), 1)
        self.assertRegex(r["notes"][0], "^Y2: tight spot at Y (79|80)")
        self.assertAlmostEqual(r["gantry"]["fight_pct"], 18, delta=1.5)
        self.assertEqual(r["axes"]["y2"]["play_mm"], 0)                      # the spot is right beside the place at 798

    def test_rails_not_parallel(self):
        r, found = self.result("rails not parallel")
        self.assertEqual(len(found), 1)
        self.assertIn("Y1 against Y2 changes by", r["notes"][0])

    def test_spot_in_one_trip_is_only_a_hint(self):
        at = np.arange(46, 626, 2.0)
        still = np.full(len(at), 12.0)
        bump = still + 5 * np.exp(-((at - 300) / 6) ** 2)
        _, both, one = travel.spots([bump, still], (bump + still) / 2, at)
        self.assertEqual((both, [mm for mm, _ in one]), ([], [300]))
        _, both, one = travel.spots([bump, bump], bump, at)
        self.assertEqual(([mm for mm, _ in both], one), ([300], []))

    def test_run_keeps_and_sends(self):
        runs, calls, out = Path(self.tmp.name) / "runs", [], io.StringIO()

        def call(method, path, data, kind, length=None):
            calls.append((method, path, data if isinstance(data, bytes) else data.read()))
            return {"result": {"verdict": "no_reference", "reasons": [], "param_changes": [], "items": []}}
        csv = Path(self.tmp.name) / f"rec-travel_x-check-{STAMP}.csv"
        csv.write_bytes(Path(self.csv["sound"]).read_bytes())
        csv.with_suffix(".params.json").write_text(json.dumps({"drives": {d: {"P2.089": 30.0, "P2.030": 5} for d in ("x", "y1", "y2")}}))
        with mock.patch.object(check, "RUNS", runs), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            with mock.patch.object(check, "record", lambda axis: csv), mock.patch.object(check, "call", side_effect=check.Failed("offline")):
                self.assertEqual(travel.main(["run", "x", "--note", "neu"]), 3)
            self.assertFalse(csv.exists() or csv.with_suffix(".params.json").exists())
            with mock.patch.object(check, "call", call):
                self.assertEqual(travel.main(["send"]), 0)
                self.assertEqual(travel.main(["send"]), 0)                   # nothing left
            self.assertEqual(travel.main(["show"]), 0)
        self.assertIn("Keine auffällige Stelle", out.getvalue())
        self.assertEqual([c[:2] for c in calls], [("POST", "/api/axis/runs"), ("PUT", f"/api/axis/runs/travel-x-{STAMP}/files/recording.csv.gz")])
        doc = json.loads(calls[0][2])
        self.assertEqual((doc["note"], doc["program"]["name"], doc["params"]), ("neu", "travel_x", {"x": {"P2.089": 30.0}}))
        self.assertNotIn("findings", doc["metrics"])

    def test_unusable(self):
        d = travel.read(self.csv["sound"])
        slow = {k: np.repeat(v, 2) for k, v in d.items()}
        cut = {k: v[:len(v) // 2] for k, v in d.items()}
        for broken in (slow, cut):
            with mock.patch.object(travel, "read", return_value=broken), self.assertRaises(metrics.Unusable):
                travel.evaluate("x")
        short = Path(self.tmp.name) / "short.csv"
        with open(self.csv["sound"]) as f:
            short.write_text("".join(next(f) for _ in range(3000)) + "3000 21 1")
        with self.assertRaises(metrics.Unusable):
            travel.evaluate(short)


if __name__ == "__main__":
    unittest.main()
