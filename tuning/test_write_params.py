#!/usr/bin/env python3
"""Tests of write_params.py and the approval hook against simulated drives:  python3 test_write_params.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FAKE = '''#!/usr/bin/env python3
import json, os, sys
f = os.environ["FAKE_STATE"]; s = json.load(open(f)); a = sys.argv[1:]
if a[0] == "master":
    print("Master0\\n  Phase: Idle\\n  Active: " + s["active"]); sys.exit()
p, idx, sub = a[2], int(a[5], 16), a[6]
d = s["drives"][p]; four = {0x2125, 0x212c, 0x212d, 0x2312}
if a[0] == "upload":
    v = {0x1018: {"1": 0x1dd, "2": s["product"]}.get(sub), 0x6041: s["status"].get(p, 0x250)}.get(idx)
    v = d.get(hex(idx), 0) if v is None else v
    n = 2 if idx == 0x6041 else 4 if idx in four or idx == 0x1018 else 2
    print(" ".join("0x%02x" % b for b in v.to_bytes(n, "little"))); sys.exit()
assert a[0] == "download" and a[4] == ("uint32" if idx in four else "uint16"), a
s["log"].append([p, hex(idx), int(a[7])])
if s["fail"] and s["fail"][:2] == [p, hex(idx)] and s["fail"][2] > 0:
    s["fail"][2] -= 1; json.dump(s, open(f, "w"))
    sys.stderr.write("SDO transfer aborted\\n"); sys.exit(1)
if not (s["ignore"] == [p, hex(idx)]):
    d[hex(idx)] = int(a[7])
if idx == 0x221f and d["0x2220"] == 3:
    d["0x2200"] = 3 * int(a[7])
json.dump(s, open(f, "w"))
'''
DRIVE = {"0x2125": 32, "0x2200": 40, "0x2204": 163, "0x2206": 26, "0x221f": 19, "0x2220": 3, "0x2259": 30,
         "0x225e": 0x1090, "0x2217": 1000, "0x225b": 1000}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "ethercat").write_text(FAKE)
        (self.dir / "ethercat").chmod(0o755)
        self.state = self.dir / "state.json"
        self.env = dict(os.environ, PATH=f"{self.dir}:{os.environ['PATH']}", FAKE_STATE=str(self.state),
                        XDG_RUNTIME_DIR=str(self.dir), PYTHONDONTWRITEBYTECODE="1")
        self.put(active="no", product=0x6010, status={}, fail=None, ignore=None, log=[],
                 drives={p: dict(DRIVE) for p in ("11", "12", "13", "14")})

    def put(self, **kw):
        s = json.loads(self.state.read_text()) if self.state.exists() else {}
        s.update(kw)
        self.state.write_text(json.dumps(s))

    def drive(self, p, **kw):
        s = json.loads(self.state.read_text())
        s["drives"][p].update({f"0x{k[1:]}": v for k, v in kw.items()})
        self.state.write_text(json.dumps(s))

    def value(self, p, idx):
        return json.loads(self.state.read_text())["drives"][p].get(idx, 0)

    def log(self):
        return json.loads(self.state.read_text())["log"]

    def hook(self, command, tool="Bash", **given):
        call = {"tool_name": tool, "cwd": str(HERE), "tool_input": given or {"command": command}}
        run = subprocess.run([sys.executable, ROOT / ".claude/hooks/guard_params.py"], input=json.dumps(call),
                             capture_output=True, text=True, env=self.env)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)["hookSpecificOutput"] if run.stdout else {}
        return out.get("permissionDecision"), out.get("permissionDecisionReason", "")

    def run_script(self, args, approved=True):
        if approved and "--write" in args:
            self.assertEqual(self.hook(f"./write_params.py {args}")[0], "ask")
        run = subprocess.run([HERE / "write_params.py", *args.split()], capture_output=True, text=True,
                             env=self.env, stdin=subprocess.DEVNULL)
        return run.returncode, run.stdout + run.stderr

    def refused(self, args, word):
        code, text = self.run_script(args)
        self.assertEqual(code, 1, text)
        self.assertIn(word, text)
        self.assertEqual(self.log(), [])


class Script(Case):
    pair = "y1:P2.031=19:20 y2:P2.031=19:20"

    def test_write_gantry(self):
        code, text = self.run_script(f"{self.pair} --write --json {self.dir}/o.json")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.log(), [["13", "0x221e", 5], ["12", "0x221e", 5],
                                      ["13", "0x221f", 20], ["12", "0x221f", 20]])
        self.assertIn("also changed P2.000", text)
        self.assertEqual(json.loads((self.dir / "o.json").read_text())["drives"]["y1"]["P2.031"], 20)

    def test_plan_only_writes_nothing(self):
        self.assertEqual(self.run_script(self.pair)[0], 0)
        self.assertEqual(self.log(), [])

    def test_32_bit_and_scale(self):
        self.assertEqual(self.run_script("x:P1.037=3.2:5.5 --write")[0], 0)
        self.assertEqual(self.value("14", "0x2125"), 55)

    def test_no_ticket_and_single_use(self):
        self.assertIn("no approval", self.run_script(f"{self.pair} --write", approved=False)[1])
        self.assertEqual(self.log(), [])
        self.assertEqual(self.run_script("x:P2.089=30:31 --write")[0], 0)
        self.drive("14", x2259=30)
        self.assertIn("no approval", self.run_script("x:P2.089=30:31 --write", approved=False)[1])

    def test_rejected_ticket_is_cleared(self):
        self.hook("./write_params.py x:P2.089=30:31 --write")
        self.hook("ls")
        self.assertIn("no approval", self.run_script("x:P2.089=30:31 --write", approved=False)[1])

    def test_refusals(self):
        for args, word in (
                ("y1:P2.031=19:20 --write", "both"),
                ("y1:P2.031=19:20 y2:P2.031=19:21 --write", "both"),
                ("x:P2.031=18:20 --write", "not 18"),
                ("x:P2.089=30:60 --write", "at most 37"),
                ("x:P1.001=0:1 --write", "not a parameter"),
                ("x:P2.030=0:5 --write", "not a parameter"),
                ("x:P2.004=163:170 --write", "calculates"),
                ("x:P2.032=0x0003:0x0002 --write", "allowed"),
                ("x:P2.094=0x1090:0x1080 --write", "bits"),
                ("x:P2.032=0x0003:0x0000 x:P2.089=30:31 --write", "on its own"),
                ("x:P1.037=3.2:3.25 --write", "steps"),
                ("x:P2.031=19:19 --write", "nothing to change"),
                ("x:P2.091=100:130 --write", "outside"),
                ("b:P2.031=19:20 --write", "can't read")):
            with self.subTest(args):
                self.refused(args, word)

    def test_vibration_elimination_bit(self):
        self.drive("14", x225e=0x1110)
        code, text = self.run_script("x:P2.094=0x1110:0x1010 --write")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.value("14", "0x225e"), 0x1010)

    def test_gain_ratio(self):
        self.drive("14", x2200=16)
        self.refused("x:P2.089=30:34 --write", "2 x P2.000")

    def test_mode_0(self):
        self.drive("14", x2220=0)
        self.refused("x:P2.031=19:20 --write", "no effect")
        code, text = self.run_script("x:P2.004=163:200 x:P2.000=40:50 x:P2.089=30:37 --write")
        self.assertEqual(code, 0, text)
        self.assertEqual([self.value("14", i) for i in ("0x2204", "0x2200", "0x2259")], [200, 50, 37])

    def session(self, *reads, source="ethercat", steps=""):
        """A tuning session in which `guide/tune.py read` found these values, one after the other. Returns a plan maker."""
        code = ("import sys, json; sys.path.insert(0, 'guide'); import tune, engine\n"
                "for f in ('init', *json.loads(sys.argv[1])):\n"
                "    s = tune.Session('t'); s.dir.mkdir(parents=True, exist_ok=True)\n"
                "    evs = s.raw() if s.path.exists() else []\n"
                "    ev = {'type': 'init'} | ({'steps': sys.argv[3]} if sys.argv[3] else {}) if f == 'init' else {'type': 'params', 'drives': f, 'source': sys.argv[2]}\n"
                "    ev |= {'n': len(evs) + 1, 'prev': s.prev if evs else tune.FIRST}\n"
                "    ev['hash'] = tune.sha(tune.canonical(ev))\n"
                "    s.path.open('a').write(tune.canonical(ev) + chr(10))\n")
        self.env["TUNE_SESSIONS"] = str(self.dir / "sessions")
        subprocess.run([sys.executable, "-c", code, json.dumps(reads), source, steps], cwd=HERE, env=self.env, check=True)

        def plan(*changes):
            path = self.dir / "plan.json"
            path.write_text(json.dumps({"reason": "back", "session": "t", "changes": changes}))
            return f"--plan {path} --write"
        return plan

    def test_large_steps_only_in_a_session_that_has_them(self):
        self.drive("14", x2220=0)
        self.drive("13", x2220=0)
        self.drive("12", x2220=0)
        y = lambda *c: [f"{d}:{x}" for x in c for d in ("y1", "y2")]
        calc = y("P1.037=3.2:7.6", "P2.004=163:127")
        self.refused(self.session({"x": self.X})(*calc), "at most 6.4")
        plan = self.session({"x": self.X}, steps="large")
        code, text = self.run_script(plan(*calc))
        self.assertEqual(code, 0, text)
        self.assertEqual([self.value("13", i) for i in ("0x2125", "0x2204")], [76, 127])
        self.put(log=[])
        self.refused(plan(*y("P2.004=127:204")), "at most 203")                 # 60 % and no more
        self.refused(plan(*y("P2.089=30:61")), "at most 60")
        self.refused(plan(*y("P1.037=7.6:9.0", "P2.004=127:180")), "would rise by")      # the product counts, not each value
        self.refused("y1:P2.004=127:204 y2:P2.004=127:204 --write", "at most 158")       # by hand the small step stays

    X = {"P1.037": 38.2, "P2.000": 64, "P2.004": 257, "P2.006": 41, "P2.089": 75}

    def cleared(self):
        self.drive("14", x2220=0, x2125=0, x2200=0, x2204=0, x2206=0, x2259=0)

    def test_from_0_back_to_the_value_before(self):
        plan = self.session({"x": self.X}, {"x": {p: 0 for p in self.X}})
        self.cleared()
        code, text = self.run_script(plan("x:P1.037=0:38.2", "x:P2.000=0:64", "x:P2.004=0:257", "x:P2.006=0:41", "x:P2.089=0:75"))
        self.assertEqual(code, 0, text)
        self.assertNotIn("WARNING", text)
        self.assertEqual([self.value("14", i) for i in ("0x2125", "0x2200", "0x2204", "0x2206", "0x2259")], [382, 64, 257, 41, 75])
        self.put(log=[])
        self.refused("x:P2.004=257:322 --write", "at most 321")       # the usual step limit holds again

    def test_from_0_not_above_the_value_before(self):
        plan = self.session({"x": {**self.X, "P2.004": 300}}, {"x": self.X}, {"x": {p: 0 for p in self.X}})
        self.cleared()
        self.refused(plan("x:P2.004=0:258"), "at most 257")
        self.refused(plan("x:P1.037=0:38.3"), "at most 38.2")

    def test_from_0_without_a_known_value(self):
        self.cleared()
        self.env["TUNE_SESSIONS"] = str(self.dir / "sessions")
        self.refused("x:P2.004=0:20 --write", "no session")
        plan = self.session({"y1": self.X})
        self.refused(plan("x:P2.004=0:20"), "no earlier value")

    def test_from_0_typed_values_dont_count(self):
        plan = self.session({"x": self.X}, source="typed")
        self.cleared()
        self.refused(plan("x:P2.004=0:20"), "no earlier value")

    def test_from_0_edited_session(self):
        plan = self.session({"x": self.X})
        f = self.dir / "sessions" / "t" / "events.jsonl"
        f.write_text(f.read_text().replace("257", "900"))
        self.cleared()
        self.refused(plan("x:P2.004=0:800"), "was changed")

    def test_from_0_absolute_range(self):
        plan = self.session({"x": {**self.X, "P2.089": 200}})
        self.cleared()
        self.refused(plan("x:P2.089=0:200"), "outside")

    def test_partly_back_warns(self):
        plan = self.session({"x": self.X})
        self.cleared()
        code, text = self.run_script(plan("x:P2.004=0:257"))
        self.assertEqual(code, 0, text)
        self.assertIn("P2.000, P2.089 = 0", text)

    def test_standstill(self):
        self.put(active="yes")
        self.refused(f"{self.pair} --write", "LinuxCNC")
        self.put(active="no", status={"11": 0x1237})
        self.refused(f"{self.pair} --write", "servo of z is on")
        self.put(status={}, product=1)
        self.refused(f"{self.pair} --write", "should be the A3")

    def test_second_drive_fails(self):
        self.put(fail=["12", "0x221f", 1])
        code, text = self.run_script(f"{self.pair} --write")
        self.assertEqual(code, 2)
        self.assertIn("old values are back", text)
        self.assertEqual([self.value(p, "0x221f") for p in ("12", "13")], [19, 19])

    def test_restore_fails(self):
        self.put(fail=["12", "0x221f", 9])
        code, text = self.run_script(f"{self.pair} --write")
        self.assertEqual(code, 2)
        self.assertIn("NOT RESTORED", text)

    def test_readback_differs(self):
        self.put(ignore=["14", "0x2259"])
        code, text = self.run_script("x:P2.089=30:31 --write")
        self.assertEqual(code, 2)
        self.assertIn("read back 30", text)

    def test_volatile_mode_refused_by_drive(self):
        self.put(ignore=["14", "0x221e"])
        code, text = self.run_script("x:P2.089=30:31 --write")
        self.assertEqual((code, self.value("14", "0x2259")), (2, 30))
        self.assertIn("No tuning value was changed", text)

    def test_auxiliary_function_switched_off(self):
        """-5 is the manual's 'disable function 5' (Table 7.2.14), read back as 65531 on the mill after ASDA-Soft."""
        self.drive("14", x221e=65531, x2220=0)
        code, text = self.run_script("save x --write")
        self.assertEqual((code, self.log()), (0, [["14", "0x221e", 8]]), text)
        self.drive("14", x221e=65531)
        self.assertEqual(self.run_script("x:P2.089=30:31 --write")[0], 0)
        self.assertEqual(self.value("14", "0x221e"), 5)

    def test_save_refuses_cleared_gains(self):
        self.drive("14", x2200=0)
        self.refused("save x --write", "P2.000")

    def test_save(self):
        self.assertEqual(self.run_script("save y1 y2 --write")[0], 0)
        self.assertEqual(self.log(), [["13", "0x221e", 8], ["12", "0x221e", 8]])
        self.put(log=[])
        self.drive("12", x221f=25)
        self.refused("save y1 y2 --write", "differ")
        self.refused("save y1 --write", "save y1 y2")


