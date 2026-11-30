"""Run explanation, inherited entry and public facade controls in fresh processes."""
from pathlib import Path
import subprocess
import sys
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from verify_package import verify

if __name__ == '__main__':
    verify()
    for script in ('test_explain.py', 'test_extension.py', 'baseline/selftest.py', 'test_public.py'):
        result = subprocess.run([sys.executable, '-I', '-S', '-B', str(ROOT/script)], cwd=ROOT)
        if result.returncode: raise SystemExit(result.returncode)
    print('Explanation, unchanged coverage and public-interface controls passed.')
