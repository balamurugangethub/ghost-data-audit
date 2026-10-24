"""Evidence ingestion: turn every participant-visible artifact into normalized observations.

An Observation says "at time t, source eid saw resource rid in system sys in this state".
Every evidence family (SQL snapshots + replicas, JSON exports/bundles, eight log dialects,
plain-text handover, PDFs, screenshots, activity stream) is reduced to the same shape so the
reasoning engine never needs to know which format a fact came from.
"""
import csv
import glob
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field

RID_RE = re.compile(r'\b(?:account|search|support|analytics|export|data_flow|backup|audit_record|tombstone|'
                    r'legal_hold|marketing|object|cache|email_delivery|telemetry|identity)_\d+\b')

PREFIX_SYSTEM = [
    ('account_', 'account_service'), ('search_', 'search_service'), ('support_', 'support_platform'),
    ('analytics_', 'analytics_platform'), ('export_', 'export_service'), ('data_flow_', 'integration_service'),
    ('backup_', 'backup_service'), ('audit_record_', 'security_service'), ('tombstone_', 'identity_service'),
    ('legal_hold_', 'legal_service'), ('marketing_', 'marketing_platform'), ('object_', 'object_storage'),
    ('cache_', 'cache_service'), ('email_delivery_', 'email_delivery_service'), ('telemetry_', 'telemetry_service'),
]

PII_FIELDS = ('name', 'email', 'phone', 'email_hash')


def system_of(rid):
    for p, s in PREFIX_SYSTEM:
        if rid.startswith(p):
            return s
    return None


@dataclass
class Obs:
    eid: str            # file_id or activity_id
    cap: str            # when the evidence became available (file captured_at / activity time)
    t: str              # when the state was observed
    sys: str
    rid: str
    exists: object      # True / False / None (unknown)
    pii: dict = field(default_factory=dict)   # name/email/phone/email_hash -> value (non-null only)
    ref: str = None     # stable user_id reference carried by the record
    keys: set = field(default_factory=set)    # lowercase identifiers that link the record to a person
    status: str = None  # ACTIVE/DISABLED (flows), ACTIVE/BLOCKED (backups), IDENTIFIABLE/ANONYMIZED/REDACTED
    rtype: str = None   # data category when the source states/implies it
    src: str = ''       # short tag of the parser branch, for debugging
    replica: str = None # replica table name when the row came from a non-primary copy


