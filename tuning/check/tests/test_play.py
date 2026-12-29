#!/usr/bin/env python3
"""Tests of the play test with the simulated mill: python3 -m unittest discover -s tuning/check/tests"""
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
sys.path[:0] = [str(HERE.parent), str(TUNING / "guide")]
import check  # noqa: E402
import metrics  # noqa: E402
import play  # noqa: E402
import sim  # noqa: E402

NAME = "rec-play-check-20261224-120000.csv"
Y = {"motor_coulomb_pct": 1.6, "coulomb_pct": 3.2, "res_mass": 1.6, "res_zeta": 0.05}      # friction and mass on both sides of the gap


def y(play1, play2, rack=15.0):
    return {"y1": {**Y, "play_mm": play1}, "y2": {**Y, "play_mm": play2}, "gantry": {"rack_hz": rack}}


CASES = {
    "sound": {**y(0, 0), "x": {"motor_coulomb_pct": 4.0, "coulomb_pct": 7.8}},
    "x and y2 loose": {**y(0, 0.35), "x": {"motor_coulomb_pct": 4.0, "coulomb_pct": 7.8, "play_mm": 0.35}},
    "both y worn": y(0.1, 0.1),
    "soft friction": {a: {"presliding_mm": 0.1} for a in ("x", "y1", "y2")},
}


def make(job):
    name, folder = job
    path = Path(folder) / name.replace(" ", "-") / NAME
    path.parent.mkdir()
    return name, sim.simulate("play", plant=CASES[name], out=path)


def moves(text):
    """[(segment, axis letter, target, feed)] of a program: assignments, while loops, M68 E0, F and G53 G1 are enough here."""
    lines = [re.sub(r"\(.*?\)", "", ln).strip() for ln in text.splitlines()]
    var, out, state, i = {}, [], {"seg": 0, "feed": None}, 0

    def value(t):
        t = re.sub(r"#<(\w+)>", lambda m: repr(var[m[1]]), t).replace("[", "(").replace("]", ")")
        assert re.fullmatch(r"[-+*/(). \d]+", t), t
        return float(eval(t))
    while i < len(lines):
        ln = lines[i]
        if m := re.fullmatch(r"(o\d+) while \[(.+) (LT|LE) (\d+)\]", ln):
            if not (value(m[2]) < float(m[4]) + (m[3] == "LE") * 1e-9):
                i = lines.index(m[1] + " endwhile")
        elif m := re.fullmatch(r"(o\d+) endwhile", ln):
            i = next(k for k, t in enumerate(lines) if t.startswith(m[1] + " while")) - 1
        elif m := re.fullmatch(r"#<(\w+)> = (.+)", ln):
            var[m[1]] = value(m[2])
        elif m := re.fullmatch(r"M68 E0 Q(.+)", ln):
            state["seg"] = int(value(m[1]))
        elif m := re.fullmatch(r"F(\d+|\[.+\])", ln):
            state["feed"] = value(m[1])
        elif ln.startswith("G53 G1 "):
            for a, v in re.findall(r"([XYZA])(\[(?:[^][]|\[[^][]*\])+\]|#<\w+>|[\d.]+)", ln[7:]):
                out.append((state["seg"], a, value(v), state["feed"]))
        elif ln and not re.fullmatch(r"G17 G21 .*|M68 E[12] Q\d+|G4 P[\d.]+|M2", ln):
            raise AssertionError(f"not understood: {ln}")
        i += 1
    return out


class Program(unittest.TestCase):
    def test_moves(self):
        got = moves((TUNING / "nc" / "check_play.ngc").read_text())
        for a, lo, hi in (("X", 236, 436), ("Y", 527, 727)):
            way = [t for _, x, t, _ in got if x == a]
            self.assertEqual((min(way), max(way)), (lo, hi))
        self.assertLessEqual(max(f for *_, f in got), 4500)          # Y is not tuned yet
        for base, a, mid in ((100, "X", 336), (200, "Y", 627)):
            for k, c in ((1, mid - 80), (2, mid), (3, mid + 80)):
                self.assertEqual([m[1:] for m in got if m[0] == base + k], [(a, c + 2, 120), (a, c - 2, 120)] * 7)
            self.assertEqual([m[1:] for m in got if m[0] == base + 10], [(a, mid + 15, 4500), (a, mid - 15, 4500)] * 10)
        text = (TUNING / "nc" / "check_play.ngc").read_text()
        self.assertIn(f"M68 E1 Q{play.PROGRAM} ", text)
        self.assertIn(f"M68 E2 Q{play.VERSION} ", text)
        self.assertIn(f"play) num={play.PROGRAM} ;;", (TUNING / "record.sh").read_text())


