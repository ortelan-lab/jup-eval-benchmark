"""Separate irreversible dispatch stages from repeatable, local publication."""
import json
import random
import uuid
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from statistics import mean

from . import chartography, frontier_finance as finance, officeqa, search_gateway, zerobench
from .common import (PRIVATE, SYSTEM, WAVE, append, check_public, digest,
                     file_hash, records, require, save, scrub, stamp)
from .control import CircuitBreaker, graceful_signals
from .ledger import Stop, locked
from .meter import Meter
from .plan import MODULES, make
from .praus_client import Client, ItemError, transcript
from .tools import Tools, gateway


def schedule(plan):
    for k, seed in enumerate(plan["seeds"]):
        order = list(range(len(plan["order"])))
        random.Random(seed).shuffle(order)
        for i in order:
            yield i, k


def read(path):
    return json.loads(path.read_text())


def index(wave, private):
    with locked(private / "index.lock"):
        lines = ["# Praus wave 1", "", "All plans and runs, including synthetic checks.", "",
                 "| Benchmark | Run | State | Answered | Graded |",
                 "|---|---|---|---:|---:|"]
        for path in sorted(wave.glob("*/*/plan.json")):
            directory = path.parent
            result = directory / "scores.json"
            p = read(path)
            s = read(result) if result.exists() else {}
            n = p["samples"]
            tag = "fixture " if p["dry_run"] else ""
            lines.append(f'| {p["benchmark"]} | [{p["run_id"]}]({directory.relative_to(wave)}/) '
                         f'| {tag}{s.get("state", "planned")} | {s.get("answered",0)}/{n} '
                         f'| {s.get("graded",0)}/{n} |')
        save(wave / "INDEX.md", "\n".join(lines))


