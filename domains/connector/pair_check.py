"""Independently check one frozen full patch per durable check reservation.

No patch is inferred from its label, selected source ID, or expected mapping.
Application is to a scratch tree; the bound target bytes are never rewritten.
"""
import copy
import json
from pathlib import Path
import re

import pair_support as support

HERE = Path(__file__).resolve().parent
SUPPORT_SHA256 = '66618e3bf0f844ff8388f7b2e4a16b1fd2806a37ee76e8489c6dd25d8b2ddd8e'
MAX_CASE_BYTES = 160 * 1024
MAX_EDITS = 6
CASE_KEYS = {'id', 'source', 'target', 'baseSourceSHA256', 'currentSourceSHA256',
             'baseTargetSHA256', 'currentTargetSHA256', 'options'}
PROPOSAL_REASONS = frozenset(('invalid-selection-proposal', 'patch-invalid',
                              'target-mismatch', 'patch-history-mismatch'))
Ledger = support.Ledger


def verify_pins():
    if support.digest((HERE / 'pair_support.py').read_bytes()) != SUPPORT_SHA256:
        raise ValueError('SUPPORT_PIN_CHANGED')
    return support.verify_pins()


def validate(case):
    """Envelope/size checks only; candidate validity belongs to admitted checks."""
    if (type(case) is not dict or set(case) != CASE_KEYS
            or not support.ledger.valid_id(case['id'])
            or any(type(case[key]) is not str for key in ('source', 'target'))
            or type(case['options']) is not dict or set(case['options']) != {'a', 'b'}):
        raise ValueError('invalid-case-envelope')
    for key in CASE_KEYS - {'id', 'source', 'target', 'options'}:
        if type(case[key]) is not str or re.fullmatch(r'[0-9a-f]{64}', case[key]) is None:
            raise ValueError('invalid-case-envelope')
    if len(support.canonical(case)) > MAX_CASE_BYTES:
        raise ValueError('case-byte-limit')
    return case


def create(path, cycle, user_input, case):
    verify_pins()
    frozen = json.loads(support.canonical(case))
    validate(frozen)
    return support.ledger.create(path, {'cycleId': cycle, 'userInput': user_input,
                                       'auditRequest': support.audit_request(frozen)})


def empty_work():
    return dict.fromkeys(('repairChecks', 'inputValidations', 'sourceContractValidations',
                         'patchValidations', 'scratchBuilds', 'wholeTargetAudits',
                         'patchHistoryChecks', 'selectionChecks', 'repairBuilds'), 0)


def fingerprint(case, proposal):
    return support.digest(support.canonical({'case': case, 'proposal': proposal}))


def withheld(kind, reason, work, detail=None):
    result = {'status': 'withheld', 'selectedCandidate': None, 'kind': kind,
              'reason': reason, 'retryable': kind == 'proposal-rejected', 'work': work}
    if detail is not None:
        result['detail'] = detail
    return result


def safe_snapshot(store):
    try:
        return store.snapshot()
    except Exception:
        return None


