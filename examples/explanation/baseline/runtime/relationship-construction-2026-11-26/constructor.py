"""Two complete constructors for a fixed, finite program grammar.

Both return every length-0..3 program consistent with the supplied examples.
``prefix`` shares intermediate example vectors; it is ordinary memoization,
not a stronger grammar or a claim of learned semantics. No hidden fixture or
oracle is consulted. Grouping and independent prediction checking are external.

Budget units deliberately separate primitive applications, example comparisons
and acquisition of the two supplied examples. They are accounting units, not
equal CPU costs. Metadata/type validation and Python allocation are not counted.
"""

from itertools import product


OPERATIONS = ("add1", "sub1", "double", "square")
DOMAIN = (-3, -2, -1, 0, 1, 2, 3)
MAX_LENGTH = 3
VALUE_LIMIT = 10000
PROGRAMS = tuple(program for size in range(MAX_LENGTH + 1)
                 for program in product(OPERATIONS, repeat=size))


class WorkLimit(RuntimeError):
    """An operation was refused before its work allowance was exceeded."""


class Work:
    """Cumulative charged work plus separately named descriptive counters.

    ``charge`` reserves the entire amount before the caller performs an action.
    ``note`` records descriptions without consuming allowance. The same name
    cannot be used in both namespaces. ``snapshot`` is detached; ``used`` counts
    charged units only, and ``remaining`` is the unused portion of the cap.
    """

    def __init__(self, limit=20000):
        if type(limit) is not int or not 0 <= limit <= 20000:
            raise ValueError("work limit must be an integer from 0 through 20000")
        self.limit = limit
        self._used = 0
        self._charged = {}
        self._noted = {}

    @staticmethod
    def _validate_counter(name, amount):
        if type(name) is not str or not name:
            raise ValueError("counter name must be a nonempty string")
        if type(amount) is not int or amount < 0:
            raise ValueError("counter amount must be a nonnegative integer")

    def charge(self, name, amount=1):
        self._validate_counter(name, amount)
        if name in self._noted:
            raise ValueError("a descriptive counter cannot become charged work")
        if amount > self.remaining:
            raise WorkLimit(f"work limit {self.limit} would be exceeded")
        self._used += amount
        self._charged[name] = self._charged.get(name, 0) + amount

    def note(self, name, amount=1):
        self._validate_counter(name, amount)
        if name in self._charged:
            raise ValueError("a charged counter cannot become descriptive")
        self._noted[name] = self._noted.get(name, 0) + amount

    @property
    def used(self):
        return self._used

    @property
    def remaining(self):
        return self.limit - self._used

    def snapshot(self):
        return {**self._charged, **self._noted}


def _strict_int(value):
    return type(value) is int and abs(value) <= VALUE_LIMIT


def _text(value):
    return type(value) is str and bool(value)


def _examples(task, work):
    """Validate the exact public shape and detach the evidence actually used.

    Each supplied example is acquired once, charged before reading its fields.
    This is reuse of setup evidence, not a new online observation.
    """
    required = {"id", "examples", "target", "ports", "domain", "operations", "maxLength"}
    if type(task) is not dict or set(task) != required:
        raise ValueError("task must have exactly the declared public fields")
    if not _text(task["id"]):
        raise ValueError("task id must be a nonempty string")
    if (type(task["domain"]) is not list
            or any(type(x) is not int for x in task["domain"])
            or tuple(task["domain"]) != DOMAIN):
        raise ValueError("task domain must equal the fixed seven-input domain")
    if type(task["operations"]) is not list or tuple(task["operations"]) != OPERATIONS:
        raise ValueError("task operations must equal the fixed ordered grammar")
    if type(task["maxLength"]) is not int or task["maxLength"] != MAX_LENGTH:
        raise ValueError("task maxLength must be exactly three")
    if type(task["examples"]) is not list or len(task["examples"]) != 2:
        raise ValueError("exactly two setup examples are required")
    examples = []
    for entry in task["examples"]:
        if type(entry) is not dict or set(entry) != {"x", "y"}:
            raise ValueError("each example must contain exactly x and y")
        work.charge("exampleAccess")
        x, y = entry["x"], entry["y"]
        if not _strict_int(x) or x not in DOMAIN or not _strict_int(y):
            raise ValueError("example values must be bounded integers with x in domain")
        examples.append((x, y))
    if examples[0][0] == examples[1][0]:
        raise ValueError("example inputs must be distinct")
    target = task["target"]
    if not _strict_int(target) or target not in DOMAIN or target in {x for x, _ in examples}:
        raise ValueError("target must be an unobserved input in the domain")
    ports = task["ports"]
    if type(ports) is not list or len(ports) > 4:
        raise ValueError("ports must be a list containing at most four entries")
    ids, inputs = set(), set()
    excluded = {target, *(x for x, _ in examples)}
    for port in ports:
        if type(port) is not dict or set(port) != {"id", "label", "x"}:
            raise ValueError("a port must contain exactly id, label and x")
        if not _text(port["id"]) or not _text(port["label"]):
            raise ValueError("port id and label must be nonempty strings")
        x = port["x"]
        if not _strict_int(x) or x not in DOMAIN or x in excluded or x in inputs:
            raise ValueError("port inputs must be distinct unobserved non-target inputs")
        if port["id"] in ids:
            raise ValueError("port identifiers must be unique")
        ids.add(port["id"])
        inputs.add(x)
    return tuple(examples)


def _step(value, operation, work):
    work.charge("constructionPrimitive")
    if operation == "add1":
        result = value + 1
    elif operation == "sub1":
        result = value - 1
    elif operation == "double":
        result = value * 2
    elif operation == "square":
        result = value * value
    else:
        raise ValueError("unknown operation")
    if not _strict_int(result):
        raise ValueError("intermediate value exceeds the arithmetic contract")
    return result


def build(task, method, work):
    """Return all fitting programs, in stable length/operation-index order.

    A work-limit exception never returns a partial family. The caller must
    withhold rather than treating an incomplete traversal as exhaustive.
    """
    if method not in ("enumerate", "prefix") or type(method) is not str:
        raise ValueError("method must be enumerate or prefix")
    if not isinstance(work, Work):
        raise TypeError("work must be a Work instance")
    examples = _examples(task, work)
    retained = []
    if method == "prefix":
        values = {(): tuple(x for x, _ in examples)}
        work.note("prefixStates")
    for program in PROGRAMS:
        work.note("candidatePrograms")
        fits = True
        if method == "prefix":
            if program:
                values[program] = tuple(_step(x, program[-1], work)
                                        for x in values[program[:-1]])
                work.note("prefixStates")
            for result, (_, expected) in zip(values[program], examples):
                work.charge("constructionCompare")
                if result != expected:
                    fits = False
                    break
        else:
            for start, expected in examples:
                result = start
                for operation in program:
                    result = _step(result, operation, work)
                work.charge("constructionCompare")
                if result != expected:
                    fits = False
                    break
        if fits:
            retained.append(list(program))
            work.note("retainedPrograms")
    return {"programs": retained}
