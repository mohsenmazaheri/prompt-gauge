"""Suite file format. Unknown keys are errors, so a typo cannot silently skip a check."""

import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClaudeTarget(Strict):
    type: Literal["claude"]
    name: str
    model: str = "claude-opus-5-6"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_tokens: int = 16000


class PythonTarget(Strict):
    """Calls `function(input: str) -> str` from a Python file. Use it to test your own app."""

    type: Literal["python"]
    name: str
    file: str
    function: str = "answer"


class RecordedTarget(Strict):
    """Reads answers from a JSON file of {case id: answer}. Needs no network."""

    type: Literal["recorded"]
    name: str
    file: str


Target = Annotated[ClaudeTarget | PythonTarget | RecordedTarget, Field(discriminator="type")]


class Check(Strict):
    """Exactly one of these is set."""

    contains: str | None = None
    contains_any: list[str] | None = None
    not_contains: str | None = None
    regex: str | None = None
    max_words: int | None = None
    json_keys: list[str] | None = None
    judge: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self):
        if len(self.model_fields_set) != 1 or None in self.model_dump(exclude_unset=True).values():
            raise ValueError("each check needs exactly one key with a value")
        return self

    @field_validator("regex")
    @classmethod
    def _compiles(cls, value):
        try:
            re.compile(value or "")
        except re.error as exc:
            raise ValueError(f"invalid regex: {exc}") from exc
        return value

    @property
    def label(self) -> str:
        kind = next(iter(self.model_fields_set))
        return f"{kind}: {getattr(self, kind)}"


class Case(Strict):
    id: str
    input: str
    checks: Annotated[list[Check], Field(min_length=1)]


class Suite(Strict):
    name: str
    system: str = ""
    targets: Annotated[list[Target], Field(min_length=1)]
    cases: Annotated[list[Case], Field(min_length=1)]
    repeat: Annotated[int, Field(ge=1, le=20)] = 1
    threshold: Annotated[float, Field(ge=0, le=1)] = 1.0
    judge_model: str = "claude-opus-5-6"

    @model_validator(mode="after")
    def _unique_names(self):
        for kind, names in (("case id", [c.id for c in self.cases]),
                            ("target name", [t.name for t in self.targets])):
            if len(set(names)) != len(names):
                raise ValueError(f"duplicate {kind}")
        return self


class Label(Strict):
    """One answer that a person has graded, to test the judge itself."""

    question: str
    answer: str
    requirement: str
    passed: bool


class Labels(Strict):
    labels: Annotated[list[Label], Field(min_length=1)]


def load_labels(path: Path) -> list[Label]:
    return Labels.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).labels


def load_suite(path: Path) -> Suite:
    return Suite.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