def _check(case, proposal, work):
    gate, preview = support.gate, support.preview
    work['repairChecks'] += 1
    work['inputValidations'] += 1
    try:
        validate(case)
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        return withheld('inadmissible-input', 'input-invalid', work, str(exc))
    # Establish input admissibility separately, so an unsupported source or
    # structural target cannot turn into a misleading candidate-specific retry.
    try:
        oracle = gate.load_oracle()
        source = gate.bound_document(case, 'source')
        target = gate.bound_document(case, 'target')
        work['sourceContractValidations'] += 1
        expected = gate.source_contract(oracle, source)
        original = gate.parse_document(oracle, target, 'existing target')
        for row in oracle.diffs(expected, original):
            if row['path'] not in gate.SCALAR_EDITS or isinstance(row['actual'], (dict, list)):
                raise gate.Withheld('The existing target needs a structural edit at '
                                    + json.dumps(row['path']) + '.')
    except gate.Withheld as exc:
        return withheld('inadmissible-input', 'source-or-target-inadmissible', work, str(exc))
    if (type(proposal) is not dict or set(proposal) != {'candidate'}
            or type(proposal['candidate']) is not str or proposal['candidate'] not in ('a', 'b')):
        return withheld('proposal-rejected', 'invalid-selection-proposal', work)
    patch = copy.deepcopy(case['options'][proposal['candidate']])
    work['patchValidations'] += 1
    try:
        if type(patch) is not list or len(patch) > MAX_EDITS:
            raise gate.Withheld('A patch must be a list of at most six edits.')
        # Checks every destination, exact old-value type, and full edit envelope
        # before any scratch application. It does not build replacement values.
        preview._validate_patch(patch, original)
    except gate.Withheld as exc:
        return withheld('proposal-rejected', 'patch-invalid', work, str(exc))
    work['scratchBuilds'] += 1
    candidate_bytes = preview._apply_patch(original, target, patch)
    candidate = candidate_bytes.decode('utf-8')
    work['wholeTargetAudits'] += 1
    work['sourceContractValidations'] += 1
    try:
        # The unchanged public gate rereads both bindings and derives the
        # expected whole result itself. No source-selection shortcut is used.
        verdict = gate.audit(oracle, {**case, 'candidate': candidate})
    except gate.Withheld as exc:
        return withheld('proposal-rejected', 'target-mismatch', work, str(exc))
    checked = gate.parse_document(oracle, candidate_bytes, 'audited target')
    bound_original = gate.parse_document(oracle, target, 'existing target')
    work['patchHistoryChecks'] += 1
    if not preview._patch_matches_targets(patch, bound_original, checked):
        return withheld('proposal-rejected', 'patch-history-mismatch', work,
                        'The patch differs from the minimal changes in the audited target.')
    return {'status': 'checked', 'selectedCandidate': proposal['candidate'],
            'kind': 'checked-repair', 'reason': 'repair-verified', 'retryable': False,
            'patch': patch, 'proposedTarget': candidate, 'explanation': verdict, 'work': work}


def admit(store, case, proposal, request_id, *, work_log=None):
    """Reserve, check, and persist; same-ID replay returns its saved receipt."""
    work = empty_work()
    try:
        verify_pins()
        if type(store) is not Ledger:
            raise ValueError('invalid-ledger')
        case = json.loads(support.canonical(case))
        proposal = json.loads(support.canonical(proposal))
        manifest = store.manifest()
        if support.canonical(manifest['auditRequest']) != support.canonical(support.audit_request(case)):
            result = withheld('inadmissible-input', 'case-binding-mismatch', work)
            return {**result, 'budget': store.snapshot()}
        bound_fingerprint = fingerprint(case, proposal)
        reservation = store.reserve(manifest['cycleId'], request_id, bound_fingerprint, cost=1)
        if reservation['kind'] == 'cached':
            result = reservation['response']
            if (not support.valid_receipt_checksum(result) or result.get('status') not in ('checked', 'withheld')
                    or result.get('caseSHA256') != support.digest(support.canonical(case))
                    or result.get('proposalSHA256') != support.digest(support.canonical(proposal))):
                raise ValueError('invalid-cached-receipt')
            return result
        if reservation['kind'] != 'reserved':
            return {**withheld('operational-refusal', reservation['reason'], work),
                    'budget': reservation['budget']}
    except Exception:
        return {**withheld('operational-refusal', 'admission-unavailable', work),
                'budget': safe_snapshot(store)}
    try:
        result = _check(case, proposal, work)
    except Exception:
        result = withheld('operational-refusal', 'checker-error-charge-retained', work)
    if work_log is not None:
        work_log.append(copy.deepcopy(work))
    result.update(budget={key: reservation['budget'][key] for key in ('limit', 'reserved', 'remaining')},
                  caseSHA256=support.digest(support.canonical(case)),
                  proposalSHA256=support.digest(support.canonical(proposal)))
    result = support.seal_receipt(result)
    try:
        verify_pins()
        store.finish(request_id, bound_fingerprint, 200, result)
    except Exception:
        return {**withheld('operational-refusal', 'completion-uncertain-charge-retained', work),
                'budget': safe_snapshot(store)}
    return result
