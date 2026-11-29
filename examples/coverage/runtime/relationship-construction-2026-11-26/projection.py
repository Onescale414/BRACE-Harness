"""Independent, metered projection from programs to finite-domain behavior.

This module has its own arithmetic interpreter and never calls the constructor's
evaluator. Every proposed program is replayed at every declared input, including
both checked examples. That verifies retained-program soundness, not proposal
exhaustiveness: a valid but incomplete proposal is not detectable here.

Counters charge scalar acquisition during validation, arithmetic applications,
the two value accesses and comparison for each example, every numeric comparison
used to deduplicate or order signatures, and output-table reads when forming the
router spec. Charges precede the work.
Hashing, allocation, program-key ordering and arbitrary Python instructions are
not full CPU accounting. Exhaustion propagates; no partial family is returned.

``serializedRepresentationBytes`` is the canonical JSON UTF-8 byte length of
the returned representation excluding that field itself. It includes witness
programs and the routing spec and is not a RAM measurement. The separate 32 KiB
router cap applies to the canonical routing spec alone.
"""

import json


_DOMAIN = (-3, -2, -1, 0, 1, 2, 3)
_OPERATIONS = ("add1", "sub1", "double", "square")
_OP_RANK = {operation: index for index, operation in enumerate(_OPERATIONS)}
_MAX_VALUE = 10000
_MAX_SPEC_BYTES = 32 * 1024
_TASK_KEYS = {"id", "examples", "target", "ports", "domain", "operations", "maxLength"}


def _json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def _keys(value, expected, label):
    if (type(value) is not dict or any(type(key) is not str for key in value)
            or set(value) != expected):
        raise ValueError(f"{label} must contain exactly its declared fields")


def _scalar(container, key, work):
    work.charge("validationScalarAccesses")
    return container[key]


def _integer(value):
    return type(value) is int and abs(value) <= _MAX_VALUE


def _text(value):
    return type(value) is str and bool(value)


def _task(task, work):
    """Validate independently and retain detached primitive task values."""
    _keys(task, _TASK_KEYS, "task")
    task_id = _scalar(task, "id", work)
    if not _text(task_id):
        raise ValueError("task id must be a nonempty string")
    domain = task["domain"]
    if type(domain) is not list or len(domain) != len(_DOMAIN):
        raise ValueError("task domain must be [-3,-2,-1,0,1,2,3]")
    for index, expected in enumerate(_DOMAIN):
        value = _scalar(domain, index, work)
        if type(value) is not int or value != expected:
            raise ValueError("task domain must be [-3,-2,-1,0,1,2,3]")
    operations = task["operations"]
    if type(operations) is not list or len(operations) != len(_OPERATIONS):
        raise ValueError("task operations must be the declared ordered grammar")
    for index, expected in enumerate(_OPERATIONS):
        value = _scalar(operations, index, work)
        if type(value) is not str or value != expected:
            raise ValueError("task operations must be the declared ordered grammar")
    max_length = _scalar(task, "maxLength", work)
    if type(max_length) is not int or max_length != 3:
        raise ValueError("task maxLength must be exactly 3")
    source_examples = task["examples"]
    if type(source_examples) is not list or len(source_examples) != 2:
        raise ValueError("exactly two checked examples are required")
    examples, example_xs = [], set()
    for example in source_examples:
        _keys(example, {"x", "y"}, "example")
        x = _scalar(example, "x", work)
        y = _scalar(example, "y", work)
        if not _integer(x) or x not in _DOMAIN or not _integer(y):
            raise ValueError("examples require domain inputs and bounded integer outputs")
        if x in example_xs:
            raise ValueError("example inputs must be distinct")
        example_xs.add(x)
        examples.append((x + 3, y))
    target = _scalar(task, "target", work)
    if not _integer(target) or target not in _DOMAIN or target in example_xs:
        raise ValueError("target must be a distinct unobserved domain input")
    source_ports = task["ports"]
    if type(source_ports) is not list or len(source_ports) > 4:
        raise ValueError("at most four ports are permitted")
    ports, port_ids, port_xs = [], set(), set()
    for port in source_ports:
        _keys(port, {"id", "label", "x"}, "port")
        port_id = _scalar(port, "id", work)
        label = _scalar(port, "label", work)
        x = _scalar(port, "x", work)
        if not _text(port_id) or not _text(label):
            raise ValueError("port id and label must be nonempty strings")
        if port_id in port_ids:
            raise ValueError("port IDs must be unique")
        if (not _integer(x) or x not in _DOMAIN or x == target
                or x in example_xs or x in port_xs):
            raise ValueError("ports require distinct unobserved non-target inputs")
        ports.append({"id": port_id, "label": label, "index": x + 3})
        port_ids.add(port_id)
        port_xs.add(x)
    return {"id": task_id, "examples": examples, "targetIndex": target + 3, "ports": ports}


