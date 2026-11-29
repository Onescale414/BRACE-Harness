"""Opt-in in-process entry over an unchanged, bounded checking episode."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import threading


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "bounded-exception-challenger-2026-11-28"
ENTRY_POLICY = "optional-scoped-challenger-v1"


def _verify_runtime():
    manifest = json.loads((PREVIOUS / "completion.json").read_bytes())["fileSHA256"]
    actual = hashlib.sha256((PREVIOUS / "challenger.py").read_bytes()).hexdigest()
    if actual != manifest["challenger.py"]:
        raise ValueError("Completed challenger dependency changed")
    return {PREVIOUS.name + "/challenger.py": actual}


_verify_runtime()
_name = "optional_entry_frozen_challenger"
if _name in sys.modules:
    runtime = sys.modules[_name]
    if Path(runtime.__file__).resolve() != PREVIOUS / "challenger.py":
        raise ValueError("A different module occupies the protected challenger name")
else:
    _spec = importlib.util.spec_from_file_location(_name, PREVIOUS / "challenger.py")
    runtime = importlib.util.module_from_spec(_spec)
    sys.modules[_name] = runtime
    try:
        _spec.loader.exec_module(runtime)
    except Exception:
        del sys.modules[_name]
        raise


def verify_dependencies():
    return {**_verify_runtime(), **runtime.verify_dependencies()}


_DEFAULT_BUDGET = object()


class OptionalChallengerEntry:
    """One host-bound source, callback and shared allowance for this lifetime."""

    def __init__(self, source, reader, enabled=False, expected_source=None,
                 work_limit=20000):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a strict boolean")
        if type(work_limit) is not int or not 0 <= work_limit <= 20000:
            raise ValueError("work_limit must be an integer from 0 through 20000")
        if not callable(reader):
            raise TypeError("reader must be callable")
        verify_dependencies()
        runtime.base._validate_source(source)
        source_bytes = runtime.base.encoded(source)
        frozen_source = json.loads(source_bytes)
        runtime.base._validate_source(frozen_source)
        self._source_sha = hashlib.sha256(source_bytes).hexdigest()
        if expected_source is not None and expected_source != self._source_sha:
            raise ValueError("bound source does not match")
        self._lock = threading.RLock()
        self._inflight = False
        self._faulted = False
        self._engine = None
        self._budget = {"portAttemptsUsed": 0, "receiptChecksUsed": 0, "remaining": 0,
                        "workUsed": 0, "workRemaining": 0, "workLimit": 0}
        family_sha = None
        if enabled:
            self._engine = runtime.BoundedExceptionEpisode(
                frozen_source, reader, "challenger", expected_source=self._source_sha,
                work_limit=work_limit)
            initial = self._engine.snapshot()
            self._budget = initial["budget"]
            family_sha = initial["exceptionFamily"]["familySHA256"]
        self._contract = {
            "entryPolicy": ENTRY_POLICY,
            "runtimePolicy": "bounded-exception-challenger-2026-11-28",
            "sourceSHA256": self._source_sha, "familySHA256": family_sha,
            "enabled": enabled, "domain": list(range(-3, 4)),
            "exceptionScopes": [[-3, -2], [2, 3]], "offsets": [-1, 1],
            "initialFamilyRestriction": "exactly_one_original_behavior",
            "inference": "conditional_on_supplied_family_and_faithful_observations",
            "limits": {"portAttempts": 2, "receiptChecks": 2, "questions": 6,
                       "workUnits": work_limit, "sourceBytes": 32768,
                       "specBytes": 32768, "hypotheses": 8},
            "lifetime": "one_in_process_host_grant",
        }

    @property
    def source_sha(self):
        return self._source_sha

    def _reply(self, status, reason=None, answer=None, evidence=None, state=None,
               budget=_DEFAULT_BUDGET):
        return deepcopy({"status": status, "reason": reason, "contract": self._contract,
                         "answer": answer, "evidence": evidence, "state": state,
                         "budget": self._budget if budget is _DEFAULT_BUDGET else budget})

    def _validate_message(self, message):
        if type(message) is not dict or any(type(k) is not str for k in message):
            raise ValueError("message must be an exact request object")
        action = message.get("action")
        if type(action) is not str or action not in ("ask", "inspect"):
            raise ValueError("action must be ask or inspect")
        keys = {"action", "sourceSHA256", "question"} if action == "ask" else {"action", "sourceSHA256"}
        if set(message) != keys:
            raise ValueError("request must contain exactly the declared fields")
        if type(message["sourceSHA256"]) is not str or message["sourceSHA256"] != self._source_sha:
            raise ValueError("request source binding does not match")
        if action == "ask":
            runtime.base._validate_question(message["question"])
        return deepcopy(message)

    def _retain_current_budget(self):
        if self._engine is not None:
            # This protected budget accessor is independent of report assembly.
            # In particular, a failed snapshot must never hide a spent reading.
            self._budget = deepcopy(self._engine._budget())

    def handle(self, message):
        with self._lock:
            if self._inflight:
                # Callback reentry sees neither partial evidence nor a stale
                # remaining allowance. Other threads wait for this whole block.
                return self._reply("busy", "request_in_flight", budget=None)
            try:
                request = self._validate_message(message)
            except (ValueError, TypeError):
                self._retain_current_budget()
                return self._reply("invalid_request", "invalid_schema_or_binding")
            if self._engine is None:
                return self._reply("disabled", "explicit_host_enable_required")
            if self._faulted and request["action"] == "ask":
                self._retain_current_budget()
                return self._reply("entry_faulted", "inspection_only_after_entry_failure")
            self._inflight = True
            try:
                if request["action"] == "inspect":
                    state = self._engine.snapshot()
                    self._budget = state["budget"]
                    return self._reply("inspected", state=state)
                answer = self._engine.ask(request["question"])
                if answer["status"] == "invalid_question":
                    self._retain_current_budget()
                    return self._reply("invalid_request", answer.get("reason"))
                state = self._engine.snapshot()
                index = answer["index"]
                evidence = state["evidenceSnapshots"][index]
                if (state["responses"][index] != answer
                        or evidence["hash"] != answer["evidenceSnapshotHash"]
                        or runtime.base.digest(evidence["evidence"]) != evidence["hash"]
                        or evidence["evidence"]["questionSHA256"] != answer["questionSHA256"]
                        or evidence["evidence"]["sourceSHA256"] != self._source_sha):
                    raise RuntimeError("answer and evidence assembly do not agree")
                self._budget = state["budget"]
                return self._reply("evaluated", answer=answer, evidence=evidence)
            except Exception:
                self._faulted = True
                self._retain_current_budget()
                return self._reply("entry_error", "runtime_or_evidence_assembly_failure")
            finally:
                self._inflight = False
