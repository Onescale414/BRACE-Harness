"""Finite, question-directed planning with a two-observation horizon.

``next_probe`` and ``compile_protocol`` use the same exhaustive score planner.
Compilation moves that computation ahead of execution and materializes its
choices; it does not use a stronger inference algorithm or an actual world.
The objective assumes uniform weight over the supplied hypotheses and scores
their predicted observations. Unavailability has no assigned probability; its
explicit fallback replans with unchanged candidates and one less observation.

Work accounting measures table accesses, not memory, RSS, or elapsed time.
``tableLookups`` counts every requested-answer or prediction scalar fetched,
including repeated fetches; each fetch reserves its allowance first.
``scoreStates`` counts uncached adaptive/fixed scoring states, ``cacheHits``
counts memoized score reuse, and ``planNodes`` counts emitted tree nodes.
Input metadata/shape validation is not a table lookup. Answer and prediction
values are validated on their counted access; the host owns full input freezing.
"""

from dataclasses import dataclass
from itertools import permutations


class WorkLimit(RuntimeError):
    """A table access was refused before exceeding the configured allowance."""


class Work:
    """Cumulative counters with an exact, at-most-20,000 table-lookup cap."""

    def __init__(self, limit=20000):
        if type(limit) is not int or not 0 <= limit <= 20000:
            raise ValueError("limit must be an integer from 0 through 20000")
        self.limit = limit
        self._counts = {
            "tableLookups": 0,
            "scoreStates": 0,
            "planNodes": 0,
            "cacheHits": 0,
        }

    def snapshot(self):
        """Return a detached snapshot; counters accumulate across public calls."""
        return dict(self._counts)

    def _lookup(self):
        if self._counts["tableLookups"] >= self.limit:
            raise WorkLimit(f"table lookup limit {self.limit} reached")
        self._counts["tableLookups"] += 1

    def _count(self, key):
        self._counts[key] += 1


@dataclass(frozen=True)
class _Score:
    covered: int
    depth_sum: int
    port: object = None


class _Planner:
    def __init__(self, spec, work):
        if not isinstance(work, Work):
            raise TypeError("work must be a Work instance")
        if not isinstance(spec, dict):
            raise ValueError("spec must be an object")
        if not isinstance(spec.get("id"), str):
            raise ValueError("spec.id must be a string")
        if spec.get("coverage") not in ("finite-contract", "unconfirmed"):
            raise ValueError("unsupported coverage designation")
        if spec.get("question") not in ("value", "group"):
            raise ValueError("question must be value or group")
        ports = spec.get("ports")
        hypotheses = spec.get("hypotheses")
        if not isinstance(ports, list) or len(ports) > 6:
            raise ValueError("ports must be a list of at most six entries")
        if not isinstance(hypotheses, list) or len(hypotheses) > 8:
            raise ValueError("hypotheses must be a list of at most eight entries")
        port_ids = []
        for port in ports:
            if (not isinstance(port, dict)
                    or not isinstance(port.get("id"), str)
                    or not isinstance(port.get("label"), str)):
                raise ValueError("each port needs string id and label fields")
            port_ids.append(port["id"])
        if len(set(port_ids)) != len(port_ids):
            raise ValueError("port ids must be unique")
        hypothesis_ids = []
        for hypothesis in hypotheses:
            if not isinstance(hypothesis, dict) or not isinstance(hypothesis.get("id"), str):
                raise ValueError("each hypothesis needs a string id")
            answers = hypothesis.get("answers")
            predictions = hypothesis.get("predictions")
            if not isinstance(answers, dict) or not {"value", "group"} <= answers.keys():
                raise ValueError("each hypothesis needs value and group answers")
            if not isinstance(predictions, dict) or set(predictions) != set(port_ids):
                raise ValueError("each hypothesis needs one prediction per port")
            hypothesis_ids.append(hypothesis["id"])
        if len(set(hypothesis_ids)) != len(hypothesis_ids):
            raise ValueError("hypothesis ids must be unique")
        self.work = work
        self.question = spec["question"]
        self.hypotheses = hypotheses
        self.hypothesis_ids = tuple(hypothesis_ids)
        self.ports = tuple(port_ids)
        self.all_live = tuple(range(len(hypotheses)))
        self.memo = {}
        self.fixed_memo = {}

    def _answer(self, index):
        self.work._lookup()
        value = self.hypotheses[index]["answers"][self.question]
        if type(value) is not int:
            raise ValueError("answer values must be integers")
        return value

    def _prediction(self, index, port):
        self.work._lookup()
        value = self.hypotheses[index]["predictions"][port]
        if type(value) is not int:
            raise ValueError("predictions must be integers")
        return value

    def _settled(self, live):
        if not live:
            return False
        first = self._answer(live[0])
        return all(self._answer(index) == first for index in live[1:])

    def _partition(self, live, port):
        groups = {}
        for index in live:
            groups.setdefault(self._prediction(index, port), []).append(index)
        return tuple((value, tuple(groups[value])) for value in sorted(groups))

    @staticmethod
    def _better(candidate, incumbent):
        return (candidate.covered > incumbent.covered
                or (candidate.covered == incumbent.covered
                    and candidate.depth_sum < incumbent.depth_sum))

    def score(self, live, available, remaining):
        """Return a score and first choice, without constructing output trees."""
        key = (live, available, remaining)
        if key in self.memo:
            self.work._count("cacheHits")
            return self.memo[key]
        self.work._count("scoreStates")
        best = _Score(len(live), 0) if self._settled(live) else _Score(0, 0)
        if best.covered == 0 and live and remaining:
            for port in available:  # Strict improvements preserve port-list ties.
                rest = tuple(item for item in available if item != port)
                children = [self.score(group, rest, remaining - 1)
                            for _, group in self._partition(live, port)]
                candidate = _Score(sum(child.covered for child in children),
                                   len(live) + sum(child.depth_sum for child in children),
                                   port)
                if self._better(candidate, best):
                    best = candidate
        self.memo[key] = best
        return best

    def build(self, live, available, remaining):
        choice = self.score(live, available, remaining)
        self.work._count("planNodes")
        if choice.port is None:
            return {"kind": "stop"}
        rest = tuple(port for port in available if port != choice.port)
        branches = [
            {"observation": observation, "next": self.build(group, rest, remaining - 1)}
            for observation, group in self._partition(live, choice.port)
        ]
        return {
            "kind": "probe",
            "port": choice.port,
            "branches": branches,
            "unavailable": self.build(live, rest, remaining - 1),
        }

    def fixed_score(self, live, route):
        key = (live, route)
        if key in self.fixed_memo:
            self.work._count("cacheHits")
            return self.fixed_memo[key]
        self.work._count("scoreStates")
        if self._settled(live):
            result = _Score(len(live), 0)
        elif not live or not route:
            result = _Score(0, 0)
        else:
            children = [self.fixed_score(group, route[1:])
                        for _, group in self._partition(live, route[0])]
            result = _Score(sum(child.covered for child in children),
                            len(live) + sum(child.depth_sum for child in children))
        self.fixed_memo[key] = result
        return result


