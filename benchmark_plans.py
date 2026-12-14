"""Offline helpers for the three new benchmark protocols."""
import json
import math
from copy import deepcopy
from pathlib import Path

from compass.core import canonical_hash, require


def text(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def public_name(name):
    require(text(name) and name == name.strip() and name.isprintable(), 'invalid system')
    require('praus' not in name.casefold() or name == 'Praus', 'use only Praus')


def freeze(benchmark, dataset, seeds, **settings):
    require(isinstance(seeds, list) and seeds and all(type(s) is int for s in seeds)
            and len(set(seeds)) == len(seeds), 'distinct integer seeds required')
    plan = dict(benchmark=benchmark, version=1, dataset_sha256=canonical_hash(dataset),
                k=len(seeds), seeds=seeds, **settings)
    return deepcopy(dict(plan, plan_sha256=canonical_hash(plan)))


def verify(plan, expected):
    require(canonical_hash(plan) == canonical_hash(expected), 'plan or dataset changed')


def save(path, value):
    payload = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    with Path(path).open('x', encoding='utf-8') as f:
        f.write(payload + '\n')


def plan_args(parser):
    parser.add_argument('--seeds', type=int, nargs='+', required=True,
                        help='one fixed seed per repeat, in order')
    parser.add_argument('--out', required=True)
