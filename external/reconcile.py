"""Offline, append-only recovery of a single inactive run's request journal."""
import json
import re

from .common import PRIVATE, WAVE, append, digest, integer, records, require, stamp
from .ledger import CAPS, Ledger, locked


def confirmations(directory, run_id, reservations, evidence):
    """Validate the entire batch before any ledger event is appended."""
    confirmed = {}
    receipts = directory / "receipts.jsonl"
    if receipts.exists():
        seen = set()
        for row in records(receipts):
            if row.get("status") == "mock":
                continue
            key = row["call_id"]
            require(key in reservations and key not in seen, "unknown or repeated receipt")
            seen.add(key)
            original = reservations[key]
            require(all(row[k] == original[k] for k in ("slot", "actor", "reserve")))
            if original.get("event"):
                require(original["event"] == row["event"])
            if row["cost_micro_usd"] is not None:
                confirmed[key] = (integer(row["cost_micro_usd"]), digest(row))
    if evidence is not None:
        statement = json.loads(evidence.read_text())
        require(statement["run_id"] == run_id and isinstance(statement["calls"], list))
        seen = set()
        for row in statement["calls"]:
            key = row["call_id"]
            require(key in reservations and key not in seen, "wrong run or duplicate confirmation")
            seen.add(key)
            require(isinstance(row["reference"], str) and row["reference"].strip())
            cost = integer(row["cost_micro_usd"])
            require(key not in confirmed or confirmed[key][0] == cost, "contradictory confirmation")
            confirmed[key] = (cost, digest(row))
    return confirmed


def reconcile(run_id, evidence=None, apply=False, wave=WAVE, private=PRIVATE):
    """No current plan, credentials or live service needed, even after a code change."""
    require(re.fullmatch("[a-zA-Z0-9_-]{1,64}", run_id))
    ledger = Ledger(wave)
    require(ledger.path.is_file(), "missing ledger")
    # Follow the runner's lock order. Never take over a live call or run stage.
    with locked(private / (run_id + ".lock"), wait=False), locked(ledger.path):
        ledger.refresh()
        reservations = {k: v for k, v in ledger.reservations.items() if v["run_id"] == run_id}
        benches = {r["benchmark"] for r in reservations.values()}
        require(len(benches) == 1 and benches <= CAPS.keys(), "unknown or ambiguous run")
        directory = wave / benches.pop() / run_id
        confirmed = confirmations(directory, run_id, reservations, evidence)
        changes, report = [], []
        for key, request in reservations.items():
            last = ledger.calls[key]
            cost, proof = confirmed.get(key, (None, None))
            if last.get("cost_micro_usd") is not None:
                require(cost is None or cost == last["cost_micro_usd"], "known cost cannot change")
                continue
            pending = last["kind"] == "reserved"
            ceiling = request["reserve"]
            exposure = ceiling if cost is None else cost
            if pending or cost is not None:
                changes.append(dict(kind="settled" if pending else "reconciled",
                                    call_id=key, run_id=run_id, cost_micro_usd=cost,
                                    exposure_micro_usd=exposure, evidence_sha256=proof, utc=stamp()))
            report.append(dict(call_id=key, slot=request["slot"], actor=request["actor"],
                               event=request.get("event"), open_before=pending, reserve=ceiling,
                               cost_micro_usd=cost, exposure_micro_usd=exposure))
        if apply:
            for event in changes:
                ledger.apply(event)
                append(ledger.path, event)
        return dict(run_id=run_id, dry_run=not apply, changes=len(changes), calls=report,
                    open_before=sum(r["open_before"] for r in report),
                    unknown=sum(r["cost_micro_usd"] is None for r in report),
                    released_micro_usd=sum(max(0, r["reserve"] - r["exposure_micro_usd"])
                                           for r in report),
                    unresolved_micro_usd=sum(r["reserve"] for r in report
                                             if r["cost_micro_usd"] is None))
