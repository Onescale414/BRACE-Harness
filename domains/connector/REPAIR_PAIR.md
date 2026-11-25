# Optional fixed-order repair pairs

This candidate extension checks two supplied patches without a model. It tries
`a`, stops if it passes, otherwise tries `b` only after an eligible bound rejection.
Both may fail. No patch is applied: a successful response is a checked preview.
The existing positional four-source selector remains a separate unchanged mode.

## Run one grant and reopen it

From the repository root, with the ledger's parent directory already present:

```sh
python -I -S -B domains/connector/cli.py --repair-pair domains/connector/fixtures/repair-pair-example.json --ledger ../pair-grant.sqlite --new-grant
python -I -S -B domains/connector/cli.py --repair-pair domains/connector/fixtures/repair-pair-example.json --ledger ../pair-grant.sqlite
```

The example's correct repair is b. The first command spends two checks and
returns its minimal patch and complete target. The second reopens the same grant
and returns the bound saved result without spending another check.

`--new-grant` is explicit host authorization to provision a new two-check grant.
It refuses an existing destination. Without it, missing or corrupt storage
withholds; reopening never silently creates or resets a grant. A host can grant
new work at a new path; the limit is per grant, not a global filesystem quota.

Each grant binds the complete source, target, both offered patches and the exact
checker/profile version. Changed cases, options or runtime bytes withhold on
reopen. Stable attempt IDs make completed replay free of new checker admissions.
A completed rejected a may resume at b; an unfinished reservation stays charged
and withholds as uncertain. There is no refund, third attempt or CLI limit override.

## Input and checking contract

The case is a UTF-8 JSON object with exactly:

```text
id, source, target,
baseSourceSHA256, currentSourceSHA256,
baseTargetSHA256, currentTargetSHA256,
options: {a: [full edit, ...], b: [full edit, ...]}
```

`source` and `target` are JSON strings preserving the original document bytes.
Each source/target digest is SHA-256 of that string's UTF-8 bytes. Each full edit
is exactly `{op: "replace", path: "/permitted/pointer", old: ..., value: ...}`.
See the supplied JSON example for valid syntax and exact source envelope.

The same literal GET/plain-text MockServer-to-WireMock contract applies: supported
version declarations, exact path/body copying, status 200, exact Content-Type,
and integer seconds-to-milliseconds conversion. Only six existing scalar leaves
may change: request method/path and response status/body/content-type/delay.
At most six edits per offered patch. No additions, removals or structural repairs.
The case file is bounded to 160 KiB, and each inner document to 8,192 bytes with
the existing strict JSON, depth, node and integer limits. Duplicate keys refuse.

Before release, BRACE validates the entire selected patch, checks destinations
and typed old values, applies it to scratch, audits the entire target against
the source and verifies the exact minimal change history. A temporary overwrite
and restoration cannot hide an unauthorized extra edit. The checker does not
build a substitute correct patch when an offered patch is wrong.

## Results and limits

Responses identify `profile`, `previewOnly: true`, `modelCalls: 0`, status and
decision, durable budget, accumulated check work and work performed this invocation.
Only a checked result includes the final selected candidate, patch and proposed
target. A refused result does not offer a patch to apply. Neither-valid cases are
withheld, distinct from the existing selector's checked no-match outcome.

The two-check budget persists across processes. A 60-second deadline bounds each
invocation's work/publication when checked; it is not a preemptive hard real-time
timeout. Cached results remain tied to their original checked snapshot. SHA-256
bindings and receipt checksums detect accidental changes; host-owned storage is
trusted and these are not signatures against a malicious filesystem owner.

## Code rollback

Keep grant databases outside the code directory. Roll back code by returning to
the archived previous reader: the old selector still works and the new repair-pair
command is unavailable. Keep the grant bytes as they are. Restoring the exact
candidate code can reopen the same grant with the same spent budget.

**Never restore an earlier grant snapshot as part of code rollback:** that would
refund consumed work. Missing, damaged or pending grants remain withheld. This
candidate does not alter arithmetic lessons or accept new lessons.

This profile selects among supplied repairs; it does not generate repair values,
infer free-text intent or support arbitrary API migrations. The staged candidate
requires qualification before activation; the existing installation is unchanged.
