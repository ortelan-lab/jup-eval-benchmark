"""Frontier Finance search policy and audit. Only the adapter may use HTTP."""
import html
import os
import re
import unicodedata
import uuid
from datetime import date
from urllib.parse import unquote, urlsplit

from .common import SECRETS, append, digest, require, scrub, stamp
from .firecrawl import adapter

LAST_DAY = date(2026, 3, 1)  # Finance Agent v2 MAX_END_DATE
SEC = {"sec.gov", "www.sec.gov"}
FIELDS = {"web_search": {"number_of_results"},
          "edgar_search": {"form_types", "ciks", "page", "top_n_results"}}
COMMON = {"search_query", "start_date", "end_date"}
# Never relax these exclusions through the operator's allowlist.
BLOCK = re.compile(
    r"benchmark|frontier[\W_]*finance|finance[\W_]*agent|samaya|vals\.ai|"
    r"arxiv|2608\W*11683|hugging[\W_]*face|hf\.co|rubric|answer|solution|"
    r"ground[\W_]*truth|(?:gold(?:en)?|reference)[\W_]*(?:response|label)|grading|leaderboard|"
    r"dataset|github|gitlab|pastebin|kaggle|quizlet|chegg|coursehero|"
    r"studocu|brainly|stackexchange|reddit\.com|quora\.com", re.I)
OPERATORS = re.compile(r"\b(?:site|domain|inurl|cache|related|before|after)\s*:|://", re.I)


class Contamination(Exception):
    """End the case with zero credit without passing the suspect text to the agent."""


def normalize(text):
    for _ in range(5):
        decoded = unicodedata.normalize("NFKC", html.unescape(unquote(text)))
        if decoded == text:
            break
        text = decoded
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def allowed(url, domains):
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        decoded = normalize(url)
        return (parts.scheme == "https" and parts.netloc == host and host in domains
                and bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host))
                and url.startswith("https://" + host + "/")
                and not any(c in decoded for c in "%\\?#")
                and not any(c.isspace() or ord(c) < 32 for c in url + decoded)
                and not BLOCK.search(decoded) and scrub(decoded) == decoded)
    except ValueError:
        return False


def day(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value))
    return date.fromisoformat(value)


def prepare(name, args, cutoff, domains):
    """Only the trusted item and frozen settings supply the outer bounds."""
    require(isinstance(name, str) and name in FIELDS)
    require(isinstance(args, dict) and args.keys() <= COMMON | FIELDS[name])
    query = args.get("search_query")
    require(isinstance(query, str) and query.strip() and len(query) <= 4096)
    normalized = normalize(query)
    require(normalized.strip())
    require(not (BLOCK.search(normalized) or OPERATORS.search(normalized)
                 or re.search(r"%[\da-f]{2}", normalized, re.I)))
    for var in SECRETS:
        secret = os.environ.get(var)
        require(not secret or (secret not in query and secret not in normalized))
    start = day(args.get("start_date", "1900-01-01"))
    end = min(day(cutoff), LAST_DAY, day(args.get("end_date", cutoff)))
    require(start <= end)
    if "page" in args:
        require(type(args["page"]) is int and args["page"] == 1)  # No search offset.
    for key, maximum in (("number_of_results", 20), ("top_n_results", 100)):
        if key in args:
            require(type(args[key]) is int and 1 <= args[key] <= maximum)
    for field, pattern in (("ciks", r"[0-9]{1,10}"), ("form_types", r"[A-Z0-9 /.-]{1,32}")):
        values = args.get(field, [])
        require(isinstance(values, list) and all(isinstance(v, str) and re.fullmatch(pattern, v)
                                                and not BLOCK.search(v) for v in values))
    sites = [h for h in domains if allowed("https://" + h + "/", domains)
             and (name != "edgar_search" or h in SEC)]
    require(sites)
    return dict(tool=name, arguments=dict(args, start_date=start.isoformat(), end_date=end.isoformat()),
                allowed_domains=sites)


