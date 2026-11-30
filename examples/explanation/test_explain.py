"""Focused semantic controls; authoritative execution uses qualification.py."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from explain import diagnose


class WorkLimit(RuntimeError):
    pass


class Meter:
    def __init__(self, limit=20000):
        self.limit, self.used, self.counts = limit, 0, {}

    def charge(self, name, amount=1):
        if self.used + amount > self.limit:
            raise WorkLimit("control limit")
        self.used += amount
        self.counts[name] = self.counts.get(name, 0) + amount


def inputs():
    a = list(range(-3, 4))
    b = list(a)
    b[3] = 7
    return {"groups": {"a": a, "b": b}, "survivors": ["a", "b"],
            "ports": [{"id": "left", "x": -1}, {"id": "right", "x": 1}],
            "target": 0, "used": [], "remaining": 2}


class ExplanationControls(unittest.TestCase):
    def call(self, data, work=None):
        before = deepcopy(data)
        result = diagnose(**data, work=work or Meter())
        self.assertEqual(data, before)
        return result

    def test_full_pair_witness_is_exact_and_detached(self):
        data = inputs()
        result = self.call(data)
        self.assertEqual(result["status"], "indistinguishable_pair")
        self.assertEqual(result["pair"], {
            "hypotheses": ["a", "b"], "targetAnswers": [0, 7],
            "agreements": [{"port": "left", "x": -1, "value": -1},
                           {"port": "right", "x": 1, "value": 1}]})
        result["pair"]["hypotheses"][0] = "changed"
        result["eligiblePorts"][0]["x"] = 3
        self.assertEqual(data, inputs())

    def test_one_distinguishing_port_prevents_witness(self):
        data = inputs()
        data["groups"]["b"][4] = 5
        result = self.call(data)
        self.assertEqual(result["status"], "no_indistinguishable_pair")
        self.assertIsNone(result["pair"])
        self.assertIn("does not prove resolution", result["limitation"])

    def test_pair_does_not_claim_all_other_branches_impossible(self):
        data = inputs()
        data["groups"]["c"] = [99] * 7
        data["survivors"].append("c")
        result = self.call(data)
        self.assertEqual(result["pair"]["hypotheses"], ["a", "b"])
        self.assertIn("Another observation outcome may reject both", result["limitation"])
        # A left=99 reading would retain c and exclude the indistinguishable pair.
        self.assertEqual([h for h in data["survivors"] if data["groups"][h][2] == 99], ["c"])

    def test_used_and_current_target_ports_are_excluded(self):
        data = inputs()
        data["ports"].append({"id": "target", "x": 0})
        data["groups"]["b"][4] = 5
        data["used"] = ["right"]
        result = self.call(data)
        self.assertEqual(result["status"], "indistinguishable_pair")
        self.assertEqual(result["eligiblePorts"], [{"port": "left", "x": -1}])

    def test_budget_exhaustion_is_not_a_port_witness(self):
        data = inputs()
        data["remaining"] = 0
        result = self.call(data)
        self.assertEqual(result["status"], "check_budget_exhausted")
        self.assertIsNone(result["pair"])
        self.assertEqual(result["remainingChecks"], 0)

    def test_source_ids_and_labels_keep_existing_length_allowance(self):
        data = inputs()
        data["ports"][0]["id"] = "p" * 300
        data["ports"][0]["label"] = "location " * 50
        result = self.call(data)
        self.assertEqual(result["status"], "indistinguishable_pair")
        self.assertEqual(result["pair"]["agreements"][0]["port"], "p" * 300)

    def test_no_ports_has_no_vacuous_witness(self):
        data = inputs()
        data["used"] = ["left", "right"]
        result = self.call(data)
        self.assertEqual(result["status"], "no_eligible_ports")
        self.assertIsNone(result["pair"])
        self.assertEqual(result["eligiblePorts"], [])

    def test_empty_singleton_and_target_agreement_are_distinct(self):
        data = inputs()
        data["survivors"] = []
        self.assertEqual(self.call(data)["status"], "no_survivors")
        data["survivors"] = ["a"]
        self.assertEqual(self.call(data)["status"], "target_agreement")
        data["survivors"] = ["a", "b"]
        data["groups"]["b"][3] = 0
        self.assertEqual(self.call(data)["status"], "target_agreement")

    def test_no_pair_does_not_guarantee_one_check_solves(self):
        data = inputs()
        # All signatures differ on some port, but either single reading leaves
        # two distinct answers; more than pairwise distinguishability is needed.
        data["groups"] = {}
        for i, bits in enumerate(((0, 0), (0, 1), (1, 0), (1, 1))):
            signature = [0] * 7
            signature[2], signature[4], signature[3] = bits[0], bits[1], i
            data["groups"][str(i)] = signature
        data["survivors"] = list(data["groups"])
        data["remaining"] = 1
        result = self.call(data)
        self.assertEqual(result["status"], "no_indistinguishable_pair")
        for coordinate in (2, 4):
            for observed in (0, 1):
                answers = {s[3] for s in data["groups"].values() if s[coordinate] == observed}
                self.assertEqual(len(answers), 2)

    def test_strict_input_limits(self):
        bad = []
        item = inputs(); item["remaining"] = True; bad.append(item)
        item = inputs(); item["remaining"] = 3; bad.append(item)
        item = inputs(); item["target"] = True; bad.append(item)
        item = inputs(); item["groups"]["a"][0] = True; bad.append(item)
        item = inputs(); item["survivors"] = ["a", "a"]; bad.append(item)
        item = inputs(); item["used"] = ["unknown"]; bad.append(item)
        item = inputs(); item["ports"] *= 3; bad.append(item)
        item = inputs(); item["groups"] = {str(i): [0]*7 for i in range(9)}; bad.append(item)
        for data in bad:
            before = deepcopy(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                diagnose(**data, work=Meter())
            self.assertEqual(data, before)

    def test_work_limit_never_returns_partial_witness(self):
        data = inputs()
        meter = Meter()
        result = self.call(data, meter)
        self.assertEqual(result["status"], "indistinguishable_pair")
        for limit in (0, meter.used - 1):
            capped = Meter(limit)
            before = deepcopy(data)
            with self.assertRaises(WorkLimit):
                diagnose(**data, work=capped)
            self.assertLessEqual(capped.used, limit)
            self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
