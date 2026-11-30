"""Authored entry controls; no measured qualification cases are imported."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry as e


def source(examples=((-1, -1), (1, 1))):
    seen = {x for x, _ in examples}
    return {"id": "authored-optional-entry", "examples": [{"x": x, "y": y} for x, y in examples],
            "domain": list(range(-3, 4)), "operations": ["add1", "sub1", "double", "square"],
            "maxLength": 3, "ports": [{"id": "p" + str(i), "label": "input " + str(x), "x": x}
                                    for i, x in enumerate(x for x in range(-3, 4) if x not in seen)]}


def reader(public, values=None):
    values = values or {}
    inputs = {p["id"]: p["x"] for p in public["ports"]}
    def observe(request):
        x = inputs[request["port"]]
        value = values.get(x, x)
        return None if value is None else dict(request, value=value)
    return observe


def ask(client, x, i):
    return client.handle({"action": "ask", "sourceSHA256": client.source_sha,
                          "question": {"id": "q" + str(i), "x": x}})


def inspect(client):
    return client.handle({"action": "inspect", "sourceSHA256": client.source_sha})


class EntryControls(unittest.TestCase):
    def client(self, public=None, values=None, **kwargs):
        public = public or source()
        return e.OptionalChallengerEntry(public, reader(public, values), **kwargs)

    def test_default_disabled_no_runtime_or_calls(self):
        with patch.object(e.runtime, "BoundedExceptionEpisode", side_effect=AssertionError("runtime created")):
            for enabled in (False,):
                client = self.client(enabled=enabled)
                for reply in (ask(client, 3, 0), inspect(client)):
                    self.assertEqual(reply["status"], "disabled")
                    self.assertIsNone(reply["answer"])
                    self.assertIsNone(reply["evidence"])
                    self.assertIsNone(reply["state"])
                    self.assertTrue(all(v == 0 for v in reply["budget"].values()))
            default = self.client()
            self.assertEqual(ask(default, 3, 0)["status"], "disabled")

    def test_strict_host_configuration(self):
        for enabled in (0, 1, None, "true", [], {}):
            with self.assertRaises(ValueError):
                self.client(enabled=enabled)
        for cap in (-1, 20001, True, 1.5, "20000"):
            with self.assertRaises(ValueError):
                self.client(work_limit=cap)
        with self.assertRaises(TypeError):
            e.OptionalChallengerEntry(source(), None)
        with self.assertRaises(ValueError):
            self.client(expected_source="stale")
        bad = source(); bad["domain"][0] = True
        with self.assertRaises(ValueError):
            self.client(bad)

    def test_exact_direct_equivalence_and_matching_evidence(self):
        for public, values, questions in [
            (source(), {2: 3, 3: 4}, [3, -3, 0, 2, 3, -1]),
            (source(), {-3: 17}, [-3, 3, -2, 0, -3, -1]),
            (source(), {-2: None}, [-3, 3, -2, 0, -3, -1]),
            (source(((0, 71), (1, -83))), {}, [2, 3, -2, -3, 2, 0]),
        ]:
            with patch.object(e.runtime.base.secrets, "token_hex", lambda n: "b" * (2 * n)):
                client = self.client(public, values, enabled=True)
                direct = e.runtime.BoundedExceptionEpisode(public, reader(public, values), "challenger")
            self.assertEqual(inspect(client)["state"], direct.snapshot())
            for i, x in enumerate(questions):
                actual = ask(client, x, i)
                expected = direct.ask({"id": "q" + str(i), "x": x})
                self.assertEqual(actual["status"], "evaluated")
                self.assertEqual(actual["answer"], expected)
                self.assertEqual(actual["evidence"], direct.snapshot()["evidenceSnapshots"][i])
                self.assertEqual(actual["budget"], expected["budget"])
                self.assertEqual(e.runtime.base.digest(actual["evidence"]["evidence"]), actual["evidence"]["hash"])
                self.assertEqual(actual["evidence"]["hash"], expected["evidenceSnapshotHash"])
                self.assertEqual(inspect(client)["state"], direct.snapshot())

    def test_one_session_and_shared_six_question_budget(self):
        host, _ = e.runtime.base.previous.frozen_modules()
        with patch.object(host, "ProbeSession", wraps=host.ProbeSession) as sessions:
            client = self.client(enabled=True)
            for i, x in enumerate((-3, 3, -2, 0, -3, -1)):
                self.assertEqual(ask(client, x, i)["status"], "evaluated")
            self.assertEqual(sessions.call_count, 1)
        saved = inspect(client)["state"]
        self.assertEqual(saved["host"]["portCalls"], 2)
        self.assertEqual(saved["host"]["fullChecks"], 2)
        self.assertEqual(len(saved["questions"]), 6)
        ports = {p["id"]: p["x"] for p in saved["source"]["ports"]}
        self.assertTrue(all(ports[s["port"]] != s["target"] for s in saved["steps"]))
        self.assertEqual(len({s["port"] for s in saved["steps"]}), 2)
        rejected = ask(client, 2, 6)
        self.assertEqual(rejected["status"], "invalid_request")
        self.assertIsNone(rejected["evidence"])
        self.assertEqual(inspect(client)["state"], saved)

    def test_envelope_rejections_do_not_mutate_runtime(self):
        client = self.client(enabled=True)
        valid = {"action": "ask", "sourceSHA256": client.source_sha, "question": {"id": "q0", "x": 3}}
        requests = [None, [], True, {}, {"action": "reset", "sourceSHA256": client.source_sha},
                    {**valid, "sourceSHA256": "wrong"}, {**valid, "sourceSHA256": True},
                    {**valid, "action": True}, {**valid, "question": {"id": "q0", "x": True}},
                    {**valid, "question": {"id": "q0", "x": 3.0}},
                    {**valid, "question": {"id": "q0", "x": 4}},
                    {**valid, "question": {"id": "", "x": 3}},
                    {**valid, "question": {"id": 0, "x": 3}},
                    {**valid, "question": {"id": "q0", "x": 3, "answer": 4}},
                    {"action": "inspect", "sourceSHA256": client.source_sha, "question": {}},
                    {**valid, "source": source()}, {**valid, "reader": {}},
                    {**valid, "budget": 20000}, {**valid, "enabled": True},
                    {**valid, "reading": 4}, {**valid, "hypotheses": []}]
        before = inspect(client)["state"]
        for request in requests:
            reply = client.handle(request)
            self.assertEqual(reply["status"], "invalid_request", request)
            self.assertIsNone(reply["answer"])
            self.assertIsNone(reply["evidence"])
            self.assertIsNone(reply["state"])
            self.assertEqual(reply["budget"], before["budget"])
            self.assertEqual(inspect(client)["state"], before)

    def test_duplicate_does_not_attach_previous_evidence(self):
        client = self.client(enabled=True)
        first = ask(client, 3, 0)
        self.assertEqual(first["status"], "evaluated")
        before = inspect(client)["state"]
        duplicate = ask(client, -3, 0)
        self.assertEqual(duplicate["status"], "invalid_request")
        self.assertIsNone(duplicate["answer"])
        self.assertIsNone(duplicate["evidence"])
        self.assertEqual(inspect(client)["state"], before)

    def test_detached_source_replies_and_readonly_digest(self):
        public = source()
        client = self.client(public, enabled=True)
        digest = client.source_sha
        public["examples"][0]["y"] = 99
        self.assertEqual(client.source_sha, digest)
        with self.assertRaises(AttributeError):
            client.source_sha = "changed"
        reply = ask(client, 3, 0)
        stable = deepcopy(inspect(client)["state"])
        reply["answer"]["value"] = 99
        reply["evidence"]["evidence"]["survivors"].clear()
        reply["contract"]["limits"]["receiptChecks"] = 99
        snapshot = inspect(client)
        snapshot["state"]["cacheEvidence"].clear()
        snapshot["budget"]["remaining"] = 99
        self.assertEqual(inspect(client)["state"], stable)
        self.assertEqual(inspect(client)["contract"]["limits"]["receiptChecks"], 2)

    def test_callback_reentry_cannot_expose_partial_dispatch(self):
        public = source()
        ordinary = reader(public)
        holder, returned = {}, []
        def observe(request):
            returned.append(inspect(holder["client"]))
            returned.append(ask(holder["client"], 0, 5))
            return ordinary(request)
        client = e.OptionalChallengerEntry(public, observe, enabled=True)
        holder["client"] = client
        reply = ask(client, 3, 0)
        self.assertEqual(reply["status"], "evaluated")
        self.assertEqual(len(returned), 2)
        for busy in returned:
            self.assertEqual(busy["status"], "busy")
            self.assertTrue(all(busy[k] is None for k in ("answer", "evidence", "state", "budget")))
        self.assertEqual(len(inspect(client)["state"]["questions"]), 1)

    def test_concurrent_asks_keep_their_own_evidence(self):
        public = source()
        ordinary = reader(public)
        entered, release, second_started = threading.Event(), threading.Event(), threading.Event()
        count = 0
        def observe(request):
            nonlocal count
            count += 1
            if count == 1:
                entered.set()
                if not release.wait(5):
                    raise AssertionError("test release timed out")
            return ordinary(request)
        client = e.OptionalChallengerEntry(public, observe, enabled=True)
        def second():
            second_started.set()
            return ask(client, -3, 1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(ask, client, 3, 0)
            try:
                self.assertTrue(entered.wait(5))
                following = pool.submit(second)
                self.assertTrue(second_started.wait(5))
                self.assertFalse(following.done())
            finally:
                release.set()
            replies = [first.result(timeout=5), following.result(timeout=5)]
        for i, reply in enumerate(replies):
            self.assertEqual(reply["status"], "evaluated")
            self.assertEqual(reply["answer"]["question"]["id"], "q" + str(i))
            self.assertEqual(reply["answer"]["questionSHA256"], reply["evidence"]["evidence"]["questionSHA256"])
            self.assertEqual(reply["answer"]["index"], i)
        self.assertEqual(inspect(client)["budget"]["receiptChecksUsed"], 2)

    def test_post_dispatch_failure_preserves_engine_budget_and_facts(self):
        client = self.client(enabled=True)
        engine = client._engine
        with patch.object(engine, "_evidence", side_effect=RuntimeError("injected after dispatch")):
            reply = ask(client, 3, 0)
        self.assertEqual(reply["status"], "entry_error")
        self.assertIsNone(reply["answer"])
        self.assertIsNone(reply["evidence"])
        self.assertEqual(reply["budget"]["receiptChecksUsed"], 1)
        self.assertIs(client._engine, engine)
        after = inspect(client)
        self.assertEqual(after["status"], "inspected")
        self.assertEqual(len(after["state"]["cacheEvidence"]), 3)
        self.assertEqual(len(after["state"]["questions"]), 1)
        self.assertEqual(len(after["state"]["responses"]), 0)
        for i in (1, 2):
            blocked = ask(client, -3, i)
            self.assertEqual(blocked["status"], "entry_faulted")
            self.assertEqual(blocked["budget"], after["budget"])
        self.assertEqual(inspect(client)["state"], after["state"])

    def test_snapshot_assembly_fault_reports_current_budget(self):
        client = self.client(enabled=True)
        engine = client._engine
        with patch.object(engine, "snapshot", side_effect=RuntimeError("injected report fault")):
            reply = ask(client, 3, 0)
        self.assertEqual(reply["status"], "entry_error")
        self.assertEqual(reply["budget"]["receiptChecksUsed"], 1)
        self.assertEqual(inspect(client)["state"]["responses"][0]["question"]["id"], "q0")
        self.assertEqual(ask(client, -3, 1)["status"], "entry_faulted")

    def test_bad_evidence_pair_fails_closed(self):
        client = self.client(enabled=True)
        original = client._engine.snapshot
        def changed():
            saved = original()
            if saved["evidenceSnapshots"]:
                saved["evidenceSnapshots"][0]["hash"] = "incorrect"
            return saved
        with patch.object(client._engine, "snapshot", side_effect=changed):
            reply = ask(client, 3, 0)
        self.assertEqual(reply["status"], "entry_error")
        self.assertEqual(reply["budget"]["receiptChecksUsed"], 1)
        self.assertEqual(ask(client, -3, 1)["status"], "entry_faulted")

    def test_callback_failures_are_runtime_outcomes_not_new_grants(self):
        public = source()
        def stale(request):
            return dict(request, sourceSHA256="stale", value=0)
        def malformed(request):
            return {"value": 0}
        def noninteger(request):
            return dict(request, value=True)
        def exploded(request):
            raise RuntimeError("unavailable transport")
        for callback in (lambda request: None, stale, malformed, noninteger, exploded):
            client = e.OptionalChallengerEntry(public, callback, enabled=True)
            for i, x in enumerate((3, -3, 0, 2, 3, -1)):
                reply = ask(client, x, i)
                self.assertEqual(reply["status"], "evaluated")
            saved = inspect(client)["state"]
            self.assertLessEqual(saved["host"]["portCalls"], 2)
            self.assertEqual(saved["host"]["portCalls"], saved["host"]["fullChecks"])
            self.assertEqual(len(saved["cacheEvidence"]), 2)
            self.assertTrue(all(r["status"] != "accepted" for r in saved["receipts"]))

    def test_zero_and_exact_dispatch_work_limits(self):
        client = self.client(enabled=True, work_limit=0)
        reply = ask(client, 3, 0)
        self.assertEqual(reply["status"], "evaluated")
        self.assertEqual(reply["answer"]["status"], "work_limit")
        self.assertEqual(reply["budget"]["receiptChecksUsed"], 0)
        reference = self.client(enabled=True)
        ask(reference, 3, 0)
        cutoff = inspect(reference)["state"]["steps"][0]["workUsedBeforeDispatch"]
        for cap, expected in ((cutoff - 1, 0), (cutoff, 1)):
            capped = self.client(enabled=True, work_limit=cap)
            ask(capped, 3, 0)
            saved = inspect(capped)["state"]
            self.assertEqual(saved["host"]["portCalls"], expected)
            self.assertEqual(len(saved["cacheEvidence"]), 2 + expected)
            self.assertLessEqual(saved["workUsed"], cap)

    def test_out_of_family_error_is_not_relabelled_verified(self):
        client = self.client(values={-3: 17}, enabled=True)
        reply = ask(client, -3, 0)
        self.assertEqual(reply["status"], "evaluated")
        self.assertEqual((reply["answer"]["status"], reply["answer"]["value"]), ("conditional", -3))
        self.assertIn("true world", reply["answer"]["condition"])
        self.assertEqual(reply["contract"]["inference"], "conditional_on_supplied_family_and_faithful_observations")


if __name__ == "__main__":
    unittest.main()
