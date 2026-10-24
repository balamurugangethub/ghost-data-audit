"""Render the README / LinkedIn visuals from the warehouse (reproducible, no image editing).

    python src/main.py && python src/warehouse.py && python scripts/make_visuals.py

Writes docs/visuals/*.html and, when Microsoft Edge or Chrome is available, docs/img/*.png
via a headless screenshot.
"""
import html
import json
import os
import shutil
import subprocess

import duckdb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_HTML = os.path.join(ROOT, 'docs', 'visuals')
OUT_IMG = os.path.join(ROOT, 'docs', 'img')
W, H = 1200, 675

# Reference palette (dark mode): surface, ink, one sequential hue, status good/critical.
CSS = """
:root{--surface:#1a1a19;--card:#232321;--line:#383835;--ink:#f0efec;--ink2:#c3c2b7;--muted:#8f8e86;
--blue:#3987e5;--good:#0ca30c;--crit:#d03b3b;--accent:#86b6ef}
*{box-sizing:border-box}html,body{margin:0;background:var(--surface);color:var(--ink);
font:16px/1.4 "Segoe UI",system-ui,-apple-system,sans-serif}
.frame{width:%dpx;height:%dpx;padding:44px 56px;display:flex;flex-direction:column}
h1{font-size:30px;margin:0;font-weight:650;letter-spacing:-.01em}.sub{color:var(--ink2);margin:6px 0 0;font-size:17px}
.main{flex:1;display:flex;flex-direction:column;justify-content:center;padding-bottom:20px}
.main>*:first-child{margin-top:0!important}
.foot{color:var(--muted);font-size:13px;display:flex;justify-content:space-between}
""" % (W, H)


def page(name, body):
    os.makedirs(OUT_HTML, exist_ok=True)
    path = os.path.join(OUT_HTML, name + '.html')
    cut = body.index('</p>') + 4          # title block stays at the top; the content is centred below it
    body = body[:cut] + '<div class="main">' + body[cut:] + '</div>'
    open(path, 'w', encoding='utf-8').write(
        f'<!doctype html><html><head><meta charset="utf-8"><title>{name}</title><style>{CSS}</style></head>'
        f'<body><div class="frame">{body}<div class="foot"><span>Ghost Data Audit</span>'
        f'<span>github.com/balamurugangethub/ghost-data-audit</span></div></div></body></html>')
    return path


def q(con, sql):
    return con.execute(sql).fetchall()


def architecture():
    src = ['SQL snapshots · primary + replicas', 'JSON exports & bundles', 'Logs · 8 formats',
           'PDFs', 'Screenshots (LLM-read)', 'Activity stream · claims']
    eng = ['Who is the person? · current + past identifiers', 'Which records are theirs? · links, lineage, batches',
           'What was true at audit time? · claims ignored', 'What does policy require? · delete / redact / keep']
    out = ['Verdict + evidence', 'Ordered fix plan', 'DuckDB warehouse', 'Data-quality report', 'Dashboard']
    col = lambda title, items, accent: (
        f'<div class="col"><div class="ct" style="color:{accent}">{title}</div>' +
        ''.join(f'<div class="box">{html.escape(i)}</div>' for i in items) + '</div>')
    body = f"""<style>.flow{{display:flex;align-items:center;gap:18px;margin-top:34px}}.col{{flex:1;display:flex;flex-direction:column;gap:9px}}
.ct{{font-size:13px;letter-spacing:.08em;text-transform:uppercase;font-weight:650;margin-bottom:2px}}
.box{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:9px 12px;font-size:15px}}
.arrow{{color:var(--muted);font-size:28px}}.core{{flex:1.25}}.core .box{{border-left:3px solid var(--blue)}}
.obs{{flex:.7;align-self:stretch;display:flex;flex-direction:column;justify-content:center;text-align:center;background:var(--card);
border:1px solid var(--line);border-radius:12px;padding:16px}}.obs b{{font-size:34px;display:block}}</style>
<h1>How it works</h1><p class="sub">Every source becomes one kind of record, then four questions decide each request.</p>
<div class="flow">{col('94 evidence files', src, 'var(--accent)')}<div class="arrow">→</div>
<div class="obs"><span class="ct" style="color:var(--accent)">Normalize</span><b>2,921</b>observations<br><span style="color:var(--muted);font-size:13px">one shape: what, where, when, from which file</span></div>
<div class="arrow">→</div>{col('Reasoning engine', eng, 'var(--accent)').replace('class="col"', 'class="col core"', 1)}
<div class="arrow">→</div>{col('Outputs', out, 'var(--accent)')}</div>"""
    return page('architecture', body)


