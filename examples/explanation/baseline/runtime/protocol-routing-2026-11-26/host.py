"""Authoritative, in-memory host for a two-read protocol experiment.

Only a supplied reader can produce observations; planners cannot inject evidence.
The host freezes the caller's finite model as canonical JSON and never accepts an
answer proposed by a planner. ``finite-contract`` is a supplied completeness
assumption, not a proof learned by this implementation. Every answer guarantee
depends on that hypothesis family and faithful measurements.

One session owns two port dispatches and two receipt checks. Both are reserved
before calling the reader, even if it fails or returns an invalid receipt. A new
request ID for an already attempted port spends another dispatch/check; used_ports
still lists unique attempted ports. Reusing an ID with its original port returns
the cached receipt, and reusing it with a different port is refused.

``decision()`` recomputes consensus and counts each examined hypothesis answer.
It does not spend a receipt check. An accepted observation also recomputes
consensus once. Prediction and answer evaluations are separate from fullChecks.
specValidationValues counts numeric answer/prediction scalars checked during
admission; counters do not purport to account for every CPU operation.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
from collections.abc import Callable
from typing import Any


MAX_SPEC_BYTES = 32 * 1024
MAX_HYPOTHESES = 8
MAX_PORTS = 6
MAX_INTEGER = 10_000
SESSION_BUDGET = 2
_REQUEST_KEYS = {
    "sessionId", "sequence", "question", "port", "requestId", "specSHA256"
}
_REPLY_KEYS = _REQUEST_KEYS | {"value"}


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def _copy(value: Any) -> Any:
    return json.loads(_canonical(value))


def _exact_keys(value: Any, keys: set[str], label: str) -> None:
    if type(value) is not dict or any(type(k) is not str for k in value):
        raise ValueError(f"{label} must be an object with string keys")
    if set(value) != keys:
        raise ValueError(f"{label} has missing or extra fields")


def _integer(value: Any) -> bool:
    return type(value) is int and abs(value) <= MAX_INTEGER


def _identifier(value: Any, label: str) -> None:
    if type(value) is not str or not value:
        raise ValueError(f"{label} must be a nonempty string")


def _freeze_spec(spec: Any) -> tuple[bytes, int]:
    _exact_keys(spec, {"id", "coverage", "question", "ports", "hypotheses"}, "spec")
    _identifier(spec["id"], "spec.id")
    if type(spec["coverage"]) is not str or spec["coverage"] not in {
        "finite-contract", "unconfirmed"
    }:
        raise ValueError("spec.coverage must be finite-contract or unconfirmed")
    if type(spec["question"]) is not str or spec["question"] not in {"value", "group"}:
        raise ValueError("spec.question must be value or group")
    ports, hypotheses = spec["ports"], spec["hypotheses"]
    if type(ports) is not list or len(ports) > MAX_PORTS:
        raise ValueError("spec.ports must be a list of at most 6 ports")
    if type(hypotheses) is not list or not 1 <= len(hypotheses) <= MAX_HYPOTHESES:
        raise ValueError("spec.hypotheses must contain 1 to 8 hypotheses")
    port_ids: set[str] = set()
    for port in ports:
        _exact_keys(port, {"id", "label"}, "port")
        _identifier(port["id"], "port.id")
        if type(port["label"]) is not str:
            raise ValueError("port.label must be a string")
        if port["id"] in port_ids:
            raise ValueError("duplicate port ID")
        port_ids.add(port["id"])
    hypothesis_ids: set[str] = set()
    validation_values = 0
    for hypothesis in hypotheses:
        _exact_keys(hypothesis, {"id", "answers", "predictions"}, "hypothesis")
        _identifier(hypothesis["id"], "hypothesis.id")
        if hypothesis["id"] in hypothesis_ids:
            raise ValueError("duplicate hypothesis ID")
        hypothesis_ids.add(hypothesis["id"])
        _exact_keys(hypothesis["answers"], {"value", "group"}, "answers")
        _exact_keys(hypothesis["predictions"], port_ids, "predictions")
        for field in ("answers", "predictions"):
            for value in hypothesis[field].values():
                validation_values += 1
                if not _integer(value):
                    raise ValueError(f"{field} must be integers with absolute value <= 10000")
    frozen = _canonical(spec)
    if len(frozen) > MAX_SPEC_BYTES:
        raise ValueError("serialized spec exceeds 32 KiB")
    return frozen, validation_values


class ProbeSession:
    """An authoritative session shared by every routing method using it.

    The reader receives a detached request with six exact binding fields and must
    return those same fields plus a bounded integer ``value``, or None. Returned
    host receipts are immutable snapshots in the semantic sense: every public
    access returns detached data, and editing it cannot alter accepted evidence.
    There is deliberately no method for incorporating caller-supplied receipts.
    """

    def __init__(self, spec: dict[str, Any], reader: Callable[[dict], dict | None]):
        self._spec_bytes, validation_values = _freeze_spec(spec)
        if not callable(reader):
            raise TypeError("reader must be callable")
        self._model = json.loads(self._spec_bytes)
        self._reader = reader
        self._session_id = secrets.token_hex(32)
        self._spec_sha256 = hashlib.sha256(self._spec_bytes).hexdigest()
        self._lock = threading.RLock()
        self._live = list(self._model["hypotheses"])
        self._ports = {port["id"] for port in self._model["ports"]}
        self._used_ports: list[str] = []
        self._counts = {
            "portCalls": 0, "fullChecks": 0,
            "predictionEvaluations": 0, "answerEvaluations": 0,
            "specValidationValues": validation_values,
        }
        self._receipts: list[dict[str, Any]] = []
        self._request_ports: dict[str, str] = {}
        self._cache: dict[str, dict[str, Any]] = {}

    @property
    def spec(self) -> dict[str, Any]:
        """Return a detached copy of the original, canonically frozen spec."""
        return json.loads(self._spec_bytes)

    @property
    def live_ids(self) -> list[str]:
        with self._lock:
            return [hypothesis["id"] for hypothesis in self._live]

    @property
    def used_ports(self) -> list[str]:
        with self._lock:
            return list(self._used_ports)

    @property
    def remaining(self) -> int:
        with self._lock:
            return min(
                SESSION_BUDGET - self._counts["portCalls"],
                SESSION_BUDGET - self._counts["fullChecks"],
            )

    @property
    def counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)

    @property
    def receipts(self) -> list[dict[str, Any]]:
        """Return detached receipts for actual dispatched observations only."""
        with self._lock:
            return _copy(self._receipts)

    def _decision(self) -> dict[str, Any]:
        answers: set[int] = set()
        for hypothesis in self._live:
            self._counts["answerEvaluations"] += 1
            answers.add(hypothesis["answers"][self._model["question"]])
        result: dict[str, Any] = {
            "status": "unresolved",
            "question": self._model["question"],
            "coverage": self._model["coverage"],
            "survivors": [hypothesis["id"] for hypothesis in self._live],
            "remaining": self.remaining,
            "guarantee": "relative to the supplied hypothesis family and faithful measurements",
        }
        if not self._live:
            result["status"] = "contradiction"
        elif len(answers) == 1:
            result["value"] = next(iter(answers))
            if self._model["coverage"] == "finite-contract":
                result["status"] = "answered"
            else:
                result["status"] = "conditional"
                result["condition"] = (
                    "If the true case belongs to the supplied hypothesis family "
                    "and measurements are faithful."
                )
        result["counts"] = dict(self._counts)
        return result

    def decision(self) -> dict[str, Any]:
        """Recompute host-derived consensus; count answer evaluations, not checks."""
        with self._lock:
            return self._decision()

    def _receipt(self, request: dict[str, Any], status: str, **details: Any) -> dict:
        receipt = {
            **request, "status": status, **details,
            "remaining": self.remaining, "counts": dict(self._counts),
        }
        receipt["evidenceSHA256"] = hashlib.sha256(_canonical(receipt)).hexdigest()
        return receipt

    def _rejection(self, port: Any, request_id: Any, status: str) -> dict:
        request = {
            "sessionId": self._session_id, "sequence": None,
            "question": self._model["question"],
            "port": port if type(port) is str else None,
            "requestId": request_id if type(request_id) is str else None,
            "specSHA256": self._spec_sha256,
        }
        return self._receipt(request, status)

    @staticmethod
    def _reply_error(reply: Any, request: dict[str, Any]) -> str | None:
        if type(reply) is not dict:
            return "reply must be an object"
        if any(type(k) is not str for k in reply) or set(reply) != _REPLY_KEYS:
            return "reply has missing or extra fields"
        for key in _REQUEST_KEYS:
            if type(reply[key]) is not type(request[key]) or reply[key] != request[key]:
                return f"binding mismatch: {key}"
        if not _integer(reply["value"]):
            return "value must be an integer with absolute value <= 10000"
        return None

    def probe(self, port_id: str, request_id: str) -> dict[str, Any]:
        """Dispatch at most once for an ID, validating all response bindings.

        Invalid requests/ports, ID conflicts, and exhaustion do not dispatch or
        spend checks. A callback reentering with its own in-flight ID is refused
        with request-in-progress. Concurrent calls serialize under an RLock.
        """
        with self._lock:
            if type(request_id) is not str or not request_id or len(request_id) > 256:
                return self._rejection(port_id, request_id, "invalid-request")
            if type(port_id) is not str or port_id not in self._ports:
                return self._rejection(port_id, request_id, "invalid-port")
            if request_id in self._request_ports:
                if self._request_ports[request_id] != port_id:
                    return self._rejection(port_id, request_id, "request-id-conflict")
                if request_id in self._cache:
                    return _copy(self._cache[request_id])
                return self._rejection(port_id, request_id, "request-in-progress")
            if self.remaining <= 0:
                return self._rejection(port_id, request_id, "budget-exhausted")

            self._request_ports[request_id] = port_id
            self._counts["portCalls"] += 1
            self._counts["fullChecks"] += 1
            if port_id not in self._used_ports:
                self._used_ports.append(port_id)
            request = {
                "sessionId": self._session_id,
                "sequence": self._counts["portCalls"],
                "question": self._model["question"],
                "port": port_id, "requestId": request_id,
                "specSHA256": self._spec_sha256,
            }
            try:
                reply = self._reader(dict(request))
            except Exception as error:
                receipt = self._receipt(
                    request, "read-error", errorType=type(error).__name__[:120]
                )
            else:
                if reply is None:
                    receipt = self._receipt(request, "unavailable")
                else:
                    # The reader may retain its return object; snapshot fields
                    # before validation so later caller edits cannot be evidence.
                    if type(reply) is dict:
                        reply = dict(reply)
                    reason = self._reply_error(reply, request)
                    if reason is not None:
                        receipt = self._receipt(request, "invalid-receipt", reason=reason)
                    else:
                        survivors = []
                        for hypothesis in self._live:
                            self._counts["predictionEvaluations"] += 1
                            if hypothesis["predictions"][port_id] == reply["value"]:
                                survivors.append(hypothesis)
                        self._live = survivors
                        # Consensus is always derived from frozen model answers.
                        self._decision()
                        receipt = self._receipt(request, "accepted", value=reply["value"])
            self._receipts.append(receipt)
            self._cache[request_id] = receipt
            return _copy(receipt)
