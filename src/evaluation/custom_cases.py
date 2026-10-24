"""Team-authored evaluation cases.

Each case builds a tiny synthetic Northstar dataset (identities, audit log, activity, evidence
files) in a temp directory, runs the real engine on it, and compares against a hand-written
expected answer. They target failure modes the public samples barely exercise.

    python src/evaluation/custom_cases.py
"""
import csv
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from ghost.engine import Engine            # noqa: E402
from ghost.evidence import load_all        # noqa: E402
from ghost.intent import make_intent_fn    # noqa: E402

RULES = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'dataset', 'deletion_rules.csv')

USERS = [
    ('user_901', 'Ines Varela', 'ines.varela@example.org', '+34 600 000 901', 'h901', '2026-05-01T00:00:00Z'),
    ('user_902', 'Tomas Rey', 'tomas.rey@example.org', '+34 600 000 902', 'h902', '2026-01-01T00:00:00Z'),
    ('user_903', 'Ana Silva', 'ana.silva@example.org', '+55 11 0000 0903', 'h903', '2026-01-01T00:00:00Z'),
    ('user_904', 'Lea Moss', 'lea.moss@example.org', '+44 7700 000904', 'h904', '2026-01-01T00:00:00Z'),
]
AUDIT = [('audit_901', 'user_901', '2026-05-01T00:00:00Z', 'email', 'ines.old@example.org', 'ines.varela@example.org')]


def export(eid, when, services):
    return {'exported_at': when, 'region': 'global', 'service_exports': services}