class Findings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        with concurrent.futures.ProcessPoolExecutor(2) as pool:      # every simulation uses two cores
            cls.csv = dict(pool.map(make, [(n, cls.tmp.name) for n in CASES]))

    def levels(self, name):
        r = play.evaluate(self.csv[name])
        return r, [(level, text.split(":")[0].split()[0]) for level, text in r["findings"]]

    def test_sound(self):
        r, found = self.levels("sound")
        self.assertEqual(found, [])
        self.assertAlmostEqual(r["axes"]["x"]["mass"], 37.9, delta=1)

    def test_loose(self):
        """X shows its play as a step. Y2 is dragged along: no step, and the sound side Y1 must not be blamed."""
        r, found = self.levels("x and y2 loose")
        self.assertEqual(found, [("bad", "X"), ("bad", "Y2")])
        self.assertAlmostEqual(r["axes"]["x"]["play_mm"], 0.35, delta=0.03)
        self.assertIsNone(r["axes"]["y2"]["play_mm"])

    def test_both_sides(self):
        r, found = self.levels("both y worn")
        self.assertEqual(found, [("bad", "Y1"), ("bad", "Y2")])
        self.assertAlmostEqual(r["axes"]["y2"]["play_mm"], 0.1, delta=0.03)

    def test_soft_friction_is_no_alarm(self):
        r, found = self.levels("soft friction")
        self.assertEqual({v["rise"] for v in r["axes"].values()}, {"soft"})
        self.assertEqual({level for level, _ in found}, {"info"})

    def test_run_keeps_compares_and_sends(self):
        runs, calls, out = Path(self.tmp.name) / "runs", [], io.StringIO()

        def call(method, path, data, kind, length=None):
            calls.append((method, path, data if isinstance(data, bytes) else data.read()))
        offline = mock.Mock(side_effect=check.Failed("offline"))
        with mock.patch.object(check, "RUNS", runs), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            for stamp, name, net, code in (("20261224-120000", "x and y2 loose", offline, 3), ("20261224-130000", "sound", call, 0)):
                csv = Path(self.tmp.name) / f"rec-play-check-{stamp}.csv"
                csv.write_bytes(Path(self.csv[name]).read_bytes())
                csv.with_suffix(".params.json").write_text(json.dumps({"drives": {d: {"P2.089": 30.0, "P2.030": 5} for d in ("x", "y1", "y2")}}))
                if name == "sound":          # the first one was stored by an older version of the script
                    old = runs / "play-20261224-120000" / "play.json"
                    old.write_text(json.dumps({"id": old.parent.name, "note": "old note", "result": {"method": 1}}))
                with mock.patch.object(check, "record", lambda axis, csv=csv: csv), mock.patch.object(check, "call", net):
                    self.assertEqual(play.main(["run", "--note", name]), code)
                self.assertFalse(csv.exists())
            self.assertEqual(check.pending(), [])                    # check.py send leaves play tests alone
            with mock.patch.object(check, "call", offline):
                self.assertEqual(play.main(["send"]), 0)             # nothing left
            self.assertEqual(play.main(["show"]), 0)
        self.assertIn("Nichts Loses gefunden", out.getvalue())
        docs = [json.loads(d) for m, _, d in calls if m == "POST"]
        self.assertEqual([d["id"] for d in docs], [f"play-20261224-{t}-{a}" for t in ("120000", "130000") for a in "xy"])
        x, y = docs[:2]
        self.assertEqual((x["note"], x["program"]["name"], x["params"]), ("old note", "play_x", {"x": {"P2.089": 30.0}}))
        self.assertAlmostEqual(x["metrics"]["axes"]["x"]["play_mm"], 0.35, delta=0.03)
        self.assertEqual(len(y["metrics"]["notes"]), 1)              # not a word against Y1, which only twists the portal
        self.assertRegex(y["metrics"]["notes"][0], "^Y2 .*dragged along")
        self.assertEqual(y["metrics"]["axes"]["y1"]["play_mm"], 0)
        self.assertEqual(docs[2]["metrics"]["axes"]["x"]["play_mm"], 0)
        self.assertEqual(docs[3]["metrics"]["notes"], ["No play found."])

    def test_wrong_override(self):
        d = metrics.read(self.csv["sound"])
        for ax in ("x", "y1", "y2"):
            d[f"{ax}_pos_cmd"] = np.repeat(d[f"{ax}_pos_cmd"], 2)[:len(d["seg"])]
        for c in ("seg", "prog", "ver"):
            d[c] = np.repeat(d[c], 2)[:len(d["seg"])]
        with mock.patch.object(metrics, "read", return_value=d), self.assertRaises(metrics.Unusable):
            play.evaluate("x")


if __name__ == "__main__":
    unittest.main()
