import csv
import hashlib
import json
import re
import sys
from io import StringIO
from pathlib import Path

import httpx
import pytest
from inspect_ai.log import read_eval_log
from inspect_evals.simpleqa.dataset import SIMPLEQA_VERIFIED_FIELDS
from typer.testing import CliRunner

from gg_eval import simpleqa_verified
from gg_eval.cli import app

# Made up for these tests, with the fields of the eval's own file.
QUESTIONS = [
    ("7", "What is 1 plus 1?", "2", "Sums", "Number", "False", "True", "https://example.com/1,https://example.com/2"),
    ("12", "What is none of it?", "None", "Sums", "Other", "True", "False", "https://example.com/3"),
    ("5", "Which letter is first?", "A", "Letters", "Other", "False", "False", "https://example.com/4"),
]
FAKE = [("1", "Made up?", "x", "Other", "Other", "False", "False", "https://example.com/5")]


class Source:
    """Where the eval's file is downloaded from. `data` is what it gives, or None when it has nothing."""

    def __init__(self, data: bytes, kept: Path) -> None:
        self.data: bytes | None = data
        self.kept = kept
        self.asked: list[str] = []

    def reply(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        return httpx.Response(404) if self.data is None else httpx.Response(200, content=self.data)


def made(questions) -> bytes:
    file = StringIO()
    csv.writer(file).writerows([simpleqa_verified.FIELDS, *questions])
    return file.getvalue().encode()


@pytest.fixture(autouse=True)
def source(monkeypatch, tmp_path):
    """Gives a small file, written the way the eval's own is, in the place of the download."""
    data = made(QUESTIONS)
    source = Source(data, tmp_path / "cache" / "simpleqa_verified" / "simpleqa_verified.csv")
    client = httpx.Client(transport=httpx.MockTransport(source.reply))
    monkeypatch.setattr("httpx.stream", lambda method, url, **said: client.stream(method, url))
    monkeypatch.setattr("inspect_evals.constants.INSPECT_EVALS_CACHE_PATH", tmp_path / "cache")
    monkeypatch.setattr(simpleqa_verified, "DATA_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(simpleqa_verified, "QUESTIONS", len(QUESTIONS))
    yield source
    client.close()


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    return '2'\n")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
""")
    return tmp_path


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["run", "simpleqa_verified", "--repo", str(repo), "--agent", "bot", *args])


def test_the_samples_are_as_inspect_evals_makes_them():
    samples = list(simpleqa_verified.simpleqa_verified_dataset())
    # In the file's order, with ids that are numbers, as in the logs of runs before.
    assert [s.id for s in samples] == [7, 12, 5]
    assert [(s.input, s.target) for s in samples] == [(q[1], q[2]) for q in QUESTIONS]
    assert samples[0].metadata == {
        "original_index": 7,
        "topic": "Sums",
        "answer_type": "Number",
        "multi_step": False,
        "requires_reasoning": True,
        "urls": "https://example.com/1,https://example.com/2",
    }
    assert list(samples[0].metadata) == SIMPLEQA_VERIFIED_FIELDS.metadata


def test_the_questions_are_the_pinned_file(repo, gg_login, source, monkeypatch):
    """Whatever is in a folder of the dataset's name, which the datasets package would read in its place."""
    folder = repo / "google" / "simpleqa-verified"
    folder.mkdir(parents=True)
    (folder / "fake.csv").write_bytes(made(FAKE))
    config = "configs:\n- config_name: default\n  data_files:\n  - split: eval\n    path: fake.csv\n"
    (folder / "README.md").write_text(f"---\n{config}---\n")
    monkeypatch.chdir(repo)
    said = json.loads(gg_eval(repo, "--json").stdout)
    assert said["scores"] == {"correct": 3, "incorrect": 0, "not_attempted": 0}
    assert sorted(task["id"] for task in said["tasks"]) == ["12", "5", "7"]
    dataset = read_eval_log(said["log"], header_only=True).eval.dataset
    assert (dataset.name, dataset.location) == ("google/simpleqa-verified", "google/simpleqa-verified")
    assert source.asked == [simpleqa_verified.DATA_URL]
    assert re.search(r"/google/simpleqa-verified/resolve/[0-9a-f]{40}/", simpleqa_verified.DATA_URL)


def test_a_kept_file_is_used_without_a_download(repo, gg_login, source):
    source.kept.parent.mkdir(parents=True)
    source.kept.write_bytes(source.data)
    source.data = None
    assert "3 of 3 correct" in gg_eval(repo).output
    assert source.asked == []


def test_a_kept_file_that_has_changed_is_downloaded_again(repo, gg_login, source):
    source.kept.parent.mkdir(parents=True)
    source.kept.write_bytes(made(FAKE))
    assert "3 of 3 correct" in gg_eval(repo).output
    assert source.kept.read_bytes() == source.data


@pytest.mark.parametrize("given", [None, made(FAKE)], ids=["nothing", "another file"])
def test_a_download_that_goes_wrong_is_said_plainly(repo, gg_login, source, given):
    source.data = given
    result = gg_eval(repo)
    assert result.exit_code == 1
    assert result.output.startswith("Couldn't get the questions of google/simpleqa-verified: ")
    assert gg_login.runs == []


@pytest.mark.parametrize(
    "data",
    [
        made(QUESTIONS[:2]),
        made([*QUESTIONS[:2], QUESTIONS[0]]),
        made(QUESTIONS).replace(b"original_index", b"index"),
        made([*QUESTIONS[:2], ("five", *QUESTIONS[2][1:])]),
        made([*QUESTIONS[:2], QUESTIONS[2][:3]]),
        made(QUESTIONS).replace(b"True", b"yes"),
    ],
    ids=["too few", "one twice", "another column", "an index in words", "a short row", "another flag"],
)
def test_a_file_without_the_evals_questions_is_not_run(repo, gg_login, source, monkeypatch, data):
    source.data = data
    monkeypatch.setattr(simpleqa_verified, "DATA_SHA256", hashlib.sha256(data).hexdigest())
    result = gg_eval(repo)
    assert result.exit_code == 1
    assert "doesn't hold its 3 questions." in result.output
    assert gg_login.runs == []
