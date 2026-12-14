"""Offline regression tests for slot isolation, scheduling and accounting."""
import json
import tempfile
import threading
import unittest
from collections import Counter
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from external.__main__ import main
from external.common import records
from external.ledger import Ledger
from external.praus_client import Transport, transcript
from external.runner import Job, schedule


def response(cost=1, **fields):
    return dict(usage=dict(prompt_tokens=2, cached_tokens=1, completion_tokens=1),
                cost_micro_usd=cost, **fields)


class ParallelRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wave = self.root / "wave"
        sockets = patch("socket.socket", side_effect=AssertionError("network"))
        sockets.start()
        self.addCleanup(sockets.stop)

    def job(self, name="test", items=1, cap=1000, **cfg):
        data = {"items": [dict(id=str(i), answer="4", responses=["{4}"] * 5)
                          for i in range(items)]}
        with patch("external.plan.inputs", return_value=(data, {}, self.root)):
            return Job.create("zerobench", name, dict(praus_reserve=10, **cfg), cap=cap,
                              wave=self.wave, private=self.root / "private")

    def audit(self, cap, count):
        # Replay every prefix, not just the final balance.
        active, settled = {}, 0
        for event in records(self.wave / "ledger.json"):
            key = event.get("call_id")
            if event["kind"] == "reserved":
                self.assertNotIn(key, active)
                active[key] = event["reserve"]
            elif event["kind"] == "settled":
                self.assertLessEqual(event["exposure_micro_usd"], active.pop(key))
                settled += event["exposure_micro_usd"]
            self.assertLessEqual(settled + sum(active.values()), cap)
        self.assertEqual(active, {})
        ledger = Ledger(self.wave)
        ledger.refresh()
        self.assertEqual(len(ledger.calls), count)
        self.assertTrue(all(c["kind"] == "settled" for c in ledger.calls.values()))
        self.assertEqual(ledger.total["all"], settled)
        return settled

    def test_step_limit_and_local_error_are_published_then_run_continues(self):
        job = self.job()
        calls = []
        class Loop:
            def step(self, messages, tools, metered):
                calls.append(len(messages))
                call = dict(id=str(len(calls)), function=dict(name="test", arguments="{}"))
                return dict(status="requires_action", message=dict(role="assistant", tool_calls=[call]))

        def answer(slot, item, sample):
            if slot == 1:
                return transcript(Loop(), [], [], lambda *_: ("ok", []), None)
            if slot == 2:
                raise TimeoutError("do not publish this")
            return "{4}"

        with patch.object(job, "answer", answer):
            summary = job.stage("run", True)
        self.assertEqual(summary["concurrency"], 1)
        self.assertEqual(len(calls), 64)
        rows = job.answers()
        self.assertEqual([r["status"] for r in rows],
                         ["completed", "failed", "failed", "completed", "completed"])
        self.assertEqual(rows[1]["reason"], "step_limit")
        self.assertNotIn("do not publish", (job.dir / "answers.jsonl").read_text())
        result = job.stage("judge", True)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["metrics"]["pass@1"], 60)
        self.assertEqual(result["zeroed"], [1, 2])
        self.assertEqual([r["score"] for r in records(job.dir/"grades.jsonl")], [1, 0, 0, 1, 1])
        self.assertIn("step_limit", (job.dir / "README.md").read_text())

    def test_eight_workers_out_of_order_and_one_receipt_per_call(self):
        job = self.job(items=4, cap=150)
        together = threading.Barrier(8, timeout=5)
        release_first = threading.Event()
        active = peak = 0
        lock = threading.Lock()

        def answer(slot, item, sample):
            def send():
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                try:
                    if slot < 8:
                        together.wait()
                    if slot == 0 and not release_first.wait(5):
                        raise TimeoutError
                    if slot == 8:
                        release_first.set()
                    return response(3)
                finally:
                    with lock:
                        active -= 1
            job.meter.call(slot, "praus", send, str(slot))
            return "{4}"

        with patch.object(job, "answer", answer):
            summary = job.stage("run", True, concurrency=8)
        self.assertEqual(peak, 8)
        self.assertEqual(summary["zeroed"], [])
        self.assertEqual((summary["answered"], summary["cost_micro_usd"]), (20, 60))
        rows = records(job.dir / "answers.jsonl")
        self.assertNotEqual(rows[0]["slot"], 0)
        self.assertEqual([(r["item"], r["sample"]) for r in job.answers()], list(schedule(job.plan)))
        self.assertEqual({r["slot"] for r in records(job.dir/"receipts.jsonl")}, set(range(20)))
        self.assertEqual(job.stage("judge", True)["score"], 100)
        self.assertEqual(job.stage("score", True)["concurrency"], 8)
        self.assertEqual(self.audit(150, 20), 60)

    def test_cap_drains_inflight_calls_and_grades_sparse_slots(self):
        job = self.job(cap=20)
        started = threading.Barrier(3, timeout=5)
        refused = threading.Event()
        def answer(slot, *_):
            if slot == 0:
                started.wait()
                try:
                    job.meter.call(slot, "praus", lambda: response(), "over")
                finally:
                    refused.set()
            def send():
                started.wait()
                if not refused.wait(5):
                    raise TimeoutError
                return response(6)
            job.meter.call(slot, "praus", send, str(slot))
            return "{4}"

        with patch.object(job, "answer", answer):
            summary = job.stage("run", True, concurrency=3)
        self.assertEqual(summary["state"], "partial")
        self.assertEqual(summary["failures"], ["benchmark cap"])
        self.assertEqual((summary["answered"], summary["graded"]), (2, 2))
        self.assertEqual([r["slot"] for r in records(job.dir/"grades.jsonl")], [1, 2])
        self.assertEqual(self.audit(20, 2), 12)

    def test_mixed_failures_close_reservations_and_continue(self):
        job = self.job()
        def answer(slot, *_):
            def send():
                if slot == 0:
                    raise Transport()
                if slot == 1:
                    return response(0, _failed=True)
                if slot == 2:
                    raise ValueError("bad data")
                return response(2)
            job.meter.call(slot, "praus", send, str(slot))
            return "{4}"

        with patch.object(job, "answer", answer):
            s = job.stage("run", True, concurrency=3)
        self.assertEqual(s["answered"], 5)
        self.assertEqual(s["zeroed"], [0, 1, 2])
        self.assertEqual((s["cost_micro_usd"], s["held_micro_usd"]), (4, 30))
        self.assertEqual(self.audit(1000, 6), 34)
        self.assertEqual(Counter(r["slot"] for r in records(job.dir/"receipts.jsonl"))[0], 2)

    def test_grant_and_ledger_failures_are_terminal(self):
        for key in ("_grant", "_ledger"):
            job = self.job(key)
            def answer(slot, *_):
                job.meter.call(slot, "praus", lambda: {key: True, "_failed": True,
                                                       "cost_micro_usd": 0}, "denied")
            with patch.object(job, "answer", answer):
                s = job.stage("run", True)
            self.assertEqual((s["state"], s["answered"]), ("partial", 0))
            self.assertEqual(len(records(job.dir / "receipts.jsonl")), 1)
        self.assertEqual(self.audit(1000, 2), 0)
        job = self.job("corrupt")
        with (self.wave / "ledger.json").open("a") as f:
            f.write("torn")
        with patch.object(job, "answer", answer):
            s = job.stage("run", True, concurrency=4)
        self.assertEqual(s["failures"], ["ledger failure"])
        self.assertEqual(s["answered"], 0)

    def test_expired_grant_no_dispatch(self):
        grant = dict(payload=json.dumps(dict(sourceCommit="test", fromMs=1, untilMs=2)))
        job = self.job(grant=grant)
        with patch.dict("os.environ", PRAUS_BENCH_GATE="test"), patch.object(job, "answer") as answer:
            s = job.stage("run", True, concurrency=4)
        answer.assert_not_called()
        self.assertEqual(s["failures"], ["grant unavailable"])
        self.audit(1000, 0)

    def test_grader_exception_is_local(self):
        job = self.job()
        job.stage("run", True)
        with patch.object(job, "grade", side_effect=[1, ValueError(), 1, 1, 1]):
            s = job.stage("judge", True)
        self.assertEqual(s["item_failures"], [dict(slot=1, reason="grade_error")])
        self.assertEqual((s["state"], s["graded"], s["metrics"]["pass@1"]), ("complete", 5, 80))

    def test_invalid_concurrency_rejected_before_attempt(self):
        job = self.job()
        for n in (0, 9, -1):
            with self.assertRaises(ValueError):
                job.stage("run", True, concurrency=n)
            with patch("sys.argv", ["external","run","--plan","unused","--concurrency",str(n)]), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 2)
        self.assertEqual(job.state["stage"], "planned")
