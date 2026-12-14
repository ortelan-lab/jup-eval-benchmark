import csv
import tempfile
import unittest
from pathlib import Path

from compass.core import ROOT, canonical_hash, read_json
from efficiency.board import boards, export
from efficiency.measure import make_plan, measure, validate


class EfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.prompts = [dict(id='unit', prompt='test stream', fixture=False)]
        price = dict(input_per_million_usd=2, output_per_million_usd=3,
                     source='unit-test', as_of='2000-01-01')
        self.prices = {'Praus': price, 'control': price}
        self.plan = make_plan(self.prompts, [7, 8], self.prices, 'local', 'fixed')

    def receipts(self):
        ticks = iter([0, .25, 1] * 4)

        def stream(system, prompt, seed):
            yield dict(token='')
            yield dict(token='test')
            usage = dict(request_id=str(seed), input_tokens=5, output_tokens=2)
            if seed == 7:
                usage['server_total_ms'] = 500
            yield dict(usage=usage)

        def grade(grader, rubric, prompt, answer):
            self.assertEqual((grader, answer), ('fixed', 'test'))
            return 3

        return list(measure(self.plan, self.prompts, stream, grade, lambda: next(ticks)))

    def test_placeholder_and_seed_guards(self):
        placeholders = validate(read_json(ROOT / 'efficiency/prompts.json'))
        self.assertEqual(len(placeholders), 10)
        plan = make_plan(placeholders, [7], self.prices, 'local', 'fixed')
        with self.assertRaisesRegex(ValueError, 'placeholder'):
            boards(plan, placeholders, [])
        with self.assertRaises(ValueError):
            make_plan(self.prompts, [7, 7], self.prices, 'local', 'fixed')
        with self.assertRaises(ValueError):
            make_plan(self.prompts, [7], {'Praus extra': self.prices['Praus']}, 'local', 'fixed')

    def test_receipts_and_pins(self):
        rows = self.receipts()
        for bad in ([], [{}], rows[1:], rows + rows[:1]):
            with self.assertRaises(ValueError):
                boards(self.plan, self.prompts, bad)
        rows[0]['receipt']['quality'] = 4
        with self.assertRaises(ValueError):
            boards(self.plan, self.prompts, rows)
        rows = self.receipts()
        self.plan['prices']['Praus']['source'] = 'changed'
        with self.assertRaises(ValueError):
            boards(self.plan, self.prompts, rows)

    def test_malformed_usage_or_timing_fails_even_with_matching_hash(self):
        for field, value in [('input_tokens', -1), ('output_tokens', True),
                             ('client_ttft_ms', 1001), ('request_id', ''), ('date', 'wrong')]:
            rows = self.receipts()
            rows[0]['receipt'][field] = value
            rows[0]['receipt_sha256'] = canonical_hash(rows[0]['receipt'])
            with self.assertRaises(ValueError):
                boards(self.plan, self.prompts, rows)

    def test_local_export(self):
        with tempfile.TemporaryDirectory() as folder:
            export(self.plan, self.prompts, self.receipts(), folder)
            data = read_json(Path(folder) / 'scores.json')['boards']
            with (Path(folder) / 'scores.csv').open(newline='') as f:
                flat = list(csv.DictReader(f))
        self.assertEqual(len(flat), 6)
        for board in data:
            self.assertIs(board['higherIsBetter'], False)
            rows = {row['model']: row for row in board['rows']}
            self.assertNotIn('server_total_ms', rows['control'])
            p = rows['Praus']
            self.assertEqual(p['server_samples'], 1)
            self.assertEqual(p['server_total_ms'], 500)
            self.assertEqual(p['client_total_ms'], 1000)
            self.assertEqual(p['client_ttft_ms'], 250)
            self.assertEqual(p['quality'], 3)
            self.assertAlmostEqual(p['cost_usd'], 16 / 1_000_000)
            self.assertTrue(p['run_dates'] and p['price_source'] and p['region'])