def claims(con):
    rows = q(con, open(os.path.join(ROOT, 'sql', '01_claims_vs_reality.sql'), encoding='utf-8').read())
    label = {'COMPLETE': 'Reported COMPLETE', 'PARTIALLY_COMPLETE': 'Reported PARTIAL', 'NOT_STARTED': 'Reported NOT STARTED'}
    rows = sorted(rows, key=lambda r: ['COMPLETE', 'PARTIALLY_COMPLETE', 'NOT_STARTED'].index(r[0]))
    bars = ''
    for st, n, ok, bad, pct in rows:
        bars += (f'<div class="row"><div class="lab">{label[st]}<span>{n} requests</span></div><div class="bar">'
                 f'<div class="seg bad" style="flex:{bad}"><b>{bad}</b> still exposed</div>'
                 f'<div class="seg ok" style="flex:{ok}"><b>{ok}</b> clean</div></div></div>')
    hero = next(r for r in rows if r[0] == 'COMPLETE')
    body = f"""<style>.wrap{{display:flex;gap:48px;align-items:center;margin-top:36px}}.hero{{width:300px}}
.hero .big{{font-size:112px;line-height:1;font-weight:700;color:var(--ink)}}.hero p{{color:var(--ink2);font-size:19px;margin:8px 0 0}}
.chart{{flex:1;display:flex;flex-direction:column;gap:26px}}.lab{{font-size:16px;margin-bottom:8px;display:flex;justify-content:space-between}}
.lab span{{color:var(--muted)}}.bar{{display:flex;gap:2px;height:44px}}.seg{{display:flex;align-items:center;padding:0 12px;font-size:14px;
color:#fff;white-space:nowrap;overflow:hidden}}.seg b{{margin-right:5px}}.bad{{background:var(--crit);border-radius:4px 0 0 4px}}
.ok{{background:var(--good);border-radius:0 4px 4px 0}}.key{{color:var(--ink2);font-size:14px;margin-top:6px}}
.key i{{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 6px 0 14px}}</style>
<h1>"Deletion complete." Mostly, it wasn't.</h1><p class="sub">Audited state at each request's audit time vs. what the deletion workflow reported.</p>
<div class="wrap"><div class="hero"><div class="big">{round(hero[4])}%</div><p>of deletions reported <b>COMPLETE</b> still exposed personal data ({hero[3]} of {hero[1]})</p></div>
<div class="chart">{bars}<div class="key"><i style="background:var(--crit)"></i>Data still exposed or recreatable<i style="background:var(--good)"></i>Verified clean</div></div></div>"""
    return page('claims_vs_reality', body)


def exposure(con):
    rows = q(con, """SELECT system_id, operation, count(*) FROM fact_step WHERE phase='FINDING'
                     GROUP BY 1,2 ORDER BY 3 DESC LIMIT 8""")
    words = {'REPORT_REMAINING_RECORD': 'record left behind', 'REPORT_EXPOSED_PII': 'identifiers still visible',
             'REPORT_ACTIVE_DATA_FLOW': 'sync job still copying data', 'REPORT_RESTORE_RISK': 'backup can restore it'}
    top = rows[0][2]
    bars = ''.join(f'<div class="r"><div class="l">{s.replace("_", " ")}<span>{words[o]}</span></div>'
                   f'<div class="t"><div class="f" style="width:{100 * n / top:.1f}%"></div></div><div class="n">{n}</div></div>'
                   for s, o, n in rows)
    body = f"""<style>.c{{margin-top:30px;display:flex;flex-direction:column;gap:13px}}.r{{display:grid;grid-template-columns:330px 1fr 50px;gap:16px;align-items:center}}
.l{{font-size:16px}}.l span{{display:block;color:var(--muted);font-size:13px}}.t{{height:22px}}.f{{height:22px;background:var(--blue);border-radius:0 4px 4px 0}}
.n{{text-align:right;font-size:17px;font-weight:600}}</style>
<h1>Where personal data survived "deletion"</h1><p class="sub">Findings across 518 audited requests, by system and problem type.</p><div class="c">{bars}</div>"""
    return page('exposure_by_system', body)


