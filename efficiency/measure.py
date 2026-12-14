"""Client measurements over an injected token stream. No network adapter."""
import re
import time
from pathlib import Path
from datetime import date, datetime, timezone

from benchmark_plans import freeze, number, public_name, text, verify
from compass.core import canonical_hash, read_json, require

RUBRIC = 'Rate accuracy and fulfillment of the prompt from 0 (incorrect) to 4 (fully correct).'


def validate(prompts):
    require(isinstance(prompts, list) and prompts, 'empty prompt set')
    seen = set()
    for p in prompts:
        require(isinstance(p, dict) and set(p) == {'id', 'prompt', 'fixture'}
                and text(p['id']) and p['id'] not in seen and text(p['prompt'])
                and type(p['fixture']) is bool, 'invalid or duplicate prompt')
        seen.add(p['id'])
    require(len({p['prompt'].strip() for p in prompts}) == len(prompts), 'duplicate text')
    return prompts


def make_plan(prompts, seeds, prices, region, grader):
    validate(prompts)
    require(text(region) and text(grader) and isinstance(prices, dict) and prices,
            'region, grader and prices required')
    for system, price in prices.items():
        public_name(system)
        require(isinstance(price, dict) and set(price) ==
                {'input_per_million_usd', 'output_per_million_usd', 'source', 'as_of'},
                'incomplete price pin')
        require(text(price['source']) and text(price['as_of']), 'price provenance required')
        date.fromisoformat(price['as_of'])
        require(all(number(price[k]) for k in ('input_per_million_usd', 'output_per_million_usd')),
                'invalid list price')
    return freeze('efficiency', prompts, seeds, prices=prices, region=region,
                  grader=grader, rubric=RUBRIC)


def check_plan(plan, prompts):
    verify(plan, make_plan(prompts, plan['seeds'], plan['prices'], plan['region'], plan['grader']))
    placeholders = read_json(Path(__file__).with_name('prompts.json'))
    blocked = {p['prompt'].strip() for p in placeholders if p['fixture']}
    require(not any(p['fixture'] or p['prompt'].strip() in blocked for p in prompts),
            'placeholder prompts cannot enter the board')


def measure(plan, prompts, stream, grade, clock=time.perf_counter):
    """Yield one receipt per slot. The stream ends with a usage event."""
    check_plan(plan, prompts)
    for system in plan['prices']:
        for p in prompts:
            for seed in plan['seeds']:
                day = datetime.now(timezone.utc).date().isoformat()
                first = usage = None
                tokens = []
                start = clock()
                for event in stream(system, p['prompt'], seed):
                    require(usage is None, 'events after receipt')
                    if 'usage' in event:
                        usage = event['usage']
                    elif event.get('token'):
                        if first is None:
                            first = clock()
                        tokens.append(event['token'])
                end = clock()
                require(first is not None and isinstance(usage, dict), 'missing tokens or usage receipt')
                answer = ''.join(tokens)
                receipt = dict(plan_sha256=plan['plan_sha256'], system=system, prompt_id=p['id'],
                               seed=seed, date=day, region=plan['region'], grader=plan['grader'],
                               response_sha256=canonical_hash(answer), request_id=usage['request_id'],
                               input_tokens=usage['input_tokens'], output_tokens=usage['output_tokens'],
                               client_ttft_ms=(first-start)*1000, client_total_ms=(end-start)*1000,
                               quality=grade(plan['grader'], RUBRIC, p['prompt'], answer))
                if system == 'Praus' and 'server_total_ms' in usage:
                    receipt['server_total_ms'] = usage['server_total_ms']
                yield dict(receipt=receipt, receipt_sha256=canonical_hash(receipt))


def validated_receipts(plan, prompts, rows):
    check_plan(plan, prompts)
    slots = {(s, p['id'], seed) for s in plan['prices'] for p in prompts for seed in plan['seeds']}
    seen = set()
    receipts = []
    for row in rows:
        require(isinstance(row, dict), 'missing receipt')
        r = row.get('receipt')
        require(isinstance(r, dict) and row.get('receipt_sha256') == canonical_hash(r)
                and not r.get('fixture') and not r.get('synthetic'), 'missing or changed receipt')
        slot = r.get('system'), r.get('prompt_id'), r.get('seed')
        require(type(slot[2]) is int and slot in slots, 'unexpected or duplicate trial')
        slots.remove(slot)
        require(r.get('plan_sha256') == plan['plan_sha256'] and r.get('grader') == plan['grader']
                and r.get('region') == plan['region'], 'wrong measurement plan')
        require(text(r.get('request_id')) and (slot[0], r['request_id']) not in seen
                and text(r.get('response_sha256')) and re.fullmatch('[0-9a-f]{64}', r['response_sha256']),
                'missing response or reused receipt')
        seen.add((slot[0], r['request_id']))
        require(text(r.get('date')), 'run date required')
        date.fromisoformat(r['date'])
        require(all(type(r.get(k)) is int and r[k] >= 0 for k in ('input_tokens', 'output_tokens'))
                and r['output_tokens'] > 0, 'invalid usage')
        require(number(r.get('client_ttft_ms')) and number(r.get('client_total_ms'))
                and r['client_ttft_ms'] <= r['client_total_ms'], 'invalid client timing')
        if 'server_total_ms' in r:
            require(slot[0] == 'Praus' and number(r['server_total_ms']), 'invalid server timing')
        require(type(r.get('quality')) is int and r['quality'] in range(5), 'invalid quality')
        receipts.append(r)
    require(not slots, 'missing receipts')
    return receipts
