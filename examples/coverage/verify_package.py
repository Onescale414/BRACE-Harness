"""Verify this local package inventory; hashes are integrity checks, not signatures."""
import hashlib
import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent


def verify():
    manifest = json.loads((ROOT/'MANIFEST.json').read_bytes())
    if manifest.get('format') != 'brace-coverage-package-v1':
        raise ValueError('Unsupported package manifest')
    expected = manifest['files']
    if type(expected) is not dict or not expected:
        raise ValueError('Empty or invalid file inventory')
    for name, digest in expected.items():
        if (type(name) is not str or '\\' in name or ':' in name
                or PurePosixPath(name).is_absolute()
                or any(p in ('','..','.') for p in name.split('/'))):
            raise ValueError('Unsafe manifest member')
        path = ROOT/name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError('Package member escapes its root')
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Package hash mismatch: '+name)
    actual = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*')
              if p.is_file() and '__pycache__' not in p.parts and p != ROOT/'MANIFEST.json'}
    if actual != set(expected):
        raise ValueError('Package inventory changed')
    return {'files':len(expected)+1,'integrity':'matched'}


if __name__=='__main__':
    print(json.dumps(verify(),indent=2))
