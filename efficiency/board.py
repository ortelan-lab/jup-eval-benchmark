"""Local board objects and flat CSV. No publishing."""
import csv
from pathlib import Path
from statistics import mean, median

from benchmark_plans import save
from compass.core import require
from .measure import validated_receipts


def boards(plan, prompts, rows):
    receipts = validated_receipts(plan, prompts, rows)
    metrics = {'cost': ('USD per response', 'cost_usd'),
               'latency': ('Client total (ms)', 'client_total_ms'),
               'ttft': ('Client time to first token (ms)', 'client_ttft_ms')}
    output = {key: dict(id=key, title=title, higherIsBetter=False, rows=[])
              for key, (title, _) in metrics.items()}
    for system, price in plan['prices'].items():
        trials = [r for r in receipts if r['system'] == system]
        server = [r['server_total_ms'] for r in trials if 'server_total_ms' in r]
        inputs = sum(r['input_tokens'] for r in trials)
        outputs = sum(r['output_tokens'] for r in trials)
        total = (inputs * price['input_per_million_usd'] +
                 outputs * price['output_per_million_usd']) / 1_000_000
        row = dict(model=system, run_dates=','.join(sorted({r['date'] for r in trials})),
                   region=plan['region'], price_source=price['source'], price_date=price['as_of'],
                   plan_sha256=plan['plan_sha256'], trials=len(trials),
                   input_tokens=inputs, output_tokens=outputs, cost_usd=total / len(trials),
                   client_total_ms=median(r['client_total_ms'] for r in trials),
                   client_ttft_ms=median(r['client_ttft_ms'] for r in trials),
                   quality=mean(r['quality'] for r in trials))
        if server:
            row.update(server_total_ms=median(server), server_samples=len(server))
        for key, (_, field) in metrics.items():
            output[key]['rows'].append(dict(row, score=row[field]))
    for board in output.values():
        board['rows'].sort(key=lambda r: r['score'])
    return list(output.values())


def export(plan, prompts, rows, directory):
    data = boards(plan, prompts, rows)
    directory = Path(directory)
    scores, table = directory / 'scores.json', directory / 'scores.csv'
    require(not scores.exists() and not table.exists(), 'output already exists')
    flat = [dict(board=b['id'], higherIsBetter='false', **row) for b in data for row in b['rows']]
    fields = list(dict.fromkeys(k for row in flat for k in row))
    save(scores, dict(boards=data))
    with table.open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(flat)
