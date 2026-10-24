"""Score predictions against a gold file (default: the public samples).

Metrics:
  status accuracy            - exact deletion_status match per case
  step precision/recall/F1   - steps matched as (phase, system_id, resource_id, operation, state, evidence_id)
  field accuracy             - per-field agreement over position-aligned steps
  resource recall            - (system_id, resource_id) pairs discovered
  sequence accuracy          - cases whose steps_json is exactly identical (order included)

    python src/evaluation/main.py [pred.csv] [gold.csv] [--diff]
"""
import csv
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
FIELDS = ('phase', 'system_id', 'resource_id', 'operation', 'state', 'evidence_id')


def load(p):
    return {r['case_id']: (r['deletion_status'], json.loads(r['steps_json']))
            for r in csv.DictReader(open(p, encoding='utf-8'))}


def key(s):
    return tuple(s[f] for f in FIELDS)


def score(pred, gold, show_diff=False):
    m = Counter()
    field_ok = Counter()
    for cid, (gs, gsteps) in sorted(gold.items(), key=lambda x: int(x[0].split('_')[1])):
        ps, psteps = pred.get(cid, ('MISSING', []))
        m['cases'] += 1
        m['status_ok'] += ps == gs
        gk = Counter(map(key, gsteps)); pk = Counter(map(key, psteps))
        inter = sum((gk & pk).values())
        m['tp'] += inter; m['gold_steps'] += len(gsteps); m['pred_steps'] += len(psteps)
        gr = {(s['system_id'], s['resource_id']) for s in gsteps}
        pr = {(s['system_id'], s['resource_id']) for s in psteps}
        m['res_tp'] += len(gr & pr); m['res_gold'] += len(gr); m['res_pred'] += len(pr)
        m['seq_ok'] += [key(s) for s in psteps] == [key(s) for s in gsteps] and all(
            s['step_no'] == i + 1 for i, s in enumerate(psteps))
        for i, g in enumerate(gsteps):
            p = psteps[i] if i < len(psteps) else {}
            for f in FIELDS:
                field_ok[f] += p.get(f) == g[f]
        if show_diff and (ps != gs or gk != pk):
            print(f'--- {cid}: status pred={ps} gold={gs}')
            for k in sorted(set(gk) | set(pk)):
                tag = '  ' if gk[k] and pk[k] else ('- ' if gk[k] else '+ ')
                if tag != '  ':
                    print('   ', tag, k)
    P = m['tp'] / max(m['pred_steps'], 1); R = m['tp'] / max(m['gold_steps'], 1)
    res = {
        'cases': m['cases'],
        'status_accuracy': m['status_ok'] / m['cases'],
        'step_precision': P, 'step_recall': R, 'step_f1': 2 * P * R / max(P + R, 1e-9),
        'resource_precision': m['res_tp'] / max(m['res_pred'], 1),
        'resource_recall': m['res_tp'] / max(m['res_gold'], 1),
        'sequence_accuracy': m['seq_ok'] / m['cases'],
        'field_accuracy': {f: field_ok[f] / max(m['gold_steps'], 1) for f in FIELDS},
    }
    return res


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    pred = args[0] if args else os.path.join(HERE, 'sample_predictions.csv')
    gold = args[1] if len(args) > 1 else os.path.join(REPO, 'dataset', 'sample_output.csv')
    print(json.dumps(score(load(pred), load(gold), '--diff' in sys.argv), indent=2))
