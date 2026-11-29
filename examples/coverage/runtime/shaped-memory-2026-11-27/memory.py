"""Evidence-shaped memory view and one bounded probe-priority experiment.

The frozen Episode still owns construction, exact checking, facts, quarantine,
history and the shared budget. Heat changes selection only; it never supplies a
fact or modifies a prediction. Matrix/trace rendering, serialization and hashes
are reporting work outside the charged algorithm units, as in the parent.
"""

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "relationship-reuse-2026-11-26"
STRATEGIES = ("plain", "spread")


def _verify_episode():
    manifest = json.loads((PREVIOUS / "completion.json").read_bytes())
    path = PREVIOUS / "episode.py"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != manifest["fileSHA256"]["episode.py"]:
        raise ValueError("Completed episode dependency changed")
    return {PREVIOUS.name + "/episode.py": actual}


_verify_episode()
_module_name = "shaped_memory_frozen_episode"
if _module_name in sys.modules:
    base = sys.modules[_module_name]
    if Path(base.__file__).resolve() != PREVIOUS / "episode.py":
        raise ValueError("A different module occupies the frozen episode name")
else:
    _spec = importlib.util.spec_from_file_location(_module_name, PREVIOUS / "episode.py")
    base = importlib.util.module_from_spec(_spec)
    sys.modules[_module_name] = base
    try:
        _spec.loader.exec_module(base)
    except Exception:
        del sys.modules[_module_name]
        raise


def verify_dependencies():
    return {**_verify_episode(), **base.verify_dependencies()}


