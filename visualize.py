#!/usr/bin/env python3
"""
visualize.py — simple HTML report for one benchmark run.

Usage:
    python3 visualize.py run-1

Reads workspace/<run>/iteration-*/benchmark.json, pools the counts across
iterations, and writes workspace/<run>/report.html. Standard library only.

Shows three things:
  1. with vs without delta per eval
  2. per-iteration trend
  3. stability (standard deviation across iterations)
"""

import json
import os
import re
import statistics
import sys

WORKSPACE = "workspace"
WO = "#94a3b8"   # without_skill color
WI = "#0d9488"   # with_skill color


def num(s):
    m = re.search(r"\d+", s)
    return int(m.group()) if m else 0


def pct(r):
    return f"{r * 100:.0f}%"


def sdev(rates):
    return statistics.stdev(rates) * 100 if len(rates) > 1 else 0.0


def stab(pp):
    return "stable" if pp <= 5 else "moderate" if pp <= 15 else "unstable"


# ── load ─────────────────────────────────────────────────────────────────────
def load_run(arg):
    d = arg if os.path.isdir(arg) else os.path.join(WORKSPACE, arg)
    if not os.path.isdir(d):
        sys.exit(f"ERROR: run not found: {arg}")
    iters = []
    for name in os.listdir(d):
        path = os.path.join(d, name, "benchmark.json")
        if name.startswith("iteration-") and os.path.exists(path):
            with open(path) as f:
                iters.append((name, json.load(f)))
    iters.sort(key=lambda x: num(x[0]))
    if not iters:
        sys.exit(f"ERROR: no iteration benchmark.json found in {d}")
    return d, iters


# ── aggregate ────────────────────────────────────────────────────────────────
def pool(conds):
    p = sum(c["passed"] for c in conds)
    t = sum(c["total"] for c in conds)
    return p, t, (p / t if t else 0.0), sdev([c["pass_rate"] for c in conds])


def aggregate(iters):
    names = sorted({e for _, b in iters for e in b["per_eval"]}, key=num)
    rows = []
    for ev in names:
        wo = [b["per_eval"][ev]["without_skill"] for _, b in iters if ev in b["per_eval"]]
        wi = [b["per_eval"][ev]["with_skill"] for _, b in iters if ev in b["per_eval"]]
        wop, wot, wr, sdo = pool(wo)
        wip, wit, ir, sdi = pool(wi)
        rows.append(dict(name=ev, wop=wop, wot=wot, wr=wr, sdo=sdo,
                         wip=wip, wit=wit, ir=ir, sdi=sdi, delta=(ir - wr) * 100))

    twp = sum(r["wop"] for r in rows); twt = sum(r["wot"] for r in rows)
    tip = sum(r["wip"] for r in rows); tit = sum(r["wit"] for r in rows)
    twr = twp / twt if twt else 0.0
    tir = tip / tit if tit else 0.0
    total = dict(name="TOTAL", wop=twp, wot=twt, wr=twr,
                 wip=tip, wit=tit, ir=tir, delta=(tir - twr) * 100,
                 sdo=sdev([b["without_skill"]["pass_rate"] for _, b in iters]),
                 sdi=sdev([b["with_skill"]["pass_rate"] for _, b in iters]))
    avg_sd = statistics.mean([r["sdo"] for r in rows] + [r["sdi"] for r in rows]) if rows else 0.0
    return rows, total, avg_sd


# ── render ───────────────────────────────────────────────────────────────────
def bar(rate, color):
    return f'<span class="bar" style="width:{rate * 60:.0f}px;background:{color}"></span>'


def delta(d):
    cls = "pos" if d > 0.5 else "neg" if d < -0.5 else "zero"
    sign = "+" if d >= 0 else "-"
    return f'<span class="{cls}">{sign}{abs(d):.0f}pp</span>'


def sd_txt(x):
    return f'<span class="neg">{x:.0f}</span>' if x > 15 else f"{x:.0f}"


def row(r):
    return (
        f'<tr><td>{r["name"]}</td>'
        f'<td>{bar(r["wr"], WO)}{pct(r["wr"])} <span class="n">{r["wop"]}/{r["wot"]}</span></td>'
        f'<td>{bar(r["ir"], WI)}{pct(r["ir"])} <span class="n">{r["wip"]}/{r["wit"]}</span></td>'
        f'<td>{delta(r["delta"])}</td>'
        f'<td class="n">{sd_txt(r["sdo"])} / {sd_txt(r["sdi"])} pp</td></tr>'
    )