def _norm(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        if v.lower() in ('', 'null', 'none', '—', '-', 'no direct identifier'):
            return None
    return v


def _boolish(v):
    v = _norm(v)
    if v is None:
        return None
    return str(v).lower() in ('1', 'true', 'yes', 'y')


def _pii_from(d, mapping):
    out = {}
    for k, std in mapping.items():
        v = _norm(d.get(k))
        if v is not None:
            out[std] = v
    return out


# Field aliases seen across every record family.
FIELD_MAP = {
    'full_name': 'name', 'name': 'name', 'display_name': 'name', 'requester_name': 'name',
    'email': 'email', 'requester_email': 'email', 'owner_email': 'email', 'customer_email': 'email',
    'phone': 'phone', 'requester_phone': 'phone', 'owner_phone': 'phone',
    'email_hash': 'email_hash',
}
REF_KEYS = ('customer_reference', 'user_id', 'subject_reference', 'subject_ref')


def _ref_of(d):
    for k in REF_KEYS:
        v = _norm(d.get(k))
        if isinstance(v, str) and re.fullmatch(r'user_\d+', v):
            return v
    return None


def _keys_of(*vals):
    ks = set()
    for v in vals:
        v = _norm(v)
        if isinstance(v, str):
            ks.add(v.lower())
    return ks


def record_obs(eid, cap, t, sys, rec, src, replica=None, collection=''):
    """Generic structured record (JSON / SQL row) -> Obs."""
    rid = rec.get('resource_id')
    sys = sys or system_of(rid)
    pii = _pii_from(rec, FIELD_MAP)
    doc = rec.get('document')
    if isinstance(doc, dict):
        pii.update(_pii_from(doc, FIELD_MAP))
    ref = _ref_of(rec) or (_ref_of(doc) if isinstance(doc, dict) else None)
    o = Obs(eid, cap, t, sys, rid, True, pii, ref, src=src, replica=replica)
    sel = _norm(rec.get('subject_selector'))
    subj = _norm(rec.get('subject_reference'))
    up = _norm(rec.get('uploaded_by'))
    o.keys = _keys_of(*pii.values(), ref, sel, subj, up)
    # free text can carry identifiers (support conversations)
    txt = rec.get('message_text') or rec.get('message_excerpt')
    if isinstance(txt, str):
        for e in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', txt):
            e = e.rstrip('.')
            o.pii.setdefault('email', e)
            o.keys.add(e.lower())
    if 'enabled' in rec:
        o.status = 'ACTIVE' if _boolish(rec['enabled']) else 'DISABLED'
    if 'restore_allowed' in rec:
        o.status = 'ACTIVE' if _boolish(rec['restore_allowed']) else 'BLOCKED'
    if 'download_available' in rec and _boolish(rec['download_available']) is False:
        o.status = 'UNAVAILABLE'
    if sel and not pii:
        o.pii['selector'] = sel
    if up:
        o.pii['email'] = up
    if collection == 'ticket_attachments' or rec.get('storage_class') == 'ticket_attachment':
        o.rtype = 'SUPPORT_ATTACHMENT'
    elif collection in ('support_conversations', 'support_records', 'tickets'):
        o.rtype = 'SUPPORT_MESSAGE'
    if _norm(rec.get('account_status')) == 'DELETED' and sys == 'identity_service':
        o.rtype = 'ACCOUNT_TOMBSTONE'
    return o


def lookup_obs(eid, cap, rec, src):
    """'record_lookup' family: system/resource_id/record_type/result/subject."""
    rid = rec['resource_id']
    res = (rec.get('result') or '').upper()
    subj = _norm(rec.get('subject_reference') or rec.get('lookup_value'))
    exists = {'FOUND': True, 'NOT_FOUND': False}.get(res, True)
    o = Obs(eid, cap, rec.get('recorded_at') or cap, rec.get('system') or system_of(rid), rid, exists,
            src=src, rtype=rec.get('record_type'))
    if res in ('ACTIVE', 'DISABLED', 'BLOCKED', 'IDENTIFIABLE', 'ANONYMIZED', 'REDACTED'):
        o.status = res
    if subj:
        o.keys.add(subj.lower())
        if re.fullmatch(r'user_\d+', subj):
            o.ref = subj
        elif res in ('FOUND', 'IDENTIFIABLE', 'ACTIVE'):
            o.pii['email' if '@' in subj else 'value'] = subj
    return o


# ----------------------------------------------------------------------------- logs
KV_RE = re.compile(r'(\w+)=(?:"((?:[^"\\]|\\.)*)"|(\S+))')
LOOKUP_KEYS = ('lookup_key', 'match_key', 'subject_key', 'subject_ref', 'owner_key', 'scan_key',
               'correlation_key', 'subject_reference')


def parse_log_line(line):
    ts = line[:20]
    body = line[20:].strip()
    kv = {}
    j = body.find('{')
    if j >= 0 and body.endswith('}'):
        try:
            kv = {k: str(v) for k, v in json.loads(body[j:]).items()}
        except ValueError:
            kv = {}
    if not kv:
        # cloud-runtime exports wrap the key=values in message="..." with escaped quotes: unwrap first
        flat = body.replace('message="', ' ').replace('\\"', '"')
        for k, q, b in KV_RE.findall(flat):
            kv[k] = q if q or b == '' else b
            if not q and b.startswith('"'):
                kv[k] = b.strip('"')
        m = re.match(r'\[(\w+)\] \[([\w-]+)\] \[([\w-]+)\] (\w+):', body)
        if m:
            kv.setdefault('service', m.group(2)); kv.setdefault('trace_id', m.group(3)); kv.setdefault('event', m.group(4))
        m = re.match(r'\| \w+ \| ([\w-]+) \| ([\w-]+) \| (\w+) \|', body)
        if m:
            kv.setdefault('service', m.group(1)); kv.setdefault('trace_id', m.group(2)); kv.setdefault('event', m.group(3))
        m = re.match(r'<\d+>1 \S+ ([\w-]+) ([\w-]+) - -', body)
        if m:
            kv.setdefault('service', m.group(1)); kv.setdefault('trace_id', m.group(2))
    kv.setdefault('service', kv.get('function') or kv.get('logger'))
    kv.setdefault('trace_id', kv.get('requestId'))
    return ts, kv


def log_file_obs(eid, cap, path):
    out = []
    lines = [l.rstrip('\n') for l in open(path, encoding='utf-8') if len(l) > 20 and l[:4].isdigit()]
    parsed = [parse_log_line(l) for l in lines]
    trace_keys = {}
    for ts, kv in parsed:
        tid = kv.get('trace_id')
        for k in LOOKUP_KEYS:
            v = _norm(kv.get(k))
            if v and tid and not RID_RE.fullmatch(v):
                trace_keys.setdefault(tid, set()).add(v.lower())
    for ts, kv in parsed:
        ev = kv.get('event', '')
        rid = _norm(kv.get('resource_id'))
        if ev == 'record_lookup':
            out.append(lookup_obs(eid, cap, dict(kv, recorded_at=ts), 'log:record_lookup'))
            continue
        if not rid or not RID_RE.fullmatch(rid):
            continue
        sys = system_of(rid)
        o = Obs(eid, cap, ts, sys, rid, None, src='log:' + ev)
        o.keys = set(trace_keys.get(kv.get('trace_id'), set()))
        for k in LOOKUP_KEYS:
            v = _norm(kv.get(k))
            if v and not RID_RE.fullmatch(v):
                o.keys.add(v.lower())
        o.pii = _pii_from(kv, FIELD_MAP)
        o.ref = _ref_of(kv)
        o.keys |= _keys_of(*o.pii.values(), o.ref)
        rows = kv.get('rows')
        if ev in ('profile_lookup_completed', 'contact_query_completed', 'audit_record_read_completed',
                  'contact_lookup_completed'):
            o.exists = (rows not in ('0', None)) and kv.get('http_status', '200') != '404'
            if ev == 'contact_lookup_completed':
                o.rtype = 'SECONDARY_IDENTIFIER'
        elif ev == 'index_query_completed':
            o.exists = kv.get('result') == 'hit' and kv.get('total_hits', '1') != '0'
        elif ev in ('analytics_profile_read_completed', 'analytics_profile_read'):
            o.exists = True
            di = kv.get('direct_identifiers')
            o.status = 'IDENTIFIABLE' if (o.pii or o.ref or (di and di != '0')) else 'ANONYMIZED'
        elif ev == 'analytics_identity_scan':
            o.exists = True; o.status = 'IDENTIFIABLE'
            o.pii['email' if '@' in kv.get('matched_value', '') else 'value'] = kv.get('matched_value')
            o.keys.add(kv.get('matched_value', '').lower())
        elif ev == 'message_pii_scan':
            o.exists = True; o.status = 'IDENTIFIABLE'; o.rtype = 'SUPPORT_MESSAGE'
            o.pii['email' if '@' in kv.get('matched_value', '') else 'phone'] = kv.get('matched_value')
            o.keys.add(kv.get('matched_value', '').lower())
        elif ev == 'attachment_pii_scan':
            o.exists = True; o.status = 'IDENTIFIABLE'; o.rtype = 'SUPPORT_ATTACHMENT'
            o.pii['email' if '@' in kv.get('matched_value', '') else 'phone'] = kv.get('matched_value')
            o.keys.add(kv.get('matched_value', '').lower())
        elif ev == 'message_read':
            o.exists = True; o.rtype = 'SUPPORT_MESSAGE'
            txt = kv.get('message_text', '')
            o.status = 'REDACTED' if 'REDACTED' in txt else 'IDENTIFIABLE'
        elif ev == 'support_ticket_read_completed':
            o.exists = True; o.rtype = 'SUPPORT_MESSAGE'
            o.status = 'IDENTIFIABLE' if o.pii else 'REDACTED'
        elif ev in ('export_metadata_read_completed', 'export_download_check_completed'):
            o.exists = True
            if _boolish(kv.get('available')) is False:
                o.status = 'UNAVAILABLE'
        elif ev in ('connector_config_read_completed', 'connector_config_loaded', 'connector_heartbeat'):
            o.exists = True
            o.status = 'ACTIVE' if _boolish(kv.get('enabled')) else 'DISABLED'
        elif ev == 'restore_policy_read_completed':
            o.exists = _boolish(kv.get('archive_present')) is not False
            o.status = 'ACTIVE' if _boolish(kv.get('restore_allowed')) else 'BLOCKED'
        elif ev == 'restore_authorization_completed':
            o.exists = True
            o.status = 'BLOCKED' if kv.get('decision') == 'deny' else 'ACTIVE'
        elif ev == 'restore_candidate_evaluated':
            o.exists = True
            o.status = 'ACTIVE' if (_boolish(kv.get('eligible')) and not _boolish(kv.get('deletion_block'))) else 'BLOCKED'
        elif ev == 'deletion_marker_check':
            o.exists = _boolish(kv.get('marker_found')) is False
        elif ev.endswith('_completed') or ev.endswith('_read'):
            o.exists = rows != '0'
        else:
            continue
        out.append(o)
    return out


# ----------------------------------------------------------------------------- SQL
def sql_obs(eid, cap, path):
    out = []
    con = sqlite3.connect(':memory:')
    con.executescript(open(path, encoding='utf-8').read())
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
    scope = {}
    if 'snapshot_scope' in tables:
        scope = dict(con.execute('select origin_system, captured_at from snapshot_scope'))
    m = re.search(r'Captured at: (\S+)', open(path, encoding='utf-8').read(400))
    cap_hdr = m.group(1) if m else cap
    for tb in tables:
        if tb == 'snapshot_scope':
            continue
        cur = con.execute(f'select * from "{tb}"')
        cols = [c[0] for c in cur.description]
        replica = None if tb.endswith('_primary') or 'replica' not in tb else tb
        for row in cur:
            rec = dict(zip(cols, row))
            if 'record_json' in rec:
                inner = json.loads(rec['record_json'])
                o = record_obs(eid, cap, rec.get('updated_at') or cap_hdr, rec.get('origin_system'), inner,
                               'sql:' + tb, replica, rec.get('collection_name', ''))
            else:
                if 'enabled' in rec:
                    rec['enabled'] = str(rec['enabled'])
                o = record_obs(eid, cap, rec.get('updated_at') or rec.get('indexed_at') or cap_hdr, None, rec,
                               'sql:' + tb, replica, tb)
                if rec.get('source_resource_id'):
                    o.keys.add(rec['source_resource_id'])
                st = _norm(rec.get('account_status'))
                if st:
                    o.pii['_account_status'] = st
            out.append(o)
        # A point-in-time table that lacks a row proves absence. Only trusted where the table is a
        # complete copy of one system: typed per-system tables, or inventory tables whose system is
        # declared in snapshot_scope. Generic multi-system customer_data_* tables prove nothing.
        sys_tb = _scope_system(tb)
        typed = 'record_json' not in cols
        if sys_tb and typed and (not scope or sys_tb in scope):
            out.append(Obs(eid, cap, scope.get(sys_tb, cap_hdr), sys_tb, '*', False,
                           src='sql-coverage:' + tb, replica=replica))
    return out


def _scope_system(tb):
    t = tb.lower()
    for key, sys in (('profile', 'account_service'), ('search', 'search_service'), ('analytics', 'analytics_platform'),
                     ('support', 'support_platform'), ('export', 'export_service'), ('connector', 'integration_service'),
                     ('backup', 'backup_service'), ('security', 'security_service'), ('audit', 'security_service')):
        if key in t:
            return sys
    return None


# ----------------------------------------------------------------------------- JSON
def json_obs(eid, cap, path):
    d = json.load(open(path, encoding='utf-8'))
    out = []
    if 'snapshots' in d:
        for s in d['snapshots']:
            store, coll = s['data_store'], s['collection']
            for r in s['records']:
                if 'record_type' in r:
                    out.append(lookup_obs(eid, cap, r, 'bundle:' + coll))
                else:
                    out.append(record_obs(eid, cap, s['captured_at'], store, r, 'bundle:' + coll, None, coll))
            # an empty / partial collection snapshot proves absence for resources it would contain
            out.append(Obs(eid, cap, s['captured_at'], store, '*', False, src='bundle-coverage:' + coll))
    elif 'service_exports' in d:
        for sys, colls in d['service_exports'].items():
            for coll, recs in colls.items():
                for r in recs:
                    if not r.get('resource_id'):
                        continue
                    t = r.get('observed_at') or d['exported_at']
                    if coll == 'profile_lookups':
                        prof = r.get('profile')
                        o = record_obs(eid, cap, t, sys, dict(prof or {}, resource_id=r['resource_id']), 'export:' + coll)
                        o.exists = r.get('status_code') == 200 and prof is not None
                    elif coll == 'index_queries':
                        docs = r['hits']['documents']
                        if docs:
                            o = record_obs(eid, cap, t, sys, docs[0], 'export:' + coll)
                        else:
                            o = Obs(eid, cap, t, sys, r['resource_id'], False, src='export:' + coll)
                        o.keys.add(r.get('query', '').lower())
                    else:
                        o = record_obs(eid, cap, t, sys, r, 'export:' + coll, None, coll)
                    out.append(o)
    elif 'records' in d:
        coll = d.get('collection', '')
        for r in d['records']:
            if 'record_type' in r:
                out.append(lookup_obs(eid, cap, r, 'records'))
            else:
                out.append(record_obs(eid, cap, d.get('captured_at') or cap, None, r, 'records:' + coll, None, coll))
    return out


def text_obs(eid, cap, path):
    out = []
    for l in open(path, encoding='utf-8'):
        p = [x.strip() for x in l.strip().lstrip('- ').split('|')]
        if len(p) == 6 and RID_RE.fullmatch(p[2]):
            out.append(lookup_obs(eid, cap, dict(recorded_at=p[0], system=p[1], resource_id=p[2], record_type=p[3],
                                                  result=p[4], subject_reference=p[5]), 'handover'))
    return out


# ----------------------------------------------------------------------------- PDFs & images
def pdf_text(path):
    try:
        from pypdf import PdfReader
        return '\n'.join(p.extract_text() or '' for p in PdfReader(path).pages)
    except Exception:
        return ''


def document_obs(eid, cap, path, text, aliases=None, line_mode=False):
    """Business documents and screenshots -> observations of the records they display.

    PDFs describe one subject, so every identifier in the document links every record it names.
    Screenshots are tables of many customers: each row links only its own identifiers (decoy rows
    with look-alike emails must not cross-link); rows without identifiers inherit the page subject.
    `aliases` maps display labels (statement numbers, file names, customer keys) to resource ids,
    learned from data-catalog link events.
    """
    aliases = aliases or {}
    out = []

    def ids_in(s):
        rids = set(RID_RE.findall(s))
        for label, rid in aliases.items():
            if re.search(r'(?<![\w.-])' + re.escape(label) + r'(?![\w-])', s):
                rids.add(rid)
        users = set(re.findall(r'\buser_\d+\b', s))
        emails = {e.lower().rstrip('.') for e in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', s)}
        phones = {p.strip() for p in re.findall(r'\+\d[\d ()-]{7,}\d', s)}
        return rids, users, emails, phones

    units = text.splitlines() if line_mode else [text]
    subj = next((l for l in units if l.lower().startswith('subject:')), '')
    s_rids, s_users, s_emails, s_phones = ids_in(subj)
    seen = {}
    for line in units:
        rids, users, emails, phones = ids_in(line)
        if not rids or line.lower().startswith(('page:', 'activity', 'history')):
            continue
        if line_mode and not (users or emails) and not line.lower().startswith('subject:'):
            users, emails, phones = s_users, s_emails, s_phones
        low = line.lower()
        for rid in rids:
            if line_mode and len(rids) > 1 and not line.lower().startswith('subject:') and rid in s_rids:
                continue
            o = Obs(eid, cap, cap, system_of(rid), rid, True, src='doc' if not line_mode else 'image',
                    keys=set(users) | emails | {p.lower() for p in phones})
            if emails:
                o.pii['email'] = sorted(emails)[0]
            if phones:
                o.pii['phone'] = sorted(phones)[0]
            if rid.startswith('support_') and 'attachment' in os.path.basename(path).lower():
                o.rtype = 'SUPPORT_ATTACHMENT'
            if rid.startswith('object_'):
                o.rtype = 'SUPPORT_ATTACHMENT'
            if rid.startswith('data_flow_'):
                o.status = 'DISABLED' if re.search(r'disabled|paused|stopped', low) else 'ACTIVE'
            if rid.startswith('backup_'):
                o.status = 'BLOCKED' if re.search(r'blocked|deny|denied|restore disabled', low) else 'ACTIVE'
            if rid.startswith('export_') and re.search(r'expired|deleted', low):
                o.exists = False
            if rid.startswith('tombstone_') or 'retained reference' in low:
                o.status = 'IDENTIFIABLE' if (emails or phones) else 'REDACTED'
                o.rtype = 'ACCOUNT_TOMBSTONE'
            if rid in seen:   # keep the richest line per resource
                if len(o.keys) <= len(seen[rid].keys):
                    continue
            seen[rid] = o
    out.extend(seen.values())
    return out


def catalog_aliases(acts):
    """Display label -> resource id, from 'Data catalog linked X (label) to ...' events."""
    out = {}
    for a in acts:
        if a['event_type'] == 'LINK_RESOURCE_IDENTITY':
            m = re.search(r'\b(\w+_\d+) \(([^)]+)\)', a['details'])
            if m and m.group(2) != m.group(1):
                out[m.group(2)] = m.group(1)
    return out


def load_all(root, vision_cache=None):
    """Return (observations, activity_rows, file_meta)."""
    files = list(csv.DictReader(open(os.path.join(root, 'evidence_files.csv'), encoding='utf-8')))
    obs = []
    meta = {}
    acts = list(csv.DictReader(open(os.path.join(root, 'system_activity.csv'), encoding='utf-8')))
    aliases = catalog_aliases(acts)
    for f in files:
        eid, cap, path = f['file_id'], f['captured_at'], os.path.join(root, f['file_path'])
        meta[eid] = f
        ext = os.path.splitext(path)[1].lower()
        if ext == '.sql':
            obs += sql_obs(eid, cap, path)
        elif ext == '.json':
            obs += json_obs(eid, cap, path)
        elif ext == '.log':
            obs += log_file_obs(eid, cap, path)
        elif ext == '.txt':
            obs += text_obs(eid, cap, path)
        elif ext == '.pdf':
            obs += document_obs(eid, cap, path, pdf_text(path), aliases)
        elif ext in ('.png', '.jpg', '.jpeg'):
            txt = (vision_cache or {}).get(f['file_path'], '')
            obs += document_obs(eid, cap, path, txt, aliases, line_mode=True)
    return obs, acts, meta