class Hook(Case):
    def plan(self, changes):
        path = self.dir / "plan.json"
        path.write_text(json.dumps({"reason": "X lags 3 ms", "changes": changes,
                                    "run": {"program": "nc/tune_x.ngc", "area_abs_mm": {"x": [10, 500]}}}))
        return path

    def test_plan_with_run(self):
        path = self.plan(["x:P2.089=30:31"])
        decision, text = self.hook(f"./guide/tune.py step {path} --write")
        self.assertEqual(decision, "ask")
        for part in ("X P2.089: 30 -> 31", "X lags 3 ms", "START THE TEST RUN", "[10, 500]"):
            self.assertIn(part, text)
        self.assertEqual(len(list(self.dir.glob("groot-approval-*"))), 2)
        code, out = self.run_script(f"--plan {path} --write", approved=False)
        self.assertEqual(code, 0, out)

    def test_changed_plan_is_not_approved(self):
        path = self.plan(["x:P2.089=30:31"])
        self.hook(f"./guide/tune.py step {path} --write")
        self.plan(["x:P2.089=30:37"])
        self.assertIn("no approval", self.run_script(f"--plan {path} --write", approved=False)[1])

    def test_run_without_changes(self):
        path = self.plan([])
        self.assertIn("no values", self.hook(f"./guide/tune.py step {path} --write")[1])
        self.assertEqual(len(list(self.dir.glob("groot-approval-*"))), 1)

    def test_decisions(self):
        change = "x:P2.089=30:31 --write"
        for command, decision in (
                (f"./write_params.py {change}", "ask"),
                (f"cd {ROOT} && tuning/write_params.py {change}", "ask"),
                ("./write_params.py x:P2.089=30:31", None),
                ("./read_params.py", None),
                ("ethercat upload -p 14 -t raw 0x2200 0", None),
                ("cat write_params.py", None),
                (f"echo yes | ./write_params.py {change}", "deny"),
                (f"script -qc './write_params.py {change}'", "deny"),
                (f"./write_params.py {change} && ls", "deny"),
                (f"./write_params.py {change}\nls", "deny"),
                (f"python3 write_params.py {change}", "deny"),
                (f"/tmp/write_params.py {change}", "deny"),
                ("python3 -c 'import write_params'", "deny"),
                ("./guide/tune.py step a.json b.json --write", "deny"),
                ("ethercat download -p 14 -t uint16 0x2259 0 76", "deny"),
                ("sudo /usr/bin/ethercat -p 14 download 0x2259 0 76", "deny"),
                ("python3 -c \"run(['ethercat', 'download', '-p'])\"", "deny"),
                ("python3 -c 'import linuxcnc; linuxcnc.command().mdi(\"G0 X1\")'", "ask")):
            with self.subTest(command):
                self.assertEqual(self.hook(command)[0], decision)

    def test_files(self):
        self.assertEqual(self.hook("", "Edit", file_path="/x/tuning/write_params.py", new_string="a")[0], "ask")
        self.assertEqual(self.hook("", "Write", file_path="/x/a.sh", content="ethercat download -p 1")[0], "ask")
        self.assertIsNone(self.hook("", "Write", file_path="/x/a.md", content="hello")[0])


if __name__ == "__main__":
    unittest.main()
