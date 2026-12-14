"""Rebuild SVG and CSV from every live wave 1a plan. No result selection flags."""
import csv
import json
import sys
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from external.common import WAVE, check_public, digest, require
from external.ledger import ACTIVE
from external.plan import MODULES

NAMES = ["Praus", "Claude Opus 5.5", "GPT-6 Astra", "Claude Fable 5.1"]
COLORS = ["#155596", "#bc601e", "#40715a", "#67598c"]
TITLES = ["Frontier Finance · macro qualification", "ZeroBench main · pass@5",
          "ChartoGraphy · five-run mean"]


def competitors(rows):
    seen = set()
    for row in rows:
        key = (row["benchmark"], row["system"])
        require(key not in seen and key[0] in ACTIVE and key[1] in NAMES[1:])
        seen.add(key)
        require(row["basis"] == "as reported" and row["source_label"].strip())
        require(type(row["score"]) in (float, int) and 0 <= row["score"] <= 100)
        url = urlsplit(row.get("source_url", ""))
        require(url.scheme == "https" and url.hostname and not url.username, "missing source_url")
        date.fromisoformat(row["retrieved"])
        check_public(json.dumps({k: v for k, v in row.items() if k != "system"}))
    return rows


def load(path):
    return json.loads(path.read_text())


def build(root=WAVE):
    refs = competitors(load(root / "competitors.json"))
    rows, svg = [], []
    y = 85
    def label(x, y, value, size=16):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}">{escape(str(value))}</text>')

    label(32, 42, "Praus   /   Wave 1a results (%)", 26)
    for bench, title in zip(ACTIVE, TITLES):
        runs = []
        for path in sorted((root / bench).glob("*/plan.json")):
            p = load(path)
            sha = p.pop("sha256")
            require(sha == digest(p))
            if p["dry_run"]:
                continue
            check_public(p["run_id"])
            s = load(path.parent / "scores.json")
            require(s["plan_sha256"] == sha and s["system"] == "Praus")
            runs.append(dict(benchmark=bench, system="Praus", run_id=p["run_id"],
                             state=s["state"], coverage=f'{s["graded"]}/{s["expected"]}',
                             score=s["score"] if s["state"] == "complete" else None,
                             date=(s["started"] or "pending")[:10], basis="self-reported"))
        label(32, y, title, 20)
        y += 32
        if not runs:
            label(48, y, "Praus     No scored run")
            y += 30
        for row in runs + [r for r in refs if r["benchmark"] == bench]:
            name, score = row["system"], row["score"]
            suffix = ""
            if name == "Praus":
                suffix = f'  {row["run_id"]} · {row["date"]} · {row["state"]} · {row["coverage"]}'
            rows.append(dict(row, k=MODULES[bench].K if name == "Praus" else "",
                             tools=MODULES[bench].TOOLS if name == "Praus" else ""))
            label(48, y, name)
            if score is not None:
                require(0 <= score <= 100)
                w = score * 6
                svg.append(f'<rect x="240" y="{y-15}" width="{w}" height="18" fill="{COLORS[NAMES.index(name)]}"/>')
                label(250+w, y, f"{score:.1f}")
            if suffix:
                y += 23
                label(48, y, suffix, 14)
            y += 30
        mod = MODULES[bench]
        dates = ", ".join(sorted(set(r["date"] for r in runs))) or "pending"
        label(32, y, f"k = {mod.K} · {mod.TOOLS} · run date {dates}", 15)
        label(32, y+21, "competitor scores as reported by their publishers", 15)
        y += 64
    header = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {y}" font-family="sans-serif" fill="#202b35">'
    (root / "chart.svg").write_text("\n".join([header, *svg, "</svg>\n"]))
    fields = "benchmark system score basis source_url source_label retrieved run_id state coverage date k tools".split()
    with (root / "chart.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    build()
