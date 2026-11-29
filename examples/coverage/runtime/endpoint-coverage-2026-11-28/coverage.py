"""Matched-budget endpoint selection with source-bound planning records.

Endpoint construction means evaluating permitted measurement plans, not making
new services or observations. All fact admission stays in the frozen Episode.
Plan evaluation/ranking and retirement reservations are charged. JSON/hash/view
rendering remains reporting overhead, not complete CPU or memory accounting.
"""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "shaped-memory-2026-11-27"
METHODS = ("declared", "local", "coverage")


def _verify_memory():
    manifest = json.loads((PREVIOUS / "completion.json").read_bytes())["fileSHA256"]
    path = PREVIOUS / "memory.py"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != manifest["memory.py"]:
        raise ValueError("Completed memory dependency changed")
    return {PREVIOUS.name + "/memory.py": actual}


_verify_memory()
_name = "endpoint_coverage_frozen_memory"
if _name in sys.modules:
    memory = sys.modules[_name]
    if Path(memory.__file__).resolve() != PREVIOUS / "memory.py":
        raise ValueError("A different module occupies the frozen memory name")
else:
    _spec = importlib.util.spec_from_file_location(_name, PREVIOUS / "memory.py")
    memory = importlib.util.module_from_spec(_spec)
    sys.modules[_name] = memory
    try:
        _spec.loader.exec_module(memory)
    except Exception:
        del sys.modules[_name]
        raise
base = memory.base


def verify_dependencies():
    return {**_verify_memory(), **memory.verify_dependencies()}


def region(x):
    return "negative" if x < 0 else "nonnegative"