def search(cfg, name, args, cutoff, request, audit):
    try:
        payload = prepare(name, args, cutoff, cfg["domains"])
    except ValueError:
        return [], []
    bounds = dict(payload["arguments"])
    sites = tuple(payload["allowed_domains"])
    audit(cfg["url"], "request")
    results = request(payload)
    require(isinstance(results, list), "invalid search response")
    clean = []
    contaminated = False
    for page in results:
        if not isinstance(page, dict):
            audit("", "blocked")
            continue
        url = page.get("url")
        ok = allowed(url, sites)
        try:
            published = day(page.get("date")).isoformat()
            ok = ok and bounds["start_date"] <= published <= bounds["end_date"]
        except ValueError:
            ok = False
        text, title = page.get("text"), page.get("title", "")
        if not ok or not isinstance(text, str) or not text.strip() or not isinstance(title, str):
            audit(url if isinstance(url, str) else "", "blocked")
            continue
        if page.get("contaminated") is not False or BLOCK.search(normalize(title + " " + text)):
            audit(url, "contaminated")
            contaminated = True
            continue
        audit(url, "candidate")
        clean.append(dict(url=url, date=published, text=text))
    # Inspect and log the entire batch, even after the first suspect hit.
    if contaminated:
        raise Contamination()
    limit = args.get("number_of_results", 10) if name == "web_search" else args.get("top_n_results", 100)
    return clean[:limit], []


def execute(job, slot, item, name, args):
    """Journal the intent before dispatch, and join all attempts by event ID."""
    cfg = job.data["mock_search"] if job.dry else job.cfg["search"]
    event = uuid.uuid4().hex
    query = args.get("search_query", "") if isinstance(args, dict) else ""
    query = query if isinstance(query, str) else ""
    tool = name if isinstance(name, str) and name in FIELDS else "unsupported"
    row = dict(slot=slot, event=event, tool=tool,
               query_sha256=digest(query), cutoff=item["date"], utc=stamp(), dry_run=job.dry,
               status="blocked", cost_micro_usd=0, held_micro_usd=0, attempts=0)
    private = job.private / job.dir.name
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    intent = private / "queries.jsonl"
    intent.touch(mode=0o600, exist_ok=True)
    append(intent, dict(row, query=scrub(query), status="received", cost_micro_usd=None))

    def audit(url, status):
        if status == "request" and not job.dry:
            return  # Log each actual dispatch after its reservation, including retries.
        try:
            parsed = urlsplit(url)
            public = parsed.scheme + "://" + (parsed.hostname or "") + parsed.path
        except ValueError:
            public = ""
        append(job.dir / "urls.jsonl", dict(slot=slot, event=event, utc=stamp(),
                                            url=scrub(public), sha256=digest(url), status=status))

    def receipt(attempt):
        row["attempts"] += 1
        if attempt.get("estimated"):
            row["estimated"] = True
        if attempt["cost_micro_usd"] is None:
            row["held_micro_usd"] += attempt["reserve"]
        else:
            row["cost_micro_usd"] += attempt["cost_micro_usd"]

    def request(payload):
        row.update(status="pending", start_date=payload["arguments"]["start_date"],
                   end_date=payload["arguments"]["end_date"])
        if job.dry:
            row["attempts"] = 1
            append(job.dir / "receipts.jsonl", dict(slot=slot, event=event, actor="search",
                   status="mock", attempt=0, reserve=0, cost_micro_usd=0, cost_usd=0,
                   prompt_tokens=0, cached_tokens=0, completion_tokens=0, seconds=0, utc=stamp()))
            return cfg["results"][name]

        def attempt(url):
            discarded = []

            def send():
                audit(url, "dispatch")
                response = adapter(url, payload, cfg["unit_cost_usd"])
                discarded.extend(response["results"])
                return response

            try:
                result = job.meter.call(slot, "search", send, event, observe=receipt)
                if not result.get("fallback"):
                    discarded.clear()  # The policy loop will audit these.
                return result
            finally:
                # Also journal hits discarded by fallback, billing or HTTP failure.
                for hit in discarded:
                    link = hit.get("url")
                    audit(link if isinstance(link, str) else "", "blocked")

        result = attempt(cfg["url"])
        if result.get("fallback"):
            result = attempt(result["fallback"])
        return result["results"]

    try:
        pages, parts = search(cfg, name, args, item["date"], request, audit)
        if row["status"] == "pending":
            row.update(status="complete", returned=len(pages))
        return pages, parts
    except Contamination:
        row["status"] = "contaminated"
        raise
    finally:
        if row["status"] == "pending":
            row["status"] = "failed"
        if row["held_micro_usd"]:
            row["known_cost_micro_usd"] = row["cost_micro_usd"]
            row["cost_micro_usd"] = None
        append(job.dir / "queries.jsonl", row)
