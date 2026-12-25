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


ENTRY = {
    "who": "Model",
    "score": 0.5,
    "setup": "no tools",
    "source": "https://example.com/results",
    "read_on": "2026-12-20",
}


def test_a_published_score_is_read_with_its_source_and_date():
    (entry,) = make(published=[ENTRY | {"also": "F1 60.0"}]).published
    assert (entry.who, entry.score, entry.also) == ("Model", 0.5, "F1 60.0")
    assert str(entry.source) == "https://example.com/results" and entry.read_on.isoformat() == "2026-12-20"


def test_an_eval_has_no_published_scores_unless_given():
    e = make()
    assert e.published == () and e.published_note is None


@pytest.mark.parametrize("score", [-0.01, 1.01, 55.6])
def test_a_published_score_outside_zero_to_one_is_refused(score):
    with pytest.raises(ValidationError, match="score"):
        make(published=[ENTRY | {"score": score}])


@pytest.mark.parametrize("source", ["http://example.com/results", "example.com/results", "ftp://example.com/x"])
def test_a_published_source_must_be_an_https_address(source):
    with pytest.raises(ValidationError, match="source"):
        make(published=[ENTRY | {"source": source}])


def test_a_published_score_with_an_extra_key_is_refused():
    with pytest.raises(ValidationError, match="quote"):
        make(published=[ENTRY | {"quote": "copied text"}])


@pytest.mark.parametrize("key", ["who", "score", "setup", "source", "read_on"])
def test_a_published_score_needs_all_of_its_fields(key):
    with pytest.raises(ValidationError, match=key):
        make(published=[{k: v for k, v in ENTRY.items() if k != key}])


def test_a_published_setup_stays_short():
    with pytest.raises(ValidationError, match="setup"):
        make(published=[ENTRY | {"setup": "x" * 81}])


def test_every_published_score_in_the_shipped_catalog_has_a_source_and_a_date():
    published = [(e.id, p) for e in load_catalog() for p in e.published]
    assert published
    assert all(p.source.scheme == "https" and p.read_on and p.setup and p.who for _, p in published)


def test_every_published_browse_comp_setup_says_whether_the_model_could_browse():
    setups = [p.setup for e in load_catalog() if e.id == "browse_comp" for p in e.published]
    assert setups and all("browsing" in s or "search" in s for s in setups)


def test_banking_has_no_published_scores():
    banking = next(e for e in load_catalog() if e.id == "tau2_banking")
    assert banking.published == () and banking.published_note is None


def test_an_eval_with_published_scores_says_how_to_read_them():
    assert all(e.published_note for e in load_catalog() if e.published)


def test_published_scores_sit_under_evals_that_exist():
    # Scores are nested under their eval, so a misspelled id can't leave them orphaned; this pins which evals have any.
    with_scores = {e.id for e in load_catalog() if e.published}
    assert with_scores == {
        "simpleqa_verified",
        "browse_comp",
        "deepsearchqa",
        "tau2_retail",
        "tau2_airline",
        "tau2_telecom",
        "agentdojo",
        "bfcl_multi_turn",
        "terminal_bench_4_1_cpu",
    }


def test_every_published_bfcl_score_is_from_the_multi_turn_column_of_one_leaderboard():
    """Correct over graded is the multi-turn column, its four categories having 200 tasks each."""
    published = next(e for e in load_catalog() if e.id == "bfcl_multi_turn").published
    assert published and all("BFCL V4 leaderboard of 2025-12-16" in p.setup for p in published)
    assert all(str(p.source).endswith("/2025-12-16/score/data_multi_turn.csv") for p in published)