def results():
    tiles = [('100%', 'verdict accuracy', 'on 32 labelled samples'), ('0.99', 'step F1', '100% precision · 98.4% recall'),
             ('518', 'requests audited', 'in ~2 seconds, deterministic'), ('9', 'source formats unified', '94 evidence files'),
             ('19', 'data-quality checks', '18 pass · 1 warn · 0 fail'), ('26', 'automated tests', '+ CI on every push')]
    cells = ''.join(f'<div class="tile"><b>{v}</b><div class="k">{k}</div><div class="s">{s}</div></div>' for v, k, s in tiles)
    body = f"""<style>.g{{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;margin-top:34px}}.tile{{background:var(--card);
border:1px solid var(--line);border-radius:12px;padding:22px 24px}}.tile b{{font-size:54px;line-height:1;font-weight:700}}
.k{{font-size:18px;margin-top:8px}}.s{{color:var(--muted);font-size:14px;margin-top:3px}}</style>
<h1>Results</h1><p class="sub">Python · DuckDB · SQL · Gemini (free tier) for screenshots, cross-checked by deterministic rules.</p><div class="g">{cells}</div>"""
    return page('results', body)


def explained():
    trail = json.load(open(os.path.join(ROOT, 'src', 'evaluation', 'audit_trail.json'), encoding='utf-8'))['case_550']
    rule = {'DELETE': 'must be deleted', 'RETAIN': 'must be kept', 'REDACT': 'may stay without identifiers'}
    rows = ''
    for t in trail['trace']:
        bad = bool(t['finding'])
        state = ('still shows ' + ', '.join(t['pii'])) if t['pii'] else ('present' if t['exists'] else 'gone')
        rows += (f'<div class="it {"bad" if bad else "ok"}"><div class="rid">{t["rid"]}<span>{t["category"].replace("_", " ").lower()}</span></div>'
                 f'<div class="st">{state}<span>proof: {t["evidence"]} · linked via {t["linked_by"]}</span></div>'
                 f'<div class="po">{rule.get(t["rule"], t["rule"].lower())}</div>'
                 f'<div class="vd">{"✗ " + t["finding"].replace("REPORT_", "").replace("_", " ").lower() if bad else "✓ compliant"}</div></div>')
    plan = ' → '.join(s['operation'].replace('_', ' ').lower() + f' ({s["resource_id"]})' for s in trail['steps'][:2])
    body = f"""<style>.h{{display:grid;grid-template-columns:230px 1fr 230px 200px;gap:14px;color:var(--muted);font-size:13px;
text-transform:uppercase;letter-spacing:.06em;margin:30px 0 8px;padding:0 18px}}.it{{display:grid;grid-template-columns:230px 1fr 230px 200px;gap:14px;
align-items:center;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:15px 18px;margin-bottom:10px;font-size:16px}}
.it span{{display:block;color:var(--muted);font-size:13px}}.bad{{border-left:4px solid var(--crit)}}.ok{{border-left:4px solid var(--good)}}
.vd{{font-weight:600}}.plan{{margin-top:14px;background:var(--card);border:1px dashed var(--line);border-radius:10px;padding:14px 18px;color:var(--ink2)}}
.plan b{{color:var(--ink)}}</style>
<h1>Every verdict is explained and traceable</h1><p class="sub">case_550 — reported COMPLETE. Audited: <b>INCOMPLETE</b>, because the deleted-account record still names the person.</p>
<div class="h"><div>Record</div><div>State at audit time</div><div>Policy</div><div>Verdict</div></div>{rows}
<div class="plan"><b>Fix plan:</b> {html.escape(plan)} → verify account absent, audit record kept, identifiers removed</div>"""
    return page('explained_case', body)


def screenshot(path):
    browser = next((b for b in [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                                r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
                                shutil.which('google-chrome'), shutil.which('chromium'), shutil.which('msedge')]
                    if b and os.path.exists(b)), None)
    if not browser:
        return None
    os.makedirs(OUT_IMG, exist_ok=True)
    png = os.path.join(OUT_IMG, os.path.basename(path).replace('.html', '.png'))
    subprocess.run([browser, '--headless=new', '--disable-gpu', '--hide-scrollbars', f'--window-size={W},{H}',
                    f'--screenshot={png}', 'file:///' + path.replace('\\', '/')], capture_output=True, timeout=60)
    return png


if __name__ == '__main__':
    con = duckdb.connect(os.path.join(ROOT, 'warehouse.duckdb'), read_only=True)
    for p in [architecture(), claims(con), exposure(con), results(), explained()]:
        print(p, '->', screenshot(p))
