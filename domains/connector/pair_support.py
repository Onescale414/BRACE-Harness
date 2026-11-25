"""Local pinned dependencies for the optional fixed-order repair profile."""
import builtins
import hashlib
import json
from pathlib import Path
import types

HERE = Path(__file__).resolve().parent
PROFILE = 'connector-fixed-repair-pair-v1'
LEDGER_SHA256 = '4e05a8dd84018812ab9a9342a1465fd2bbdf6fe86ccca8ecb515cc0e37f02b7a'
PINS = {
    'wiremock_preview.py': '6ed8b803594e879bfc425932ae458d5ca221d9953b36ad7936a9e23c26fba608',
    'wiremock_audit.py': '1386acf3e7495618cf70cfb69c5c645c3f7930116645a5d24bc6ca0d8327e89f',
    'vendor/tv4c.py': '828eb4f3fba5d5c6af683e72760b49994f8e89f0840057d31dd7f09c3988e8c6',
}
PROFILE_FILES = ('cli.py', 'repair_pair.py', 'pair_check.py', 'pair_policy.py',
                 'pair_support.py', 'pair_ledger.py', *PINS)


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('ascii')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_pins():
    provenance = json.loads((HERE / 'provenance.json').read_bytes())
    for name, expected in PINS.items():
        if provenance['sha256'].get(name) != expected or digest((HERE / name).read_bytes()) != expected:
            raise ValueError('PUBLIC_CHECKER_PIN_CHANGED')
    if digest((HERE / 'pair_ledger.py').read_bytes()) != LEDGER_SHA256:
        raise ValueError('LEDGER_PIN_CHANGED')
    return {**PINS, 'pair_ledger.py': LEDGER_SHA256}


def runtime_sha256():
    verify_pins()
    return digest(canonical({name: digest((HERE / name).read_bytes()) for name in PROFILE_FILES}))


def audit_request(case):
    return {'profile': PROFILE, 'runtimeSHA256': runtime_sha256(), 'repair': case}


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


def seal_receipt(receipt):
    """Checksum for accidental corruption; host storage remains trusted."""
    return {**receipt, 'receiptSHA256': digest(canonical(receipt))}


def valid_receipt_checksum(receipt):
    return (type(receipt) is dict and type(receipt.get('receiptSHA256')) is str
            and receipt['receiptSHA256'] == digest(canonical(
                {key: value for key, value in receipt.items() if key != 'receiptSHA256'})))


def source_module(name, path, expected, imports=None):
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError('SOURCE_PIN_CHANGED')
    module = types.ModuleType(name)
    module.__file__ = str(path)
    module.__dict__['__builtins__'] = dict(vars(builtins))
    if imports:
        def import_pinned(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and name in imports:
                return imports[name]
            return builtins.__import__(name, globals, locals, fromlist, level)
        module.__dict__['__builtins__']['__import__'] = import_pinned
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


verify_pins()
gate = source_module('_pair_gate', HERE / 'wiremock_audit.py', PINS['wiremock_audit.py'])
preview = source_module('_pair_preview', HERE / 'wiremock_preview.py', PINS['wiremock_preview.py'],
                        {'wiremock_audit': gate})
ledger = source_module('_pair_ledger', HERE / 'pair_ledger.py', LEDGER_SHA256)
Ledger = ledger.Ledger
