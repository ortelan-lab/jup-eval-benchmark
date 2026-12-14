"""Deterministic schedules. Local bundle paths and route names stay private."""
import json
import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from . import chartography, firecrawl, frontier_finance, gdp_pdf, officeqa, zerobench
from .common import SYSTEM, digest, file_hash, integer, require, stamp
from .control import CONSECUTIVE, MAJORITY, WINDOW
from .ledger import ACTIVE, CAPS, GLOBAL, SERVER
from .praus_client import BASE, LIMIT, OUTPUT, TIMEOUT
from .meter import reserve

MODULES = dict(zip((*ACTIVE, "officeqa-pro-v2", "gdp-pdf"),
                   (frontier_finance, zerobench, chartography, officeqa, gdp_pdf)))
PACKAGE = Path(__file__).resolve().parent
# Scenario inputs in cents per sample, including all steps, tools and grading.
SCENARIOS = {"frontier-finance": (100, 220), "zerobench": (30, 80),
             "chartography": (30, 80), "officeqa-pro-v2": (200, 600)}


def projection(bench):
    mod = MODULES[bench]
    return [n * mod.COUNT * mod.K * 10000 for n in SCENARIOS[bench]]


def asset(root, name):
    path = (root / name).resolve()
    require(root in path.parents and path.is_file(), "asset outside bundle")
    return path


def revision(s):
    require(re.fullmatch("[a-f0-9]{40}", s) and len(set(s)) > 1, "immutable revision required")
    return s


def endpoint(s):
    parsed = urlsplit(s)
    require(parsed.scheme == "https" and parsed.hostname and not
            (parsed.username or parsed.password or parsed.query or parsed.fragment))


def config_checks(cfg, bench):
    grant = json.loads(cfg["grant"]["payload"])
    require(cfg["grant"]["signature"] and cfg["route"] and cfg["system"].strip())
    revision(grant["sourceCommit"])
    require(integer(grant["capMicroUsd"], 1) <= SERVER)
    require(integer(grant["limits"]["outputTokens"], 1) <= OUTPUT, "server output limit too high")
    integer(cfg["praus_reserve"], 1)
    require(os.environ.get("PRAUS_BENCH_URL", BASE).rstrip("/") == BASE)
    if bench in ("zerobench", "chartography"):
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", cfg["sandbox"]))
    if bench in ("chartography", "frontier-finance"):
        judge = cfg["judge"]
        require(judge["model"].strip() and judge["price_source"].strip())
        require("TODO" not in judge["model"].upper() and "TODO" not in judge["price_source"].upper())
        endpoint(judge["url"])
        require(integer(judge["max_tokens"], 1) <= OUTPUT)
        integer(judge["input_limit"], 1)
        rates = cfg["rates"]
        require(len(rates) == 3 and all(type(x) in (float, int) and 0 <= x < 1000000 for x in rates))
        require(rates[0] > 0 and rates[2] > 0)
    if bench == "frontier-finance":
        search = cfg["search"]
        firecrawl.validate(search)
        sites = search["domains"]
        require(isinstance(sites, list) and sites)
        require(all(isinstance(h, str) and frontier_finance.allowed("https://" + h + "/", [h])
                    for h in sites))


