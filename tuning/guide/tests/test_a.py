"""A session for A alone (ASDA-A2, no 2DOF), through the command line against the simulated axis (sim.py). Needs numpy, a few seconds."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import json
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1])]
import engine  # noqa: E402
import metrics  # noqa: E402
import read_params as rp  # noqa: E402
import runner  # noqa: E402
import test_write_params as writer  # noqa: E402
import test_z  # noqa: E402

WHY, MOTOR = test_z.WHY, test_z.MOTOR


class A(test_z.Solo):
    axis, mode = "a", "feedforward"

    def new(self, *a):
        self.cli("new", "a1", "--axis", "a", *a)

    def test_fixed_rules(self):
        self.p.update({"P2.032": 1, "P2.047": 1, "P1.037": 1.0})
        self.new("--rules", "--motor", MOTOR)
        s = self.follow()
        self.assertEqual((s["kind"], s["title"]), ("DONE", "Finished"), s["reason"])
        self.assertEqual((self.p["P2.032"], self.p["P2.047"]), (0, 0))
        self.assertGreater(self.p["P2.000"], 40)
        self.assertEqual(self.gates, ["compared", "large"])
        self.assertEqual((self.p["P2.049"], self.p["P2.089"], self.p["P2.094"]), (0, 1, 0))       # what an A2 doesn't have stays alone
        self.assertIn("save a", " ".join(s["checks"]))
        self.assertIn("gearbox", " ".join(s["checks"]))
        text = self.cli("status")
        for word in ("P2.049", "P2.089", "P2.094", "µm", "spindle", "Z "):
            self.assertNotIn(word, text)
        self.assertIn("Plus / minus", text)
        self.assertIn("Overshoot 0.001°", text)
        self.assertIn("no difference", self.cli("replay"))
        self.cli("report")
        page = (self.dir / "sessions/a1/report.html").read_text()
        self.assertIn("Tuning of A", page)
        self.assertNotIn("µm", page)

    def test_claude_leads(self):
        self.new("--motor", MOTOR)
        s = self.follow()
        got = s["lead"]["range"]["a"]
        self.assertFalse(set(got) & set(engine.ABSENT["a"]))
        self.assertLessEqual({"P2.000", "P2.002", "P2.004", "P1.037"}, set(got))
        self.assertIn("not released", self.cli("propose", "a:P2.089=2", "--predict", "lag_a=20", *WHY, code=1))
        self.assertIn("feed-forward", self.cli("propose", "--done", "--reason", "x", code=1))
        self.cli("propose", "a:P2.002=25", "--predict", "lag_a=22", *WHY)
        d = json.loads(self.cli("plan", "--json"))
        self.assertEqual((d["changes"], d["run"]["area_abs_mm"]), (["a:P2.002=0:25"], {"a": [-10, 100]}))
        text = self.cli("plan")
        self.assertIn("./guide/tune.py auto ", text)
        self.assertIn("A -10 to 100°", text)
        s = self.follow()
        self.assertEqual(s["kind"], "PROPOSE")
        self.assertEqual(len(s["lead"]["open"]), 1)                    # feed-forward is tried, the inertia ratio still to be set
        self.assertIn("P1.037", s["lead"]["open"][0])

    def test_refused(self):
        self.new()
        self.assertIn("ASDA-A2", self.cli("params", "a", "P2.089=50", code=1))
        with self.assertRaisesRegex(engine.StateError, "no 2DOF"):
            engine.apply(None, {"type": "init", "axis": "a", "mode": "2dof"}, 1)

    def test_inertia(self):
        for program in ("a", "a_large"):
            m = metrics.evaluate(self.record(program), [1.27, 0.277e-4])["axes"]["a"]
            self.assertAlmostEqual(m["inertia_ratio"], 2.0, delta=0.15)
            self.assertAlmostEqual(m["gravity_pct"], 0, delta=0.5)

    def test_programs(self):
        for program, end in (("a", 100), ("a_large", 730)):
            self.assertEqual(runner.area(program), {"a": [-10, end]})
            runner.check_program(program)


class Drive(writer.Case):
    """The stand-in drives with an ASDA-A2 at position 10. The one of the A3 tests answers every position with the same product."""

    def setUp(self):
        super().setUp()
        f = self.dir / "ethercat"
        f.write_text(f.read_text().replace('"2": s["product"]', f'"2": {rp.PRODUCT_A2:#x} if p == "10" else s["product"]'))
        s = json.loads(self.state.read_text())
        self.put(drives={**s["drives"], "10": {"0x2125": 10, "0x2200": 35, "0x2204": 200, "0x2206": 40, "0x2219": 2, "0x2202": 50}})

    def sh(self, *a, stdin=None):
        return subprocess.run([sys.executable, *a], cwd=HERE.parents[1], env=self.env, capture_output=True, text=True, input=stdin)

    def test_read(self):
        f = self.dir / "a.json"
        r = self.sh("read_params.py", "a", "--json", str(f))
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(f.read_text())["drives"]["a"]
        self.assertEqual((got["P2.000"], got["P1.037"], got["P2.025"]), (35, 1.0, 0.2))
        self.assertFalse(set(got) & rp.NOT_A2)
        self.assertNotEqual(self.sh("read_params.py", "a", "x").returncode, 0)

    def test_checked(self):
        r = self.sh("write_params.py", "a:P2.000=35:43")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("position 10", r.stdout)
        for change in ("a:P2.089=0:50", "a:P2.049=0:2.0", "a:P2.032=0x0000:0x0003", "a:P2.000=35:60", "a:P2.024=0:40"):
            r = self.sh("write_params.py", change)
            self.assertEqual(r.returncode, 1, change)
            self.assertIn("REFUSED", r.stderr)
        self.assertIn("by itself", self.sh("write_params.py", "a:P2.000=35:43", "x:P2.004=163:170").stderr)
        self.assertEqual(self.log(), [])

    def test_written(self):
        for args in (["a:P2.000=35:43", "--write"], ["save", "a", "--write"]):
            self.assertEqual(self.hook("./write_params.py " + " ".join(args))[0], "ask")
            r = self.sh("write_params.py", *args, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log(), [["10", "0x221e", 5], ["10", "0x2200", 43], ["10", "0x221e", 8]])

    def test_other_axes_dont_need_it(self):
        s = json.loads(self.state.read_text())
        del s["drives"]["10"]
        self.put(drives=s["drives"])
        self.assertEqual(self.sh("write_params.py", "x:P2.031=19:20").returncode, 0)


for _name in [n for n in dir(writer.Case) if n.startswith("test_")]:       # those belong to test_write_params.py
    setattr(Drive, _name, None)

if __name__ == "__main__":
    unittest.main()
