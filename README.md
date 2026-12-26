# prompt-gauge

Tests for LLM answers. Describe what a good answer looks like in YAML, run it against one or more models or your own app, and fail the build when quality drops.

![HTML report: 67% passed, with the failed check and the answer that caused it](docs/report.png)

*The HTML report of the offline example below.*

## Try it without an API key

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run prompt-gauge examples/offline.yaml --html report.html
```

```text
ok    recorded: 67% passed, cost $0.0000
      recorded / no-invented-discount: not_contains: % off
```

The recorded answers are hand-written and one is wrong on purpose. To compare two real models:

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

## Catch regressions in CI

```bash
uv run prompt-gauge suite.yaml --out new.json --baseline main.json
```

The exit code is 0 for a pass, 1 for a result below the threshold or a regression, and 2 for invalid input.

## Design decisions

- **Exact checks first, judge last.** A regex is free and always gives the same result. Use `judge` only for what code cannot decide.
- **The judge returns pass or fail with a reason**, not a score from 1 to 10. Read its reasons on a sample and compare them with your own verdict before you trust it.
- **Errors never count as passes**, and an unknown price is shown as unknown, not as zero.
- **The tested model gets no fallback model**, because the result must describe the model named in the suite.
- **Typos fail loudly.** An unknown key in a suite is an error, so a check cannot be skipped by accident.

## Limits

- With few repeats, a small change in pass rate can be noise.
- Prices are a small table in [`claude.py`](src/prompt_gauge/claude.py) and need manual updates.

## Tests

```bash
uv run pytest
uv run ruff check .
```

## License

MIT
