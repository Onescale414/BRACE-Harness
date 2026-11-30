"""Bounded, read-only explanations of retained-family uncertainty.

A witness says two retained hypotheses cannot be distinguished by the listed
ports. It does not say every branch is impossible to resolve: an observation
could reject both hypotheses and retain a third. No-pair is likewise not proof
that a one- or two-reading policy can resolve the requested answer.
"""

DOMAIN = tuple(range(-3, 4))
SCOPE = "retained hypotheses, current eligible ports, and faithful measurements"
LIMITATION = (
    "A pair witness applies only to that pair. Another observation outcome may "
    "reject both. Absence of a witness does not prove resolution within the "
    "remaining checks. Omitted rules and unseen exceptions are not ruled out."
)


def _text(value):
    # An admitted 32 KiB source/spec cannot contain a longer string. Do not
    # introduce the narrower request-ID limit for source IDs or labels.
    return type(value) is str and 0 < len(value) <= 32768


def _integer(value):
    return type(value) is int and abs(value) <= 10000


def _validate(groups, survivors, ports, target, used, remaining, work):
    # Reject oversized containers before walking them. Every subsequent loop
    # has the same finite limits as the qualified public optional entry.
    work.charge("explanationShapeChecks", 9)
    if type(groups) is not dict or len(groups) > 8:
        raise ValueError("groups must contain at most eight signatures")
    if type(survivors) is not list or len(survivors) > 8:
        raise ValueError("survivors must contain at most eight IDs")
    if type(ports) is not list or len(ports) > 5:
        raise ValueError("ports must contain at most five entries")
    if type(used) is not list or len(used) > 5:
        raise ValueError("used must contain at most five IDs")
    if type(target) is not int or target not in DOMAIN:
        raise ValueError("target must be an integer in the fixed domain")
    if type(remaining) is not int or not 0 <= remaining <= 2:
        raise ValueError("remaining must be an integer from zero through two")

    for hypothesis, signature in groups.items():
        work.charge("explanationGroupValidation", 4)
        if not _text(hypothesis) or type(signature) is not list or len(signature) != 7:
            raise ValueError("invalid group signature")
        for value in signature:
            work.charge("explanationSignatureValidation")
            if not _integer(value):
                raise ValueError("invalid signature value")

    seen = set()
    for hypothesis in survivors:
        work.charge("explanationSurvivorValidation", 4)
        if not _text(hypothesis) or hypothesis not in groups or hypothesis in seen:
            raise ValueError("invalid or duplicate survivor")
        work.charge("explanationValidationSetWrites")
        seen.add(hypothesis)

    port_ids, inputs = set(), set()
    for port in ports:
        work.charge("explanationPortValidation", 7)
        if (type(port) is not dict or not 2 <= len(port) <= 3
                or not {"id", "x"} <= set(port)
                or not set(port) <= {"id", "x", "label"}
                or not _text(port["id"]) or type(port["x"]) is not int
                or port["x"] not in DOMAIN):
            raise ValueError("invalid port")
        if "label" in port and not _text(port["label"]):
            raise ValueError("invalid port label")
        work.charge("explanationPortUniqueness", 2)
        if port["id"] in port_ids or port["x"] in inputs:
            raise ValueError("duplicate port ID or input")
        work.charge("explanationValidationSetWrites", 2)
        port_ids.add(port["id"])
        inputs.add(port["x"])

    seen = set()
    for port_id in used:
        work.charge("explanationUsedValidation", 4)
        if not _text(port_id) or port_id not in port_ids or port_id in seen:
            raise ValueError("invalid or duplicate used port")
        work.charge("explanationValidationSetWrites")
        seen.add(port_id)


def diagnose(groups, survivors, ports, target, used, remaining, work):
    """Return a detached diagnostic without observations or state mutation.

    ``work`` supplies the existing cumulative ``charge(name, amount=1)`` method.
    Work exhaustion propagates before a complete diagnostic is returned. The
    caller must explicitly mark an omitted explanation and must not publish a
    partial certificate. All charges are logical counters, not CPU/RSS measures.
    """
    if not callable(getattr(work, "charge", None)):
        raise TypeError("work must provide charge")
    _validate(groups, survivors, ports, target, used, remaining, work)

    eligible = []
    for port in ports:
        work.charge("explanationEligibility", 3)
        if port["id"] not in used and port["x"] != target:
            work.charge("explanationEligibleCopies", 4)
            eligible.append({"port": port["id"], "x": port["x"]})

    answers = []
    target_values = []
    for hypothesis in survivors:
        work.charge("explanationTargetLookups", 2)
        value = groups[hypothesis][target + 3]
        work.charge("explanationTargetCopies", 5)
        answers.append({"hypothesis": hypothesis, "value": value})
        work.charge("explanationTargetComparisons", len(target_values))
        if value not in target_values:
            work.charge("explanationTargetValueWrites")
            target_values.append(value)

    def finish(status, pair=None):
        # Copy no external objects into the returned result. Local lists were
        # built from bounded scalar copies and were never exposed to the caller.
        work.charge("explanationResultCopies", 16)
        return {"status": status, "scope": SCOPE, "target": target,
                "remainingChecks": remaining, "eligiblePorts": eligible,
                "targetAnswers": answers, "pair": pair, "limitation": LIMITATION}

    if not survivors:
        return finish("no_survivors")
    if len(target_values) == 1:
        return finish("target_agreement")
    if remaining == 0:
        return finish("check_budget_exhausted")
    if not eligible:
        return finish("no_eligible_ports")

    for left in range(len(answers)):
        for right in range(left + 1, len(answers)):
            work.charge("explanationPairAccesses", 4)
            a, b = answers[left], answers[right]
            work.charge("explanationPairAnswerComparisons")
            if a["value"] == b["value"]:
                continue
            agreements = []
            for port in eligible:
                work.charge("explanationPredictionLookups", 4)
                av = groups[a["hypothesis"]][port["x"] + 3]
                bv = groups[b["hypothesis"]][port["x"] + 3]
                work.charge("explanationPredictionComparisons")
                if av != bv:
                    break
                work.charge("explanationAgreementCopies", 6)
                agreements.append({"port": port["port"], "x": port["x"], "value": av})
            else:
                work.charge("explanationWitnessCopies", 8)
                witness = {"hypotheses": [a["hypothesis"], b["hypothesis"]],
                           "targetAnswers": [a["value"], b["value"]],
                           "agreements": agreements}
                return finish("indistinguishable_pair", witness)
    return finish("no_indistinguishable_pair")
