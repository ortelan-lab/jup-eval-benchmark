"""Independent custodian commands. Nothing is uploaded."""
import argparse

from benchmark_plans import plan_args, save
from compass.core import read_json
from .bank import HERE, commit, external, private_bank, release, validate_bank, verified_bank
from .review import make_plan, review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    commands.add_parser('validate').add_argument('--private', action='store_true')
    sub = commands.add_parser('commit')
    sub.add_argument('--round', required=True)
    sub.add_argument('--reveal-after-utc', required=True)
    sub.add_argument('--out', required=True)
    for name in ('plan', 'sample', 'score', 'release'):
        sub = commands.add_parser(name)
        sub.add_argument('--commitments', default=HERE / 'commitments.json')
        if name == 'plan':
            plan_args(sub)
            sub.add_argument('--system', required=True)
            sub.add_argument('--graders', required=True)
            sub.add_argument('--sample', type=float, default=.1)
        else:
            sub.add_argument('--out', required=True)
            if name == 'release':
                sub.add_argument('--closed-round', required=True)
            else:
                sub.add_argument('--plan', required=True)
                sub.add_argument('--trials', required=True)
    args = parser.parse_args()
    if args.operation == 'validate':
        if args.private:
            private_bank()
        else:
            validate_bank(read_json(HERE / 'fixtures.json'), fixtures=True)
    elif args.operation == 'commit':
        commit(args.round, args.reveal_after_utc, args.out)
    else:
        public = read_json(args.commitments)
        if args.operation == 'release':
            release(public, args.closed_round, args.out)
            return
        if args.operation == 'plan':
            verified_bank(public)
            result = make_plan(public, args.system, args.seeds, read_json(args.graders), args.sample)
        else:
            result = review(read_json(args.plan), public, read_json(external(args.trials)),
                            final=args.operation == 'score')
        save(external(args.out), result)


if __name__ == '__main__':
    main()
