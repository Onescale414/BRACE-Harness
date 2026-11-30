"""Run the original entry and challenger controls against this package."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from verify_package import verify


def main():
    verify()
    suite = unittest.TestSuite()
    for name, relative in (
        ('packaged_test_entry','runtime/challenger-entry-2026-11-28/test_entry.py'),
        ('packaged_test_challenger','runtime/bounded-exception-challenger-2026-11-28/test_challenger.py'),
    ):
        spec = importlib.util.spec_from_file_location(name,ROOT/relative)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    verify()
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__=='__main__':
    main()
