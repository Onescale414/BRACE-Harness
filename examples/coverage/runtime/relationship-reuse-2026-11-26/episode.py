"""A bounded relationship episode with persistent facts and changing targets.

The frozen host is a consistency ledger, permanently asking group=0. That marker
is never a user answer. Current answers and planning tables come from checked
full-domain signatures. Only the current question is passed to ask(); there is
no future-stream input. Published responses and all inspection results detach
their data, so subsequent evidence cannot rewrite an earlier release.

Charged work covers source/task/table copies, question and cache access, target
lookups/comparisons, planner accesses, port selection, and reserved receipt/cache
processing. Raw schema checks, hashing, serialization, reporting snapshots and
general Python allocation are not full CPU accounting. Receipt processing is
reserved before dispatch, including failed attempts, so budget exhaustion can
never lose an accepted measured fact.
"""

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets
import sys
import threading


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "relationship-construction-2026-11-26"
PROTOCOL = ROOT.parent / "protocol-routing-2026-11-26"
METHODS = ("ordinary", "check_once")
DOMAIN = tuple(range(-3, 4))
OPERATIONS = ("add1", "sub1", "double", "square")


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def verify_dependencies():
    checks = {}
    for directory, names in (
        (PREVIOUS, ("constructor.py", "projection.py", "experiment.py")),
        (PROTOCOL, ("host.py", "planner.py")),
    ):
        manifest = json.loads((directory / "completion.json").read_bytes())["fileSHA256"]
        for name in names:
            actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
            if actual != manifest[name]:
                raise ValueError("Completed dependency changed: " + str(directory / name))
            checks[directory.name + "/" + name] = actual
    return checks


verify_dependencies()
for _name in ("constructor", "projection"):
    if _name in sys.modules and Path(sys.modules[_name].__file__).resolve() != PREVIOUS / (_name + ".py"):
        raise ValueError("A different module occupies a frozen dependency name: " + _name)
_module_name = "relationship_reuse_previous_experiment"
if _module_name in sys.modules:
    previous = sys.modules[_module_name]
else:
    _module_spec = importlib.util.spec_from_file_location(_module_name, PREVIOUS / "experiment.py")
    previous = importlib.util.module_from_spec(_module_spec)
    sys.modules[_module_name] = previous
    _module_spec.loader.exec_module(previous)
constructor, projection = previous.constructor, previous.projection


def _keys(value, fields, label):
    if (type(value) is not dict or any(type(key) is not str for key in value)
            or set(value) != fields):
        raise ValueError(label + " must contain exactly the declared fields")


def _text(value):
    return type(value) is str and bool(value)


def _integer(value):
    return type(value) is int and abs(value) <= 10000


def _validate_source(source):
    _keys(source, {"id", "examples", "domain", "operations", "maxLength", "ports"}, "source")
    if not _text(source["id"]):
        raise ValueError("source id must be a nonempty string")
    if (type(source["domain"]) is not list or len(source["domain"]) != 7
            or any(type(x) is not int for x in source["domain"])
            or tuple(source["domain"]) != DOMAIN):
        raise ValueError("source domain must be the seven declared integers")
    if (type(source["operations"]) is not list
            or any(type(op) is not str for op in source["operations"])
            or tuple(source["operations"]) != OPERATIONS):
        raise ValueError("source operations must be the fixed ordered grammar")
    if type(source["maxLength"]) is not int or source["maxLength"] != 3:
        raise ValueError("source maxLength must be exactly 3")
    if type(source["examples"]) is not list or len(source["examples"]) != 2:
        raise ValueError("source requires exactly two checked examples")
    example_inputs = set()
    for example in source["examples"]:
        _keys(example, {"x", "y"}, "example")
        if not _integer(example["x"]) or example["x"] not in DOMAIN or not _integer(example["y"]):
            raise ValueError("checked examples require domain inputs and bounded integer outputs")
        if example["x"] in example_inputs:
            raise ValueError("checked example inputs must be distinct")
        example_inputs.add(example["x"])
    if type(source["ports"]) is not list or len(source["ports"]) != 5:
        raise ValueError("source requires all five non-setup ports")
    port_ids, port_inputs = set(), set()
    for port in source["ports"]:
        _keys(port, {"id", "label", "x"}, "port")
        if not _text(port["id"]) or not _text(port["label"]):
            raise ValueError("port identifiers and labels must be nonempty strings")
        if port["id"] in port_ids:
            raise ValueError("port identifiers must be unique")
        if (not _integer(port["x"]) or port["x"] not in DOMAIN
                or port["x"] in example_inputs or port["x"] in port_inputs):
            raise ValueError("ports must cover distinct non-setup domain inputs")
        port_ids.add(port["id"])
        port_inputs.add(port["x"])
    if port_inputs != set(DOMAIN) - example_inputs:
        raise ValueError("all non-setup domain inputs must be present")
    if len(encoded(source)) > 32768:
        raise ValueError("serialized source exceeds 32 KiB")


