"""Single append-only JSON lines journal, locked across processes on one host."""
import fcntl
import os
import time
import uuid
from collections import Counter
from contextlib import contextmanager

from .common import USD, append, integer, require, stamp

GLOBAL = 2500 * USD
SERVER = 2150 * USD
CAPS = {"frontier-finance": 520 * USD, "zerobench": 420 * USD,
        "chartography": 420 * USD, "officeqa-pro-v2": 560 * USD, "gdp-pdf": 330 * USD}
ACTIVE = ("frontier-finance", "zerobench", "chartography")
assert sum(CAPS[b] for b in ACTIVE) <= 1900 * USD


class Stop(Exception):
    """Stop dispatch for a cap, grant or accounting failure."""


@contextmanager
def locked(path, wait=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


class Ledger:
    def __init__(self, root):
        self.path = root / "ledger.json"
        self.offset = 0
        self.calls = {}
        self.reservations = {}
        self.total = Counter()
        self.stopped = False

    def apply(self, event):
        if event["kind"] == "server_stop":
            self.stopped = True
            return
        key = event["call_id"]
        if event["kind"] == "reserved":
            require(key not in self.calls)
            delta = integer(event["reserve"], 1)
            self.calls[key] = event
            self.reservations[key] = event
        else:
            prior = self.reservations[key]
            last = self.calls[key]
            cost = event["cost_micro_usd"]
            if event["kind"] == "reconciled":
                # Only replace a prior maximum-exposure estimate with a
                # confirmed amount. A known charge is immutable.
                require(last["kind"] == "settled" and last["cost_micro_usd"] is None
                        and cost is not None and event["evidence_sha256"])
            else:
                require(event["kind"] == "settled" and last["kind"] == "reserved")
            if cost is None:
                # Settle ambiguous dispatches at maximum exposure. Never label
                # this as a confirmed charge or make the funds available again.
                require(event["exposure_micro_usd"] == prior["reserve"])
                cost = event["exposure_micro_usd"]
            delta = integer(cost) - prior["reserve"]
            self.stopped |= delta > 0
            self.calls[key] = event
            event = prior
        self.total["all"] += delta
        self.total[event["benchmark"]] += delta
        self.total[event["actor"]] += delta

    def refresh(self):
        import json
        with self.path.open("rb") as f:
            require(os.fstat(f.fileno()).st_size >= self.offset, "journal truncated")
            f.seek(self.offset)
            for line in f:
                require(line.endswith(b"\n"), "torn journal")
                self.apply(json.loads(line))
            self.offset = f.tell()

    def reserve(self, plan, actor, amount, slot, event=None):
        integer(amount, 1)
        bench = plan["benchmark"]
        cap = integer(plan["cap_micro_usd"], 1)
        require(actor in ("praus", "judge", "search") and cap <= CAPS[bench])
        with locked(self.path):
            self.refresh()
            if self.stopped:
                raise Stop("ledger stopped")
            if self.total["all"] + amount > GLOBAL:
                raise Stop("global cap")
            if self.total[bench] + amount > cap:
                raise Stop("benchmark cap")
            if actor == "praus" and self.total[actor] + amount > min(SERVER, plan.get("server_micro_usd", SERVER)):
                raise Stop("server cap")
            key = uuid.uuid4().hex
            append(self.path, dict(kind="reserved", call_id=key, benchmark=bench,
                                   run_id=plan["run_id"], slot=slot, actor=actor,
                                   reserve=amount, event=event, utc=stamp()))
            return key

    def server_stop(self):
        with locked(self.path):
            append(self.path, dict(kind="server_stop", utc=stamp()))

    def settle(self, key, cost):
        with locked(self.path):
            self.refresh()
            require(self.calls[key]["kind"] == "reserved", "duplicate settlement")
            ceiling = self.calls[key]["reserve"]
            exposure = ceiling if cost is None else integer(cost)
            append(self.path, dict(kind="settled", call_id=key, cost_micro_usd=cost,
                                   exposure_micro_usd=exposure, utc=stamp()))
            if exposure > ceiling:
                raise Stop("reservation exceeded")


@contextmanager
def throttle(private, check=lambda: None):
    """Hold one of eight file locks through response. Sliding minute survives restarts."""
    import json
    from .common import save
    private.mkdir(parents=True, exist_ok=True)
    while True:
        check()
        for n in range(8):
            handle = (private / ("worker%d" % n)).open("a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                handle.close()
        else:
            time.sleep(.1)
            continue
        break
    with handle:
        with locked(private / "clock.lock"):
            path = private / "minute.json"
            times = json.loads(path.read_text()) if path.exists() else []
            while len(times) >= 120:
                check()
                time.sleep(min(.2, max(0, times[0] + 60 - time.time())))
                times = [t for t in times if t + 60 > time.time()]
            save(path, times + [time.time()], private=True)
        yield
