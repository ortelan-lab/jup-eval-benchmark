"""No sockets, even when testing the live adapter and metering paths."""
import io
import json
import urllib.error
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from external import firecrawl, search_gateway as gateway
from external.common import digest, records
from external.ledger import Stop
from external.praus_client import ItemError, Transport
from external.runner import Job
from external.tools import Tools

NEWS = "news.example.org"
ENDPOINT = "https://api.firecrawl.dev/v2/search"
RAW = dict(url="https://" + NEWS + "/report", date="2025-01-02", description="Quarterly filing")
HIT = dict(url="https://" + NEWS + "/report", date="2025-01-02",
           text="Quarterly filing", contaminated=False)


class PolicyTests(unittest.TestCase):
    def prepare(self, name="web_search", cutoff="2025-01-02", **args):
        args.setdefault("search_query", "revenue")
        return gateway.prepare(name, args, cutoff, [NEWS, "www.sec.gov", "hf.co"])

    def test_frozen_price_and_template(self):
        path = Path(firecrawl.__file__).parent / "config/frontier-finance.json"
        cfg = json.loads(path.read_text())["search"]
        firecrawl.validate(cfg)
        self.assertIn("www.sec.gov", cfg["domains"])
        self.assertTrue(all(gateway.allowed("https://" + h + "/", cfg["domains"]) for h in cfg["domains"]))
        self.assertEqual(firecrawl.cost(cfg["unit_cost_usd"], 20), cfg["reserve"])
        self.assertEqual(firecrawl.cost(0.0000011, 3), 2)
        for change in (dict(url=ENDPOINT + ".evil.org"), dict(reserve=99999),
                       *[dict(unit_cost_usd=x) for x in (None, 0, -1, True, "1", float("nan"))]):
            with self.subTest(change=change), self.assertRaises(ValueError):
                firecrawl.validate(dict(cfg, **change))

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
                     dict(name="fetch_url"), dict(name="edgar_search", page=2), dict(name="edgar_search", ciks=["site:evil.org"]),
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


