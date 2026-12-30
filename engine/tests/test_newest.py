"""The models that a provider, Claude Code or Codex says there are now."""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from typer.testing import CliRunner

from gg_eval import claude_codex, models, newest, own_keys, reach
from gg_eval.cli import app

KEY = "made-up-key-0123456789"
VARIABLES = {p.name: p.variable for p in models.KEY_PROVIDERS}


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch):
    for name in [*os.environ]:
        ends = ("_API_KEY", "_BASE_URL", "_CUSTOM_HEADERS", "_AUTH_TOKEN", "_OAUTH_TOKEN")
        if name.endswith(ends) or name in own_keys.GOOGLES_OTHERS:
            monkeypatch.delenv(name)
    for name in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)


class Provider:
    """Every provider at once, on this computer. `lists` has what is at each path."""

    def __init__(self) -> None:
        self.lists: dict[str, object] = {}
        self.asked: list[tuple[str, dict[str, str]]] = []
        self.status = 200
        self.location: str | None = None
        self.waits = 0.0
        """How long it takes over each byte."""


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            fake.asked.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
            self.send_response(fake.status)
            if fake.location:
                self.send_header("Location", fake.location)
            self.end_headers()
            said = json.dumps(fake.lists.get(self.path, {})).encode()
            for at in range(0, len(said), 1 if fake.waits else len(said)):
                try:
                    self.wfile.write(said[at : at + (1 if fake.waits else len(said))])
                except OSError:
                    return
                time.sleep(fake.waits)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        http.daemon_threads = True
        http.block_on_close = False
        here = f"http://127.0.0.1:{http.server_address[1]}"
        paths = {"FIREWORKS": "/fireworks/inference/v1"}
        for name in own_keys.OWN_API:
            monkeypatch.setitem(own_keys.OWN_API, name, here + paths.get(name, f"/{name.lower()}"))
        threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
        yield fake
        http.shutdown()


def lists() -> dict:
    said = CliRunner().invoke(app, ["models", "--json"])
    assert said.exit_code == 0 and KEY not in said.output, said.output
    return json.loads(said.stdout)


def when(day: int) -> str:
    return f"2026-12-{day:02}T00:00:00Z"


# Each as the provider's own reference has it, with only the fields that are read. Its path, header, list and names.
PROVIDERS = {
    "openai": (
        "/openai/models",
        "authorization",
        {
            "data": [
                {"id": "gpt-6-luna", "created": 100, "shutdown_date": None},
                {"id": "gpt-7-sol", "created": 300, "shutdown_date": None},
                {"id": "gpt-7-sol-2027-01-02", "created": 301, "shutdown_date": None},
                {"id": "gpt-5.5", "created": 200, "shutdown_date": "2027-03-01"},
                *({"id": name, "created": 400} for name in ("gpt-image-3", "gpt-realtime-2", "text-embedding-4")),
                *({"id": name, "created": 400} for name in ("gpt-7-transcribe", "tts-2", "omni-moderation-latest")),
                {"id": "not a name", "created": 1},
                {"created": 1},
                "gpt-8",
            ]
        },
        ["gpt-7-sol", "gpt-6-luna", "gpt-7-sol-2027-01-02", "gpt-5.5"],
    ),
    "anthropic": (
        "/anthropic/v1/models?limit=1000",
        "x-api-key",
        {
            "data": [
                {"id": "claude-sonnet-5-5", "created_at": when(1), "lifecycle": "deprecated"},
                {"id": "claude-haiku-5-5", "created_at": when(2), "lifecycle": "active"},
                {"id": "claude-sonnet-5-7", "created_at": when(3), "lifecycle": "active"},
            ]
        },
        ["claude-sonnet-5-7", "claude-haiku-5-5", "claude-sonnet-5-5"],
    ),
    "google": (
        "/google/v1beta/models?pageSize=1000",
        "x-goog-api-key",
        {
            "models": [
                {"name": f"models/{name}", "supportedGenerationMethods": [method]}
                for name, method in (
                    ("gemini-3.5-neon", "generateContent"),
                    ("gemini-4-neon", "generateContent"),
                    ("gemini-4-neon-001", "generateContent"),
                    ("gemma-9-30b-it", "generateContent"),
                    ("gemini-helium", "generateContent"),
                    ("gemini-4-neon-image", "generateContent"),
                    ("gemini-4-neon-preview-tts", "generateContent"),
                    ("gemini-live-1", "bidiGenerateContent"),
                    ("gemini-embedding-2", "embedContent"),
                    ("gemini-5-answers", "generateAnswer"),
                )
            ]
        },
        ["gemini-helium", "gemini-4-neon", "gemini-3.5-neon", "gemini-4-neon-001", "gemma-9-30b-it"],
    ),
    "openrouter": (
        "/openrouter/models/user",
        "authorization",
        {
            "data": [
                {"id": "a/old", "created": 1, "architecture": {"output_modalities": ["text"]}},
                {"id": "a/new:free", "created": 2, "architecture": {"output_modalities": ["text"]}},
                {"id": "a/draws", "created": 3, "architecture": {"output_modalities": ["text", "image"]}},
                {"id": "a/draws-only", "created": 3, "architecture": {"output_modalities": ["image"]}},
            ]
        },
        ["a/draws", "a/new:free", "a/old"],
    ),
    "together": (
        "/together/models",
        "authorization",
        [
            {"id": "org/Old", "created": 1, "type": "chat"},
            {"id": "org/New", "created": 2, "type": "chat"},
            {"id": "org/Draws", "created": 3, "type": "image"},
        ],
        ["org/New", "org/Old"],
    ),
    "fireworks": (
        "/fireworks/v1/accounts/fireworks/models?filter=supports_serverless%3Dtrue&pageSize=200",
        "authorization",
        {
            "models": [
                {"name": "accounts/fireworks/models/old", "createTime": when(1), "conversationConfig": {"style": "x"}},
                {"name": "accounts/fireworks/models/new", "createTime": when(2), "conversationConfig": {"style": "x"}},
                {"name": "accounts/fireworks/models/embeds", "createTime": when(3)},
            ]
        },
        ["accounts/fireworks/models/new", "accounts/fireworks/models/old"],
    ),
    "deepseek": (
        "/deepseek/models",
        "authorization",
        {"data": [{"id": "deepseek-v3.2"}, {"id": "deepseek-v4.1-flash"}, {"id": "deepseek-chat"}]},
        ["deepseek-chat", "deepseek-v4.1-flash", "deepseek-v3.2"],
    ),
}


