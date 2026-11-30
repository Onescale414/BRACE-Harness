"""Frozen scoped alternatives; evidence, filtering and scheduling stay inherited.

The constructor proposes offset tables. A separate arithmetic interpreter checks
their witnesses and every cell before one immutable checking session is created.
Neither an alternative nor a matching prediction becomes an observed fact.
"""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "evidence-coverage-2026-11-28"
METHODS = ("declared", "all_evidence", "challenger")
SCOPES = ((-3, -2), (2, 3))


def _verify_previous():
    manifest = json.loads((PREVIOUS / "completion.json").read_bytes())["fileSHA256"]
    actual = hashlib.sha256((PREVIOUS / "selection.py").read_bytes()).hexdigest()
    if actual != manifest["selection.py"]:
        raise ValueError("Completed evidence-coverage dependency changed")
    return {PREVIOUS.name + "/selection.py": actual}


_verify_previous()
_name = "bounded_exception_frozen_selection"
if _name in sys.modules:
    previous = sys.modules[_name]
    if Path(previous.__file__).resolve() != PREVIOUS / "selection.py":
        raise ValueError("A different module occupies the frozen selection name")
else:
    _spec = importlib.util.spec_from_file_location(_name, PREVIOUS / "selection.py")
    previous = importlib.util.module_from_spec(_spec)
    sys.modules[_name] = previous
    try:
        _spec.loader.exec_module(previous)
    except Exception:
        del sys.modules[_name]
        raise
base = previous.base


def verify_dependencies():
    return {**_verify_previous(), **previous.verify_dependencies()}


def _same_behavior(left, right, work):
    for a, b in zip(left, right, strict=True):
        work.charge("exceptionDedupComparisons")
        if a != b:
            return False
    return True


def _replay(program, work):
    """Independent verifier: never call either prior arithmetic evaluator."""
    if type(program) is not list or len(program) > 3:
        raise ValueError("invalid_base_program")
    for operation in program:
        work.charge("exceptionWitnessOperationChecks")
        if type(operation) is not str or operation not in base.OPERATIONS:
            raise ValueError("invalid_base_program")
    values = []
    for x in base.DOMAIN:
        value = x
        for operation in program:
            work.charge("exceptionVerificationArithmetic")
            if operation == "add1":
                value += 1
            elif operation == "sub1":
                value -= 1
            elif operation == "double":
                value *= 2
            else:
                value *= value
            work.charge("exceptionIntermediateBounds")
            if type(value) is not int or abs(value) > 10000:
                raise ValueError("base_intermediate_bound")
        work.charge("exceptionVerifiedCellCopies")
        values.append(value)
    return values


def _verify_candidate(candidate, original, examples, work):
    """Return a checked rejection reason, or None; no proposed table is trusted."""
    required = {"baseHypothesis", "baseProgram", "scope", "offset", "signature"}
    work.charge("exceptionDescriptorValidation", 5)
    if type(candidate) is not dict or set(candidate) != required:
        return "invalid_descriptor"
    if candidate["baseHypothesis"] != "h0":
        return "invalid_base_hypothesis"
    scope, offset, signature = candidate["scope"], candidate["offset"], candidate["signature"]
    if (type(scope) is not list or any(type(x) is not int for x in scope)
            or tuple(scope) not in SCOPES or type(offset) is not int or offset not in (-1, 1)):
        return "invalid_scope_or_offset"
    if type(signature) is not list or len(signature) != len(base.DOMAIN):
        return "invalid_table"
    program = candidate["baseProgram"]
    witnessed = False
    for known in original["programs"]:
        work.charge("exceptionWitnessMembership", len(known) + 1)
        if program == known:
            witnessed = True
            break
    if not witnessed:
        return "unbound_base_program"
    try:
        original_values = _replay(program, work)
    except ValueError as error:
        return str(error)
    mismatch, invalid, base_mismatch = False, False, False
    for index, x in enumerate(base.DOMAIN):
        work.charge("exceptionValidationCellAccesses", 3)
        original_value, supplied, original_checked = original_values[index], signature[index], original["signature"][index]
        work.charge("exceptionBaseCellComparisons")
        base_mismatch |= original_value != original_checked
        work.charge("exceptionScopeComparisons", 2)
        # Independent interpretation of the descriptor; generation uses table
        # indices, whereas verification applies the checked input predicate.
        in_scope = (x == scope[0] or x == scope[1])
        work.charge("exceptionOffsetArithmetic")
        expected = original_value + (offset if in_scope else 0)
        work.charge("exceptionValueChecks", 3)
        invalid |= not (type(supplied) is int and abs(supplied) <= 10000)
        invalid |= abs(expected) > 10000
        mismatch |= supplied != expected
    conflict = False
    for example in examples:
        work.charge("exceptionSetupAccesses", 3)
        work.charge("exceptionSetupComparisons")
        conflict |= signature[example["x"] + 3] != example["y"]
    if base_mismatch:
        return "base_witness_mismatch"
    if invalid:
        return "invalid_or_unbounded_value"
    if mismatch:
        return "witness_table_mismatch"
    return "setup_conflict" if conflict else None


