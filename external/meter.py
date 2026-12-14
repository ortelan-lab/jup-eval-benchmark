import json
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from decimal import Decimal, ROUND_CEILING

from .common import USD, append, integer, require, stamp
from .ledger import Ledger, Stop, throttle
from .praus_client import OUTPUT, ItemError, Transport


def price(tokens, rates):
    amount = sum(n * Decimal(str(r)) for n, r in zip(tokens, rates))
    return int(amount.to_integral_value(rounding=ROUND_CEILING))


def reserve(cfg, actor):
    if actor == "judge":
        a, b, c = cfg["rates"]
        j = cfg["judge"]
        return price([j["input_limit"], j["max_tokens"]], [max(a, b), c])
    return cfg["search"]["reserve"] if actor == "search" else cfg["praus_reserve"]


def usage(result, actor, cfg):
    data = result.get("usage", {})
    prompt = integer(data.get("prompt_tokens", 0 if actor == "search" else None))
    cached = data.get("cached_tokens", data.get("prompt_tokens_details", {}).get("cached_tokens"))
    if cached is not None:
        integer(cached)
    completion = integer(data.get("completion_tokens", 0 if actor == "search" else None))
    require(cached is None or cached <= prompt)
    if actor == "judge":
        require(cached is not None or cfg["rates"][0] == cfg["rates"][1], "missing cache usage")
        cost = price([prompt - (cached or 0), cached or 0, completion], cfg["rates"])
    else:
        cost = integer(result.get("cost_micro_usd"))
    return dict(prompt_tokens=prompt, cached_tokens=cached, completion_tokens=completion,
                cost_micro_usd=cost, cost_usd=cost / USD)


class Meter:
    def __init__(self, directory, private, plan, cfg):
        self.ledger = Ledger(directory.parent.parent)
        self.path = directory / "receipts.jsonl"
        self.private, self.plan, self.cfg = private, plan, cfg
        self.lock = threading.RLock()
        self.stop_reason = None

    def halt(self, reason):
        with self.lock:
            self.stop_reason = self.stop_reason or reason

    def check(self):
        with self.lock:
            if self.stop_reason:
                raise Stop(self.stop_reason)
            if "grant" in self.cfg:
                grant = json.loads(self.cfg["grant"]["payload"])
                if (os.environ.get("PRAUS_BENCH_GATE") != grant["sourceCommit"]
                        or not grant["fromMs"] <= time.time() * 1000 < grant["untilMs"]):
                    self.halt("grant unavailable")
                    raise Stop(self.stop_reason)

    @contextmanager
    def accounting(self):
        # Only admission and bookkeeping run under this lock, never HTTP or
        # the throttle wait. A refusal closes admission before releasing it.
        with self.lock:
            try:
                yield
            except Stop as error:
                self.halt(str(error))
                raise
            except Exception:
                self.halt("ledger failure")
                raise Stop(self.stop_reason) from None

    def call(self, slot, actor, send, event, observe=None):
        amount = reserve(self.cfg, actor)
        for attempt in range(2):
            self.check()
            with ExitStack() as stack:
                try:
                    stack.enter_context(throttle(self.private, self.check))
                except Stop:
                    raise
                except Exception:
                    self.halt("rate ledger failure")
                    raise Stop(self.stop_reason) from None
                with self.accounting():
                    self.check()  # Grant or budget may have changed during the wait.
                    key = self.ledger.reserve(self.plan, actor, amount, slot, event=event)
                receipt = dict(call_id=key, event=event, slot=slot, actor=actor, attempt=attempt,
                               reserve=amount, utc=stamp(), cost_micro_usd=None, cost_usd=None,
                               prompt_tokens=None, cached_tokens=None, completion_tokens=None,
                               status="unknown")
                started = time.monotonic()
                try:
                    # A signal can arrive while the reservation is being written.
                    if self.stop_reason:
                        receipt.update(status="released", cost_micro_usd=0, cost_usd=0)
                        raise Stop(self.stop_reason)
                    result = send()
                    if actor == "search":
                        for field in ("api_version", "http_status", "credits", "estimated"):
                            if field in result:
                                receipt[field] = result[field]
                    fatal = ("search cap" if result.get("_search_cap") else
                             "server cap" if result.get("_budget") else
                             "grant rejected" if result.get("_grant") else
                             "server ledger failure" if result.get("_ledger") else None)
                    if fatal:
                        self.halt(fatal)
                        if result.get("_budget"):
                            with self.accounting():
                                self.ledger.server_stop()
                    # A malformed response may still supply a confirmed charge.
                    cost = result.get("cost_micro_usd")
                    if actor != "judge" and type(cost) is int and cost >= 0:
                        receipt.update(cost_micro_usd=cost, cost_usd=cost / USD)
                    try:
                        receipt.update(usage(result, actor, self.cfg))
                    except (AttributeError, KeyError, TypeError, ValueError):
                        if fatal:
                            raise Stop(fatal) from None
                        raise
                    receipt["status"] = "failed" if fatal or result.get("_failed") else "settled"
                    if fatal:
                        raise Stop(fatal)
                except Transport:
                    receipt["status"] = "transport"
                    if attempt:
                        raise ItemError("transport_error") from None
                    continue
                finally:
                    # Finalize even on retry, malformed response, stop or interrupt.
                    with self.accounting():
                        try:
                            self.ledger.settle(key, receipt["cost_micro_usd"])
                        finally:
                            append(self.path, dict(receipt, seconds=time.monotonic() - started))
                            if observe is not None:
                                observe(receipt)
                if actor == "judge" and (receipt["prompt_tokens"] > self.cfg["judge"]["input_limit"]
                                         or receipt["completion_tokens"] > self.cfg["judge"]["max_tokens"]):
                    raise ItemError("judge_limits")
                if result.get("_failed") or receipt["completion_tokens"] > self.plan.get("output_tokens", OUTPUT):
                    raise ItemError("request_rejected")
                return result
