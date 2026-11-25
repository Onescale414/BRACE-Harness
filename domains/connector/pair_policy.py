"""Suggest the untried frozen patch after one trusted candidate rejection.

Two available candidates are not a guarantee that either is correct. This
policy never evaluates a patch, changes a grant, or returns a checked repair.
The existing host-owned ledger is trusted storage, not an authenticated DB.
"""
import json
from pathlib import Path
import sqlite3

import pair_check as repair
import pair_support as support

HERE = Path(__file__).resolve().parent
REPAIR_SHA256 = 'cf6798622ff0f5c6afb22044c97fc88cb5ce775c6d8fe0b2fda1a7ac300f911f'


def no_action(reason):
    return {'proposal': None, 'reason': reason, 'basis': None}


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate-key')
            result[key] = value
        return result

    def constant(value):
        raise ValueError('nonfinite-number')

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def choose(store, case, proposal, receipt, request_id='attempt-1'):
    if (type(store) is not support.Ledger or type(proposal) is not dict
            or set(proposal) != {'candidate'} or type(proposal['candidate']) is not str
            or proposal['candidate'] not in ('a', 'b') or type(receipt) is not dict
            or not support.ledger.valid_id(request_id)):
        return no_action('unsupported-or-unbound-input')
    connection = None
    try:
        if support.digest((HERE / 'pair_check.py').read_bytes()) != REPAIR_SHA256:
            return no_action('policy-dependency-mismatch')
        repair.verify_pins()
        repair.validate(case)  # Envelope only; no candidate evaluation.
        path = Path(store.path).resolve(strict=True)
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1,
                                     isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('BEGIN')
        grants = connection.execute('SELECT * FROM grant_record LIMIT 2').fetchall()
        attempts = connection.execute('SELECT * FROM attempts LIMIT 3').fetchall()
        if len(grants) != 1 or grants[0]['singleton'] != 1 or grants[0]['check_limit'] != 2:
            return no_action('invalid-grant')
        grant = grants[0]
        manifest = strict_json(grant['manifest'])
        if (support.ledger.validate_manifest(manifest) != grant['manifest']
                or support.digest(grant['manifest'].encode('ascii')) != grant['digest']):
            return no_action('invalid-grant-binding')
        if support.canonical(manifest['auditRequest']) != support.canonical(support.audit_request(case)):
            return no_action('case-binding-mismatch')
        # Exactly one completed cost-one row also rules out another pending
        # request, exhausted budgets, or a prior second candidate attempt.
        if (len(attempts) != 1 or attempts[0]['state'] != 'completed'
                or attempts[0]['cost'] != 1 or attempts[0]['request_id'] != request_id
                or attempts[0]['http_status'] != 200):
            return no_action('not-one-completed-check')
        attempt = attempts[0]
        if attempt['fingerprint'] != repair.fingerprint(case, proposal):
            return no_action('proposal-binding-mismatch')
        persisted = strict_json(attempt['response'])
        if (not support.valid_receipt_checksum(persisted)
                or support.canonical(persisted) != support.canonical(receipt)):
            return no_action('receipt-not-persisted')
        reason = persisted.get('reason')
        if reason not in ('patch-invalid', 'target-mismatch', 'patch-history-mismatch'):
            return no_action('not-actionable-rejection')
        expected_work = repair.empty_work()
        expected_work.update(repairChecks=1, inputValidations=1,
                             sourceContractValidations=1, patchValidations=1)
        if reason != 'patch-invalid':
            expected_work.update(sourceContractValidations=2, scratchBuilds=1, wholeTargetAudits=1)
        if reason == 'patch-history-mismatch':
            expected_work['patchHistoryChecks'] = 1
        expected = {
            'status': 'withheld', 'selectedCandidate': None, 'kind': 'proposal-rejected',
            'reason': reason, 'retryable': True, 'work': expected_work,
            'budget': {'limit': 2, 'reserved': 1, 'remaining': 1},
            'caseSHA256': support.digest(support.canonical(case)),
            'proposalSHA256': support.digest(support.canonical(proposal)),
            'detail': persisted.get('detail'),
        }
        expected = support.seal_receipt(expected)
        if (type(expected['detail']) is not str
                or support.canonical(persisted) != support.canonical(expected)):
            return no_action('not-actionable-rejection')
        return {
            'proposal': {'candidate': 'b' if proposal['candidate'] == 'a' else 'a'},
            'reason': 'eligible-bound-rejection', 'basis': 'sole-untried-candidate',
            'requiresIndependentCheck': True, 'cycleId': manifest['cycleId'],
            'requestId': request_id, 'caseSHA256': expected['caseSHA256'],
            'rejectedProposalSHA256': expected['proposalSHA256'],
        }
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError,
            UnicodeError, RecursionError):
        return no_action('unavailable-or-corrupt-ledger')
    finally:
        if connection is not None:
            connection.close()