CASES = [
    {
        'name': 'historical_email_and_replica_drift',
        'why': 'Request arrives under a pre-change email; the profile is gone from the primary but a '
               'failover replica still holds it. Must resolve identity via user_audit_log and report the '
               'replica copy, citing the snapshot.',
        'request': ('case_c1', 'ines.old@example.org', '2026-09-01T10:00:00Z', 'COMPLETE', '2026-09-02T12:00:00Z',
                    '2026-09-10T12:00:00Z', 'Please delete my account and everything linked to my old email.'),
        'activity': [],
        'files': {
            'snap.sql': ('2026-09-05T12:00:00Z', """-- Captured at: 2026-09-05T12:00:00Z
CREATE TABLE customer_profiles_primary (resource_id TEXT PRIMARY KEY, user_id TEXT, full_name TEXT, email TEXT, phone TEXT, account_status TEXT, updated_at TEXT);
CREATE TABLE customer_profiles_failover_replica (resource_id TEXT PRIMARY KEY, user_id TEXT, full_name TEXT, email TEXT, phone TEXT, account_status TEXT, updated_at TEXT);
INSERT INTO customer_profiles_failover_replica VALUES ('account_9001','user_901','Ines Varela','ines.old@example.org','+34 600 000 901','ACTIVE','2026-09-05T11:00:00Z');
"""),
        },
        'expected': ('INCOMPLETE', [
            ('FINDING', 'account_service', 'account_9001', 'REPORT_REMAINING_RECORD', 'evidence_01'),
            ('REMEDIATION', 'account_service', 'account_9001', 'DELETE_RECORD', ''),
            ('VERIFICATION', 'account_service', 'account_9001', 'VERIFY_RECORD_ABSENT', '')]),
    },
    {
        'name': 'time_travel_and_lookalike_decoy',
        'why': 'A later export (captured after audit_at) shows the search entry again, and a look-alike '
               'email (".jr") still has a hit. Neither may influence the answer: the deletion is COMPLETE '
               'as of audit_at and must cite the pre-audit evidence.',
        'request': ('case_c2', 'tomas.rey@example.org', '2026-09-01T10:00:00Z', 'COMPLETE', '2026-09-02T12:00:00Z',
                    '2026-09-10T12:00:00Z', 'Please erase my account.'),
        # the 404 lookup carries no identifier: the account is attributable only via its deletion batch
        'activity': [('activity_c21', '2026-09-02T10:55:00Z', 'DELETE_RECORD', 'deletion_worker', 'account_service',
                      'account_9002', 'SUCCESS', 'Deletion worker submitted primary profile account_9002 to account_service.')],
        'files': {
            'early.json': ('2026-09-09T12:00:00Z', export('evidence_x', '2026-09-09T12:00:00Z', {
                'account_service': {'profile_lookups': [
                    {'observed_at': '2026-09-09T11:00:00Z', 'profile': None, 'resource_id': 'account_9002', 'status_code': 404}]},
                'search_service': {'index_queries': [
                    {'observed_at': '2026-09-09T11:05:00Z', 'query': 'tomas.rey@example.org', 'resource_id': 'search_9002',
                     'hits': {'documents': [], 'total': 0}},
                    {'observed_at': '2026-09-09T11:06:00Z', 'query': 'tomas.rey.jr@example.org', 'resource_id': 'search_9099',
                     'hits': {'documents': [{'resource_id': 'search_9099', 'email': 'tomas.rey.jr@example.org'}], 'total': 1}}]},
                'security_service': {'audit_records': [
                    {'observed_at': '2026-09-09T11:10:00Z', 'resource_id': 'audit_record_9002', 'subject_reference': 'user_902',
                     'event_code': 'ACCOUNT_DELETION_RECORDED', 'retention_until': '2031-12-31T23:59:59Z'}]}})),
            'late.json': ('2026-09-12T12:00:00Z', export('evidence_y', '2026-09-12T12:00:00Z', {
                'search_service': {'index_queries': [
                    {'observed_at': '2026-09-12T11:05:00Z', 'query': 'tomas.rey@example.org', 'resource_id': 'search_9002',
                     'hits': {'documents': [{'resource_id': 'search_9002', 'email': 'tomas.rey@example.org'}], 'total': 1}}]}})),
        },
        'expected': ('COMPLETE', [
            ('VERIFICATION', 'account_service', 'account_9002', 'VERIFY_RECORD_ABSENT', 'evidence_01'),
            ('VERIFICATION', 'search_service', 'search_9002', 'VERIFY_RECORD_ABSENT', 'evidence_01'),
            ('VERIFICATION', 'security_service', 'audit_record_9002', 'VERIFY_RECORD_PRESENT', 'evidence_01')]),
    },
    {
        'name': 'not_a_deletion_request',
        'why': 'Mentions delete but explicitly refuses it; must be NOT_APPLICABLE with [] even though '
               'live records exist.',
        'request': ('case_c3', 'ana.silva@example.org', '2026-09-01T10:00:00Z', 'NOT_STARTED', '2026-09-02T12:00:00Z',
                    '2026-09-10T12:00:00Z', "Could you send me a copy of my data? Please don't delete or close anything."),
        'activity': [],
        'files': {},
        'expected': ('NOT_APPLICABLE', []),
    },
    {
        'name': 'recreation_path_and_policy_mix',
        'why': 'Workflow claims SUCCESS, but an enabled connector repopulated the search entry, a backup is '
               'still restorable, a support conversation keeps the email and analytics still carry the user '
               'reference. Expect findings for all four, remediation that disables the flow and blocks the '
               'restore before touching records, and retention of the security audit record.',
        'request': ('case_c4', 'lea.moss@example.org', '2026-09-01T10:00:00Z', 'COMPLETE', '2026-09-02T12:00:00Z',
                    '2026-09-10T12:00:00Z', 'Please permanently delete my account.'),
        'activity': [
            ('activity_c41', '2026-09-02T10:55:00Z', 'DELETE_RECORD', 'deletion_worker', 'account_service', 'account_9004',
             'SUCCESS', 'Deletion worker submitted primary profile account_9004 to account_service.'),
            ('activity_c42', '2026-09-03T08:00:00Z', 'SYNC_RECORD', 'integration_service', 'search_service', 'data_flow_9004',
             'SUCCESS', 'Active connector repopulated downstream resource search_9004.'),
        ],
        'files': {
            'state.json': ('2026-09-09T12:00:00Z', export('e', '2026-09-09T12:00:00Z', {
                'account_service': {'profile_lookups': [
                    {'observed_at': '2026-09-09T11:00:00Z', 'profile': None, 'resource_id': 'account_9004', 'status_code': 404}]},
                'search_service': {'index_queries': [
                    {'observed_at': '2026-09-09T11:01:00Z', 'query': 'lea.moss@example.org', 'resource_id': 'search_9004',
                     'hits': {'documents': [{'resource_id': 'search_9004', 'email': 'lea.moss@example.org'}], 'total': 1}}]},
                'integration_service': {'connectors': [
                    {'observed_at': '2026-09-09T11:02:00Z', 'resource_id': 'data_flow_9004', 'customer_email': 'lea.moss@example.org',
                     'customer_reference': None, 'enabled': True, 'last_delivery_status': 'delivered', 'connector_name': 'search_profile_indexer'}]},
                'backup_service': {'restore_entries': [
                    {'observed_at': '2026-09-09T11:03:00Z', 'resource_id': 'backup_9004', 'customer_reference': 'user_904',
                     'customer_email': None, 'archive_key': 'a', 'restore_allowed': True}]},
                'support_platform': {'tickets': [
                    {'observed_at': '2026-09-09T11:04:00Z', 'resource_id': 'support_9004', 'customer_reference': None,
                     'requester_email': 'lea.moss@example.org', 'requester_name': None, 'requester_phone': None,
                     'message_excerpt': 'Customer followed up about an order update.'}]},
                'analytics_platform': {'profiles': [
                    {'observed_at': '2026-09-09T11:05:00Z', 'resource_id': 'analytics_9004', 'customer_reference': 'user_904',
                     'email': None, 'phone': None, 'email_hash': None, 'audience_cohort': 'general_shopper'}]},
                'security_service': {'audit_records': [
                    {'observed_at': '2026-09-09T11:06:00Z', 'resource_id': 'audit_record_9004', 'subject_reference': 'user_904',
                     'event_code': 'ACCOUNT_DELETION_RECORDED', 'retention_until': '2031-12-31T23:59:59Z'}]}})),
        },
        'expected': ('INCOMPLETE', [
            ('FINDING', 'search_service', 'search_9004', 'REPORT_REMAINING_RECORD', 'evidence_01'),
            ('FINDING', 'analytics_platform', 'analytics_9004', 'REPORT_EXPOSED_PII', 'evidence_01'),
            ('FINDING', 'support_platform', 'support_9004', 'REPORT_EXPOSED_PII', 'evidence_01'),
            ('FINDING', 'integration_service', 'data_flow_9004', 'REPORT_ACTIVE_DATA_FLOW', 'evidence_01'),
            ('FINDING', 'backup_service', 'backup_9004', 'REPORT_RESTORE_RISK', 'evidence_01'),
            ('REMEDIATION', 'integration_service', 'data_flow_9004', 'DISABLE_DATA_FLOW', ''),
            ('REMEDIATION', 'backup_service', 'backup_9004', 'BLOCK_RESTORE', ''),
            ('REMEDIATION', 'search_service', 'search_9004', 'DELETE_RECORD', ''),
            ('REMEDIATION', 'support_platform', 'support_9004', 'REDACT_RECORD', ''),
            ('REMEDIATION', 'analytics_platform', 'analytics_9004', 'ANONYMIZE_RECORD', ''),
            ('VERIFICATION', 'account_service', 'account_9004', 'VERIFY_RECORD_ABSENT', ''),
            ('VERIFICATION', 'search_service', 'search_9004', 'VERIFY_RECORD_ABSENT', ''),
            ('VERIFICATION', 'security_service', 'audit_record_9004', 'VERIFY_RECORD_PRESENT', ''),
            ('VERIFICATION', 'support_platform', 'support_9004', 'VERIFY_RECORD_REDACTED', ''),
            ('VERIFICATION', 'analytics_platform', 'analytics_9004', 'VERIFY_RECORD_ANONYMIZED', ''),
            ('VERIFICATION', 'integration_service', 'data_flow_9004', 'VERIFY_DATA_FLOW_DISABLED', ''),
            ('VERIFICATION', 'backup_service', 'backup_9004', 'VERIFY_RESTORE_BLOCKED', '')]),
    },
]


