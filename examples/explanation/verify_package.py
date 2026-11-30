"""Check archive membership and bytes, not authenticity or hostile-code safety."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat

ROOT = Path(__file__).resolve().parent

def inventory():
    files = {}
    pending = [ROOT]
    while pending:
        directory = pending.pop()
        for path in directory.iterdir():
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Package link/reparse member refused')
            if path.name == '__pycache__' and path.is_dir():
                continue
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                raise ValueError('Nonregular package member refused')
    return files

def verify():
    files = inventory()
    manifest = json.loads((ROOT/'MANIFEST.json').read_bytes())
    if manifest.get('format') != 'brace-explanation-package-v1':
        raise ValueError('Unsupported package manifest')
    expected = manifest.get('files')
    if type(expected) is not dict or not expected:
        raise ValueError('Invalid package inventory')
    for name in expected:
        if (type(name) is not str or '\\' in name or ':' in name
                or PurePosixPath(name).is_absolute()
                or any(p in ('', '.', '..') for p in name.split('/'))):
            raise ValueError('Unsafe manifest member')
    if set(files) != set(expected) | {'MANIFEST.json'}:
        raise ValueError('Package inventory changed')
    if any(files[name] != digest for name, digest in expected.items()):
        raise ValueError('Package hash mismatch')
    return {'integrity':'matched', 'files':len(files)}

if __name__ == '__main__':
    print(json.dumps(verify(), indent=2))
