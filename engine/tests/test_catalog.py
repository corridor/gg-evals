import pytest
from pydantic import ValidationError

from gg_eval.catalog import Eval, load_catalog, parse_catalog

MIT = {"spdx": "MIT", "url": "https://example.com/LICENSE", "checked": "2026-12-16"}


def make(**fields) -> Eval:
    base = {"id": "x", "title": "X", "description": "", "source": "https://example.com", "tasks": 1, "kind": "question"}
    return Eval.model_validate(base | fields)


def test_every_shipped_eval_may_run():
    assert {e.id: e.blocked for e in load_catalog() if e.blocked} == {}


def test_every_shipped_eval_has_a_kind():
    assert all(e.kind in ("question", "tools", "container") for e in load_catalog())


def test_an_eval_needs_a_kind():
    with pytest.raises(ValidationError, match="kind"):
        Eval.model_validate({"id": "x", "title": "X", "description": "", "source": "https://example.com", "tasks": 1})


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValidationError, match="kind"):
        make(kind="browser")


def test_needs_and_tags_are_empty_unless_given():
    assert (make().needs, make().tags) == ((), ())
    e = make(kind="container", needs=["web", "docker"], tags=["coding", "tool-calling"])
    assert (e.needs, e.tags) == (("web", "docker"), ("coding", "tool-calling"))


def test_an_unknown_need_is_refused():
    with pytest.raises(ValidationError, match="needs"):
        make(needs=["gpu"])


@pytest.mark.parametrize("tag", ["Coding", "tool calling", ""])
def test_tags_are_short_lowercase_words(tag):
    with pytest.raises(ValidationError, match="tags"):
        make(tags=[tag])


def test_open_code_and_data_may_run():
    assert make(code_license=MIT, data_license=MIT).blocked is None


@pytest.mark.parametrize("part", ["code", "data"])
def test_an_unchecked_license_blocks(part):
    licenses = {"code_license": MIT, "data_license": MIT, f"{part}_license": None}
    assert make(**licenses).blocked == f"{part} license not checked"


@pytest.mark.parametrize("part", ["code", "data"])
def test_a_restricted_license_blocks(part):
    licenses = {"code_license": MIT, "data_license": MIT, f"{part}_license": MIT | {"spdx": "CC-BY-NC-4.0"}}
    assert make(**licenses).blocked == f"{part} license CC-BY-NC-4.0 is not an approved open license"


def test_a_license_needs_its_source():
    with pytest.raises(ValidationError):
        make(code_license={"spdx": "MIT", "checked": "2026-12-16"})


def test_duplicate_ids_are_refused():
    one = "{id: x, title: X, description: d, source: 'https://example.com', tasks: 1, kind: question}"
    with pytest.raises(ValueError, match="duplicate eval ids: x"):
        parse_catalog(f"[{one}, {one}]")
