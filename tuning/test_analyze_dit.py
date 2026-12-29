#!/usr/bin/env python3
"""python3 test_analyze_dit.py: the file of X is compared with what ASDA-Soft showed for it (analysis/x-baseline.png)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import unittest
from pathlib import Path

import numpy as np

import analyze_dit as dit

ANALYSIS = Path(__file__).resolve().parent / "analysis"
DATA = (ANALYSIS / "x-baseline.dit").read_bytes()


class Dit(unittest.TestCase):
    def setUp(self):
        self.d = dit.read(DATA)
        self.f, self.loop = self.d["loop"]

    def test_parameters(self):
        shown = {"P2.000": 64, "P2.002": 0, "P2.004": 257, "P2.006": 41, "P2.026": 0, "P1.037": 38.2, "P2.031": 26, "P2.032": 3, "P2.089": 75,
                 "P2.023": 546, "P2.024": 40, "P2.043": 1000, "P2.101": 1000, "P2.025": 3, "P2.049": 3}
        self.assertEqual({k: self.d["params"][k] for k in shown}, shown)

    def test_cursor(self):
        k = np.argmin(abs(self.f - 135.74))
        self.assertAlmostEqual(dit.db(self.loop[k]), -11.47, delta=0.005)
        self.assertAlmostEqual(np.degrees(np.angle(self.loop[k])), -161, delta=0.5)

    def test_margins(self):
        m = dit.margins(self.f, self.loop)
        self.assertAlmostEqual(m["fc"], 46.39, delta=0.25)
        self.assertAlmostEqual(m["pm"], 61.74, delta=1)
        self.assertAlmostEqual(m["gm"], 12.3, delta=0.1)
        self.assertTrue(120 < m["fp"] < 200)

    def test_resonance(self):
        f, top = dit.peak(self.f, self.loop)
        self.assertTrue(2850 < f < 2950 and -14 < top < -12)

    def test_known_margins(self):
        f = np.linspace(1, 4000, 80000)
        s = 2j * np.pi * f
        m = dit.margins(f, 300 / s * np.exp(-s * 0.001))              # integrator with 1 ms delay: -180 degrees at 250 Hz
        self.assertAlmostEqual(m["fc"], 300 / 2 / np.pi, delta=0.1)
        self.assertAlmostEqual(m["pm"], 90 - np.degrees(0.3), delta=0.2)
        self.assertAlmostEqual(m["fp"], 250, delta=0.2)
        self.assertAlmostEqual(m["gm"], 20 * np.log10(2 * np.pi * 250 / 300), delta=0.05)

    def test_refuses(self):
        for bad, word in ((b"", "not a"), (b"[Header]\nFileCode=27184", ".txt"), (DATA[:5000], "structure"), (DATA[:0x100] + b"\x02" + DATA[0x101:], "Analysis Type")):
            with self.assertRaisesRegex(dit.BadFile, word):
                dit.read(bad)

    def test_refuses_data_loss(self):
        with self.assertRaisesRegex(dit.BadFile, r"Data Loss: 53\.8% of the high and 60\.5% of the low"):
            dit.read((ANALYSIS / "x-after-bearing-tightened.dit").read_bytes())
        dit.read((ANALYSIS / "x-after.dit").read_bytes())             # complete, although it holds single zeros

    def test_missing_start(self):
        self.assertLess(abs(self.d["late"]), dit.LATE)
        self.assertLess(abs(dit.read((ANALYSIS / "x-after.dit").read_bytes())["late"]), dit.LATE)
        d = dit.read((ANALYSIS / "x-2026-12-27.dit").read_bytes())     # ASDA-Soft V6.5.0.0, starts 62 ms late against x-after
        self.assertAlmostEqual(d["late"], 0.062, delta=0.005)
        m = dit.margins(*d["loop"])                                    # ASDA-Soft showed 56.90 deg at 51.03 Hz
        self.assertAlmostEqual(m["pm"], 56.9, delta=1)
        self.assertAlmostEqual(m["fc"], 51.03, delta=0.25)

    def test_lost(self):
        x = np.ones(1000)
        gap = x.copy()
        gap[100:100 + dit.GAP] = 0
        self.assertEqual(dit.lost(x, x), 0)
        self.assertEqual(dit.lost(gap, x), 0)                         # zeros in one channel only are a signal
        self.assertAlmostEqual(dit.lost(gap, gap), dit.GAP / 1000)


if __name__ == "__main__":
    unittest.main()
