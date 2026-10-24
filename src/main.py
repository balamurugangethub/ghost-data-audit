"""Ghost Data Still Exists - deletion audit agent.

Usage:
    python src/main.py                      # audits dataset/deletion_requests.csv -> output.csv
    python src/main.py --requests sample    # audits the 32 public samples -> src/evaluation/sample_predictions.csv
"""
import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ghost.engine import Engine, rows                # noqa: E402
from ghost.evidence import load_all                   # noqa: E402
from ghost.intent import make_intent_fn               # noqa: E402
from ghost import llm as llm_mod                      # noqa: E402
from ghost.explain import explain                     # noqa: E402

REPO = os.path.dirname(HERE)
DATA = os.path.join(REPO, 'dataset')


EVAL = os.path.join(HERE, 'evaluation')


def build(use_llm=True, texts=()):
    llm = llm_mod.from_env() if use_llm else None
    vision = llm_mod.vision_cache(DATA, llm, os.path.join(EVAL, 'vision_crosscheck.json') if llm else None)
    votes = {}
    if llm and texts:
        votes = llm.classify_intents(list(texts))
        intent_crosscheck(votes)
    obs, acts, _ = load_all(DATA, vision)
    return Engine(DATA, obs, acts, make_intent_fn(votes)), llm


def intent_crosscheck(votes):
    """Record where the model and the rules disagree about whether deletion was requested."""
    from ghost.intent import rule_intent
    rows = []
    for t, v in sorted(votes.items()):
        ok, conf = rule_intent(t)
        if v != ok:
            rows.append({'text': t, 'rules': ok, 'rule_confidence': conf, 'model': v})
    json.dump({'texts_checked': len(votes), 'disagreements': rows}, open(os.path.join(EVAL, 'intent_crosscheck.json'),
              'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    print(f'intent cross-check: {len(votes)} texts, {len(rows)} disagreements')


def prepare_cases(engine, reqs):
    cases = []
    for r in reqs:
        uid, _ = engine.idn.resolve(r['email'])
        c = dict(r, uid=uid, ids=engine.idn.identifiers(uid) if uid else set())
        cases.append(c)
    return cases


def run(which='test', out_path=None, use_llm=True, trace=False, explain_ids=()):
    all_reqs = rows(DATA, 'sample_deletion_requests.csv') + rows(DATA, 'deletion_requests.csv')
    engine, llm = build(use_llm, [r['request_text'] for r in all_reqs])
    # batch attribution looks at every known request: peers in the same deletion batch disambiguate each other
    cases = prepare_cases(engine, all_reqs)
    batch = engine.attribute_batches([c for c in cases if c['uid'] and engine.intent_fn(c['request_text'])])
    target = {r['case_id'] for r in rows(DATA, 'sample_deletion_requests.csv' if which == 'sample'
                                         else 'deletion_requests.csv')}
    out = []
    traces = {}
    for c in cases:
        if c['case_id'] not in target:
            continue
        tr = []
        status, steps = engine.audit(c, batch, tr)
        traces[c['case_id']] = dict(case=dict({k: c[k] for k in c if k != 'ids'}, n_ids=len(c['ids'])), status=status, steps=steps, trace=tr,
                                    notes=engine.notes.get(c['case_id'], []),
                                    confidence=engine.confidence(c['case_id']) if status != 'NOT_APPLICABLE' else 'high')
        if explain_ids and c['case_id'] in explain_ids:
            print(explain(dict(c), status, steps, tr, traces[c['case_id']]['notes'], traces[c['case_id']]['confidence']))
            print()
        out.append((c['case_id'], status, json.dumps(steps, ensure_ascii=False, separators=(',', ':'))))
    out.sort(key=lambda x: int(x[0].split('_')[1]))
    out_path = out_path or (os.path.join(REPO, 'output.csv') if which == 'test'
                            else os.path.join(HERE, 'evaluation', 'sample_predictions.csv'))
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['case_id', 'deletion_status', 'steps_json'])
        w.writerows(out)
    if llm:
        llm.write_usage(os.path.join(EVAL, 'usage_stats.json'), n_requests=len(out))
    if which == 'test':   # machine-readable reasoning per case (feeds the dashboard)
        json.dump(traces, open(os.path.join(EVAL, 'audit_trail.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, default=str)
    return out, traces


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--requests', choices=['test', 'sample'], default='test')
    ap.add_argument('--out')
    ap.add_argument('--no-llm', action='store_true')
    ap.add_argument('--explain', nargs='*', metavar='CASE_ID', help='print the reasoning for these cases')
    a = ap.parse_args()
    res, tr = run(a.requests, a.out, not a.no_llm, explain_ids=set(a.explain or ()))
    from collections import Counter
    print(f'wrote {len(res)} rows', Counter(r[1] for r in res),
          'confidence:', Counter(t['confidence'] for t in tr.values() if t['status'] != 'NOT_APPLICABLE'))
