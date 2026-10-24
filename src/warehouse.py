"""Load the parsed evidence and the audit results into a DuckDB warehouse.

    python src/main.py               # produces output.csv + src/evaluation/audit_trail.json
    python src/warehouse.py          # -> warehouse.duckdb, then runs the queries in sql/

Star-ish schema:
    dim_evidence_file     one row per evidence file (manifest + parser stats)
    dim_identity          current identifiers per user
    dim_identity_history  every identifier change (old -> new)
    fact_observation      one row per normalized observation (what was seen, where, when, from which file)
    fact_activity         the raw system activity stream (claims and checks)
    fact_request          deletion requests with the workflow's claimed status
    fact_verdict          audited verdict + confidence per request
    fact_step             every finding / remediation / verification step
"""
import csv
import json
import os
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, 'dataset')
sys.path.insert(0, HERE)
from ghost.evidence import load_all          # noqa: E402
from ghost.llm import vision_cache           # noqa: E402


def rows(name):
    return list(csv.DictReader(open(os.path.join(DATA, name), encoding='utf-8')))


def build(db_path=os.path.join(ROOT, 'warehouse.duckdb')):
    if os.path.exists(db_path):
        os.remove(db_path)
    con = duckdb.connect(db_path)
    obs, acts, meta = load_all(DATA, vision_cache(DATA))

    con.execute("""CREATE TABLE fact_observation (
        evidence_id VARCHAR, captured_at TIMESTAMP, observed_at TIMESTAMP, system_id VARCHAR,
        resource_id VARCHAR, record_exists BOOLEAN, status VARCHAR, category_hint VARCHAR,
        exposed_fields VARCHAR[], user_reference VARCHAR, replica_table VARCHAR, parser VARCHAR)""")
    ts = lambda s: s.replace('Z', '') if s else None
    con.executemany('INSERT INTO fact_observation VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', [
        (o.eid, ts(o.cap), ts(o.t[:19]), o.sys, o.rid, o.exists, o.status, o.rtype,
         sorted(k for k in o.pii if not k.startswith('_')), o.ref, o.replica, o.src.split(':')[0])
        for o in obs if o.rid != '*'])

    con.execute('CREATE TABLE dim_evidence_file (evidence_id VARCHAR PRIMARY KEY, file_path VARCHAR, origin VARCHAR, '
                'captured_at TIMESTAMP, file_type VARCHAR)')
    con.executemany('INSERT INTO dim_evidence_file VALUES (?,?,?,?,?)', [
        (f['file_id'], f['file_path'], f['origin'], ts(f['captured_at']), f['file_path'].split('/')[1])
        for f in meta.values()])

    con.execute('CREATE TABLE fact_activity (activity_id VARCHAR PRIMARY KEY, event_time TIMESTAMP, event_type VARCHAR, '
                'source_system VARCHAR, target_system VARCHAR, resource_id VARCHAR, reported_result VARCHAR, details VARCHAR)')
    con.executemany('INSERT INTO fact_activity VALUES (?,?,?,?,?,?,?,?)', [
        (a['activity_id'], ts(a['event_time']), a['event_type'], a['source_system'], a['target_system'],
         a['resource_id'], a['reported_result'], a['details']) for a in acts])

    con.execute('CREATE TABLE dim_identity (user_id VARCHAR PRIMARY KEY, email VARCHAR, phone VARCHAR, '
                'email_hash VARCHAR, updated_at TIMESTAMP)')
    con.executemany('INSERT INTO dim_identity VALUES (?,?,?,?,?)', [
        (u['user_id'], u['email'], u['phone'], u['email_hash'], ts(u['updated_at'])) for u in rows('user_identities.csv')])
    con.execute('CREATE TABLE dim_identity_history (audit_id VARCHAR PRIMARY KEY, user_id VARCHAR, event_time TIMESTAMP, '
                'field_name VARCHAR, old_value VARCHAR, new_value VARCHAR)')
    con.executemany('INSERT INTO dim_identity_history VALUES (?,?,?,?,?,?)', [
        (a['audit_id'], a['user_id'], ts(a['event_time']), a['field_name'], a['old_value'], a['new_value'])
        for a in rows('user_audit_log.csv')])

    con.execute('CREATE TABLE fact_request (case_id VARCHAR PRIMARY KEY, email VARCHAR, requested_at TIMESTAMP, '
                'reported_status VARCHAR, reported_at TIMESTAMP, audit_at TIMESTAMP, request_text VARCHAR)')
    con.executemany('INSERT INTO fact_request VALUES (?,?,?,?,?,?,?)', [
        (r['case_id'], r['email'], ts(r['requested_at']), r['reported_status'], ts(r['reported_at']),
         ts(r['audit_at']), r['request_text']) for r in rows('deletion_requests.csv')])

    trail_path = os.path.join(HERE, 'evaluation', 'audit_trail.json')
    if not os.path.exists(trail_path):
        sys.exit('run `python src/main.py` first')
    trail = json.load(open(trail_path, encoding='utf-8'))
    con.execute('CREATE TABLE fact_verdict (case_id VARCHAR PRIMARY KEY, user_id VARCHAR, deletion_status VARCHAR, '
                'confidence VARCHAR, n_steps INTEGER, notes VARCHAR[])')
    con.executemany('INSERT INTO fact_verdict VALUES (?,?,?,?,?,?)', [
        (cid, t['case'].get('uid'), t['status'], t['confidence'], len(t['steps']), t['notes']) for cid, t in trail.items()])
    con.execute('CREATE TABLE fact_step (case_id VARCHAR, step_no INTEGER, phase VARCHAR, system_id VARCHAR, '
                'resource_id VARCHAR, operation VARCHAR, state VARCHAR, evidence_id VARCHAR)')
    con.executemany('INSERT INTO fact_step VALUES (?,?,?,?,?,?,?,?)', [
        (cid, s['step_no'], s['phase'], s['system_id'], s['resource_id'], s['operation'], s['state'], s['evidence_id'] or None)
        for cid, t in trail.items() for s in t['steps']])
    con.close()
    return db_path


def run_queries(db_path, sql_dir=os.path.join(ROOT, 'sql')):
    con = duckdb.connect(db_path, read_only=True)
    out = []
    for name in sorted(os.listdir(sql_dir)):
        if not name.endswith('.sql'):
            continue
        sql = open(os.path.join(sql_dir, name), encoding='utf-8').read()
        title = sql.splitlines()[0].lstrip('- ').strip()
        res = con.execute(sql)
        cols = [d[0] for d in res.description]
        data = res.fetchall()
        out.append(f'### {title}\n\n`sql/{name}`\n\n| ' + ' | '.join(cols) + ' |\n|' + '---|' * len(cols) + '\n' +
                   '\n'.join('| ' + ' | '.join('' if v is None else str(v) for v in r) + ' |' for r in data[:15]))
    con.close()
    return '\n\n'.join(out)


if __name__ == '__main__':
    path = build()
    report = run_queries(path)
    open(os.path.join(ROOT, 'docs', 'warehouse_insights.md'), 'w', encoding='utf-8').write(
        '# Warehouse insights\n\nGenerated by `python src/warehouse.py` from `warehouse.duckdb`.\n\n' + report + '\n')
    print(report)
