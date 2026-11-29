# Provenance and packaging changes

This package carries the optional-scoped-challenger-v1 entry with all-recorded-evidence coverage selection. Its qualified source is the 2026-11-28 optional-entry candidate. Eleven runtime files are copied byte for byte, along with its six-question example, 15 entry controls and 17 challenger controls. `PROVENANCE.json` records their relative source identities and SHA-256 values.

Packaging changes are limited to:

1. Placing the unchanged files under `runtime/`, with sibling directory relationships intact.
2. Generating seven `completion.json` and one `freeze.json` dependency-hash subsets. These are labeled package projections; they do not claim to be complete original research manifests. Each records its original manifest hash.
3. Adding `brace_coverage.py` as a public import facade, `demo.py` and `selftest.py` launchers, package integrity checking, and documentation.
4. Including the existing MIT license verbatim, with copyright under Onescale414.

No arithmetic, rule family, selector, check timing, budget, evidence format, observation admission or refusal behavior is edited. The packaging rehearsal compares complete answers and state with the qualified source, including unsupported and unavailable-reading cases.

The dependency chain includes construction, independent projection, the bounded observation host/planner, evidence-preserving episodes, coverage selection and scoped alternatives. Historical folders and internal helper names are retained to avoid refactoring tested code. Only the documented entry, example, integrity check and self-tests are package interfaces. Internal research commands expect files intentionally absent from this archive and are unsupported.

The package contains no experiment fixtures, measured reports, private lesson stores, machine-specific paths, model weights or third-party dependencies. It does not depend on an existing BRACE installation. The separate disagreement-first experiment is not part of this candidate.

Integrity verification covers packaged content, excluding Python-generated `__pycache__` files. It is not cryptographic authentication of a publisher. Archive checksums and external manifests are retained alongside the local ZIP.