def _validate_question(question):
    _keys(question, {"id", "x"}, "question")
    if not _text(question["id"]):
        raise ValueError("question id must be a nonempty string")
    if not _integer(question["x"]) or question["x"] not in DOMAIN:
        raise ValueError("question input must be a strict domain integer")
    if len(encoded(question)) > 32768:
        raise ValueError("serialized question exceeds 32 KiB")


def _scalar_count(value):
    if type(value) is dict:
        return sum(_scalar_count(item) for item in value.values())
    if type(value) is list:
        return sum(_scalar_count(item) for item in value)
    return 1


def _zero_host():
    return {"portCalls": 0, "fullChecks": 0, "predictionEvaluations": 0,
            "answerEvaluations": 0, "specValidationValues": 0}


class Episode:
    """Construct once, then receive at most six valid unique question IDs."""

    def __init__(self, source, reader, method, expected_source=None, work_limit=20000):
        if type(method) is not str or method not in METHODS:
            raise ValueError("unknown episode method")
        if not callable(reader):
            raise TypeError("reader must be callable")
        verify_dependencies()
        _validate_source(source)
        self._source_bytes = encoded(source)
        self._source_sha = hashlib.sha256(self._source_bytes).hexdigest()
        if expected_source is not None and expected_source != self._source_sha:
            raise ValueError("bound source does not match")
        self._source_id = source["id"]
        self._method = method
        self._episode_id = secrets.token_hex(16)
        self._lock = threading.RLock()
        self._asking = False
        self._work = constructor.Work(work_limit)
        self._host_module, self._planner = previous.frozen_modules()
        self._source = None
        self._proposal = self._representation = self._ledger_spec = self._session = None
        self._groups, self._port_inputs, self._cache = {}, {}, {}
        self._questions, self._responses, self._steps, self._evidence_snapshots = [], [], [], []
        self._question_ids = set()
        self._planning = self._planner.Work().snapshot()
        self._quarantined = False
        self._initialization_status, self._initialization_reason = "not_started", None
        self._trigger = {
            "enabled": method == "check_once", "consumed": False,
            "opportunityIndex": None, "questionId": None, "attempts": 0,
            "acceptedTransport": 0, "consistentReadings": 0, "contradictions": 0,
            "unavailable": 0, "invalid": 0, "readErrors": 0,
            "skipReason": None, "reason": "not_triggered",
            "noAcceptedValidation": True, "guaranteeUpgraded": False,
        }
        try:
            self._work.charge("sourceScalarCopies", _scalar_count(source))
            self._source = json.loads(self._source_bytes)
            # Reserve both checked-value accesses plus the write for both facts.
            self._work.charge("setupCacheProcessing", 6)
            for index, example in enumerate(self._source["examples"]):
                self._cache[example["x"]] = {
                    "x": example["x"], "value": example["y"], "origin": "setup",
                    "provenance": {"origin": "setup", "setupIndex": index,
                                   "sourceSHA256": self._source_sha},
                }
            self._work.charge("portBindingCopies", 10)
            self._port_inputs = {port["id"]: port["x"] for port in self._source["ports"]}
            anchor = self._source["ports"][0]
            task = {key: self._source[key] for key in ("id", "examples", "domain", "operations", "maxLength")}
            task["target"] = anchor["x"]
            task["ports"] = self._source["ports"][1:]
            self._work.charge("constructionTaskCopies", _scalar_count(task))
            task = deepcopy(task)
            self._initialization_status = "construction"
            self._proposal = constructor.build(task, "prefix", self._work)
            task["id"] += ":" + self._source_sha
            self._initialization_status = "projection"
            self._representation = projection.project(task, self._proposal, self._work)
            self._initialization_status = self._representation["status"]
            if self._initialization_status == "ready":
                self._groups = {"h" + str(index): group["signature"]
                                for index, group in enumerate(self._representation["groups"])}
                self._ledger_spec = self._make_ledger()
                if len(encoded(self._ledger_spec)) > 32768:
                    self._initialization_status = "representation_capacity"
                    self._ledger_spec = None
                else:
                    self._session = self._host_module.ProbeSession(self._ledger_spec, reader)
        except constructor.WorkLimit:
            self._initialization_status = "work_limit"
            self._initialization_reason = "construction_or_projection_work_limit"
            # An unfinished projection/ledger is not a usable candidate family.
            self._session = None
            self._ledger_spec = None

    def _make_ledger(self):
        ports = []
        for port in self._source["ports"]:
            self._work.charge("ledgerMetadataCopies", 2)
            ports.append({"id": port["id"], "label": port["label"]})
        hypotheses = []
        for hypothesis_id, signature in self._groups.items():
            predictions = {}
            for port in self._source["ports"]:
                self._work.charge("ledgerTableCopies")
                predictions[port["id"]] = signature[port["x"] + 3]
            hypotheses.append({"id": hypothesis_id, "answers": {"value": 0, "group": 0},
                               "predictions": predictions})
        return {"id": self._source_id + ":" + self._source_sha + ":ledger",
                "coverage": "unconfirmed", "question": "group", "ports": ports,
                "hypotheses": hypotheses}

    def _host_counts(self):
        return self._session.counts if self._session else _zero_host()

    def _survivors(self):
        return self._session.live_ids if self._session else []

    def _budget(self):
        host = self._host_counts()
        return {"portAttemptsUsed": host["portCalls"], "receiptChecksUsed": host["fullChecks"],
                "remaining": self._session.remaining if self._session else 2,
                "workUsed": self._work.used, "workRemaining": self._work.remaining,
                "workLimit": self._work.limit}

    def _consensus(self, x):
        if self._quarantined:
            return {"status": "contradiction"}
        live = self._survivors()
        if not live:
            return {"status": self._initialization_status}
        first, agrees = None, True
        for index, hypothesis_id in enumerate(live):
            self._work.charge("queryAnswerLookups")
            value = self._groups[hypothesis_id][x + 3]
            if index == 0:
                first = value
            else:
                self._work.charge("queryAnswerComparisons")
                if value != first:
                    agrees = False
        if agrees:
            return {"status": "conditional", "value": first,
                    "condition": "If the true world belongs to the retained family and observations are faithful."}
        return {"status": "unresolved"}

    def _planning_spec(self, question):
        available = []
        used = set(self._session.used_ports)
        for port in self._source["ports"]:
            self._work.charge("planningPortScans")
            if port["x"] != question["x"] and port["id"] not in used:
                self._work.charge("planningMetadataCopies", 2)
                available.append({"id": port["id"], "label": port["label"]})
        hypotheses = []
        for hypothesis_id in self._survivors():
            self._work.charge("planningTableCopies")
            answer = self._groups[hypothesis_id][question["x"] + 3]
            predictions = {}
            for port in available:
                self._work.charge("planningTableCopies")
                predictions[port["id"]] = self._groups[hypothesis_id][self._port_inputs[port["id"]] + 3]
            hypotheses.append({"id": hypothesis_id, "answers": {"value": answer, "group": 0},
                               "predictions": predictions})
        return {"id": self._ledger_spec["id"], "coverage": "unconfirmed", "question": "value",
                "ports": available, "hypotheses": hypotheses}

    def _next_probe(self, question):
        spec = self._planning_spec(question)
        allowance = self._planner.Work(limit=self._work.remaining)
        try:
            # Attempted ports are absent from this temporary specification.
            return self._planner.next_probe(spec, self._survivors(), [], self._session.remaining, allowance)
        finally:
            actual = allowance.snapshot()
            self._work.charge("routingTableLookups", actual["tableLookups"])
            for name, amount in actual.items():
                self._planning[name] += amount

    def _attempt(self, port_id, question, question_sha, phase):
        self._work.charge("episodePortLookups")
        x = self._port_inputs[port_id]
        assert x != question["x"], "current target probing is forbidden"
        assert port_id not in self._session.used_ports, "attempted ports cannot repeat"
        # Reserve accepted-value access and cache insertion even if the transport
        # fails. No charged operation follows the dispatch before durable storage.
        self._work.charge("receiptProcessingReservations", 2)
        before_dispatch = self._work.used
        sequence = self._session.counts["portCalls"] + 1
        request_id = self._episode_id + ":" + question_sha + ":" + str(sequence)
        receipt = self._session.probe(port_id, request_id)
        consistent = receipt["status"] == "accepted" and bool(self._session.live_ids)
        if receipt["status"] == "accepted":
            self._cache[x] = {
                "x": x, "value": receipt["value"], "origin": "receipt",
                "provenance": {"origin": "receipt", "receiptSHA256": receipt["evidenceSHA256"],
                               "sequence": receipt["sequence"], "port": port_id,
                               "requestId": receipt["requestId"], "questionId": question["id"],
                               "questionSHA256": question_sha, "sourceSHA256": self._source_sha},
            }
            if not consistent:
                self._quarantined = True
        self._steps.append({"questionId": question["id"], "target": question["x"],
                            "questionSHA256": question_sha, "phase": phase, "port": port_id,
                            "receipt": receipt, "consistent": consistent,
                            "workUsedBeforeDispatch": before_dispatch})
        return receipt, consistent

    def _check_once(self, question, question_sha, index, decision):
        trigger = self._trigger
        trigger["consumed"] = True
        trigger["opportunityIndex"] = index
        trigger["questionId"] = question["id"]
        before_live = set(self._survivors())
        if self._session.remaining <= 0:
            trigger.update(reason="skipped", skipReason="no_remaining_budget")
            return decision
        try:
            chosen = None
            used = set(self._session.used_ports)
            for port in self._source["ports"]:
                self._work.charge("checkSelectionPortScans")
                if port["id"] not in used and port["x"] != question["x"]:
                    chosen = port["id"]
                    break
            if chosen is None:
                trigger.update(reason="skipped", skipReason="no_eligible_port")
                return decision
            receipt, consistent = self._attempt(chosen, question, question_sha, "check_once")
            trigger["attempts"] = 1
            if receipt["status"] == "accepted":
                trigger["acceptedTransport"] = 1
                if not consistent:
                    trigger["contradictions"] = 1
                    trigger["reason"] = "contradiction"
                    return {"status": "contradiction"}
                trigger["consistentReadings"] = 1
                trigger["noAcceptedValidation"] = False
                trigger["reason"] = "consistent"
                # Filtering a nonempty subset of an already unanimous family
                # cannot alter that current value; never use the ledger marker.
                assert set(self._survivors()) <= before_live
                assert decision["status"] == "conditional"
            elif receipt["status"] == "unavailable":
                trigger.update(unavailable=1, reason="unavailable")
            elif receipt["status"] == "read-error":
                trigger.update(readErrors=1, reason="read_error")
            else:
                trigger.update(invalid=1, reason="invalid_receipt")
            return decision
        except constructor.WorkLimit:
            # The opportunity is consumed. The already derived unanimous value
            # remains valid if selection cannot afford a dispatch.
            trigger.update(reason="skipped", skipReason="work_limit")
            return decision

    def _evaluate(self, question, question_sha, index):
        self._work.charge("questionAccesses", 2)
        self._work.charge("cacheAccesses")
        fact = self._cache.get(question["x"])
        if fact is not None:
            return {"status": "observed", "value": fact["value"], "origin": fact["origin"],
                    "provenance": deepcopy(fact["provenance"])}
        if self._quarantined:
            return {"status": "contradiction"}
        if self._session is None:
            return {"status": self._initialization_status, "reason": self._initialization_reason}
        decision = self._consensus(question["x"])
        while decision["status"] == "unresolved" and self._session.remaining > 0:
            port_id = self._next_probe(question)
            if port_id is None:
                break
            self._attempt(port_id, question, question_sha, "resolution")
            decision = self._consensus(question["x"])
        if (decision["status"] == "conditional" and self._method == "check_once"
                and index >= 1 and not self._trigger["consumed"]):
            decision = self._check_once(question, question_sha, index, decision)
        return decision

    def _evidence(self, question_sha, index):
        return {
            "sourceSHA256": self._source_sha, "questionSHA256": question_sha, "index": index,
            "ledgerSpecSHA256": digest(self._ledger_spec) if self._ledger_spec is not None else None,
            "setupExamples": json.loads(self._source_bytes)["examples"],
            "receipts": self._session.receipts if self._session else [],
            "cacheEvidence": [deepcopy(self._cache[x]) for x in sorted(self._cache)],
            "survivors": self._survivors(), "quarantined": self._quarantined,
            "host": self._host_counts(), "budget": self._budget(),
        }

    def _invalid(self, reason):
        return {"status": "invalid_question", "reason": reason,
                "index": len(self._questions), "sourceSHA256": self._source_sha,
                "budget": self._budget()}

    def ask(self, question):
        """Publish one answer; invalid/duplicate/excess requests change no state."""
        with self._lock:
            try:
                _validate_question(question)
            except ValueError as error:
                return self._invalid(str(error))
            if self._asking:
                return self._invalid("a question is already being processed")
            if question["id"] in self._question_ids:
                return self._invalid("duplicate question id")
            if len(self._questions) >= 6:
                return self._invalid("episode question capacity reached")
            checked = deepcopy(question)
            index = len(self._questions)
            question_sha = digest({"sourceSHA256": self._source_sha, "episodeId": self._episode_id,
                                   "question": checked})
            self._question_ids.add(checked["id"])
            self._questions.append(checked)
            self._asking = True
            try:
                try:
                    decision = self._evaluate(checked, question_sha, index)
                except (constructor.WorkLimit, self._planner.WorkLimit):
                    decision = {"status": "work_limit", "reason": "episode_work_limit"}
                evidence = self._evidence(question_sha, index)
                evidence_hash = digest(evidence)
                response = {"index": index, "question": deepcopy(checked), **decision,
                            "sourceSHA256": self._source_sha, "questionSHA256": question_sha,
                            "evidenceSnapshotHash": evidence_hash, "budget": self._budget(),
                            "survivors": self._survivors(), "quarantined": self._quarantined}
                self._evidence_snapshots.append({"hash": evidence_hash, "evidence": evidence})
                self._responses.append(deepcopy(response))
                return deepcopy(response)
            finally:
                self._asking = False

    def snapshot(self):
        """Return detached reporting state without spending execution allowance."""
        with self._lock:
            return deepcopy({
                "episode": self._source_id, "sourceId": self._source_id, "method": self._method,
                "episodeId": self._episode_id, "sourceSHA256": self._source_sha,
                "sourceTaskSHA256": self._source_sha, "source": json.loads(self._source_bytes),
                "setupExamples": 2, "initializationStatus": self._initialization_status,
                "initializationReason": self._initialization_reason,
                "ledgerAdmitted": self._session is not None,
                "proposal": self._proposal, "representation": self._representation,
                "ledgerSpec": self._ledger_spec, "survivors": self._survivors(),
                "questions": self._questions, "responses": self._responses, "steps": self._steps,
                "receipts": self._session.receipts if self._session else [],
                "host": self._host_counts(), "work": self._work.snapshot(),
                "workUsed": self._work.used, "workRemaining": self._work.remaining,
                "planning": self._planning, "trigger": self._trigger,
                "cacheEvidence": [self._cache[x] for x in sorted(self._cache)],
                "evidenceSnapshots": self._evidence_snapshots, "quarantined": self._quarantined,
                "representationBytes": len(encoded(self._representation)) if self._representation else 0,
                "ledgerSpecBytes": len(encoded(self._ledger_spec)) if self._ledger_spec else 0,
                "budget": self._budget(),
            })
