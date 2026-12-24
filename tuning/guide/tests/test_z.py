"""A session for Z alone, through the command line against the simulated axis (sim.py). Needs numpy, a few seconds."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import importlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1])]
import engine  # noqa: E402
import metrics  # noqa: E402
import read_params as rp  # noqa: E402
import runner  # noqa: E402
import sim  # noqa: E402
import test_write_params as writer  # noqa: E402

MOTOR = "1.27:0.277e-4"
WHY = ("--see", "finding", "--cause", "cause", "--why", "why", "--after", "after")


class Solo(unittest.TestCase):
    """What the tests of one axis alone need, without tests of its own."""
    axis, mode = "z", "2dof"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.n, self.plant, self.gates = Path(tmp.name), 0, {}, []
        self.enterContext(mock.patch.dict(os.environ, {"TUNE_SESSIONS": str(self.dir / "sessions"), "TOOLCRIB_CONFIG": str(self.dir / "none")}))
        import tune
        self.tune = importlib.reload(tune)
        self.p = sim.default_params(self.axis)[self.axis]

    def cli(self, *a, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            got = self.tune.main([str(x) for x in a])
        self.assertEqual(got, code, out.getvalue())
        return out.getvalue()

    def next(self):
        return json.loads(self.cli("next", "--json"))

    def record(self, program, **plant):
        self.n += 1
        f = self.dir / f"rec{self.n}.csv"
        return sim.simulate(program, {self.axis: self.p}, {self.axis: {**self.plant, **plant}}, self.n, f)

    def follow(self, stop=("PROPOSE", "STOP", "WAIT", "DONE")):
        for _ in range(120):
            s = self.next()
            if s["kind"] in stop:
                return s
            self.assertLessEqual(set(s["set"]), {self.axis})
            if s["kind"] == "READ":
                self.cli("params", self.axis, *[f"{k}={engine.show(k, v)}" for k, v in self.p.items() if k in engine.names(self.mode, self.axis)])
            elif s["kind"] == "SET":
                self.cli("plan")
                self.p.update({k: v[1] for k, v in s["set"][self.axis].items()})
                self.cli("params", self.axis, *[f"{k}={engine.show(k, v[1])}" for k, v in s["set"][self.axis].items()])
            elif s["kind"] == "GATE":
                self.gates.append(s["gate"]["name"])
                self.cli("approve", s["gate"]["name"], s["gate"]["choices"][0])
            else:
                self.assertEqual(s["kind"], "RECORD")
                self.cli("plan")
                self.cli("add", self.record(s["record"]), "--noise", "no")
        self.fail("no end")


class Z(Solo):
    def test_fixed_rules(self):
        self.cli("new", "z1", "--axis", "z", "--rules", "--lag", 11, "--motor", MOTOR)
        self.p["P1.037"] = 12.0                                  # wrong on purpose
        s = self.follow()
        self.assertEqual((s["kind"], s["title"]), ("DONE", "Finished"), s["reason"])
        self.assertAlmostEqual(self.p["P1.037"], 24.0, delta=4.5)
        self.assertEqual(self.gates, ["bearing", "large"])                  # each asked once
        self.assertIn("save z", " ".join(s["checks"]))
        text = self.cli("status")
        self.assertIn("Up / down", text)
        self.assertIn("Wanted lag: 11.0 ms", text)
        self.assertNotIn("Y1", text)
        self.assertIn("no difference", self.cli("replay"))
        self.cli("report")
        self.assertIn("Tuning of Z", (self.dir / "sessions/z1/report.html").read_text())
        doc = json.loads(max((self.dir / "sessions/z1/rounds").glob("*.json")).read_text())
        self.assertEqual((doc["program"]["name"], list(doc["params"]), doc["metrics"]["range"]), ("z_large", ["z"], "large"))

    def test_claude_leads(self):
        self.cli("new", "z1", "--axis", "z", "--lag", 13.1, "--motor", MOTOR)
        s = self.follow()
        self.assertEqual((s["kind"], list(s["lead"]["range"]), s["lead"]["lag"]), ("PROPOSE", ["z"], 13.1))
        text = self.cli("next")
        self.assertIn("propose z:", text)
        self.assertIn("lag_z", text)
        self.assertIn("only", self.cli("propose", "z:P2.004=900", "--predict", "lag_z=10", *WHY, code=1))
        self.assertIn("only tunes Z", self.cli("propose", "x:P2.004=230", "--predict", "lag_z=10", *WHY, code=1))
        self.assertIn("not possible", self.cli("propose", "z:P2.089=66", "--predict", "lag_x=10", *WHY, code=1))
        self.cli("propose", "z:P2.089=66", "--predict", "lag_z=13", *WHY)
        before = dict(self.p)
        self.assertEqual(self.follow()["kind"], "PROPOSE")
        self.assertEqual(self.p["P2.089"], 66)
        # a proposal that ends in trouble is taken back
        self.cli("propose", "z:P2.006=30", "--predict", "lag_z=13", *WHY)
        s = self.follow(("RECORD",))
        self.cli("abort", "--reason", "noise")
        self.assertEqual(self.follow()["kind"], "PROPOSE")
        self.assertEqual({k: v for k, v in self.p.items() if v != before[k]}, {"P2.089": 66})
        self.cli("propose", "--done", "--reason", "enough")
        self.assertEqual(self.follow()["kind"], "DONE")
        self.assertIn("no difference", self.cli("replay"))

    def test_bearing_comes_before_the_first_run(self):
        self.cli("new", "z1", "--axis", "z")
        s = self.follow(("GATE", "RECORD"))
        self.assertEqual((s["kind"], s["gate"]["name"]), ("GATE", "bearing"))
        text = self.cli("next")
        self.assertIn("support the spindle", text)
        self.assertIn("approve bearing done", text)
        self.cli("approve", "bearing", "done")
        self.assertEqual(self.next()["kind"], "RECORD")

    def test_feedforward(self):
        self.mode = "feedforward"
        self.cli("new", "z1", "--axis", "z", "--mode", "feedforward", "--motor", MOTOR)
        s = self.follow()
        self.assertIn("P2.002", s["lead"]["range"]["z"])
        self.assertTrue(s["lead"]["open"])
        self.assertIn("feed-forward", self.cli("propose", "--done", "--reason", "x", code=1))
        self.cli("propose", "z:P2.002=25", "--predict", "lag_z=12", *WHY)
        s = self.follow()
        self.assertEqual((s["kind"], s["lead"]["open"]), ("PROPOSE", []))

    def test_without_motor_data(self):
        self.cli("new", "z1", "--axis", "z", "--rules")
        self.p["P1.037"] = 20.0
        self.assertEqual(self.follow()["kind"], "DONE")
        self.assertEqual(self.p["P1.037"], 20.0)

    def test_refused(self):
        self.cli("new", "a", "--lag", 11, code=1)
        self.cli("new", "a", "--axis", "z", "--motor", "x", code=1)
        self.cli("new", "a", "--axis", "z")
        self.assertIn("no drive", self.cli("params", "x", "P2.000=50", code=1))
        self.assertIn("without a System Analysis", self.cli("analysis", "x", "--skip", "y", code=1))

    def test_up_and_down(self):
        m = metrics.evaluate(self.record("z", gravity_pct=30.0), [1.27, 0.277e-4])["axes"]["z"]
        self.assertAlmostEqual(m["gravity_pct"], 30, delta=1)
        self.assertAlmostEqual((m["torque_up_pct"] + m["torque_down_pct"]) / 2, m["friction_pct"], delta=1)
        self.assertAlmostEqual(m["inertia_ratio"], 24.0, delta=1)

    def test_a_recording_of_x_is_not_z(self):
        f = self.record("z")
        text = f.read_text().replace("z_", "x_")
        f.write_text(text)
        with self.assertRaises(metrics.Unusable):
            metrics.evaluate(f)

    def test_changed_program(self):
        text, f = runner.program_file("z").read_text(), self.dir / "p.ngc"
        with mock.patch.object(runner, "program_file", lambda _p: f):
            for old, new, word in (("G53 G1 Z-53", "G53 G1 Z-120", "registered"), ("G53 G1 Z-53", "G53 G1 X5", "can't be checked"), ("F600\n", "F7000\n", "feed"),
                                   ("\nM2", "\nG53 G1 Z-150\nM2", "last lines")):
                self.assertIn(old, text)
                f.write_text(text.replace(old, new))
                with self.assertRaisesRegex(runner.Problem, word):
                    runner.check_program("z")

    def test_plan_and_hook(self):
        """The approval names Z and its range, and the writer takes the plan."""
        self.cli("new", "z1", "--axis", "z", "--motor", MOTOR)
        self.follow()
        self.cli("propose", "z:P2.089=66", "--predict", "lag_z=13", *WHY)
        d = json.loads(self.cli("plan", "--json"))
        self.assertEqual(d["changes"], ["z:P2.089=59:66"])
        self.assertEqual(d["run"]["area_abs_mm"], {"z": [-100, -10]})
        text = self.cli("plan")
        self.assertIn("run-z.sh", text)
        self.assertIn("Z -100 to -10", text)
        case = writer.Case("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        ask, prompt = case.hook(f"./guide/tune.py step {d['plan']} --write")
        self.assertEqual(ask, "ask")
        self.assertIn("Z P2.089: 59 -> 66", prompt)
        self.assertIn("nothing under the spindle", prompt)


if __name__ == "__main__":
    unittest.main()
