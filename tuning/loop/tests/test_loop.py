#!/usr/bin/env python3
"""Tests of the loop measurement against the real loops of X from ASDA-Soft (analysis/*.dit): python3 -m unittest discover -s tuning/loop/tests"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import io
import json
import re
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE.parent), str(TUNING)]
import analyze_dit  # noqa: E402
import analyze_loop as al  # noqa: E402

COMP = (TUNING.parent / "components" / "loop_probe.comp").read_text(encoding="utf-8")
N, FINE = al.N, 16


def signal():
    """One period exactly as the component calculates it, highest value 1"""
    turns, start = ([int(v) for v in re.search(name + r"\[LINES\] = \{(.*?)\}", COMP, re.S)[1].split(",")] for name in ("turns", "start"))
    n = np.arange(N)
    return sum(np.cos(2 * np.pi * ((t * n + s) % N) / N) for t, s in zip(turns, start)) / float(re.search(r"s / ([\d.]+);", COMP)[1]), turns


def dit(name):
    """The measured speed loop of X as a function of the frequency, smoothed over +-4 %"""
    f, loop = analyze_dit.read((TUNING / "analysis" / name).read_bytes())["loop"]
    g = np.geomspace(1, 4000, 1200)
    y = np.array([loop[(f > q * 0.96) & (f < q * 1.04)].mean() if ((f > q * 0.96) & (f < q * 1.04)).any() else np.nan for q in g])
    ok, g = np.isfinite(y), np.log(g)

    def at(h):
        h = np.maximum(h, 1.0)
        out = np.interp(np.log(h), g[ok], y[ok].real) + 1j * np.interp(np.log(h), g[ok], y[ok].imag)
        return np.where(h > 4000, 0, out)
    return at


def answer(loop, kpp, d, late, noise, rng):
    """Torque in the recording for the injected signal d: loop at 16 kHz, sent late, current controller, 0.1 % steps, noise"""
    hi = np.repeat(d, FINE)
    f = np.fft.rfftfreq(len(hi), al.DT / FINE)
    w = 2j * np.pi * f
    full = loop(f) * (1 + kpp / np.where(f > 0, w, 1))
    full[0] = 1e3
    t = np.fft.irfft(np.fft.rfft(hi) * np.exp(-w * late) / (1 + full) / (1 + w * 0.0002), len(hi))[::FINE]
    return np.round(t + rng.normal(0, noise, len(t)), 1)


def record(path, prog, loops, kpp, noise=0.5, late=0.0005, amp=8.0, feed=9.0, override=1.0, on=True):
    """A recording like record.sh loop_*: segment 50 (Y also 51), there and back. loops = {drive: loop}"""
    rng = np.random.default_rng(7)
    sig, still, way = signal()[0], 500, round(200 / feed / override * 1000)
    move = np.r_[np.zeros(still), np.full(way, feed * override), np.zeros(still), np.full(way, -feed * override), np.zeros(still)]
    segs = (50, 51) if len(loops) == 2 else (50,)
    n = len(move)
    seg = np.r_[tuple(np.r_[np.zeros(1000), np.full(n, s)] for s in segs)]
    speed = np.r_[tuple(np.r_[np.zeros(1000), move] for _ in segs)]
    ref = np.zeros(len(seg))
    for i, s in enumerate(segs):
        a = i * (n + 1000) + 1000
        if on:
            ref[a:a + n] = np.round(sig[np.arange(n) % N] * amp * (0.5 if s == 51 else 1), 1)
    cols = {"sample": np.arange(len(seg)), "prog": np.full(len(seg), prog), "ver": np.ones(len(seg)), "seg": seg}
    pos = np.cumsum(speed) * al.DT
    for i, (a, loop) in enumerate(loops.items()):
        d = np.where((seg == 51) & (i == 1), -ref, ref)
        cols |= {f"{a}_pos_cmd": pos, f"{a}_pos_fb": pos, f"{a}_ferr_drive": pos * 0, f"{a}_vel_rpm": speed * 6,
                 f"{a}_torque_pct": answer(loop, kpp, d, late, noise, rng) + 12 * np.sign(speed)}
    cols["loop_signal"] = ref
    with open(path, "w") as f:
        f.write(" ".join(cols) + "\n")
        np.savetxt(f, np.column_stack(list(cols.values())), fmt="%.6g")


class Component(unittest.TestCase):
    def test_signal(self):
        sig, turns = signal()
        self.assertAlmostEqual(np.abs(sig).max(), 1, delta=0.005)
        self.assertEqual(len(set(turns)), 64)
        self.assertLess(max(turns) / (N * al.DT), 451)


class Measurement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        cls.loops = {n: dit(n + ".dit") for n in ("x-baseline", "x-after")}

    def measure(self, name, prog, loops, kpp, **how):
        path = Path(self.dir.name) / f"rec-{name}.csv"
        record(path, prog, loops, kpp, **how)
        return path, al.evaluate(path, {a: {"P2.000": kpp} for a in loops})

    def truth(self, loop, kpp):
        f = np.geomspace(4, 450, 800)
        return al.cross(f, loop(f)), float(np.abs(1 / (1 + loop(f) * (1 + kpp / (2j * np.pi * f)))).max())

    def test_finds_what_asda_soft_found(self):
        for name, kpp, late, noise in (("x-baseline", 64, 0.0003, 0.3), ("x-after", 73, 0.0009, 0.5)):
            with self.subTest(name):
                loop = self.loops[name]
                got = self.measure(name, 41, {"x": loop}, kpp, late=late, noise=noise)[1]["drives"]["x"]
                want, peak = self.truth(loop, kpp)
                self.assertAlmostEqual(got["peak"], peak, delta=0.08)
                self.assertAlmostEqual(got["pm"], want["pm"], delta=4)
                self.assertAlmostEqual(got["fc"], want["fc"], delta=3)
                self.assertLessEqual(got["gm_at_least"], want["gm"])
                self.assertGreaterEqual(got["repetitions"], 8)
                self.assertEqual(al.verdict(got["peak"]), "reserve")

    def test_sharp_loop_is_seen(self):
        loop = self.loops["x-after"]
        got = self.measure("sharp", 41, {"x": lambda f: loop(f) * 3}, 73)[1]["drives"]["x"]
        _, peak = self.truth(lambda f: loop(f) * 3, 73)
        self.assertGreater(peak, al.EDGE)
        self.assertAlmostEqual(got["peak"], peak, delta=0.15 * peak)
        self.assertEqual(al.verdict(got["peak"]), "TOO LITTLE RESERVE")

    def test_y_has_both_measurements(self):
        a, b = self.loops["x-baseline"], self.loops["x-after"]
        path, r = self.measure("y", 42, {"y1": a, "y2": b}, 64)
        self.assertEqual((set(r["drives"]), set(r["against"])), ({"y1", "y2"}, {"y1", "y2"}))
        for k in ("y1", "y2"):
            self.assertAlmostEqual(r["drives"][k]["peak"], r["against"][k]["peak"], delta=0.15)

    def test_refuses(self):
        loop = {"x": self.loops["x-after"]}
        for name, how, why in (("silent", {"on": False}, "no test signal"), ("loud", {"noise": 60}, "lost in noise")):
            with self.subTest(name), self.assertRaisesRegex(al.Unusable, why):
                self.measure(name, 41, loop, 73, **how)
        with self.assertRaisesRegex(al.Unusable, "repetitions"):
            self.measure("fast", 41, loop, 73, override=4)

    def test_command_line(self):
        path, _ = self.measure("cli", 41, {"x": self.loops["x-after"]}, 73)
        path.with_suffix(".params.json").write_text(json.dumps({"drives": {"x": {"P2.000": 73, "P2.004": 295, "P2.006": 47, "P1.037": 38.2}}}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(al.main([str(path), "--png", str(path.with_suffix(".png"))]), 0)
            self.assertEqual(al.main([str(path), "--compare", str(path.with_suffix(".loop.json"))]), 0)
        self.assertIn("(before: ", out.getvalue())
        self.assertTrue(path.with_suffix(".png").stat().st_size > 10000)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(al.main([__file__]), 1)
        globals()["LAST"] = out.getvalue()


if __name__ == "__main__":
    unittest.main()
