import asyncio
import json
import sys
from pathlib import Path

import anthropic
import httpx2
import pytest
from pydantic import ValidationError

from prompt_gauge import cli
from prompt_gauge.calibrate import Agreement, calibrate
from prompt_gauge.html import render
from prompt_gauge.runner import (
    Report,
    RunResult,
    interval,
    missing,
    regressions,
    run_check,
    run_suite,
)
from prompt_gauge.suite import Check, Suite, load_labels, load_suite

EXAMPLES = Path(__file__).parent.parent / "examples"
LABELS = EXAMPLES / "judge_labels.yaml"


@pytest.mark.parametrize(
    ("check", "output", "passed"),
    [
        ({"contains": "Free"}, "it is free", True),
        ({"contains_any": ["a1", "b2"]}, "xx b2", True),
        ({"contains_any": ["a1"]}, "xx", False),
        ({"not_contains": "refund"}, "REFUND now", False),
        ({"regex": r"\d+ EUR"}, "6 EUR", True),
        ({"max_words": 2}, "one two three", False),
        ({"json_keys": ["a"]}, '```json\n{"a": 1}\n```', True),
        ({"json_keys": ["a"]}, "[1]", False),
        ({"json_keys": ["a"]}, "sorry", False),
    ],
)
def test_checks(check, output, passed):
    assert run_check(Check(**check), output).passed is passed


@pytest.mark.parametrize("bad", [{}, {"contain": "x"}, {"contains": "a", "regex": "b"}, {"regex": "("}, {"contains": None}])
def test_invalid_checks_are_rejected(bad):
    with pytest.raises(ValidationError):
        Check(**bad)


@pytest.mark.parametrize("path", sorted(set(EXAMPLES.glob("*.yaml")) - {LABELS}), ids=lambda p: p.stem)
def test_examples_are_valid(path):
    load_suite(path)


def suite(**overrides):
    return Suite.model_validate({
        "name": "s",
        "targets": [{"type": "claude", "name": "m"}],
        "cases": [{"id": "c", "input": "q", "checks": [{"judge": "is polite"}]}],
        **overrides,
    })


def claude_client(answer_stop="end_turn", verdict=True, status=200):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "m"}})
        usage = {"input_tokens": 1000, "output_tokens": 100}
        base = {"id": "m", "type": "message", "role": "assistant", "model": body["model"], "stop_sequence": None}
        if not body.get("stream"):
            text = json.dumps({"reason": "because", "passed": verdict})
            return httpx2.Response(200, json={**base, "stop_reason": "end_turn", "usage": usage,
                                              "content": [{"type": "text", "text": text}]})
        events = [
            {"type": "message_start", "message": {**base, "content": [], "stop_reason": None, "usage": usage}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hello"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": answer_stop, "stop_sequence": None},
             "usage": {"output_tokens": 100}},
            {"type": "message_stop"},
        ]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))

    client = anthropic.AsyncAnthropic(
        api_key="t", max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)))
    return client, requests


@pytest.mark.parametrize("verdict", [True, False])
def test_claude_target_with_judge(verdict):
    client, requests = claude_client(verdict=verdict)
    run = asyncio.run(run_suite(suite(), Path(), client)).runs[0]
    assert (run.output, run.passed, run.checks[0].detail) == ("hello", verdict, "because")
    # Two calls of 1000 input and 100 output tokens at $4 / $20 per million.
    assert run.cost_usd == pytest.approx(2 * (0.004 + 0.002))
    assert "fallbacks" not in requests[0] and "fallbacks" in requests[1]


@pytest.mark.parametrize("kwargs", [{"answer_stop": "max_tokens"}, {"status": 401}])
def test_errors_fail_the_case_but_not_the_run(kwargs):
    client, _ = claude_client(**kwargs)
    report = asyncio.run(run_suite(suite(repeat=2), Path(), client))
    assert len(report.runs) == 2 and all(r.error and not r.passed for r in report.runs)


def test_unknown_model_price_is_unknown_not_zero():
    client, _ = claude_client()
    s = suite(targets=[{"type": "claude", "name": "m", "model": "future-model"}])
    run = asyncio.run(run_suite(s, Path(), client)).runs[0]
    assert run.passed and run.cost_usd is None


def test_regressions_compare_shared_cases_only():
    def report(**cases):
        return Report(suite="s", threshold=1, runs=[
            RunResult(target="t", case=c, error=None if ok else "x")
            for c, results in cases.items() for ok in results])

    old = report(a=[True, True], b=[False], gone=[True])
    new = report(a=[True, False], b=[True], added=[False])
    assert regressions(old, new) == [("t", "a", 1.0, 0.5)]
    assert regressions(old, new, tolerance=0.5) == []
    assert missing(old, new) == [("t", "gone")]


def test_interval_matches_published_wilson_values():
    assert interval(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-3)
    assert interval(3, 3)[0] == pytest.approx(0.4385, abs=1e-3)  # 3 of 3 proves little
    assert interval(0, 5)[0] == 0


def test_judge_that_always_passes_gets_no_credit():
    client, _ = claude_client(verdict=True)
    result = asyncio.run(calibrate(client, "claude-opus-5-6", load_labels(LABELS)))
    assert result.kappa == pytest.approx(0)
    assert "wrongly passed 5, wrongly failed 0" in result.summary()


def test_failed_judge_calls_are_reported_not_counted():
    client, _ = claude_client(status=401)
    result = asyncio.run(calibrate(client, "claude-opus-5-6", load_labels(LABELS)))
    assert result.pairs == [] and len(result.errors) == 8 and result.kappa is None


def test_kappa():
    pairs = [(True, True)] * 4 + [(False, False)] * 4 + [(True, False), (False, True)]
    assert Agreement(pairs).kappa == pytest.approx(0.6)


def test_report_escapes_model_output():
    html = render(Report(suite="<s>", threshold=1, runs=[
        RunResult(target="t", case="c", output="<script>alert(1)</script>")]))
    assert "<script>" not in html and "&lt;s&gt;" in html


def test_cli_end_to_end(tmp_path, monkeypatch, capsys):
    def run_cli(*args):
        monkeypatch.setattr(sys, "argv", ["prompt-gauge", *map(str, args)])
        with pytest.raises(SystemExit) as stop:
            cli.main()
        return stop.value.code, capsys.readouterr().out

    first, page = tmp_path / "a.json", tmp_path / "r.html"
    code, out = run_cli(EXAMPLES / "offline.yaml", "--out", first, "--html", page)
    assert code == 0
    assert "67% passed" in out and "no-invented-discount" in page.read_text("utf-8")

    better = json.loads(first.read_text("utf-8"))
    for run in better["runs"]:
        run["checks"] = []
    first.write_text(json.dumps(better), "utf-8")
    code, out = run_cli(EXAMPLES / "offline.yaml", "--out", tmp_path / "b.json", "--baseline", first)
    assert code == 1 and "REGRESSION" in out
    assert run_cli(tmp_path / "missing.yaml")[0] == 2
