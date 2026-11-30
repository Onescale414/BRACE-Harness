"""Package controls using the public facade and detached reply data only."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brace_explanation import OptionalExplainedEntry
from demo import source, ask, inspect


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


class PublicPackageControls(unittest.TestCase):
    def check_evidence(self, reply):
        self.assertEqual(reply["status"], "evaluated")
        answer, envelope = reply["answer"], reply["evidence"]
        evidence = envelope["evidence"]
        self.assertEqual(digest(evidence), envelope["hash"])
        self.assertEqual(answer["evidenceSnapshotHash"], envelope["hash"])
        self.assertEqual(answer["questionSHA256"], evidence["questionSHA256"])
        self.assertEqual(answer["sourceSHA256"], evidence["sourceSHA256"])
        if "explanation" in answer:
            self.assertEqual(answer["explanation"], evidence["unresolvedExplanation"])

    def test_pair_is_complete_and_bound_without_spending_the_last_check(self):
        public = source("public-pair", ((-1, -4), (3, 0)))
        inputs = {p["id"]: p["x"] for p in public["ports"]}
        attempts = []

        def observe(request):
            x = inputs[request["port"]]
            attempts.append(x)
            return None if x == -3 else dict(request, value=x - 3)

        session = OptionalExplainedEntry(public, observe, enabled=True)
        first = ask(session, 2, 0)
        self.check_evidence(first)
        self.assertEqual(attempts, [])
        reply = ask(session, -2, 1)
        self.check_evidence(reply)
        self.assertEqual(attempts, [-3])
        self.assertEqual(reply["answer"]["status"], "unresolved")
        detail = reply["answer"]["explanation"]
        self.assertEqual(detail["status"], "indistinguishable_pair")
        self.assertEqual(detail["remainingChecks"], 1)
        self.assertEqual(detail["pair"]["targetAnswers"], [-5, -6])
        state = inspect(session)["state"]
        signatures = {g["id"]: g["signature"] for g in state["exceptionFamily"]["admittedGroups"]}
        left, right = detail["pair"]["hypotheses"]
        self.assertIn(left, reply["answer"]["survivors"])
        self.assertIn(right, reply["answer"]["survivors"])
        self.assertEqual(detail["pair"]["targetAnswers"], [signatures[h][1] for h in (left, right)])
        self.assertEqual([(p["port"], p["x"]) for p in detail["eligiblePorts"]],
                         [(p["port"], p["x"]) for p in detail["pair"]["agreements"]])
        for agreement in detail["pair"]["agreements"]:
            index = agreement["x"] + 3
            self.assertEqual(signatures[left][index], agreement["value"])
            self.assertEqual(signatures[right][index], agreement["value"])
        self.assertEqual([(p["x"], p["value"]) for p in detail["pair"]["agreements"]],
                         [(0, -3), (1, -2), (2, -1)])
        retained = deepcopy(state)
        detail["pair"]["targetAnswers"][0] = 999
        self.assertEqual(inspect(session)["state"], retained)
        self.assertEqual(attempts, [-3])
        self.assertEqual(retained["budget"]["remaining"], 1)

    def test_failed_callbacks_share_two_checks_and_never_enter_facts(self):
        for mode in ("unavailable", "invalid"):
            with self.subTest(mode=mode):
                public = source("public-failed-" + mode)
                attempts = []

                def observe(request):
                    attempts.append(deepcopy(request))
                    return None if mode == "unavailable" else dict(request, sequence=0, value=7)

                session = OptionalExplainedEntry(public, observe, enabled=True)
                replies = [ask(session, x, i) for i, x in enumerate((3, -3, 0, 2, 3, -1))]
                for reply in replies:
                    self.check_evidence(reply)
                saved = inspect(session)["state"]
                self.assertEqual(len(attempts), 2)
                self.assertEqual(saved["budget"]["receiptChecksUsed"], 2)
                self.assertEqual(saved["budget"]["remaining"], 0)
                self.assertEqual(len(saved["cacheEvidence"]), 2)
                self.assertTrue(all(f["origin"] == "setup" for f in saved["cacheEvidence"]))
                self.assertTrue(all(r["status"] != "accepted" for r in saved["receipts"]))
                self.assertTrue(any(r["answer"].get("explanation", {}).get("status") ==
                                    "check_budget_exhausted" for r in replies))
                self.assertEqual(replies[-1]["answer"]["status"], "observed")
                self.assertEqual(replies[-1]["answer"]["value"], -1)
                self.assertLessEqual(saved["budget"]["workUsed"], 20000)

    def test_invalid_envelopes_cannot_reset_or_rebind_an_explained_session(self):
        public = source("public-envelope")
        session = OptionalExplainedEntry(public, lambda request: None, enabled=True)
        for i, x in enumerate((3, -3, 0, 2, 3, -1)):
            self.check_evidence(ask(session, x, i))
        saved = inspect(session)["state"]
        valid = {"action": "ask", "sourceSHA256": session.source_sha,
                 "question": {"id": "q6", "x": 2}}
        for invalid in (
            valid,
            {**valid, "question": {"id": "q0", "x": 2}},
            {**valid, "sourceSHA256": "wrong"},
            {"action": "reset", "sourceSHA256": session.source_sha},
            {**valid, "budget": 3},
            {**valid, "reading": 4},
        ):
            reply = session.handle(invalid)
            self.assertEqual(reply["status"], "invalid_request")
            self.assertIsNone(reply["evidence"])
            self.assertEqual(inspect(session)["state"], saved)

    def test_disabled_and_zero_work_are_not_new_observation_grants(self):
        public = source("public-limits")
        calls = []
        reader = lambda request: calls.append(request)
        disabled = OptionalExplainedEntry(public, reader)
        self.assertEqual(ask(disabled, 3, 0)["status"], "disabled")
        self.assertEqual(calls, [])
        zero = OptionalExplainedEntry(public, reader, enabled=True, work_limit=0)
        reply = ask(zero, 3, 0)
        self.check_evidence(reply)
        self.assertEqual(reply["answer"]["status"], "work_limit")
        self.assertEqual(reply["budget"]["receiptChecksUsed"], 0)
        self.assertEqual(calls, [])
        limits = reply["contract"]["limits"]
        self.assertEqual((limits["portAttempts"], limits["receiptChecks"], limits["questions"]), (2, 2, 6))
        for cap in (20001, True, -1):
            with self.assertRaises(ValueError):
                OptionalExplainedEntry(public, reader, enabled=True, work_limit=cap)


if __name__ == "__main__":
    unittest.main(verbosity=2)
