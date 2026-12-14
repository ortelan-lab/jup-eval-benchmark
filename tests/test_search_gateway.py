"""No sockets, even when testing the live adapter and metering paths."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from external import search_gateway as gateway
from external.common import digest, records
from external.ledger import Stop
from external.praus_client import Transport
from external.runner import Job
from external.tools import Tools

NEWS = "news.example.org"
ENDPOINT = "https://search.invalid/query"
HIT = dict(url="https://" + NEWS + "/report", date="2025-01-02",
           text="Quarterly filing", contaminated=False)


class PolicyTests(unittest.TestCase):
    def prepare(self, name="web_search", cutoff="2025-01-02", **args):
        args.setdefault("search_query", "revenue")
        return gateway.prepare(name, args, cutoff, [NEWS, "www.sec.gov", "hf.co"])

    def test_trusted_limits(self):
        web = self.prepare(end_date="2030-05-01")
        self.assertEqual(web["arguments"]["end_date"], "2025-01-02")
        self.assertEqual(web["allowed_domains"], [NEWS, "www.sec.gov"])
        self.assertEqual(self.prepare(cutoff="2030-01-01")["arguments"]["end_date"], "2026-03-01")
        filing = self.prepare("edgar_search", ciks=["000123"], end_date="2024-10-01")
        self.assertEqual(filing["allowed_domains"], ["www.sec.gov"])
        self.assertEqual(filing["arguments"]["end_date"], "2024-10-01")

    def test_rejected_before_dispatch(self):
        for args in (dict(start_date="2025-02-01"), dict(end_date="not-a-date"),
                     dict(end_date="2024-11-31"), dict(allowed_domains=["other.org"]),
                     dict(number_of_results=True), dict(number_of_results=21),
                     dict(name="fetch_url"), dict(name="edgar_search", ciks=["site:evil.org"]),
                     dict(name="edgar_search", form_types=["ANSWER KEY"])):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.prepare(**args)
        for query in ("site%3Aother.org debt", "after:2027-03-01", "Frontier_Finance",
                      "golden response", "RUB%2552IC", "answer key", "ground\u200btruth",
                      "Samaya", "arXiv:2608.11683", "HF.co", "ｈｕｇｇｉｎｇｆａｃｅ"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.prepare(search_query=query)

    def test_cannot_allowlist_leak_sources(self):
        for host in ("research.samaya.ai", "www.vals.ai", "huggingface.co", "arxiv.org",
                     "quizlet.com", "github.com", "coursehero.com", "chegg.com", "hf.co"):
            self.assertFalse(gateway.allowed("https://" + host + "/abc", [host]))
        for path in ("ru%2562ric", "ans&#119;er", "%E2%80%8Banswer", "datasets",
                     "reference-response", "2608.11683", "x%3fsecret", "x%5cabc"):
            self.assertFalse(gateway.allowed("https://" + NEWS + "/" + path, [NEWS]))

    def test_defensive_filter_and_minimal_return(self):
        results = [dict(HIT, date=d) for d in ("2024-12-31", "2025-01-03", None, "20250101")]
        results += [dict(HIT, url="https://other.org/x"), {}, None,
                    dict(HIT, title="News", internal="never return"), HIT]
        audit = []
        pages, parts = gateway.search(dict(url=ENDPOINT, domains=[NEWS]), "web_search",
                                      dict(search_query="revenue", start_date="2025-01-01",
                                           number_of_results=1), "2025-01-02", lambda _: results,
                                      lambda url, status: audit.append(status))
        self.assertEqual((pages, parts), ([dict(url=HIT["url"], date=HIT["date"], text=HIT["text"])], []))
        self.assertEqual(audit, ["request"] + ["blocked"]*7 + ["candidate"]*2)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        sockets = patch("socket.socket", side_effect=AssertionError("network"))
        sockets.start()
        self.addCleanup(sockets.stop)
        self.job = Job.create("frontier-finance", "test", {}, wave=root/"wave", private=root/"private")
        self.item = self.job.data["items"][0]

    def tools(self):
        # Exercise the real native tool and reservation path with mocked HTTP only.
        self.job.dry = False
        self.job.cfg["search"] = dict(url=ENDPOINT, reserve=100, domains=[NEWS])
        with patch("external.frontier_finance.schemas", return_value=[]):
            return Tools(self.job, 0, self.item)

    def rows(self, name):
        return records(self.job.dir / (name + ".jsonl"))

    def test_mocked_run(self):
        with patch("external.search_gateway.adapter", side_effect=AssertionError("live call")):
            self.job.stage("run", True)
            summary = self.job.stage("judge", True)
        self.assertEqual(summary["search"], dict(complete=2, blocked=1, contaminated=0, failed=0))
        self.assertEqual(summary["cost_micro_usd"], 0)
        self.assertEqual([r["cost_micro_usd"] for r in self.rows("queries")], [0]*3)
        self.assertEqual([r["returned"] for r in self.rows("queries") if "returned" in r], [1, 1])
        self.assertEqual(len(self.rows("receipts")), 2)
        self.assertEqual((self.job.dir.parent.parent/"ledger.json").read_bytes(), b"")

    def test_contamination_zeroes_case_after_full_audit(self):
        self.job.data["mock_search"]["results"]["web_search"] = [
            dict(HIT, title="Reference response"), HIT, dict(HIT, contaminated=True),
            dict(HIT, text="Leaked ground truth"), dict(HIT, contaminated=None)]
        self.job.stage("run", True)
        result = self.job.stage("judge", True)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["zeroed"], [0])
        self.assertEqual(self.rows("queries")[0]["status"], "contaminated")
        self.assertEqual([x["status"] for x in self.rows("urls")],
                         ["request", "contaminated", "candidate"] + ["contaminated"]*3)
        self.assertEqual(self.rows("answers")[0]["answer"], "")

    @patch.dict(os.environ, WAVE1_SEARCH_KEY="secret-test-credential")
    def test_adapter_redaction_and_retry_accounting(self):
        tool = self.tools()
        key = os.environ["WAVE1_SEARCH_KEY"]
        with patch("external.search_gateway.post", side_effect=[
                Transport(), dict(cost_micro_usd=22, results=[HIT])]) as send:
            tool.execute("web_search", {"search_query": "annual report", "end_date":"2029-01-01"})
            tool.execute("web_search", {"search_query": key + " site:other.org"})
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])
            url, headers, body = send.call_args.args
            self.assertEqual(url, ENDPOINT)
            self.assertEqual(headers["Authorization"], "Bearer " + key)
            self.assertEqual(json.loads(body)["arguments"]["end_date"], self.item["date"])
        result, blocked = self.rows("queries")
        self.assertEqual(result["event"], json.loads(body)["event"])
        self.assertEqual(result["query_sha256"], digest("annual report"))
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["known_cost_micro_usd"], 22)
        self.assertEqual(result["held_micro_usd"], 100)
        self.assertIsNone(result["cost_micro_usd"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["cost_micro_usd"], 0)
        self.assertEqual(len(self.rows("urls")), 3)
        self.job.meter.ledger.refresh()
        self.assertEqual(self.job.meter.ledger.total["all"], 122)
        intent = records(self.job.private/"test/queries.jsonl")
        self.assertEqual(intent[0]["query"], "annual report")
        for path in self.job.private.parent.rglob("*.jsonl"):
            self.assertNotIn(key, path.read_text())
            if self.job.dir in path.parents:
                self.assertNotIn("annual report", path.read_text())

    def test_charge_even_when_hit_is_contaminated(self):
        tool = self.tools()
        with patch("external.search_gateway.adapter", return_value=dict(
                cost_micro_usd=12, results=[dict(HIT, text="answer key")])):
            with self.assertRaises(gateway.Contamination):
                tool.execute("web_search", {"search_query":"filing"})
        row = self.rows("queries")[0]
        self.assertEqual((row["cost_micro_usd"], row["status"]), (12, "contaminated"))
        self.assertEqual(row["event"], self.rows("receipts")[0]["event"])

    def test_cap_refusal_and_missing_cost(self):
        tool = self.tools()
        self.job.plan["cap_micro_usd"] = 100
        with patch("external.search_gateway.adapter", return_value={"results":[]}) as send:
            with self.assertRaises(ValueError):
                tool.execute("web_search", {"search_query":"filing"})
            with self.assertRaises(Stop):
                tool.execute("web_search", {"search_query":"report"})
            send.assert_called_once()
        failed, refused = self.rows("queries")
        self.assertEqual((failed["status"], failed["held_micro_usd"]), ("failed", 100))
        self.assertIsNone(failed["cost_micro_usd"])
        self.assertEqual((refused["status"], refused["attempts"]), ("failed", 0))
