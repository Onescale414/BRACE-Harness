"""Public facade for the unchanged optional coverage-based entry."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def _load(name, path):
    if name in sys.modules:
        module = sys.modules[name]
        if Path(module.__file__).resolve() != path:
            raise ValueError('A different module occupies the package name')
        return module
    spec = importlib.util.spec_from_file_location(name,path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        del sys.modules[name]
        raise
    return module


_load('brace_coverage_integrity',ROOT/'verify_package.py').verify()
_entry = _load('brace_coverage_packaged_entry',
              ROOT/'runtime/challenger-entry-2026-11-28/entry.py')
OptionalChallengerEntry = _entry.OptionalChallengerEntry
__all__ = ['OptionalChallengerEntry']
