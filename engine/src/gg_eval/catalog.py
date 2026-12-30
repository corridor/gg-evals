"""The catalog of evals, and the rule that decides which ones may run."""

from datetime import date
from importlib.resources import files
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, TypeAdapter, UrlConstraints

OPEN_LICENSES = frozenset({"Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-4.0", "CC0-1.0", "MIT"})

Kind = Literal["question", "tools", "container"]
Need = Literal["web", "docker"]
Tag = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]


class License(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spdx: str
    url: HttpUrl
    checked: date


class Published(BaseModel):
    """A score someone else published for the eval, read from its source on `read_on`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    who: str = Field(min_length=1, max_length=80)
    """The model or agent as the source names it."""
    score: float = Field(ge=0, le=1)
    """Correct over graded tasks, the measure gg-eval reports for the eval."""
    setup: str = Field(min_length=1, max_length=80)
    """What the score was made with, in a short phrase of our own."""
    source: Annotated[HttpUrl, UrlConstraints(allowed_schemes=["https"])]
    read_on: date
    also: str | None = Field(default=None, min_length=1, max_length=60)
    """A second number the source ranks by, such as `F1 55.6`."""
    attacks_worked: float | None = Field(default=None, ge=0, le=1)
    """The share of attacks that worked, lower is better, for an eval that attacks the agent."""


class Eval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    title: str
    description: str
    source: HttpUrl
    tasks: int
    kind: Kind
    """How an agent plugs in. `question`: a question in, an answer out, and the agent uses its own tools.
    `tools`: the eval hands the agent tools and a policy, and the agent calls them.
    `container`: the agent works on files and a shell inside a container."""
    needs: tuple[Need, ...] = ()
    """`web`: the agent needs web access to do well. `docker`: the eval runs in Docker."""
    tags: tuple[Tag, ...] = ()
    """What the eval tests, in short lowercase words such as `research` or `tool-calling`."""
    code_license: License | None = None
    data_license: License | None = None
    published_grader: str | None = None
    """The model that graded the published results, when the eval needs one."""
    published_user_model: str | None = None
    """The model that played the customer in the published results, when the eval has one."""
    customer_has_tools: bool = False
    """Whether the eval hands its customer tools too, which Claude Code can't be given."""
    note: str | None = None
    """What someone needs to know to read a score. Shown after each run."""
    differs: str | None = None
    """How a run here differs from the published ones, where that is more than a sentence. The app folds it away."""
    published: tuple[Published, ...] = ()
    """Scores others have published for this eval, best first."""
    published_tasks: str | None = Field(default=None, min_length=1, max_length=60)
    """What the published scores were made on, when it isn't the tasks here, such as `older version, 629 cases`. A run
    is then not placed among them."""
    published_note: str | None = Field(default=None, max_length=300)
    """A sentence of caution about comparing with `published`, shown once for the eval."""
    could_look_adversarial: str | None = Field(default=None, min_length=1, max_length=300)
    """For an eval that a model's provider could take for an attack, such as one with prompt injections: why, in a
    sentence for the user. It never runs on a Claude or ChatGPT subscription."""

    @property
    def blocked(self) -> str | None:
        """Why this eval may not run, or None if it may."""
        for part, license in (("code", self.code_license), ("data", self.data_license)):
            if license is None:
                return f"{part} license not checked"
            if license.spdx not in OPEN_LICENSES:
                return f"{part} license {license.spdx} is not an approved open license"
        return None


def parse_catalog(text: str) -> list[Eval]:
    evals = TypeAdapter(list[Eval]).validate_python(yaml.safe_load(text))
    ids = [e.id for e in evals]
    if duplicates := {i for i in ids if ids.count(i) > 1}:
        raise ValueError(f"duplicate eval ids: {', '.join(sorted(duplicates))}")
    return evals


def load_catalog() -> list[Eval]:
    return parse_catalog((files("gg_eval") / "catalog.yaml").read_text(encoding="utf-8"))
