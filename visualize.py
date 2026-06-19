#!/usr/bin/env python3
"""
visualize.py — benchmark dashboard.
Usage:  python3 visualize.py run-N
Output: workspace/<run>/report.html  (stdlib only)
"""
import json, os, re, statistics, sys

WORKSPACE = "workspace"

# ── helpers ──────────────────────────────────────────────────────────────────
def iNum(s):
    m = re.search(r"\d+", str(s))
    return int(m.group()) if m else 0

def sdPP(rates):
    return statistics.stdev(rates) * 100 if len(rates) > 1 else 0.0

def stabLabel(pp):
    return "stable" if pp <= 5 else "moderate" if pp <= 15 else "unstable"

def loadJson(path):
    if not os.path.exists(path): return None
    with open(path) as f: return json.load(f)

def loadText(path):
    if not os.path.exists(path): return ""
    with open(path) as f: return f.read()

# ── loading ──────────────────────────────────────────────────────────────────
def resolveRun(arg):
    for d in [arg, os.path.join(WORKSPACE, arg)]:
        if os.path.isdir(d): return d
    sys.exit(f"ERROR: run not found: {arg}")

def loadIters(runDir):
    iters = []
    for name in sorted(os.listdir(runDir), key=iNum):
        if not name.startswith("iteration-"): continue
        bm = loadJson(os.path.join(runDir, name, "benchmark.json"))
        if bm: iters.append((name, bm))
    return iters

def loadEvalDetail(runDir, iterName, evalName):
    out = {}
    for cond in ("without_skill", "with_skill"):
        base = os.path.join(runDir, iterName, evalName, cond)
        out[cond] = {
            "grading":   loadJson(os.path.join(base, "grading.json")) or {"assertion_results": [], "summary": {}},
            "response":  loadText(os.path.join(base, "outputs", "response.txt")),
            "timing_ms": (loadJson(os.path.join(base, "timing.json")) or {}).get("duration_ms", 0),
        }
    return out

# ── normalise: add sd to per_eval + ensure stability block ───────────────────
def normBM(bm):
    pe = bm.get("per_eval", {})
    sp = (bm.get("stability") or {}).get("per_eval") or {}
    for ev, conds in pe.items():
        for c in ("without_skill", "with_skill"):
            if c in conds:
                conds[c].setdefault("sd", (sp.get(ev) or {}).get(c, 0))
    if "stability" not in bm:
        sds = [conds[c].get("sd", 0) for _, conds in pe.items()
               for c in ("without_skill", "with_skill") if c in conds]
        avg = statistics.mean(sds) if sds else 0.0
        bm["stability"] = {"avg_std_dev_pp": round(avg, 2), "label": stabLabel(avg)}
    return bm

# ── aggregate (computed when aggregate_benchmark.json is absent) ─────────────
def computeAgg(iters):
    evs = sorted({e for _, b in iters for e in b.get("per_eval", {})}, key=iNum)
    pe = {}
    for ev in evs:
        wl = [b["per_eval"][ev]["without_skill"] for _, b in iters if ev in b.get("per_eval", {})]
        il = [b["per_eval"][ev]["with_skill"]    for _, b in iters if ev in b.get("per_eval", {})]
        wp, wt = sum(c["passed"] for c in wl), sum(c["total"] for c in wl)
        ip, it = sum(c["passed"] for c in il), sum(c["total"] for c in il)
        wr, ir = (wp/wt if wt else 0), (ip/it if it else 0)
        pe[ev] = {
            "without_skill": {"passed": wp, "total": wt, "pass_rate": wr, "sd": sdPP([c["pass_rate"] for c in wl])},
            "with_skill":    {"passed": ip, "total": it, "pass_rate": ir, "sd": sdPP([c["pass_rate"] for c in il])},
            "delta_pp": (ir - wr) * 100,
        }
    twp = sum(v["without_skill"]["passed"] for v in pe.values())
    twt = sum(v["without_skill"]["total"]  for v in pe.values())
    tip = sum(v["with_skill"]["passed"]    for v in pe.values())
    tit = sum(v["with_skill"]["total"]     for v in pe.values())
    twr, tir = (twp/twt if twt else 0), (tip/tit if tit else 0)
    sds = [v[c]["sd"] for v in pe.values() for c in ("without_skill", "with_skill")]
    avg = statistics.mean(sds) if sds else 0.0
    return {
        "without_skill": {"total_passed": twp, "total_assertions": twt, "pass_rate": twr},
        "with_skill":    {"total_passed": tip, "total_assertions": tit, "pass_rate": tir},
        "delta_pp": (tir - twr) * 100,
        "per_eval": pe,
        "stability": {"avg_std_dev_pp": round(avg, 2), "label": stabLabel(avg)},
    }