class BoundedExceptionEpisode(previous.EvidenceCoverageEpisode):
    def __init__(self, source, reader, method="declared", expected_source=None,
                 work_limit=20000):
        if type(method) is not str or method not in METHODS:
            raise ValueError("unknown bounded-exception method")
        verify_dependencies()
        self._exception_method = method
        self._exception_original_groups = None
        self._exception_family = {
            "status": "not_applicable", "reason": "projection_not_ready",
            "sourceSHA256": None, "originalProjectionSHA256": None,
            "originalGroups": [], "candidates": [], "admittedGroups": [],
        }
        super().__init__(source, reader, "all_evidence" if method == "challenger" else method,
                         expected_source, work_limit)
        if method == "challenger":
            family = self._exception_family
            family["sourceSHA256"] = self._source_sha
            family["originalProjectionSHA256"] = base.digest(self._representation)
            if self._initialization_status == "work_limit":
                family.update(status="work_limit", reason="atomic_family_not_admitted", admittedGroups=[])
            elif self._session is None and family["admittedGroups"]:
                # The inherited host-spec byte cap is checked after this
                # subclass returns its ledger. A checked proposal is not an
                # admitted family when that final capacity check rejects it.
                self._groups = self._exception_original_groups
                family.update(status=self._initialization_status,
                              reason="host_family_not_admitted", admittedGroups=[])
            elif self._representation and not self._representation["groups"]:
                family.update(status="not_applicable", reason="empty_original_family")
            elif family["reason"] == "projection_not_ready":
                family["reason"] = self._initialization_status
            family["familySHA256"] = base.digest(family)

    def _make_ledger(self):
        if self._exception_method != "challenger":
            return super()._make_ledger()
        original_groups = [dict(id="h" + str(i), **deepcopy(group))
                           for i, group in enumerate(self._representation["groups"])]
        family = {
            "status": "building", "reason": None,
            "sourceSHA256": self._source_sha,
            "originalProjectionSHA256": base.digest(self._representation),
            "originalGroups": original_groups, "candidates": [], "admittedGroups": [],
        }
        self._exception_family = family
        original = self._groups
        self._exception_original_groups = original
        try:
            self._work.charge("exceptionOriginalReferenceCopies", base._scalar_count(original_groups) + 4)
            if len(original) != 1:
                family.update(status="skipped_non_singleton", reason="original_family_not_singleton")
                self._work.charge("exceptionOriginalAdmissionCopies", base._scalar_count(original_groups))
                family["admittedGroups"] = [
                    {"id": group["id"], "signature": list(group["signature"]),
                     "witness": {"kind": "original-programs", "programs": deepcopy(group["programs"])}}
                    for group in original_groups]
                return super()._make_ledger()
            checked_original = original_groups[0]
            program = checked_original["programs"][0]
            signatures = {"h0": list(original["h0"])}
            admitted = [{"id": "h0", "signature": list(original["h0"]),
                         "witness": {"kind": "original-programs",
                                     "programs": deepcopy(checked_original["programs"])}}]
            self._work.charge("exceptionBaseAdmissionCopies", base._scalar_count(admitted))
            for scope in SCOPES:
                for offset in (-1, 1):
                    self._work.charge("exceptionCandidateDescriptorCopies", 4 + len(program))
                    table = []
                    for index, value in enumerate(original["h0"]):
                        self._work.charge("exceptionGenerationCellAccesses")
                        self._work.charge("exceptionGenerationScopeComparisons", 2)
                        self._work.charge("exceptionGenerationArithmetic")
                        result = value + offset if index in (scope[0] + 3, scope[1] + 3) else value
                        self._work.charge("exceptionGenerationCellCopies")
                        table.append(result)
                    candidate = {"baseHypothesis": "h0", "baseProgram": list(program),
                                 "scope": list(scope), "offset": offset, "signature": table}
                    reason = _verify_candidate(candidate, checked_original,
                                               self._source["examples"], self._work)
                    self._work.charge("exceptionAuditCopies", base._scalar_count(candidate) + 2)
                    audit = {**deepcopy(candidate), "validationStatus": "rejected" if reason else "verified",
                             "reason": reason}
                    family["candidates"].append(audit)
                    if reason is not None:
                        continue
                    if any(_same_behavior(table, known, self._work) for known in signatures.values()):
                        audit.update(validationStatus="duplicate", reason="complete_behavior_duplicate")
                        continue
                    hypothesis = "h" + str(len(signatures))
                    witness = {key: deepcopy(candidate[key])
                               for key in ("baseHypothesis", "baseProgram", "scope", "offset")}
                    witness.update(kind="scoped-offset", sourceSHA256=self._source_sha,
                                   originalProjectionSHA256=family["originalProjectionSHA256"])
                    entry = {"id": hypothesis, "signature": list(table), "witness": witness}
                    self._work.charge("exceptionAdmissionCopies", base._scalar_count(entry) + len(table))
                    signatures[hypothesis] = list(table)
                    admitted.append(entry)
            if len(signatures) > 5:
                raise ValueError("bounded challenger family capacity exceeded")
            self._work.charge("exceptionCommitCopies", base._scalar_count(admitted))
            # No partially generated family reaches the host. Roll back this
            # assignment as well if inherited ledger construction exhausts work.
            self._groups = signatures
            ledger = super()._make_ledger()
            family["admittedGroups"] = admitted
            family.update(status="expanded" if len(signatures) > 1 else "no_consistent_alternative",
                          reason="verified_scoped_alternatives" if len(signatures) > 1 else "all_alternatives_rejected")
            return ledger
        except base.constructor.WorkLimit:
            self._groups = original
            family.update(status="work_limit", reason="atomic_family_not_admitted", admittedGroups=[])
            raise

    def _evidence(self, question_sha, index):
        evidence = super()._evidence(question_sha, index)
        if self._exception_method == "challenger":
            evidence["exceptionFamilySHA256"] = self._exception_family["familySHA256"]
            evidence["originalProjectionSHA256"] = self._exception_family["originalProjectionSHA256"]
        return evidence

    def snapshot(self):
        with self._lock:
            saved = super().snapshot()
            if self._exception_method == "challenger":
                saved["method"] = "challenger"
                saved["selectionMethod"] = "all_evidence"
                saved["exceptionFamily"] = deepcopy(self._exception_family)
                saved["exceptionFamilyBytes"] = len(base.encoded(self._exception_family))
            return saved
