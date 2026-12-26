"""Test the judge against human verdicts. A judge nobody has checked is only an opinion."""

import asyncio
from dataclasses import dataclass, field

from . import claude
from .suite import Label


@dataclass
class Agreement:
    pairs: list[tuple[bool, bool]] = field(default_factory=list)  # (human, judge)
    disagreements: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def _count(self, human: bool, judge: bool) -> int:
        return self.pairs.count((human, judge))

    @property
    def rate(self) -> float:
        return sum(h == j for h, j in self.pairs) / len(self.pairs) if self.pairs else 0.0

    @property
    def kappa(self) -> float | None:
        """Agreement beyond chance. A judge that always says "pass" scores 0, not 90%."""
        n = len(self.pairs)
        if not n:
            return None
        human = sum(h for h, _ in self.pairs) / n
        judge = sum(j for _, j in self.pairs) / n
        chance = human * judge + (1 - human) * (1 - judge)
        return None if chance == 1 else (self.rate - chance) / (1 - chance)

    def summary(self) -> str:
        kappa = "undefined, the labels need passes and fails" if self.kappa is None else f"{self.kappa:.2f}"
        lines = [
            f"agreement {self.rate:.0%} on {len(self.pairs)} labels, kappa {kappa}",
            f"wrongly passed {self._count(False, True)}, wrongly failed {self._count(True, False)}",
        ]
        return "\n".join(lines + [f"  {d}" for d in self.disagreements + self.errors])


async def calibrate(client, model: str, labels: list[Label], concurrency: int = 4) -> Agreement:
    slots = asyncio.Semaphore(concurrency)

    async def grade(label: Label):
        async with slots:
            try:
                verdict, _ = await claude.judge(
                    client, model, label.question, label.answer, label.requirement
                )
            except Exception as exc:  # noqa: BLE001 - one failed call must not lose the others
                return label, exc
            return label, verdict

    result = Agreement()
    for label, verdict in await asyncio.gather(*(grade(x) for x in labels)):
        if isinstance(verdict, Exception):
            result.errors.append(f"error on {label.answer[:60]!r}: {type(verdict).__name__}")
            continue
        result.pairs.append((label.passed, verdict.passed))
        if label.passed != verdict.passed:
            said = "passed" if verdict.passed else "failed"
            result.disagreements.append(f"judge {said} {label.answer[:60]!r}: {verdict.reason}")
    return result
