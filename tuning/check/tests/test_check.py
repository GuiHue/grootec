#!/usr/bin/env python3
"""Tests of the quick check with the simulated mill: python3 -m unittest discover -s tuning/check/tests"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE.parent), str(TUNING / "guide")]
import check  # noqa: E402
import sim  # noqa: E402

STAMP = "20261222-120000"


def record(folder, axis="x", strokes=None, feed=6000, hold=0, stamp=STAMP, plant=None):
    """What record.sh writes when nc/check_<axis>.ngc runs on the simulated mill."""
    measured = sim._single
    n, lo, hi, _ = check.WARMUP[axis]

    def with_warmup(p, y_axis, a, b):
        def go(q):
            p.line(*((336.0, q) if y_axis else (q, 627.0)), feed)
        p.line(336.0, 627.0, 3000)
        go(lo)
        for i in range((n if strokes is None else strokes) // 2):
            go(hi)
            go(lo)
            p.dwell(hold if i == 2 else 0)
        measured(p, y_axis, a, b)
    csv = Path(folder) / f"rec-{axis}-check-{stamp}.csv"
    with mock.patch.object(sim, "_single", with_warmup):
        sim.simulate(axis, plant=plant, out=csv)
    csv.with_suffix(".params.json").write_text(json.dumps({"read_at": "", "drives": {"x": {"P2.089": 75.0, "P2.094": "0x1090", "P2.030": 5}}}))
    return csv


class Toolcrib(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.command, self.path, self.headers["Authorization"], body))
        out = json.dumps({"id": "", "result": {"verdict": "no_reference", "reasons": [], "param_changes": [], "items": []}}).encode()
        self.send_response(self.server.code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    do_PUT = do_POST

    def log_message(self, *a):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for p in (mock.patch.object(check, "RUNS", self.tmp / "runs"), mock.patch.object(check, "CONFIG", self.tmp / "none.json")):
            p.start()
            self.addCleanup(p.stop)
        self.server = HTTPServer(("127.0.0.1", 0), Toolcrib)
        self.server.got, self.server.code = [], 200
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def main(self, *args, url=None, csv=None):
        env = {"TOOLCRIB_URL": self.url if url is None else url, "TOOLCRIB_TOKEN": "t", "no_proxy": "*"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(check, "record", lambda axis: csv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check.main(list(args))
        return code, out.getvalue(), err.getvalue()


class Programs(unittest.TestCase):
    def test_measurement_is_the_one_of_the_guide(self):
        """Without header and warm-up the check program is the guide program, line by line. Two differences are meant: the guide
        runs X at Y50 and parks near the home switches afterwards; neither changes what is measured on the axis."""
        for axis in check.WARMUP:
            guide = (TUNING / "nc" / f"guide_{axis}.ngc").read_text().split("\n\n", 1)[1]
            guide = guide.partition("\n( --- not measured: close to the home switches")[0] + "M2\n"
            guide = guide.replace("X336 Y50\n", "X336 Y627\n")
            text = (TUNING / "nc" / f"check_{axis}.ngc").read_text().split("\n\n", 1)[1]
            a, b = text.index("( --- warm-up"), text.index("( --- end of warm-up --- )\n")
            warm = text[a:b]
            self.assertEqual(text[:a] + text[b + len("( --- end of warm-up --- )\n"):], guide)
            strokes, lo, hi, feed = check.WARMUP[axis]
            self.assertIn(f"\nF{feed * 60}\n", warm)
            self.assertIn(f"LT {strokes // 2}]", warm)
            self.assertTrue(warm.endswith("F3000\n"))
            for q in (lo, hi):
                self.assertIn(f"\n  G53 G1 {axis[0].upper()}{q}\n", warm)


class Record(unittest.TestCase):
    """record() with a stand-in for record.sh."""
    def go(self, script):
        with tempfile.TemporaryDirectory() as tmp:
            sh = Path(tmp) / "record.sh"
            sh.write_text("#!/bin/sh\ncd \"$(dirname \"$0\")\"\n" + script)
            sh.chmod(0o755)
            out = io.StringIO()
            with mock.patch.object(check, "TUNING", Path(tmp)), contextlib.redirect_stdout(out):
                try:
                    return check.record("x").name, out.getvalue(), None
                except check.Failed:
                    return None, out.getvalue(), sorted(f.name for f in Path(tmp).iterdir())

    def test_good(self):
        name, out, _ = self.go('[ "$1 $2" = "x check" ] && [ -d "$TUNE_SESSIONS" ] || exit 1\n'
                               'touch rec-x-check-1.csv; echo "recording to rec-x-check-1.csv"; echo "program is running ..."')
        self.assertEqual(name, "rec-x-check-1.csv")
        self.assertIn("nc/check_x.ngc", out)

    def test_aborted_leaves_nothing(self):
        _, _, left = self.go('touch rec-1.csv rec-1.params.json; echo "recording to rec-1.csv"; exit 1')
        self.assertEqual(left, ["record.sh"])


class Check(Base):
    def test_run_stores_sends_and_cleans_up(self):
        csv = record(self.tmp)
        code, out, err = self.main("run", "x", "--note", "Riemen gespannt", csv=csv)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Noch keine Referenz", out)
        folder = self.tmp / "runs" / f"check-x-{STAMP}"
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["recording.csv.gz", "run.json", "sent.json"])
        self.assertFalse(csv.exists() or csv.with_suffix(".params.json").exists())
        post, put = self.server.got
        self.assertEqual(post[:3], ("POST", "/api/axis/runs", "Bearer t"))
        doc = json.loads(post[3])
        self.assertEqual((doc["note"], doc["params"]["x"]["P2.089"], doc["program"]["name"]), ("Riemen gespannt", 75.0, "check_x"))
        self.assertNotIn("P2.030", doc["params"]["x"])
        self.assertAlmostEqual(doc["metrics"]["axes"]["x"]["lag_ms"], 15.28, 1)
        self.assertEqual(put[1], f"/api/axis/runs/check-x-{STAMP}/files/recording.csv.gz")
        self.assertEqual(put[3], (folder / "recording.csv.gz").read_bytes())

    def test_y(self):
        code, out, _ = self.main("run", "y", csv=record(self.tmp, "y"))
        self.assertEqual(code, 0)
        self.assertIn("Portal", out)

    def test_large_range_is_a_program_of_its_own(self):
        for axis in "xy":
            code, _, err = self.main("run", axis, "--large", csv=record(self.tmp, f"{axis}_large"))
            self.assertEqual((code, err), (0, ""))
        names = [json.loads(g[3]).get("program", {}).get("name") for g in self.server.got if g[0] == "POST"]
        self.assertEqual(names, ["check_x_large", "check_y_large"])

    def test_small_recording_is_refused_as_large(self):
        code, _, err = self.main("run", "x", "--large", csv=record(self.tmp))
        self.assertEqual(code, 1)
        self.assertFalse((self.tmp / "runs").exists() or self.server.got)

    def test_toolcrib_away_keeps_the_check(self):
        code, _, err = self.main("run", "x", csv=record(self.tmp), url="http://127.0.0.1:1")
        self.assertEqual(code, 3)
        self.assertIn("nicht erreichbar", err)
        self.server.code = 500
        self.assertEqual(self.main("send")[0], 3)
        self.server.code = 200
        self.assertEqual(self.main("send")[0], 0)
        self.assertIn("Nichts zu senden", self.main("send")[1])

    def test_unusable_recordings_are_refused(self):
        for why, how in (("fehlt", {"strokes": 4}), ("Override", {"feed": 5000}), ("angehalten", {"hold": 5})):
            csv = record(self.tmp, **how)
            code, _, err = self.main("run", "x", csv=csv)
            self.assertEqual(code, 1, why)
            self.assertIn(why, err)
            self.assertFalse(csv.exists())
        csv = record(self.tmp)
        lines = csv.read_text().splitlines(keepends=True)
        csv.write_text("".join(lines[:len(lines) // 2 + 60000]))
        code, _, err = self.main("run", "x", csv=csv)
        self.assertIn("unbrauchbar", err)
        self.assertFalse((self.tmp / "runs").exists() or self.server.got)

    def test_not_set_up(self):
        code, _, err = self.main("run", "x", csv=record(self.tmp), url="")
        self.assertEqual(code, 3)
        self.assertIn("nicht eingerichtet", err)


if __name__ == "__main__":
    unittest.main()