def spark(rwo, rwi):
    n = len(rwo)
    W, H, pad = 150, 64, 6
    pw, ph = W - 2 * pad, H - 2 * pad
    X = lambda i: pad + (pw * i / (n - 1) if n > 1 else pw / 2)
    Y = lambda v: pad + ph * (1 - v)
    grid = "".join(
        f'<line x1="{pad}" y1="{Y(g):.0f}" x2="{W - pad}" y2="{Y(g):.0f}" class="grid"/>'
        for g in (0, 0.5, 1)
    )
    out = [f'<svg viewBox="0 0 {W} {H}">{grid}']
    for rates, color in ((rwo, WO), (rwi, WI)):
        pts = [(X(i), Y(v)) for i, v in enumerate(rates) if v is not None]
        if len(pts) > 1:
            d = " ".join(f"{x:.0f},{y:.0f}" for x, y in pts)
            out.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="1.5"/>')
        out += [f'<circle cx="{x:.0f}" cy="{y:.0f}" r="2" fill="{color}"/>' for x, y in pts]
    out.append("</svg>")
    return "".join(out)


def trend(iters):
    names = sorted({e for _, b in iters for e in b["per_eval"]}, key=num)
    cells = [(
        "overall",
        [b["without_skill"]["pass_rate"] for _, b in iters],
        [b["with_skill"]["pass_rate"] for _, b in iters],
    )]
    for ev in names:
        cells.append((
            ev,
            [b["per_eval"].get(ev, {}).get("without_skill", {}).get("pass_rate") for _, b in iters],
            [b["per_eval"].get(ev, {}).get("with_skill", {}).get("pass_rate") for _, b in iters],
        ))
    return "".join(
        f'<div class="cell"><h3>{name}</h3>{spark(wo, wi)}</div>'
        for name, wo, wi in cells
    )


CSS = """
body{font:14px system-ui,-apple-system,sans-serif;color:#222;max-width:880px;margin:24px auto;padding:0 16px}
h1{font-size:20px;margin:0 0 2px}
h2{font-size:15px;margin:28px 0 10px;border-bottom:1px solid #eee;padding-bottom:4px}
.sub{color:#666;margin:0}
.key{color:#666;font-size:13px;margin:6px 0 0}
.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 12px;vertical-align:-1px}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #eee}
th{color:#666;font-weight:600}
tr:last-child td{border-top:2px solid #ddd;font-weight:600}
.bar{display:inline-block;height:8px;border-radius:4px;margin-right:6px;vertical-align:middle}
.n{color:#999;font-variant-numeric:tabular-nums}
.pos{color:#16a34a}.neg{color:#dc2626}.zero{color:#999}
.trend{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}
.cell{border:1px solid #eee;border-radius:6px;padding:8px}
.cell h3{font-size:12px;margin:0 0 2px;font-weight:600;color:#444}
svg{width:100%;height:auto;display:block}
.grid{stroke:#f1f1f1}
footer{color:#aaa;font-size:12px;margin-top:32px}
"""


def build(name, iters, rows, total, avg_sd):
    key = (f'<p class="key"><i style="background:{WO}"></i>without_skill'
           f'<i style="background:{WI}"></i>with_skill</p>')
    head = (
        f"<h1>Benchmark — {name}</h1>"
        f'<p class="sub">{len(iters)} iterations · {len(rows)} evals · '
        f'without {pct(total["wr"])} · with {pct(total["ir"])} · '
        f'{delta(total["delta"])} · {stab(avg_sd)} (avg SD {avg_sd:.0f}pp)</p>{key}'
    )
    table = (
        "<h2>Per eval — delta &amp; stability</h2><table>"
        "<tr><th>eval</th><th>without_skill</th><th>with_skill</th>"
        "<th>delta</th><th>SD (wo / wi)</th></tr>"
        + "".join(row(r) for r in rows) + row(total) + "</table>"
    )
    trends = f'<h2>Trend across iterations</h2><div class="trend">{trend(iters)}</div>'
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Benchmark — {name}</title><style>{CSS}</style></head><body>"
        f"{head}{table}{trends}"
        "<footer>generated by visualize.py</footer></body></html>"
    )


def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: python3 visualize.py run-N")
    run_dir, iters = load_run(sys.argv[1])
    name = os.path.basename(os.path.normpath(run_dir))
    rows, total, avg_sd = aggregate(iters)
    html = build(name, iters, rows, total, avg_sd)
    out = os.path.join(run_dir, "report.html")
    with open(out, "w") as f:
        f.write(html)
    print(f"wrote {os.path.abspath(out)}")
    print(f"  without {pct(total['wr'])}  with {pct(total['ir'])}  "
          f"delta {'+' if total['delta'] >= 0 else '-'}{abs(total['delta']):.0f}pp  "
          f"({stab(avg_sd)}, avg SD {avg_sd:.0f}pp)")


if __name__ == "__main__":
    main()
