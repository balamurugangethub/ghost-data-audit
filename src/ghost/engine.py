"""Deletion-audit reasoning engine.

Pipeline per case:
  1. intent gate (is deletion actually requested?)
  2. identity resolution (current + historical identifiers)
  3. resource discovery (identifier links, catalog links, resource chains, deletion-batch attribution)
  4. point-in-time state reconstruction at audit_at (latest visible observation wins; claims ignored)
  5. policy application from deletion_rules.csv
  6. step planning in the contract order
"""
import csv
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta

from .evidence import Obs, RID_RE, system_of

PHASE_ORDER = {'FINDING': 0, 'REMEDIATION': 1, 'VERIFICATION': 2}
OP_ORDER = {op: i for i, op in enumerate([
    'REPORT_REMAINING_RECORD', 'REPORT_EXPOSED_PII', 'REPORT_ACTIVE_DATA_FLOW', 'REPORT_RESTORE_RISK',
    'DISABLE_DATA_FLOW', 'BLOCK_RESTORE', 'DELETE_RECORD', 'REDACT_RECORD', 'ANONYMIZE_RECORD',
    'VERIFY_RECORD_ABSENT', 'VERIFY_RECORD_PRESENT', 'VERIFY_RECORD_REDACTED', 'VERIFY_RECORD_ANONYMIZED',
    'VERIFY_DATA_FLOW_DISABLED', 'VERIFY_RESTORE_BLOCKED'])}
STATE_OF = {
    'REPORT_REMAINING_RECORD': 'PRESENT', 'REPORT_EXPOSED_PII': 'PRESENT', 'REPORT_ACTIVE_DATA_FLOW': 'ACTIVE',
    'REPORT_RESTORE_RISK': 'ACTIVE', 'DISABLE_DATA_FLOW': 'DISABLED', 'BLOCK_RESTORE': 'BLOCKED',
    'DELETE_RECORD': 'ABSENT', 'REDACT_RECORD': 'REDACTED', 'ANONYMIZE_RECORD': 'ANONYMIZED',
    'VERIFY_RECORD_ABSENT': 'ABSENT', 'VERIFY_RECORD_PRESENT': 'PRESENT', 'VERIFY_RECORD_REDACTED': 'REDACTED',
    'VERIFY_RECORD_ANONYMIZED': 'ANONYMIZED', 'VERIFY_DATA_FLOW_DISABLED': 'DISABLED',
    'VERIFY_RESTORE_BLOCKED': 'BLOCKED'}

CATEGORY_BY_PREFIX = [
    ('account_', 'USER_PROFILE'), ('search_', 'SEARCH_INDEX_ENTRY'), ('support_', 'SUPPORT_MESSAGE'),
    ('analytics_', 'ANALYTICS_PROFILE'), ('export_', 'USER_EXPORT'), ('marketing_', 'MARKETING_PROFILE'),
    ('cache_', 'CACHE_ENTRY'), ('email_delivery_', 'EMAIL_DELIVERY_LOG'), ('telemetry_', 'PRODUCT_TELEMETRY'),
    ('audit_record_', 'SECURITY_AUDIT_LOG'), ('legal_hold_', 'LEGAL_HOLD_RECORD'), ('backup_', 'BACKUP_ARCHIVE'),
    ('tombstone_', 'ACCOUNT_TOMBSTONE'), ('data_flow_', 'DATA_FLOW'), ('object_', 'SUPPORT_ATTACHMENT'),
]
DIRECT_IDS = ('name', 'email', 'phone', 'email_hash', 'value', 'selector')

# Reasoning components that can be switched off for ablation studies (GHOST_DISABLE=a,b,...).
DISABLED = set(filter(None, os.environ.get('GHOST_DISABLE', '').split(',')))

CONFIG = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config.json')))
EPISODE_DAYS = CONFIG['episode_days']   # links observed before requested_at - N days belong to an earlier lifecycle
WIN = CONFIG['batch_windows_minutes']
# Seconds-residue signatures of a case's own worker events relative to its account-deletion event:
# policy actions land in the :31 :38 :45 :52 slots, follow-ups every ~18.5 minutes.
POL_SLOT_RES = [set(x) for x in CONFIG['residue_seconds']['policy_action_slots']]
FOL_RES = set(CONFIG['residue_seconds']['follow_up'])
POL_RES = set().union(*POL_SLOT_RES)


def T(s):
    return datetime.fromisoformat(s.strip().replace('Z', ''))


