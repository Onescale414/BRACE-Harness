"""Public optional explained entry; observation policy and limits are unchanged."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent

def _load(name, path):
    if name in sys.modules:
        module = sys.modules[name]
        location = getattr(module, '__file__', None)
        if location is None or Path(location).resolve() != path:
            raise ValueError('A different module occupies the package name')
        return module
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        del sys.modules[name]
        raise
    return module

_load('brace_explanation_integrity', ROOT/'verify_package.py').verify()
# Qualified extension imports this exact module name. Fail cleanly on collision.
_load('explain', ROOT/'explain.py')
_extension = _load('brace_explanation_extension', ROOT/'extension.py')
OptionalExplainedEntry = _extension.OptionalExplainedEntry
__all__ = ['OptionalExplainedEntry']