# ── bundle everything into one JSON object ───────────────────────────────────
def bundle(runDir, iters):
    runName = os.path.basename(os.path.normpath(runDir))
    scopes  = {}
    aggBM   = loadJson(os.path.join(runDir, "aggregate_benchmark.json"))
    if aggBM is None and len(iters) > 1:
        aggBM = computeAgg(iters)
    for iterName, bm in iters:
        evNames = sorted(bm.get("per_eval", {}).keys(), key=iNum)
        scopes[iterName] = {
            "label":     f"Iteration {iNum(iterName)}",
            "benchmark": normBM(bm),
            "evals":     {ev: loadEvalDetail(runDir, iterName, ev) for ev in evNames},
        }
    if aggBM:
        scopes = {"aggregate": {
            "label":     "Aggregate (All Iterations)",
            "benchmark": normBM(aggBM),
            "evals":     scopes[iters[0][0]]["evals"] if iters else {},
        }, **scopes}
    default = "aggregate" if "aggregate" in scopes else (iters[0][0] if iters else None)
    return {"run_name": runName, "scopes": scopes, "default_scope": default}

# ── HTML template (CSS + HTML + JS, no external deps) ────────────────────────
TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Benchmark — __RUN_NAME__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#FAFAFA;--white:#fff;--slate:#1E293B;--muted:#64748B;
  --border:#E2E8F0;--wo:#94A3B8;--wi:#0D9488;
  --pos:#10B981;--neg:#EF4444;--warn:#F59E0B;
}
html,body{height:100%;font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  background:var(--bg);color:var(--slate)}
.app{display:flex;height:100vh;overflow:hidden}

/* sidebar */
.sb{width:250px;min-width:250px;background:var(--white);border-right:1px solid var(--border);
  display:flex;flex-direction:column;overflow:hidden}
