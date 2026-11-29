"""Coverage priority from source-bound facts, with frozen baseline selectors.

Only the new arm's validation selector changes. Checked locations are counted
once from the inherited factual cache. Fraction priority is coverage, not
confidence. Hashing/serialization/report rendering are not full CPU accounting.
"""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "endpoint-coverage-2026-11-28"
METHODS = ("declared", "coverage", "all_evidence")
CAPACITIES = {"negative": 3, "nonnegative": 4}


def _verify_prior():
    manifest = json.loads((PREVIOUS / "completion.json").read_bytes())["fileSHA256"]
    path = PREVIOUS / "coverage.py"
    value = hashlib.sha256(path.read_bytes()).hexdigest()
    if value != manifest["coverage.py"]:
        raise ValueError("Completed coverage dependency changed")
    return {PREVIOUS.name + "/coverage.py": value}


_verify_prior()
_name = "all_evidence_frozen_coverage"
if _name in sys.modules:
    prior = sys.modules[_name]
    if Path(prior.__file__).resolve() != PREVIOUS / "coverage.py":
        raise ValueError("A different module occupies the frozen coverage name")
else:
    _spec = importlib.util.spec_from_file_location(_name, PREVIOUS / "coverage.py")
    prior = importlib.util.module_from_spec(_spec)
    sys.modules[_name] = prior
    try:
        _spec.loader.exec_module(prior)
    except Exception:
        del sys.modules[_name]
        raise
base = prior.base


def verify_dependencies():
    return {**_verify_prior(), **prior.verify_dependencies()}


class EvidenceCoverageEpisode(prior.CoverageEpisode):
    """Inherited checks and budget; new validation ranking reads all facts."""

    def __init__(self, source, reader, method="declared", expected_source=None,
                 work_limit=20000):
        if type(method) is not str or method not in METHODS:
            raise ValueError("unknown evidence-coverage method")
        verify_dependencies()
        # Initialization does not select a probe. The old constructor remains
        # unchanged, and the new method is set before any ask() can run.
        super().__init__(source, reader, "declared" if method == "all_evidence" else method,
                         expected_source, work_limit)
        self._coverage_method = method

    def _fraction_order(self, left, right):
        """Compare rational coverage with exact integer cross-products."""
        self._work.charge("evidenceFractionProducts", 2)
        a, b = left[0] * right[1], right[0] * left[1]
        self._work.charge("evidenceFractionComparisons")
        return -1 if a < b else 1 if a > b else 0

    def _coverage_before(self, plan):
        receipts = self._session.receipts
        evidence = {
            "sourceSHA256": self._source_sha,
            "questionSHA256": plan["questionSHA256"],
            "receiptPrefixSHA256": base.digest(receipts),
            "receiptCount": len(receipts),
            "checkedInputs": [], "regionCounts": {"negative": 0, "nonnegative": 0},
            "capacities": dict(CAPACITIES), "countsComplete": False,
            "leastCoveredRegion": None, "leastCoveredRegions": [],
            "leastCoveredRegionEligible": None,
            "selectedRegion": None, "selectedFraction": None,
            "comparisonRule": "minimum_fraction_then_declared_order",
        }
        plan["evidenceCoverage"] = evidence
        self._work.charge("evidenceCoverageMetadataCopies", 12)
        self._work.charge("evidenceReceiptReferences", len(receipts))
        for x in sorted(self._cache):
            self._work.charge("evidenceCacheScans")
            fact = self._cache[x]
            record = {"x": x, "origin": fact["origin"], "provenance": fact["provenance"]}
            self._work.charge("evidenceFactReferenceCopies", base._scalar_count(record))
            self._work.charge("evidenceRegionClassification")
            name = prior.region(x)
            self._work.charge("evidenceRegionCountUpdates")
            evidence["checkedInputs"].append(deepcopy(record))
            evidence["regionCounts"][name] += 1
        evidence["countsComplete"] = True
        counts = evidence["regionCounts"]
        order = self._fraction_order([counts["negative"], 3], [counts["nonnegative"], 4])
        least = (["negative"] if order < 0 else ["nonnegative"] if order > 0
                 else ["negative", "nonnegative"])
        self._work.charge("evidenceLeastRegionWrites", len(least) + 1)
        evidence["leastCoveredRegions"] = least
        evidence["leastCoveredRegion"] = least[0] if len(least) == 1 else "tied"
        return evidence

    def _select_validation(self, question, plan):
        if self._coverage_method != "all_evidence":
            return super()._select_validation(question, plan)
        evidence = self._coverage_before(plan)
        self._work.charge("endpointEligibleScans", len(plan["ports"]))
        eligible = [offer for offer in plan["ports"] if offer["eligible"]]
        self._work.charge("evidenceRegionEligibilityChecks", len(eligible))
        available = any(o["region"] in evidence["leastCoveredRegions"] for o in eligible)
        evidence["leastCoveredRegionEligible"] = available
        if not eligible:
            plan["rationale"] = "no_eligible_port"
            return None
        chosen, best = None, None
        for offer in eligible:
            name = offer["region"]
            self._work.charge("evidenceFractionLookups", 2)
            fraction = [evidence["regionCounts"][name], CAPACITIES[name]]
            self._work.charge("evidenceOfferPriorityCopies", 5)
            offer["coverageFraction"] = list(fraction)
            # This record is descriptive: compare its fraction rationally,
            # not as a lexicographic (numerator, denominator) tuple.
            offer["priority"] = {"fraction": list(fraction),
                                 "declaredIndex": offer["declaredIndex"]}
            if best is None or self._fraction_order(fraction, best) < 0:
                chosen, best = offer, fraction
        self._work.charge("evidenceSelectedCoverageCopies", 3)
        evidence["selectedRegion"] = chosen["region"]
        evidence["selectedFraction"] = list(best)
        plan["rationale"] = ("all_recorded_evidence" if available
                             else "least_available_region_fallback")
        return chosen["port"]

    def snapshot(self):
        with self._lock:
            saved = super().snapshot()
            traces = [p["evidenceCoverage"] for p in self._endpoint_plans
                      if "evidenceCoverage" in p]
            saved["allEvidenceStats"] = {
                "choicesStarted": len(traces),
                "completeCountSnapshots": sum(t["countsComplete"] for t in traces),
                "leastRegionAvailable": sum(t["leastCoveredRegionEligible"] is True for t in traces),
                "leastRegionUnavailable": sum(t["leastCoveredRegionEligible"] is False for t in traces),
                "setupReferences": sum(x["origin"] == "setup" for t in traces for x in t["checkedInputs"]),
                "receiptReferences": sum(x["origin"] == "receipt" for t in traces for x in t["checkedInputs"]),
            }
            return saved