@pytest.mark.parametrize("name", PROVIDERS)
def test_a_providers_models_are_those_that_can_chat_the_newest_first(monkeypatch, provider, name):
    path, header, listed, names = PROVIDERS[name]
    provider.lists[path] = listed
    monkeypatch.setenv(VARIABLES[name], KEY)
    assert lists() == {"keys": {name: [f"{name}/{model}" for model in names]}, "failed": [], "clis": {}}
    [(asked, headers)] = provider.asked
    assert asked == path and headers[header] == (f"Bearer {KEY}" if header == "authorization" else KEY)


def test_there_is_one_for_every_provider():
    assert set(newest.READ) == set(PROVIDERS) == set(VARIABLES)


def test_a_provider_whose_list_cant_be_read_is_said_and_the_others_are_there(monkeypatch, provider):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    provider.lists[PROVIDERS["anthropic"][0]] = PROVIDERS["anthropic"][2]
    for wrong in ({}, [], {"data": "gpt-7"}, {"data": [{"id": 3}]}, "hello"):
        provider.lists["/openai/models"] = wrong
        said = lists()
        assert list(said["keys"]) == ["anthropic"] and said["failed"] == ["openai"]
    said = CliRunner().invoke(app, ["models"])
    assert said.stdout.startswith("anthropic/claude-sonnet-5-7\n")
    assert said.stderr == "Couldn't read the list of models from openai.\n"


def test_a_key_goes_to_its_providers_own_address_alone(monkeypatch, provider):
    path, _, listed, _ = PROVIDERS["openai"]
    provider.lists[path] = listed
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    # One that can be for somewhere else, and one that can be a plan's.
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-oat01-made-up")
    assert lists() == {"keys": {}, "failed": [], "clis": {}} and provider.asked == []
    monkeypatch.delenv("OPENAI_BASE_URL")
    provider.status, provider.location = 302, "/elsewhere"
    assert lists()["failed"] == ["openai"] and [asked for asked, _ in provider.asked] == [path]


@pytest.mark.parametrize("sign_in", ["GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE", "GOOGLE_USE_ADC"])
def test_google_isnt_asked_when_runs_go_through_another_service(monkeypatch, provider, sign_in):
    path, _, listed, _ = PROVIDERS["google"]
    provider.lists[path] = listed
    monkeypatch.setenv("GOOGLE_API_KEY", KEY)
    monkeypatch.setenv(sign_in, "true")
    assert lists() == {"keys": {}, "failed": [], "clis": {}}
    assert "What is set beside GOOGLE_API_KEY changes who is asked" in reach.check("google")[1]
    assert provider.asked == []
    monkeypatch.setenv(sign_in, "false")
    assert list(lists()["keys"]) == ["google"]


# How each asks for the page after the one that ends with "the/last=", and how that one says there is one.
PAGED = {
    "openai": ("?after=", {"has_more": True, "last_id": "the/last="}),
    "anthropic": ("&after_id=", {"has_more": True, "last_id": "the/last="}),
    "google": ("&pageToken=", {"nextPageToken": "the/last="}),
    "fireworks": ("&pageToken=", {"nextPageToken": "the/last="}),
}