.sb-top{padding:14px 16px;border-bottom:1px solid var(--border)}
.sb-top .run-name{font-size:14px;font-weight:700;margin-bottom:12px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sb-top .scope-lbl{font-size:11px;font-weight:600;text-transform:uppercase;
  letter-spacing:.5px;color:var(--muted);margin-bottom:6px}
select{width:100%;border:1px solid var(--border);border-radius:6px;padding:6px 8px;
  font-size:13px;background:var(--bg);color:var(--slate);cursor:pointer;outline:none}
select:focus{border-color:#0D9488}
.sb-nav{padding:8px;border-bottom:1px solid var(--border)}
.nav-item{display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:6px;
  cursor:pointer;font-size:13px;color:var(--muted);user-select:none;transition:background .1s}
.nav-item:hover,.nav-item.active{background:#F1F5F9;color:var(--slate)}
.nav-item.active{font-weight:600}
.sb-evals{flex:1;overflow-y:auto;padding:10px 8px}
.sb-evals .sec-lbl{font-size:11px;font-weight:600;text-transform:uppercase;
  letter-spacing:.5px;color:var(--muted);padding:0 10px;margin-bottom:6px}
.eval-item{display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:6px;
  cursor:pointer;font-size:13px;color:var(--muted);user-select:none;transition:background .1s}
.eval-item:hover,.eval-item.active{background:#F1F5F9;color:var(--slate)}
.eval-item.active{font-weight:600}
.dot{width:7px;height:7px;border-radius:50%;flex-shrink:0}

/* main */
.main{flex:1;overflow-y:auto;padding:28px 32px;min-width:0}
.page-title{font-size:20px;font-weight:700;margin-bottom:20px}

/* KPI cards */
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-bottom:20px}
.card{background:var(--white);border:1px solid var(--border);border-radius:10px;padding:18px 20px}
.card-lbl{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.5px;
  color:var(--muted);margin-bottom:8px;display:flex;align-items:center}
.card-val{font-size:30px;font-weight:700;line-height:1;margin-bottom:6px}
.card-sub{font-size:12px;color:var(--muted)}

/* panels */
.panel{background:var(--white);border:1px solid var(--border);border-radius:10px;
  padding:20px;margin-bottom:16px}
.panel-title{font-size:13px;font-weight:600;margin-bottom:12px;
  display:flex;align-items:center;gap:0}
.legend{display:flex;gap:16px;font-size:12px;color:var(--muted);margin-bottom:12px}
.lsw{display:inline-block;width:10px;height:10px;border-radius:2px;
  margin-right:5px;vertical-align:-1px}

/* table */
.tbl-wrap{background:var(--white);border:1px solid var(--border);border-radius:10px;
  margin-bottom:16px;overflow:hidden}
.tbl-wrap .panel-title{padding:16px 20px 12px;display:flex;align-items:center}
table{width:100%;border-collapse:collapse}
th{padding:9px 16px;text-align:left;font-size:11px;font-weight:600;text-transform:uppercase;
  letter-spacing:.4px;color:var(--muted);background:#F8FAFC;
  border-bottom:1px solid var(--border);cursor:pointer;user-select:none;white-space:nowrap}
th:hover{color:var(--slate)}
td{padding:10px 16px;border-bottom:1px solid #F8FAFC;font-size:13px}
tbody tr:hover td{background:#FAFAFA;cursor:pointer}
tbody tr:last-child td{border-bottom:none}
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:12px;font-weight:600}
.bp{background:#D1FAE5;color:#065F46}
.bn{background:#FEE2E2;color:#991B1B}
.bz{background:#F1F5F9;color:var(--muted)}
.bwi{background:#CCFBF1;color:#065F46}
.bwarn{background:#FEF3C7;color:#92400E}

/* drill-down */
.drill-hd{margin-bottom:20px}
.drill-hd h2{font-size:20px;font-weight:700;margin-bottom:10px}
.drill-badges{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.drill-note{font-size:12px;color:var(--muted);margin-top:8px}
.split{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.pane{background:var(--white);border:1px solid var(--border);border-radius:10px;
  overflow:hidden;min-width:0}
.pane-hd{padding:12px 16px;border-bottom:1px solid var(--border);
  display:flex;align-items:center;justify-content:space-between}
.pane-title{font-size:13px;font-weight:700}
.pane-meta{font-size:12px;color:var(--muted)}
.pane-body{padding:14px 16px;display:flex;flex-direction:column;gap:10px;
  overflow-y:auto;max-height:calc(100vh - 240px)}
.pane-empty{font-size:13px;color:var(--muted);padding:8px 0}

/* assertions */
.asr{border:1px solid var(--border);border-radius:6px;overflow:hidden}
.asr-hd{display:flex;align-items:flex-start;gap:8px;padding:9px 12px;
  cursor:pointer;font-size:13px;line-height:1.4;user-select:none}
.asr-hd:hover{background:#F8FAFC}
.asr-icon{flex-shrink:0;font-size:14px;margin-top:1px}
.asr-txt{flex:1}
.asr-ev{padding:8px 12px 10px 34px;font-size:12px;color:var(--muted);
  background:#F8FAFC;border-top:1px solid var(--border);
  line-height:1.5;display:none}
.asr.open .asr-ev{display:block}

/* response block */
.resp-hd{display:flex;align-items:center;justify-content:space-between;
  font-size:11px;font-weight:600;text-transform:uppercase;
  letter-spacing:.4px;color:var(--muted);margin-bottom:6px}
.copy-btn{background:none;border:1px solid var(--border);border-radius:4px;
  padding:3px 9px;font-size:11px;cursor:pointer;color:var(--muted);
  transition:background .1s}
.copy-btn:hover{background:#F1F5F9}
.resp-pre{background:#0F172A;color:#CBD5E1;border-radius:6px;padding:14px;
  font-family:"SF Mono","Fira Code","Fira Mono",monospace;font-size:12px;
  line-height:1.6;white-space:pre-wrap;word-break:break-word;
  max-height:380px;overflow-y:auto}
svg{overflow:visible;display:block}

/* help tooltip */
.tip-btn{display:inline-flex;align-items:center;justify-content:center;
  width:15px;height:15px;border-radius:50%;border:1px solid var(--border);
  background:none;cursor:pointer;font-size:10px;font-weight:600;
  color:var(--muted);margin-left:5px;vertical-align:middle;flex-shrink:0;
  line-height:1;padding:0}
.tip-btn:hover{background:#F1F5F9;border-color:#CBD5E1;color:var(--slate)}
.tip-pop{position:fixed;z-index:9999;width:280px;background:#1E293B;
  color:#F1F5F9;font-size:12.5px;line-height:1.6;padding:12px 14px;
  border-radius:8px;box-shadow:0 6px 24px rgba(0,0,0,.3);
  display:none;pointer-events:none;white-space:normal}
.tip-pop.show{display:block}
code{font-family:"SF Mono","Fira Code","Fira Mono",monospace;font-size:12px;
  background:#F1F5F9;padding:1px 5px;border-radius:3px}
</style>
</head>
<body>
<div class="app">
  <aside class="sb">
    <div class="sb-top">
      <div class="run-name" id="run-name"></div>
      <div class="scope-lbl">Scope</div>
      <select id="scope-sel"></select>
    </div>
    <div class="sb-nav">
      <div class="nav-item" id="nav-overview">&#x1F4CA; Overview</div>
      <div class="nav-item" id="nav-guide">&#x1F4D6; Guide</div>
    </div>
    <div class="sb-evals">
      <div class="sec-lbl">Evals</div>
      <div id="eval-list"></div>
    </div>
  </aside>
  <main class="main" id="main"></main>
</div>
<script>
const DATA = __DATA_JSON__;

// ── tooltip singleton ────────────────────────────────────────────────────────
const TIP = document.createElement('div');
TIP.className = 'tip-pop';
document.body.appendChild(TIP);

function tip(btn, text) {
  if (TIP._src === btn && TIP.classList.contains('show')) {
    TIP.classList.remove('show'); TIP._src = null; return;
  }
  TIP.textContent = text;
  TIP._src = btn;
  TIP.classList.add('show');
  const r = btn.getBoundingClientRect();
  let left = r.right + 10, top = r.top - 4;
  if (left + 290 > window.innerWidth) left = r.left - 290;
  if (top + 160 > window.innerHeight) top = window.innerHeight - 165;
  TIP.style.left = Math.max(8, left) + 'px';
  TIP.style.top  = Math.max(8, top)  + 'px';
}
document.addEventListener('click', e => {
  if (!e.target.classList.contains('tip-btn')) {
    TIP.classList.remove('show'); TIP._src = null;
  }
}, true);

function tipBtn(text) {
  const s = text.replace(/\\/g,'\\\\').replace(/'/g,"\\'").replace(/\n/g,' ');
  return `<button class="tip-btn" onclick="event.stopPropagation();tip(this,'${s}')">?</button>`;
}

// ── state ────────────────────────────────────────────────────────────────────
let S = { scope: DATA.default_scope, view: 'overview', eval: null, sortCol: null, sortDir: 1 };

function getScope()  { return DATA.scopes[S.scope] || {}; }
function getBM()     { return getScope().benchmark || {}; }
function getEvNames(){ return Object.keys(getBM().per_eval || {}).sort((a,b)=>num(a)-num(b)); }
function num(s)      { const m = String(s).match(/\d+/); return m ? +m[0] : 0; }
function pct(r)      { return (r*100).toFixed(1)+'%'; }
function pp(d)       { return (d>=0?'+':'')+d.toFixed(1)+'pp'; }
function esc(s)      { return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
function dcol(d)     { return d > 0.5 ? '#10B981' : d < -0.5 ? '#EF4444' : '#94A3B8'; }
function sdcol(sd)   { return sd <= 5 ? '#10B981' : sd <= 15 ? '#F59E0B' : '#EF4444'; }
function stabTxt(pp) { return pp <= 5 ? 'Stable' : pp <= 15 ? 'Moderate' : 'Unstable'; }

// ── top-level render ─────────────────────────────────────────────────────────
function render() {
  document.getElementById('run-name').textContent = DATA.run_name;
  renderSidebar();
  if (S.view === 'overview') renderOverview();
  else if (S.view === 'guide') renderGuide();
  else renderDrill(S.eval);
}

function renderSidebar() {
  const sel = document.getElementById('scope-sel');
  sel.innerHTML = '';
  for (const [k, sc] of Object.entries(DATA.scopes)) {
    const o = document.createElement('option');
    o.value = k; o.textContent = sc.label;
    if (k === S.scope) o.selected = true;
    sel.appendChild(o);
  }
  document.getElementById('nav-overview').className =
    'nav-item' + (S.view === 'overview' ? ' active' : '');
  document.getElementById('nav-guide').className =
    'nav-item' + (S.view === 'guide' ? ' active' : '');
  const list = document.getElementById('eval-list');
  list.innerHTML = '';
  const pe = getBM().per_eval || {};
  for (const ev of getEvNames()) {
    const d = (pe[ev] || {}).delta_pp ?? 0;
    const div = document.createElement('div');
    div.className = 'eval-item' + (S.view === 'eval' && S.eval === ev ? ' active' : '');
    div.innerHTML = `<span class="dot" style="background:${dcol(d)}"></span>${esc(ev)}`;
    div.onclick = () => { S.view = 'eval'; S.eval = ev; render(); };
    list.appendChild(div);
  }
}

// ── guide ─────────────────────────────────────────────────────────────────────
function renderGuide() {
  document.getElementById('main').innerHTML = `
    <div class="page-title">How to Draw Conclusions</div>

    <div class="tbl-wrap" style="margin-bottom:20px">
      <div class="panel-title" style="padding:16px 20px 12px">Diagnostic Matrix: Delta &times; Stability</div>
      <table>
        <thead><tr>
          <th style="width:170px">Delta</th>
          <th>&#x1F7E2; Stable (SD &le;5pp)</th>
          <th>&#x1F7E1; Moderate (SD 6&ndash;15pp)</th>
          <th>&#x1F534; Unstable (SD &gt;15pp)</th>
        </tr></thead>
        <tbody>
          <tr>
            <td><strong>Strong positive (&gt;+10pp)</strong></td>
            <td style="background:#D1FAE5;color:#065F46">Strong evidence &mdash; skill helps. Ready to report findings.</td>
            <td style="background:#FEF3C7;color:#92400E">Likely helps. Run more iterations (5+) to confirm.</td>
            <td style="background:#FEE2E2;color:#991B1B">Signal exists but noisy. Fix eval quality before concluding.</td>
          </tr>
          <tr>
            <td><strong>Marginal positive (+1&ndash;+10pp)</strong></td>
            <td style="background:#FEF3C7;color:#92400E">Marginal benefit &mdash; assess whether the gain is meaningful.</td>
            <td style="background:#F1F5F9;color:#64748B">Inconclusive. Noise may explain the difference.</td>
            <td style="background:#F1F5F9;color:#64748B">Inconclusive. Cannot separate signal from noise.</td>
          </tr>
          <tr>
            <td><strong>Near zero (&plusmn;1pp)</strong></td>
            <td style="background:#F1F5F9;color:#64748B">No effect &mdash; skill doesn&apos;t address what these evals test.</td>
            <td style="background:#F1F5F9;color:#64748B">No conclusion &mdash; too much variance.</td>
            <td style="background:#F1F5F9;color:#64748B">No conclusion &mdash; too much variance.</td>
          </tr>
          <tr>
            <td><strong>Negative (&lt;&minus;1pp)</strong></td>
            <td style="background:#FEE2E2;color:#991B1B">Skill reliably hurts &mdash; investigate immediately (see below).</td>
            <td style="background:#FEE2E2;color:#991B1B">Possible harm &mdash; check eval &amp; assertion quality first.</td>
            <td style="background:#F1F5F9;color:#64748B">Cannot conclude &mdash; noise too high.</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="panel" style="margin-bottom:16px">
      <div class="panel-title">Why Is Stability Low?</div>
      <ul style="font-size:13px;line-height:2.1;padding-left:18px;color:var(--slate)">
        <li><strong>CONTEXT.md ambiguity</strong> &mdash; if the role framing is vague, the model picks different approaches each run. Make the context more prescriptive.</li>
        <li><strong>Vague eval prompts</strong> &mdash; open-ended prompts allow more response variation than specific, constrained scenarios. Tighten prompt wording.</li>
        <li><strong>Subjective assertions</strong> &mdash; assertions like &ldquo;mentions appropriate actions&rdquo; are graded inconsistently. Prefer specific, verifiable facts.</li>
        <li><strong>Weak judge model</strong> &mdash; haiku-class judges are less reliable than sonnet/opus. Upgrade <code>judge_model</code> in <code>eval_config.jsonc</code> if stability matters.</li>
        <li><strong>Too few iterations</strong> &mdash; with N=3, SD is estimated from only N&minus;1=2 differences. Run N&ge;5 for a meaningfully more stable SD estimate.</li>
      </ul>
    </div>

    <div class="panel" style="margin-bottom:16px">
      <div class="panel-title">Why Is Delta Low (Near Zero)?</div>
      <ul style="font-size:13px;line-height:2.1;padding-left:18px;color:var(--slate)">
        <li>The skill addresses a different domain than what the eval prompts test &mdash; check for topic alignment.</li>
        <li>The baseline model already knows the domain well &mdash; the skill adds no new information.</li>
        <li>Eval prompts are too generic and don&apos;t exercise the skill&apos;s specific guidance.</li>
        <li>Assertions check general reasoning quality rather than skill-specific knowledge.</li>
      </ul>
    </div>

    <div class="panel">
      <div class="panel-title">Why Is Delta Negative?</div>
      <ul style="font-size:13px;line-height:2.1;padding-left:18px;color:var(--slate)">
        <li><strong>Skill over-constrains</strong> &mdash; pushes the model toward specific tools or workflows that aren&apos;t available in the eval context, causing assertion failures.</li>
        <li><strong>Skill distracts</strong> &mdash; extra context causes the model to focus on irrelevant details or produce over-engineered responses that miss simpler checks.</li>
        <li><strong>Skill contradicts the scenario</strong> &mdash; skill advice doesn&apos;t match the eval scenario; the model applies wrong guidance and fails assertions.</li>
        <li><strong>Contamination (historical)</strong> &mdash; in unpatched runners, the model could find skill content during without_skill runs, inflating the baseline. The temp-dir fix in <code>eval_runner.py</code> prevents this.</li>
      </ul>
    </div>`;
}

// ── overview ─────────────────────────────────────────────────────────────────
function renderOverview() {
  const b   = getBM();
  const wo  = b.without_skill || {};
  const wi  = b.with_skill || {};
  const d   = b.delta_pp ?? 0;
  const stab = b.stability || {};
  const avgSd = stab.avg_std_dev_pp ?? 0;
  const pe  = b.per_eval || {};
  const evs = getEvNames();

  // rows for table + diverging chart
  let rows = evs.map(ev => {
    const e = pe[ev] || {};
    const w = e.without_skill || {}, i = e.with_skill || {};
    return { ev,
      wo_r: w.pass_rate||0, wi_r: i.pass_rate||0,
      wo_p: w.passed||0,    wo_t: w.total||0,
      wi_p: i.passed||0,    wi_t: i.total||0,
      delta: e.delta_pp||0, sd_wo: w.sd||0, sd_wi: i.sd||0 };
  });
  if (S.sortCol) {
    rows.sort((a, b) => {
      const av = a[S.sortCol], bv = b[S.sortCol];
      return S.sortDir * (typeof av === 'string' ? av.localeCompare(bv) : av - bv);
    });
  }
  const si = c => S.sortCol === c ? (S.sortDir === 1 ? ' ▲' : ' ▼') : ' ⇅';

  const tableRows = rows.map(r => {
    const bc = r.delta > 0.5 ? 'bp' : r.delta < -0.5 ? 'bn' : 'bz';
    const sdHtml = `<span style="color:${sdcol(r.sd_wo)}">${r.sd_wo.toFixed(0)}pp</span>`
                 + ` / <span style="color:${sdcol(r.sd_wi)}">${r.sd_wi.toFixed(0)}pp</span>`;
    return `<tr onclick="goEval('${esc(r.ev)}')">
      <td><strong>${esc(r.ev)}</strong></td>
      <td>${pct(r.wo_r)} <span style="color:#94A3B8;font-size:12px">(${r.wo_p}/${r.wo_t})</span></td>
      <td style="color:#0D9488">${pct(r.wi_r)} <span style="color:#94A3B8;font-size:12px">(${r.wi_p}/${r.wi_t})</span></td>
      <td><span class="badge ${bc}">${pp(r.delta)}</span></td>
      <td style="font-size:12px">${sdHtml}</td>
    </tr>`;
  }).join('');

  document.getElementById('main').innerHTML = `
    <div class="page-title">Overview</div>
    <div class="cards">
      <div class="card">
        <div class="card-lbl">With Skill Pass Rate</div>
        <div class="card-val" style="color:#0D9488">${pct(wi.pass_rate||0)}</div>
        <div class="card-sub">Without skill: ${pct(wo.pass_rate||0)}</div>
      </div>
      <div class="card">
        <div class="card-lbl">Overall Impact ${tipBtn('pp = percentage points: with_skill_rate \u2212 without_skill_rate.')}</div>
        <div class="card-val" style="color:${dcol(d)}">${pp(d)}</div>
        <div class="card-sub">${wi.total_passed||0} / ${wi.total_assertions||0} assertions passed</div>
      </div>
      <div class="card">
        <div class="card-lbl">Stability ${tipBtn('Avg SD of pass rates across iterations. \u22645pp = stable, 6\u201315pp = moderate, >15pp = noisy.')}</div>
        <div class="card-val" style="font-size:22px;color:${sdcol(avgSd)}">${stabTxt(avgSd)}</div>
        <div class="card-sub">Avg SD: ${avgSd.toFixed(2)}pp</div>
      </div>
    </div>
    <div class="panel">
      <div class="panel-title">Pass Rate Comparison</div>
      <div class="legend">
        <span><i class="lsw" style="background:#94A3B8"></i>Without Skill</span>
        <span><i class="lsw" style="background:#0D9488"></i>With Skill</span>
      </div>
      ${svgGrouped(evs, pe)}
    </div>
    <div class="panel">
      <div class="panel-title">Skill Impact — Delta (pp)</div>
      ${svgDiverging(rows)}
    </div>
    <div class="tbl-wrap">
      <div class="panel-title" style="padding:16px 20px 12px">Detailed Metrics ${tipBtn('Click headers to sort. Click a row to drill into assertions. SD = standard deviation across iterations.')}</div>
      <table>
        <thead><tr>
          <th onclick="sortBy('ev')">Eval${si('ev')}</th>
          <th onclick="sortBy('wo_r')">Without Skill${si('wo_r')}</th>
          <th onclick="sortBy('wi_r')">With Skill${si('wi_r')}</th>
          <th onclick="sortBy('delta')">Delta${si('delta')}</th>
          <th onclick="sortBy('sd_wo')">SD (wo / wi)${si('sd_wo')}</th>
        </tr></thead>
        <tbody>${tableRows}</tbody>
      </table>
    </div>`;
}

// ── SVG: grouped bar chart ────────────────────────────────────────────────────
function svgGrouped(evs, pe) {
  const W=660, H=200, pL=34, pR=16, pT=12, pB=32;
  const cW = W-pL-pR, cH = H-pT-pB, n = evs.length;
  if (!n) return '<p style="color:#94A3B8;font-size:13px">No data</p>';
  const gW = cW/n, bW = Math.min(gW*0.32, 22);
  let s = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-height:${H}px">`;
  for (const v of [0,25,50,75,100]) {
    const gy = pT + cH*(1-v/100);
    s += `<line x1="${pL}" y1="${gy}" x2="${W-pR}" y2="${gy}" stroke="#F1F5F9"/>`;
    s += `<text x="${pL-4}" y="${gy+4}" text-anchor="end" fill="#94A3B8" font-size="9">${v}</text>`;
  }
  for (let i=0; i<n; i++) {
    const ev=evs[i], e=pe[ev]||{};
    const cx = pL+(i+0.5)*gW;
    const wr = e.without_skill?.pass_rate||0, ir = e.with_skill?.pass_rate||0;
    const woH = wr*cH, wiH = ir*cH;
    s += `<rect x="${cx-bW-2}" y="${pT+cH-woH}" width="${bW}" height="${woH}" fill="#94A3B8" rx="2"/>`;
    s += `<rect x="${cx+2}"    y="${pT+cH-wiH}" width="${bW}" height="${wiH}" fill="#0D9488" rx="2"/>`;
    s += `<text x="${cx}" y="${H-4}" text-anchor="middle" fill="#64748B" font-size="10">${esc(ev)}</text>`;
  }
  s += `<line x1="${pL}" y1="${pT}" x2="${pL}" y2="${pT+cH}" stroke="#E2E8F0"/>`;
  return s + '</svg>';
}

// ── SVG: diverging bar chart ──────────────────────────────────────────────────
function svgDiverging(rows) {
  const n = rows.length;
  if (!n) return '<p style="color:#94A3B8;font-size:13px">No data</p>';
  const bH=22, gap=8, pL=60, pR=56, pT=12, pB=8;
  const W=660, cW=W-pL-pR, totalH=pT+n*(bH+gap)-gap+pB;
  const mid = pL + cW/2;
  const maxAbs = Math.max(...rows.map(r=>Math.abs(r.delta)), 10);
  let s = `<svg viewBox="0 0 ${W} ${totalH}" style="width:100%;max-height:${Math.min(totalH,320)}px">`;
  s += `<line x1="${mid}" y1="${pT}" x2="${mid}" y2="${totalH-pB}" stroke="#E2E8F0"/>`;
  for (let i=0; i<n; i++) {
    const r=rows[i], y=pT+i*(bH+gap);
    const len = (Math.abs(r.delta)/maxAbs)*(cW/2);
    const col = r.delta > 0.5 ? '#10B981' : r.delta < -0.5 ? '#EF4444' : '#94A3B8';
    const bx  = r.delta >= 0 ? mid : mid-len;
    s += `<text x="${pL-6}" y="${y+bH/2+4}" text-anchor="end" fill="#64748B" font-size="10">${esc(r.ev)}</text>`;
    if (len > 0) s += `<rect x="${bx}" y="${y}" width="${len}" height="${bH}" fill="${col}" rx="2" opacity=".85"/>`;
    const lx = r.delta >= 0 ? bx+len+4 : bx-4;
    s += `<text x="${lx}" y="${y+bH/2+4}" text-anchor="${r.delta>=0?'start':'end'}" fill="${col}" font-size="10" font-weight="600">${pp(r.delta)}</text>`;
  }
  return s + '</svg>';
}

// ── eval drill-down ───────────────────────────────────────────────────────────
function renderDrill(evalName) {
  const b   = getBM();
  const pe  = b.per_eval || {};
  const ev  = pe[evalName] || {};
  const d   = ev.delta_pp ?? 0;
  const wos = ev.without_skill || {};
  const wis = ev.with_skill    || {};
  const bc  = d > 0.5 ? 'bp' : d < -0.5 ? 'bn' : 'bz';
  const detail = (getScope().evals || {})[evalName] || {};

  document.getElementById('main').innerHTML = `
    <div class="drill-hd">
      <h2>${esc(evalName)}</h2>
      <div class="drill-badges">
        <span class="badge ${bc}">${pp(d)}</span>
        <span class="badge bz">Without: ${wos.passed||0}/${wos.total||0} passed</span>
        <span class="badge bwi">With: ${wis.passed||0}/${wis.total||0} passed</span>
      </div>
      ${S.scope === 'aggregate'
        ? '<p class="drill-note">Showing response &amp; grading from Iteration 1</p>'
        : ''}
    </div>
    <div class="split">
      ${pane('Without Skill', detail.without_skill||{}, wos, '#64748B', evalName+'_wo')}
      ${pane('With Skill',    detail.with_skill||{},    wis, '#0D9488', evalName+'_wi')}
    </div>`;

  document.querySelectorAll('.asr-hd').forEach(hd => {
    hd.onclick = () => hd.closest('.asr').classList.toggle('open');
  });
}

function pane(title, detail, summary, color, uid) {
  const passed  = summary.passed || 0;
  const total   = summary.total  || 0;
  const failed  = total - passed;
  const ms      = detail.timing_ms || 0;
  const grading = detail.grading || {};
  const asrs    = grading.assertion_results || [];
  const resp    = detail.response || '';
  const respId  = 'resp_' + uid.replace(/[^a-z0-9]/gi,'_');
  const btnId   = 'btn_'  + uid.replace(/[^a-z0-9]/gi,'_');

  const asrHtml = asrs.length
    ? `<div style="display:flex;align-items:center;gap:0;margin-bottom:6px">
        <span style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.4px;color:var(--muted)">Assertions</span>
        ${tipBtn('Graded by an LLM judge. Click to see the judge\'s reasoning.')}
       </div>`
      + asrs.map(a => `
        <div class="asr">
          <div class="asr-hd">
            <span class="asr-icon">${a.passed ? '✅' : '❌'}</span>
            <span class="asr-txt">${esc(a.text||'')}</span>
          </div>
          ${a.evidence ? `<div class="asr-ev">${esc(a.evidence)}</div>` : ''}
        </div>`).join('')
    : '<p class="pane-empty">No grading data</p>';

  return `
    <div class="pane">
      <div class="pane-hd">
        <span class="pane-title" style="color:${color}">${esc(title)}</span>
        <span class="pane-meta">${passed} passed &middot; ${failed} failed &middot; ${(ms/1000).toFixed(1)}s</span>
      </div>
      <div class="pane-body">
        <div>${asrHtml}</div>
        <div>
          <div class="resp-hd">
            <span>LLM Output</span>
            <button class="copy-btn" id="${btnId}" onclick="copyResp('${respId}','${btnId}')">Copy</button>
          </div>
          <pre class="resp-pre" id="${respId}">${esc(resp)}</pre>
        </div>
      </div>
    </div>`;
}

// ── actions ───────────────────────────────────────────────────────────────────
function goEval(ev) { S.view = 'eval'; S.eval = ev; render(); }

function sortBy(col) {
  if (S.sortCol === col) S.sortDir *= -1;
  else { S.sortCol = col; S.sortDir = 1; }
  render();
}

function copyResp(respId, btnId) {
  const text = document.getElementById(respId)?.textContent || '';
  const btn  = document.getElementById(btnId);
  const done = () => { if (btn) { btn.textContent='Copied!'; setTimeout(()=>btn.textContent='Copy',2000); } };
  if (navigator.clipboard) { navigator.clipboard.writeText(text).then(done); }
  else {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); document.body.removeChild(ta); done();
  }
}

// ── init ──────────────────────────────────────────────────────────────────────
document.getElementById('scope-sel').onchange = function() {
  S.scope = this.value; S.view = 'overview'; S.eval = null; render();
};
document.getElementById('nav-overview').onclick = function() {
  S.view = 'overview'; S.eval = null; render();
};
document.getElementById('nav-guide').onclick = function() {
  S.view = 'guide'; S.eval = null; render();
};
render();
</script>
</body>
</html>"""

# ── build + write ─────────────────────────────────────────────────────────────
def build(data):
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.replace("__DATA_JSON__", data_json).replace("__RUN_NAME__", data["run_name"])

def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: python3 visualize.py run-N")
    runDir = resolveRun(sys.argv[1])
    iters  = loadIters(runDir)
    if not iters:
        sys.exit(f"ERROR: no iterations with benchmark.json in {runDir}")
    data = bundle(runDir, iters)
    html = build(data)
    out  = os.path.join(runDir, "report.html")
    with open(out, "w") as f:
        f.write(html)
    b    = data["scopes"][data["default_scope"]]["benchmark"]
    wo_r = b.get("without_skill", {}).get("pass_rate", 0)
    wi_r = b.get("with_skill",    {}).get("pass_rate", 0)
    d    = b.get("delta_pp", 0)
    print(f"wrote {os.path.abspath(out)}")
    print(f"  scopes: {', '.join(data['scopes'].keys())}")
    print(f"  without {wo_r*100:.0f}%  with {wi_r*100:.0f}%  delta {'+' if d>=0 else ''}{d:.0f}pp")

if __name__ == "__main__":
    main()