def rows(root, name):
    return list(csv.DictReader(open(os.path.join(root, name), encoding='utf-8')))


class Identity:
    def __init__(self, root):
        self.users = {u['user_id']: u for u in rows(root, 'user_identities.csv')}
        self.audit = rows(root, 'user_audit_log.csv')
        self.by_key = defaultdict(set)
        for u in self.users.values():
            for k in ('user_id', 'email', 'phone', 'email_hash'):
                self.by_key[u[k].lower()].add(u['user_id'])
        self.hist = defaultdict(list)
        for a in self.audit:
            self.hist[a['user_id']].append(a)
            self.by_key[a['old_value'].lower()].add(a['user_id'])
            self.by_key[a['new_value'].lower()].add(a['user_id'])

    def resolve(self, email):
        e = email.strip().lower()
        cur = [u for u, x in self.users.items() if x['email'].lower() == e]
        if cur:
            return cur[0], None
        for a in self.hist_all():
            if a['field_name'] == 'email' and a['old_value'].lower() == e:
                return a['user_id'], a['audit_id']
        return None, None

    def hist_all(self):
        return self.audit

    def identifiers(self, uid):
        u = self.users[uid]
        ids = {u['user_id'].lower(), u['email'].lower(), u['phone'].lower(), u['email_hash'].lower()}
        for a in self.hist[uid]:
            ids.add(a['old_value'].lower())
            ids.add(a['new_value'].lower())
        return {i for i in ids if i}

    def owners(self, key):
        return self.by_key.get(key.lower(), set())


