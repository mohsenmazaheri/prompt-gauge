"""Run every case against every target, and compare two runs."""

import asyncio
import importlib.util
import json
import math
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from pydantic import BaseModel

from . import claude
from .claude import Answer
from .suite import Case, Check, ClaudeTarget, PythonTarget, Suite


class CheckResult(BaseModel):
    label: str
    passed: bool
    detail: str = ""


class RunResult(BaseModel):
    target: str
    case: str
    output: str = ""
    checks: list[CheckResult] = []
    error: str | None = None
    seconds: float = 0
    cost_usd: float | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(c.passed for c in self.checks)


class Report(BaseModel):
    suite: str
    threshold: float
    runs: list[RunResult]

    def rates(self) -> dict[tuple[str, str], float]:
        """Share of passing runs for each (target, case)."""
        groups: dict[tuple[str, str], list[bool]] = {}
        for run in self.runs:
            groups.setdefault((run.target, run.case), []).append(run.passed)
        return {key: sum(values) / len(values) for key, values in groups.items()}

    def target_interval(self, name: str) -> tuple[float, float]:
        runs = [r.passed for r in self.runs if r.target == name]
        return interval(sum(runs), len(runs))

    def target_rates(self) -> dict[str, float]:
        groups: dict[str, list[bool]] = {}
        for run in self.runs:
            groups.setdefault(run.target, []).append(run.passed)
        return {name: sum(values) / len(values) for name, values in groups.items()}


def interval(passed: int, total: int) -> tuple[float, float]:
    """95% Wilson score interval: how far the true pass rate could be from the measured one."""
    z, rate = 1.96, passed / total
    middle = rate + z * z / (2 * total)
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (middle - margin) / scale), min(1.0, (middle + margin) / scale)


def regressions(
    baseline: Report, current: Report, tolerance: float = 0.0
) -> list[tuple[str, str, float, float]]:
    """Cases in both runs whose pass rate dropped by more than the tolerance."""
    old, new = baseline.rates(), current.rates()
    return [
        (*key, old[key], new[key])
        for key in new
        if key in old and old[key] - new[key] > tolerance + 1e-9
    ]


def missing(baseline: Report, current: Report) -> list[tuple[str, str]]:
    """Cases that disappeared. Deleting a failing case must not look like an improvement."""
    new = current.rates()
    return [key for key in baseline.rates() if key not in new]


def _parse_json(text: str):
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.DOTALL)
    return json.loads(fenced[1] if fenced else text)


def run_check(check: Check, output: str) -> CheckResult:
    """All checks except judge. Text comparison ignores case."""
    text, detail = output.casefold(), ""
    if check.contains is not None:
        passed = check.contains.casefold() in text
    elif check.contains_any is not None:
        passed = any(option.casefold() in text for option in check.contains_any)
    elif check.not_contains is not None:
        passed = check.not_contains.casefold() not in text
    elif check.regex is not None:
        passed = re.search(check.regex, output) is not None
    elif check.max_words is not None:
        words = len(output.split())
        passed, detail = words <= check.max_words, f"{words} words"
    elif check.json_keys is not None:
        try:
            data = _parse_json(output)
        except json.JSONDecodeError as exc:
            return CheckResult(label=check.label, passed=False, detail=f"not JSON: {exc}")
        missing = [k for k in check.json_keys if not isinstance(data, dict) or k not in data]
        passed, detail = not missing, f"missing {missing}" if missing else ""
    else:
        raise ValueError("judge checks need a client")
    return CheckResult(label=check.label, passed=passed, detail=detail)


def _load_function(target: PythonTarget, base: Path) -> Callable[[str], str]:
    path = base / target.file
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, target.function)


def _make_asker(target, suite: Suite, base: Path, client) -> Callable[[Case], Awaitable[Answer]]:
    if isinstance(target, ClaudeTarget):

        async def ask(case: Case) -> Answer:
            return await claude.ask(client, target, suite.system, case.input)

    elif isinstance(target, PythonTarget):
        function = _load_function(target, base)

        async def ask(case: Case) -> Answer:
            return Answer(str(await asyncio.to_thread(function, case.input)))

    else:
        answers = json.loads((base / target.file).read_text(encoding="utf-8"))

        async def ask(case: Case) -> Answer:
            return Answer(answers[case.id], 0.0)

    return ask


def needs_client(suite: Suite) -> bool:
    return any(isinstance(t, ClaudeTarget) for t in suite.targets) or any(
        check.judge is not None for case in suite.cases for check in case.checks
    )


async def run_suite(suite: Suite, base: Path, client=None, concurrency: int = 4) -> Report:
    slots = asyncio.Semaphore(concurrency)

    async def run_one(target, ask, case: Case) -> RunResult:
        async with slots:
            result = RunResult(target=target.name, case=case.id)
            try:
                started = time.perf_counter()
                answer = await ask(case)
                result.seconds = time.perf_counter() - started
                result.output, result.cost_usd = answer.text, answer.cost_usd
                for check in case.checks:
                    if check.judge is None:
                        result.checks.append(run_check(check, answer.text))
                        continue
                    verdict, judge_cost = await claude.judge(
                        client, suite.judge_model, case.input, answer.text, check.judge
                    )
                    result.checks.append(
                        CheckResult(label=check.label, passed=verdict.passed, detail=verdict.reason)
                    )
                    if result.cost_usd is not None:
                        result.cost_usd = (
                            None if judge_cost is None else result.cost_usd + judge_cost
                        )
            except Exception as exc:  # noqa: BLE001 - one broken case must not lose the rest of a paid run
                result.error = f"{type(exc).__name__}: {exc}"
            return result

    jobs = []
    for target in suite.targets:
        ask = _make_asker(target, suite, base, client)
        jobs += [run_one(target, ask, c) for c in suite.cases for _ in range(suite.repeat)]
    return Report(
        suite=suite.name, threshold=suite.threshold, runs=list(await asyncio.gather(*jobs))
    )
