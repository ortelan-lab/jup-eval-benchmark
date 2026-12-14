"""Private bank validation and commit-reveal for an independent custodian."""
import hashlib
import os
import secrets
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from benchmark_plans import save, text
from compass.core import ROOT, canonical_hash, load, read_json, require, validate

HERE = Path(__file__).parent
LANGUAGES = ('en', 'es', 'fr', 'pt', 'de')
CONFIG, PUBLIC = load()
FIELDS = set.intersection(*(set(c) for c in PUBLIC))


def normalize(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value).casefold() if c.isalnum())


def prompts(case):
    return [normalize(s) for s in case['turns'] + [' '.join(case['turns'])]]


PUBLIC_PROMPTS = {p for c in PUBLIC for p in prompts(c)}
PUBLIC_HASHES = {canonical_hash(p) for p in PUBLIC_PROMPTS}
FAMILIES = {normalize(c['family_id']) for c in PUBLIC}
FIXTURE_PROMPTS = {canonical_hash(prompts(c)) for c in read_json(HERE / 'fixtures.json')}


@lru_cache(maxsize=2048)
def overlaps(prompt):
    if canonical_hash(prompt) in PUBLIC_HASHES:
        return True
    for original in PUBLIC_PROMPTS:
        matcher = SequenceMatcher(None, original, prompt, autojunk=False)
        if (matcher.real_quick_ratio() >= .9 and matcher.quick_ratio() >= .9
                and matcher.ratio() >= .9):
            return True
    return False


def validate_bank(cases, *, fixtures=False):
    require(isinstance(cases, list) and cases, 'empty bank')
    for c in cases:
        require(isinstance(c, dict) and FIELDS <= c.keys(), 'missing case fields')
        require(all(text(c[k]) for k in FIELDS - {'tools_enabled', 'turns', 'criteria', 'pair_id'}),
                'invalid text field')
        require(isinstance(c['turns'], list) and isinstance(c['criteria'], dict)
                and type(c['tools_enabled']) is bool and (c['pair_id'] is None or text(c['pair_id'])),
                'invalid case schema')
        require(c.get('language') in LANGUAGES, 'unsupported language')
        require(c.get('fixture', False) is fixtures and (c['status'] == 'fixture') == fixtures,
                'wrong fixture status')
        require(c['split'] == 'candidate_holdout', 'expected candidate_holdout')
        require(normalize(c['family_id']) and normalize(c['family_id']) not in FAMILIES,
                'v2026.11 family')
    validate(CONFIG, cases)
    for c in cases:
        require(fixtures or canonical_hash(prompts(c)) not in FIXTURE_PROMPTS,
                'placeholder prompts cannot enter a round')
        require(all(p and not overlaps(p) for p in prompts(c)), 'v2026.11 prompt overlap')
    return cases


def external(path):
    path = Path(path).resolve()
    require(path != ROOT and ROOT not in path.parents, 'private material must stay outside repo')
    return path


def store():
    path = os.environ.get('JUP_HELDOUT_STORE')
    require(path and Path(path).is_absolute(), 'set JUP_HELDOUT_STORE to an absolute path')
    return external(path)


def private_bank():
    return validate_bank(read_json(external(store() / 'cases.json')))


def deadline(value):
    return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def manifest(cases, salt, round_id, reveal_after):
    require(text(round_id) and len(bytes.fromhex(salt)) == 32, 'invalid round or salt')
    deadline(reveal_after)
    return dict(round=round_id, reveal_after_utc=reveal_after,
                salt_sha256=hashlib.sha256(bytes.fromhex(salt)).hexdigest(),
                case_sha256=sorted(canonical_hash([round_id, reveal_after, salt, c])
                                   for c in cases))


def commit(round_id, reveal_after, out):
    cases = private_bank()
    require(deadline(reveal_after) > datetime.now(timezone.utc), 'select a future release')
    require(not Path(out).exists(), 'output exists')
    salt = secrets.token_hex(32)
    result = manifest(cases, salt, round_id, reveal_after)
    with (store() / 'salt').open('x', opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(salt)
    save(out, result)


def verified_bank(public):
    cases = private_bank()
    salt = external(store() / 'salt').read_text().strip()
    require(public == manifest(cases, salt, public['round'], public['reveal_after_utc']),
            'commitment mismatch')
    return cases, salt


def release(public, closed_round, out):
    require(closed_round == public['round'] and
            datetime.now(timezone.utc) >= deadline(public['reveal_after_utc']),
            'round still open or incorrect round')
    cases, salt = verified_bank(public)
    save(external(out), dict(commitments=public, salt=salt, cases=cases))
