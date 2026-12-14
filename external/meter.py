import time
from decimal import Decimal, ROUND_CEILING

from .common import USD, append, integer, require, stamp
from .ledger import Ledger, Stop, throttle
from .praus_client import OUTPUT, Transport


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

    def call(self, slot, actor, send, event, observe=None):
        amount = reserve(self.cfg, actor)
        for attempt in range(2):
            with throttle(self.private):
                key = self.ledger.reserve(self.plan, actor, amount, slot)
                receipt = dict(call_id=key, event=event, slot=slot, actor=actor, attempt=attempt,
                               reserve=amount, utc=stamp(), cost_micro_usd=None, cost_usd=None,
                               prompt_tokens=None, cached_tokens=None, completion_tokens=None)
                started = time.monotonic()
                try:
                    result = send()
                    if result.get("_budget"):
                        self.ledger.server_stop()
                        if not result.get("usage"):
                            raise Stop("server cap")
                    receipt.update(usage(result, actor, self.cfg))
                    receipt["status"] = "failed" if result.get("_failed") else "settled"
                except Transport:
                    receipt["status"] = "transport"
                    if attempt:
                        raise Stop("transport unresolved") from None
                    continue
                except Exception:
                    receipt["status"] = "unknown"
                    raise
                finally:
                    append(self.path, dict(receipt, seconds=time.monotonic() - started))
                    if observe is not None:
                        observe(receipt)
                self.ledger.settle(key, receipt["cost_micro_usd"])
                if result.get("_budget"):
                    raise Stop("server cap")
                if actor == "judge" and (receipt["prompt_tokens"] > self.cfg["judge"]["input_limit"]
                                         or receipt["completion_tokens"] > self.cfg["judge"]["max_tokens"]):
                    raise Stop("judge limits exceeded")
                if result.get("_failed") or receipt["completion_tokens"] > self.plan.get("output_tokens", OUTPUT):
                    raise Stop("request rejected")
                return result
