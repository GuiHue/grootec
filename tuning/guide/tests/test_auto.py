"""The automatic mode of A: who may use it, and what it refuses. LinuxCNC itself isn't started here. A few seconds."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import json
import re
import subprocess
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1])]
import approval  # noqa: E402
import auto_a  # noqa: E402
import runner  # noqa: E402
import test_z  # noqa: E402

TUNING = runner.TUNING
INI = auto_a.INI.read_text(encoding="utf-8")


def plan(changes=(), program="a"):
    return {"changes": list(changes), **({"run": runner.run_block(program)} if program else {})}


class Lock(unittest.TestCase):
    def check(self, text):
        with mock.patch.object(Path, "read_text", return_value=text):
            return auto_a.unlocked()

    def test_only_the_configuration_of_a_is_locked(self):
        self.assertEqual(auto_a.unlocked(), [])
        for name in ("x", "y", "z", "xy"):
            self.assertTrue(auto_a.unlocked(TUNING / f"tune-{name}.ini"), name)
        for name in ("grootec.ini", "grootec-axes.ini"):
            self.assertTrue(auto_a.unlocked(TUNING.parent / name), name)

    def test_each_single_value_counts(self):
        for name in ("AXIS_X", "AXIS_Y", "AXIS_Z", "JOINT_0", "JOINT_1", "JOINT_2", "JOINT_3"):
            for key, value in (("MIN_LIMIT", "-5"), ("MAX_LIMIT", "5"), ("MAX_LIMIT", "x"), ("HOME_SEARCH_VEL", "10"), ("HOME_LATCH_VEL", "1"),
                               ("HOME_OFFSET", "2"), ("HOME", "3"), ("HOME_USE_INDEX", "YES")):
                if name.startswith("AXIS") and key.startswith("HOME"):
                    continue
                text, n = re.subn(rf"(^\[{name}\]\n(?:(?!\[).*\n)*?{key}\s*=\s*)\S+", rf"\g<1>{value}", INI, count=1, flags=re.M)
                self.assertEqual(n, 1, (name, key))
                self.assertTrue(any(name in s and key in s for s in self.check(text)), (name, key, value))
            self.assertTrue(self.check(re.sub(rf"(^\[{name}\]\n(?:(?!\[).*\n)*?)MIN_LIMIT.*\n", r"\1", INI, count=1, flags=re.M)), name)
        self.assertTrue(self.check(INI.replace("coordinates=XYYZA", "coordinates=XYZA").replace("COORDINATES = XYYZA", "COORDINATES = XYZA")))

    def test_running_linuxcnc(self):
        pins = {}
        auto = auto_a.Auto(print)
        auto.mill = types.SimpleNamespace(s=mock.Mock(ini_filename=str(auto_a.INI)))
        with mock.patch.object(auto_a.Mill, "getp", side_effect=lambda p: pins.get(p, "0.001")):
            auto.check_running()
            for pin in ("ini.x.max_limit", "ini.2.min_limit", "ini.3.min_limit", "ini.z.min_limit"):
                for bad in ("-200", None):
                    pins[pin] = bad
                    with self.assertRaisesRegex(runner.Problem, "locked"):
                        auto.check_running()
                del pins[pin]
            auto.mill.s.ini_filename = str(TUNING / "tune-xy.ini")
            with self.assertRaisesRegex(runner.Problem, "tune-xy.ini"):
                auto.check_running()

    def test_a_locked_axis_moves(self):
        auto = auto_a.Auto(print)
        auto.stand = [0, 1, 2, 3]
        for now, bad in (([0.1, 1, 2, 2.6], None), ([0, 1, 2.6, 3], "Y2"), ([0, 1, 2, float("nan")], "Z")):
            with mock.patch.object(auto, "places", return_value=now):
                if bad:
                    with self.assertRaisesRegex(runner.Problem, f"{bad} is locked"):
                        auto.check_still()
                else:
                    auto.check_still()


class Allowed(unittest.TestCase):
    def setUp(self):
        self.stopped = self.enterContext(mock.patch.object(auto_a, "STOPPED", mock.Mock()))
        self.stopped.exists.return_value = False

    def test_only_a(self):
        for ok in (plan(), plan(["a:P2.002=0:25"], "a_large"), plan(["a:P2.032=0x0001:0x0000"], None)):
            self.assertIsNone(auto_a.not_allowed(ok))
        for no in (plan(["x:P2.004=226:271"]), plan(["a:P2.002=0:25", "z:P2.002=0:25"], None), plan((), "z"), plan((), "x"), plan((), "validate"),
                   {"changes": [], "run": {**runner.run_block("a"), "area_abs_mm": {"a": [-10, 700]}}}):
            self.assertTrue(auto_a.not_allowed(no), no)
        with mock.patch.object(auto_a, "unlocked", return_value=["[AXIS_X] MAX_LIMIT = 672"]):
            self.assertIn("AXIS_X", auto_a.not_allowed(plan()))
        with self.assertRaises(runner.Problem):
            runner.execute("z", {}, "l", print, auto_a.Auto(print))

    def test_stopped(self):
        self.stopped.exists.return_value = True
        self.stopped.read_text.return_value = "The machine was switched off.\n"
        self.assertIn("--resume", auto_a.not_allowed(plan()))


class Session(test_z.Solo):
    """Through the command line and the approval hook. The machine is replaced at runner.execute."""
    axis, mode = "a", "feedforward"

    def setUp(self):
        super().setUp()
        self.env = {"XDG_RUNTIME_DIR": str(self.dir)}
        self.enterContext(mock.patch.dict("os.environ", self.env))
        self.enterContext(mock.patch.object(approval, "DIR", self.dir))
        self.stopped = self.dir / "stopped"
        self.enterContext(mock.patch.object(auto_a, "STOPPED", self.stopped))
        self.enterContext(mock.patch.object(auto_a.Auto, "ready"))

    def hook(self, command):
        r = subprocess.run([sys.executable, str(TUNING.parent / ".claude/hooks/guard_params.py")], capture_output=True, text=True,
                           input=json.dumps({"tool_name": "Bash", "cwd": str(TUNING), "tool_input": {"command": command}}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout else None

    def baseline(self):
        """The command for the first run."""
        self.cli("new", "a1", "--axis", "a", "--motor", test_z.MOTOR)
        s = self.follow(("GATE",))
        self.assertEqual(s["gate"]["name"], "compared")
        self.assertIn("P2.000 = ", " ".join(s["checks"]))
        self.assertEqual(self.hook("./guide/tune.py approve compared done"), "ask")
        self.cli("approve", "compared", "done")
        self.follow(("RECORD",))                                                      # the values of the setup
        return json.loads(self.cli("plan", "--json"))

    def auto(self, plan_, result, code=0):
        with mock.patch.object(runner, "execute", side_effect=[result]) as run:
            out = self.cli("auto", plan_, code=code)
        return out, run

    def test_round(self):
        p = self.baseline()
        self.assertEqual(p["command"], f"./guide/tune.py auto {p['plan']}")
        self.assertIn("No approval", self.auto(p["plan"], None, code=1)[0])          # the hook wasn't asked
        self.assertEqual(self.hook(p["command"]), "allow")
        out, run = self.auto(p["plan"], self.record("a"))
        self.assertIsInstance(run.call_args.args[4], auto_a.Auto)
        self.assertIn("nobody was asked about noise", out)
        self.assertFalse(self.stopped.exists())
        self.assertIn('"auto":true', (self.dir / "sessions/a1/events.jsonl").read_text())
        self.assertIn("no difference", self.cli("replay"))

    def test_unexpected_end_needs_the_user(self):
        p = self.baseline()
        self.hook(p["command"])
        out, _ = self.auto(p["plan"], runner.Problem("The machine was switched off.", moved=True), code=2)
        self.assertIn("--resume", out)
        self.assertIn("switched off", self.stopped.read_text())
        self.assertIn("Only the user", self.auto(p["plan"], None, code=1)[0])
        self.assertIn("Only the user", self.cli("auto", "--resume", code=1))
        self.assertIn("Not automatic", self.cli("plan"))
        approval.grant("resume", ["resume"])                                          # what the hook does while it asks
        self.cli("auto", "--resume")
        self.assertFalse(self.stopped.exists())

    def test_guard_goes_on(self):
        p = self.baseline()
        self.hook(p["command"])
        self.auto(p["plan"], runner.Problem("GUARD TRIPPED", moved=True, trip=3), code=2)
        self.assertFalse(self.stopped.exists())
        self.assertEqual(self.next()["kind"], "STOP")                                 # nothing changed before it

    def test_hook(self):
        p = self.baseline()
        for cmd, want in ((p["command"], "allow"), (f"cd {TUNING} && {p['command']}", "allow"), (p["command"] + "; ls", "deny"), ("true && " + p["command"], "deny"),
                          ("./guide/tune.py auto --resume", "ask"), ("./guide/tune.py step " + p["plan"] + " --write", "ask"),
                          ("./write_params.py save a --write", "ask"), ("./write_params.py a:P2.000=35:43 --write", "ask"),
                          ("./guide/tune.py next", "allow"), ("./guide/tune.py plan", "allow"), ("./guide/tune.py read", "allow"), ("./guide/tune.py read --save /tmp/x", None),
                          ('./guide/tune.py propose a:P2.002=25 --predict lag_a=22 --see "a (b); c" --cause "x" --why "y" --after "z"', "allow"),
                          ('./guide/tune.py propose --done --reason "$(rm x)"', None), ("./guide/tune.py next; rm x", None), ("./guide/tune.py next > x", None),
                          ("./guide/tune.py approve large run", "allow"), ("/tmp/tune.py next", None)):
            self.assertEqual(self.hook(cmd), want, cmd)

    def test_other_sessions(self):
        self.cli("new", "z1", "--axis", "z")
        for cmd in ("./guide/tune.py next", "./guide/tune.py plan"):
            self.assertIsNone(self.hook(cmd))
        self.assertIn("for A alone", self.cli("auto", "x.json", code=1))
        f = self.dir / "z.json"
        f.write_text(json.dumps(plan((), "z")))
        self.assertEqual(self.hook(f"./guide/tune.py auto {f}"), "deny")


if __name__ == "__main__":
    unittest.main()
