"""Single-file HTML report. All model output is escaped."""

from html import escape

from .runner import Report

CSS = """
:root{color-scheme:light dark;--line:#8886;--ok:#1a7f4b;--bad:#c0392b}
@media(prefers-color-scheme:dark){:root{--ok:#5fd39a;--bad:#ff8d80}}
body{font:15px/1.6 system-ui,sans-serif;max-width:1000px;margin:32px auto;padding:0 16px}
h1{font-size:24px}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:start;padding:8px 12px;border-bottom:1px solid var(--line)}
td.n,th.n{text-align:end;font-variant-numeric:tabular-nums}
details{border:1px solid var(--line);border-radius:8px;padding:8px 14px;margin:8px 0}
summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
"""


def _mark(passed: bool) -> str:
    return '<span class="ok">pass</span>' if passed else '<span class="bad">FAIL</span>'


def format_cost(costs: list[float | None]) -> str:
    return "unknown" if None in costs else f"${sum(costs):.4f}"


def render(report: Report) -> str:
    rows = ""
    for name, rate in report.target_rates().items():
        runs = [r for r in report.runs if r.target == name]
        seconds = sum(r.seconds for r in runs) / len(runs)
        low, high = report.target_interval(name)
        rows += (
            f'<tr><td>{escape(name)}</td><td class="n">{rate:.0%}</td>'
            f'<td class="n">{low:.0%} to {high:.0%}</td><td class="n">{len(runs)}</td>'
            f'<td class="n">{seconds:.2f}s</td>'
            f'<td class="n">{format_cost([r.cost_usd for r in runs])}</td>'
            f"<td>{_mark(rate >= report.threshold)}</td></tr>"
        )
    details = ""
    for run in sorted(report.runs, key=lambda r: r.passed):
        checks = "".join(
            f"<li>{_mark(c.passed)} {escape(c.label)}"
            f"{' (' + escape(c.detail) + ')' if c.detail else ''}</li>"
            for c in run.checks
        )
        error = f'<p class="bad">{escape(run.error)}</p>' if run.error else ""
        details += (
            f"<details{'' if run.passed else ' open'}><summary>{_mark(run.passed)} "
            f"{escape(run.case)} on {escape(run.target)}</summary>{error}<ul>{checks}</ul>"
            f'<pre dir="auto">{escape(run.output)}</pre></details>'
        )
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(report.suite)}</title><style>{CSS}</style></head><body>
<h1>{escape(report.suite)}</h1><p>Each target must pass at least {report.threshold:.0%} of runs.</p>
<div class="scroll"><table><tr><th>Target</th><th class="n">Pass rate</th><th class="n">95% interval</th>
<th class="n">Runs</th><th class="n">Mean time</th><th class="n">Cost</th><th>Result</th></tr>{rows}</table></div>
<h2>Runs</h2>{details}</body></html>"""