def inputs(bench, bundle, cfg):
    mod = MODULES[bench]
    dry = bundle is None
    path = PACKAGE / "fixtures" / (bench + ".json") if dry else Path(bundle).resolve()
    data = json.loads(path.read_text())
    items = data["items"]
    require(items and len(set(x["id"] for x in items)) == len(items))
    require(all(x["question"].strip() for x in items))
    hashes = {"manifest": file_hash(path)}
    if not dry:
        config_checks(cfg, bench)
        require(len(items) == mod.COUNT and data["dataset"] == mod.DATA)
        revision(data["revision"])
        names = set()
        if mod in (chartography, zerobench):
            for x in items:
                require(x["images"] and x["answer"].strip())
                require(isinstance(x["images"], list) and len(x["images"]) <= 64)
                if mod is chartography:
                    require(len(x["images"]) == 1)
                names.update(x["images"])
            if mod is zerobench:
                require(data["canary"] == mod.CANARY and data["split"] == "zerobench")
        if mod is officeqa:
            revision(data["corpus_revision"])
            require(data["pages"])
            names.update(p["image"] for p in data["pages"].values())
        if mod is frontier_finance:
            list(mod.schemas(path.parent))
            for x in items:
                date.fromisoformat(x["date"])
                require(x["rubrics"] and all(isinstance(r, str) for r in x["rubrics"]))
        require(all(Path(n).suffix.lower() in (".png", ".webp", ".jpeg", ".jpg") for n in names))
        if mod is not zerobench:
            mod.scorer(path.parent)
        hashes["assets"] = digest({n: file_hash(asset(path.parent, n)) for n in sorted(names)})
    return data, hashes, path.parent


def make(bench, run_id, cfg, bundle=None, created=None, cap=None):
    require(re.fullmatch("[a-zA-Z0-9_-]{1,64}", run_id) and run_id != "minute")
    require(bench in ACTIVE or (bench == "officeqa-pro-v2" and cfg.get("wave1b")),
            "benchmark disabled")
    mod = MODULES[bench]
    data, hashes, root = inputs(bench, bundle, cfg)
    dry = bundle is None
    limit = CAPS[bench] if cap is None else integer(cap, 1)
    require(limit <= CAPS[bench])
    order = [digest(x["id"]) for x in data["items"]]
    plan = dict(system=SYSTEM, benchmark=bench, run_id=run_id, created=created or stamp(),
                dry_run=dry, dataset=mod.DATA, revision=data.get("revision", "fixture"),
                sources=mod.PINS, hashes=hashes, private_sha256=digest(cfg),
                code_sha256=digest({p.name: file_hash(p) for p in PACKAGE.glob("*.py")}),
                order=order, seeds=list(range(1729, 1729 + mod.K)), k=mod.K,
                samples=len(order)*mod.K, full_samples=mod.COUNT*mod.K,
                tools=mod.TOOLS, mode="frontier", effort="max", endpoint_sha256=digest(BASE),
                body_bytes=LIMIT, output_tokens=OUTPUT, timeout=TIMEOUT, concurrency=8,
                requests_per_minute=120, transport_retries=1, steps=64,
                circuit_breaker=dict(consecutive=CONSECUTIVE, first_slots=WINDOW, same_reason=MAJORITY),
                cap_micro_usd=limit, global_micro_usd=GLOBAL, server_micro_usd=SERVER,
                projection_micro_usd=projection(bench), rates=cfg.get("rates"),
                reserve_micro_usd=cfg.get("praus_reserve", 1))
    if not dry:
        grant = json.loads(cfg["grant"]["payload"])
        plan.update(deployment=grant["sourceCommit"], output_tokens=grant["limits"]["outputTokens"],
                    server_micro_usd=grant["capMicroUsd"], system_sha256=digest(cfg["system"]))
        if mod in (frontier_finance, chartography):
            plan["judge_reserve"] = reserve(cfg, "judge")
            plan["judge_sha256"] = digest(cfg["judge"])
        if mod is frontier_finance:
            plan["search_unit_cost_usd"] = cfg["search"]["unit_cost_usd"]
            plan["search_reserve"] = reserve(cfg, "search")
    if mod is zerobench:
        plan["canary"] = mod.CANARY
    if mod is officeqa:
        plan.update(corpus_revision=data.get("corpus_revision", "fixture"),
                    parsed_text=any("text" in p for p in data.get("pages", {}).values()), tolerance=0)
    if mod is frontier_finance:
        plan["dates"] = [x["date"] for x in data["items"]]
    plan["sha256"] = digest(plan)
    return plan, data, root
