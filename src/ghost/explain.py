"""Plain-English audit narrative for one case, built from the engine trace."""

STATE_WORDS = {True: 'still exists', False: 'is gone'}
RULE_WORDS = {
    'DELETE': 'must be deleted', 'REDACT': 'may stay, but direct identifiers must be removed',
    'ANONYMIZE': 'may stay only if it can no longer be linked to the person', 'RETAIN': 'must be kept',
    'DISABLE': 'must be switched off', 'BLOCK': 'may be kept, but restoring it must be blocked'}


def explain(case, status, steps, trace, notes, confidence):
    out = [f"{case['case_id']}  ({case['email']})",
           f"  Request : {case['request_text'][:140]}",
           f"  Claimed : {case['reported_status']} at {case['reported_at']}; audited as of {case['audit_at']}",
           f"  Verdict : {status}  (confidence: {confidence})"]
    if status == 'NOT_APPLICABLE':
        out.append('  The message does not ask for deletion, so nothing may be deleted or verified.')
        return '\n'.join(out)
    out.append(f"  Person  : {case['uid']} - identifiers checked: {case.get('n_ids', len(case.get('ids', ())))} (current + historical)")
    for t in trace or []:
        state = STATE_WORDS.get(t['exists'], 'state unknown')
        if t['status']:
            state += f" ({t['status'].lower()})"
        if t['pii']:
            state += f"; still shows {', '.join(t['pii'])}"
        line = (f"  - {t['rid']} [{t['category']}] linked via {t['linked_by'] or '?'}; as of audit it {state}"
                f" (evidence {t['evidence'] or 'none visible'}). Policy: {RULE_WORDS.get(t['rule'], t['rule'])}.")
        verdict = f" -> PROBLEM: {t['finding']}, fix with {t['remediation']}" if t['finding'] else ' -> OK'
        out.append(line + verdict)
    for n in notes:
        out.append(f'  Note    : {n}')
    out.append(f'  Plan    : {len(steps)} steps ' + ', '.join(f"{s['operation']}({s['resource_id']})" for s in steps[:6])
               + (' ...' if len(steps) > 6 else ''))
    return '\n'.join(out)