def _programs(proposal, work):
    _keys(proposal, {"programs"}, "proposal")
    source = proposal["programs"]
    if type(source) is not list:
        raise ValueError("proposal programs must be a list")
    programs, seen = [], set()
    for program in source:
        if type(program) is not list or len(program) > 3:
            raise ValueError("a program must be a list of zero through three operations")
        detached = []
        for index in range(len(program)):
            operation = _scalar(program, index, work)
            if type(operation) is not str or operation not in _OPERATIONS:
                raise ValueError("program contains an operation outside the grammar")
            detached.append(operation)
        key = tuple(detached)
        if key in seen:
            raise ValueError("duplicate programs are not permitted")
        seen.add(key)
        programs.append(detached)
    return programs


def _signature(program, work):
    """A separate interpreter, intentionally not shared with construction."""
    signature = []
    for start in _DOMAIN:
        result = start
        for operation in program:
            work.charge("projectionPrimitiveEvaluations")
            if operation == "add1":
                result = result + 1
            elif operation == "sub1":
                result = result - 1
            elif operation == "double":
                result = result * 2
            elif operation == "square":
                result = result * result
            else:
                raise ValueError("unknown operation")
            if not _integer(result):
                raise ValueError("an intermediate value exceeds the arithmetic contract")
        signature.append(result)
    return signature


def _check_examples(signature, examples, work):
    fits = True
    for example in examples:
        # Reserve before acquiring the signature output and checked expected y.
        work.charge("projectionExampleAccesses", 2)
        index, expected = example
        actual, checked = signature[index], expected
        work.charge("projectionExampleComparisons")
        if actual != checked:
            fits = False
    if not fits:
        raise ValueError("a proposed behavior contradicts one or both checked examples")


def _compare_signatures(left, right, work):
    for index in range(len(_DOMAIN)):
        work.charge("signatureComparisons")
        if left[index] != right[index]:
            work.charge("signatureComparisons")
            return -1 if left[index] < right[index] else 1
    return 0


def _group(groups, signature, program, work):
    """Insertion deduplication and ordering with charged scalar comparisons."""
    for index, group in enumerate(groups):
        comparison = _compare_signatures(signature, group["signature"], work)
        if comparison == 0:
            if program is not None:
                group["programs"].append(list(program))
            return
        if comparison < 0:
            groups.insert(index, {"signature": list(signature),
                                  "programs": [] if program is None else [list(program)]})
            return
    groups.append({"signature": list(signature),
                   "programs": [] if program is None else [list(program)]})


def _program_order(program):
    return len(program), tuple(_OP_RANK[operation] for operation in program)


def _finish(task, groups, source, work):
    for group in groups:
        group["programs"].sort(key=_program_order)
    spec = None
    status = "ready"
    if not groups:
        status = "outside_grammar"
    elif len(groups) > 8:
        status = "representation_capacity"
    else:
        hypotheses = []
        for index, group in enumerate(groups):
            work.charge("projectionTableLookups")
            answer = group["signature"][task["targetIndex"]]
            predictions = {}
            for port in task["ports"]:
                work.charge("projectionTableLookups")
                predictions[port["id"]] = group["signature"][port["index"]]
            hypotheses.append({"id": f"h{index}",
                               "answers": {"value": answer, "group": 0},
                               "predictions": predictions})
        spec = {
            "id": task["id"], "coverage": "unconfirmed", "question": "value",
            "ports": [{"id": port["id"], "label": port["label"]} for port in task["ports"]],
            "hypotheses": hypotheses,
        }
        if len(_json_bytes(spec)) > _MAX_SPEC_BYTES:
            status, spec = "representation_capacity", None
    result = {"status": status, "groups": groups, "spec": spec, "inputReference": source}
    if source == "evaluator-supplied-tables":
        result["offlineTableGenerationMeasured"] = False
    result["serializedRepresentationBytes"] = len(_json_bytes(result))
    return result


def project(task, proposal, work):
    """Check every proposed program independently; never silently drop one."""
    checked_task = _task(task, work)
    programs = _programs(proposal, work)
    groups = []
    for program in programs:
        signature = _signature(program, work)
        _check_examples(signature, checked_task["examples"], work)
        _group(groups, signature, program, work)
    return _finish(checked_task, groups, "constructed-programs", work)


def from_supplied(task, tables, work):
    """Project evaluator-supplied vectors, an information reference only.

    These vectors bypass measured construction and arithmetic replay. Validate
    every scalar, recheck both examples, and deduplicate/order exact signatures.
    No hidden world is read or added. The caller supplies the complete reference
    family; this function cannot prove that claim from the vectors themselves.
    """
    checked_task = _task(task, work)
    if type(tables) is not list:
        raise ValueError("supplied tables must be a list")
    groups = []
    for table in tables:
        if type(table) is not list or len(table) != len(_DOMAIN):
            raise ValueError("each supplied table must have exactly seven outputs")
        signature = []
        for index in range(len(_DOMAIN)):
            value = _scalar(table, index, work)
            if not _integer(value):
                raise ValueError("supplied outputs must be bounded strict integers")
            signature.append(value)
        _check_examples(signature, checked_task["examples"], work)
        _group(groups, signature, None, work)
    return _finish(checked_task, groups, "evaluator-supplied-tables", work)
