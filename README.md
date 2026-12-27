# prompt-gauge

Tests for LLM answers. Describe what a good answer looks like in YAML, run it against one or more models or your own app, and fail the build when quality drops.

![A case in YAML, the answer "Sure, use WELCOME for 10% off!", the failed check, and exit code 1 because the case passed before](docs/overview.png)

*A shop assistant invents a discount code. The case passed in the baseline, so the build stops.*

## Try it without an API key

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run prompt-gauge examples/offline.yaml --html report.html
```

```text
ok    recorded: 67% passed (95% interval 21% to 94%, 3 runs), cost $0.0000
      recorded / no-invented-discount: not_contains: % off
```

The recorded answers are hand-written and one is wrong on purpose, so the `FAIL` in this report is expected:

![HTML report: 67% passed, with the failed check and the answer that caused it](docs/report.png)

To compare two real models:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uv run prompt-gauge examples/compare_models.yaml --html report.html
```

## A suite

```yaml
name: Shop answers
repeat: 3          # run each case 3 times, because answers vary
threshold: 0.9     # each target must pass 90% of its runs
targets:
  - {type: claude, name: opus, model: claude-opus-5-6, effort: low}
  - {type: python, name: my-app, file: my_app_target.py}
cases:
  - id: unknown-fact
    input: Do you ship to Japan?
    checks:
      - not_contains: "yes"
      - judge: Says it does not know, and suggests contacting support.
```

| Target | Tests |
|---|---|
| `claude` | A Claude model with the suite's `system` prompt |
| `python` | Any function `answer(text) -> text`, such as [a chat API](examples/site_chat_target.py) |
| `recorded` | Saved answers in a JSON file |

Checks: `contains`, `contains_any`, `not_contains`, `regex`, `max_words`, `json_keys`, `judge`.

`python` targets run code from the suite's folder, so only run suites you trust.

## A real run

[`local_shop_chat.yaml`](examples/local_shop_chat.yaml) tests [local-shop-chat](https://github.com/mohsenmazaheri/site-chat-widget/tree/main/local-shop-chat), a shop assistant on a small local model (`qwen3.5:4b`), with 10 questions asked 3 times each:

![HTML report of the local shop chat: 30 of 30 runs passed, 95% interval 89% to 100%](docs/local-shop-chat.png)

The first run showed 97%. Reading the failed answer showed that the check was wrong, not the model: "We do not currently sell bicycles" did not match a pattern that expected "not sell". I fixed the pattern and ran the suite again. Read failures before you change a prompt.

## Catch regressions in CI

```bash
uv run prompt-gauge suite.yaml --out new.json --baseline main.json
```

![Terminal: the pass rate is above the threshold, but one case fell from 100% to 0%, so the exit code is 1](docs/regression.png)

*The offline example against a baseline in which the discount answer was correct. 67% is above this suite's 60% threshold, but the regression still fails the build.*

The exit code is 0 for a pass, 1 for a result below the threshold, a regression or a case missing from the baseline, and 2 for invalid input. With `repeat: 3`, one unlucky answer is a drop of 33 points; `--tolerance 0.34` lets that pass.

## Test the judge too

An LLM judge can be wrong, so compare it with your own verdicts first:

```bash
uv run prompt-gauge --check-judge examples/judge_labels.yaml
```

It reports agreement, wrong passes, wrong fails and Cohen's kappa, which corrects for luck: a judge that passes everything gets 0, however many good answers the file holds.

## Design decisions

- **Exact checks first, judge last.** A regex is free and always gives the same result. Use `judge` only for what code cannot decide.
- **The judge returns pass or fail with a reason**, not a score from 1 to 10.
- **Every pass rate comes with a 95% interval.** 3 of 3 passed still allows a true rate of 44%.
- **Deleting a failing case is not an improvement.** Cases that are in the baseline but not in the new run fail the build.
- **Errors never count as passes**, and an unknown price is shown as unknown, not as zero.
- **The tested model gets no fallback model**, because the result must describe the model named in the suite.
- **Typos fail loudly.** An unknown key in a suite is an error, so a check cannot be skipped by accident.

## Limits

- The judge and `--check-judge` are tested against a simulated API, not yet against Claude. A 4B local model was too slow to act as the judge: 8 labels did not finish in 400 seconds.
- The interval treats all runs as independent. Repeats of one case are not quite, so the real uncertainty is larger.
- Prices are a small table in [`claude.py`](src/prompt_gauge/claude.py) and need manual updates.

## Tests

```bash
uv run pytest
uv run ruff check .
```

## License

MIT
