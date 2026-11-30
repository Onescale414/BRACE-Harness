"""Bounded relationship induction followed by the unchanged protocol/host."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / 'protocol-routing-2026-11-26'
sys.path.insert(0, str(ROOT))
import constructor
import projection

METHODS = ('enumerate_adaptive', 'enumerate_compiled', 'prefix_adaptive',
           'prefix_compiled', 'supplied_adaptive', 'supplied_compiled')


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True)
        stream.write('\n')


def load_module(name, path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def frozen_modules():
    manifest = read(PREVIOUS / 'freeze.json')['fileSHA256']
    for name in ('host.py', 'planner.py'):
        if sha(PREVIOUS / name) != manifest[name]:
            raise ValueError('Frozen dependency changed: ' + name)
    return (load_module('relationship_frozen_host', PREVIOUS / 'host.py'),
            load_module('relationship_frozen_planner', PREVIOUS / 'planner.py'))


def preservation():
    completed = read(PREVIOUS / 'completion.json')
    for name, value in completed['fileSHA256'].items():
        assert sha(PREVIOUS / name) == value, name
    prior = load_module('relationship_previous_trial', PREVIOUS / 'trial.py')
    counts = prior.preservation()
    counts['previousProtocolFrozenFilesUnchanged'] = len(completed['fileSHA256'])
    return counts


def freeze():
    names = sorted(p.name for p in ROOT.iterdir()
                   if p.suffix == '.py' or p.name in ('PROTOCOL.md', 'FIXTURE.md', 'fixtures.json'))
    save(ROOT / 'freeze.json', {'date': '2026-11-26',
        'fileSHA256': {n: sha(ROOT / n) for n in names},
        'frozenDependencies': {n: sha(PREVIOUS / n) for n in ('host.py', 'planner.py')},
        'methods': METHODS, 'workLimit': 20000, 'setupExamples': 2,
        'onlineReadings': 2, 'onlineReceiptChecks': 2, 'preservation': preservation()})
    print('Source, fixture and scorer frozen before measured execution.')


def verify():
    manifest = read(ROOT / 'freeze.json')
    for name, value in manifest['fileSHA256'].items():
        assert sha(ROOT / name) == value, name
    for name, value in manifest['frozenDependencies'].items():
        assert sha(PREVIOUS / name) == value, name


def execute(task, reader, method, supplied_tables=None, expected_source=None, work_limit=20000):
    """Public task only; true answer/world/category are not parameters.

    supplied_tables is restricted to the explicitly named information controls.
    Its computation happens outside this entry and is not an end-to-end baseline.
    """
    if method not in METHODS:
        raise ValueError('Unknown method')
    if not method.startswith('supplied_') and supplied_tables is not None:
        raise ValueError('Supplied reference is unavailable to constructors')
    host, planner = frozen_modules()
    started = time.perf_counter()
    source = deepcopy(task)
    source_sha = digest(source)
    source_id = source.get('id') if type(source) is dict else None
    source_examples = source.get('examples') if type(source) is dict else None
    work = constructor.Work(work_limit)
    construction, routing = method.split('_')
    representation, proposal, session, route_work = None, None, None, None
    plan, steps, decision = None, [], {'status': 'not_started'}
    stage = 'source'
    try:
        if expected_source is not None and source_sha != expected_source:
            raise ValueError('Bound source does not match')
        bound_source = deepcopy(source)
        if type(bound_source) is dict and type(bound_source.get('id')) is str:
            # Project the bound identity before sizing/admitting the spec.
            bound_source['id'] += ':' + source_sha
        stage = 'construction'
        if construction == 'supplied':
            representation = projection.from_supplied(bound_source, deepcopy(supplied_tables), work)
        else:
            proposal = constructor.build(source, construction, work)
            stage = 'projection'
            representation = projection.project(bound_source, proposal, work)
        if representation['status'] != 'ready':
            decision = {'status': representation['status']}
        else:
            stage = 'routing'
            spec = deepcopy(representation['spec'])
            session = host.ProbeSession(spec, reader)
            # Locked suballowance: only the planner spends work until collection.
            route_work = planner.Work(limit=work.remaining)
            cursor = None
            if session.decision()['status'] == 'unresolved' and routing == 'compiled':
                plan = planner.compile_protocol(session.spec, route_work)
                cursor = plan
            for index in range(2):
                if session.decision()['status'] != 'unresolved' or session.remaining <= 0:
                    break
                if routing == 'adaptive':
                    port = planner.next_probe(session.spec, session.live_ids, session.used_ports,
                                              session.remaining, route_work)
                else:
                    port = cursor['port'] if cursor and cursor['kind'] == 'probe' else None
                if port is None:
                    break
                receipt = session.probe(port, 'request-' + str(index + 1))
                steps.append({'port': port, 'receipt': receipt})
                if routing == 'compiled':
                    cursor = (next((branch['next'] for branch in cursor['branches']
                                    if branch['observation'] == receipt['value']), None)
                              if receipt['status'] == 'accepted' else cursor['unavailable'])
            decision = session.decision()
    except (constructor.WorkLimit, planner.WorkLimit):
        # Never use a partial candidate family after construction exhaustion.
        decision = session.decision() if session else {'status': 'work_limit'}
        if decision['status'] == 'unresolved':
            decision['reason'] = 'work_limit'
        stage += '_work_limit'
    except (ValueError, TypeError) as exc:
        decision = {'status': 'invalid_input', 'reason': str(exc)}
        stage += '_rejected'
    finally:
        if route_work is not None:
            # Each access was precharged inside the frozen planner suballowance.
            work.charge('routingTableLookups', route_work.snapshot()['tableLookups'])
    counts = (session.counts if session else {'portCalls': 0, 'fullChecks': 0,
        'predictionEvaluations': 0, 'answerEvaluations': 0, 'specValidationValues': 0})
    return {'case': source_id, 'method': method, 'sourceTaskSHA256': source_sha,
        'examplesSHA256': digest(source_examples),
        'setupExamples': len(source_examples) if type(source_examples) is list else 0,
        'decision': decision, 'stage': stage, 'proposal': proposal, 'representation': representation,
        'route': [s['port'] for s in steps], 'steps': steps, 'receipts': session.receipts if session else [],
        'host': counts, 'work': work.snapshot(), 'workUsed': work.used,
        'planning': route_work.snapshot() if route_work else {}, 'protocol': plan,
        'representationBytes': len(encoded(representation)) if representation else 0,
        'protocolBytes': len(encoded(plan)) if plan else 0,
        'elapsedMs': round((time.perf_counter() - started) * 1000, 3)}


def backend(readings):
    table = deepcopy(readings)
    def reader(request):
        value = table[request['port']]
        return None if value is None else dict(request, value=value)
    return reader


def run():
    verify()
    bank = read(ROOT / 'fixtures.json')
    outputs = []
    for case in bank['cases']:
        for method in METHODS:
            outputs.append(execute(case['task'], backend(case['oracle']['readings']), method,
                supplied_tables=case['oracle']['suppliedTables'] if method.startswith('supplied_') else None,
                expected_source=digest(case['task'])))
    save(ROOT / 'decisions.json', {'fixtureSHA256': sha(ROOT / 'fixtures.json'), 'runs': outputs})
    verify()
    print(f'Committed {len(outputs)} decisions before scoring target answers.')


if __name__ == '__main__':
    {'freeze': freeze, 'verify': verify, 'run': run}[sys.argv[1]]()
