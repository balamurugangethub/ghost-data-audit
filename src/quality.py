"""Data-quality checks on the raw inputs, the parsed evidence, and the audit output.

    python src/quality.py      # -> docs/data_quality.md, exit code 1 if any check FAILs

Each check returns (status, detail) where status is PASS, WARN (worth knowing, not blocking)
or FAIL (the pipeline's assumptions are broken).
"""
import csv
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, 'dataset')
sys.path.insert(0, HERE)
from ghost.engine import T                       # noqa: E402
from ghost.evidence import RID_RE, load_all      # noqa: E402
from ghost.llm import vision_cache               # noqa: E402


def rows(name):
    return list(csv.DictReader(open(os.path.join(DATA, name), encoding='utf-8')))


def parses(s):
    try:
        T(s)
        return True
    except ValueError:
        return False


def checks():
    files, reqs = rows('evidence_files.csv'), rows('deletion_requests.csv')
    users, audit, acts = rows('user_identities.csv'), rows('user_audit_log.csv'), rows('system_activity.csv')
    obs, _, _ = load_all(DATA, vision_cache(DATA))
    out = []

    def add(group, name, ok, detail, warn_only=False):
        out.append((group, name, 'PASS' if ok else ('WARN' if warn_only else 'FAIL'), detail))

    # ---- raw inputs
    missing = [f['file_id'] for f in files if not os.path.exists(os.path.join(DATA, f['file_path']))]
    add('inputs', 'every manifest file exists', not missing, f'{len(files)} files, missing: {missing or "none"}')
    add('inputs', 'evidence ids unique', len({f['file_id'] for f in files}) == len(files), f'{len(files)} ids')
    bad_ts = [f['file_id'] for f in files if not parses(f['captured_at'])]
    add('inputs', 'capture timestamps parse', not bad_ts, f'unparseable: {bad_ts or "none"}')
    add('inputs', 'case ids unique', len({r['case_id'] for r in reqs}) == len(reqs), f'{len(reqs)} requests')
    order = [r['case_id'] for r in reqs if not (T(r['requested_at']) <= T(r['reported_at']) <= T(r['audit_at']))]
    add('inputs', 'requested <= reported <= audit', not order, f'{len(order)} out-of-order requests', warn_only=True)
    add('inputs', 'user ids unique', len({u['user_id'] for u in users}) == len(users), f'{len(users)} users')
    dup_email = [e for e, n in Counter(u['email'].lower() for u in users).items() if n > 1]
    add('inputs', 'current emails unique', not dup_email, f'duplicates: {dup_email or "none"}')
    bad_hash = [u['user_id'] for u in users if not re.fullmatch(r'[0-9a-f]{64}', u['email_hash'])]
    add('inputs', 'email hashes are SHA-256 hex', not bad_hash, f'malformed: {len(bad_hash)}')
    uids = {u['user_id'] for u in users}
    orphan = [a['audit_id'] for a in audit if a['user_id'] not in uids]
    add('inputs', 'identity history references known users', not orphan, f'{len(audit)} changes, orphans: {len(orphan)}')
    unresolved = []
    known = {u['email'].lower() for u in users} | {a['old_value'].lower() for a in audit if a['field_name'] == 'email'}
    unresolved = [r['case_id'] for r in reqs if r['email'].lower() not in known]
    add('inputs', 'every request email resolves to a user', not unresolved, f'unresolved: {unresolved or "none"}')
    bad_rid = [a['activity_id'] for a in acts if not RID_RE.fullmatch(a['resource_id'])]
    add('inputs', 'activity resource ids well-formed', not bad_rid, f'{len(acts)} events, malformed: {len(bad_rid)}')
    claim_share = sum(a['reported_result'] == 'SUCCESS' for a in acts) / len(acts)
    add('inputs', 'activity results are claims (informational)', True, f'{claim_share:.0%} report SUCCESS; never used as proof')

    # ---- parsing
    per_file = Counter(o.eid for o in obs if o.rid != '*')
    empty = [f['file_id'] for f in files if per_file[f['file_id']] == 0]
    add('parsing', 'every evidence file yields observations', not empty, f'{len(per_file)}/{len(files)} files, empty: {empty or "none"}',
        warn_only=True)
    no_sys = [o.rid for o in obs if o.rid != '*' and not o.sys]
    add('parsing', 'every observation maps to a system', not no_sys, f'{sum(per_file.values())} observations, unmapped: {len(no_sys)}')
    clash = Counter()
    seen = {}
    for o in obs:
        if o.rid == '*' or o.exists is None or o.replica:
            continue
        k = (o.eid, o.rid, o.t[:19])
        if k in seen and seen[k] != o.exists:
            clash[k] += 1
        seen[k] = o.exists
    add('parsing', 'no present/absent contradiction within one snapshot', not clash, f'{len(clash)} contradictions')
    future = [o.eid for o in obs if o.rid != '*' and T(o.t[:19]) > T(o.cap) and o.src.startswith('log')]
    add('parsing', 'log lines are not later than their file capture', not future, f'{len(future)} later lines', warn_only=True)

    # ---- outputs
    out_path = os.path.join(ROOT, 'output.csv')
    if os.path.exists(out_path):
        res = list(csv.DictReader(open(out_path, encoding='utf-8')))
        add('output', 'one row per request', len(res) == len(reqs) and {r['case_id'] for r in res} == {r['case_id'] for r in reqs},
            f'{len(res)} rows')
        cap = {f['file_id']: f['captured_at'] for f in files}
        audit_at = {r['case_id']: r['audit_at'] for r in reqs}
        late, uncited = 0, 0
        for r in res:
            for s in json.loads(r['steps_json']):
                if s['evidence_id'] in cap and T(cap[s['evidence_id']]) > T(audit_at[r['case_id']]):
                    late += 1
                if s['phase'] == 'FINDING' and not s['evidence_id']:
                    uncited += 1
        add('output', 'no citation captured after audit_at', not late, f'{late} late citations')
        add('output', 'every finding cites evidence', not uncited, f'{uncited} uncited findings')
    return out


def main():
    res = checks()
    lines = ['# Data quality report', '', 'Generated by `python src/quality.py`.', '',
             '| Stage | Check | Result | Detail |', '|---|---|---|---|']
    lines += [f'| {g} | {n} | {"✅" if s == "PASS" else "⚠️" if s == "WARN" else "❌"} {s} | {d} |' for g, n, s, d in res]
    c = Counter(s for _, _, s, _ in res)
    lines += ['', f'**{c["PASS"]} pass · {c["WARN"]} warn · {c["FAIL"]} fail**', '']
    open(os.path.join(ROOT, 'docs', 'data_quality.md'), 'w', encoding='utf-8').write('\n'.join(lines))
    print('\n'.join(lines))
    return c['FAIL'] == 0


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
