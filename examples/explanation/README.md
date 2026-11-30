# BRACE unresolved-answer explanation

An optional, local research entry that explains why a bounded arithmetic question
remains unresolved. It keeps the existing coverage observation policy and shared
two-check allowance. An explanation adds evidence about uncertainty, not another
measurement or a stronger correctness guarantee.

## Run

Extract `BRACE-Explanation-Candidate.zip`, open a terminal in its directory, and run:

```text
python -I -S -B demo.py
```

The examples show rules that disagree at the question but agree at every remaining
eligible observation, an exhausted check budget, and an ordinary resolved session.
Output includes explanation details, evidence hashes and checks spent.

```text
python -I -S -B selftest.py
python -I -S -B verify_package.py
```

Python 3.10+ syntax; rehearsed with Python 3.13 on Windows. Standard library only.
No installation, model, account or service is required. Scripts also work by
absolute path from another working directory. `-I -S -B` isolates Python settings,
omits site packages and prevents bytecode files. These commands do not change an
installed harness. The package is a local candidate, not an activated update.

## Call from another program

Put the extracted directory on your application's import path, then use only the
public facade:

```python
from brace_explanation import OptionalExplainedEntry

source = {
    "id": "example",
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
    return dict(request, value=x + 1 if x in (2, 3) else x)

session = OptionalExplainedEntry(source, observe, enabled=True)
reply = session.handle({
    "action": "ask", "sourceSHA256": session.source_sha,
    "question": {"id": "q0", "x": 3},
})
inspection = session.handle({"action": "inspect", "sourceSHA256": session.source_sha})
```

Construction binds the source and callback once. `enabled` defaults to `False`:
disabled means no episode and no reading. `expected_source`, if supplied, must
equal the source digest. `work_limit` is a strict integer from 0 to 20,000.
Only one extracted package instance is supported per Python process; conflicting
module names are rejected. Use a fresh process when changing package versions.

The source must have exactly the shown fields: two distinct examples, all five
other domain inputs as ports, the fixed operation order and `maxLength: 3`.
IDs/labels are nonempty strings, port IDs unique, and numbers strict integers
(not booleans). Inputs are -3 through 3; values/intermediates stay within +/-10,000.
The callback returns the unchanged request plus `value`, or `None` if unavailable.
Invalid, unavailable and failed callbacks spend their allowance without adding a
fact. BRACE cannot establish whether the callback reports reality faithfully.

## Read the answer

An outer `status: evaluated` only means the request ran. Check `answer.status`:
`observed`, `conditional`, `unresolved`, `contradiction`, `outside_grammar` or a
resource refusal. Observed answers use accepted readings/setup facts. Conditional
answers depend on the supplied rule family and may be wrong for unseen exceptions.

For unresolved answers, `answer.explanation` is also recorded at
`evidence.evidence.unresolvedExplanation`.
`answer.evidenceSnapshotHash` equals `evidence.hash`, binding the complete record.

| Explanation status | Meaning |
| --- | --- |
| `indistinguishable_pair` | Two surviving rules disagree at the question but agree at every listed eligible port |
| `check_budget_exhausted` | No observation checks remain |
| `no_eligible_ports` | No unused, nontarget observation port remains |
| `no_indistinguishable_pair` | This diagnostic found no such pair; it does not prove resolution is possible |
| `omitted_work_limit` | Work ran out; no partial diagnostic is published |

The helper also represents `no_survivors` and `target_agreement` defensively; the
entry normally invokes it only on unresolved decisions. A pair witness applies
only to that pair: another observation outcome could reject both rules. Empty
port sets are not presented as witnesses. Omitted rules remain possible.

## Limits and scope

All six questions in an episode share two attempts/checks, a maximum of 20,000
logical work units, an eight-hypothesis cap and 32 KiB source/spec bounds. IDs must
be unique. Wrong bindings, resets, injected readings, extra request fields, budget
changes, duplicate IDs and a seventh question are rejected without a new grant.
Inspection is detached and spends no check. Callback reentry is refused.

The explanation spends the existing work allowance. It changed no reading or
answer in the qualified primary comparison and added 3.86% logical work there;
this is not a latency/memory benchmark or a promise of parity at every smaller
work allowance. Validation, serialization and integrity hashing are outside those
logical counters. No observation-policy code was changed; the reserved-check
experiment is excluded.

The lifetime is one in-process host grant. Reopening this archive and rerunning a
command creates a new episode; it does not restore an old budget or lesson store.
The interface is not a network authorization boundary or hostile-code sandbox.
No patch is applied, and no inferred rule becomes an accepted persistent lesson.

The unchanged `baseline/` subtree retains its original internal documentation and
checks. Use this README for this candidate's public entry. `PROVENANCE.json` and
`MANIFEST.json` bind copied files; hashes are integrity checks, not signatures.
No private stores, research datasets or installed launcher are included.
MIT license: Onescale414. See `PROVENANCE.md` for exact packaging changes.
