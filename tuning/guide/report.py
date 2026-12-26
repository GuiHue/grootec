"""HTML report of a tuning session: one file, no server, nothing loaded from elsewhere. Called by `tune.py report`.

render(name, events, csv_path) -> str. Raw recordings are only needed for the circle plots; a missing or changed one is
said so in the report. Always light: it is read in daylight at the machine.
"""
import hashlib
import math
from html import escape

import engine
from engine import DRIVES, NAME, PARAMS, de, show

INK, SOFT, GRID = "#191919", "#666666", "#e3e3e3"
C1, C2 = "#257de0", "#e16314"          # X / Y, and G3 / G2
GOALS = {"aluminium": "Aluminium", "wood, plastic": "Wood, plastic"}
CSS = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;background:#f4f4f2;color:#191919;font:17px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:16px}
h1{font-size:1.5rem;margin:.3em 0}h2{font-size:1.2rem;margin:0 0 .5em}h3{font-size:1rem;margin:0 0 .2em}
section{background:#fff;border:1px solid #d6d6d2;border-radius:8px;padding:16px;margin:0 0 16px}
section.now{border:3px solid #191919}
p{margin:.4em 0}ul,ol{margin:.4em 0;padding-left:1.4em}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid #e3e3e3;vertical-align:top}
th{color:#555;font-weight:600;font-size:.85rem}td.v,th.v{text-align:right;font-variant-numeric:tabular-nums}
.now td.new{font-size:1.5rem;font-weight:700;line-height:1.2}
.wide{overflow-x:auto}.soft{color:#595959;font-size:.9rem}
.warn{border-left:6px solid #dc3c3d;padding:6px 12px;background:#fdf0f0;font-weight:600}
.ok{border-left:6px solid #0aac23;padding:6px 12px;background:#effaf0;font-weight:600}
.round{border-top:1px solid #d6d6d2;padding:12px 0}.round:first-of-type{border-top:0}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:16px}
svg{display:block;width:100%;max-width:600px;height:auto}td:first-child{white-space:nowrap}svg text{font:13px system-ui,sans-serif;fill:#666}svg text.k{fill:#191919;font-weight:600}
.key span{display:inline-block;width:14px;height:4px;border-radius:2px;margin:0 6px 4px 0}.key b{font-weight:400;margin-right:16px}
summary{cursor:pointer;font-weight:600}code{font-size:.95em;overflow-wrap:anywhere}
@media print{body{background:#fff}section{break-inside:avoid}}
"""


def h(x):
    return escape(str(x), quote=True)


def key(items):
    return '<p class="key soft">' + "".join(f'<span style="background:{c}"></span><b>{h(t)}</b>' for t, c in items) + "</p>"


def ticks(top):
    """0 .. top in 3 to 5 round steps."""
    raw = top / 4
    e = 10 ** math.floor(math.log10(raw))
    st = next(m * e for m in (1, 2, 2.5, 5, 10) if m * e >= raw)
    return [i * st for i in range(int(math.ceil(top / st - 1e-9)) + 1)]


def line_chart(xs, series, unit, limit=None, digits=1):
    """series = [(name, colour, [y or None])] over the recordings xs = [number]. limit = (value, text)."""
    w, ht, left, right, top, bot = 420, 250, 42, 58, 28, 40
    top_v = max([v for _, _, ys in series for v in ys if v is not None] + ([limit[0]] if limit else []) + [1e-6]) * 1.08
    tk = ticks(top_v)
    top_v = tk[-1]
    px = lambda i: left + (w - left - right) * (i / (len(xs) - 1) if len(xs) > 1 else 0.5)          # noqa: E731
    py = lambda v: top + (ht - top - bot) * (1 - v / top_v)                                          # noqa: E731
    o = [f'<svg viewBox="0 0 {w} {ht}" role="img">']
    for t in tk:
        o.append(f'<line x1="{left}" x2="{w - right}" y1="{py(t):.1f}" y2="{py(t):.1f}" stroke="{GRID}"/>'
                 f'<text x="{left - 8}" y="{py(t) + 4:.1f}" text-anchor="end">{h(de(t, 0 if tk[1] >= 1 and tk[1] == int(tk[1]) else 1))}</text>')
    every = max(1, math.ceil(len(xs) / 7))
    for i, x in enumerate(xs):
        if i % every == 0:
            o.append(f'<text x="{px(i):.1f}" y="{ht - bot + 18}" text-anchor="middle">{h(x)}</text>')
    o.append(f'<text x="{(left + w - right) / 2}" y="{ht - 4}" text-anchor="middle">Number of the recording</text>'
             f'<text x="4" y="12">{h(unit)}</text>')
    ends = []
    for name, col, ys in series:
        pts = [(px(i), py(y), y, xs[i]) for i, y in enumerate(ys) if y is not None]
        if not pts:
            continue
        o.append(f'<polyline fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round" points="'
                 + " ".join(f"{a:.1f},{b:.1f}" for a, b, *_ in pts) + '"/>')
        o += [f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4.5" fill="{col}" stroke="#fff" stroke-width="2">'
              f'<title>{h(name)}, recording {h(n)}: {h(de(v, digits))} {h(unit)}</title></circle>' for a, b, v, n in pts]
        ends.append([pts[-1][1] + 4, (f"{name} " if len(series) > 1 else "") + de(pts[-1][2], digits)])
    if limit:
        y = py(limit[0])
        o.append(f'<line x1="{left}" x2="{w - right}" y1="{y:.1f}" y2="{y:.1f}" stroke="{SOFT}" stroke-width="1.5" stroke-dasharray="6 4"/>'
                 f'<text x="{w - right - 4}" y="{y - 6:.1f}" text-anchor="end">{h(limit[1])}</text>')
    ends.sort()
    for a, b in zip(ends, ends[1:]):
        b[0] = max(b[0], a[0] + 16)
    o += [f'<text class="k" x="{w - right + 10}" y="{y:.1f}">{h(t)}</text>' for y, t in ends]
    return "".join(o) + "</svg>"


# ------------------------------------------------------------------ circle

def circle_data(path, digest, segs):
    """{seg: (radius mm, [(angle, deviation um)])} of the second turn, from the raw recording. ValueError if unusable."""
    want, rows, head, hsh = {str(s) for s in segs}, {s: [] for s in segs}, None, hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for raw in f:
                hsh.update(raw)
                if head is None:
                    head = raw.decode().split()
                    ix = [head.index(c) for c in ("x_pos_cmd", "y1_pos_cmd", "y2_pos_cmd", "x_pos_fb", "y1_pos_fb", "y2_pos_fb")]
                    si = head.index("seg")
                    continue
                c = raw.decode().split(None, si + 1)
                if len(c) > si and str(int(float(c[si]))) in want:
                    c = raw.decode().split()
                    a = [float(c[i]) for i in ix]
                    rows[int(float(c[si]))].append((a[0], (a[1] + a[2]) / 2, a[3], (a[4] + a[5]) / 2))
    except OSError:
        raise ValueError("the raw file is missing") from None
    except (ValueError, IndexError):
        raise ValueError("the raw file can't be read") from None
    if hsh.hexdigest() != digest:
        raise ValueError("the raw file was changed since the evaluation")
    out = {}
    for s, r in rows.items():
        if len(r) < 100:
            continue
        cx, cy = ((max(p[k] for p in r) + min(p[k] for p in r)) / 2 for k in (0, 1))
        rad = (max(p[0] for p in r) - min(p[0] for p in r)) / 2
        turn, last, pts = 0.0, None, []
        for p in r:
            a = math.atan2(p[1] - cy, p[0] - cx)
            if last is not None:
                turn += abs((a - last + math.pi) % (2 * math.pi) - math.pi)
            last = a
            if 2 * math.pi <= turn <= 4 * math.pi:
                x, y = p[2] - cx, p[3] - cy
                pts.append((math.atan2(y, x), 1000 * (math.hypot(x, y) - rad)))
        n = len(pts)
        if n < 100:
            continue
        sm = [(pts[i][0], sum(pts[(i + k) % n][1] for k in range(-2, 3)) / 5) for i in range(0, n, max(1, n // 500))]
        out[s] = (rad, sm)
    return out


def polar(curves, goal):
    """curves = [(name, colour, radius, points)]. The deviation is magnified, the circle itself is not to scale."""
    size, c, r0 = 360, 180, 105
    big = max(abs(e) for *_, pts in curves for _, e in pts)
    k = 55 / max(big, goal["um"] if goal and goal["um"] < 3 * big else 0, 1e-6)
    ring = lambda r, extra: f'<circle cx="{c}" cy="{c}" r="{r:.1f}" fill="none" {extra}/>'            # noqa: E731
    o = [f'<svg viewBox="0 0 {size} {size}" role="img">',
         f'<line x1="{c}" x2="{c}" y1="14" y2="{size - 14}" stroke="{GRID}"/><line y1="{c}" y2="{c}" x1="14" x2="{size - 14}" stroke="{GRID}"/>',
         ring(r0, f'stroke="{INK}" stroke-width="1"')]
    if goal and goal["um"] * k <= 60:
        o += [ring(r0 + s * goal["um"] * k, f'stroke="{SOFT}" stroke-width="1.5" stroke-dasharray="6 4"') for s in (1, -1)]
    for name, col, _, pts in curves:
        p = " ".join(f"{c + (r0 + e * k) * math.cos(a):.1f},{c - (r0 + e * k) * math.sin(a):.1f}" for a, e in pts)
        o.append(f'<polygon points="{p}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round"><title>{h(name)}</title></polygon>')
    o.append(f'<text x="{size - 4}" y="{c - 6}" text-anchor="end">X+</text><text x="{c + 6}" y="14">Y+</text>'
             f'<text class="k" x="{c}" y="{c - 8}" text-anchor="middle">largest in the picture</text>'
             f'<text class="k" x="{c}" y="{c + 18}" text-anchor="middle">{h(de(big))} µm</text></svg>')
    return "".join(o)


def circles_section(records, by_n, goals, csv_path):
    recs = [r for r in records if r["program"] in ("xy", "validate") and r["metrics"]["contour"]]
    if not recs:
        return "<p>No recording of the contours yet.</p>"
    judged = [(engine.goal_for(c["feed"], goals), c) for c in recs[-1]["metrics"]["contour"]["circles"]]
    judged = [(max(abs(c["max_um"]), abs(c["min_um"])) / g["um"], c["seg"], c, g) for g, c in judged if g]
    if not judged:
        return "<p>No circle lies in the range of the goals.</p>"
    _, seg, worst, goal = max(judged, key=lambda t: t[:2])
    base = seg % 1000
    pair = (base, base + 1) if base % 2 else (base - 1, base)
    first = next((r for r in recs if any(c["seg"] % 1000 == base for c in r["metrics"]["contour"]["circles"])), None)
    out = []
    for r, title in ((first, "Before"), (recs[-1], "Now")):
        if r is None or (title == "Before" and r is recs[-1]):
            continue
        add = seg - base if r is recs[-1] else next(c["seg"] for c in r["metrics"]["contour"]["circles"] if c["seg"] % 1000 == base) - base
        ev = by_n[r["n"]]
        head = f"<h3>{title}: recording {h(r['n'])}</h3>"
        try:
            data = circle_data(csv_path(ev), ev["sha256"], [add + s for s in pair])
            if not data:
                raise ValueError("the circle isn't in the raw file")
            curves = [("G3" if s % 2 else "G2", C1 if s % 2 else C2, *data[s]) for s in sorted(data)]
            out.append(f"<div>{head}{polar(curves, goal)}</div>")
        except ValueError as e:
            out.append(f'<div>{head}<p class="warn">No picture of the circle: {h(e)} ({h(ev["csv"])}). The figures above still hold.</p></div>')
    return (f"<p>Circle with radius {h(de(worst.get('radius'), 0))} mm at F{h(de(worst['feed'], 0))}, the one that is worst against its goal. The deviation "
            "from the ideal circle is strongly magnified, differently in each picture. Black: ideal circle. Dashed: goal "
            f"±{h(de(goal['um'], 0))} µm (only if it fits in the picture).</p>" + key([("counter-clockwise (G3)", C1), ("clockwise (G2)", C2)])
            + f'<div class="pair">{"".join(out)}</div>')


# ------------------------------------------------------------------ parts

def set_table(change, big=False):
    rows = []
    for d in (*DRIVES, *engine.SOLO):
        for p, (a, b) in change.get(d, {}).items():
            twin = change.get("y1", {}).get(p) == change.get("y2", {}).get(p)
            if d == "y2" and twin:
                continue
            who = "Y1 + Y2" if d == "y1" and twin else NAME[d]
            rows.append(f'<tr><td>{h(who)}</td><td><b>{h(p)}</b>' + (f'<br><span class="soft">{h(PARAMS[p][3])}</span>' if big else "")
                        + f'</td><td class="v">{h(show(p, a))}</td><td class="v new">{h(show(p, b))}</td></tr>')
    return ('<div class="wide"><table><tr><th>Drive</th><th>Parameter</th><th class="v">old</th><th class="v">new</th></tr>'
            + "".join(rows) + "</table></div>")


def step_section(step):
    o = [f'<section class="now"><p class="soft">Next step, stage {h(step["stage"])}</p><h2>{h(step["title"])}</h2>']
    k = step["kind"]
    if k in ("STOP", "WAIT"):
        o.append(f'<p class="warn">{h(step["reason"])}</p>')
    elif k == "DONE":
        o.append(f'<p class="{"ok" if step["title"] == "Finished" else "warn"}">{h(step["reason"])}</p>')
    else:
        o.append(f"<p>{h(step['reason'])}</p>")
    if k == "SET":
        y = any(d in step["set"] for d in ("y1", "y2"))
        o.append('<p class="warn">First: machine OFF.' + (" It stays off until Y1 AND Y2 are both finished." if y else "") + "</p>"
                 + set_table(step["set"], big=True)
                 + "<ol><li>Enter the values.</li><li>Machine stays off, read the values back: <code>guide/tune.py read</code>.</li>"
                 + (f"<li>Only when no deviation is shown: machine ON.</li><li>Recording with program <b>{h(step['record'])}</b>.</li>"
                    if step["record"] else "<li>The machine stays OFF, one more step follows.</li>") + "</ol>")
    elif k == "RECORD":
        o.append(f"<p>Recording: <code>./record.sh {h(step['record'])}</code>, then <code>nc/guide_{h(step['record'])}.ngc</code> with "
                 "feed override 100 %.</p>")
    if step["checks"]:
        o.append("<ul>" + "".join(f"<li>{h(c)}</li>" for c in step["checks"]) + "</ul>")
    if step.get("gate"):
        o.append("<p>Decide with: " + " or ".join(f"<code>guide/tune.py approve {h(step['gate']['name'])} {h(c)}</code>"
                                                         for c in step["gate"]["choices"]) + "</p>")
    return "".join(o) + "</section>"


def figures(t, goals):
    m, rows = t["metrics"], []
    for d in (*DRIVES, *engine.SOLO):
        a = (m.get("axes") or {}).get(d)
        if a:
            f = lambda key, n=1: "–" if a.get(key) is None else de(a[key], n)       # noqa: E731, B023
            rows.append(f'<tr><td>{h(NAME[d])}</td><td class="v">{h(f("lag_ms", 2))}</td><td class="v">{h(f("overshoot_um"))}</td>'
                        f'<td class="v">{h(f("vib_pct"))}</td><td class="v">{h(f("peak_torque_pct", 0))}</td></tr>')
    o = ['<div class="wide"><table><tr><th>Axis</th><th class="v">Lag ms</th><th class="v">Overshoot ' + engine.UM.get(t["program"][0], "µm") + '</th><th class="v">Vibration %</th>'
         '<th class="v">Torque %</th></tr>' + "".join(rows) + "</table></div>"]
    for g, um in errors(m, goals):
        o.append(f"<p>Contour error up to F{h(g['feed'])}: <b>{h(de(um))} µm</b>, goal {h(de(g['um'], 0))} µm "
                 + ("✓ reached" if um <= g["um"] else "✗ not reached") + "</p>")
    o += [f'<p class="warn">{h(x)}</p>' for x in t["trouble"]]
    return "".join(o)


def errors(m, goals):
    """[(goal, largest judged error)]"""
    items, out = engine.contour_items(m), []
    for g in goals:
        v = [i["um"] for i in items if engine.goal_for(i["feed"], goals) == g]
        if v:
            out.append((g, max(v)))
    return out


def history(timeline, goals):
    o = []
    for t in reversed(timeline):
        if t["type"] == "set":
            o.append(f'<div class="round"><h3>{h(t["title"])}</h3><p class="soft">{h(t["reason"])}</p>{set_table(t["set"])}</div>')
        elif t["type"] == "record":
            o.append(f'<div class="round"><h3>Recording {h(t["n"])}, program {h(t["program"])}</h3>{figures(t, goals)}</div>')
        elif t["type"] == "restart":
            o.append(f'<div class="round"><h3>New start with own values</h3><p>{h(t["text"])}</p></div>')
        else:
            o.append(f'<div class="round"><p>{h(t["text"])}</p></div>')
    return "".join(o) or "<p>Nothing recorded yet.</p>"


def ledger(events):
    o = []
    for e in events:
        what = {"void": lambda: f"Recording {e['index']} void: {e['reason']}", "observe": lambda: f"Observation: noise "
                f"{'yes' if e['noise'] else 'no'} {e.get('note') or ''}", "params": lambda: f"Parameters {e['drive'].upper()}: {e['note']}"
                if e.get("note") else None}.get(e["type"], lambda: None)()
        if what:
            o.append(f"<li>{h(e['t'][:16].replace('T', ' '))} (event {h(e['n'])}): {h(what)}</li>")
    return "<ul>" + "".join(o) + "</ul>" if o else "<p>None.</p>"


def render(name, events, csv_path):
    t = engine.trace(engine.fold(events))
    goals, by_n = t["goals"], {e["n"]: e for e in events}
    records = [r for r in t["timeline"] if r["type"] == "record"]
    paths = [r for r in records if r["program"] in ("xy", "validate") and r["metrics"]["contour"]]
    o = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         f"<title>Tuning {h(name)}</title><style>{CSS}</style></head><body><main><h1>Tuning of {"X and Y" if "x" in t["params"] else NAME[next(iter(t["params"]))]}: {h(name)}</h1>"
         f'<p class="soft">As of {h(events[-1]["t"][:16].replace("T", " "))}, {len(records)} recordings.'
         + (" Goals: " + h(", ".join(f"{de(g['um'], 0)} µm up to F{g['feed']}" for g in goals)) + "." if "x" in t["params"] else "") + "</p>", step_section(t["step"])]
    if paths:
        xs = [r["n"] for r in paths]
        lags = [[engine.lag(r["metrics"], g) for r in paths] for g in ("x", "y")]
        o.append("<section><h2>Lag of X and Y</h2><p>Both lines should lie on top of each other. Then diagonal lines stay accurate. The smaller, "
                 "the more accurate circles become.</p>" + key([("X", C1), ("Y (mean of Y1, Y2)", C2)])
                 + line_chart(xs, [("X", C1, lags[0]), ("Y", C2, lags[1])], "ms", digits=1) + "</section>")
        o.append('<section><h2>Contour error against the goals</h2><p>Largest deviation of all lines and circles that belong to the goal. Measured at the '
                 'motors, not at the tool.</p>')
        for g in goals:
            ys = [next((um for q, um in errors(r["metrics"], goals) if q == g), None) for r in paths]
            if any(y is not None for y in ys):
                o.append(f"<h3>Up to F{h(g['feed'])} mm/min ({h(GOALS.get(g['name'], g['name']))})</h3>"
                         + line_chart(xs, [("Contour error", C1, ys)], "µm", (g["um"], f"Goal {de(g['um'], 0)} µm")))
        o.append("</section>")
    if "x" in t["params"]:
        o.append(f"<section><h2>Shape of the circles</h2>{circles_section(records, by_n, goals, csv_path)}</section>")
    o.append(f"<section><h2>History, newest first</h2>{history(t['timeline'], goals)}</section>")
    rows = "".join(f'<tr><td><b>{h(p)}</b><br><span class="soft">{h(s[3])}</span></td>'
                   + "".join(f'<td class="v">{h(show(p, t["params"][d].get(p)))}</td>' for d in t["params"]) + "</tr>" for p, s in PARAMS.items())
    o.append(f'<section><details><summary>All parameters as last reported</summary><div class="wide"><table><tr><th>Parameter</th>'
             + "".join(f'<th class="v">{h(NAME[d])}</th>' for d in t["params"]) + f'</tr>{rows}</table></div></details></section>')
    o.append(f"<section><h2>Notes</h2>{ledger(events)}</section></main></body></html>\n")
    return "".join(o)
