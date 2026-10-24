"""Build a self-contained HTML audit dashboard from the last full run.

    python src/main.py && python src/evaluation/dashboard.py   ->  src/evaluation/dashboard.html
"""
import html
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from ghost.explain import explain  # noqa: E402


def load(name, default):
    p = os.path.join(HERE, name)
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else default


trail = load('audit_trail.json', {})
vision = load('vision_crosscheck.json', [])
intent = load('intent_crosscheck.json', {})
usage = load('usage_stats.json', {})
if not trail:
    sys.exit('run `python src/main.py` first (it writes evaluation/audit_trail.json)')

status = Counter(t['status'] for t in trail.values())
conf = Counter(t['confidence'] for t in trail.values() if t['status'] != 'NOT_APPLICABLE')
findings = Counter()
for t in trail.values():
    for s in t['steps']:
        if s['phase'] == 'FINDING':
            findings[(s['system_id'], s['operation'].replace('REPORT_', '').replace('_', ' ').lower())] += 1
calls = sum(m.get('calls', 0) for m in usage.get('model_usage', {}).values())


def tile(label, value, sub=''):
    return f'<div class="tile"><div class="lab">{label}</div><div class="val">{value}</div><div class="sub">{sub}</div></div>'


top = max(findings.values() or [1])
bars = ''.join(f'<div class="bar"><span class="bl">{html.escape(sys_)} · {html.escape(op)}</span>'
               f'<span class="bt"><span class="bf" style="width:{100 * n / top:.1f}%"></span></span><span class="bn">{n}</span></div>'
               for (sys_, op), n in findings.most_common())
vis_rows = ''.join(f"<tr><td>{html.escape(v['file'].split('/')[-1])}</td><td class='{'ok' if v['result'] == 'agree' else 'warn'}'>"
                   f"{html.escape(v['result'].replace('_', ' '))}</td></tr>" for v in vision)
rows = []
for cid, t in sorted(trail.items(), key=lambda x: int(x[0].split('_')[1])):
    text = explain(t['case'], t['status'], t['steps'], t['trace'], t['notes'], t['confidence'])
    rows.append(f"<details data-s='{t['status']}' data-c='{t['confidence']}'><summary><b>{cid}</b>"
                f"<span class='pill {t['status'].lower()}'>{t['status'].replace('_', ' ')}</span>"
                f"<span class='pill c-{t['confidence']}'>{t['confidence']}</span>"
                f"<span class='muted'>{html.escape(t['case']['email'])} · {len(t['steps'])} steps</span></summary>"
                f"<pre>{html.escape(text)}</pre></details>")

page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deletion Audit Dashboard</title><style>
:root{{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mut:#6b6b66;--line:#e4e3de;--acc:#2f6f5e;--warn:#b0621c;--bad:#b23a3a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151614;--card:#1e1f1d;--ink:#ecebe6;--mut:#9a9992;--line:#30312e;--acc:#6fbfa6;--warn:#e0a060;--bad:#e07a7a}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1100px;margin:0 auto;padding:24px 16px}}h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:16px;margin:28px 0 10px}}
.muted{{color:var(--mut);font-size:13px;margin-left:8px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}}
.tile,.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}}
.lab{{color:var(--mut);font-size:12px}}.val{{font-size:24px;font-weight:600}}.sub{{color:var(--mut);font-size:12px}}
.bar{{display:grid;grid-template-columns:minmax(150px,240px) 1fr 40px;gap:8px;align-items:center;margin:4px 0;font-size:13px}}
.bt{{background:var(--line);border-radius:4px;height:10px}}.bf{{display:block;height:10px;border-radius:4px;background:var(--acc)}}.bn{{text-align:right}}
table{{width:100%;border-collapse:collapse;font-size:13px}}td{{padding:5px 6px;border-bottom:1px solid var(--line)}}.ok{{color:var(--acc)}}.warn{{color:var(--warn)}}
details{{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:6px 0;padding:8px 12px}}summary{{cursor:pointer}}
pre{{white-space:pre-wrap;font-size:12.5px;margin:8px 0 0;overflow-x:auto}}
.pill{{display:inline-block;font-size:11px;border-radius:99px;padding:1px 8px;margin-left:8px;border:1px solid var(--line)}}
.incomplete{{color:var(--bad)}}.complete{{color:var(--acc)}}.not_applicable{{color:var(--mut)}}.c-low{{color:var(--bad)}}.c-medium{{color:var(--warn)}}.c-high{{color:var(--acc)}}
.controls{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}}input,select{{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink)}}
input{{flex:1;min-width:180px}}</style></head><body><main>
<h1>Ghost Data Still Exists — Deletion Audit</h1><div class="muted" style="margin:0">{len(trail)} requests audited as of each case's audit_at</div>
<h2>Verdicts</h2><div class="grid">{tile('Incomplete', status['INCOMPLETE'], 'data remains or can come back')}{tile('Complete', status['COMPLETE'], 'verified with evidence')}{tile('Not applicable', status['NOT_APPLICABLE'], 'not a deletion request')}{tile('Low confidence', conf['low'], f"medium {conf['medium']} · high {conf['high']}")}{tile('Model calls', calls, usage.get('provider', 'offline run'))}</div>
<h2>What was found still exposing people</h2><div class="card">{bars}</div>
<h2>AI cross-checks</h2><div class="grid"><div class="card"><div class="lab">Request intent</div><div class="val">{intent.get('texts_checked', 0) - len(intent.get('disagreements', []))}/{intent.get('texts_checked', 0)}</div><div class="sub">model agrees with rules</div></div>
<div class="card" style="grid-column:span 2"><table>{vis_rows or '<tr><td>no live screenshot pass</td></tr>'}</table></div></div>
<h2>Cases</h2><div class="controls"><input id="q" placeholder="Search case id, email or resource"><select id="s"><option value="">All verdicts</option><option>INCOMPLETE</option><option>COMPLETE</option><option>NOT_APPLICABLE</option></select><select id="c"><option value="">All confidence</option><option>low</option><option>medium</option><option>high</option></select></div>
<div id="list">{''.join(rows)}</div></main>
<script>const q=document.getElementById('q'),s=document.getElementById('s'),c=document.getElementById('c');
function f(){{const t=q.value.toLowerCase();for(const d of document.querySelectorAll('#list details')){{
d.style.display=(!t||d.textContent.toLowerCase().includes(t))&&(!s.value||d.dataset.s===s.value)&&(!c.value||d.dataset.c===c.value)?'':'none'}}}}
[q,s,c].forEach(e=>e.addEventListener('input',f));</script></body></html>"""
out = os.path.join(HERE, 'dashboard.html')
open(out, 'w', encoding='utf-8').write(page)
print('wrote', out)