def compile_protocol(spec, work):
    """Compile the shared two-step planner into a probe/stop tree.

    Stop nodes intentionally contain no answer. The executor must separately
    verify unanimity and its coverage policy, or abstain.
    """
    planner = _Planner(spec, work)
    return planner.build(planner.all_live, planner.ports, 2)


def best_fixed_route(spec, work):
    """Search all ordered zero-, one-, and two-port routes, without repeats.

    Scoring stops early on unanimity. Ties use the declared port list order;
    the empty route wins when no route improves resolved candidate coverage.
    """
    planner = _Planner(spec, work)
    best_route = ()
    best_score = planner.fixed_score(planner.all_live, best_route)
    for length in (1, 2):
        for route in permutations(planner.ports, length):
            candidate = planner.fixed_score(planner.all_live, route)
            if planner._better(candidate, best_score):
                best_route, best_score = route, candidate
    return list(best_route)


def next_probe(spec, live_ids, used_ports, remaining, work):
    """Choose the shared planner's next port, or None when it should stop.

    This computes score states but emits no plan nodes. Candidate and used-port
    arguments are id collections; their iteration order cannot alter ties.
    """
    planner = _Planner(spec, work)
    if type(remaining) is not int or not 0 <= remaining <= 2:
        raise ValueError("remaining must be an integer from zero through two")
    if isinstance(live_ids, (str, bytes)) or isinstance(used_ports, (str, bytes)):
        raise ValueError("live_ids and used_ports must be id collections")
    live_ids, used_ports = tuple(live_ids), tuple(used_ports)
    if (len(set(live_ids)) != len(live_ids)
            or not set(live_ids) <= set(planner.hypothesis_ids)):
        raise ValueError("live_ids must contain distinct known hypothesis ids")
    if (len(set(used_ports)) != len(used_ports)
            or not set(used_ports) <= set(planner.ports)):
        raise ValueError("used_ports must contain distinct known port ids")
    live_set, used_set = set(live_ids), set(used_ports)
    live = tuple(index for index, name in enumerate(planner.hypothesis_ids) if name in live_set)
    available = tuple(port for port in planner.ports if port not in used_set)
    return planner.score(live, available, remaining).port
