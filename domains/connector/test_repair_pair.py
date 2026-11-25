"""Portable offline controls for a fixed-order repair grant across reopenings."""
import copy
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import pair_check as check
import pair_support as support
import repair_pair as entry
sys.path.pop(0)


def dump(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fixture():
    source = {'serverSettings': {'mockServerMatchExactCase': 'true', 'mockServerVersion': '8.0.0',
                                'wireMockVersion': '3.13.2'},
              'source': {'httpRequest': {'method': 'GET', 'path': '/Aster/control'},
                         'httpResponse': {'body': 'Stable body', 'delay': {'timeUnit': 'SECONDS', 'value': 2},
                                          'headers': {'Content-Type': ['text/plain; charset=utf-8']},
                                          'statusCode': 200}}, 'text': 'Translate this mapping.'}
    target = {'request': {'method': 'GET', 'urlPath': '/Aster/control'},
              'response': {'body': 'Stable body', 'fixedDelayMilliseconds': 2,
                           'headers': {'Content-Type': 'text/plain; charset=utf-8'}, 'status': 200}}
    valid = {'op': 'replace', 'path': '/response/fixedDelayMilliseconds', 'old': 2, 'value': 2000}
    case = {'id': 'offline', 'source': dump(source), 'target': dump(target),
            'options': {'a': [{**valid, 'value': 200}], 'b': [valid]}}
    for field in ('source', 'target'):
        digest = hashlib.sha256(case[field].encode('utf-8')).hexdigest()
        case['base' + field.title() + 'SHA256'] = case['current' + field.title() + 'SHA256'] = digest
    return case


class RepairPairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='brace-pair-tests-')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.case = fixture()
        self.case_path = self.root / 'case.json'
        self.database = self.root / 'grant.sqlite'
        self.save_case()
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)

    def save_case(self):
        self.case_path.write_text(dump(self.case), encoding='utf-8')

    def seed(self, pending=False):
        store = check.create(self.database, 'offline-grant', 'control', self.case)
        if pending:
            store.reserve('offline-grant', 'attempt-1', check.fingerprint(self.case, {'candidate': 'a'}), cost=1)
        else:
            check.admit(store, self.case, {'candidate': 'a'}, 'attempt-1')
        return store

    def withheld(self, code, result):
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'withheld')
        for field in ('patch', 'proposedTarget', 'selectedCandidate'):
            self.assertNotIn(field, result)

    def test_fresh_fixed_order_and_cached_reopen_do_not_recheck(self):
        before = self.case_path.read_bytes()
        code, result = entry.run_file(self.case_path, self.database, new_grant=True)
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(result['selectedCandidate'], 'b')
        self.assertEqual(result['patch'], self.case['options']['b'])
        self.assertEqual(result['checksThisInvocation'], 2)
        self.assertEqual(result['budget']['reserved'], 2)
        self.assertEqual(result['modelCalls'], 0)
        self.assertEqual(result['work']['repairChecks'], 2)
        self.assertEqual(result['invocationWork']['repairChecks'], 2)
        with patch.object(check, '_check', side_effect=AssertionError('Cached completion audited again')):
            again_code, again = entry.run_file(self.case_path, self.database)
        self.assertEqual(again_code, 0)
        self.assertTrue(again['cached'])
        self.assertEqual(again['checksThisInvocation'], 0)
        self.assertEqual(again['budget']['reserved'], 2)
        self.assertEqual(again['proposedTarget'], result['proposedTarget'])
        self.assertEqual(again['work'], result['work'])
        self.assertTrue(all(value == 0 for value in again['invocationWork'].values()))
        self.assertEqual(self.case_path.read_bytes(), before)

    def test_explicit_new_cannot_overwrite_existing_grant(self):
        entry.run_file(self.case_path, self.database, new_grant=True)
        before = self.database.read_bytes()
        self.withheld(*entry.run_file(self.case_path, self.database, new_grant=True))
        self.assertEqual(self.database.read_bytes(), before)

    def test_missing_or_corrupt_reopen_never_creates_a_grant(self):
        self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertFalse(self.database.exists())
        self.database.write_bytes(b'not-a-sqlite-database')
        before = self.database.read_bytes()
        self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(self.database.read_bytes(), before)

    def test_completed_failed_first_resumes_only_remaining_check(self):
        store = self.seed()
        self.assertEqual(store.snapshot()['reserved'], 1)
        code, result = entry.run_file(self.case_path, self.database)
        self.assertEqual(code, 0)
        self.assertTrue(result['resumed'])
        self.assertEqual(result['selectedCandidate'], 'b')
        self.assertEqual(result['checksThisInvocation'], 1)
        self.assertEqual(result['budget']['reserved'], 2)

    def test_pending_work_retains_charge_and_refuses_restart(self):
        store = self.seed(pending=True)
        before = store.snapshot()
        with patch.object(check, '_check', side_effect=AssertionError('Pending check restarted')):
            self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(store.snapshot(), before)
        self.assertEqual(before['reserved'], 1)
        self.assertEqual(before['pending'], 1)

    def test_changed_case_options_or_profile_cannot_reuse_grant(self):
        store = self.seed()
        self.case['options']['a'][0]['value'] = 2000
        self.save_case()
        self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(store.snapshot()['reserved'], 1)
        self.case = fixture()
        self.save_case()
        connection = sqlite3.connect(self.database)
        try:
            raw = connection.execute('SELECT manifest FROM grant_record').fetchone()[0]
            manifest = json.loads(raw)
            self.assertIn('profile', manifest['auditRequest'])
            manifest['auditRequest']['profile'] = 'different-profile'
            changed = dump(manifest)
            connection.execute('UPDATE grant_record SET manifest=?,digest=?',
                               (changed, hashlib.sha256(changed.encode('ascii')).hexdigest()))
            connection.commit()
        finally:
            connection.close()
        self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(store.snapshot()['reserved'], 1)

    def test_corrupt_completed_receipt_does_not_restart_or_publish(self):
        entry.run_file(self.case_path, self.database, new_grant=True)
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE attempts SET response='{}' WHERE request_id='attempt-2'")
            connection.commit()
        finally:
            connection.close()
        with patch.object(check, '_check', side_effect=AssertionError('Corrupt cached receipt restarted')):
            self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(support.Ledger(self.database).snapshot()['reserved'], 2)

    def test_neither_valid_keeps_both_checks_spent_across_reopen(self):
        self.case['options']['b'][0]['value'] = 20
        self.save_case()
        self.withheld(*entry.run_file(self.case_path, self.database, new_grant=True))
        with patch.object(check, '_check', side_effect=AssertionError('Exhausted grant restarted')):
            self.withheld(*entry.run_file(self.case_path, self.database))
        self.assertEqual(support.Ledger(self.database).snapshot()['reserved'], 2)

    def test_critical_patch_history_missing_path_and_typed_old_refuse(self):
        bad_patches = [
            [{'op': 'replace', 'path': '/response/body', 'old': 'Stable body', 'value': 'overwrite'},
             {'op': 'replace', 'path': '/response/body', 'old': 'overwrite', 'value': 'Stable body'},
             copy.deepcopy(self.case['options']['b'][0])],
            [{'op': 'replace', 'old': 2, 'value': 2000}],
            [{**self.case['options']['b'][0], 'old': True}],
        ]
        for index, bad in enumerate(bad_patches):
            case = fixture()
            case['options'] = {'a': bad, 'b': copy.deepcopy(bad)}
            path, db = self.root / f'bad-{index}.json', self.root / f'bad-{index}.sqlite'
            path.write_text(dump(case), encoding='utf-8')
            before = path.read_bytes()
            self.withheld(*entry.run_file(path, db, new_grant=True))
            self.assertEqual(path.read_bytes(), before)

    def test_late_check_withholds_without_refunding_grant(self):
        clock = [100.0]
        original = check.admit
        self.case['options']['a'] = copy.deepcopy(self.case['options']['b'])
        self.save_case()

        def late(*args, **kwargs):
            result = original(*args, **kwargs)
            clock[0] = 161.0
            return result

        with patch.object(entry.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(check, 'admit', side_effect=late):
            self.withheld(*entry.run_file(self.case_path, self.database, new_grant=True))
        self.assertEqual(support.Ledger(self.database).snapshot()['reserved'], 1)

    def test_exception_after_admission_reports_persisted_charge(self):
        original = check.admit

        def committed_then_failed(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError('Injected failure after durable admission')

        with patch.object(check, 'admit', side_effect=committed_then_failed):
            code, result = entry.run_file(self.case_path, self.database, new_grant=True)
        self.withheld(code, result)
        self.assertEqual(support.Ledger(self.database).snapshot()['reserved'], 1)
        self.assertEqual(result['budget']['reserved'], 1)
        self.assertEqual(result['checksThisInvocation'], 1)
        code, resumed = entry.run_file(self.case_path, self.database)
        self.assertEqual(code, 0)
        self.assertEqual(resumed['checksThisInvocation'], 1)
        self.assertEqual(resumed['budget']['reserved'], 2)

    def test_two_check_budget_survives_real_fresh_python_processes(self):
        script = r'''
import json,pathlib,sys
def no_network(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.sendto'):
        raise AssertionError('No network permitted')
sys.addaudithook(no_network)
sys.path.insert(0,sys.argv[1])
import pair_check as check, pair_support as support, repair_pair as entry
case_path,db=pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3])
case=json.loads(case_path.read_bytes())
if sys.argv[4]=='first':
    store=check.create(db,'subprocess-grant','control',case)
    result=check.admit(store,case,{'candidate':'a'},'attempt-1')
    print(json.dumps({'result':result,'budget':store.snapshot()}))
elif sys.argv[4]=='third':
    store=support.Ledger(db)
    result=check.admit(store,case,{'candidate':'b'},'attempt-3')
    print(json.dumps({'result':result,'budget':store.snapshot()}))
else:
    code,result=entry.run_file(case_path,db)
    print(json.dumps({'code':code,'result':result,'budget':result['budget']}))
'''
        outputs = []
        for stage in ('first', 'resume', 'resume', 'third'):
            process = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', script,
                                      str(ROOT), str(self.case_path), str(self.database), stage],
                                     capture_output=True, timeout=15, check=False)
            self.assertEqual(process.returncode, 0, process.stderr.decode('utf-8'))
            self.assertFalse(process.stderr)
            outputs.append(json.loads(process.stdout))
        self.assertEqual([row['budget']['reserved'] for row in outputs], [1, 2, 2, 2])
        self.assertEqual(outputs[1]['result']['checksThisInvocation'], 1)
        self.assertEqual(outputs[2]['result']['checksThisInvocation'], 0)
        self.assertEqual(outputs[1]['result']['proposedTarget'], outputs[2]['result']['proposedTarget'])
        self.assertEqual(outputs[3]['result']['reason'], 'BUDGET_EXHAUSTED')


if __name__ == '__main__':
    unittest.main()
