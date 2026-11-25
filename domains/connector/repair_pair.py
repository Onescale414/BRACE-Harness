"""Optional fixed-order repair previews with explicit durable grants."""
import copy
import json
from pathlib import Path
import secrets
import sqlite3
import time

import pair_check as check
import pair_policy as policy
import pair_support as support

PROFILE = support.PROFILE
MAX_SECONDS = 60


class Refused(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def read_case(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(check.MAX_CASE_BYTES + 1)
    require(0 < len(raw) <= check.MAX_CASE_BYTES, 'case-byte-limit')
    case = support.strict_json(raw.decode('utf-8'))
    check.validate(case)
    return case


def validate_receipt(receipt, case, proposal, number):
    require(support.valid_receipt_checksum(receipt), 'receipt-checksum-mismatch')
    basic = {'status', 'selectedCandidate', 'kind', 'reason', 'retryable', 'work',
             'budget', 'caseSHA256', 'proposalSHA256', 'receiptSHA256'}
    require(receipt['caseSHA256'] == support.digest(support.canonical(case)) and
            receipt['proposalSHA256'] == support.digest(support.canonical(proposal)), 'receipt-binding-mismatch')
    require(support.canonical(receipt['budget']) == support.canonical(
            {'limit': 2, 'reserved': number, 'remaining': 2-number}), 'invalid-receipt-budget')
    work = receipt['work']
    require(type(work) is dict and set(work) == set(check.empty_work()) and
            all(type(value) is int and 0 <= value <= (2 if key == 'sourceContractValidations' else 1)
                for key, value in work.items()) and work['repairChecks'] == work['inputValidations'] == 1 and
            work['selectionChecks'] == work['repairBuilds'] == 0, 'invalid-receipt-work')
    require(type(receipt['retryable']) is bool, 'invalid-receipt-retry')
    if receipt['status'] == 'checked':
        require(set(receipt) == basic | {'patch', 'proposedTarget', 'explanation'} and
                receipt['kind'] == 'checked-repair' and receipt['reason'] == 'repair-verified' and
                not receipt['retryable'] and receipt['selectedCandidate'] == proposal['candidate'] and
                support.canonical(receipt['patch']) == support.canonical(case['options'][proposal['candidate']]) and
                type(receipt['proposedTarget']) is str and 0 < len(receipt['proposedTarget'].encode('utf-8')) <= 8192 and
                type(receipt['explanation']) is str, 'invalid-checked-receipt')
        expected = check.empty_work()
        expected.update(repairChecks=1, inputValidations=1, sourceContractValidations=2,
                        patchValidations=1, scratchBuilds=1, wholeTargetAudits=1, patchHistoryChecks=1)
        require(work == expected, 'invalid-checked-work')
        return
    require(receipt['status'] == 'withheld' and receipt['selectedCandidate'] is None and
            set(receipt) in (basic, basic | {'detail'}) and
            ('detail' not in receipt or type(receipt['detail']) is str), 'invalid-withheld-receipt')
    kind, reason = receipt['kind'], receipt['reason']
    if kind == 'proposal-rejected':
        require(reason in ('patch-invalid', 'target-mismatch', 'patch-history-mismatch') and
                receipt['retryable'] is True, 'invalid-proposal-rejection')
        expected = check.empty_work()
        expected.update(repairChecks=1, inputValidations=1, sourceContractValidations=1, patchValidations=1)
        if reason != 'patch-invalid':
            expected.update(sourceContractValidations=2, scratchBuilds=1, wholeTargetAudits=1)
        if reason == 'patch-history-mismatch':
            expected['patchHistoryChecks'] = 1
        require(work == expected, 'invalid-rejection-work')
    elif kind == 'inadmissible-input':
        require(reason in ('input-invalid', 'source-or-target-inadmissible') and not receipt['retryable'] and
                work['sourceContractValidations'] <= 1 and all(work[key] == 0 for key in
                    ('patchValidations', 'scratchBuilds', 'wholeTargetAudits', 'patchHistoryChecks')),
                'invalid-input-refusal')
    else:
        require(kind == 'operational-refusal' and reason == 'checker-error-charge-retained' and
                not receipt['retryable'], 'invalid-operational-refusal')


def read_state(store, case):
    """One read-only snapshot; no cached receipt is treated as a new check."""
    connection = sqlite3.connect(Path(store.path).as_uri() + '?mode=ro', uri=True, timeout=5,
                                 isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('BEGIN')
        grants = [dict(row) for row in connection.execute('SELECT * FROM grant_record LIMIT 2')]
        rows = [dict(row) for row in connection.execute('SELECT * FROM attempts LIMIT 3')]
    finally:
        connection.close()
    require(len(grants) == 1 and grants[0]['singleton'] == 1 and grants[0]['check_limit'] == 2,
            'invalid-grant')
    grant = grants[0]
    manifest = support.strict_json(grant['manifest'])
    require(support.ledger.validate_manifest(manifest) == grant['manifest'] and
            support.digest(grant['manifest'].encode('ascii')) == grant['digest'], 'grant-binding-mismatch')
    require(support.canonical(manifest['auditRequest']) == support.canonical(support.audit_request(case)),
            'case-or-profile-binding-mismatch')
    entries = {row['request_id']: row for row in rows}
    require(len(rows) == len(entries) <= 2 and set(entries) in (set(), {'attempt-1'}, {'attempt-1', 'attempt-2'}),
            'invalid-attempt-history')
    completed = []
    summaries = []
    work = check.empty_work()
    for number in range(1, len(entries) + 1):
        request_id, proposal = 'attempt-' + str(number), {'candidate': 'a' if number == 1 else 'b'}
        entry = entries[request_id]
        require(entry['cost'] == 1 and entry['fingerprint'] == check.fingerprint(case, proposal),
                'attempt-binding-mismatch')
        summary = {'requestId': request_id, 'proposal': proposal, 'state': entry['state']}
        if entry['state'] == 'pending':
            require(entry['response'] is entry['http_status'] is None, 'invalid-pending-attempt')
        else:
            require(entry['state'] == 'completed' and entry['http_status'] == 200, 'invalid-attempt-state')
            receipt = support.strict_json(entry['response'])
            validate_receipt(receipt, case, proposal, number)
            completed.append(receipt)
            for key, value in receipt['work'].items():
                work[key] += value
            summary.update(status=receipt['status'], reason=receipt['reason'],
                           retryable=receipt['retryable'], work=copy.deepcopy(receipt['work']))
        summaries.append(summary)
    if len(entries) == 2:
        first = entries['attempt-1']
        require(first['state'] == 'completed' and completed and completed[0]['kind'] == 'proposal-rejected'
                and completed[0]['retryable'], 'invalid-second-attempt')
    budget = {'limit': 2, 'reserved': len(entries), 'remaining': 2-len(entries),
              'attempts': len(entries), 'completed': len(completed), 'pending': len(entries)-len(completed)}
    return {'manifest': manifest, 'entries': entries, 'receipts': completed,
            'attempts': summaries, 'budget': budget, 'work': work}


def run_file(case_path, ledger_path, new_grant=False):
    """Provision only when explicit; resume or return cached bound receipts."""
    started = time.monotonic()
    deadline = started + MAX_SECONDS
    state, store, case, final = None, None, None, None
    work_log = []
    result = {'profile': PROFILE, 'previewOnly': True, 'modelCalls': 0, 'decision': 'withhold',
              'status': 'withheld', 'reason': 'profile-unavailable', 'resumed': not new_grant,
              'cached': False, 'budget': None, 'work': check.empty_work(),
              'invocationWork': check.empty_work(), 'checksThisInvocation': 0, 'attempts': []}
    try:
        require(type(new_grant) is bool, 'invalid-grant-mode')
        check.verify_pins()
        case = read_case(case_path)
        result['caseSHA256'] = support.digest(support.canonical(case))
        result['runtimeSHA256'] = support.runtime_sha256()
        require(time.monotonic() < deadline, 'deadline')
        if new_grant:
            require(not Path(ledger_path).exists(), 'grant-already-exists')
            store = check.create(ledger_path, secrets.token_hex(16), 'Fixed-order connector repair preview.', case)
        else:
            require(Path(ledger_path).is_file(), 'grant-unavailable')
            store = support.Ledger(ledger_path)
        state = read_state(store, case)
        require(state['budget']['pending'] == 0, 'pending-check')
        if not state['entries']:
            require(time.monotonic() < deadline, 'deadline')
            check.admit(store, case, {'candidate': 'a'}, 'attempt-1', work_log=work_log)
            state = read_state(store, case)
            require(state['budget']['pending'] == 0, 'pending-check')
            require('attempt-1' in state['entries'], 'admission-unavailable')
        # A completed second receipt is terminal. Do not re-run the policy or
        # try the already-spent first/second admission during a later reopening.
        if len(state['entries']) == 2:
            final = state['receipts'][-1]
        else:
            first = state['receipts'][0]
            if first['status'] == 'checked' or not first['retryable']:
                final = first
            else:
                require(time.monotonic() < deadline, 'deadline')
                decision = policy.choose(store, case, {'candidate': 'a'}, first)
                require(decision['proposal'] == {'candidate': 'b'}, 'continuation-unavailable')
                require(time.monotonic() < deadline, 'deadline')
                check.admit(store, case, decision['proposal'], 'attempt-2', work_log=work_log)
                state = read_state(store, case)
                require(state['budget']['pending'] == 0, 'pending-check')
                require(len(state['entries']) == 2, 'continuation-unavailable')
                final = state['receipts'][-1]
        result.update(status=final['status'], reason=final['reason'], cached=not work_log)
        if final['status'] == 'checked':
            result.update(decision='publish', selectedCandidate=final['selectedCandidate'],
                          patch=copy.deepcopy(final['patch']), proposedTarget=final['proposedTarget'],
                          explanation=final['explanation'])
        require(support.runtime_sha256() == result['runtimeSHA256'], 'profile-changed-during-call')
    except Refused as exc:
        result['reason'] = str(exc)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, sqlite3.Error):
        result['reason'] = 'input-or-grant-unavailable'
    except Exception:
        result['reason'] = 'profile-unavailable'
    # Admission can commit its charge before the caller sees an exception.
    # Never report the pre-admission snapshot as the final durable budget.
    if store is not None and case is not None:
        try:
            state = read_state(store, case)
            if final is not None:
                require(state['budget']['pending'] == 0 and state['receipts'] and
                        support.canonical(final) == support.canonical(state['receipts'][-1]),
                        'terminal-state-changed')
        except Exception:
            state = None
            if final is not None:
                final = None
                result['reason'] = 'grant-state-unavailable'
    if state is not None:
        result.update(budget=state['budget'], work=state['work'], attempts=state['attempts'])
    elif store is not None:
        result['budget'] = check.safe_snapshot(store)
    for work in work_log:
        for key, value in work.items():
            result['invocationWork'][key] += value
    result['checksThisInvocation'] = len(work_log)
    # An error after a previously checked result must not leave publish fields.
    if final is None or result['reason'] != final['reason'] or time.monotonic() >= deadline:
        if time.monotonic() >= deadline:
            result['reason'] = 'deadline'
        result.update(status='withheld', decision='withhold', cached=False)
        for key in ('selectedCandidate', 'patch', 'proposedTarget', 'explanation'):
            result.pop(key, None)
    result = json.loads(support.canonical(result))
    if time.monotonic() >= deadline:
        result.update(status='withheld', decision='withhold', reason='deadline', cached=False)
        for key in ('selectedCandidate', 'patch', 'proposedTarget', 'explanation'):
            result.pop(key, None)
    return (0 if result['status'] == 'checked' else 1), result