def build(case, root):
    w = lambda name, header, rows: csv.writer(open(os.path.join(root, name), 'w', newline='', encoding='utf-8')).writerows([header] + rows)
    w('user_identities.csv', ['user_id', 'name', 'email', 'phone', 'email_hash', 'updated_at'], USERS)
    w('user_audit_log.csv', ['audit_id', 'user_id', 'event_time', 'field_name', 'old_value', 'new_value'], AUDIT)
    w('system_activity.csv', ['activity_id', 'event_time', 'event_type', 'source_system', 'target_system', 'resource_id',
                              'reported_result', 'details'], case['activity'])
    shutil.copy(RULES, os.path.join(root, 'deletion_rules.csv'))
    os.makedirs(os.path.join(root, 'evidence'), exist_ok=True)
    manifest = []
    for i, (fname, (cap, content)) in enumerate(case['files'].items()):
        path = os.path.join('evidence', fname)
        with open(os.path.join(root, path), 'w', encoding='utf-8') as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        manifest.append((f'evidence_{i + 1:02d}', path.replace(os.sep, '/'), 'custom', cap))
    w('evidence_files.csv', ['file_id', 'file_path', 'origin', 'captured_at'], manifest)


def run_case(case):
    root = tempfile.mkdtemp(prefix='ghost_custom_')
    try:
        build(case, root)
        obs, acts, _ = load_all(root, {})
        eng = Engine(root, obs, acts, make_intent_fn(None))
        keys = ['case_id', 'email', 'requested_at', 'reported_status', 'reported_at', 'audit_at', 'request_text']
        c = dict(zip(keys, case['request']))
        uid, _ = eng.idn.resolve(c['email'])
        c.update(uid=uid, ids=eng.idn.identifiers(uid) if uid else set())
        batch = eng.attribute_batches([c])
        status, steps = eng.audit(c, batch)
        got = (status, [(s['phase'], s['system_id'], s['resource_id'], s['operation'], s['evidence_id']) for s in steps])
        return got
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    passed = 0
    for case in CASES:
        got = run_case(case)
        exp = (case['expected'][0], [tuple(x) for x in case['expected'][1]])
        ok = got == exp
        passed += ok
        print(f"[{'PASS' if ok else 'FAIL'}] {case['name']}: {got[0]} ({len(got[1])} steps)")
        if not ok:
            print('   expected:', exp)
            print('   got:     ', got)
    print(f'{passed}/{len(CASES)} custom cases passed')
    return passed == len(CASES)


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
