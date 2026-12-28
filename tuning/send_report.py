#!/usr/bin/env python3
"""Sends tuning sessions with their recordings and System Analyses to toolcrib, where any two rounds can be compared.

    tuning/send_report.py                  all sessions in guide/sessions
    tuning/send_report.py xy-2             only this session
    tuning/send_report.py xy-2 --again     also what was sent before

Per round: the document rounds/*.json, the recording as recording.csv.gz, and the System Analysis that belongs to it as
analysis-<number>-<drive>.png and .dit. The .dit is analysis/<number>-<drive>.dit in the session or, if it isn't there, the file in
tuning/analysis/ whose .png has the same content as the picture of the session.

Reads only. LinuxCNC may be open, nothing here moves the machine or talks to a drive. Sending twice is harmless.
Address and token of toolcrib: ~/.config/groot/toolcrib.json  {"url": "http://...:8080", "token": "..."}
"""
import argparse
import gzip
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SESSIONS = HERE / "guide" / "sessions"
CONFIG = Path.home() / ".config" / "groot" / "toolcrib.json"


class Failed(Exception):
    pass


def server():
    path = Path(os.environ.get("TOOLCRIB_CONFIG") or CONFIG)
    try:
        c = json.loads(path.read_text(encoding="utf-8"))
        return c["url"].rstrip("/"), c["token"]
    except (OSError, ValueError, KeyError) as e:
        raise Failed(f"toolcrib ist nicht eingerichtet, {path}: {e!r}") from None


def call(method, path, data, kind):
    url, token = server()
    q = urllib.request.Request(url + path, data=data, method=method, headers={"Authorization": f"Bearer {token}", "Content-Type": kind})
    try:
        with urllib.request.urlopen(q, timeout=60) as r:
            r.read()
    except urllib.error.HTTPError as e:
        why = e.read(300).decode(errors="replace")
        hint = " Vermutlich läuft dort noch eine ältere Version ohne .dit." if e.code == 400 and path.endswith(".dit") else ""
        raise Failed(f"toolcrib lehnt ab ({e.code}): {why}{hint}") from None
    except OSError as e:
        raise Failed(f"toolcrib ist nicht erreichbar: {e}") from None


def analyses(events):
    """{number of the recording: [analysis events]}. An analysis belongs to the last recording of its drive before it, else to the next one."""
    recs = [e for e in events if e["type"] == "record"]
    out = {}
    for a in events:
        if a["type"] != "analysis" or "image" not in a:      # a skipped analysis has no picture
            continue
        mine = [r for r in recs if r["program"].startswith(a["drive"][0])] or recs
        before = [r["n"] for r in mine if r["n"] < a["n"]]
        after = [r["n"] for r in mine if r["n"] > a["n"]]
        if before or after:
            out.setdefault(before[-1] if before else after[0], []).append(a)
    return out


def dit_of(session, a):
    own = (session / a["image"]).with_suffix(".dit")
    if own.exists():
        return own
    for png in sorted((HERE / "analysis").glob("*.png")):
        if png.with_suffix(".dit").exists() and hashlib.sha256(png.read_bytes()).hexdigest() == a["image_sha256"]:
            return png.with_suffix(".dit")
    return None


def files(session, rec, found):
    """[(name in toolcrib, path)] of one recording."""
    out = [("recording.csv.gz", HERE / rec["csv"])]
    for a in found:
        name = f"analysis-{a['n']:03d}-{a['drive']}"
        out.append((name + ".png", session / a["image"]))
        dit = dit_of(session, a)
        if dit:
            out.append((name + ".dit", dit))
        else:
            print(f"  {name}: keine .dit gefunden, nur das Bild")
    return out


def send(session, again):
    events = [json.loads(line) for line in (session / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    recs = {e["n"]: e for e in events if e["type"] == "record"}
    belongs = analyses(events)
    sent = 0
    for doc in sorted((session / "rounds").glob("*.json")):
        n = int(doc.name.split("-")[0])
        run = json.loads(doc.read_text(encoding="utf-8"))["id"]
        mark = doc.with_suffix(".files.sent")
        done = set(mark.read_text().split()) if mark.exists() and not again else set()
        if "round" not in done:
            call("POST", "/api/axis/runs", doc.read_bytes(), "application/json")
            done.add("round")
        for name, path in files(session, recs[n], belongs.get(n, [])) if n in recs else []:
            if name in done:
                continue
            if not path.exists():
                print(f"  {session.name} {doc.stem}: {path.name} liegt nicht auf diesem Rechner, übersprungen")
                continue
            data = path.read_bytes()
            if name == "recording.csv.gz":
                if hashlib.sha256(data).hexdigest() != recs[n]["sha256"]:
                    print(f"  {session.name} {doc.stem}: {path.name} ist nicht mehr die ausgewertete Aufnahme, übersprungen")
                    continue
                data = gzip.compress(data, 6)
            call("PUT", f"/api/axis/runs/{run}/files/{name}", data, "application/octet-stream")
            done.add(name)
            mark.write_text("\n".join(sorted(done)) + "\n")
            sent += 1
        mark.write_text("\n".join(sorted(done)) + "\n")
        print(f"{session.name} {doc.stem}: ok")
    return sent


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="*", help="Name der Sitzung, sonst alle")
    ap.add_argument("--again", action="store_true", help="auch schon Gesendetes noch einmal senden")
    o = ap.parse_args(argv)
    folders = [SESSIONS / s for s in o.session] or sorted(p.parent for p in SESSIONS.glob("*/events.jsonl"))
    try:
        for f in folders:
            if not (f / "events.jsonl").exists():
                raise Failed(f"Sitzung {f.name} gibt es nicht. Vorhanden: {', '.join(sorted(p.parent.name for p in SESSIONS.glob('*/events.jsonl')))}")
        server()
        total = sum(send(f, o.again) for f in folders)
    except Failed as e:
        print(f"{e}\nWas schon übertragen ist, bleibt. Später einfach noch einmal starten.", file=sys.stderr)
        return 1
    print(f"Fertig, {total} Datei(en) übertragen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
