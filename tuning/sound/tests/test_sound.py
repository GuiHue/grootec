#!/usr/bin/env python3
"""Tests of the sound recording with made-up sound and stand-ins for LinuxCNC and arecord: python3 -m unittest discover -s tuning/sound/tests"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import contextlib
import http.server
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import unittest.mock
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
TUNING = HERE.parents[1]
sys.path[:0] = [str(HERE.parent)]
import analyze_sound as an  # noqa: E402
import make_nc  # noqa: E402

RATE = 48000
FEEDS = (1500, 3000, 4500, 6000)


def motion():
    """Z like nc/sound_z.ngc: 3 s standstill, then per feed twice down and up over 100 mm"""
    v = [np.zeros(3000)]
    for f in FEEDS:
        n = round(100 / (f / 60) * 1000)
        for way in (-1, 1) * 2:
            v += [np.full(n, way * f / 60), np.zeros(700)]
    return np.concatenate([*v, np.zeros(2000)])


def make(folder, stamp, tones=(), late=0.0, before=20.0, gain="60", hiss=0.002, channels=2):
    """rec-*.csv, .wav and .mic.json. tones = [(kind, hz or periods per mm, level)], kinds: loop, squeal, turns, still"""
    rng = np.random.default_rng(int(stamp[-2:]))
    v = motion()
    csv = Path(folder) / f"rec-sound_z-run-{stamp}.csv"
    first = 5000                                    # record.sh cuts the waiting time off, the numbers go on
    with open(csv, "w") as f:
        f.write("sample prog ver seg z_pos_cmd\n")
        n = len(v)
        np.savetxt(f, np.c_[np.arange(n) + first, np.full(n, 33), np.ones(n), np.ones(n), -20 + np.cumsum(v) / 1000], fmt="%.6g")
    t = np.arange(int((before + len(v) / 1000 + 4) * RATE)) / RATE
    speed = np.interp(t - before - late, np.arange(len(v)) / 1000, v, 0, 0)
    x = rng.normal(0, hiss, len(t)) * (1 + np.abs(speed) / 20)
    for kind, hz, level in tones:
        on = {"loop": speed != 0, "squeal": speed < -40, "still": np.ones(len(t)), "turns": speed != 0}[kind]
        phase = np.cumsum(np.abs(speed)) / RATE * hz if kind == "turns" else hz * t
        x += level * on * np.sin(2 * np.pi * phase)
    data = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(csv.with_suffix(".wav")), "wb") as w:
        w.setparams((channels, 2, RATE, 0, "NONE", ""))
        w.writeframes(np.column_stack([data // 8] * (channels - 1) + [data]).tobytes())
    csv.with_suffix(".mic.json").write_text(json.dumps({"name": "Mic", "gain": gain, "place": "Z", "mic_started": 1.8e9, "sampler_started": 1.8e9 + before - first / 1000}))
    return csv


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = an.main([str(a) for a in args])
    return code, out.getvalue() + err.getvalue()


class Sound(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def test_tells_the_tones_apart(self):
        csv = make(self.dir, "20270101-100001", [("loop", 620, 0.02), ("squeal", 4200, 0.03), ("turns", 20, 0.03), ("still", 8000, 0.02)], late=0.3)
        code, text = run(csv, "--no-send", "--png", self.dir / "p.png")
        self.assertEqual(code, 0, text)
        r = json.loads(csv.with_suffix(".sound.json").read_text())
        got = {t["kind"]: t for t in r["tones"]}
        self.assertEqual({k: got[k]["hz"] for k in ("fixed", "one-way", "still")}, {"fixed": 620, "one-way": 4200, "still": 8000})
        self.assertEqual((got["one-way"]["dirs"], got["one-way"]["feeds"]), ("-", [3000, 4500, 6000]))
        self.assertAlmostEqual(got["turns"]["per_unit"], 20, delta=0.2)
        self.assertEqual(len(r["tones"]), 4)
        self.assertAlmostEqual(r["shift_s"], 0.3, delta=0.05)
        self.assertIn("first recording", text)

    def test_only_the_program_stays(self):
        csv = make(self.dir, "20270101-100002", before=30)
        self.assertEqual(run(csv, "--only-trim")[0], 0)
        with wave.open(str(csv.with_suffix(".wav"))) as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertAlmostEqual(w.getnframes() / RATE, len(motion()) / 1000 + 2, delta=0.05)
            self.assertGreater(np.frombuffer(w.readframes(RATE), "<i2").std(), 40)      # the louder channel
        size = csv.with_suffix(".wav").stat().st_size
        self.assertEqual(run(csv, "--only-trim")[0], 0)                                 # a second time changes nothing
        self.assertEqual(csv.with_suffix(".wav").stat().st_size, size)

    def test_compares_with_the_round_before(self):
        a = make(self.dir, "20270101-100001", [("squeal", 4200, 0.03)])
        run(a, "--no-send")
        side = json.loads(a.with_suffix(".sound.json").read_text())
        side["at"] = "2020-01-01T00:00:00+00:00"                                        # both stand-ins have the same clock
        a.with_suffix(".sound.json").write_text(json.dumps(side))
        same = make(self.dir, "20270101-100002", [("squeal", 4200, 0.03)])
        self.assertIn("no tone is new, louder or gone", run(same, "--no-send")[1])
        same.with_suffix(".sound.json").unlink()
        worse = make(self.dir, "20270101-100003", [("squeal", 4200, 0.03), ("loop", 620, 0.02)])
        self.assertIn("new      Z 620 Hz", run(worse, "--no-send")[1])
        r = json.loads(worse.with_suffix(".sound.json").read_text())
        self.assertEqual([(q["hz"], q["change"]) for q in an.alarms(r["compared"])], [(620, "new")])
        other = make(self.dir, "20270101-100004", gain="80")
        code, text = run(other, "--no-send", "--compare", a.with_suffix(".sound.json"))
        self.assertIn("Levels can't be compared", text)

    def test_refuses(self):
        csv = make(self.dir, "20270101-100001", hiss=0)
        self.assertIn("heard nothing", run(csv, "--no-send")[1])
        csv = make(self.dir, "20270101-100002", before=20)
        with wave.open(str(csv.with_suffix(".wav"))) as w:
            p, half = w.getparams(), w.readframes(w.getnframes() // 2)
        with wave.open(str(csv.with_suffix(".wav")), "wb") as w:
            w.setparams(p)
            w.writeframes(half)
        self.assertIn("unplugged", run(csv, "--no-send")[1])

    def test_sends(self):
        got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                got.append((self.command, self.path, self.headers["Authorization"], len(body), body[:1]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
            do_PUT = do_POST

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        conf = self.dir / "toolcrib.json"
        conf.write_text(json.dumps({"url": f"http://127.0.0.1:{srv.server_port}", "token": "t"}))
        csv = make(self.dir, "20270101-100001")
        with unittest.mock.patch.dict(os.environ, {"TOOLCRIB_CONFIG": str(conf), "no_proxy": "127.0.0.1"}):
            text = run(csv)[1]
        self.assertIn("In toolcrib: ", text)
        self.assertEqual([g[0] for g in got], ["POST", "PUT", "PUT"])
        self.assertTrue(got[2][1].endswith("/files/sound.wav"))
        self.assertTrue(csv.with_suffix(".sound.sent").exists())


FAKE = {
    # LinuxCNC: idle for some calls, then runs sound_z until halsampler has written everything, then prog 0
    "halcmd": r'''#!/bin/sh
case "$1 $2" in
  "getp halui.program.is-idle") [ -e "$FAKE/go" ] && [ ! -e "$FAKE/end" ] && echo FALSE || echo TRUE ;;
  "getp motion.analog-out-01") [ -e "$FAKE/end" ] && echo 0 || { [ -e "$FAKE/go" ] && echo $FAKE_PROG || echo 0; } ;;
  "getp ini.z.min_limit") echo -200 ;; "getp ini.x.max_limit"|"getp ini.y.max_limit") echo 500 ;;
  "getp sampler.0.overruns") echo 0 ;; "getp "*) echo 1 ;;
esac
exit 0
''',
    "halsampler": r'''#!/bin/sh
sleep 0.4; touch "$FAKE/go"; cat "$FAKE/rows"; sleep 0.8; touch "$FAKE/end"; exec sleep 60
''',
    "arecord": r'''#!/bin/sh
for f; do :; done
echo "$*" > "$FAKE/arecord"
[ "$1" != -l ] || exit 0
case "$*" in *--dump-hw-params*) printf 'HW Params of device "hw":\nACCESS:  RW_INTERLEAVED\nFORMAT:  %s\nCHANNELS: [1 2]\nRATE: %s\n' "${FAKE_FORMAT:-S16_LE}" "${FAKE_RATE:-[44100 96000]}" >&2; exit 1 ;; esac
[ -z "$FAKE_MIC_BROKEN" ] || { echo "arecord: main:831: audio open error: No such device" >&2; exit 1; }
cp "$FAKE/sound.wav" "$f"; exec sleep 60
''',
    "ethercat": "#!/bin/sh\nexit 1\n",
}


@unittest.skipUnless(shutil.which("dash"), "needs a POSIX shell")
class Shell(unittest.TestCase):
    """record.sh and sound.sh together, in a copy of the folder"""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.tuning = self.dir / "tuning"
        shutil.copytree(TUNING, self.tuning, ignore=shutil.ignore_patterns("analysis", "sessions", "rec-*", "__pycache__", "runs", "tests"))
        (self.dir / "bin").mkdir()
        for k, v in FAKE.items():
            f = self.dir / "bin" / k
            f.write_text(v)
            f.chmod(0o755)
        self.fake = self.dir / "fake"
        self.fake.mkdir()
        made = make(self.dir, "20270101-100001", [("squeal", 4200, 0.03)], before=1.0)
        shutil.copy(made.with_suffix(".wav"), self.fake / "sound.wav")
        rows = made.read_text().splitlines()[1:]
        (self.fake / "rows").write_text("\n".join(" ".join((q := r.split())[:3] + [q[3] if i else "0"] + [q[4]] * 5) for i, r in enumerate(rows)) + "\n")
        self.conf = self.dir / "sound.conf"
        self.conf.write_text("card=Mic\ndevice=hw:CARD=Mic,DEV=0\nrate=48000\nchannels=2\nvolume=60\nplace=Z \"motor\"\n")
        self.env = {**os.environ, "PATH": f"{self.dir / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake), "FAKE_PROG": "33", "SOUND_CONFIG": str(self.conf),
                    "HOME": str(self.dir), "TUNE_SESSIONS": str(self.dir / "none")}

    def call(self, *cmd, **env):
        r = subprocess.run(cmd, cwd=self.tuning, env={**self.env, **env}, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def left(self):
        return sorted(f.name.split("-", 3)[-1].split(".", 1)[1] for f in self.tuning.glob("rec-*"))

    def test_sound_run(self):
        code, text = self.call("sound/sound.sh", "run", "sound_z", "--note", "after greasing")
        self.assertEqual(code, 0, text)
        self.assertIn("4.20 kHz", text)
        self.assertEqual(self.left(), ["csv", "mic.json", "sound.json", "wav"])
        r = json.loads(next(self.tuning.glob("rec-*.sound.json")).read_text())
        self.assertEqual((r["note"], r["program"], r["mic"]), ("after greasing", "sound_z", {"name": "Mic", "gain": "60", "place": "Z motor"}))
        self.assertIn("-D hw:CARD=Mic,DEV=0", (self.fake / "arecord").read_text())
        self.assertIn("sound_z", self.call("sound/sound.sh", "list")[1])

    def test_set_up(self):
        for env, want in (({}, "device=hw:CARD=USB,DEV=0\nrate=48000\nchannels=1"), ({"FAKE_FORMAT": "S24_3LE", "FAKE_RATE": "44100"}, "device=plughw:CARD=USB,DEV=0\nrate=44100")):
            code, text = self.call("sound/sound.sh", "mic", "--card", "USB", "--volume", "40", "--place", "10 cm", **env)
            self.assertEqual(code, 0, text)
            self.assertIn(want, self.conf.read_text())
            self.assertIn("volume=40\nplace=10 cm", self.conf.read_text())
        self.assertIn("only records up to 16000 Hz", self.call("sound/sound.sh", "mic", "--card", "USB", FAKE_RATE="16000")[1])
        self.assertIn("No USB microphone found", self.call("sound/sound.sh", "mic")[1])

    def test_no_microphone(self):
        code, text = self.call("sound/sound.sh", "run", "sound_z", FAKE_MIC_BROKEN="1")
        self.assertNotEqual(code, 0)
        self.assertIn("No such device", text)
        self.assertEqual(self.left(), [])
        code, text = self.call("./record.sh", "z", "round", FAKE_MIC_BROKEN="1", FAKE_PROG="7")       # the tuning goes on without sound
        self.assertIn("program is running", text)

    def test_sound_beside_a_tuning_round(self):
        rows = (self.fake / "rows").read_text().replace(" 33 1 ", " 7 1 ")
        (self.fake / "rows").write_text(rows)
        code, text = self.call("./record.sh", "z", "round", FAKE_PROG="7")
        self.assertEqual(code, 0, text)
        self.assertIn("The sound was recorded too", text)
        self.assertEqual(self.left(), ["csv", "mic.json", "wav"])
        for f in self.tuning.glob("rec-*"):
            f.unlink()
        for f in ("go", "end", "arecord"):
            (self.fake / f).unlink(missing_ok=True)
        self.assertEqual(self.call("./record.sh", "z", "check", FAKE_PROG="7")[0], 0)                  # not beside the checks
        self.assertEqual(self.left(), ["csv"])

    def test_refuses_a_changed_program(self):
        with open(self.tuning / "nc" / "sound_z.ngc", "a") as f:
            f.write("G0 Z-300\n")
        code, text = self.call("sound/sound.sh", "run", "sound_z")
        self.assertNotEqual(code, 0)
        self.assertIn("Make it again", text)


class Programs(unittest.TestCase):
    def test_stored_programs_are_up_to_date(self):
        for a in "xyza":
            self.assertEqual(make_nc.main(["check", str(TUNING / "nc" / f"sound_{a}.ngc")]), 0)


if __name__ == "__main__":
    unittest.main()
