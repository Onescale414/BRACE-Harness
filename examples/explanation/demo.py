"""Three small public-interface examples; each explicitly creates one host grant."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brace_explanation import OptionalExplainedEntry


def source(name, examples=((-1, -1), (1, 1))):
    setup = {x for x, _ in examples}
    return {
        "id": name,
        "examples": [{"x": x, "y": y} for x, y in examples],
        "domain": list(range(-3, 4)),
        "operations": ["add1", "sub1", "double", "square"],
        "maxLength": 3,
        "ports": [{"id": "p" + str(x + 3), "label": "input " + str(x), "x": x}
                  for x in range(-3, 4) if x not in setup],
    }


def ask(session, x, index):
    return session.handle({
        "action": "ask", "sourceSHA256": session.source_sha,
        "question": {"id": "q" + str(index), "x": x},
    })


def inspect(session):
    return session.handle({"action": "inspect", "sourceSHA256": session.source_sha})


def run_case(name, setup, questions, value_at):
    public = source(name, setup)
    inputs = {p["id"]: p["x"] for p in public["ports"]}
    attempted_inputs = []

    def observe(request):
        x = inputs[request["port"]]
        attempted_inputs.append(x)
        value = value_at(x)
        return None if value is None else dict(request, value=value)

    session = OptionalExplainedEntry(public, observe, enabled=True)
    replies = [ask(session, x, i) for i, x in enumerate(questions)]
    assert all(reply["status"] == "evaluated" for reply in replies)
    state = inspect(session)["state"]
    assert len(attempted_inputs) <= 2
    assert state["budget"]["portAttemptsUsed"] == len(attempted_inputs)
    assert state["budget"]["receiptChecksUsed"] == len(attempted_inputs)
    assert state["budget"]["workUsed"] <= 20000
    return replies, {
        "case": name,
        "attemptedInputs": attempted_inputs,
        "answers": [{
            "x": reply["answer"]["question"]["x"],
            "status": reply["answer"]["status"],
            "value": reply["answer"].get("value"),
            "explanation": reply["answer"].get("explanation"),
            "checksUsed": reply["budget"]["receiptChecksUsed"],
            "evidenceHash": reply["evidence"]["hash"],
        } for reply in replies],
        "finalBudget": state["budget"],
    }


def main():
    pair_replies, pair = run_case(
        "indistinguishable-pair", ((-1, -4), (3, 0)), (2, -2, -3, 1, 2, -1),
        lambda x: None if x == -3 else x - 3,
    )
    detail = pair_replies[1]["answer"]["explanation"]
    assert pair_replies[1]["answer"]["status"] == "unresolved"
    assert detail["status"] == "indistinguishable_pair"
    assert detail["pair"]["targetAnswers"] == [-5, -6]
    assert [(a["x"], a["value"]) for a in detail["pair"]["agreements"]] == [(0, -3), (1, -2), (2, -1)]
    assert pair_replies[1]["budget"]["remaining"] == 1

    empty_replies, empty = run_case(
        "checks-exhausted", ((-1, -1), (1, 1)), (3, -3, 0, 2, 3, -1),
        lambda x: None,
    )
    assert any(r["answer"].get("explanation", {}).get("status") == "check_budget_exhausted"
               for r in empty_replies)
    assert empty["finalBudget"]["receiptChecksUsed"] == 2
    assert empty["finalBudget"]["remaining"] == 0

    resolved_replies, resolved = run_case(
        "supported-scoped-rule", ((-1, -1), (1, 1)), (3, -3, 0, 2, 3, -1),
        lambda x: x + 1 if x in (2, 3) else x,
    )
    assert [r["answer"].get("value") for r in resolved_replies] == [4, -3, 0, 3, 4, -1]
    assert all(r["answer"]["status"] in ("observed", "conditional") for r in resolved_replies)
    print(json.dumps({
        "policy": "current coverage policy; no reserved-check selector",
        "lifetime": "Each example creates a separate host grant; all six questions within it share two checks.",
        "cases": [pair, empty, resolved],
    }, indent=2))


if __name__ == "__main__":
    main()
