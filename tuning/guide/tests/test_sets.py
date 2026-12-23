"""Stored sets: save, compare and switch, with simulated drives (no numpy, no machine)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import io
import json
import os
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent), str(TUNING)]
import engine  # noqa: E402
import read_params as rp  # noqa: E402
import test_engine  # noqa: E402
import test_write_params as writer  # noqa: E402

POS = {"x": "14", "y1": "13", "y2": "12"}


class Sets(test_engine.Cli):
    """Borrows the command line helpers of the engine tests, not the tests."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"TUNE_SETS": str(self.dir / "sets")}))
        sys.modules.pop("sets", None)
        import sets
        self.sets = sets
        for name, mode in (("a", "2dof"), ("b", "feedforward")):
            self.p = test_engine.drive_params()
            for v in self.p.values():
                v.update({"P2.032": 0, "P2.047": 0} | ({"P2.003": 5} if mode == "feedforward" else {}))
            self.cli("new", name, "--rules", "--mode", mode)
            self.assertEqual(self.follow(150)["kind"], "DONE")
            self.set("save", name)

    def set(self, *a, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(self.sets.main(list(a)), code, out.getvalue())
        return out.getvalue()

    def drives(self, name):
        """Fake drives that hold this set."""
        case = writer.Case("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.env |= {"TUNE_SETS": str(self.dir / "sets"), "TUNE_SESSIONS": str(self.dir / "sessions")}
        full = {POS[d]: {hex(rp.index(p)): writer_number(p, t) for p, t in v.items()} for d, v in self.sets.load(name)["drives"].items()}
        case.put(drives={"11": dict(writer.DRIVE), **full})
        return case

    def test_everything(self):
        text = self.set("save", "a", "--session", "a", code=1)
        self.assertIn("--replace", text)
        self.assertIn("Feedforward", self.set("list"))
        text = self.set("compare", "a", "b")
        for part in ("Nachlauf X", "Überschwingen X", "Kreis", "Größter Bahnfehler"):
            self.assertIn(part, text)

        case = self.drives("a")
        code, text = case.run_script("set b")
        self.assertEqual((code, case.log()), (0, []), text)
        self.assertIn("no approval", case.run_script("set b --write", approved=False)[1])
        ask, prompt = case.hook("./write_params.py set b --write")
        self.assertEqual(ask, "ask")
        self.assertIn("feedforward", prompt)
        code, text = case.run_script("set b --write")
        self.assertEqual(code, 0, text)
        self.assertIn("tune.py use b", text)
        want = self.sets.load("b")["drives"]
        for d, v in want.items():
            for p, t in v.items():
                self.assertEqual(case.value(POS[d], hex(rp.index(p))), writer_number(p, t), (d, p))
        first = [e[1] for e in case.log() if e[1] != hex(rp.index("P2.030"))][:3]
        self.assertEqual(set(first), {hex(rp.index("P2.094"))})
        self.assertIn("already", case.run_script("set b")[1])
        code, text = case.run_script("set a --write")                             # and back, however large the step
        self.assertEqual(code, 0, text)

        # not in manual mode, a changed file, a missing recording
        case.drive("14", **{"x2220": 3})
        self.assertIn("manual mode", case.run_script("set b")[1])
        case.drive("14", **{"x2220": 0})
        f = self.dir / "sets/b.json"
        doc = json.loads(f.read_text())
        doc["drives"]["x"]["P2.000"] = "149"
        f.write_text(json.dumps(doc))
        self.assertIn("weicht", case.run_script("set b")[1])
        self.assertEqual(case.hook("./write_params.py set ../b --write")[0], "deny")

    def test_only_values_that_were_recorded(self):
        self.cli("use", "a")
        self.cli("params", "x", "P2.000=33", "--note", "ausprobiert", code=3)
        self.assertIn("fehlt eine saubere Aufnahme", self.set("save", "c", code=1))


def writer_number(p, text):
    import write_params
    return write_params.number(p, text)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(Sets(n) for n in ("test_everything", "test_only_values_that_were_recorded"))


if __name__ == "__main__":
    unittest.main()
