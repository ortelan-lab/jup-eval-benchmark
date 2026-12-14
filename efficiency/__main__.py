"""Validate, freeze prices and prompts, or export a complete set of receipts."""
import argparse
from pathlib import Path

from benchmark_plans import plan_args, save
from compass.core import read_json
from .board import export
from .measure import make_plan, validate

HERE = Path(__file__).parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prompts', default=HERE / 'prompts.json')
    commands = parser.add_subparsers(dest='operation', required=True)
    commands.add_parser('validate')
    plan = commands.add_parser('plan')
    plan_args(plan)
    for name in ('prices', 'region', 'grader'):
        plan.add_argument('--' + name, required=True)
    board = commands.add_parser('export')
    board.add_argument('--plan', required=True)
    board.add_argument('--receipts', required=True)
    board.add_argument('--out-dir', default=HERE)
    args = parser.parse_args()
    prompts = validate(read_json(args.prompts))
    if args.operation == 'plan':
        save(args.out, make_plan(prompts, args.seeds, read_json(args.prices), args.region, args.grader))
    elif args.operation == 'export':
        export(read_json(args.plan), prompts, read_json(args.receipts), args.out_dir)


if __name__ == '__main__':
    main()
