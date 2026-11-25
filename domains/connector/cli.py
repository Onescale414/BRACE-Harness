"""Select a connector mapping or check a supplied repair pair, as previews only."""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('case', type=Path, nargs='?', help='Existing bound four-source selection case.')
    parser.add_argument('--repair-pair', action='append', type=Path, metavar='CASE',
                        help='Optional fixed a-then-b repair pair JSON; preview only.')
    parser.add_argument('--ledger', action='append', type=Path, metavar='DB',
                        help='Host-owned persistent two-check grant for --repair-pair.')
    parser.add_argument('--new-grant', action='count', default=0,
                        help='Explicitly create a grant at an absent ledger path; never reset one.')
    args = parser.parse_args(argv)
    paired = args.repair_pair is not None or args.ledger is not None or args.new_grant != 0
    if paired:
        if (args.case is not None or len(args.repair_pair or []) != 1
                or len(args.ledger or []) != 1 or args.new_grant > 1):
            parser.error('Use --repair-pair CASE --ledger DB, with --new-grant at most once; no positional case.')
        sys.path.insert(0, str(ROOT))
        try:
            try:
                from repair_pair import run_file
            except (ImportError, OSError, ValueError, SyntaxError):
                code, result = 1, {'profile': 'connector-fixed-repair-pair-v1',
                    'status': 'withheld', 'decision': 'withhold', 'previewOnly': True,
                    'modelCalls': 0, 'reason': 'profile-unavailable', 'budget': None,
                    'checksThisInvocation': 0, 'work': {}, 'invocationWork': {}}
            else:
                code, result = run_file(args.repair_pair[0], args.ledger[0], new_grant=bool(args.new_grant))
        finally:
            sys.path.pop(0)
    else:
        if args.case is None:
            parser.error('Supply a selection case or --repair-pair CASE --ledger DB.')
        sys.path.insert(0, str(ROOT))
        try:
            from connector_selection import run_file
            code, result = run_file(args.case)
        finally:
            sys.path.pop(0)
    print(json.dumps(result, ensure_ascii=True, separators=(',', ':')))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
