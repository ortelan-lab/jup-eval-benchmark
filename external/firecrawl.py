"""Firecrawl search only. One invocation corresponds to one reserved HTTP attempt."""
import math
import os
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING

from .common import USD, encode, integer, require
from .praus_client import post

V2 = "https://api.firecrawl.dev/v2/search"
V1 = "https://api.firecrawl.dev/v1/search"
MAX_RESULTS = 100
CREDITS_PER_UNIT = 2


def cost(unit, credits):
    """USD per ten-result search block, prorated by reported credits."""
    price = Decimal(str(unit)) * USD * integer(credits) / CREDITS_PER_UNIT
    return int(price.to_integral_value(rounding=ROUND_CEILING))


def validate(cfg):
    require(cfg["url"] == V2, "unexpected search endpoint")
    unit = cfg.get("unit_cost_usd")
    require(type(unit) in (int, float) and 0 < unit and math.isfinite(unit),
            "missing or invalid search price")
    require(integer(cfg["reserve"], 1) >= cost(unit, MAX_RESULTS // 10 * CREDITS_PER_UNIT),
            "search reserve below maximum request cost")


def tbs_day(value):
    d = date.fromisoformat(value)
    return f"{d.month}/{d.day}/{d.year:04d}"


def body(payload, version):
    args = payload["arguments"]
    sites = payload["allowed_domains"]
    query = args["search_query"]
    filing = payload["tool"] == "edgar_search"
    if filing:
        for field in ("form_types", "ciks"):
            terms = args.get(field)
            if terms:
                query += " (" + " OR ".join(f'"{term}"' for term in terms) + ")"
    limit = args.get("top_n_results", MAX_RESULTS) if filing else args.get("number_of_results", 10)
    window = "cdr:1,cd_min:{},cd_max:{}".format(tbs_day(args["start_date"]), tbs_day(args["end_date"]))
    request = dict(query=query, limit=limit, tbs=window)
    if version == 2:
        request.update(includeDomains=sites, highlights=False, enrichment=False,
                       sources=["web"] if filing else ["web", "news"])
    else:
        request["query"] += " (" + " OR ".join("site:" + host for host in sites) + ")"
    return request


def publication(hit):
    # Only explicit publication dates. Never infer one from query, snippet or retrieval time.
    for source in (hit, hit.get("metadata")):
        if not isinstance(source, dict):
            continue
        for key in ("publishedDate", "publishedAt", "publishedTime", "date"):
            if key not in source:
                continue
            value = source[key]
            if not isinstance(value, str):
                return None
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}.*", value):
                try:
                    return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
                except ValueError:
                    return None
            if re.fullmatch(r"[A-Za-z]+ \d{1,2}, \d{4}", value):
                for fmt in ("%b %d, %Y", "%B %d, %Y"):
                    try:
                        return datetime.strptime(value, fmt).date().isoformat()
                    except ValueError:
                        continue
            return value  # Gateway requires a valid YYYY-MM-DD.
    return None


def normalize(hit):
    if not isinstance(hit, dict):
        return {}
    return dict(url=hit.get("url", hit.get("link")), title=hit.get("title", ""),
                date=publication(hit), text=hit.get("description") or hit.get("snippet"),
                contaminated=hit.get("contaminated", False))


def extra_urls(value):
    """Unexpected groups are audit-only, even if they contain usable snippets."""
    if isinstance(value, list):
        for item in value:
            yield from extra_urls(item)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in ("url", "link") and isinstance(child, str):
                yield dict(url=child)
            else:
                yield from extra_urls(child)


def adapter(url, payload, unit):
    require(url in (V2, V1))
    version = 2 if url == V2 else 1
    key = os.environ["WAVE1_SEARCH_KEY"]
    require(key.strip())
    status, response = post(url, {"Authorization": "Bearer " + key},
                            encode(body(payload, version)).encode(), with_status=True)
    data = response.get("data")
    valid = True
    if isinstance(data, list):
        hits, extras = data, []
    elif isinstance(data, dict) and all(isinstance(data.get(k, []), list) for k in ("web", "news")):
        hits = data.get("web", []) + data.get("news", [])
        extras = extra_urls({k: v for k, v in data.items() if k not in ("web", "news")})
    else:
        valid = False
        hits, extras = [], extra_urls(data)
    results = [normalize(hit) for hit in hits]
    results.extend(extras)

    missing_route = status in (404, 405, 410, 501)
    fallback = V1 if version == 2 and missing_route else None
    ok = status == 200 and valid and response.get("success") is True and not response.get("error")
    credits = response.get("creditsUsed")
    estimated = credits is None
    if estimated and ok:
        credits = CREDITS_PER_UNIT * max(1, (len(hits) + 9) // 10)
    elif estimated and missing_route:
        credits = 0
    # An unpriced failure or malformed billing field keeps the full reservation.
    if type(credits) is not int or credits < 0:
        credits = None
        estimated = False
    return dict(results=results, api_version=version, http_status=status,
                credits=credits, estimated=estimated,
                cost_micro_usd=cost(unit, credits) if credits is not None else None,
                fallback=fallback, _failed=not (ok or fallback),
                _search_cap=status == 402, _grant=status in (401, 403))
