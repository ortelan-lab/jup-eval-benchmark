"""Check JUP-Long fixtures locally. No live adapter."""
import argparse
from pathlib import Path

from benchmark_plans import plan_args, save
from compass.core import read_json
from .simulator import check_scripts, make_plan, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--episodes', default=Path(__file__).with_name('fixtures.json'))
    commands = parser.add_subparsers(dest='operation', required=True)
    commands.add_parser('validate')
    plan = commands.add_parser('plan')
    plan_args(plan)
    plan.add_argument('--cap', type=float, required=True)
    plan.add_argument('--reserve', type=float, required=True)
    plan.add_argument('--grader', default='fixture')
    check = commands.add_parser('check-fixtures')
    check.add_argument('--plan', required=True)
    check.add_argument('--journal', required=True)
    args = parser.parse_args()
    episodes = validate(read_json(args.episodes))
    if args.operation == 'plan':
        save(args.out, make_plan(episodes, args.seeds, args.cap, args.reserve, args.grader))
    elif args.operation == 'check-fixtures':
        for _ in check_scripts(episodes, read_json(args.plan), args.journal):
            pass


if __name__ == '__main__':
    main()
