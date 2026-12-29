#!/usr/bin/env python3
"""python3 tuning/test_send_report.py - a second, needs neither LinuxCNC nor a network."""
import nomill  # noqa: F401  no tests on the mill's computer

import contextlib
import gzip
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import send_report


class SendReport(unittest.TestCase):
    def test_every_file_reaches_its_round_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp)
            session = here / "guide" / "sessions" / "xy-9"
            for d in (session / "rounds", session / "analysis", here / "analysis"):
                d.mkdir(parents=True)
            (here / "rec.csv").write_bytes(b"data")
            for n in (1, 5):
                (session / "analysis" / f"00{n}-x.png").write_bytes(b"png%d" % n)
                (here / "analysis" / f"x-{n}.png").write_bytes(b"png%d" % n)
                (here / "analysis" / f"x-{n}.dit").write_bytes(b"dit%d" % n)
            sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
            events = [{"type": "analysis", "n": n, "drive": "x", "image": f"analysis/00{n}-x.png", "image_sha256": sha(b"png%d" % n)} for n in (1, 5)]
            events[1:1] = [{"type": "record", "n": n, "program": p, "csv": "rec.csv", "sha256": s}
                           for n, p, s in ((2, "x", sha(b"data")), (3, "x", sha(b"data")), (4, "y", "other"))]
            (session / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
            for n, p in ((2, "x"), (3, "x"), (4, "y")):
                (session / "rounds" / f"00{n}-{p}.json").write_text(json.dumps({"id": f"r{n}"}))
            got = {}
            with mock.patch.multiple(send_report, HERE=here, SESSIONS=session.parent, server=lambda: ("", ""),
                                     call=lambda m, path, data, kind: got.setdefault(path, []).append(data)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(send_report.main([]), 0)
                self.assertEqual(send_report.main([]), 0)
            files = "/api/axis/runs/r%d/files/"
            self.assertEqual({k: len(v) for k, v in got.items()}, {
                "/api/axis/runs": 3,
                files % 2 + "recording.csv.gz": 1, files % 2 + "analysis-001-x.png": 1, files % 2 + "analysis-001-x.dit": 1,
                files % 3 + "recording.csv.gz": 1, files % 3 + "analysis-005-x.png": 1, files % 3 + "analysis-005-x.dit": 1})
            self.assertEqual(gzip.decompress(got[files % 2 + "recording.csv.gz"][0]), b"data")
            self.assertEqual(got[files % 3 + "analysis-005-x.dit"], [b"dit5"])


if __name__ == "__main__":
    unittest.main()
