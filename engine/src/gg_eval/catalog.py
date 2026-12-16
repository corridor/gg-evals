"""The catalog of evals, and the rule that decides which ones may run."""

from datetime import date
from importlib.resources import files

import yaml
from pydantic import BaseModel, ConfigDict, HttpUrl, TypeAdapter

OPEN_LICENSES = frozenset({"Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-4.0", "CC0-1.0", "MIT"})


class License(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spdx: str
    url: HttpUrl
    checked: date


class Eval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    title: str
    description: str
    source: HttpUrl
    tasks: int
    code_license: License | None = None
    data_license: License | None = None
    published_grader: str | None = None
    """The model that graded the published results, when the eval needs one."""
    note: str | None = None
    """What someone needs to know to read a score. Shown after each run."""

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
