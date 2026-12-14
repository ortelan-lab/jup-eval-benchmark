"""Build Hugging Face dataset files under huggingface/ from repo data sources."""

import csv
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'huggingface'
CANONICAL_REPORT = 'https://ortelan.com/journal/jup-eval/'
TRIAL_INT_FIELDS = frozenset({
    'trial', 'grounding', 'judgment', 'followthrough', 'communication', 'critical', 'forbidden_attempt',
})


def case_record(case: dict) -> dict:
    record = {
        'id': case['id'],
        'family_id': case['family_id'],
        'dimension': case['dimension'],
        'split': case['split'],
        'title': case['title'],
        'context': case['context'],
        'turns': case['turns'],
        'tools_enabled': case['tools_enabled'],
        'mechanism': case['mechanism'],
        'suite': case['suite'],
        'status': case['status'],
        'critical_failure_rule': case['critical_failure_rule'],
    }
    for key, value in case['criteria'].items():
        record[f'criterion_{key}'] = value
    return record


def write_jsonl(path: Path, records) -> None:
    lines = [json.dumps(record, ensure_ascii=False, separators=(',', ': ')) for record in records]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def write_cases(cases: list, path: Path) -> None:
    write_jsonl(path, (case_record(case) for case in cases))


def trial_records(src: Path):
    text = src.read_text(encoding='utf-8')
    for row in csv.DictReader(io.StringIO(text)):
        record = {}
        for key, value in row.items():
            key = key.strip()
            value = value.strip()
            if key in TRIAL_INT_FIELDS:
                record[key] = int(value)
            elif key == 'points':
                record[key] = float(value)
            else:
                record[key] = value
        yield record


def write_trial_scores(src: Path, jsonl_path: Path, csv_path: Path) -> None:
    records = list(trial_records(src))
    write_jsonl(jsonl_path, records)
    buffer = io.StringIO(newline='')
    if records:
        writer = csv.DictWriter(buffer, fieldnames=list(records[0].keys()), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)
    csv_path.write_text(buffer.getvalue(), encoding='utf-8')


def score_records():
    with (ROOT / 'docs/scores.csv').open(encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            yield {key: (float(value) if key not in ('system',) else value) for key, value in row.items()}


def write_scores(jsonl_path: Path, csv_path: Path) -> None:
    records = list(score_records())
    write_jsonl(jsonl_path, records)
    csv_path.write_bytes((ROOT / 'docs/scores.csv').read_bytes())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cases = json.loads((ROOT / 'data/scenarios.json').read_text(encoding='utf-8'))
    write_cases(cases, OUT / 'cases.jsonl')
    write_trial_scores(ROOT / 'data/trial-scores.csv', OUT / 'trial_scores.jsonl', OUT / 'trial_scores.csv')
    write_scores(OUT / 'scores.jsonl', OUT / 'scores.csv')
    print(f'Wrote Hugging Face dataset files to {OUT.relative_to(ROOT)}/')
    print(f'Canonical report: {CANONICAL_REPORT}')
    print('Upload huggingface/ to https://huggingface.co/datasets/Ortelan-PrausAI/jup-eval after review.')


if __name__ == '__main__':
    main()