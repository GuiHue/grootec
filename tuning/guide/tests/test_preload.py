"""Around the test program: run-xy.sh shows the one of the waiting step, and its last lines park X and Y."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import runner  # noqa: E402


class Preload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for sh in ("run-xy.sh", "run-z.sh"):
            (self.dir / sh).write_bytes((runner.TUNING / sh).read_bytes())
        (self.dir / "nc").mkdir()
        (self.dir / "nc" / "guide_x.ngc").touch()
        (self.dir / "nc" / "guide_z.ngc").touch()
        (self.dir / "linuxcnc").write_text('#!/bin/sh\necho "$@"\n')
        (self.dir / "linuxcnc").chmod(0o755)
        self.waiting = self.dir / ".waiting-program"
        self.enterContext(mock.patch.object(runner, "WAITING", self.waiting))

    def start(self, *args):
        return subprocess.run(["sh", str(self.dir / "run-xy.sh"), *args], capture_output=True, text=True, check=True,
                              env={**os.environ, "PATH": f"{self.dir}:{os.environ['PATH']}"}).stdout.strip()

    def test_only_while_a_step_waits(self):
        self.assertEqual(self.start(), "tune-xy.ini")
        with runner.announced("x"):
            self.assertEqual(self.start(), "tune-xy.ini nc/guide_x.ngc")
            self.assertEqual(self.start("other.ngc"), "tune-xy.ini other.ngc")
        self.assertEqual(self.start(), "tune-xy.ini")

    def test_each_axis_has_its_own_configuration(self):
        def start(sh):
            return subprocess.run(["sh", str(self.dir / sh)], capture_output=True, text=True, env={**os.environ, "PATH": f"{self.dir}:{os.environ['PATH']}"})
        for program, right, wrong, want in (("z", "run-z.sh", "run-xy.sh", "tune-z.ini nc/guide_z.ngc"), ("x", "run-xy.sh", "run-z.sh", "tune-xy.ini nc/guide_x.ngc")):
            with runner.announced(program):
                self.assertEqual(start(right).stdout.strip(), want)
                r = start(wrong)
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertIn(right, r.stderr)

    def test_left_behind_by_a_crash(self):
        self.waiting.write_text("guide_x.ngc\n")
        self.assertEqual(self.start(), "tune-xy.ini")

    def test_missing_or_odd_name(self):
        for name in ("guide_none.ngc", "../guide_x.ngc", "guide_x.ngc -h", "x"):
            with runner.announced("x"):
                self.waiting.write_text(name + "\n")
                self.assertEqual(self.start(), "tune-xy.ini", name)

    def test_started_too_early(self):
        """The guard isn't armed yet: stop it. MDI, manual moves and other programs are left alone."""
        for idle, file, mode, stopped in ((0, "nc/guide_x.ngc", 2, True), (1, "nc/guide_x.ngc", 2, False), (0, "own.ngc", 2, False),
                                          (0, "nc/guide_x.ngc", 3, False)):
            command, mill = mock.Mock(), object.__new__(runner.Mill)
            mill.l = types.SimpleNamespace(INTERP_IDLE=1, MODE_AUTO=2, command=lambda c=command: c)
            mill.s = mock.Mock(interp_state=idle, file=file, task_mode=mode)
            self.assertEqual(mill.stop_early(), stopped)
            self.assertEqual(command.abort.called, stopped)

    def test_every_program_parks_after_the_recording(self):
        for program in runner.REACH:
            text = runner.program_file(program).read_text()
            if "z" in runner.axes(program):
                self.assertEqual(text[text.index("M68 E1 Q0"):].split("\n"), ["M68 E1 Q0", "M2", ""], program)
                continue
            tail = [ln for ln in text[text.index("M68 E1 Q0"):].splitlines() if ln and not ln.startswith("(")]
            self.assertEqual(tail, ["M68 E1 Q0", "M66 P0 L3 Q20", "o900 if [#5399 EQ 1]", "  F6000",
                                    f"  G53 G1 X{runner.PARK} Y{runner.PARK}", "o900 endif", "M2"], program)


if __name__ == "__main__":
    unittest.main()
