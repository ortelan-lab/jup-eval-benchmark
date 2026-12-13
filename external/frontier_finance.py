"""Restricted Finance Agent v2 search surface + Samaya rubric scoring."""
import re
import ipaddress
from datetime import date
from statistics import mean
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

from .common import require, scrub
from .official import load

COUNT, K = 220, 1
PINS = {"samaya-ai/frontier-finance": "e90588236c921506d1597dca3be38d917d17bda8",
        "vals-ai/finance-agent-v2": "88867d772a7a4d0e0299985760f3fb338f352c0e"}
DATA = "samaya-ai/FrontierFinance"
TOOLS = "date-bounded filings and news"
BLOCK = re.compile(r"benchmark|frontier[\W_]*finance|finance[\W_]*agent|samaya|"
                   r"arxiv|2608[.]11683|huggingface|hf[.]co|rubric|answer|"
                   r"solution|ground[\W_]*truth|grading|leaderboard|dataset|github", re.I)


def allowed(url, domains):
    try:
        parts = urlsplit(url)
        try:
            ipaddress.ip_address(parts.hostname or "")
            return False
        except ValueError:
            pass
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", parts.hostname or ""):
            return False
        decoded = url
        for _ in range(5):
            decoded = unquote(decoded)
        return (parts.scheme == "https" and parts.netloc == parts.hostname
                and parts.hostname in domains and not parts.query and not parts.fragment
                and "%" not in decoded and "\\" not in decoded and not BLOCK.search(decoded)
                and not any(c.isspace() or ord(c) < 32 for c in url)
                and scrub(url) == url)
    except ValueError:
        return False


class Contamination(Exception):
    pass


def search(cfg, name, args, cutoff, request, audit):
    require(name in ("web_search", "edgar_search"))
    end = min(date.fromisoformat(cutoff), date(2026, 3, 1),
              date.fromisoformat(args.get("end_date", cutoff)))
    require(date.fromisoformat(args.get("start_date", "1900-01-01")) <= end)
    if BLOCK.search(unquote(args["search_query"])):
        return [], []
    # Only the configured, reviewed search gateway may contact upstream APIs.
    # No result URL is ever opened by this process.
    audit(cfg["url"], "request")
    results = request(dict(tool=name, arguments=dict(args, end_date=end.isoformat()),
                           allowed_domains=cfg["domains"]))
    clean = []
    for page in results:
        url = page["url"]
        ok = allowed(url, cfg["domains"]) and date.fromisoformat(page["date"]) <= end
        audit(url, "candidate" if ok else "blocked")
        if not ok:
            continue
        snippet = page["text"]
        if BLOCK.search(snippet) or page.get("contaminated") is not False:
            raise Contamination()
        clean.append(dict(url=url, date=page["date"], text=snippet))
    return clean, []


def scorer(root):
    return load(root / "prompts.py", {"RubricPrompt"}).RubricPrompt


def schemas(root):
    src = load(root / "tools.py", {"MAX_END_DATE", "TavilyWebSearch", "EDGARSearch"})
    for tool in (src.TavilyWebSearch, src.EDGARSearch):
        for prop in tool.parameters.values():
            prop.pop("default", None)
        params = dict(type="object", properties=tool.parameters, required=tool.required,
                      additionalProperties=False)
        yield dict(type="function", function=dict(name=tool.name, description=tool.description,
                                                   parameters=params))


def grade(official, item, answer, judge):
    labels = []
    for offset in range(0, len(item["rubrics"]), 30):
        batch = [SimpleNamespace(rubric_text=r) for r in item["rubrics"][offset:offset + 30]]
        prompt = official.build_user(item["question"], item["date"], answer, batch)
        raw = judge([dict(role="system", content=official.SYSTEM),
                     dict(role="user", content=prompt)], dict(type="json_object"))
        verdict = official.try_parse(raw)
        require(isinstance(verdict, dict))
        for i in range(len(batch)):
            value = verdict[str(i)]["label"]
            require(type(value) is bool)
            labels.append(int(value))
    return mean(labels)
