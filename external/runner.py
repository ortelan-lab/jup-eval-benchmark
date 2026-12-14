"""Separate irreversible dispatch stages from repeatable, local publication."""
import json
import random
import uuid
from collections import defaultdict
from statistics import mean

from . import chartography, frontier_finance as finance, officeqa, search_gateway, zerobench
from .common import (PRIVATE, SYSTEM, WAVE, append, check_public, digest,
                     file_hash, records, require, save, scrub, stamp)
from .ledger import Stop, locked
from .meter import Meter
from .plan import MODULES, make
from .praus_client import Client, transcript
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
            require(digest(answer) == row["raw_sha256"])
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

    def run(self):
        if not self.dry:
            self.client = Client()
        for slot, (i, sample) in enumerate(schedule(self.plan)):
            item = self.data["items"][i]
            try:
                answer = self.answer(slot, item, sample)
                status = "completed" if answer.strip() else "empty"
            except finance.Contamination:
                answer, status = "", "contaminated"
            if not self.dry:
                save(self.private / self.dir.name / (str(slot) + ".json"), dict(answer=answer), private=True)
            append(self.dir / "answers.jsonl", dict(slot=slot, item=i, sample=sample, utc=stamp(),
                   plan_sha256=self.plan["sha256"], status=status, answer=scrub(answer),
                   raw_sha256=digest(answer)))

    def judge(self):
        if not self.dry and self.mod is not zerobench:
            self.official = self.mod.scorer(self.root)
        for row in records(self.dir / "answers.jsonl"):
            value = self.grade(row, self.data["items"][row["item"]])
            append(self.dir / "grades.jsonl", dict(slot=row["slot"], answer_sha256=digest(row),
                   plan_sha256=self.plan["sha256"], score=value, utc=stamp()))

    def stage(self, action, dry):
        with locked(self.private / (self.dir.name + ".lock"), wait=False):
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
                require(all(not path.stat().st_size for path in self.dir.glob("*.jsonl")),
                        "non-empty run")
            self.state["stage"] = action
            self.state.setdefault("started", stamp())
            self.persist()
            self.publish()
            try:
                getattr(self, action)()
                self.state["stage"] = "answered" if action == "run" else "graded"
            except (Exception, KeyboardInterrupt) as error:
                self.state["failures"].append(str(error) if isinstance(error, Stop) else type(error).__name__)
                partial = isinstance(error, Stop) or (self.dir / "answers.jsonl").stat().st_size
                self.state["stage"] = "partial" if partial else "failed"
                if action == "run" and partial and self.mod is zerobench:
                    self.judge()  # No further calls. Keep deterministic coverage at the stop.
            finally:
                self.state["files"] = {p.name: file_hash(p) for p in self.dir.glob("*.jsonl")}
                self.persist()
            return self.publish()

    def publish(self):
        p = self.plan
        answers = records(self.dir / "answers.jsonl")
        grades = records(self.dir / "grades.jsonl")
        receipts = records(self.dir / "receipts.jsonl")
        require(len(grades) <= len(answers) <= p["samples"])
        groups, epochs = defaultdict(list), defaultdict(list)
        for slot, (a, pair) in enumerate(zip(answers, schedule(p))):
            require(a["slot"] == slot and (a["item"], a["sample"]) == pair and
                    a["plan_sha256"] == p["sha256"])
        for slot, g in enumerate(grades):
            a = answers[slot]
            require(g["slot"] == slot and g["answer_sha256"] == digest(a) and
                    g["plan_sha256"] == p["sha256"] and 0 <= g["score"] <= 1)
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
                      "single rubric judge and restricted search" if self.mod is finance else
                      "local Python enabled" if self.mod is chartography else "none")
        if self.dry and self.mod is finance:
            deviations = "scripted answers, mocked search and local test grades, no billing"
        if any(a["answer"] != scrub(a["answer"]) for a in answers):
            raise ValueError("unsafe public answer")
        result = dict(system=SYSTEM, state=stage, dry_run=self.dry, plan_sha256=p["sha256"],
                      started=self.state.get("started"), expected=p["samples"], answered=len(answers),
                      graded=len(grades), failures=failed, metrics=metrics, score=score,
                      zeroed=[a["slot"] for a in answers if a["status"] != "completed"],
                      cost_micro_usd=sum(r["cost_micro_usd"] or 0 for r in receipts),
                      held_micro_usd=sum(r["reserve"] for r in receipts if r["cost_micro_usd"] is None))
        if self.mod is finance:
            queries = records(self.dir / "queries.jsonl")
            result["search"] = {status: sum(q["status"] == status for q in queries)
                                for status in ("complete", "blocked", "contaminated", "failed")}
        save(self.dir / "scores.json", result)
        desc = "Synthetic fixture only. Ineligible for comparisons." if self.dry else "Self-reported."
        save(self.dir / "README.md", f'# Praus — {p["benchmark"]} / {p["run_id"]}\n\n{desc}\n\n'
             f'{stage}. {len(answers)}/{p["samples"]} answered, {len(grades)}/{p["samples"]} graded. '
             f'k = {p["k"]}. Tools configured for live work include {p["tools"]}.\n\n'
             f'Failures or stops — {", ".join(failed) or "none"}. '
             f'Zeroed slots — {result["zeroed"]}. '
             f'Deviations — {deviations}.')
        index(self.dir.parent.parent, self.private)
        return result
