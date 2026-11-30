# BRACE coverage candidate

A local, optional research interface for constructing a small family of arithmetic rules, asking for observations, and returning evidence-bound answers under a shared two-check budget. This package uses the qualified coverage selector. Predictions remain conditional on the supplied rule family and faithful observations.

Requires Python 3.10 or newer; rehearsed with Python 3.13 on Windows. Standard library only: no installation, model, account, network service or dependency download is needed.

## Run the example

Extract the archive and open a terminal in `BRACE-Coverage-Candidate`:

```text
python -I -S -B demo.py
```

The host supplies examples `-1 -> -1` and `1 -> 1`, then a callback for a world that adds one only at inputs 2 and 3. The six questions are `3, -3, 0, 2, 3, -1`; expected answers are `4, -3, 0, 3, 4, -1`. Output includes each answer's status, evidence hash and checks spent. The final allowance is two checks used and zero remaining **across the whole six-question session**, not two per question.

Run the original 32 entry and challenger controls:

```text
python -I -S -B selftest.py
```

Verify the packaged file inventory:

```text
python -I -S -B verify_package.py
```

All scripts locate their files relative to their own location. They can also be called by absolute path from another working directory. The `-I -S -B` flags isolate Python configuration, omit site packages and avoid bytecode caches. These commands do not modify an installed BRACE harness.

## Call the optional entry

Put this extracted directory on your application's Python import path, then import the public facade:

```python
from brace_coverage import OptionalChallengerEntry

source = {
    "id": "my-scoped-example",
    "examples": [{"x": -1, "y": -1}, {"x": 1, "y": 1}],
    "domain": [-3, -2, -1, 0, 1, 2, 3],
    "operations": ["add1", "sub1", "double", "square"],
    "maxLength": 3,
    "ports": [{"id": f"p{i}", "label": f"input {x}", "x": x}
              for i, x in enumerate((-3, -2, 0, 2, 3))],
}
locations = {p["id"]: p["x"] for p in source["ports"]}

def observe(request):
    x = locations[request["port"]]
    value = x + 1 if x in (2, 3) else x
    return dict(request, value=value)

session = OptionalChallengerEntry(source, observe, enabled=True)
reply = session.handle({
    "action": "ask", "sourceSHA256": session.source_sha,
    "question": {"id": "q0", "x": 3},
})
inspection = session.handle({
    "action": "inspect", "sourceSHA256": session.source_sha,
})
```

The host binds the source and observation callback once. `source_sha` is read-only. `enabled` must be a strict boolean; the default is `False`, which creates no episode and performs no reads. Optional `expected_source` must match the source digest. Optional `work_limit` must be an integer from 0 through 20,000.

The source accepts exactly the fields shown. It requires two distinct input examples, all five remaining inputs as ports, the fixed domain/operation order and length bound. IDs must be nonempty strings; port IDs must be unique. Labels must be nonempty strings. Inputs and values are strict integers, not booleans; values and arithmetic intermediates are bounded by +/-10,000.

The callback receives a bound request containing the port, session, sequence, request, question and specification identifiers. Return `dict(request, value=integer)` for a reading, or `None` if unavailable. Invalid, unavailable and failed callbacks spend the attempt/check allowance without becoming facts. The interface cannot verify that an external sensor or caller reports reality faithfully.

## Evidence and limits

`handle` accepts only the exact `ask` and `inspect` envelopes shown. At most six unique nonempty question IDs are admitted. Wrong source bindings, extra fields, reset/open/load requests, supplied readings, budget changes, duplicate IDs and seventh questions are rejected without changing the episode. Inspection returns detached state and spends no check.

Every reply contains `status`, `reason`, `contract`, `answer`, `evidence`, `state` and `budget`; inapplicable fields are null.

| Entry status | Meaning |
| --- | --- |
| `evaluated` | Request delivered; inspect the inner answer status |
| `inspected` | Detached session state returned |
| `disabled` | Host has not explicitly enabled the entry |
| `invalid_request` | Invalid request, duplicate ID or question limit |
| `busy` | Callback reentry; no partial state or stale budget is returned |
| `entry_error` | Unexpected runtime/report failure; spending and facts retained |
| `entry_faulted` | Further asks refused after failure; inspection remains available |

**`evaluated` does not mean correct.** `answer.status` distinguishes `observed`, `conditional`, `unresolved`, `contradiction`, `outside_grammar` and resource refusals. Observed values come from setup facts or accepted readings; conditional predictions are implications of the retained rules. `answer.evidenceSnapshotHash` equals the returned `evidence.hash`, which binds the corresponding evidence record. Source/family identifiers and limits appear in `contract`.

Original rules use up to three operations from the fixed grammar. Only an initially singleton behavior is expanded: retain it and consider +/-1 offsets on either `{-3,-2}` or `{2,3}`, rejecting alternatives inconsistent with the examples. Coverage counts distinct setup and accepted-reading inputs across negative/nonnegative regions; this prioritizes checks, not truth. Current-target and already attempted ports remain excluded.

Matching readings do not prove that the family contains the real rule. An isolated exception, a different scope or a larger offset can cause a wrong **conditional** prediction. This is a finite arithmetic experiment, not arbitrary domain learning or general error correction. No inferred rule becomes a persistent accepted lesson here.

All six questions share two attempts/two receipt checks, the configured logical-work allowance, 32 KiB source/spec limits and an eight-hypothesis host cap. Interface validation, copying and JSON/hash reporting are outside logical-work counters; these are not total CPU or memory measurements. The package does not apply patches or change external data.

The lifetime is one in-process host grant. Creating another object or rerunning the demo creates a new grant; restarting does not reopen or preserve a previous allowance. There is no disk lesson store or network authorization boundary. Concurrent calls are serialized; callback reentry returns `busy` with null budget. Unexpected failure never replaces the original episode or refunds a spent check.

## Package provenance

The runtime, example and controls are copied unchanged from the qualified candidate. The `runtime/` layout preserves their original relative imports; its historical research helpers are internal, not additional supported commands. Dependency manifests contain clearly labeled runtime-only subsets. `PROVENANCE.json` records copied-source hashes, and `MANIFEST.json` covers package files. Hashes detect mismatches; they are not signatures.

The archive excludes private lesson stores, experiment datasets/results, installed launchers and the separate disagreement-first experiment. This is a local release candidate, not an installed or published update. See `PROVENANCE.md` and `LICENSE` (MIT, Onescale414).
