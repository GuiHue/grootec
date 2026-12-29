#!/usr/bin/env python3
"""Tests of the simulated mill: python3 -m unittest tuning/guide/tests/test_sim.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sim      # noqa: E402

HEADER = "sample prog ver seg " + " ".join(
    f"{a}_{c}" for a in ("x", "y1", "y2") for c in ("pos_cmd", "pos_fb", "ferr_drive", "vel_rpm", "torque_pct"))


def move(axes, speed=100.0, length=200.0, plant=None, **change):
    """One move there and back on a short command, returns {axis: columns pos_cmd, pos_fb, ferr, rpm, torque}."""
    p = sim.default_params()
    for a in axes:
        p[a].update({"P" + k[1:].replace("_", "."): v for k, v in change.items()})
    path = sim.Path(300, 300)
    path.dwell(0.3)
    for q in (300 + length, 300):
        path.line(q, 300, speed * 60)
        path.dwell(0.4)
    return sim._run_group(axes, np.vstack(path.rows)[:, 0], p, plant or sim.default_plant(), 1)


def lags(d):
    """Lag [ms] of the drive and of LinuxCNC over the last part of the forward move at constant speed."""
    v = np.gradient(d[:, 0], 1e-3)
    m = np.where(v > 0.999 * v.max())[0]
    m = m[len(m) // 2:-20]
    return [1e3 * np.mean(e[m]) / v[m].mean() for e in (d[:, 2], d[:, 0] - d[:, 1])]


def ringing(d):
    """Largest torque line above 30 Hz at constant speed: (% rated, Hz)."""
    v = np.gradient(d[:, 0], 1e-3)
    m = np.where(v > 0.999 * v.max())[0][300:]
    x = d[m, 4] - d[m, 4].mean()
    w = np.hanning(len(x))
    s, f = np.abs(np.fft.rfft(x * w)) * 2 / w.sum(), np.fft.rfftfreq(len(x), 1e-3)
    s[f < 30] = 0
    return s.max(), f[s.argmax()]


class Format(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.csv = [Path(cls.dir.name) / f"{i}.csv" for i in range(3)]
        for f, seed in zip(cls.csv, (1, 1, 2)):
            sim.simulate("xy", seed=seed, out=f)
        cls.a = np.loadtxt(cls.csv[0], skiprows=1)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_columns(self):
        self.assertEqual(self.csv[0].read_text().split("\n", 1)[0], HEADER)
        self.assertEqual(self.a.shape[1], 19)
        self.assertTrue(np.all(np.diff(self.a[:, 0]) == 1))
        self.assertTrue(np.isfinite(self.a).all())

    def test_markers(self):
        a = self.a
        order = [int(s) for s, prev in zip(a[1:, 3], a[:-1, 3]) if s != prev and s]
        self.assertEqual(order, [110, 111, 120, 121, 112, *range(201, 211), 300])
        self.assertEqual(set(a[a[:, 3] > 0, 1]), {3})
        self.assertEqual(set(a[a[:, 3] > 0, 2]), {sim.VERSION})
        self.assertEqual((a[-1, 1], a[-1, 3]), (0, 0))
        still = np.abs(np.diff(a[:, [4, 9]], axis=0)).max(axis=1) < 1e-9
        for i in np.where(np.diff(a[:, 3]) != 0)[0]:
            self.assertTrue(still[i - 490:i].all(), "0.5 s standstill before each marker change")

    def test_deterministic(self):
        self.assertEqual(self.csv[0].read_bytes(), self.csv[1].read_bytes())
        self.assertNotEqual(self.csv[0].read_bytes(), self.csv[2].read_bytes())


class Trajectory(unittest.TestCase):
    def test_limits(self):
        for prog in sim.PROGRAMS:
            xy, _ = sim.trajectory(prog)
            v, a = np.diff(xy, axis=0) / 1e-3, np.diff(xy, 2, axis=0) / 1e-6
            if prog[0] == "a":                                   # degrees
                self.assertLess(np.abs(v).max(), 200.01)
                self.assertLess(np.abs(a[:, 0]).max(), 5001)
                self.assertTrue((xy >= 0).all() and (xy <= [720, 0]).all())
                continue
            self.assertLess(np.abs(v).max(), 150.01)
            if prog[0] == "z":
                self.assertLess(np.abs(a[:, 0]).max(), 1251)
                self.assertTrue((xy <= 0).all() and (xy >= [-207, 0]).all())
                continue
            self.assertLess(np.abs(a[:, 0]).max(), 1001)
            self.assertLess(np.abs(a[:, 1]).max(), 751)
            self.assertTrue((xy >= 0).all() and (xy <= [672, 1254]).all())

    def test_segments(self):
        for prog in ("x", "y", "x_large", "y_large"):
            _, m = sim.trajectory(prog)
            self.assertEqual(set(m[:, 2]), {0, 10, 21, 22, 23, 24, 30, 40})
        _, m = sim.trajectory("validate")
        self.assertEqual(len(set(m[:, 2])), 1 + 27)

    def test_circle(self):
        xy, m = sim.trajectory("xy")
        c = xy[m[:, 2] == 205]
        self.assertLess(np.abs(np.hypot(*(c - [336, 627]).T) - 25).max(), 1e-9)
        self.assertAlmostEqual(np.hypot(*np.diff(c, axis=0).T).max() / 1e-3, 100, delta=0.1)


class Drive(unittest.TestCase):
    def test_lag_calibration(self):
        drive, lcnc = lags(move(("x",))["x"])
        self.assertAlmostEqual(drive, 15.28, delta=0.02 * 15.28)
        self.assertAlmostEqual(lcnc - drive, 3.0, delta=0.05)

    def test_lag_falls_with_p2089(self):
        t = [lags(move(("x",), P2_089=k)["x"])[0] for k in (30, 45, 56, 80, 112)]
        self.assertEqual(t, sorted(t, reverse=True))
        self.assertAlmostEqual(t[0] / t[-1], 112 / 30, delta=0.1)

    def test_feedforward_without_2dof(self):
        off = {"P2_094": "0x0090"}
        self.assertAlmostEqual(lags(move(("x",), **off)["x"])[0], 1000 / 56, delta=0.3)
        self.assertAlmostEqual(lags(move(("x",), P2_002=50, **off)["x"])[0], 500 / 56, delta=0.3)
        self.assertLess(abs(lags(move(("x",), P2_002=100, **off)["x"])[0]), 0.1)

    def test_ringing_threshold(self):
        for axes, a in ((("x",), "x"), (("y1", "y2"), "y1")):
            ratio = sim.default_plant()[a]["ratio"]
            level = {k: ringing(move(axes, P1_037=ratio, P2_004=k, P2_025=3.3, P2_049=3.3)[a]) for k in (226, 330, 560)}
            self.assertLess(level[226][0], 1.5)
            self.assertLess(level[330][0], 3)
            self.assertGreater(level[560][0], 3)
            self.assertTrue(100 < level[560][1] < 500, level)

    def test_notch_damps_the_ringing(self):
        gains = {"P2_004": 500, "P2_025": 3.0, "P2_049": 3.0}
        plain = ringing(move(("x",), **gains)["x"])
        notch = ringing(move(("x",), P2_043=round(plain[1]), P2_044=10, **gains)["x"])
        self.assertGreater(plain[0], 3)
        self.assertLess(notch[0], 1)

    def test_ringing_plant(self):
        r = ringing(move(("x",), plant=sim.plant_variant("ringing"), P2_004=310)["x"])
        self.assertGreater(r[0], 3)

    def test_friction_compensation(self):
        def bump(share):
            d = move(("x",), speed=5.0, length=5.0, P1_062=share)["x"]
            v = np.gradient(d[:, 0], 1e-3)
            i = np.where(v < -1)[0][0]
            return np.ptp(d[i:i + 150, 2] - d[i + 600, 2])
        self.assertLess(bump(10), bump(0))

    def test_unknown_names(self):
        for bad in ({"x": {"P9.999": 1}}, {"z": {}}):
            with self.assertRaises(ValueError):
                sim.run("x", bad)


class Cli(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "p.json").write_text('{"x": {"P2.089": 80}}')
            (Path(d) / "m.json").write_text('{"x": {"ratio": 30}}')
            out = Path(d) / "o.csv"
            r = subprocess.run([sys.executable, HERE.parent / "sim.py", "x", "--params", Path(d) / "p.json",
                                "--plant", Path(d) / "m.json", "--seed", "3", "-o", out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(out.read_text().split("\n", 1)[0], HEADER)


if __name__ == "__main__":
    unittest.main()
