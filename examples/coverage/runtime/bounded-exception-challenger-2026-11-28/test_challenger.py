"""Authored controls only; do not import trial cases or measured outcomes."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import challenger as c


def source(examples=((-1, -1), (1, 1)), ports=None):
    setup = {x for x, _ in examples}
    ports = ports if ports is not None else [x for x in range(-3, 4) if x not in setup]
    return {"id": "authored-scoped-challenger", "examples": [{"x": x, "y": y} for x, y in examples],
            "domain": list(range(-3, 4)), "operations": ["add1", "sub1", "double", "square"],
            "maxLength": 3, "ports": [{"id": "p" + str(i), "label": "input " + str(x), "x": x}
                                    for i, x in enumerate(ports)]}


def reader(public, values=None):
    values = values or {}
    ports = {p["id"]: p["x"] for p in public["ports"]}
    def read(request):
        x = ports[request["port"]]
        value = values.get(x, x)
        return None if value is None else dict(request, value=value)
    return read


def ask(engine, x, i):
    return engine.ask({"id": "q" + str(i), "x": x})


class ChallengerControls(unittest.TestCase):
    def engine(self, public=None, values=None, method="challenger", **kwargs):
        public = public or source()
        return c.BoundedExceptionEpisode(public, reader(public, values), method, **kwargs)

    def test_baselines_full_snapshots_and_work_unchanged(self):
        for public, values, questions in [
            (source(), {}, [-3, 3, -2, 0, -3, -1]),
            (source(), {-2: None}, [-3, 3, -2, 0, -3, -1]),
            (source(), {-2: 99}, [-3, 3, -2, 0, -3, -1]),
            (source(((0, 0), (1, 1))), {}, [2, 3, -2, -3, 2, 0]),
        ]:
            for method in ("declared", "all_evidence"):
                with patch.object(c.base.secrets, "token_hex", lambda n: "a" * (2 * n)):
                    new = self.engine(public, values, method)
                    old = c.previous.EvidenceCoverageEpisode(public, reader(public, values), method)
                self.assertEqual(new.snapshot(), old.snapshot())
                for i, x in enumerate(questions):
                    self.assertEqual(ask(new, x, i), ask(old, x, i))
                self.assertEqual(new.snapshot(), old.snapshot())

    def test_singleton_admits_four_fixed_alternatives(self):
        saved = self.engine().snapshot()
        family = saved["exceptionFamily"]
        self.assertEqual(family["status"], "expanded")
        self.assertEqual(len(family["originalGroups"]), 1)
        self.assertEqual(len(family["admittedGroups"]), 5)
        self.assertEqual([(x["scope"], x["offset"]) for x in family["candidates"]],
                         [([-3, -2], -1), ([-3, -2], 1), ([2, 3], -1), ([2, 3], 1)])
        self.assertTrue(all(x["validationStatus"] == "verified" for x in family["candidates"]))
        self.assertEqual(saved["host"]["portCalls"], 0)
        self.assertEqual(saved["host"]["fullChecks"], 0)
        self.assertEqual(len(saved["cacheEvidence"]), 2)
        self.assertEqual(len(saved["representation"]["groups"]), 1)
        self.assertLessEqual(saved["ledgerSpecBytes"], 32768)
        self.assertEqual(saved["method"], "challenger")
        self.assertEqual(saved["selectionMethod"], "all_evidence")

    def test_setup_inside_scope_rejects_both_signed_alternatives(self):
        saved = self.engine(source(((-3, -3), (-2, -2)))).snapshot()
        family = saved["exceptionFamily"]
        self.assertEqual(len(family["admittedGroups"]), 3)
        self.assertEqual([x["reason"] for x in family["candidates"]],
                         ["setup_conflict", "setup_conflict", None, None])
        self.assertTrue(all(x["signature"][0] == -3 for x in family["admittedGroups"]))

    def test_all_rejected_keeps_original(self):
        saved = self.engine(source(((-3, -3), (3, 3)))).snapshot()
        family = saved["exceptionFamily"]
        self.assertEqual(family["status"], "no_consistent_alternative")
        self.assertEqual(len(family["admittedGroups"]), 1)
        self.assertEqual(saved["survivors"], ["h0"])

    def test_nonsingleton_and_empty_explicit_scope(self):
        for public, status in [(source(((0, 0), (1, 1))), "skipped_non_singleton"),
                               (source(((0, 71), (1, -83))), "not_applicable")]:
            saved = self.engine(public).snapshot()
            self.assertEqual(saved["exceptionFamily"]["status"], status)
            self.assertEqual(saved["exceptionFamily"]["candidates"], [])
            if status == "not_applicable":
                self.assertEqual(saved["exceptionFamily"]["reason"], "empty_original_family")
                self.assertFalse(saved["ledgerAdmitted"])
            else:
                self.assertEqual(len(saved["ledgerSpec"]["hypotheses"]), len(saved["representation"]["groups"]))

    def test_independent_verifier_rejects_corrupted_witness_table_and_types(self):
        family = self.engine().snapshot()["exceptionFamily"]
        original = family["originalGroups"][0]
        good = {k: deepcopy(v) for k, v in family["candidates"][0].items()
                if k not in ("validationStatus", "reason")}
        self.assertIsNone(c._verify_candidate(good, original, source()["examples"], c.base.constructor.Work()))
        mutations = [("signature", [False] + good["signature"][1:]),
                     ("signature", [10001] + good["signature"][1:]),
                     ("signature", [3] + good["signature"][1:]),
                     ("scope", [-3]), ("scope", [-3, -1]), ("offset", True),
                     ("offset", 2), ("baseProgram", ["double"]), ("baseHypothesis", "h1")]
        for key, value in mutations:
            candidate = deepcopy(good); candidate[key] = value
            self.assertIsNotNone(c._verify_candidate(candidate, original, source()["examples"], c.base.constructor.Work()), key)
        corrupted_original = deepcopy(original); corrupted_original["signature"][0] += 1
        self.assertEqual(c._verify_candidate(good, corrupted_original, source()["examples"], c.base.constructor.Work()),
                         "base_witness_mismatch")

    def test_independent_interpreter_bounds_and_strict_programs(self):
        self.assertEqual(c._replay(["sub1", "double", "square"], c.base.constructor.Work()),
                         [64, 36, 16, 4, 0, 4, 16])
        for invalid in (["unknown"], [True], ["square"] * 4, ("add1",)):
            with self.assertRaises(ValueError):
                c._replay(invalid, c.base.constructor.Work())

    def test_complete_behavior_dedup_control(self):
        work = c.base.constructor.Work()
        self.assertTrue(c._same_behavior(list(range(7)), list(range(7)), work))
        self.assertFalse(c._same_behavior(list(range(7)), list(range(6)) + [7], work))
        self.assertEqual(work.snapshot()["exceptionDedupComparisons"], 14)
        # Frozen nonzero, disjoint-tail alternatives cannot duplicate each other;
        # the exact duplicate is deliberately a synthetic unit control.

    def test_signed_left_and_right_recovery_without_target_read(self):
        for scope, target in [((-3, -2), -3), ((2, 3), 3)]:
            for offset in (-1, 1):
                engine = self.engine(values={x: x + offset for x in scope})
                answer = ask(engine, target, 0)
                self.assertEqual((answer["status"], answer["value"]), ("conditional", target + offset))
                self.assertEqual(answer["budget"]["receiptChecksUsed"], 1)
                saved = engine.snapshot()
                ports = {p["id"]: p["x"] for p in saved["source"]["ports"]}
                measured = ports[saved["steps"][0]["port"]]
                self.assertIn(measured, scope)
                self.assertNotEqual(measured, target)
                self.assertEqual(len(saved["survivors"]), 1)
                self.assertNotEqual(saved["survivors"], ["h0"])
                self.assertEqual(len(saved["cacheEvidence"]), 3)

    def test_single_session_shared_two_checks_and_history(self):
        public = source()
        host, _ = c.base.previous.frozen_modules()
        with patch.object(host, "ProbeSession", wraps=host.ProbeSession) as sessions:
            engine = self.engine(public)
            first = ask(engine, -3, 0); original_answer = deepcopy(first)
            for i, x in enumerate((3, -2, 0, -3, -1), 1):
                ask(engine, x, i)
            self.assertEqual(sessions.call_count, 1)
        saved = engine.snapshot()
        self.assertEqual(saved["host"]["portCalls"], 2)
        self.assertEqual(saved["host"]["fullChecks"], 2)
        self.assertEqual(saved["responses"][0], original_answer)
        self.assertEqual(saved["exceptionFamily"]["admittedGroups"][0]["signature"], list(range(-3, 4)))
        self.assertEqual(len({s["port"] for s in saved["steps"]}), 2)
        ports = {p["id"]: p["x"] for p in public["ports"]}
        self.assertTrue(all(ports[s["port"]] != s["target"] for s in saved["steps"]))
        before = deepcopy(saved)
        self.assertEqual(ask(engine, 2, 6)["status"], "invalid_question")
        self.assertEqual(engine.snapshot(), before)

    def test_unavailable_keeps_disagreement_and_spends_allowance(self):
        public = source()
        engine = self.engine(public, {p["x"]: None for p in public["ports"]})
        answer = ask(engine, -3, 0)
        self.assertEqual(answer["status"], "unresolved")
        self.assertNotIn("value", answer)
        saved = engine.snapshot()
        self.assertLessEqual(saved["host"]["portCalls"], 2)
        self.assertGreaterEqual(saved["host"]["portCalls"], 1)
        self.assertEqual(saved["host"]["fullChecks"], saved["host"]["portCalls"])
        self.assertEqual(len(saved["cacheEvidence"]), 2)
        self.assertEqual(len(saved["survivors"]), 5)

    def test_outside_offset_contradicts_without_reviving_rules(self):
        engine = self.engine(values={-3: -1, -2: 0})
        first = ask(engine, -3, 0)
        self.assertEqual(first["status"], "contradiction")
        saved = engine.snapshot()
        self.assertEqual(saved["survivors"], [])
        self.assertTrue(saved["quarantined"])
        observed = ask(engine, -2, 1)
        self.assertEqual((observed["status"], observed["value"]), ("observed", 0))
        self.assertEqual(engine.snapshot()["exceptionFamily"], saved["exceptionFamily"])
        self.assertEqual(engine.snapshot()["responses"][0], first)

    def test_missing_point_exception_stays_conditional_not_proven(self):
        engine = self.engine(values={-3: 17})
        answer = ask(engine, -3, 0)
        self.assertEqual((answer["status"], answer["value"]), ("conditional", -3))
        self.assertIn("true world", answer["condition"])
        self.assertNotIn(-3, [x["x"] for x in engine.snapshot()["cacheEvidence"]])

    def test_source_projection_and_per_answer_family_binding(self):
        public = source()
        baseline = self.engine(public, method="all_evidence").snapshot()
        engine = self.engine(public)
        initial = engine.snapshot()
        self.assertEqual(initial["representation"], baseline["representation"])
        self.assertEqual(initial["proposal"], baseline["proposal"])
        family = initial["exceptionFamily"]
        self.assertEqual(family["sourceSHA256"], initial["sourceSHA256"])
        self.assertEqual(family["originalProjectionSHA256"], c.base.digest(initial["representation"]))
        digestable = {k: v for k, v in family.items() if k != "familySHA256"}
        self.assertEqual(c.base.digest(digestable), family["familySHA256"])
        answer = ask(engine, -3, 0)
        evidence = engine.snapshot()["evidenceSnapshots"][0]
        self.assertEqual(answer["evidenceSnapshotHash"], c.base.digest(evidence["evidence"]))
        self.assertEqual(evidence["evidence"]["exceptionFamilySHA256"], family["familySHA256"])
        self.assertEqual(evidence["evidence"]["ledgerSpecSHA256"], c.base.digest(initial["ledgerSpec"]))
        family["admittedGroups"][0]["signature"][0] = 1234
        public["examples"][0]["y"] = 1234
        self.assertEqual(engine.snapshot()["exceptionFamily"]["admittedGroups"][0]["signature"][0], -3)
        with self.assertRaises(ValueError):
            self.engine(expected_source="wrong")
        with self.assertRaises(ValueError):
            self.engine(method="unknown")

    def test_work_exhaustion_cannot_admit_partial_expansion(self):
        baseline = self.engine(method="all_evidence").snapshot()
        full = self.engine().snapshot()
        ledger_work = full["work"]["ledgerMetadataCopies"] + full["work"]["ledgerTableCopies"]
        before_commit = full["workUsed"] - ledger_work - full["work"]["exceptionCommitCopies"]
        for limit in (0, baseline["workUsed"], before_commit - 1, before_commit,
                      full["workUsed"] - ledger_work, full["workUsed"] - 1):
            engine = self.engine(work_limit=limit)
            saved = engine.snapshot()
            self.assertEqual(saved["initializationStatus"], "work_limit")
            self.assertFalse(saved["ledgerAdmitted"])
            self.assertIsNone(saved["ledgerSpec"])
            self.assertEqual(saved["exceptionFamily"]["status"], "work_limit")
            self.assertEqual(saved["exceptionFamily"]["admittedGroups"], [])
            self.assertLessEqual(len(engine._groups), 1)
            self.assertEqual(saved["host"]["fullChecks"], 0)
            self.assertLessEqual(saved["workUsed"], limit)
        exact = self.engine(work_limit=full["workUsed"]).snapshot()
        self.assertTrue(exact["ledgerAdmitted"])
        self.assertEqual(len(exact["exceptionFamily"]["admittedGroups"]), 5)

    def test_inherited_host_spec_cap_leaves_no_admitted_expansion(self):
        public = source()
        for port in public["ports"]:
            port["id"] += "x" * 1200
        self.assertLess(len(c.base.encoded(public)), 32768)
        baseline = self.engine(public, method="all_evidence").snapshot()
        self.assertTrue(baseline["ledgerAdmitted"])
        engine = self.engine(public)
        saved = engine.snapshot()
        self.assertEqual(saved["initializationStatus"], "representation_capacity")
        self.assertFalse(saved["ledgerAdmitted"])
        self.assertIsNone(saved["ledgerSpec"])
        self.assertEqual(saved["exceptionFamily"]["status"], "representation_capacity")
        self.assertEqual(saved["exceptionFamily"]["admittedGroups"], [])
        self.assertEqual(len(engine._groups), 1)
        self.assertEqual(saved["host"]["fullChecks"], 0)

    def test_dispatch_cutoff_keeps_received_fact(self):
        reference = self.engine(values={-2: 0})
        ask(reference, -3, 0)
        cutoff = reference.snapshot()["steps"][0]["workUsedBeforeDispatch"]
        engine = self.engine(values={-2: 0}, work_limit=cutoff)
        answer = ask(engine, -3, 0)
        saved = engine.snapshot()
        self.assertEqual(saved["host"]["portCalls"], 1)
        self.assertEqual(saved["host"]["fullChecks"], 1)
        self.assertTrue(any(x["x"] == -2 and x["value"] == 0 for x in saved["cacheEvidence"]))
        self.assertTrue(saved["quarantined"])
        self.assertIn(answer["status"], ("work_limit", "contradiction"))
        before = self.engine(values={-2: 0}, work_limit=cutoff - 1)
        ask(before, -3, 0)
        self.assertEqual(before.snapshot()["host"]["portCalls"], 0)


if __name__ == "__main__":
    unittest.main()