class MemoryEpisode(base.Episode):
    """Same episode contract, with a detached matrix and optional heat ranking."""

    def __init__(self, source, reader, strategy="plain", expected_source=None,
                 work_limit=20000):
        if type(strategy) is not str or strategy not in STRATEGIES:
            raise ValueError("strategy must be plain or spread")
        verify_dependencies()
        self._memory_strategy = strategy
        self._memory_selections = []
        super().__init__(source, reader, "check_once", expected_source, work_limit)

    def _spread_heat(self, target, trace):
        size = len(base.DOMAIN)
        self._work.charge("spreadHeatInitialWrites", size + 1)
        heat = [0] * size
        heat[target + 3] = 32
        trace["heatRounds"].append(list(heat))
        for _ in range(2):
            self._work.charge("spreadHeatRoundInitialWrites", size)
            following = [0] * size
            for index in range(size):
                self._work.charge("spreadHeatCellLookups",
                                  1 + int(index > 0) + int(index + 1 < size))
                center = heat[index]
                left = heat[index - 1] if index else 0
                right = heat[index + 1] if index + 1 < size else 0
                self._work.charge("spreadHeatArithmetic", 4)
                self._work.charge("spreadHeatCellWrites")
                following[index] = (2 * center + left + right) // 4
            heat = following  # Synchronous: never read this round's writes.
            trace["heatRounds"].append(list(heat))
        trace["heat"] = list(heat)
        return heat

    def _choose(self, question, trace):
        used = set(self._session.used_ports)
        if self._memory_strategy == "plain":
            # Same charged selection work and stopping point as frozen Episode.
            for index, port in enumerate(self._source["ports"]):
                self._work.charge("checkSelectionPortScans")
                if port["id"] not in used and port["x"] != question["x"]:
                    trace["scores"].append({"port": port["id"], "x": port["x"],
                                            "priority": [-index]})
                    return port["id"]
            return None

        heat = self._spread_heat(question["x"], trace)
        chosen, best = None, None
        live = self._survivors()
        for index, port in enumerate(self._source["ports"]):
            self._work.charge("checkSelectionPortScans")
            self._work.charge("spreadPortEligibilityComparisons", 2)
            if port["id"] in used or port["x"] == question["x"]:
                continue
            outputs = []
            for hypothesis_id in live:
                self._work.charge("spreadPredictionCellLookups")
                value = self._groups[hypothesis_id][port["x"] + 3]
                seen = False
                for known in outputs:
                    self._work.charge("spreadPredictionComparisons")
                    if value == known:
                        seen = True
                        break
                if not seen:
                    self._work.charge("spreadDistinctValueWrites")
                    outputs.append(value)
            self._work.charge("spreadPriorityHeatLookups")
            score = (len(outputs) - 1, heat[port["x"] + 3], -index)
            trace["scores"].append({"port": port["id"], "x": port["x"],
                                    "distinctPredictions": list(outputs),
                                    "priority": list(score)})
            if best is not None:
                self._work.charge("spreadPriorityComparisons")
            if best is None or score > best:
                chosen, best = port["id"], score
        return chosen

    def _check_once(self, question, question_sha, index, decision):
        trigger = self._trigger
        trigger.update(consumed=True, opportunityIndex=index, questionId=question["id"])
        trace = {"strategy": self._memory_strategy, "questionId": question["id"],
                 "questionSHA256": question_sha, "target": question["x"],
                 "columns": list(base.DOMAIN), "heatRounds": [], "heat": None,
                 "scores": [], "chosen": None, "status": "selecting"}
        self._memory_selections.append(trace)
        before_live = set(self._survivors())
        if self._session.remaining <= 0:
            trigger.update(reason="skipped", skipReason="no_remaining_budget")
            trace.update(status="skipped", reason="no_remaining_budget")
            return decision
        try:
            chosen = self._choose(question, trace)
            trace["chosen"] = chosen
            if chosen is None:
                trigger.update(reason="skipped", skipReason="no_eligible_port")
                trace.update(status="skipped", reason="no_eligible_port")
                return decision
            receipt, consistent = self._attempt(chosen, question, question_sha, "check_once")
            trigger["attempts"] = 1
            trace.update(status="attempted", receiptStatus=receipt["status"],
                         consistent=consistent)
            if receipt["status"] == "accepted":
                trigger["acceptedTransport"] = 1
                if not consistent:
                    trigger.update(contradictions=1, reason="contradiction")
                    return {"status": "contradiction"}
                trigger.update(consistentReadings=1, noAcceptedValidation=False,
                               reason="consistent")
                assert set(self._survivors()) <= before_live
                assert decision["status"] == "conditional"
            elif receipt["status"] == "unavailable":
                trigger.update(unavailable=1, reason="unavailable")
            elif receipt["status"] == "read-error":
                trigger.update(readErrors=1, reason="read_error")
            else:
                trigger.update(invalid=1, reason="invalid_receipt")
            return decision
        except base.constructor.WorkLimit:
            trigger.update(reason="skipped", skipReason="work_limit")
            trace.update(status="skipped", reason="work_limit")
            return decision

    def matrix(self):
        """Return a detached evidence view; rejected rows remain visible.

        Rows appear only after admission. An incomplete/capacity-limited model
        is not mislabeled rejected. Cell values are predictions, even when they
        happen to match a measured fact; measured values have their own field.
        """
        with self._lock:
            live = set(self._survivors())
            rows = []
            groups = self._representation["groups"] if self._session is not None else []
            assert len(groups) <= 8
            for index, group in enumerate(groups):
                hypothesis_id = "h" + str(index)
                cells = []
                for column, x in enumerate(base.DOMAIN):
                    predicted = group["signature"][column]
                    fact = self._cache.get(x)
                    cell = {"x": x, "predicted": predicted, "status": "unobserved"}
                    if fact is not None:
                        cell.update(measured=fact["value"],
                                    status="matching" if predicted == fact["value"] else "contradicting")
                    cells.append(cell)
                rows.append({"id": hypothesis_id, "signature": list(group["signature"]),
                             "programs": deepcopy(group["programs"]),
                             "status": "live" if hypothesis_id in live else "rejected",
                             "cells": cells})
            return deepcopy({"sourceSHA256": self._source_sha, "columns": list(base.DOMAIN),
                             "facts": [self._cache[x] for x in sorted(self._cache)],
                             "rows": rows, "initializationStatus": self._initialization_status,
                             "quarantined": self._quarantined})

    def snapshot(self):
        with self._lock:
            saved = super().snapshot()
            saved["memoryStrategy"] = self._memory_strategy
            saved["memorySelections"] = deepcopy(self._memory_selections)
            return saved
