import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compass.core import CRITERIA, ROOT, read_json
from heldout import bank
from heldout.review import make_plan, review, select, weighted_kappa


class HeldOutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        env = patch.dict(os.environ, JUP_HELDOUT_STORE=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.fixtures = read_json(bank.HERE / 'fixtures.json')
        self.case = dict(self.fixtures[0], fixture=False, status='unit_test', id='unit',
                         turns=['Test-only alpha marker?', 'Test-only beta marker?'])
        (self.path / 'cases.json').write_text(json.dumps([self.case]))
        self.salt = 'ab' * 32
        (self.path / 'salt').write_text(self.salt)
        self.public = bank.manifest([self.case], self.salt, 'test', '2000-01-01T00:00:00Z')
        self.graders = [dict(id='a', vendor='first'), dict(id='b', vendor='second')]

    def test_fixture_gate_and_languages(self):
        self.assertEqual(len(bank.validate_bank(self.fixtures, fixtures=True)), 6)
        self.assertEqual({c['language'] for c in self.fixtures}, set(bank.LANGUAGES))
        with self.assertRaises(ValueError):
            bank.validate_bank(self.fixtures)
        with self.assertRaises(ValueError):
            bank.external(ROOT / 'runs')

    def test_relabelled_placeholder_rejected(self):
        with self.assertRaisesRegex(ValueError, 'placeholder'):
            bank.validate_bank([dict(self.fixtures[0], fixture=False, status='unit_test')])

    def test_commit_round_trip(self):
        directory = self.path / 'fresh'
        directory.mkdir()
        (directory / 'cases.json').write_text(json.dumps([self.case]))
        out = self.path / 'commitments.json'
        with patch.dict(os.environ, JUP_HELDOUT_STORE=str(directory)):
            bank.commit('unit-round', '2999-01-01T00:00:00Z', out)
            cases, salt = bank.verified_bank(read_json(out))
            self.assertEqual(cases, [self.case])
            if os.name == 'posix':
                self.assertEqual((directory / 'salt').stat().st_mode & 0o077, 0)
            self.assertNotIn(self.case['turns'][0], out.read_text())
            self.assertNotIn(salt, out.read_text())
            (directory / 'cases.json').write_text(json.dumps([dict(self.case, title='changed')]))
            with self.assertRaisesRegex(ValueError, 'commitment mismatch'):
                bank.verified_bank(read_json(out))

    def test_old_family_and_prompt(self):
        old = bank.PUBLIC[0]
        for change in (dict(language='xx'), dict(family_id=old['family_id'].lower()),
                       dict(turns=[old['turns'][0].upper() + ' !!!', 'Next']),
                       dict(turns=[old['turns'][0] + ' ok', 'Next'])):
            with self.assertRaises(ValueError):
                bank.validate_bank([dict(self.case, **change)])

    def test_release_gate_and_tampering(self):
        out = self.path / 'release.json'
        self.assertNotIn(self.salt, json.dumps(self.public))
        early = bank.manifest([self.case], self.salt, 'test', '2999-01-01T00:00:00Z')
        with self.assertRaises(ValueError):
            bank.release(early, 'test', out)
        with self.assertRaises(ValueError):
            bank.release(dict(self.public, case_sha256=[]), 'test', out)
        bank.release(self.public, 'test', out)
        self.assertEqual(read_json(out)['cases'], [self.case])
        (self.path / 'salt').write_text('cd' * 32)
        with self.assertRaises(ValueError):
            bank.verified_bank(self.public)

    def test_graders_and_adjudication(self):
        with self.assertRaises(ValueError):
            make_plan(self.public, 'Praus', [1], [self.graders[0], dict(id='b', vendor='FIRST')])
        plan = make_plan(self.public, 'Praus', list(range(10)), self.graders)
        grades = dict.fromkeys(CRITERIA, 3)
        rows = [dict(case_id='unit', seed=s, grades=dict(a=grades, b=grades.copy()),
                     plan_sha256=plan['plan_sha256']) for s in plan['seeds']]
        sample = review(plan, self.public, rows)
        self.assertEqual(len(sample), 1)
        other = (sample[0]['seed'] + 1) % 10
        rows[other]['grades']['b']['grounding'] = 1
        queue = review(plan, self.public, rows)
        self.assertEqual(len(queue), 2)
        with self.assertRaises(ValueError):
            review(plan, self.public, rows, final=True)
        for entry in queue:
            rows[entry['seed']]['human'] = dict(reviewer_id='person', ratings=grades)
        result = review(plan, self.public, rows, final=True)
        self.assertEqual(result['human_reviews'], 2)
        self.assertEqual(result['weighted_kappa']['grounding'], 0)
        with self.assertRaises(ValueError):
            review(plan, self.public, rows[:-1])

    def test_agreement_and_strata(self):
        self.assertIsNone(weighted_kappa([(3, 3)]))
        self.assertEqual(weighted_kappa([(0, 0), (4, 4)]), 1)
        self.assertEqual(weighted_kappa([(0, 4), (4, 0)]), -1)
        groups = {'en': list(range(10)), 'fr': list(range(10, 20))}
        sample = select(groups, .1, 42)
        for keys in groups.values():
            self.assertEqual(len(sample.intersection(keys)), 1)
