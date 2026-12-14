"""Offline only. The sole HTTP peer listens on loopback."""
import json
import os
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from external import frontier_finance as finance, zerobench
from external.common import USD, WAVE, check_public, records, scrub
from external.ledger import ACTIVE, CAPS, GLOBAL, SERVER, Ledger, Stop
from external.meter import Meter, reserve
from external.plan import make, revision
from external.praus_client import Client, LIMIT, Transport, image_part, pack, transcript
from external.runner import Job, read
from scripts.build_wave1_chart import build, competitors


def response(cost):
    return {"usage": {"prompt_tokens": 10, "cached_tokens": 4, "completion_tokens": 3},
            "cost_micro_usd": cost}


class Storage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.wave = Path(temp.name) / "wave1"
        self.side = Path(temp.name) / "private"

    def create(self, bench="zerobench", name="smoke"):
        return Job.create(bench, name, {}, wave=self.wave, private=self.side)

    def test_pins_hashes_and_disabled(self):
        self.assertLessEqual(sum(CAPS[b] for b in ACTIVE), 1900 * USD)
        for b in ("officeqa-pro-v2", "gdp-pdf"):
            with self.assertRaises(ValueError):
                make(b, "trial", {})
        for bad in ("latest", "main", "aaa", "0"*40):
            with self.assertRaises(ValueError):
                revision(bad)
        j = self.create()
        self.assertEqual(j.plan["canary"], zerobench.CANARY)
        self.assertEqual(len(j.plan["seeds"]), 5)
        self.assertEqual(j.plan["full_samples"], 500)
        for key in ("k", "sources", "order", "hashes", "cap_micro_usd", "effort"):
            (j.dir / "plan.json").write_text(json.dumps(dict(j.plan, **{key: None})))
            with self.assertRaises(ValueError):
                Job(j.dir, self.side)
        with self.assertRaises(ValueError):
            self.create()

    def test_local_bundle_drift(self):
        path = self.side.parent / "bundle.json"
        image = path.parent / "input.png"
        image.write_bytes(b"test")
        data = dict(dataset=zerobench.DATA, split="zerobench", revision="ab"*20,
                    canary=zerobench.CANARY, items=[dict(id=i, question="test", images=["input.png"],
                                                       answer="ok") for i in range(100)])
        path.write_text(json.dumps(data))
        grant = dict(sourceCommit="ab"*20, capMicroUsd=SERVER, limits={"outputTokens":32768})
        cfg = dict(grant={"payload":json.dumps(grant), "signature":"fixture"}, route="fixture",
                   system="fixture", sandbox="sha256:"+"01"*32, praus_reserve=50)
        with patch.dict(os.environ, {}, clear=True):
            j = Job.create("zerobench", "pin", cfg, path, wave=self.wave, private=self.side)
            with self.assertRaises(ValueError):
                j.stage("run", True)
            image.write_bytes(b"drift")
            with self.assertRaises(ValueError):
                Job(j.dir, self.side)

    def test_dry_run_coverage_and_no_replay(self):
        expected = [100, 100, 80]
        with patch("socket.socket", side_effect=AssertionError("network")):
            for bench, value in zip(ACTIVE, expected):
                j = self.create(bench, bench)
                j.stage("run", True)
                j.stage("judge", True)
                summary = j.stage("score", True)
                self.assertEqual(summary["score"], value)
                self.assertEqual(summary["cost_micro_usd"], 0)
                self.assertEqual(summary["graded"], summary["expected"])
                self.assertEqual((j.dir/"urls.jsonl").exists(), bench == "frontier-finance")
                if bench == "zerobench":
                    self.assertEqual(summary["metrics"]["pass^5"], 0)
                    self.assertEqual(summary["metrics"]["pass@1"], 80)
                with self.assertRaises(ValueError):
                    j.stage("run", True)
                (j.dir/"grades.jsonl").write_text("")
                with self.assertRaises(ValueError):
                    j.stage("score", True)
        for bench in ACTIVE:
            self.assertIn(bench, (self.wave/"INDEX.md").read_text())

    def test_cap_and_failed_publication(self):
        j = self.create()
        meter = Meter(j.dir, self.side, j.plan, {"praus_reserve": CAPS["zerobench"]})
        def answer(slot, *args):
            meter.call(slot, "praus", lambda: response(1), "event")
            return "{4}"
        with patch.object(j, "answer", answer):
            result = j.stage("run", True)
        self.assertEqual((result["state"], result["answered"], result["expected"]), ("partial",1,5))
        self.assertIn("1/5", (j.dir/"README.md").read_text())
        self.assertIn("partial", (self.wave/"INDEX.md").read_text())
        self.assertEqual(len(records(j.dir/"receipts.jsonl")), 1)
        failed = self.create(name="failed")
        with patch.object(failed, "answer", side_effect=ValueError("private detail")):
            summary = failed.stage("run", True)
        self.assertEqual((summary["state"], summary["graded"], summary["score"]), ("stopped", 5, 0))
        self.assertEqual(summary["stop_reason"], "five_consecutive_failures")
        self.assertEqual(summary["zeroed"], list(range(5)))
        self.assertNotIn("private detail", (failed.dir/"README.md").read_text())
        self.assertIn("item_error", (failed.dir/"README.md").read_text())
        self.assertIn("failed", (self.wave/"INDEX.md").read_text())

    def test_concurrent_reservations_and_settlement(self):
        j = self.create()
        p = dict(j.plan, cap_micro_usd=100)
        def hold(slot):
            try:
                return Ledger(self.wave).reserve(p, "judge", 10, slot)
            except Stop:
                return None
        with ThreadPoolExecutor(max_workers=16) as pool:
            held = list(filter(None, pool.map(hold, range(40))))
        self.assertEqual(len(held), 10)
        ledger = Ledger(self.wave)
        ledger.settle(held[0], 0)
        self.assertTrue(hold(99))
        self.assertIsNone(hold(100))
        with self.assertRaises(ValueError):
            ledger.settle(held[0], 0)
        for invalid in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                ledger.reserve(p, "judge", invalid, 0)

    def test_independent_global_and_server_holds(self):
        j = self.create()
        l = Ledger(self.wave)
        with patch("external.ledger.SERVER", 50), patch("external.ledger.GLOBAL", 100):
            l.reserve(j.plan, "praus", 50, 0)
            with self.assertRaisesRegex(Stop, "server"):
                l.reserve(j.plan, "praus", 1, 0)
            l.reserve(dict(j.plan, benchmark="chartography"), "judge", 50, 0)
            with self.assertRaisesRegex(Stop, "global"):
                l.reserve(j.plan, "search", 1, 0)
        self.assertEqual((GLOBAL, SERVER), (2500 * USD, 2150 * USD))

    def test_server_refusal_and_ledger_stop(self):
        j = self.create()
        m = Meter(j.dir, self.side, j.plan, {"praus_reserve": 100})
        with self.assertRaisesRegex(Stop, "server cap"):
            m.call(0, "praus", lambda: dict(response(2), _failed=True, _budget=True), "event")
        self.assertEqual(records(m.path)[0]["cost_micro_usd"], 2)
        with self.assertRaises(Stop):
            Ledger(self.wave).reserve(j.plan, "judge", 1, 0)

    def test_oversized_images_and_no_fallback_dispatch(self):
        parts = [image_part(b"x"*3100000)]
        msgs = [dict(role="system", content="one"), dict(role="user", content=parts)]
        with patch("external.praus_client.subprocess.run") as convert:
            convert.return_value.stdout = b"smaller"
            self.assertLessEqual(len(pack(msgs, [], "event")), LIMIT)
            convert.assert_called_once()
        with patch("external.praus_client.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                pack(msgs, [], "event")

    def test_retry_unknown_hold_and_price(self):
        j = self.create()
        cfg = {"rates": [1, 0.25, 2.5], "judge":{"input_limit":100, "max_tokens":10}}
        self.assertEqual(reserve(cfg, "judge"), 125)
        m = Meter(j.dir, self.side, j.plan, cfg)
        with patch("builtins.input", side_effect=[Transport(), response(999)]) as send:
            m.call(1, "judge", send, "id")
        a, b = records(m.path)
        self.assertEqual([a["status"], b["attempt"], b["cost_micro_usd"]], ["transport",1,15])
        m.ledger.refresh()
        self.assertEqual(m.ledger.total["all"], 140)
        with patch("builtins.input", side_effect=ValueError) as send:
            with self.assertRaises(ValueError):
                m.call(2, "judge", send, "next")
            send.assert_called_once()

    def test_public_labels(self):
        j = self.create()
        with patch.dict(os.environ, PRAUS_BENCH_BYPASS="private-secret"):
            with patch.object(j, "answer", return_value="Claude OpenAI GPT-6 Kimi private-secret"):
                j.stage("run", True)
            for f in self.wave.rglob("*"):
                if f.is_file():
                    check_public(f.read_text())
        for token in ("Claude","GPT-6","Kimi","DeepSeek","GLM","Fireworks","Opus","Gemini"):
            with self.assertRaises(ValueError):
                check_public(token)
            self.assertNotIn(token, scrub(token))
        self.assertEqual(read(j.dir/"scores.json")["system"], "Praus")

    def test_chart(self):
        refs = read(WAVE/"competitors.json")
        for bad in ("", "file:///x", "https://"):
            with self.assertRaises(ValueError):
                competitors([dict(refs[0], source_url=bad)])
        with self.assertRaises(ValueError):
            competitors([dict(refs[0], system="GLM")])
        j = self.create()
        j.stage("run", True)
        j.stage("judge", True)
        (self.wave/"competitors.json").write_text(json.dumps(refs))
        build(self.wave)
        ET.parse(self.wave/"chart.svg")
        self.assertNotIn("smoke", (self.wave/"chart.csv").read_text())


class Contract(unittest.TestCase):
    def test_search(self):
        domains = ["www.sec.gov", "arxiv.org", "huggingface.co", "samaya.ai"]
        good = "https://www.sec.gov/Archives/abc.htm"
        self.assertTrue(finance.allowed(good, domains))
        for url in ["http://www.sec.gov/", "https://arxiv.org/abs/2608.11683",
                    "https://huggingface.co/datasets/a", "https://samaya.ai/",
                    "https://www.sec.gov.evil.com/", "https://evil@www.sec.gov/",
                    good+"?q=answers", good+"/%2572ubric", good+"/benchmark", "file:///x"]:
            self.assertFalse(finance.allowed(url, domains))
        logs = []
        page = dict(url=good, text="filing", date="2025-01-01", contaminated=False)
        def request(body):
            self.assertEqual(body["arguments"]["end_date"], "2025-01-02")
            return [page, dict(page, date="2025-01-03")]
        args = (dict(url="test", domains=domains), "web_search", {"search_query":"abc"},
                "2025-01-02", request, lambda u, status: logs.append(status))
        self.assertEqual(len(finance.search(*args)[0]), 1)
        self.assertEqual(logs, ["request","candidate","blocked"])
        page["text"] = "answer key"
        with self.assertRaises(finance.Contamination):
            finance.search(*args)

    def test_pack_trim_whole_exchange(self):
        messages = [dict(role="system", content="policy"), dict(role="user", content="task"),
                    dict(role="assistant", continuation="old"), dict(role="tool", content="x"*LIMIT),
                    dict(role="assistant", continuation="new"), dict(role="tool", content="recent")]
        body = pack(messages, [], "id")
        self.assertLessEqual(len(body), LIMIT)
        self.assertEqual(json.loads(body)["agent"]["messages"], messages[:2]+messages[-2:])
        with self.assertRaises(ValueError):
            pack([messages[0],dict(role="user",content="x"*LIMIT)], [], "id")

    def test_continuation_against_fake_server(self):
        received = []
        first = dict(role="assistant", content=None, continuation="opaque+/==",
                     tool_calls=[dict(id="abc",type="function",
                                      function=dict(name="python",arguments='{"code":"print(1)"}'))])
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                received.append((self.path, self.headers, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                msg = first if len(received)==1 else dict(role="assistant",content="done")
                status = "requires_action" if msg is first else "completed"
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"result":{"agent":dict(response(2),message=msg,status=status)}}).encode())

        with HTTPServer(("127.0.0.1",0),Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, PRAUS_BENCH_URL=f"http://127.0.0.1:{server.server_port}",
                                PRAUS_BENCH_KEY="fake", PRAUS_BENCH_BYPASS="fake-bypass"):
                    client = Client()
                    messages = [dict(role="system",content="test"),dict(role="user",content=[image_part(b"image")])]
                    result = transcript(client, messages, [], lambda n,a: ("1",[]), lambda send,event: send())
                    self.assertEqual(result, "done")
            finally:
                server.shutdown()
                thread.join()
        path, headers, body = received[1]
        self.assertEqual(path, "/api/chat/compound-pipeline-sync")
        self.assertEqual(headers["x-vercel-protection-bypass"], "fake-bypass")
        self.assertEqual(headers["Authorization"], "Bearer fake")
        self.assertEqual(body["agent"]["messages"][2], first)
        self.assertEqual(body["agent"]["messages"][3]["tool_call_id"], "abc")
        self.assertNotEqual(received[0][2]["eventId"], body["eventId"])
