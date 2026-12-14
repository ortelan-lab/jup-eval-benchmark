"""Circuit decisions, real POSIX signals and crash recovery without network calls."""
import json
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from external.__main__ import main
from external.common import append, records
from external.control import CircuitBreaker
from external.ledger import Ledger, locked
from external.praus_client import ItemError
from external.reconcile import reconcile
from external.runner import Job


class RunControlTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.wave = self.root / "wave"
        self.private = self.root / "private"

    def job(self):
        items = [dict(id=str(i), answer="4") for i in range(4)]
        with patch("external.plan.inputs", return_value=({"items": items}, {}, self.root)):
            return Job.create("zerobench", "test", {"praus_reserve": 10},
                              wave=self.wave, private=self.private)

    def test_five_consecutive_mixed_reasons_after_success(self):
        job = self.job()
        def answer(slot, *_):
            if slot == 4:
                return "{4}"
            raise ItemError("timeout" if slot % 2 else "step_limit")
        with patch.object(job, "answer", answer):
            summary = job.stage("run", True)
        self.assertEqual(summary["state"], "stopped")
        self.assertEqual(summary["stop_reason"], "five_consecutive_failures")
        self.assertEqual(summary["breaker"]["first_slot"], 5)
        self.assertEqual(summary["answered"], 10)
        self.assertEqual(summary["graded"], 10)
        self.assertEqual(len(summary["zeroed"]), 9)
        self.assertIn("stopped", (self.wave/"INDEX.md").read_text())
        self.assertIn(summary["stop_reason"], (job.dir/"README.md").read_text())
        self.assertEqual(job.stage("score", True), summary)
        with self.assertRaises(ValueError):
            job.stage("run", True)

    def test_six_of_first_ten_same_code(self):
        job = self.job()
        def answer(slot, *_):
            if slot in (0, 1, 3, 5, 7, 9):
                raise ItemError("step_limit")
            return "{0}"  # Wrong but successfully executed.
        with patch.object(job, "answer", answer):
            summary = job.stage("run", True)
        self.assertEqual(summary["stop_reason"], "same_reason_first_ten")
        self.assertEqual(summary["breaker"]["code"], "step_limit")
        self.assertEqual(summary["answered"], 10)

    def test_slot_order_gaps_boundary_and_window(self):
        breaker = CircuitBreaker()
        for slot in (1, 3, 7, 5, 9, 11, 15, 17):
            self.assertIsNone(breaker.record(slot, "timeout"))
        for slot in (0, 4):
            self.assertIsNone(breaker.record(slot, "step_limit"))
        self.assertEqual(breaker.record(8, "timeout")["reason"], "same_reason_first_ten")
        breaker = CircuitBreaker()
        for slot in (15, 18, 14, 17):
            self.assertIsNone(breaker.record(slot, "timeout"))
        self.assertEqual(breaker.record(16, "other")["first_slot"], 14)

    def test_breaker_drains_parallel_reservations(self):
        job = self.job()
        first_eight = threading.Barrier(8, timeout=5)
        def answer(slot, *_):
            def send():
                if slot < 8:
                    first_eight.wait()
                if slot >= 5:
                    until = time.monotonic() + 5
                    while not job.meter.stop_reason and time.monotonic() < until:
                        time.sleep(.005)
                return dict(usage=dict(prompt_tokens=1, completion_tokens=1), cost_micro_usd=2)
            job.meter.call(slot, "praus", send, str(slot))
            if slot < 5:
                raise ItemError("step_limit")
            return "{4}"
        with patch.object(job, "answer", answer):
            result = job.stage("run", True, concurrency=8)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["zeroed"], list(range(5)))
        self.assertTrue(8 <= result["answered"] <= 12)
        ledger = Ledger(self.wave)
        ledger.refresh()
        self.assertTrue(all(row["kind"] == "settled" for row in ledger.calls.values()))
        self.assertEqual(ledger.total["all"], result["answered"] * 2)

    def test_judge_breaker(self):
        job = self.job()
        with patch.object(job, "answer", return_value="{4}"):
            job.stage("run", True)
        with patch.object(job, "grade", side_effect=ValueError):
            result = job.stage("judge", True)
        self.assertEqual(result["breaker"]["stage"], "judge")
        self.assertEqual(result["graded"], 5)
        self.assertEqual(result["state"], "stopped")

    def test_real_signals_during_concurrent_dispatch(self):
        # Isolate actual process signals from the unittest driver. The first
        # three workers hold active reservations when the signal arrives.
        child = """
import os, signal, sys, threading, time
from pathlib import Path
from external.runner import Job
root = Path(sys.argv[1])
sig = getattr(signal, sys.argv[2])
prior = signal.getsignal(sig)
job = Job.create('zerobench', 'sig', {'praus_reserve':10},
                 wave=root/'wave', private=root/'private')
ready = threading.Barrier(3, timeout=5)
def answer(slot, *_):
    def send():
        ready.wait()
        if slot == 0:
            os.kill(os.getpid(), sig)
        deadline = time.monotonic() + 5
        while not job.meter.stop_reason and time.monotonic() < deadline:
            time.sleep(.005)
        return dict(usage=dict(prompt_tokens=2, completion_tokens=1), cost_micro_usd=3)
    job.meter.call(slot, 'praus', send, str(slot))
    if slot == 2:
        job.meter.call(slot, 'praus', send, 'must-never-dispatch')
    return '{4}'
job.answer = answer
job.stage('run', True, concurrency=3)
assert signal.getsignal(sig) == prior
"""
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                root = self.root / sig.name
                subprocess.run([sys.executable, "-c", child, str(root), sig.name],
                               check=True, timeout=15)
                directory = root / "wave/zerobench/sig"
                summary = json.loads((directory/"scores.json").read_text())
                self.assertEqual(summary["state"], "stopped")
                self.assertEqual(summary["stop_reason"], sig.name)
                self.assertEqual((summary["answered"], summary["graded"]), (2, 2))
                self.assertEqual(len(records(directory/"receipts.jsonl")), 3)
                ledger = Ledger(root/"wave")
                ledger.refresh()
                self.assertEqual(ledger.total["all"], 9)
                self.assertTrue(all(c["kind"] == "settled" for c in ledger.calls.values()))

    def test_signal_between_reservation_and_send_releases(self):
        job = self.job()
        reserve = job.meter.ledger.reserve
        def interrupt(*args, **kwargs):
            key = reserve(*args, **kwargs)
            job.meter.halt("SIGINT")
            return key
        with patch.object(job.meter.ledger, "reserve", interrupt), patch("builtins.input") as send:
            job.answer = lambda slot, *_: job.meter.call(slot, "praus", send, "event")
            result = job.stage("run", True)
            send.assert_not_called()
        self.assertEqual(result["stop_reason"], "SIGINT")
        self.assertEqual(records(job.dir/"receipts.jsonl")[0]["status"], "released")
        self.assertEqual(records(self.wave/"ledger.json")[-1]["cost_micro_usd"], 0)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.wave, self.private = self.root/"wave", self.root/"private"
        self.rid = "zb-main-20261213c"
        self.directory = self.wave/"zerobench"/self.rid
        self.directory.mkdir(parents=True)
        ledger = Ledger(self.wave)
        plan = dict(run_id=self.rid, benchmark="zerobench", cap_micro_usd=420_000_000)
        self.keys = [ledger.reserve(plan, "praus", 6_500_000, i) for i in range(5)]
        self.other = ledger.reserve(dict(plan, run_id="other"), "praus", 100, 0)
        self.path = ledger.path

    def recover(self, costs=None, apply=True):
        evidence = None
        if costs is not None:
            evidence = self.root/"confirmed.json"
            evidence.write_text(json.dumps(dict(run_id=self.rid, calls=[
                dict(call_id=k, cost_micro_usd=v, reference="private billing statement")
                for k,v in costs])))
        return reconcile(self.rid, evidence, apply, self.wave, self.private)

    def test_preview_unknown_and_later_verified_costs(self):
        before = self.path.read_bytes()
        report = self.recover(apply=False)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(report["open_before"], 5)
        self.assertEqual(report["unresolved_micro_usd"], 32_500_000)
        self.assertEqual(self.recover()["released_micro_usd"], 0)
        self.assertEqual(self.recover()["changes"], 0)
        amounts = list(zip(self.keys, [0, 0, 0, 1_000_000, 200_000]))
        result = self.recover(amounts)
        self.assertEqual(result["released_micro_usd"], 31_300_000)
        self.assertEqual(result["unknown"], 0)
        self.assertEqual(self.recover(amounts)["changes"], 0)
        self.assertTrue(self.path.read_bytes().startswith(before))
        self.assertNotIn("private billing statement", self.path.read_text())
        ledger = Ledger(self.wave)
        ledger.refresh()
        self.assertEqual(ledger.total["all"], 1_200_100)
        self.assertEqual(ledger.calls[self.other]["kind"], "reserved")

    def test_receipts_and_conflicts(self):
        append(self.directory/"receipts.jsonl", dict(call_id=self.keys[0], slot=0, actor="praus",
                                                     reserve=6_500_000, cost_micro_usd=123))
        before = self.path.read_bytes()
        for costs in ([(self.keys[1], 0), (self.keys[0], 0)], [(self.other, 0)],
                      [(self.keys[1], -1)], [(self.keys[2], 0)]*2):
            with self.assertRaises(ValueError):
                self.recover(costs)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.recover()["released_micro_usd"], 6_500_000 - 123)
        self.assertEqual(self.recover()["changes"], 0)

    def test_cli_preview_and_confirmed_release(self):
        args = ["external", "reconcile", "--run-id", self.rid]
        evidence = self.root/"statement.json"
        evidence.write_text(json.dumps(dict(run_id=self.rid, calls=[
            dict(call_id=k, cost_micro_usd=0, reference="verified unbilled") for k in self.keys])))
        before = self.path.read_bytes()
        with patch("external.__main__.WAVE", self.wave), patch("external.__main__.PRIVATE", self.private):
            with patch("sys.argv", args), redirect_stdout(StringIO()) as out:
                main()
            self.assertTrue(json.loads(out.getvalue())["dry_run"])
            self.assertEqual(self.path.read_bytes(), before)
            args.extend(["--apply", "--evidence", str(evidence)])
            with patch("sys.argv", args), redirect_stdout(StringIO()) as out:
                main()
            self.assertEqual(json.loads(out.getvalue())["released_micro_usd"], 32_500_000)
        ledger = Ledger(self.wave)
        ledger.refresh()
        self.assertEqual(ledger.total["all"], 100)

    def test_active_run_refused(self):
        before = self.path.read_bytes()
        with locked(self.private / (self.rid + ".lock")), self.assertRaises(BlockingIOError):
            self.recover()
        self.assertEqual(self.path.read_bytes(), before)
