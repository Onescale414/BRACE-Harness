"""Run the qualified six-question example from any working directory."""
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from verify_package import verify


if __name__=='__main__':
    verify()
    runpy.run_path(str(ROOT/'runtime/challenger-entry-2026-11-28/example_client.py'),
                  run_name='__main__')
