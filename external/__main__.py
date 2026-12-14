"""Wave 1. Dispatch is offline unless a live plan and explicit --live both agree."""
import argparse
import json
import os
import time
from pathlib import Path

from .common import PRIVATE, USD, WAVE, check_public, require
from .ledger import ACTIVE
from .plan import MODULES, make, projection
from .reconcile import reconcile
from .runner import Job, read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "plan", "run", "judge", "score"):
        sub = commands.add_parser(name)
        mode = sub.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="synthetic offline fixture (default)")
        mode.add_argument("--live", action="store_true")
        if name in ("validate", "plan"):
            sub.add_argument("--benchmark", choices=MODULES)
            sub.add_argument("--run-id")
            sub.add_argument("--bundle", type=Path)
            sub.add_argument("--config", type=Path)
            sub.add_argument("--rates", nargs=3, type=float, metavar=("INPUT","CACHED","OUTPUT"))
            sub.add_argument("--wave1b", action="store_true")
            sub.add_argument("--cap-micro-usd", type=int)
        else:
            sub.add_argument("--plan", required=True, type=Path)
            if name == "run":
                sub.add_argument("--concurrency", type=int, choices=range(1, 9), default=1,
                                 help="concurrent sample slots (default 1, maximum 8)")
    recovery = commands.add_parser("reconcile", help="audit an inactive run's ledger without dispatch")
    recovery.add_argument("--run-id", required=True)
    recovery.add_argument("--evidence", type=Path, help="private confirmed per-call costs JSON")
    mode = recovery.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    mode.add_argument("--apply", action="store_true", help="append validated ledger corrections")
    args = parser.parse_args()
    try:
        if args.command == "reconcile":
            result = reconcile(args.run_id, args.evidence, args.apply, wave=WAVE, private=PRIVATE)
            print(json.dumps(result, indent=2))
            return
        if args.command in ("plan", "validate"):
            if args.live:
                require(args.benchmark and args.config and args.bundle)
            else:
                require(not (args.config or args.bundle or args.rates))
            cfg = read(args.config) if args.live else {}
            if args.rates:
                cfg["rates"] = args.rates
            if args.wave1b:
                cfg["wave1b"] = True
            for b in ([args.benchmark] if args.benchmark else ACTIVE):
                require(b != "gdp-pdf", "GDP.pdf disabled pending variant confirmation")
                low, high = projection(b)
                print(f"{b} full scenario ${low / USD:.2f}–${high / USD:.2f}")
                rid = args.run_id or "validation"
                if args.command == "validate":
                    make(b, rid, cfg, args.bundle, cap=args.cap_micro_usd)
                elif args.run_id:
                    if not args.benchmark:
                        rid += "-" + b
                    job = Job.create(b, rid, cfg, args.bundle, args.cap_micro_usd)
                    print((job.dir / "plan.json").relative_to(WAVE.parent.parent))
            if args.command == "validate":
                for path in WAVE.glob("*/*/*"):
                    if path.is_file():
                        check_public(path.read_text())
                        if path.suffix in (".json", ".jsonl"):
                            rows = [read(path)] if path.suffix == ".json" else [
                                json.loads(line) for line in path.read_text().splitlines()]
                            require(all(row["system"] == "Praus" for row in rows))
            return
        path = args.plan.resolve()
        require(path.name == "plan.json" and path.parents[2] == WAVE)
        job = Job(path.parent)
        if args.live and args.command != "score":
            grant = json.loads(job.cfg["grant"]["payload"])
            require(os.environ.get("PRAUS_BENCH_GATE") == grant["sourceCommit"] and
                    grant["fromMs"] <= time.time()*1000 < grant["untilMs"], "gate closed")
        result = job.stage(args.command, not args.live, concurrency=getattr(args, "concurrency", 1))
        print(json.dumps(result, indent=2))
        if result["state"] in ("partial", "failed", "stopped"):
            raise SystemExit(2)
    except BlockingIOError:
        parser.error("run is active or locked")
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError) as error:
        if args.command == "reconcile":
            parser.error("check run ID, ledger, receipts and evidence (%s)" % type(error).__name__)
        # Validation and HTTP failures can include raw URLs, keys and response text.
        parser.error("validation failed (%s). Check mode, pins, gate and run state." % type(error).__name__)


if __name__ == "__main__":
    main()
