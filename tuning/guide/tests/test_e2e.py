"""The whole loop against the simulated mill (sim.py), through the command line, as the user would do it.

    GUIDE_E2E=1 python3 -m unittest tuning/guide/tests/test_e2e.py        takes minutes, needs numpy
    GUIDE_E2E=default,ringing ...                                         only these plants, "feedforward" = default without 2DOF
    GUIDE_E2E_DIR=/tmp/x ...                                              keeps the sessions there (30 MB per recording)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nomill  # noqa: E402,F401  no tests on the mill's computer

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GUIDE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GUIDE))
WANT = os.environ.get("GUIDE_E2E", "")
MAX_STEPS = 150


def session(folder, plant, choice="try-ff", goals=(), mode="2dof"):
    """Follow `next` to the end. Returns (last step, values in the drives, decisions, log lines)."""
    import engine
    import sim
    folder.mkdir(parents=True)
    env = {**os.environ, "TUNE_SESSIONS": str(folder / "sessions")}

    def tune(*a, ok=(0,)):
        r = subprocess.run([sys.executable, str(GUIDE / "tune.py"), *map(str, a), "--json"], capture_output=True, text=True, env=env)
        if r.returncode not in ok:
            raise AssertionError(f"{a}: exit {r.returncode}\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
        return json.loads(r.stdout)

    p, log, decisions, seed = sim.default_params(), [], [], 0
    for v in p.values():
        for k in {*v} - {*engine.names(mode)}:
            del v[k]
    tune("new", "e2e", "--rules", "--mode", mode)
    for um, feed in goals:
        tune("goal", "--um", um, "--feed", feed)
    for _ in range(MAX_STEPS):
        s = tune("next")
        decisions.append(engine.canonical(s))
        if s["kind"] in ("DONE", "STOP", "WAIT"):
            return s, p, decisions, log, tune
        if s["kind"] == "READ":
            for d in engine.DRIVES:
                tune("params", d, *[f"{k}={engine.show(k, v)}" for k, v in p[d].items()])
        elif s["kind"] == "SET":
            log.append(f"{s['stage']}: {s['title']}")
            for d, c in s["set"].items():
                p[d].update({k: v[1] for k, v in c.items()})
                tune("params", d, *[f"{k}={engine.show(k, v[1])}" for k, v in c.items()])
        elif s["kind"] == "ANALYSIS":
            tune("analysis", "x", "--skip", "Simulation")
        elif s["kind"] == "GATE":
            g = s["gate"]
            c = {"large": "run", "squared": "done"}.get(g["name"]) or (choice if choice in g["choices"] else "accept")
            log.append(f"GATE {g['name']} -> {c}")
            tune("approve", g["name"], c)
        else:
            seed += 1
            f = folder / f"rec-{seed:03d}-{s['record']}.csv"
            (folder / "params.json").write_text(json.dumps(p))
            subprocess.run([sys.executable, str(GUIDE / "sim.py"), s["record"], "--params", str(folder / "params.json"), "--plant", plant,
                            "--seed", str(seed), "-o", str(f)], check=True, capture_output=True)
            r = tune("add", f, "--noise", "no")
            err = {}
            for i in engine.contour_items(r["metrics"]):
                g = engine.goal_for(i["feed"], [{"um": 1, "feed": 1500}, {"um": 1, "feed": 6000}])
                if g:
                    err[g["feed"]] = max(err.get(g["feed"], 0), i["um"])
            log.append(f"  {s['record']}: lag " + " ".join(f"{a}={v['lag_ms']}" for a, v in r["metrics"]["axes"].items())
                       + "".join(f" F{k}={v}um" for k, v in err.items()) + "".join(f" !{t}" for t in r["trouble"]))
    raise AssertionError("no end:\n" + "\n".join(log))


@unittest.skipUnless(WANT, "set GUIDE_E2E=1 (takes minutes)")
class EndToEnd(unittest.TestCase):
    def test_all_plants(self):
        import engine
        import sim
        names = list(sim.VARIANTS) if WANT == "1" else WANT.split(",")
        jobs = {n: (n, {}) for n in names if n != "feedforward"}
        if "default" in names:
            jobs["default-again"] = ("default", {})
            jobs["strict-ff"] = ("default", {"goals": [(10, 1500), (8, 6000)]})
        if WANT == "1" or "feedforward" in names:
            jobs["feedforward"] = ("default", {"mode": "feedforward"})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(os.environ.get("GUIDE_E2E_DIR") or tmp)
            with ThreadPoolExecutor(3) as ex:
                res = {n: ex.submit(session, root / n, plant, **kw) for n, (plant, kw) in jobs.items()}
            for name, job in res.items():
                with self.subTest(name):
                    s, p, _dec, log, tune = job.result()
                    diff = {d: {k: engine.show(k, v) for k, v in p[d].items() if v != sim.default_params()[d][k]} for d in ("x", "y1")}
                    print(f"\n== {name}: {s['kind']} {s['title']}. {s['reason']}\n" + "\n".join(log) + f"\nchanged: {diff}")
                    if name == "noisy":                     # nothing may be tuned on a machine that doesn't repeat
                        self.assertEqual(s["kind"], "STOP")
                        continue
                    self.assertEqual(s["kind"], "DONE", s["reason"])
                    self.assertEqual(p["y1"], p["y2"])
                    if name not in ("strict-ff", "feedforward"):
                        self.assertEqual(s["title"], "Finished", s["reason"])
                    self.assertEqual(tune("replay")["differences"], [])
                    self.assertTrue(Path(tune("report")["report"]).stat().st_size > 10000)
            if "default" in names:
                self.assertEqual(res["default"].result()[2], res["default-again"].result()[2])


if __name__ == "__main__":
    unittest.main()