class Job:
    @classmethod
    def create(cls, bench, run_id, cfg, bundle=None, cap=None, wave=WAVE, private=PRIVATE):
        plan, _, _ = make(bench, run_id, cfg, bundle, cap=cap)
        check_public(json.dumps(plan))
        directory = wave / bench / run_id
        side = private / (run_id + ".json")
        with locked(private / "create.lock"):
            require(not side.exists() and not list(wave.glob("*/" + run_id)), "run id already used")
            directory.mkdir(parents=True)
            (wave / "ledger.json").touch(exist_ok=True)
            save(side, dict(config=cfg, bundle=str(bundle.resolve()) if bundle else None,
                            route=cfg.get("route", "fixture"), effort=plan["effort"],
                            sha256=plan["sha256"], stage="planned", failures=[]), private=True)
            if "judge" in cfg:
                j = cfg["judge"]
                save(private / run_id / "README.md",
                     f'# Judge for {run_id}\n\n{j["model"]} · {j["price_source"]}\n\n'
                     f'USD per million input, cached and output tokens — {cfg["rates"]}', private=True)
            save(directory / "plan.json", plan)
            audits = ["urls", "queries"] if bench == "frontier-finance" else []
            for name in ["answers", "grades", "receipts"] + audits:
                (directory / (name + ".jsonl")).touch()
        job = cls(directory, private)
        job.publish()
        return job

    def __init__(self, directory, private=PRIVATE):
        self.dir = directory
        self.private = private
        p = self.plan = read(directory / "plan.json")
        require(directory.name == p["run_id"] and directory.parent.name == p["benchmark"])
        self.side = private / (directory.name + ".json")
        s = self.state = read(self.side)
        self.cfg = s["config"]
        frozen, self.data, self.root = make(p["benchmark"], directory.name, self.cfg,
                                           s["bundle"], p["created"], p["cap_micro_usd"])
        require(p == frozen and p["sha256"] == s["sha256"], "plan or source drift")
        self.mod = MODULES[p["benchmark"]]
        self.dry = p["dry_run"]
        self.meter = Meter(directory, private, p, self.cfg)
        self.breaker = CircuitBreaker()

    def record_outcome(self, slot, reason):
        # Run and judge have independent windows. Failure codes are public
        # outcome codes. An incorrect answer with no execution error is a success here.
        if self.meter.stop_reason:
            return
        trip = self.breaker.record(slot, reason)
        if trip:
            self.meter.halt(trip["reason"])
            self.state["breaker"] = dict(trip, stage=self.state["stage"])

    def persist(self):
        save(self.side, self.state, private=True)

    def answer(self, slot, item, sample):
        if self.dry:
            if self.mod is finance:
                for call in item["calls"]:
                    search_gateway.execute(self, slot, item, call["tool"], call["arguments"])
            return item["responses"][sample]
        tools = Tools(self, slot, item)
        text = item["question"] + getattr(self.mod, "SUFFIX", "")
        if self.mod is finance:
            text = item["date"] + "\n" + text
        parts = [dict(type="text", text=text)] + [tools.image(p) for p in item.get("images", [])]
        messages = [dict(role="system", content=self.cfg["system"]), dict(role="user", content=parts)]
        return transcript(self.client, messages, tools.schemas, tools.execute,
                          lambda send, event: self.meter.call(slot, "praus", send, event))

    def grade(self, row, item):
        if row["status"] != "completed":
            return 0
        answer = row["answer"]
        if not self.dry:
            answer = read(self.private / self.dir.name / (str(row["slot"]) + ".json"))["answer"]
            if digest(answer) != row["raw_sha256"]:
                raise Stop("answer journal mismatch")
        if self.mod is zerobench:
            return zerobench.grade(item["answer"], answer)
        if self.dry:
            return int(item["answer"] == answer)
        if self.mod is officeqa:
            return officeqa.grade(self.official, item, answer)

        def judge(messages, fmt):
            j = self.cfg["judge"]
            event = uuid.uuid4().hex
            body = dict(model=j["model"], messages=messages, response_format=fmt,
                        max_tokens=j["max_tokens"], temperature=0)
            def send():
                return gateway(j["url"], "WAVE1_JUDGE_KEY", body)
            result = self.meter.call(row["slot"], "judge", send, event)
            return result["choices"][0]["message"]["content"]
        return self.mod.grade(self.official, item, answer, judge)

    def run_slot(self, slot, i, sample):
        self.meter.check()
        item = self.data["items"][i]
        try:
            answer = self.answer(slot, item, sample)
            if not answer.strip():
                raise ItemError("empty")
            # Ensure unencodable service output is an item failure.
            answer.encode("utf8")
            status, reason = "completed", None
        except Stop as error:
            self.meter.halt(str(error))
            raise
        except finance.Contamination:
            answer, status, reason = "", "contaminated", "contaminated"
        except TimeoutError:
            answer, status, reason = "", "failed", "timeout"
        except Exception as error:
            # Never publish exception text, which may include response data or credentials.
            reason = str(error) if isinstance(error, ItemError) else "item_error"
            answer, status = "", "failed"
        # Commit each result immediately. The slot (not completion order) is
        # the identity used for grading, including sparse runs after a stop.
        with self.meter.accounting():
            if not self.dry:
                save(self.private / self.dir.name / (str(slot) + ".json"), dict(answer=answer), private=True)
            append(self.dir / "answers.jsonl", dict(slot=slot, item=i, sample=sample, utc=stamp(),
                   plan_sha256=self.plan["sha256"], status=status, reason=reason,
                   answer=scrub(answer), raw_sha256=digest(answer)))
            self.record_outcome(slot, reason)

    def run(self, concurrency=1):
        if not self.dry:
            self.client = Client()
        slots = enumerate(schedule(self.plan))
        pending = set()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            try:
                while True:
                    while len(pending) < concurrency and not self.meter.stop_reason:
                        entry = next(slots, None)
                        if entry is None:
                            break
                        slot, (i, sample) = entry
                        pending.add(pool.submit(self.run_slot, slot, i, sample))
                    if not pending:
                        break
                    finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for task in finished:
                        try:
                            task.result()
                        except Stop as error:
                            self.meter.halt(str(error))
            except BaseException:
                self.meter.halt("interrupted")
                raise
        if self.meter.stop_reason:
            raise Stop(self.meter.stop_reason)

    def answers(self):
        rows = sorted(records(self.dir / "answers.jsonl"), key=lambda row: row["slot"])
        order = list(schedule(self.plan))
        previous = -1
        for a in rows:
            slot = a["slot"]
            require(type(slot) is int and previous < slot < len(order)
                    and (a["item"], a["sample"]) == order[slot]
                    and a["plan_sha256"] == self.plan["sha256"], "invalid answer journal")
            previous = slot
        return rows

    def judge(self, finalizing=False):
        if not self.dry and self.mod is not zerobench:
            self.official = self.mod.scorer(self.root)
        for row in self.answers():
            if not finalizing:
                self.meter.check()
            reason = row.get("reason")
            try:
                value = self.grade(row, self.data["items"][row["item"]])
                require(0 <= value <= 1)
            except Stop:
                raise
            except Exception as error:
                value = 0
                reason = str(error) if isinstance(error, ItemError) else "grade_error"
            append(self.dir / "grades.jsonl", dict(slot=row["slot"], answer_sha256=digest(row),
                   plan_sha256=self.plan["sha256"], score=value, reason=reason, utc=stamp()))
            if not finalizing:
                self.record_outcome(row["slot"], reason)

    def stage(self, action, dry, concurrency=1):
        ceiling = min(8, self.plan["concurrency"])
        if not self.dry and action == "run":
            limits = json.loads(self.cfg["grant"]["payload"])["limits"]
            ceiling = min(ceiling, limits.get("concurrency", ceiling))
        require(type(concurrency) is int and 1 <= concurrency <= ceiling)
        with locked(self.private / (self.dir.name + ".lock"), wait=False), graceful_signals(self.meter):
            require(self.state == read(self.side), "stale run")
            require(self.dry == dry, "execution mode differs from plan")
            for name, sha in self.state.get("files", {}).items():
                require(file_hash(self.dir / name) == sha, "run file drift")
            if action == "score":
                if self.state["stage"] in ("run", "judge"):
                    self.state.update(stage="partial", failures=["interrupted"])
                    self.persist()
                return self.publish()
            require((action, self.state["stage"]) in (("run","planned"), ("judge","answered")),
                    "dispatch stage already attempted or out of sequence")
            if not self.dry:
                from os import environ
                required = ["PRAUS_BENCH_KEY", "PRAUS_BENCH_BYPASS"] if action == "run" else []
                if self.mod is finance and action == "run":
                    required.append("WAVE1_SEARCH_KEY")
                if "judge" in self.cfg:
                    required.append("WAVE1_JUDGE_KEY")
                require(all(environ.get(k, "").strip() for k in required), "missing credentials")
            if action == "run":
                self.state["concurrency"] = concurrency
                require(all(not path.stat().st_size for path in self.dir.glob("*.jsonl")),
                        "non-empty run")
            self.breaker = CircuitBreaker()
            self.state["stage"] = action
            self.state.setdefault("started", stamp())
            self.persist()
            self.publish()
            try:
                if action == "run":
                    self.run(concurrency)
                else:
                    self.judge()
                if self.meter.stop_reason:
                    raise Stop(self.meter.stop_reason)
                self.state["stage"] = "answered" if action == "run" else "graded"
            except (Exception, KeyboardInterrupt) as error:
                reason = str(error) if isinstance(error, Stop) else type(error).__name__
                if isinstance(error, KeyboardInterrupt):
                    reason = "SIGINT"
                self.state["failures"].append(reason)
                if self.state.get("breaker") or reason in ("SIGINT", "SIGTERM"):
                    self.state.update(stage="stopped", stop_reason=reason)
                elif isinstance(error, Stop) or (self.dir / "answers.jsonl").stat().st_size:
                    self.state["stage"] = "partial"
                else:
                    self.state["stage"] = "failed"
                if action == "run" and self.mod is zerobench:
                    self.judge(finalizing=True)  # Local scoring only, no dispatch.
            finally:
                self.state["files"] = {p.name: file_hash(p) for p in self.dir.glob("*.jsonl")}
                self.persist()
            return self.publish()

    def publish(self):
        p = self.plan
        answers = self.answers()
        grades = records(self.dir / "grades.jsonl")
        receipts = records(self.dir / "receipts.jsonl")
        require(len(grades) <= len(answers) <= p["samples"])
        groups, epochs = defaultdict(list), defaultdict(list)
        item_failures = {a["slot"]: a["reason"] for a in answers if a.get("reason")}
        for a, g in zip(answers, grades):
            require(g["slot"] == a["slot"] and g["answer_sha256"] == digest(a) and
                    g["plan_sha256"] == p["sha256"] and 0 <= g["score"] <= 1)
            if g.get("reason"):
                require(g["score"] == 0)
                item_failures[g["slot"]] = g["reason"]
            groups[a["item"]].append(g["score"])
            epochs[a["sample"]].append(g["score"])
        metrics = {}
        if self.mod is zerobench:
            metrics = zerobench.scores(groups.values())
            score = metrics["pass@5"]
        else:
            values = [100 * mean(group) for group in epochs.values() if len(group) == len(p["order"])]
            metrics["complete_run_scores"] = values
            score = mean(values) if values else None
        stage = self.state["stage"]
        if stage == "graded":
            require(len(grades) == p["samples"])
            stage = "complete"
        failed = self.state["failures"]
        deviations = ("scripted answers and local test grades, no tools or billing" if self.dry else
                      "single rubric judge, search snippets only, SEC site search for filings" if self.mod is finance else
                      "local Python enabled" if self.mod is chartography else "none")
        if self.dry and self.mod is finance:
            deviations = "scripted answers, mocked search and local test grades, no billing"
        if any(a["answer"] != scrub(a["answer"]) for a in answers):
            raise ValueError("unsafe public answer")
        result = dict(system=SYSTEM, state=stage, dry_run=self.dry, plan_sha256=p["sha256"],
                      started=self.state.get("started"), expected=p["samples"], answered=len(answers),
                      graded=len(grades), failures=failed, metrics=metrics, score=score,
                      concurrency=self.state.get("concurrency"), zeroed=sorted(item_failures),
                      item_failures=[dict(slot=k, reason=v) for k, v in sorted(item_failures.items())],
                      cost_micro_usd=sum(r["cost_micro_usd"] or 0 for r in receipts),
                      held_micro_usd=sum(r["reserve"] for r in receipts if r["cost_micro_usd"] is None))
        if stage == "stopped":
            result["stop_reason"] = self.state["stop_reason"]
            if "breaker" in self.state:
                result["breaker"] = self.state["breaker"]
        if self.mod is finance:
            queries = records(self.dir / "queries.jsonl")
            result["search"] = {status: sum(q["status"] == status for q in queries)
                                for status in ("complete", "blocked", "contaminated", "failed")}
        save(self.dir / "scores.json", result)
        desc = "Synthetic fixture only. Ineligible for comparisons." if self.dry else "Self-reported."
        reasons = ", ".join(f"{k} ({v})" for k, v in sorted(item_failures.items()))
        save(self.dir / "README.md", f'# Praus — {p["benchmark"]} / {p["run_id"]}\n\n{desc}\n\n'
             f'{stage}. {len(answers)}/{p["samples"]} answered, {len(grades)}/{p["samples"]} graded. '
             f'k = {p["k"]}. Tools configured for live work include {p["tools"]}.\n\n'
             f'Failures or stops — {", ".join(failed) or "none"}. '
             f'Zeroed slots — {reasons or "none"}. '
             f'Deviations — {deviations}.')
        index(self.dir.parent.parent, self.private)
        return result
