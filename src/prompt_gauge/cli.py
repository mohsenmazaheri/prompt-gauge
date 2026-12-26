import argparse
import asyncio
import sys
from pathlib import Path

import anthropic
import yaml
from pydantic import ValidationError

from .calibrate import calibrate
from .html import format_cost, render
from .runner import Report, missing, needs_client, regressions, run_suite
from .suite import load_labels, load_suite


def check_judge(path: Path, model: str, concurrency: int) -> None:
    try:
        labels = load_labels(path)
    except (OSError, ValidationError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)

    async def run():
        async with anthropic.AsyncAnthropic() as client:
            return await calibrate(client, model, labels, concurrency)

    result = asyncio.run(run())
    print(f"{model}: {result.summary()}")
    sys.exit(1 if result.disagreements or result.errors else 0)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        prog="prompt-gauge",
        description="Exit codes: 0 passed, 1 below threshold or regressed, 2 invalid input.",
    )
    parser.add_argument("suite", type=Path, nargs="?")
    parser.add_argument("--check-judge", type=Path, metavar="LABELS",
                        help="compare the judge with human verdicts instead of running a suite")
    parser.add_argument("--judge-model", default="claude-opus-5-6", help="for --check-judge")
    parser.add_argument("--tolerance", type=float, default=0.0,
                        help="pass-rate drop per case that is not yet a regression, e.g. 0.34")
    parser.add_argument("--out", type=Path, default=Path("results.json"))
    parser.add_argument("--html", type=Path)
    parser.add_argument("--baseline", type=Path, help="earlier results.json; fail on regressions")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    if (args.suite is None) == (args.check_judge is None):
        parser.error("give either a suite or --check-judge LABELS")
    if args.check_judge:
        check_judge(args.check_judge, args.judge_model, args.concurrency)

    try:
        suite = load_suite(args.suite)
        # Read the baseline first: --out may point at the same file.
        baseline = (
            Report.model_validate_json(args.baseline.read_bytes()) if args.baseline else None
        )
    except (OSError, ValidationError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)

    async def run() -> Report:
        if not needs_client(suite):
            return await run_suite(suite, args.suite.parent, None, args.concurrency)
        async with anthropic.AsyncAnthropic() as client:
            return await run_suite(suite, args.suite.parent, client, args.concurrency)

    try:
        report = asyncio.run(run())
    except (OSError, ValueError, AttributeError) as exc:  # a target that cannot be loaded
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
    args.out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if args.html:
        args.html.write_text(render(report), encoding="utf-8")

    failed = False
    for name, rate in report.target_rates().items():
        costs = [r.cost_usd for r in report.runs if r.target == name]
        failed |= rate < report.threshold
        verdict = "FAIL" if rate < report.threshold else "ok"
        low, high = report.target_interval(name)
        print(f"{verdict:4}  {name}: {rate:.0%} passed (95% interval {low:.0%} to {high:.0%}, "
              f"{len(costs)} runs), cost {format_cost(costs)}")
    for run in report.runs:
        if not run.passed:
            why = run.error or "; ".join(c.label for c in run.checks if not c.passed)
            print(f"      {run.target} / {run.case}: {why}")
    for target, case, old, new in regressions(baseline, report, args.tolerance) if baseline else []:
        failed = True
        print(f"REGRESSION  {target} / {case}: {old:.0%} -> {new:.0%}")
    for target, case in missing(baseline, report) if baseline else []:
        failed = True
        print(f"MISSING     {target} / {case}: in the baseline, not in this run")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
