"""Automated tests: parsers, identity, intent, policy, planning order, and end-to-end regression.

    python -m pytest src/tests -q
"""
import csv
import json
import os
import sys

import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(CODE)
DATA = os.path.join(REPO, 'dataset')
sys.path.insert(0, CODE)

from ghost.engine import OP_ORDER, PHASE_ORDER, Engine, Identity, T          # noqa: E402
from ghost.evidence import Obs, document_obs, parse_log_line, record_obs     # noqa: E402
from ghost.intent import rule_intent                                         # noqa: E402


def _load(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


agent_main = _load('agent_main', os.path.join(CODE, 'main.py'))
scorer = _load('scorer', os.path.join(CODE, 'evaluation', 'main.py'))
custom_cases = _load('custom_cases', os.path.join(CODE, 'evaluation', 'custom_cases.py'))

needs_data = pytest.mark.skipif(not os.path.isdir(DATA), reason='dataset/ not present')


# ---------------------------------------------------------------- log dialects
@pytest.mark.parametrize('line', [
    '2026-07-28T05:51:21Z [INFO] [account_service] [tr-1] profile_lookup_completed: resource_id="account_1" rows="0" http_status="404"',
    '2026-07-03T07:51:32Z | DEBUG | account_service | tr-1 | profile_lookup_completed | resource_id="account_1" rows="0" http_status="404"',
    '2026-03-25T08:51:54Z <14>1 node-4 account_service tr-1 - - level=INFO resource_id="account_1" event="profile_lookup_completed" rows="0" http_status="404"',
    '2026-04-19T06:51:21Z {"service":"account_service","trace_id":"tr-1","resource_id":"account_1","event":"profile_lookup_completed","rows":"0","http_status":"404"}',
    '2026-09-30T11:51:03Z requestId=tr-1 level=DEBUG function=account_service message="resource_id=\\"account_1\\" event=\\"profile_lookup_completed\\" rows=\\"0\\" http_status=\\"404\\""',
    '2026-09-15T11:51:20Z level=INFO service=account_service trace_id=tr-1 resource_id=account_1 event=profile_lookup_completed rows=0 http_status=404',
])
def test_every_log_dialect_parses_to_the_same_fields(line):
    ts, kv = parse_log_line(line)
    assert ts.startswith('2026-')
    assert kv['service'] == 'account_service'
    assert kv['trace_id'] == 'tr-1'
    assert kv['event'] == 'profile_lookup_completed'
    assert kv['resource_id'] == 'account_1' and kv['rows'] == '0'


def test_record_obs_normalises_pii_and_flags():
    o = record_obs('e', 'c', 't', None, {'resource_id': 'data_flow_1', 'customer_email': 'A@X.COM',
                                         'customer_reference': None, 'enabled': True}, 'test')
    assert o.sys == 'integration_service' and o.status == 'ACTIVE'
    assert o.pii == {'email': 'A@X.COM'} and 'a@x.com' in o.keys


def test_screenshot_rows_do_not_cross_link_lookalike_emails():
    text = ('page: Customer Search | query email:g.silva76@gmail.com\n'
            'search_428 | Gabriel Silva | g.silva76@gmail.com | user_13\n'
            'search_1874 | - | g.silva76.jr@gmail.com | -')
    obs = {o.rid: o for o in document_obs('e', 'c', 'x.png', text, {}, line_mode=True)}
    assert 'g.silva76@gmail.com' in obs['search_428'].keys
    assert 'g.silva76@gmail.com' not in obs['search_1874'].keys


def test_catalog_alias_maps_display_label_to_resource():
    obs = document_obs('e', 'c', 'statement.pdf', 'Statement NST-2026-0718-1842 for user_18',
                       {'NST-2026-0718-1842': 'export_1842'})
    assert [o.rid for o in obs] == ['export_1842'] and 'user_18' in obs[0].keys


# ---------------------------------------------------------------- intent
@pytest.mark.parametrize('text', [
    'Please permanently delete the account associated with this email address.',
    'Solicito la eliminación permanente de la cuenta asociada a este correo.',
    'Je demande la suppression définitive du compte associé à cette adresse e-mail.',
    'このメールアドレスに関連するアカウントの完全な削除を依頼します。',
    '이 이메일 주소에 연결된 계정의 영구 삭제를 요청합니다.',
    'Solicito a exclusão permanente da conta associada a este e-mail.',
    'Please inspect the systems and tell me whether my data has already been removed.',
])
def test_deletion_requests_are_recognised(text):
    assert rule_intent(text)[0] is True


@pytest.mark.parametrize('text', [
    'Please stop the promotional emails. I still need the account, so I am not asking for deletion.',
    "Could you send me a copy of the information held on my account? Please don't delete anything.",
    'Please remove me from marketing lists only.',
    'My surname is misspelled on the account. Can you correct it without removing any of my records?',
])
def test_non_deletion_requests_are_rejected(text):
    assert rule_intent(text)[0] is False


# ---------------------------------------------------------------- engine units
@needs_data
def test_historical_email_resolves_to_user():
    idn = Identity(DATA)
    old = next(a for a in idn.audit if a['field_name'] == 'email')
    uid, audit_id = idn.resolve(old['old_value'].upper())
    assert uid == old['user_id'] and audit_id == old['audit_id']
    assert old['old_value'].lower() in idn.identifiers(uid)


def test_policy_plans():
    eng = Engine.__new__(Engine)
    eng.rules = {'SEARCH_INDEX_ENTRY': 'DELETE', 'SUPPORT_MESSAGE': 'REDACT', 'ANALYTICS_PROFILE': 'ANONYMIZE',
                 'SECURITY_AUDIT_LOG': 'RETAIN', 'ACCOUNT_TOMBSTONE': 'REDACT'}
    ob = lambda **k: Obs('e', 'c', 't', None, 'r', k.pop('exists', True), **k)
    assert eng.plan_resource('search_1', ob(), 'SEARCH_INDEX_ENTRY', None)[0] == 'REPORT_REMAINING_RECORD'
    assert eng.plan_resource('search_1', ob(exists=False), 'SEARCH_INDEX_ENTRY', None) == (None, None, 'VERIFY_RECORD_ABSENT')
    assert eng.plan_resource('support_1', ob(ref='user_1'), 'SUPPORT_MESSAGE', None)[2] == 'VERIFY_RECORD_REDACTED'
    assert eng.plan_resource('support_1', ob(pii={'email': 'a@b.c'}), 'SUPPORT_MESSAGE', None)[1] == 'REDACT_RECORD'
    # analytics keyed only by user_id is still attributable -> must be anonymized
    assert eng.plan_resource('analytics_1', ob(ref='user_1'), 'ANALYTICS_PROFILE', None)[0] == 'REPORT_EXPOSED_PII'
    assert eng.plan_resource('data_flow_1', ob(status='ACTIVE'), 'DATA_FLOW', None)[1] == 'DISABLE_DATA_FLOW'
    assert eng.plan_resource('backup_1', ob(status='BLOCKED'), 'BACKUP_ARCHIVE', None) == (None, None, 'VERIFY_RESTORE_BLOCKED')
    assert eng.plan_resource('audit_record_1', ob(), 'SECURITY_AUDIT_LOG', None)[2] == 'VERIFY_RECORD_PRESENT'
    # a tombstone may keep its stable user reference
    assert eng.plan_resource('tombstone_1', ob(ref='user_1'), 'ACCOUNT_TOMBSTONE', None)[0] is None


# ---------------------------------------------------------------- end to end
@pytest.fixture(scope='module')
def sample_run(tmp_path_factory):
    out = tmp_path_factory.mktemp('run') / 'sample.csv'
    agent_main.run('sample', str(out), use_llm=False)
    return out


@needs_data
def test_sample_regression(sample_run):
    m = scorer.score(scorer.load(str(sample_run)), scorer.load(os.path.join(DATA, 'sample_output.csv')))
    assert m['status_accuracy'] == 1.0
    assert m['step_precision'] == 1.0
    assert m['step_recall'] >= 0.98


@needs_data
def test_output_contract_and_ordering(sample_run):
    for r in csv.DictReader(open(sample_run, encoding='utf-8')):
        steps = json.loads(r['steps_json'])
        assert [s['step_no'] for s in steps] == list(range(1, len(steps) + 1))
        keys = [(PHASE_ORDER[s['phase']], OP_ORDER[s['operation']], s['system_id'], s['resource_id']) for s in steps]
        assert keys == sorted(keys)
        if r['deletion_status'] == 'INCOMPLETE':
            assert all(s['evidence_id'] == '' for s in steps if s['phase'] != 'FINDING')
        if r['deletion_status'] == 'COMPLETE':
            assert all(s['phase'] == 'VERIFICATION' for s in steps)


@needs_data
def test_no_evidence_from_after_audit_is_cited(sample_run):
    files = {r['file_id']: r['captured_at'] for r in csv.DictReader(open(os.path.join(DATA, 'evidence_files.csv'), encoding='utf-8'))}
    reqs = {r['case_id']: r for r in csv.DictReader(open(os.path.join(DATA, 'sample_deletion_requests.csv'), encoding='utf-8'))}
    for r in csv.DictReader(open(sample_run, encoding='utf-8')):
        for s in json.loads(r['steps_json']):
            if s['evidence_id'] in files:
                assert T(files[s['evidence_id']]) <= T(reqs[r['case_id']]['audit_at'])


@needs_data
def test_team_authored_cases():
    for case in custom_cases.CASES:
        got = custom_cases.run_case(case)
        assert got == (case['expected'][0], [tuple(x) for x in case['expected'][1]]), case['name']
