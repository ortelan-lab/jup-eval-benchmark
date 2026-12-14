"""Review a complete round and measure agreement before adjudication."""
import math
from collections import Counter, defaultdict
from statistics import mean

from benchmark_plans import freeze, number, public_name, text, verify
from compass.core import CRITERIA, canonical_hash, require
from .bank import CONFIG, verified_bank


def make_plan(public, system, seeds, graders, sample=.1):
    public_name(system)
    require(public['case_sha256'] and public['salt_sha256'], 'empty commitment')
    require(number(sample) and 0 < sample <= 1, 'invalid sample fraction')
    require(len(graders) == 2 and all(set(g) == {'id', 'vendor'} and
            all(text(v) for v in g.values()) for g in graders), 'two grader identities required')
    for field in ('id', 'vendor'):
        require(len({g[field].strip().casefold() for g in graders}) == 2,
                'distinct grader IDs and vendors required')
    return freeze('heldout', public, seeds, system=system, graders=graders, sample=sample,
                  config_sha256=canonical_hash(CONFIG))


def weighted_kappa(pairs):
    """Quadratic weights. No chance variation means kappa is undefined."""
    left = Counter(a for a, b in pairs)
    right = Counter(b for a, b in pairs)
    expected = sum(n * m * (a-b)**2 for a, n in left.items() for b, m in right.items())
    observed = sum((a-b)**2 for a, b in pairs)
    return 1 - len(pairs) * observed / expected if expected else None


def ratings(values):
    require(isinstance(values, dict) and set(values) == set(CRITERIA)
            and all(type(x) is int and x in CONFIG['scale'] for x in values.values()),
            'expected four integer ratings, 0 to 4')
    return values


def select(strata, fraction, seed):
    """Largest remainder allocation with deterministic ties."""
    def rank(key):
        return canonical_hash([seed, key])

    quotas = {s: len(keys)*fraction for s, keys in strata.items()}
    counts = {s: int(q) for s, q in quotas.items()}
    remaining = math.ceil(sum(map(len, strata.values())) * fraction) - sum(counts.values())
    order = sorted(strata, key=lambda s: (counts[s]-quotas[s], rank(s)))
    for s in order[:remaining]:
        counts[s] += 1
    return {key for s, keys in strata.items() for key in sorted(keys, key=rank)[:counts[s]]}


def review(plan, public, trials, *, final=False):
    verify(plan, make_plan(public, plan['system'], plan['seeds'], plan['graders'], plan['sample']))
    cases, _ = verified_bank(public)
    bank = {c['id']: c for c in cases}
    expected = {(cid, seed) for cid in bank for seed in plan['seeds']}
    ids = [g['id'] for g in plan['graders']]
    strata = defaultdict(list)
    pairs = defaultdict(list)
    required = set()
    records = {}
    for row in trials:
        key = row['case_id'], row['seed']
        require(type(key[1]) is int and key in expected and key not in records
                and row['plan_sha256'] == plan['plan_sha256']
                and not row.get('fixture') and not row.get('synthetic'), 'invalid trial')
        case = bank[key[0]]
        strata[case['language'], case['dimension']].append(key)
        require(set(row['grades']) == set(ids), 'unexpected graders')
        a, b = [ratings(row['grades'][i]) for i in ids]
        for criterion in CRITERIA:
            pairs[criterion].append((a[criterion], b[criterion]))
            if abs(a[criterion] - b[criterion]) > 1:
                required.add(key)
        records[key] = row
    require(records.keys() == expected, 'incomplete trials')
    required |= select(strata, plan['sample'], plan['seeds'][0])
    sample = [dict(case_id=c, seed=s) for c, s in sorted(required)]
    if not final:
        return sample
    points = []
    for key, row in records.items():
        if key in required:
            human = row.get('human', {})
            require(text(human.get('reviewer_id')) and human['reviewer_id'] not in ids,
                    'human adjudication required')
            values = ratings(human['ratings'])
        else:
            values = {k: mean(g[k] for g in row['grades'].values()) for k in CRITERIA}
        points.append(25 * sum(w * values[k] for k, w in CONFIG['criterion_weights'].items()))
    return dict(plan_sha256=plan['plan_sha256'], trials=len(points), mean_points=mean(points),
                human_reviews=len(sample), weighted_kappa={k: weighted_kappa(v)
                                                          for k, v in pairs.items()})