class CoverageEpisode(memory.MemoryEpisode):
    """One host and one validation opportunity across at most six questions."""

    def __init__(self, source, reader, method="declared", expected_source=None,
                 work_limit=20000):
        if type(method) is not str or method not in METHODS:
            raise ValueError("unknown coverage method")
        verify_dependencies()
        self._coverage_method = method
        self._endpoint_plans = []
        self._pending_plan = None
        super().__init__(source, reader, "plain", expected_source, work_limit)

    def _question_digest(self, question):
        return base.digest({"sourceSHA256": self._source_sha,
                            "episodeId": self._episode_id, "question": question})

    def _make_plan(self, question, phase):
        question_sha = self._question_digest(question)
        ordinal = len(self._endpoint_plans) + 1
        plan = {
            "id": base.digest({"sourceSHA256": self._source_sha,
                               "questionSHA256": question_sha,
                               "ordinal": ordinal, "phase": phase}),
            "ordinal": ordinal, "sourceSHA256": self._source_sha,
            "questionId": question["id"], "questionSHA256": question_sha,
            "target": question["x"], "phase": phase, "method": self._coverage_method,
            "budgetBefore": self._budget(), "survivorsBefore": self._survivors(),
            "firstAttempt": None, "ports": [], "chosen": None,
            "rationale": None, "otherRegionEligible": None,
            "heatRounds": [], "heat": None, "status": "building",
            "dispatched": False,
        }
        self._endpoint_plans.append(plan)
        try:
            self._work.charge("endpointPlanMetadataCopies", 9)
            if self._steps:
                self._work.charge("endpointFirstAttemptLookups", 3)
                first = self._steps[0]
                x = self._port_inputs[first["port"]]
                plan["firstAttempt"] = {"port": first["port"], "x": x,
                                        "region": region(x),
                                        "receiptStatus": first["receipt"]["status"]}
            used = set(self._session.used_ports)
            for index, port in enumerate(self._source["ports"]):
                self._work.charge("endpointPortMetadataCopies", 4)
                self._work.charge("endpointEligibilityComparisons", 2)
                reasons = []
                if port["x"] == question["x"]:
                    reasons.append("current_target")
                if port["id"] in used:
                    reasons.append("previously_attempted")
                offer = {"port": port["id"], "x": port["x"], "region": region(port["x"]),
                         "declaredIndex": index, "eligible": not reasons,
                         "exclusionReasons": reasons, "predictions": [],
                         "distinctValues": [], "disagreement": None,
                         "priority": None, "retirement": None}
                plan["ports"].append(offer)
                if reasons:
                    continue
                for hypothesis_id in plan["survivorsBefore"]:
                    self._work.charge("endpointPredictionLookups")
                    value = self._groups[hypothesis_id][port["x"] + 3]
                    self._work.charge("endpointPredictionCopies", 2)
                    offer["predictions"].append({"hypothesis": hypothesis_id, "value": value})
                    seen = False
                    for previous in offer["distinctValues"]:
                        self._work.charge("endpointDistinctComparisons")
                        if previous == value:
                            seen = True
                            break
                    if not seen:
                        self._work.charge("endpointDistinctWrites")
                        offer["distinctValues"].append(value)
                offer["disagreement"] = len(offer["distinctValues"]) - 1
            plan["status"] = "ready"
            return plan
        except base.constructor.WorkLimit:
            self._retire_without_dispatch(plan, "work_limit")
            raise

    def _retire_without_dispatch(self, plan, reason):
        # Report-only cleanup after failure; no evidence or selection is made.
        plan.update(status="retired_without_dispatch", stopReason=reason,
                    budgetAfter=self._budget(), survivorsAfter=self._survivors(), eliminated=[])
        for offer in plan["ports"]:
            offer["retirement"] = "excluded" if not offer["eligible"] else reason
        if self._pending_plan is plan:
            self._pending_plan = None

    def _select_validation(self, question, plan):
        eligible = [offer for offer in plan["ports"] if offer["eligible"]]
        self._work.charge("endpointEligibleScans", len(plan["ports"]))
        if not eligible:
            plan["rationale"] = "no_eligible_port"
            return None
        if self._coverage_method == "declared":
            plan["rationale"] = "declared_order"
            for offer in eligible:
                self._work.charge("endpointPriorityWrites")
                offer["priority"] = [-offer["declaredIndex"]]
            return eligible[0]["port"]
        if self._coverage_method == "coverage" and plan["firstAttempt"] is not None:
            anchor = plan["firstAttempt"]["region"]
            different = []
            for offer in eligible:
                self._work.charge("endpointRegionComparisons")
                opposite = offer["region"] != anchor
                self._work.charge("endpointPriorityWrites", 2)
                offer["priority"] = [int(opposite), -offer["declaredIndex"]]
                if opposite:
                    different.append(offer)
            plan["otherRegionEligible"] = bool(different)
            plan["rationale"] = "different_region" if different else "declared_fallback"
            return (different or eligible)[0]["port"]
        heat = self._spread_heat(question["x"], plan)
        plan["rationale"] = "local_relevance"
        chosen, best = None, None
        for offer in eligible:
            self._work.charge("endpointPriorityHeatLookups")
            self._work.charge("endpointPriorityWrites", 3)
            priority = (offer["disagreement"], heat[offer["x"] + 3], -offer["declaredIndex"])
            offer["priority"] = list(priority)
            if best is not None:
                self._work.charge("endpointPriorityComparisons")
            if best is None or priority > best:
                chosen, best = offer["port"], priority
        return chosen

    def _next_probe(self, question):
        plan = self._make_plan(question, "resolution")
        try:
            port_id = super()._next_probe(question)
            plan.update(chosen=port_id, rationale="unchanged_adaptive_resolution")
            if port_id is None:
                self._retire_without_dispatch(plan, "resolution_has_no_probe")
            else:
                plan["status"] = "selected"
                self._pending_plan = plan
            return port_id
        except (base.constructor.WorkLimit, self._planner.WorkLimit):
            self._retire_without_dispatch(plan, "work_limit")
            raise

    def _attempt(self, port_id, question, question_sha, phase):
        plan = self._pending_plan
        if (plan is None or plan["chosen"] != port_id or plan["questionSHA256"] != question_sha
                or plan["phase"] != phase):
            raise ValueError("attempt does not match its source-bound endpoint plan")
        try:
            # Reserve retirement fields, comparisons and per-offer lifecycle
            # updates BEFORE the inherited dispatch/cache reservation.
            self._work.charge("endpointRetirementReservations",
                              len(plan["ports"]) + 2 * len(plan["survivorsBefore"]) + 8)
            receipt, consistent = super()._attempt(port_id, question, question_sha, phase)
        except base.constructor.WorkLimit:
            self._retire_without_dispatch(plan, "work_limit_before_dispatch")
            raise
        after = self._survivors()
        plan.update(status="retired_after_dispatch", dispatched=True,
                    receiptSequence=receipt["sequence"], receiptSHA256=receipt["evidenceSHA256"],
                    receiptStatus=receipt["status"], consistent=consistent,
                    survivorsAfter=after,
                    eliminated=[h for h in plan["survivorsBefore"] if h not in after],
                    budgetAfter=self._budget())
        if receipt["status"] == "accepted":
            plan["measuredValue"] = receipt["value"]
        for offer in plan["ports"]:
            offer["retirement"] = ("dispatched" if offer["port"] == port_id else
                                   "excluded" if not offer["eligible"] else "not_selected_this_plan")
        self._steps[-1]["endpointPlanId"] = plan["id"]
        self._pending_plan = None
        return receipt, consistent

    def _check_once(self, question, question_sha, index, decision):
        trigger = self._trigger
        trigger.update(consumed=True, opportunityIndex=index, questionId=question["id"],
                       schedule="use_remaining_once", stopReason=None)
        if self._session.remaining <= 0:
            trigger.update(reason="skipped", skipReason="no_remaining_budget",
                           stopReason="no_remaining_budget")
            return decision
        while self._session.remaining > 0:
            plan = None
            try:
                plan = self._make_plan(question, "validation")
                chosen = self._select_validation(question, plan)
                plan["chosen"] = chosen
                if chosen is None:
                    self._retire_without_dispatch(plan, "no_eligible_port")
                    trigger.update(reason="stopped", skipReason="no_eligible_port",
                                   stopReason="no_eligible_port")
                    return decision
                plan["status"] = "selected"
                self._pending_plan = plan
                receipt, consistent = self._attempt(chosen, question, question_sha, "validation")
            except (base.constructor.WorkLimit, self._planner.WorkLimit):
                if plan is not None and plan["status"] not in ("retired_after_dispatch", "retired_without_dispatch"):
                    self._retire_without_dispatch(plan, "work_limit")
                trigger.update(reason="stopped" if trigger["attempts"] else "skipped",
                               skipReason="work_limit", stopReason="work_limit")
                return decision
            trigger["attempts"] += 1
            trigger["lastReceiptStatus"] = receipt["status"]
            if receipt["status"] == "accepted":
                trigger["acceptedTransport"] += 1
                if not consistent:
                    trigger["contradictions"] += 1
                    trigger.update(reason="contradiction", stopReason="contradiction")
                    return {"status": "contradiction"}
                trigger["consistentReadings"] += 1
                trigger["noAcceptedValidation"] = False
                assert set(self._survivors()) <= set(plan["survivorsBefore"])
                assert decision["status"] == "conditional"
            elif receipt["status"] == "unavailable":
                trigger["unavailable"] += 1
            elif receipt["status"] == "read-error":
                trigger["readErrors"] += 1
            else:
                trigger["invalid"] += 1
        trigger.update(reason="completed", stopReason="observation_allowance_exhausted")
        return decision

    def snapshot(self):
        with self._lock:
            saved = super().snapshot()
            # The inherited memory selector is not invoked in this experiment.
            saved.pop("memoryStrategy", None)
            saved.pop("memorySelections", None)
            attempted = {region(self._port_inputs[s["port"]]) for s in self._steps}
            observed = {region(self._port_inputs[s["port"]]) for s in self._steps
                        if s["receipt"]["status"] == "accepted"}
            stats = {
                "plansCreated": len(self._endpoint_plans),
                "resolutionPlans": sum(p["phase"] == "resolution" for p in self._endpoint_plans),
                "validationPlans": sum(p["phase"] == "validation" for p in self._endpoint_plans),
                "dispatchedPlans": sum(p["dispatched"] for p in self._endpoint_plans),
                "eligibleOffers": sum(o["eligible"] for p in self._endpoint_plans for o in p["ports"]),
                "predictionCells": sum(len(o["predictions"]) for p in self._endpoint_plans for o in p["ports"]),
                "oppositeRegionFeasible": sum(p["otherRegionEligible"] is True for p in self._endpoint_plans),
                "oppositeRegionFallback": sum(p["otherRegionEligible"] is False for p in self._endpoint_plans),
                "attemptedRegionCount": len(attempted), "observedRegionCount": len(observed),
            }
            saved.update(method=self._coverage_method, coverageMethod=self._coverage_method,
                         endpointPlans=deepcopy(self._endpoint_plans), planStats=stats,
                         endpointPlanBytes=len(base.encoded(self._endpoint_plans)),
                         attemptedRegions=sorted(attempted), observedRegions=sorted(observed))
            return saved