def in_pages(provider: Provider, name: str) -> tuple[str, str]:
    """Has the provider give its list one model to a page, and returns the addresses of the first two."""
    path, _, listed, _ = PROVIDERS[name]
    joint, more = PAGED[name]
    assert isinstance(listed, dict)
    [(field, found)] = listed.items()
    second = f"{path}{joint}the%2Flast%3D"
    provider.lists[path] = {field: found[:1], **more}
    provider.lists[second] = {field: found[1:], "has_more": False, "last_id": "x", "nextPageToken": ""}
    return path, second


@pytest.mark.parametrize("name", PAGED)
def test_a_list_is_read_to_its_last_page(monkeypatch, provider, name):
    pages = in_pages(provider, name)
    monkeypatch.setenv(VARIABLES[name], KEY)
    assert lists()["keys"] == {name: [f"{name}/{model}" for model in PROVIDERS[name][3]]}
    assert [asked for asked, _ in provider.asked] == [*pages]


def test_a_list_without_its_end_isnt_taken_for_all_there_is(monkeypatch, provider):
    _, second = in_pages(provider, "fireworks")
    monkeypatch.setenv("FIREWORKS_API_KEY", KEY)
    for wrong in ("hello", {"models": "gpt-7"}):
        provider.lists[second] = wrong
        assert lists() == {"keys": {}, "failed": ["fireworks"], "clis": {}}
    provider.lists[second] = {}
    assert list(lists()["keys"]) == ["fireworks"] and lists()["failed"] == []


def test_pages_are_read_up_to_a_number_of_models_and_for_no_longer_than_one(monkeypatch, provider):
    path, second = in_pages(provider, "fireworks")
    monkeypatch.setenv("FIREWORKS_API_KEY", KEY)
    monkeypatch.setattr(newest, "MOST_LISTED", 1)
    assert lists()["keys"] == {"fireworks": ["fireworks/accounts/fireworks/models/old"]}
    monkeypatch.setattr(newest, "MOST_LISTED", 1000)
    # One that says the same page comes next each time.
    provider.lists[second] = provider.lists[path]
    provider.asked.clear()
    assert list(lists()["keys"]) == ["fireworks"] and len(provider.asked) == 2
    allowed = []

    def slow(url, headers, seconds):
        allowed.append(seconds)
        assert len(allowed) < 5
        time.sleep(0.3)
        return 200, json.dumps({"models": [], "nextPageToken": str(len(allowed))}).encode()

    monkeypatch.setattr(reach, "get", slow)
    monkeypatch.setattr(newest, "TIMEOUT_S", 0.5)
    assert lists()["failed"] == ["fireworks"]
    assert len(allowed) == 2 and allowed[1] < 0.3


def test_a_slow_one_isnt_waited_for(monkeypatch, provider):
    path, _, listed, _ = PROVIDERS["openai"]
    provider.lists[path] = listed
    # Never still for long enough to end the wait by itself.
    provider.waits = 0.05
    monkeypatch.setattr(newest, "TIMEOUT_S", 0.5)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    start = time.monotonic()
    assert lists()["failed"] == ["openai"] and time.monotonic() - start < 5


def test_claude_code_has_its_short_names_and_codex_its_own_list(clis):
    clis.found = ["claude", "codex"]
    clis.catalog = [
        {"slug": "gpt-6-luna", "visibility": "list", "priority": 8},
        {"slug": "gpt-7-sol", "visibility": "list", "priority": 1},
        {"slug": "codex-auto-review", "visibility": "hide", "priority": 2},
        {"slug": "not a name", "visibility": "list", "priority": 3},
        {"slug": "gpt-new", "visibility": "list"},
        "gpt-8",
    ]
    claude = [f"claude-code/{name}" for name in ("sonnet", "opus", "haiku", "fable")]
    assert lists()["clis"] == {"claude": claude, "codex": ["codex/gpt-7-sol", "codex/gpt-6-luna", "codex/gpt-new"]}
    assert clis.runs == []


def test_a_codex_that_has_no_list_isnt_asked_for_it(clis, monkeypatch):
    # It would take the words for a prompt, and run it.
    asked_for = []
    told = clis.told

    def old(seen: dict) -> dict:
        asked_for.append(seen["args"])
        return {"out": "Usage: codex [OPTIONS] [PROMPT]\n"} if seen["args"][-1] == "--help" else told(seen)

    monkeypatch.setattr(clis, "told", old)
    clis.found = ["codex"]
    assert lists()["clis"] == {}
    assert [args[-3:] for args in asked_for] == [["debug", "models", "--help"]]


def test_a_codex_that_has_none_to_say_leaves_the_built_in_one(clis):
    clis.found = ["codex"]
    assert lists()["clis"] == {} and claude_codex.codex_models() is None
