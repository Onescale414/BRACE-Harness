"""Run the documented optional entry without reading runtime internals."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry import OptionalChallengerEntry


def main():
    source = {
        "id": "public-shaped-offset-example",
        "examples": [{"x": -1, "y": -1}, {"x": 1, "y": 1}],
        "domain": list(range(-3, 4)),
        "operations": ["add1", "sub1", "double", "square"], "maxLength": 3,
        "ports": [{"id": "p" + str(i), "label": "input " + str(x), "x": x}
                  for i, x in enumerate((-3, -2, 0, 2, 3))],
    }
    inputs = {port["id"]: port["x"] for port in source["ports"]}

    def observe(request):
        x = inputs[request["port"]]
        value = x + 1 if x in (2, 3) else x
        return dict(request, value=value)

    client = OptionalChallengerEntry(source, observe, enabled=True)
    replies = []
    for i, x in enumerate((3, -3, 0, 2, 3, -1)):
        reply = client.handle({"action": "ask", "sourceSHA256": client.source_sha,
                               "question": {"id": "q" + str(i), "x": x}})
        assert reply["status"] == "evaluated"
        assert reply["answer"]["value"] == (x + 1 if x in (2, 3) else x)
        replies.append({"question": x, "status": reply["answer"]["status"],
                        "value": reply["answer"]["value"],
                        "evidenceHash": reply["evidence"]["hash"],
                        "checksUsed": reply["budget"]["receiptChecksUsed"]})
    inspection = client.handle({"action": "inspect", "sourceSHA256": client.source_sha})
    assert inspection["status"] == "inspected"
    assert inspection["budget"]["receiptChecksUsed"] <= 2
    print(json.dumps({"example": "optional-scoped-challenger", "replies": replies,
                      "budget": inspection["budget"]}, indent=2))


if __name__ == "__main__":
    main()