@patch.dict(os.environ, WAVE1_SEARCH_KEY="secret-test-credential")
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
        self.job.cfg["search"] = dict(url=ENDPOINT, reserve=100, unit_cost_usd=0.000010,
                                      domains=[NEWS, "www.sec.gov"])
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

    def test_adapter_redaction_and_retry_accounting(self):
        tool = self.tools()
        key = os.environ["WAVE1_SEARCH_KEY"]
        with patch("external.firecrawl.post", side_effect=[
                Transport(), (200, dict(success=True, creditsUsed=2, data=dict(web=[RAW])))]) as send:
            tool.execute("web_search", {"search_query": "annual report", "end_date":"2029-01-01"})
            tool.execute("web_search", {"search_query": key + " site:other.org"})
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])
            url, headers, body = send.call_args.args
            self.assertEqual(url, ENDPOINT)
            self.assertEqual(headers["Authorization"], "Bearer " + key)
            self.assertEqual(json.loads(body), {
                "query": "annual report", "limit": 10, "tbs": "cdr:1,cd_min:1/1/1900,cd_max:1/2/2025",
                "includeDomains": [NEWS, "www.sec.gov"], "sources": ["web", "news"],
                "highlights": False, "enrichment": False})
        result, blocked = self.rows("queries")
        self.assertEqual({r["event"] for r in self.rows("receipts")}, {result["event"]})
        self.assertEqual(result["query_sha256"], digest("annual report"))
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["known_cost_micro_usd"], 10)
        self.assertEqual(result["held_micro_usd"], 100)
        self.assertIsNone(result["cost_micro_usd"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["cost_micro_usd"], 0)
        self.assertEqual(len(self.rows("urls")), 3)
        self.job.meter.ledger.refresh()
        self.assertEqual(self.job.meter.ledger.total["all"], 110)
        intent = records(self.job.private/"test/queries.jsonl")
        self.assertEqual(intent[0]["query"], "annual report")
        for path in self.job.private.parent.rglob("*.jsonl"):
            self.assertNotIn(key, path.read_text())
            if self.job.dir in path.parents:
                self.assertNotIn("annual report", path.read_text())
                self.assertNotIn("firecrawl", path.read_text().lower())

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

    def test_search_only_postfilters_every_source_and_logs_urls(self):
        tool = self.tools()
        web = [RAW, dict(RAW, date="2025-01-03"), dict(RAW, date="2024-12-31"),
               dict(RAW, url="https://other.org/ok"), dict(RAW, url="https://" + NEWS + "/rubric"),
               dict(RAW, date="yesterday"), dict(RAW, date=None), dict(RAW, date="2024-12-30"),
               dict(RAW, url=RAW["url"] + "?private=hidden"), dict(url=RAW["url"], description="no date")]
        news = [dict(url="https://" + NEWS + "/item", snippet="News", publishedAt="2025-01-02T01:03:00Z")]
        data = dict(web=web, news=news, additionalResults={"entries": [dict(RAW, url="https://other.org/extra")]})
        with patch("external.firecrawl.post", return_value=(200, dict(success=True, data=data))) as send:
            pages, parts = tool.execute("web_search", dict(search_query="filings", start_date="2025-01-01"))
        send.assert_called_once()
        self.assertEqual([p["text"] for p in pages], ["Quarterly filing", "News"])
        self.assertEqual(parts, [])
        audit = self.rows("urls")[1:]
        self.assertEqual([r["sha256"] for r in audit],
                         [digest(x["url"]) for x in web + news + data["additionalResults"]["entries"]])
        self.assertEqual([r["status"] for r in audit], ["candidate"] + ["blocked"]*9 + ["candidate", "blocked"])
        self.assertNotIn("hidden", json.dumps(audit))
        self.assertEqual(self.rows("queries")[0]["cost_micro_usd"], 20)
        self.assertTrue(self.rows("receipts")[0]["estimated"])

    def test_version_fallback_metered_separately_and_sec_only(self):
        tool = self.tools()
        filing = dict(url="https://www.sec.gov/Archives/item", description="Filing",
                      metadata=dict(publishedTime="2025-01-01T00:00:00+00:00"))
        with patch("external.firecrawl.post", side_effect=[
                (404, {}), (200, dict(success=True, data=[RAW, filing], creditsUsed=3))]) as send:
            pages, _ = tool.execute("edgar_search", dict(search_query="filing", form_types=["10-K"],
                                                        ciks=["01234"], top_n_results=12))
        self.assertEqual([x["url"] for x in pages], [filing["url"]])
        self.assertEqual([c.args[0] for c in send.call_args_list], [ENDPOINT, "https://api.firecrawl.dev/v1/search"])
        v2, v1 = [json.loads(c.args[2]) for c in send.call_args_list]
        self.assertEqual(v2["includeDomains"], ["www.sec.gov"])
        self.assertEqual(v2["sources"], ["web"])
        self.assertEqual(v1, dict(limit=12, query='filing ("10-K") ("01234") (site:www.sec.gov)', tbs=v2["tbs"]))
        self.assertNotIn("scrapeOptions", v2)
        receipts = self.rows("receipts")
        self.assertEqual([r["cost_micro_usd"] for r in receipts], [0, 15])
        self.assertEqual([r["api_version"] for r in receipts], [2, 1])
        self.assertEqual(len({r["call_id"] for r in receipts}), 2)
        query, = self.rows("queries")
        self.assertEqual({r["event"] for r in receipts}, {query["event"]})
        self.assertEqual((query["attempts"], query["cost_micro_usd"]), (2, 15))
        self.assertEqual([r["status"] for r in self.rows("urls")], ["dispatch"]*2 + ["blocked", "candidate"])

    def test_cap_before_fallback(self):
        tool = self.tools()
        self.job.plan["cap_micro_usd"] = 100
        with patch("external.firecrawl.post", return_value=(410, dict(creditsUsed=2))) as send:
            with self.assertRaises(Stop):
                tool.execute("web_search", dict(search_query="filing"))
            send.assert_called_once()
        self.assertEqual(self.rows("queries")[0]["cost_micro_usd"], 10)

    def test_no_fallback_on_empty_or_failure(self):
        tool = self.tools()
        with patch("external.firecrawl.post", side_effect=[
                (200, dict(success=True, data={"web": []}, creditsUsed=0)),
                (429, dict(success=False, creditsUsed=0)),
                (500, dict(success=False, data={"web": [RAW]})),
                (402, dict(success=False, creditsUsed=0))]) as send:
            args = dict(search_query="filing")
            self.assertEqual(tool.execute("web_search", args), ([], []))
            for error in (ItemError, ValueError, Stop):
                with self.assertRaises(error):
                    tool.execute("web_search", args)
        self.assertEqual([c.args[0] for c in send.call_args_list], [ENDPOINT]*4)
        self.assertEqual(self.rows("queries")[2]["held_micro_usd"], 100)
        self.assertEqual(self.rows("urls")[-2]["status"], "blocked")
        self.assertEqual(self.job.meter.stop_reason, "search cap")

    def test_html_version_error_and_dated_snippet_via_http_client(self):
        tool = self.tools()
        error = urllib.error.HTTPError(ENDPOINT, 404, "missing", {}, io.BytesIO(b"<html>missing</html>"))
        raw = dict(RAW, date="Jan 2, 2025")
        response = io.BytesIO(json.dumps(dict(success=True, data=[raw])).encode())
        response.status = 200
        with patch("external.praus_client.urllib.request.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [error, response]
            pages, _ = tool.execute("web_search", dict(search_query="balance"))
        self.assertEqual(pages[0]["date"], "2025-01-02")
        self.assertEqual([c.args[0].full_url for c in send.call_args_list], [ENDPOINT, firecrawl.V1])
        self.assertEqual([c.args[0].get_method() for c in send.call_args_list], ["POST", "POST"])
        self.assertEqual(self.rows("queries")[0]["cost_micro_usd"], 10)

    def test_auth_rejection_stops_without_downgrade(self):
        tool = self.tools()
        with patch("external.firecrawl.post", return_value=(403, {})) as send:
            with self.assertRaisesRegex(Stop, "grant rejected"):
                tool.execute("web_search", dict(search_query="filing"))
            send.assert_called_once()
        self.assertEqual(self.rows("queries")[0]["held_micro_usd"], 100)

    def test_native_leak_zeroes_item_and_audits_full_batch(self):
        tool = self.tools()
        data = {"news": [dict(RAW, title="Answer key"), RAW]}
        with patch("external.firecrawl.post", return_value=(200, dict(success=True, data=data))):
            with self.assertRaises(gateway.Contamination):
                tool.execute("web_search", dict(search_query="filing"))
        self.assertEqual(self.rows("queries")[0]["cost_micro_usd"], 10)
        self.assertEqual([r["status"] for r in self.rows("urls")], ["dispatch", "contaminated", "candidate"])
