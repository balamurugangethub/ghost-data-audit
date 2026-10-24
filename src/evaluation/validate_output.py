"""Contract validator for output.csv (run before every submission).

Checks: exact case coverage and sort order, JSON validity, field set, consecutive step numbers,
allowed (phase, operation, state) triples, phase/operation/system/resource ordering, evidence ids
that exist and were captured at or before the case's audit_at, and empty evidence for proposed
remediation/verification of INCOMPLETE cases.

    python src/evaluation/validate_output.py [output.csv]
"""
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(REPO, 'dataset')
sys.path.insert(0, os.path.dirname(HERE))
from ghost.engine import OP_ORDER, PHASE_ORDER, STATE_OF, T  # noqa: E402

PHASE_OF = {op: ('FINDING' if op.startswith('REPORT') else 'VERIFICATION' if op.startswith('VERIFY') else 'REMEDIATION')
            for op in OP_ORDER}
FIELDS = {'step_no', 'phase', 'system_id', 'resource_id', 'operation', 'state', 'evidence_id'}


def main(path):
    reqs = {r['case_id']: r for r in csv.DictReader(open(os.path.join(DATA, 'deletion_requests.csv'), encoding='utf-8'))}
    files = {r['file_id']: r for r in csv.DictReader(open(os.path.join(DATA, 'evidence_files.csv'), encoding='utf-8'))}
    acts = {r['activity_id']: r for r in csv.DictReader(open(os.path.join(DATA, 'system_activity.csv'), encoding='utf-8'))}
    audits = {r['audit_id']: r for r in csv.DictReader(open(os.path.join(DATA, 'user_audit_log.csv'), encoding='utf-8'))}
    rows = list(csv.DictReader(open(path, encoding='utf-8')))
    errs = []
    ids = [r['case_id'] for r in rows]
    if set(ids) != set(reqs) or len(ids) != len(reqs):
        errs.append(f'case coverage mismatch: {len(ids)} rows vs {len(reqs)} requests')
    if ids != sorted(ids, key=lambda c: int(c.split('_')[1])):
        errs.append('rows not sorted by case_id')
    for r in rows:
        cid, st = r['case_id'], r['deletion_status']
        try:
            steps = json.loads(r['steps_json'])
        except ValueError:
            errs.append(f'{cid}: invalid JSON'); continue
        if st not in ('COMPLETE', 'INCOMPLETE', 'NOT_APPLICABLE'):
            errs.append(f'{cid}: bad status {st}')
        if st == 'NOT_APPLICABLE' and steps:
            errs.append(f'{cid}: NOT_APPLICABLE must have []')
        if st == 'COMPLETE' and any(s['phase'] != 'VERIFICATION' for s in steps):
            errs.append(f'{cid}: COMPLETE with non-verification steps')
        if st == 'INCOMPLETE' and not any(s['phase'] == 'FINDING' for s in steps):
            errs.append(f'{cid}: INCOMPLETE without findings')
        audit_at = T(reqs[cid]['audit_at']) if cid in reqs else None
        keys = []
        for i, s in enumerate(steps):
            if set(s) != FIELDS:
                errs.append(f'{cid}: step fields {sorted(s)}')
            if s['step_no'] != i + 1:
                errs.append(f'{cid}: step_no not consecutive')
            op = s['operation']
            if op not in OP_ORDER or PHASE_OF[op] != s['phase'] or STATE_OF[op] != s['state']:
                errs.append(f'{cid}: illegal triple {s["phase"]}/{op}/{s["state"]}')
                continue
            keys.append((PHASE_ORDER[s['phase']], OP_ORDER[op], s['system_id'], s['resource_id']))
            ev = s['evidence_id']
            future = st == 'INCOMPLETE' and s['phase'] != 'FINDING'
            if future and ev:
                errs.append(f'{cid}: proposed step cites evidence {ev}')
            if not future and ev:
                when = (files.get(ev) or {}).get('captured_at') or (acts.get(ev) or {}).get('event_time') or \
                       (audits.get(ev) or {}).get('event_time')
                if not when:
                    errs.append(f'{cid}: unknown evidence {ev}')
                elif audit_at and T(when) > audit_at:
                    errs.append(f'{cid}: evidence {ev} captured after audit_at')
        if keys != sorted(keys):
            errs.append(f'{cid}: steps out of contract order')
    for e in errs[:50]:
        print('ERROR', e)
    print(f'{len(rows)} rows checked, {len(errs)} problems')
    return not errs


if __name__ == '__main__':
    sys.exit(0 if main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, 'output.csv')) else 1)
