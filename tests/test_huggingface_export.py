import csv
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HF = ROOT / 'huggingface'


class HuggingFaceExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(['python3', 'scripts/export_huggingface_dataset.py'], cwd=ROOT, check=True)

    def test_trial_scores_row_count_matches_source(self):
        with (ROOT / 'data/trial-scores.csv').open() as src, (HF / 'trial_scores.csv').open() as dest:
            src_rows = sum(1 for _ in csv.reader(src)) - 1
            dest_rows = sum(1 for _ in csv.reader(dest)) - 1
        self.assertEqual(src_rows, dest_rows)
        self.assertEqual(4680, dest_rows)

    def test_cases_match_scenarios(self):
        cases = json.loads((ROOT / 'data/scenarios.json').read_text())
        exported = [json.loads(line) for line in (HF / 'cases.jsonl').read_text().splitlines() if line.strip()]
        self.assertEqual(len(cases), len(exported))
        self.assertEqual(cases[0]['id'], exported[0]['id'])

    def test_trial_scores_header_has_no_trailing_whitespace(self):
        header = (HF / 'trial_scores.csv').read_text(encoding='utf-8').splitlines()[0]
        self.assertEqual(header, header.strip())
        self.assertTrue(header.endswith('transcript_sha256'))

    def test_readme_points_trial_scores_at_jsonl(self):
        text = (HF / 'README.md').read_text()
        self.assertIn('path: trial_scores.jsonl', text)
        self.assertTrue((HF / 'trial_scores.jsonl').exists())
        with (HF / 'trial_scores.jsonl').open(encoding='utf-8') as handle:
            self.assertEqual(4680, sum(1 for line in handle if line.strip()))


if __name__ == '__main__':
    unittest.main()