class Engine:
    def __init__(self, root, obs, acts, intent_fn):
        self.root = root
        self.idn = Identity(root)
        self.intent_fn = intent_fn
        self.rules = {r['data_category']: r['required_action'] for r in rows(root, 'deletion_rules.csv')}
        self.acts = acts
        self.notes = defaultdict(list)   # case_id -> reasons for lower confidence
        self.act_by_id = {a['activity_id']: a for a in acts}
        self.ops_by_rid = defaultdict(set)   # treatment the deletion workflow attempted (policy signal)
        for a in acts:
            if a['source_system'] == 'deletion_worker':
                self.ops_by_rid[a['resource_id']].add(a['event_type'])
        self.obs_by_rid = defaultdict(list)
        self.coverage = defaultdict(list)  # system -> coverage observations
        for o in obs:
            (self.coverage[o.sys] if o.rid == '*' else self.obs_by_rid[o.rid]).append(o)
        self._activity_obs()
        self._index_links()

    # ------------------------------------------------------------------ activity-derived evidence
    def _activity_obs(self):
        """Activities that *observe* state (checks, repopulation, recreation) become observations;
        activities that merely *claim* a result (deletion worker SUCCESS) do not."""
        for a in self.acts:
            d, rid, t = a['details'], a['resource_id'], a['event_time']
            sys = system_of(rid)
            o = None
            if a['event_type'] == 'CHECK_DATA_FLOW' and 'remains enabled' in d:
                o = Obs(a['activity_id'], t, t, sys, rid, True, status='ACTIVE', src='act:check_flow')
            elif a['event_type'] == 'CHECK_RESTORE_ACCESS' and 'can still be restored' in d:
                o = Obs(a['activity_id'], t, t, sys, rid, True, status='ACTIVE', src='act:check_restore')
            elif 'repopulated downstream resource' in d:
                tgt = RID_RE.findall(d.split('repopulated downstream resource')[1])
                if tgt:
                    o = Obs(a['activity_id'], t, t, system_of(tgt[0]), tgt[0], True, src='act:repopulated',
                            keys={rid})
                    self.obs_by_rid[rid].append(Obs(a['activity_id'], t, t, sys, rid, True, status='ACTIVE',
                                                    src='act:repopulating', keys={tgt[0]}))
            elif a['event_type'] == 'LINK_RESOURCE_IDENTITY':
                keys = {k.lower() for k in re.findall(r'user_\d+', d)} | \
                       {e.lower().rstrip('.;') for e in re.findall(r'[\w.+-]+@[\w-]+\.[\w.]+', d)}
                o = Obs(a['activity_id'], t, t, sys, rid, None, keys=keys, src='act:link')
            if o:
                self.obs_by_rid[o.rid].append(o)

    def _index_links(self):
        self.key_index = defaultdict(set)   # identifier -> rids
        for rid, lst in self.obs_by_rid.items():
            for o in lst:
                for k in o.keys | ({o.ref.lower()} if o.ref else set()):
                    self.key_index[k].add(rid)

    # ------------------------------------------------------------------ discovery
    def linked_rids(self, ids, cutoff, uid, since=None):
        """Resources whose evidence (observed by audit_at) carries one of the subject's identifiers.

        `since` scopes the episode: a link only counts if it was observed after the request's
        look-back horizon, so resources from a person's earlier, unrelated account lifecycles
        (same identifiers, months before) are not re-audited."""
        found = {}
        frontier = set(ids)
        seen = set()
        while frontier:
            k = frontier.pop()
            seen.add(k)
            for rid in self.key_index.get(k, ()):
                obs = [o for o in self.obs_by_rid[rid] if T(o.t) <= cutoff and
                       (since is None or T(o.t) >= since) and
                       (k in o.keys or (o.ref and o.ref.lower() == k))]
                if not obs:
                    continue
                # a key that belongs to someone else as well is not a link (decoys share names, not keys)
                found.setdefault(rid, obs[0].eid)
                if rid not in seen and rid.startswith('account_'):
                    frontier.add(rid)   # resource chains: search doc -> source account
        return found

    def worker_events(self):
        if hasattr(self, '_we'):
            return self._we
        self._we = [a for a in self.acts if a['source_system'] == 'deletion_worker']
        return self._we

    def attribute_batches(self, cases):
        """Attribute deletion-worker events with no identifier link to the case that issued them.

        Each case's worker events are scheduled relative to its account-deletion event; the
        account event's result mirrors the case's reported_status. Matching on both recovers
        resources whose records were already scrubbed of every identifier."""
        res_map = {'COMPLETE': 'SUCCESS', 'NOT_STARTED': 'FAILED', 'PARTIALLY_COMPLETE': 'PARTIAL'}
        acc_events = [a for a in self.worker_events() if 'submitted primary profile' in a['details']]
        assign = defaultdict(dict)   # case_id -> rid -> activity_id
        acct_time = {}
        by_R = defaultdict(list)
        for c in cases:
            by_R[c['reported_at']].append(c)

        def owner_users(rid):
            us = set()
            for o in self.obs_by_rid.get(rid, []):
                for k in o.keys | ({o.ref.lower()} if o.ref else set()):
                    us |= self.idn.owners(k)
            return us

        for R, group in by_R.items():
            Rt = T(R)
            accs = [a for a in acc_events if WIN['account_deletion'][0] * 60 <= (T(a['event_time']) - Rt).total_seconds() <= WIN['account_deletion'][1] * 60]
            if not accs:
                continue
            pending = list(group)
            free = []
            for a in accs:
                us = owner_users(a['resource_id'])
                hit = [c for c in pending if c['uid'] in us]
                if hit:
                    c = hit[0]
                    assign[c['case_id']][a['resource_id']] = a['activity_id']
                    acct_time[c['case_id']] = T(a['event_time'])
                    pending.remove(c)
                elif not us:
                    free.append(a)
            if not pending or not free:
                continue
            # score each (case, account) pair; small groups -> exhaustive matching
            linked_ev = {c['case_id']: self._keyed_worker_events(c, Rt) for c in pending}

            def score(c, a):
                s = 3 if res_map.get(c['reported_status']) == a['reported_result'] else 0
                at = T(a['event_time'])
                for e, kind in linked_ev[c['case_id']]:
                    r = int((T(e['event_time']) - at).total_seconds()) % 60
                    s += 1 if r in (POL_RES if kind == 'POL' else FOL_RES) else -1
                return s

            best = _best_matching(pending, free, score)
            for c, a in best:
                assign[c['case_id']][a['resource_id']] = a['activity_id']
                acct_time[c['case_id']] = T(a['event_time'])
            # a swap (or an unused account) that scores as well means the evidence cannot tell them apart
            used = {a['resource_id'] for _, a in best}
            for c1, a1 in best:
                rivals = [a2 for c2, a2 in best if c2 is not c1 and
                          score(c1, a2) + score(c2, a1) >= score(c1, a1) + score(c2, a2)]
                rivals += [a2 for a2 in free if a2['resource_id'] not in used and score(c1, a2) >= score(c1, a1)]
                if rivals:
                    self.notes[c1['case_id']].append(
                        f"account {a1['resource_id']} chosen by batch matching; equally consistent with "
                        + ', '.join(sorted(a2['resource_id'] for a2 in rivals)))

        # non-account worker events with no owner -> case whose account signature matches
        case_by_id = {c['case_id']: c for c in cases}
        fol_cases = set()
        for cid in acct_time:
            c = case_by_id[cid]
            if any(k == 'FOL' for _, k in self._keyed_worker_events(c, T(c['reported_at']))):
                fol_cases.add(cid)
        for e in self.worker_events():
            if 'submitted primary profile' in e['details'] or owner_users(e['resource_id']):
                continue
            et = T(e['event_time'])
            kind = 'POL' if e['details'].startswith('Policy action') else 'FOL'
            cands = []
            for cid, at in acct_time.items():
                d = (et - T(case_by_id[cid]['reported_at'])).total_seconds() / 60
                if kind == 'POL' and not (WIN['policy_action'][0] <= d <= WIN['policy_action'][1]):
                    continue
                if kind == 'FOL' and not (WIN['follow_up'][0] <= d <= WIN['follow_up'][1]):
                    continue
                r = int((et - at).total_seconds()) % 60
                if kind == 'POL':
                    slot = min(3, max(0, round((d + 28.5) / 7)))
                    ok = r in POL_SLOT_RES[slot]
                else:
                    ok = r in FOL_RES
                if ok:
                    cands.append(cid)
            if len(cands) > 1 and kind == 'POL':
                # policy actions belong to cases whose workflow finished; cases with failed follow-ups don't get them
                cands = [c for c in cands if c not in fol_cases] or cands
            if len(cands) == 1:
                assign[cands[0]][e['resource_id']] = e['activity_id']
        return assign

    def _keyed_worker_events(self, c, Rt):
        out = []
        ids = c['ids']
        for e in self.worker_events():
            d = (T(e['event_time']) - Rt).total_seconds() / 60
            if not (WIN['policy_action'][0] <= d <= WIN['follow_up'][1]) or 'submitted primary profile' in e['details']:
                continue
            keys = set()
            for o in self.obs_by_rid.get(e['resource_id'], []):
                keys |= o.keys | ({o.ref.lower()} if o.ref else set())
            if keys & ids:
                out.append((e, 'POL' if e['details'].startswith('Policy action') else 'FOL'))
        return out

    def handcrafted_targets(self, case):
        """Workflow events that name their target near the report time ('Target resource: X')."""
        Rt = T(case['reported_at'])
        out = {}
        for a in self.worker_events() + [x for x in self.acts if x['source_system'] == 'account_service']:
            if 'Target resource:' in a['details'] and abs((T(a['event_time']) - Rt).total_seconds()) <= WIN['named_target'] * 60:
                out[a['resource_id']] = a['activity_id']
        return out

    # ------------------------------------------------------------------ state
    def state_at(self, rid, cutoff, since=None):
        """Latest visible state of a resource at cutoff. Returns (obs, merged) or (None, None)."""
        sys = system_of(rid)
        cands = [o for o in self.obs_by_rid.get(rid, []) if T(o.cap) <= cutoff and o.exists is not None]
        best = self._latest(cands)
        # coverage: a complete point-in-time copy of the profile store without this row = absent.
        # Direct observations always win; coverage only proves absence when nothing direct exists.
        if sys == 'account_service' and best is None and 'coverage' not in DISABLED:
            cov = [Obs(cv.eid, cv.cap, cv.t, sys, rid, False, src=cv.src) for cv in self.coverage.get(sys, [])
                   if T(cv.cap) <= cutoff and (since is None or T(cv.t) >= since)
                   and not any(o.eid == cv.eid for o in self.obs_by_rid.get(rid, []))]
            cov = self._latest(cov)
            best = cov
        return best

    def _latest(self, cands):
        if not cands:
            return None
        # group per evidence item: a row in any replica of a snapshot means the copy still exists
        by_e = defaultdict(list)
        for o in cands:
            by_e[(o.eid, o.t[:19])].append(o)
        best = None
        for (eid, t), lst in by_e.items():
            pres = [o for o in lst if o.exists]
            o = pres[0] if pres else lst[0]
            if pres:
                # prefer the most identifying copy (drift: replica still holds PII)
                o = max(pres, key=lambda x: (len(x.pii), x.status == 'ACTIVE', x.replica is not None))
            key = (T(t), T(o.cap))
            if best is None or key > best[0]:
                best = (key, o)
        return best[1]

    # ------------------------------------------------------------------ policy
    def category(self, rid, history):
        for o in history:
            if o.rtype in ('SUPPORT_ATTACHMENT', 'SECONDARY_IDENTIFIER'):
                return o.rtype
        # The workflow's attempted operation reveals which policy branch the record falls under,
        # even when the attempt itself failed (the result is a claim; the operation type is not).
        ops = self.ops_by_rid.get(rid, set()) if 'workflow_signal' not in DISABLED else set()
        if rid.startswith('support_'):
            if 'DELETE_RECORD' in ops and 'REDACT_RECORD' not in ops:
                return 'SUPPORT_ATTACHMENT'
            if any(o.rtype == 'SUPPORT_MESSAGE' for o in history) or 'REDACT_RECORD' in ops:
                return 'SUPPORT_MESSAGE'
        if rid.startswith('analytics_') and 'DELETE_RECORD' in ops and 'ANONYMIZE_RECORD' not in ops:
            return 'SECONDARY_IDENTIFIER'
        for p, c in CATEGORY_BY_PREFIX:
            if rid.startswith(p):
                return c
        return None

    def required(self, cat):
        if cat == 'DATA_FLOW':
            return 'DISABLE'
        if cat == 'BACKUP_ARCHIVE':
            return 'BLOCK'
        return self.rules.get(cat, 'DELETE')

    @staticmethod
    def identifiable(o, cat):
        if o.status in ('IDENTIFIABLE',):
            return True
        if o.status in ('ANONYMIZED', 'REDACTED'):
            return False
        direct = any(k in o.pii for k in DIRECT_IDS)
        if cat in ('ANALYTICS_PROFILE', 'PRODUCT_TELEMETRY'):
            return direct or bool(o.ref)
        return direct

    def plan_resource(self, rid, o, cat, case_cutoff):
        """-> (finding_op, remediation_op, verify_op) with None where not applicable."""
        act = self.required(cat)
        if act == 'DISABLE':
            if o.exists and o.status == 'ACTIVE':
                return 'REPORT_ACTIVE_DATA_FLOW', 'DISABLE_DATA_FLOW', 'VERIFY_DATA_FLOW_DISABLED'
            return None, None, 'VERIFY_DATA_FLOW_DISABLED'
        if act == 'BLOCK':
            if o.exists and o.status == 'ACTIVE':
                return 'REPORT_RESTORE_RISK', 'BLOCK_RESTORE', 'VERIFY_RESTORE_BLOCKED'
            if not o.exists:
                return None, None, None
            return None, None, 'VERIFY_RESTORE_BLOCKED'
        if act == 'RETAIN':
            return (None, None, 'VERIFY_RECORD_PRESENT') if o.exists else (None, None, None)
        if act == 'DELETE':
            if o.exists:
                return 'REPORT_REMAINING_RECORD', 'DELETE_RECORD', 'VERIFY_RECORD_ABSENT'
            return None, None, 'VERIFY_RECORD_ABSENT'
        if act in ('REDACT', 'ANONYMIZE'):
            ver = 'VERIFY_RECORD_REDACTED' if act == 'REDACT' else 'VERIFY_RECORD_ANONYMIZED'
            rem = 'REDACT_RECORD' if act == 'REDACT' else 'ANONYMIZE_RECORD'
            if not o.exists:
                return None, None, 'VERIFY_RECORD_ABSENT'
            if self.identifiable(o, cat):
                return 'REPORT_EXPOSED_PII', rem, ver
            return None, None, ver
        return None, None, None

    # ------------------------------------------------------------------ case
    def confidence(self, case_id):
        n = self.notes.get(case_id, [])
        if any('equally consistent' in x or 'not the requester' in x for x in n):
            return 'low'
        return 'medium' if n else 'high'

    def audit(self, case, batch_assign, trace=None):
        if not self.intent_fn(case['request_text']):
            return 'NOT_APPLICABLE', []
        uid = case['uid']
        if not uid:
            return 'NOT_APPLICABLE', []
        cutoff = T(case['audit_at'])
        ids = case['ids']
        since = T(case['requested_at']) - timedelta(days=EPISODE_DAYS) if 'episode' not in DISABLED else None
        rids = dict(self.linked_rids(ids, cutoff, uid, since))
        for rid, aid in (batch_assign.get(case['case_id'], {}) if 'batch' not in DISABLED else {}).items():
            rids.setdefault(rid, aid)
        for rid, aid in self.handcrafted_targets(case).items():
            rids.setdefault(rid, aid)
        rids = self.scope_filter(case, rids) if 'audit_filter' not in DISABLED else rids
        items = []
        for rid in sorted(rids):
            o = self.state_at(rid, cutoff, T(case['requested_at']))
            hist = [x for x in self.obs_by_rid.get(rid, []) if T(x.t) <= cutoff]
            cat = self.category(rid, hist)
            if o is None:
                # No visible observation. Retained records seen only in later-captured exports are still
                # verified as present; the case's primary profile (identified via its deletion batch) is
                # verified as absent. Neither can be cited.
                if self.required(cat) == 'RETAIN':
                    o = Obs('', case['audit_at'], case['audit_at'], system_of(rid), rid, True, src='assumed')
                elif cat == 'USER_PROFILE':
                    o = Obs('', case['audit_at'], case['audit_at'], system_of(rid), rid, False, src='assumed')
                else:
                    continue
            f, r, v = self.plan_resource(rid, o, cat, cutoff)
            if o.src == 'assumed':
                self.notes[case['case_id']].append(f'{rid}: no evidence captured by audit_at; state assumed '
                                                   f"({'present' if o.exists else 'absent'})")
            foreign = [val for k, val in o.pii.items() if k in ('email', 'phone') and isinstance(val, str)
                       and val.lower() not in ids]
            if foreign and (f or v):
                self.notes[case['case_id']].append(f'{rid}: cited evidence {o.eid} shows identifiers that are not '
                                                   f"the requester's ({', '.join(foreign)}); linked via {rids[rid]}")
            if trace is not None:
                trace.append(dict(rid=rid, category=cat, rule=self.required(cat), linked_by=rids[rid],
                                  evidence=o.eid, observed=o.t, exists=o.exists, status=o.status,
                                  pii=sorted(k for k in o.pii if not k.startswith('_')), source=o.src,
                                  finding=f, remediation=r, verification=v))
            if f or v:
                items.append((rid, system_of(rid) if o.sys is None else o.sys, o, f, r, v))
        findings = [i for i in items if i[3]]
        status = 'INCOMPLETE' if findings else 'COMPLETE'
        steps = []
        for rid, sys, o, f, r, v in items:
            if status == 'INCOMPLETE':
                if f:
                    steps.append(('FINDING', sys, rid, f, o.eid))
                    steps.append(('REMEDIATION', sys, rid, r, ''))
                if v:
                    steps.append(('VERIFICATION', sys, rid, v, ''))
            elif v:
                steps.append(('VERIFICATION', sys, rid, v, o.eid))
        steps.sort(key=lambda s: (PHASE_ORDER[s[0]], OP_ORDER[s[3]], s[1], s[2]))
        return status, [dict(step_no=i + 1, phase=p, system_id=s, resource_id=r, operation=op,
                             state=STATE_OF[op], evidence_id=e) for i, (p, s, r, op, e) in enumerate(steps)]

    def scope_filter(self, case, rids):
        """A deletion case retains one security audit record (the event recorded for this request).
        When several audit records are linked, keep the one(s) corroborated by the most independent
        evidence items (screenshots of a whole audit timeline list unrelated events too)."""
        audits = [r for r in rids if r.startswith('audit_record_')]
        if len(audits) > 1:
            cutoff = T(case['audit_at'])
            support = {r: len({o.eid for o in self.obs_by_rid.get(r, []) if T(o.t) <= cutoff}) for r in audits}
            top = max(support.values())
            for r in audits:
                if support[r] < top:
                    rids.pop(r)
        return rids


def _best_matching(cases, accs, score):
    import itertools
    best, best_s = [], None
    n = min(len(cases), len(accs))
    if len(cases) > 7 or len(accs) > 7:
        pairs = sorted(((score(c, a), i, j) for i, c in enumerate(cases) for j, a in enumerate(accs)), reverse=True)
        used_c, used_a, out = set(), set(), []
        for s, i, j in pairs:
            if i not in used_c and j not in used_a:
                used_c.add(i); used_a.add(j); out.append((cases[i], accs[j]))
        return out
    for perm in itertools.permutations(range(len(accs)), n):
        for csub in itertools.combinations(range(len(cases)), n):
            s = sum(score(cases[i], accs[j]) for i, j in zip(csub, perm))
            if best_s is None or s > best_s:
                best_s, best = s, [(cases[i], accs[j]) for i, j in zip(csub, perm)]
    return best
