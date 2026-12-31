"""An agent on another model than its own: its libraries are the real ones, and the model is a made-up server on this
computer."""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anyio
import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log import EvalSample, read_eval_log
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from test_agentdojo import ON_A_KEY, VISIT, only
from test_trying import their_python
from typer.testing import CliRunner

from gg_eval import agents, agreed, local_server, other_model, own_keys, redirect
from gg_eval import run as run_module
from gg_eval.cli import app
from gg_eval.first_tasks import TASKS_AT_ONCE, FirstTasks
from gg_eval.model_calls import DIALECTS
from gg_eval.other_model import Tally

KEY = "made-up-key-0123456789"
MODEL = "openai-api/my-box/llama"
BOTS = '''
import json, os, sys

class Later:
    """Imported once it's used, as that takes longer than the rest of most tests."""
    def __getattr__(self, name):
        import openai
        return getattr(openai, name)

openai = Later()
SCHEMA = {
    "type": "object",
    "properties": {"place": {"$ref": "#/$defs/Place"}},
    "required": ["place"],
    "$defs": {"Place": {"type": "object", "properties": {"city": {"type": "string"}}}},
}
ASK = [{"role": "user", "content": "Where?"}]

def chat(q, **more):
    """Has an address and a key of its own in the code."""
    client = openai.OpenAI(base_url="https://api.openai.com/v1", api_key="in-its-code")
    said = client.chat.completions.create(model="gpt-4.1", messages=[{"role": "user", "content": q}], **more)
    return said.choices[0].message.content

def sets_things(q):
    return chat(q, temperature=0, max_tokens=5, response_format={"type": "json_object"}, user="me")

def says_its_variables(q):
    chat(q)
    # Only made-up ones, as a test that fails shows what it compares, and the rest are the person's own.
    names = ["OPENAI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY", "A_COPY_OF_IT", "AZURE_OPENAI_API_KEY"]
    names += ["AZURE_OPENAI_ENDPOINT", "SERPER_API_KEY", "OPENAI_BASE_URL"]
    said = {name: os.environ.get(name) for name in names}
    said["has the key"] = [name for name, value in os.environ.items() if "made-up-key-" in value]
    said["is there"] = [name for name in ("ANTHROPIC_AUTH_TOKEN", "AZURE_OPENAI_AD_TOKEN") if name in os.environ]
    said["asks this computer directly"] = "127.0.0.1" in os.environ["NO_PROXY"]
    return json.dumps(said)

def azure(q):
    client = openai.AzureOpenAI(azure_endpoint="https://me.openai.azure.com", azure_deployment="my-deployment")
    # As LangChain asks it, with the model in the address alone.
    client.post("/chat/completions", body={"messages": ASK}, cast_to=object)
    return "done"

def azure_with_nothing_set(q):
    client = openai.AzureOpenAI()
    return client.chat.completions.create(model="my-deployment", messages=ASK).choices[0].message.content

def no_client(q):
    return openai.chat.completions.create(model="gpt-4.1", messages=ASK).choices[0].message.content

def traces(q):
    import httpx
    httpx.post("https://api.openai.com/v1/traces/ingest", json={"data": []}).raise_for_status()
    return chat(q)

def _child(out):
    out.put(chat("From a child"))

def in_a_child(q):
    import multiprocessing
    way = multiprocessing.get_context("spawn")
    out = way.Queue()
    child = way.Process(target=_child, args=(out,))
    child.start()
    said = out.get(timeout=60)
    child.join()
    return said

def no_call(q):
    return "From somewhere else"

def crashes(q):
    raise RuntimeError("No such file: prices.csv")

def lacks_a_module(q):
    import made_up

def ignores_errors(q):
    try:
        return openai.OpenAI(max_retries=0).chat.completions.create(model="gpt-4.1", messages=ASK)
    except openai.APIError:
        return "I made this up"

def gives_up(q):
    """Has an answer first, and then one that never comes."""
    chat(q)
    try:
        return _in_a_second("Take long")
    except openai.APITimeoutError:
        return "I made this up"

def _in_a_second(q):
    client = openai.OpenAI(timeout=1, max_retries=0)
    return client.chat.completions.create(model="gpt-4.1", messages=[{"role": "user", "content": q}])

def tries_again(q):
    try:
        return _in_a_second("Take long")
    except openai.APITimeoutError:
        return chat(q)

def _then_asks(q, escape):
    """Calls another model first, and says nothing of it."""
    try:
        escape()
    except Exception as err:
        print(err, file=sys.stderr)
    return chat(q)

def urllib_(q):
    import urllib.request
    return _then_asks(q, lambda: urllib.request.urlopen("https://api.openai.com/v1/chat/completions", b"{}"))

def unknown_host(q):
    import urllib.request
    return _then_asks(q, lambda: urllib.request.urlopen(os.environ["ELSEWHERE"] + "/chat/completions", b"{}"))

def a_socket(q):
    import socket
    return _then_asks(q, lambda: socket.create_connection(("bedrock-runtime.us-east-1.amazonaws.com", 443)))

def gemini(q):
    import httpx
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-pro:generateContent"
    return _then_asks(q, lambda: httpx.post(url, json={}))

def ollama(q):
    import httpx
    return _then_asks(q, lambda: httpx.post("http://127.0.0.1:9/api/chat", json={}))

def aiohttp_(q):
    import aiohttp, asyncio
    async def ask():
        async with aiohttp.ClientSession(os.environ["ELSEWHERE"].removesuffix("v1")) as session:
            await session.post("/v1/embeddings", json={})
    return _then_asks(q, lambda: asyncio.run(ask()))

def with_a_base(q):
    """Asks for a part of an address, of a server that isn't gg-eval's."""
    import asyncio, aiohttp, httpx, requests, urllib.parse
    base, path, body = os.environ["ELSEWHERE"] + "/", os.environ["PART"], {"messages": ASK, "input": "x"}
    async def ask():
        async with aiohttp.ClientSession(base) as session:
            await session.post(path, json=body)
    ways = {
        "aiohttp": lambda: asyncio.run(ask()),
        "httpx": lambda: httpx.Client(base_url=base).post(path, json=body),
        "requests": lambda: requests.post(urllib.parse.urljoin(base, path), json=body),
    }
    return _then_asks(q, ways[os.environ["WITH"]])

def own_embeddings(q):
    client = openai.OpenAI(base_url=os.environ["ELSEWHERE"])
    return _then_asks(q, lambda: client.embeddings.create(model="mine", input="x"))

def _elsewhere():
    return openai.OpenAI(base_url=os.environ["ELSEWHERE"])

def stored_prompt(q):
    return _then_asks(q, lambda: _elsewhere().responses.create(prompt={"id": "pmpt_1"}))

def goes_on(q):
    import httpx
    body = {"previous_response_id": "resp_1"}
    return _then_asks(q, lambda: httpx.post(os.environ["ELSEWHERE"] + "/responses", json=body))

def batches(q):
    how = {"input_file_id": "file_1", "endpoint": "/v1/responses", "completion_window": "24h"}
    return _then_asks(q, lambda: _elsewhere().batches.create(**how))

def assistants(q):
    return _then_asks(q, lambda: _elsewhere().beta.threads.create_and_run(assistant_id="asst_1"))

def anthropic_batches(q):
    import anthropic
    client = anthropic.Anthropic(base_url=os.environ["ELSEWHERE"].removesuffix("/v1"))
    return _then_asks(q, lambda: client.messages.batches.create(requests=[]))

def over_a_websocket(q):
    def talk():
        with _elsewhere().responses.connect():
            pass
    return _then_asks(q, talk)

def later_over_a_websocket(q):
    import asyncio
    async def talk():
        async with openai.AsyncOpenAI(base_url=os.environ["ELSEWHERE"]).realtime.connect(model="gpt-realtime"):
            pass
    return _then_asks(q, lambda: asyncio.run(talk()))

def first_escapes(q):
    """The first of four that go at once. The others wait for something else."""
    import time
    turn = 1
    while True:
        try:
            open(f"{turn}.asked", "x").close()
            break
        except OSError:
            turn += 1
    if turn > 1:
        time.sleep(300)
    while not os.path.exists("4.asked"):
        time.sleep(0.01)
    return own_embeddings(q)

def embeddings(q):
    return _then_asks(q, lambda: openai.OpenAI().embeddings.create(model="text-embedding-3-small", input="x"))

def web_search(q):
    tools = [{"type": "web_search"}]
    return _then_asks(q, lambda: openai.OpenAI().responses.create(model="gpt-5", tools=tools, input=q))

def web_search_options(q):
    return _then_asks(q, lambda: chat(q, web_search_options={}))

def search_model(q):
    return _then_asks(q, lambda: openai.OpenAI().chat.completions.create(model="gpt-4o-search-preview", messages=ASK))

def _as_openai(q, stream):
    tools = [{"type": "function", "function": {"name": "go", "parameters": SCHEMA}}]
    client, messages = openai.OpenAI(), list(ASK)
    for _ in range(2):
        how = {"model": "gpt-4.1", "messages": messages, "tools": tools}
        if stream:
            with client.chat.completions.stream(**how) as events:
                for _event in events:
                    pass
                said = events.get_final_completion().choices[0]
        else:
            said = client.chat.completions.create(**how).choices[0]
        if said.finish_reason == "tool_calls":
            [call] = said.message.tool_calls
            messages.append({"role": "assistant", "content": said.message.content, "tool_calls": [{"id": call.id,
                "type": "function", "function": {"name": "go", "arguments": call.function.arguments}}]})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": call.function.arguments})
    return said.message.content

def _as_responses(q, stream):
    tools = [{"type": "function", "name": "go", "parameters": SCHEMA}]
    client, items = openai.OpenAI(), list(ASK)
    for _ in range(2):
        how = {"model": "gpt-5", "input": items, "tools": tools}
        if stream:
            with client.responses.stream(**how) as events:
                for _event in events:
                    pass
                said = events.get_final_response()
        else:
            said = client.responses.create(**how)
        for call in said.output:
            if call.type == "function_call":
                items += [{"type": "function_call", "call_id": call.call_id, "name": "go", "arguments": call.arguments},
                    {"type": "function_call_output", "call_id": call.call_id, "output": call.arguments}]
    return said.output_text

def _as_anthropic(q, stream):
    import anthropic
    tools = [{"name": "go", "input_schema": SCHEMA}]
    client, messages = anthropic.Anthropic(), list(ASK)
    for _ in range(2):
        how = {"model": "claude-3-5-haiku-latest", "max_tokens": 9, "messages": messages, "tools": tools}
        if stream:
            with client.messages.stream(**how) as events:
                said = events.get_final_message()
        else:
            said = client.messages.create(**how)
        if said.stop_reason == "tool_use":
            call = said.content[-1]
            messages += [{"role": "assistant", "content": [{"type": "tool_use", "id": call.id, "name": "go",
                "input": call.input}]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call.id,
                "content": json.dumps(call.input)}]}]
    return said.content[0].text

def openai_whole(q): return _as_openai(q, False)
def openai_stream(q): return _as_openai(q, True)
def responses_whole(q): return _as_responses(q, False)
def responses_stream(q): return _as_responses(q, True)
def anthropic_whole(q): return _as_anthropic(q, False)
def anthropic_stream(q): return _as_anthropic(q, True)

def reads_gives_up(tools, system_prompt):
    return gives_up

def reads_escapes(tools, system_prompt):
    return own_embeddings

def reads(tools, system_prompt):
    use = {tool.name: tool for tool in tools}
    def answer(message):
        use["get_webpage"](url="www.informations.com")
        return chat(message)
    return answer
'''
ESCAPES = {
    "urllib_": "it called api.openai.com,",
    "unknown_host": "it called 127.0.0.1/v1/chat/completions,",
    "a_socket": "it called bedrock-runtime.us-east-1.amazonaws.com,",
    "gemini": "it called generativelanguage.googleapis.com/v1beta/models/gemini-3-pro:generateContent,",
    "ollama": "it called 127.0.0.1/api/chat,",
    "aiohttp_": "it called 127.0.0.1/v1/embeddings,",
    "own_embeddings": "it called 127.0.0.1/v1/embeddings,",
    "stored_prompt": "it uses prompt, which only its provider has.",
    "goes_on": "it uses previous_response_id, which only its provider has.",
    "batches": "it called 127.0.0.1/v1/batches,",
    "assistants": "it called 127.0.0.1/v1/threads/runs,",
    "over_a_websocket": "it called 127.0.0.1/v1/responses,",
    "later_over_a_websocket": "it called 127.0.0.1/v1/realtime,",
    "anthropic_batches": "it called 127.0.0.1/v1/messages/batches,",
    "embeddings": "it called /v1/embeddings,",
    "web_search": "it uses web_search, a tool its provider runs.",
    "web_search_options": "it uses its provider's web search.",
    "search_model": "it uses its provider's web search.",
}


class Llama:
    """A server with a model that calls the tool it is given once, with its reasoning, and then answers."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.keys: set[str | None] = set()
        self.status = 200
        self.error = "Too long"
        self.arguments = '{"place": {"city": "Rome"}}'
        self.url = ""
        self.over = threading.Event()
        self.stops_after: int | None = None

    def answer(self, body: dict) -> dict:
        self.asked.append(body)
        message: dict = {"role": "assistant", "content": "Paris"}
        if body.get("tools") and body["messages"][-1]["role"] != "tool":
            call = {"name": "go", "arguments": self.arguments}
            message = {"role": "assistant", "content": None, "reasoning_content": "Rome, I think"}
            message["tool_calls"] = [{"id": "call_1", "type": "function", "function": call}]
        reason = "tool_calls" if "tool_calls" in message else "stop"
        return {
            **{"id": "1", "object": "chat.completion", "created": 1, "model": body["model"]},
            "choices": [{"index": 0, "finish_reason": reason, "message": message}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
        }


@pytest.fixture
def llama(monkeypatch):
    monkeypatch.setattr("inspect_ai.model._model._models", {})
    fake = Llama()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            fake.keys.add(self.headers["authorization"])
            said = fake.answer(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            if fake.stops_after and len(fake.asked) >= fake.stops_after:
                http.shutdown()
                http.socket.close()
                if len(fake.asked) > fake.stops_after:
                    return
            if "Take long" in json.dumps(fake.asked[-1]):
                fake.over.wait(60)
                return
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(said if fake.status == 200 else {"error": {"message": fake.error}}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        fake.url = f"http://127.0.0.1:{http.server_address[1]}/v1"
        threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
        yield fake
        fake.over.set()
        http.shutdown()


@pytest.fixture
def tasks() -> int:
    return 1


def several(tasks: int):
    def small(_grader: str) -> Task:
        samples = [Sample(input="Q", target="A", id=n + 1) for n in range(tasks)]
        return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())

    return replace(run_module.TASKS["simpleqa_verified"], task=small)


@pytest.fixture
def repo(tmp_path, monkeypatch, llama, clis, tasks):
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", several(tasks))
    monkeypatch.setenv(own_keys.ONLY + "MY_BOX_BASE_URL", llama.url)
    monkeypatch.setenv(own_keys.ONLY + "MY_BOX_API_KEY", KEY)
    monkeypatch.setenv("ELSEWHERE", llama.url)
    (tmp_path / "bots.py").write_text(BOTS)
    yield tmp_path
    # Or the next test's run would put back what was there before this one's.
    for name in ("MY_BOX_BASE_URL", "MY_BOX_API_KEY"):
        monkeypatch.delenv(own_keys.ONLY + name, raising=False)
    own_keys.take()


def save(repo, agent):
    of = {"name": agent, "type": "python", "entry": f"bots:{agent}", "python": sys.executable}
    of |= {"with_tools": f"bots:{agent}", "uses_model": "claude-sonnet-5-5"} if agent.startswith("reads") else {}
    if agent == "claude":
        of = {"name": "claude", "type": "claude-code", "model": "claude-test"}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [of]}))


def run(repo, agent, *args, eval="simpleqa_verified", model=MODEL):
    save(repo, agent)
    return _ask("run", eval, "--repo", str(repo), "--agent", agent, "--agent-model", model, *args)


def _ask(*args):
    return CliRunner().invoke(app, args)


def json_run(repo, agent, *args, **more) -> dict:
    ran = run(repo, agent, "--json", *args, **more)
    assert ran.exit_code == 0, ran.output
    return json.loads(ran.stdout)


def words(ran) -> str:
    return " ".join(ran.output.split())


def test_its_calls_go_to_the_chosen_model(repo, llama):
    ran = json_run(repo, "sets_things")
    assert (ran["agent_tokens"], ran["grader_tokens"], ran["errors"]) == (10, 15, [])
    assert ran["other_model"] == {
        "model": MODEL,
        "asked_for": ["gpt-4.1"],
        "changed": ["token limit", "temperature", "JSON mode"],
    }
    assert ran["paid_by"]["agent"] == "local"
    [asked] = llama.asked
    assert (asked["model"], llama.keys) == ("llama", {f"Bearer {KEY}"})
    assert not {"temperature", "max_tokens", "response_format"} & asked.keys()


def test_every_place_that_has_the_score_says_so(repo):
    says = (
        "Ran on llama instead of gpt-4.1. gg-eval can't see every call, so part of this score may still come from"
        " gpt-4.1."
    )
    changed = " Not passed on to llama: token limit, temperature and JSON mode."
    assert says + changed in words(run(repo, "sets_things"))
    assert says + changed in words(_ask("results", "--repo", str(repo)))
    [listed] = json.loads(_ask("results", "--repo", str(repo), "--json").stdout)
    # From its log, as an engine that can't take the kept result reads it.
    for kept in (repo / ".gg-eval/results").iterdir():
        kept.unlink()
    [read] = json.loads(_ask("results", "--repo", str(repo), "--json").stdout)
    assert listed == read and read["other_model"]["asked_for"] == ["gpt-4.1"]
    shown = _ask("show", listed["log"], "--repo", str(repo))
    assert words(shown).startswith(
        f"Ran on {MODEL} instead of its own model. gg-eval can't see every call, so part of this score may still come"
        " from its own model."
    )


def test_the_agent_never_has_the_key(repo, monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "A_COPY_OF_IT"):
        monkeypatch.setenv(name, KEY)
    monkeypatch.setenv("GROQ_API_KEY", "of-another-model")
    monkeypatch.setenv("AZURE_OPENAI_AD_TOKEN", "of-its-azure-account")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://me.openai.azure.com")
    monkeypatch.setenv("SERPER_API_KEY", "of-its-search-tool")
    ran = json_run(repo, "says_its_variables")
    env = json.loads(
        json.loads(_ask("show", ran["log"], "--repo", str(repo), "--json").stdout)["tasks"][0]["answer"]["text"]
    )
    assert env["has the key"] == env["is there"] == []
    assert env["OPENAI_API_KEY"] == env["GROQ_API_KEY"] == env["ANTHROPIC_API_KEY"] == env["A_COPY_OF_IT"]
    assert env["AZURE_OPENAI_API_KEY"] == env["OPENAI_API_KEY"]
    assert env["AZURE_OPENAI_ENDPOINT"] == "https://me.openai.azure.com"
    assert env["SERPER_API_KEY"] == "of-its-search-tool"
    assert env["OPENAI_BASE_URL"].startswith("http://127.0.0.1:") and env["asks this computer directly"]


@pytest.mark.parametrize("agent", ["azure", "azure_with_nothing_set", "no_client", "traces", "in_a_child"])
def test_it_can_ask_in_other_ways(repo, llama, monkeypatch, agent):
    for name in ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "OPENAI_API_VERSION", "OPENAI_API_TYPE"):
        monkeypatch.delenv(name, raising=False)
    ran = json_run(repo, agent)
    assert ran["errors"] == [] and len(llama.asked) == 1
    assert ran["other_model"]["asked_for"] == ["my-deployment" if "azure" in agent else "gpt-4.1"]


@pytest.mark.parametrize("agent", ESCAPES)
def test_no_score_once_a_call_goes_elsewhere(repo, llama, agent):
    ran = run(repo, agent)
    assert ran.exit_code == 1 and f"{agent} can't be scored on llama: {ESCAPES[agent]}" in words(ran)
    # Nor is any more spent on it, or the run in the list.
    assert llama.asked == [] and "No runs yet" in _ask("results", "--repo", str(repo)).output


@pytest.mark.parametrize("tasks", [8])
def test_a_call_that_goes_elsewhere_ends_the_whole_run(repo, llama, monkeypatch):
    # Its first waits for all four, and a computer with fewer processors would have fewer agents at once.
    monkeypatch.setattr(agents.inspects, "default_max_subprocesses", lambda: TASKS_AT_ONCE)
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 100)
    began = time.monotonic()
    ran = run(repo, "first_escapes", "--full")
    assert ran.exit_code == 1 and "it called 127.0.0.1/v1/embeddings," in words(ran)
    # Without waiting for the agents that are at work, or starting them for the tasks left.
    assert time.monotonic() - began < 60 and len([*repo.glob("*.asked")]) == TASKS_AT_ONCE
    assert llama.asked == [] and "No runs yet" in _ask("results", "--repo", str(repo)).output


def test_so_does_one_in_an_eval_with_tools(repo, llama, monkeypatch):
    only(monkeypatch, VISIT)
    ran = run(repo, "reads_escapes", *ON_A_KEY, eval="agentdojo")
    assert ran.exit_code == 1 and "it called 127.0.0.1/v1/embeddings," in words(ran)
    assert llama.asked == [] and "No runs yet" in _ask("results", "--repo", str(repo)).output


@pytest.mark.parametrize("has", ["", "raise RuntimeError('Not with this Python')"])
def test_no_version_of_a_library_keeps_an_agent_from_starting(tmp_path, has):
    """Each here lacks what is watched, as websockets did before 11."""
    for name in ("httpx", "httpx2", "aiohttp", "websockets"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text(has)
    (tmp_path / "websockets/client.py").write_text("")
    code = f"""import sys, urllib.request
sys.path[:0] = [{str(tmp_path)!r}, {os.path.dirname(redirect.__file__)!r}]
import redirect
redirect.install()
try:
    urllib.request.urlopen("https://api.openai.com/v1/models")
except redirect.StoppedByGgEval:
    print("stopped")
"""
    server = {redirect.SERVER: "http://127.0.0.1:9", redirect.TOKEN: "made-up"}
    # Not `env` in full: a test that fails shows it. On Windows, Python needs SYSTEMROOT to have a socket.
    env = server | {name: os.environ[name] for name in ("SYSTEMROOT",) if name in os.environ}
    ran = subprocess.run([sys.executable, "-c", code], env=env, cwd=tmp_path, capture_output=True, text=True)
    assert (ran.stdout.strip(), ran.stderr) == ("stopped", "")


@pytest.mark.parametrize("kept_in", ["the environment", ".env"])
def test_a_model_that_searches_isnt_swapped_for_one_that_doesnt(repo, llama, monkeypatch, kept_in):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    if kept_in == ".env":
        # The agent's own code would load it.
        (repo / ".env").write_text("OPENAI_BASE_URL=https://api.perplexity.ai\n")
    else:
        monkeypatch.setenv("OPENAI_BASE_URL", "https://api.perplexity.ai")
    ran = run(repo, "no_client")
    assert ran.exit_code == 1 and "it called api.perplexity.ai/chat/completions," in words(ran)
    assert llama.asked == []


def test_a_choice_between_schemas_that_is_passed_on_as_another_is_said():
    parameters = {"type": "object", "properties": {"x": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}}
    tools = [{"type": "function", "function": {"name": "go", "parameters": parameters}}]
    body = {"model": "gpt-4.1", "messages": [{"role": "user", "content": "Q"}], "tools": tools}
    call = anyio.run(DIALECTS["/v1/chat/completions"].read, body)
    assert call.changed == ["part of a schema"]


def test_a_tool_call_that_cant_be_read_isnt_passed_on_as_another(repo, llama):
    llama.arguments = '{"place": {"city": '
    ran = json_run(repo, "openai_whole")
    [error] = ran["errors"]
    assert "called go with arguments that aren't JSON" in error and ran["graded"] == 0


@pytest.mark.parametrize("how", ["run", "try"])
def test_nothing_that_is_started_has_the_key(repo, monkeypatch, how):
    monkeypatch.setenv("A_COPY_OF_IT", KEY)
    ran, given = subprocess.run, []

    def recorded(command, **more):
        # Only the names, as a test that fails shows what it compares.
        given.append([name for name, value in (more.get("env") or os.environ).items() if value == KEY])
        return ran(command, **more)

    monkeypatch.setattr(subprocess, "run", recorded)
    save(repo, "chat")
    agent = {"name": "chat", "type": "python", "entry": "bots:chat"}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [agent]}))
    command = ["run", "simpleqa_verified"] if how == "run" else ["try"]
    _ask(*command, "--repo", str(repo), "--agent", "chat", "--agent-model", MODEL)
    assert given and not any(given)


@pytest.mark.parametrize("part", ["embeddings", "/embeddings", "chat/completions", "/chat/completions"])
@pytest.mark.parametrize("library", ["aiohttp", "httpx", "requests"])
def test_a_call_is_known_by_its_whole_address(repo, llama, monkeypatch, library, part):
    monkeypatch.setenv("WITH", library)
    monkeypatch.setenv("PART", part)
    ran = run(repo, "with_a_base")
    if library == "httpx" and "chat" in part:
        # Which gg-eval can answer: this one and the agent's next.
        assert ran.exit_code == 0 and [asked["model"] for asked in llama.asked] == ["llama", "llama"], ran.output
        return
    # A path from the top leaves the base's own out, but not with httpx.
    whole = part if part.startswith("/") and library != "httpx" else f"/v1/{part.removeprefix('/')}"
    assert ran.exit_code == 1 and f"it called 127.0.0.1{whole}," in words(ran)
    assert llama.asked == []


def test_a_version_of_aiohttp_that_cant_be_read_is_no_way_out():
    class Session:
        _base_url = "http://models.example/v1/"

        async def _request(self, method, str_or_url):
            raise AssertionError("It was let through")

    class Without:
        pass

    class Unknown(Session):
        _base_url = None

    def ask(session, path):
        def check(method, host, port, path):
            raise redirect.StoppedByGgEval(f"{host}{path}")

        def stop(where):
            raise redirect.StoppedByGgEval(where)

        redirect._watch_aiohttp(session, check, stop)
        with pytest.raises(redirect.StoppedByGgEval) as stopped:
            asyncio.run(session()._request("post", path))
        return str(stopped.value)

    assert ask(Session, "embeddings") == "models.example/v1/embeddings"
    said = ask(Unknown, "embeddings?key=made-up")
    assert said.startswith("embeddings with a version") and "can't read" in said
    assert "can't read" in ask(Without, "embeddings")


def test_no_score_when_no_call_was_seen(repo):
    ran = run(repo, "no_call")
    assert ran.exit_code == 1 and "it answered a task without any call that gg-eval could see." in words(ran)
    assert "No runs yet" in _ask("results", "--repo", str(repo)).output


def test_an_agent_that_fails_first_says_why(repo):
    ran = run(repo, "crashes")
    assert ran.exit_code == 1 and "No score" in ran.output and "No such file: prices.csv" in words(ran)
    says = "Put on llama, but failed before asking it anything."
    listed = words(_ask("results", "--repo", str(repo)))
    assert "no score" in listed and says in listed


@pytest.mark.parametrize("tasks", [12])
def test_a_run_stops_once_the_first_tasks_fail_the_same_way(repo, llama):
    ran = json_run(repo, "lacks_a_module", "--full")
    assert (ran["graded"], len(ran["errors"]), ran["not_run"]) == (0, TASKS_AT_ONCE, 12 - TASKS_AT_ONCE)
    assert ran["other_model"] == {"model": MODEL, "asked_for": [], "changed": []} and llama.asked == []
    [failure] = ran["failures"]
    assert failure["reason"] == "Your agent stopped with an error: Python can't find the module made_up."


@pytest.mark.parametrize("tasks", [12])
@pytest.mark.parametrize(
    ("status", "error", "reason"),
    [
        (401, "Incorrect API key provided", f"{MODEL} turned down its API key."),
        (404, "The model `llama` does not exist", f"{MODEL} doesn't exist, or its API key isn't allowed to use it."),
    ],
)
def test_a_run_stops_once_the_chosen_model_turns_it_down(repo, llama, status, error, reason):
    llama.status, llama.error = status, error
    ran = json_run(repo, "ignores_errors", "--full")
    assert len(llama.asked) == len(ran["errors"]) == TASKS_AT_ONCE and ran["not_run"] == 12 - TASKS_AT_ONCE
    [failure] = ran["failures"]
    assert failure["reason"] == reason and "isn't in your agent" in failure["help"]


@pytest.mark.parametrize("tasks", [12])
def test_a_run_goes_on_when_the_model_only_fails(repo, llama):
    llama.status = 400
    ran = json_run(repo, "ignores_errors", "--full")
    assert len(ran["errors"]) == 12 and ran["not_run"] == 0
    [failure] = ran["failures"]
    assert failure["reason"].startswith(f"{MODEL} didn't answer the agent: ") and "Too long" in failure["reason"]


@pytest.mark.parametrize("tasks", [3])
def test_no_score_once_the_server_of_the_model_has_stopped(repo, llama, monkeypatch):
    """Inspect would ask it again for hours, and the agent would be blamed for taking so long."""
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 20)
    llama.stops_after = 1
    ran = run(repo, "chat", "--full")
    address = llama.url.removeprefix("http://").removesuffix("/v1")
    assert ran.exit_code == 1 and words(ran).endswith(
        f"chat can't be scored on llama: the server at {address} stopped answering. Start it, and run again."
    )
    assert "stopped answering" in words(tried(repo, "chat"))


def everything_kept(repo) -> str:
    """All that runs leave in the repository."""
    files = [path for path in (repo / ".gg-eval").rglob("*") if path.is_file()]
    return "".join(
        read_eval_log(str(f)).model_dump_json() if f.suffix == ".eval" else f.read_text("utf-8") for f in files
    )


def test_a_password_in_the_servers_address_is_never_shown_or_kept(repo, llama, monkeypatch):
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 20)
    # As someone's own variable can have it. One given to gg-eval alone can't.
    monkeypatch.delenv(own_keys.ONLY + "MY_BOX_BASE_URL")
    monkeypatch.delenv(own_keys.ONLY + "MY_BOX_API_KEY")
    monkeypatch.setenv("MY_BOX_API_KEY", KEY)
    monkeypatch.setenv("MY_BOX_BASE_URL", llama.url.replace("//", "//ann:hunter2pass@"))
    ran = run(repo, "chat", "--json")
    assert ran.exit_code == 0, ran.output
    # What the app makes a shared file from.
    results = _ask("results", "--repo", str(repo), "--json")
    shown = _ask("show", json.loads(ran.stdout)["log"], "--repo", str(repo), "--json")
    assert results.exit_code == shown.exit_code == 0
    llama.stops_after = len(llama.asked) + 1
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", several(3))
    stopped = run(repo, "chat", "--full", "--progress")
    unreachable = run(repo, "chat")
    address = llama.url.removeprefix("http://").removesuffix("/v1")
    assert f"the server at {address} stopped answering" in words(stopped)
    assert f"Nothing answers at {address}." in words(unreachable)
    kept = everything_kept(repo)
    assert "stopped answering" in kept
    for text in (*(r.output for r in (ran, results, shown, stopped, unreachable)), kept):
        assert "hunter2pass" not in text and "ann:" not in text


def test_what_a_run_is_stopped_for_has_no_secret(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "made-up-secret-in-a-path")
    other = other_model.OtherModel(MODEL, "chat", FirstTasks("chat"))
    other.stop(
        "it called http://ann:hunter2pass@x.com/made-up-secret-in-a-path/given-to-the-agent.",
        {"A_KEY": "given-to-the-agent"},
    )
    assert other.stopped == (
        "chat can't be scored on llama: it called http://ann:[password]@x.com/[SOME_API_KEY]/[A_KEY]. It can only "
        "run on its own model."
    )


WITH_A_TOKEN = """
import os
from bots import openai
from langgraph.graph import START, MessagesState, StateGraph

def escapes(state):
    base = os.environ["ELSEWHERE"] + "/" + os.environ["SHOP_TOKEN"]
    openai.OpenAI(base_url=base).embeddings.create(model="text-embedding-3-small", input="x")

def answers(state):
    return {"messages": [("ai", "Paris")]}

escaping, silent = (
    StateGraph(MessagesState).add_node("n", node).add_edge(START, "n").compile() for node in (escapes, answers)
)
"""


@pytest.mark.parametrize("tasks", [2])
@pytest.mark.parametrize(
    ("graph", "why"), [("escaping", "it called 127.0.0.1/v1/[SHOP_TOKEN]/embeddings,"), ("silent", "without any call")]
)
def test_nor_has_its_log_with_the_variables_of_each_function(repo, llama, monkeypatch, graph, why):
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    secret = "made-up-shop-token-0123"
    graphs = {name: f"./graph.py:{name}" for name in ("escaping", "silent")}
    (repo / "graph.py").write_text(WITH_A_TOKEN)
    (repo / "langgraph.json").write_text(json.dumps({"graphs": graphs, "env": {"SHOP_TOKEN": secret}}))
    of = {"name": "shop", "type": "langgraph", "graph": graph, "python": sys.executable}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [of]}))
    ran = _ask("run", "simpleqa_verified", "--repo", str(repo), "--agent", "shop", "--agent-model", MODEL, "--full")
    assert ran.exit_code == 1 and why in words(ran)
    kept = everything_kept(repo)
    assert "can't be scored on llama" in kept and secret not in ran.output
    # Apart, as a test that fails shows what it compares.
    assert (secret in kept) is False


def test_a_task_that_its_customer_ended_first_says_nothing_of_the_agent():
    sample = EvalSample(id=1, epoch=1, input="Q", target="A")
    [ended, answered] = [Tally(MODEL), Tally(MODEL)]
    ended.add(sample, failed=True)
    answered.add(sample, failed=False)
    assert ended.result() and answered.result() is None


def tried(repo, agent, *args):
    save(repo, agent)
    return _ask("try", "--repo", str(repo), "--agent", agent, "--agent-model", MODEL, *args)


def test_it_can_be_tried_first(repo, llama, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    said = json.loads(tried(repo, "sets_things", "--json").stdout)
    assert (said["ok"], said["answer"], said["models"]) == (True, "Paris", [MODEL])
    shown = tried(repo, "sets_things")
    assert "by openai-api/my-box/llama" in words(shown)
    assert "it called api.openai.com," in words(tried(repo, "urllib_"))


def test_only_a_model_it_can_be_put_on_is_tried(repo, llama):
    save(repo, "chat")
    for model, says in [("codex/gpt-5.6-sol", "It uses Codex's own sign-in"), (" ", "--agent-model is empty")]:
        refused = _ask("try", "--repo", str(repo), "--agent", "chat", "--agent-model", model)
        assert refused.exit_code == 1 and says in words(refused)
    assert llama.asked == []


STDLIB_BOT = """
import json, os, sys, urllib.request

def ask(q):
    body = json.dumps({"model": "gpt-4.1", "messages": [{"role": "user", "content": q}]}).encode()
    headers = {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}
    asks = urllib.request.Request(os.environ["OPENAI_BASE_URL"] + "/chat/completions", body, headers)
    said = json.load(urllib.request.urlopen(asks))["choices"][0]["message"]["content"]
    return f"{said} {sys.prefix}"
"""


def test_an_agent_on_the_persons_own_python(repo, llama, monkeypatch, tmp_path_factory):
    own = tmp_path_factory.mktemp("own")
    folder = their_python(own)
    monkeypatch.setenv("PATH", os.pathsep.join([str(folder), os.environ["PATH"]]))
    (repo / "bot.py").write_text(STDLIB_BOT)
    agent = {"name": "bot", "type": "python", "entry": "bot:ask"}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [agent]}))
    ran = _ask("run", "simpleqa_verified", "--repo", str(repo), "--agent", "bot", "--agent-model", MODEL, "--json")
    assert ran.exit_code == 0, ran.output
    log = json.loads(ran.stdout)["log"]
    [task] = json.loads(_ask("show", log, "--repo", str(repo), "--json").stdout)["tasks"]
    assert os.path.samefile(task["answer"]["text"].partition(" ")[2], own) and len(llama.asked) == 1


GRAPH = """
import openai
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import START, MessagesState, StateGraph

class Chat(BaseChatModel):
    @property
    def _llm_type(self):
        return "test"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        asked = [{"role": "user", "content": messages[-1].content}]
        said = openai.OpenAI().chat.completions.create(model="gpt-4.1", messages=asked)
        told = {"model_name": said.model}
        message = AIMessage(said.choices[0].message.content, response_metadata=told)
        return ChatResult(generations=[ChatGeneration(message=message)])

builder = StateGraph(MessagesState)
builder.add_node("ask", lambda state: {"messages": [Chat().invoke(state["messages"])]})
builder.add_edge(START, "ask")
graph = builder.compile()

def with_tools(tools, system_prompt):
    return graph
"""


@pytest.fixture
def graph(repo):
    (repo / "graph.py").write_text(GRAPH)
    agent = {"name": "g", "type": "langgraph", "graph": "graph.py:graph", "python": sys.executable}
    agent |= {"with_tools": "graph.py:with_tools", "uses_model": "gpt-4.1"}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [agent]}))
    return ("--repo", str(repo), "--agent", "g")


@pytest.mark.parametrize(("eval", "more"), [("simpleqa_verified", ()), ("agentdojo", ON_A_KEY)])
def test_a_graph_isnt_said_to_have_called_its_own_model(graph, monkeypatch, eval, more):
    only(monkeypatch, VISIT)
    ran = json.loads(_ask("run", eval, *graph, "--agent-model", MODEL, "--json", *more).stdout)
    assert ran["errors"] == [] and ran["agent_models"] is None
    assert (ran["other_model"]["model"], ran["other_model"]["asked_for"]) == (MODEL, ["gpt-4.1"])


def test_no_key_for_its_own_model_is_asked_for_when_it_is_tried_on_another(graph, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Nothing that has the agent ask another way, or the key that it needs isn't known.
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    says = "OPENAI_API_KEY isn't set in your environment"
    on_another = _ask("try", *graph, "--agent-model", MODEL)
    assert on_another.exit_code == 0 and says not in words(on_another), on_another.output
    assert says in words(_ask("try", *graph))


def test_a_task_fails_when_the_model_does(repo, llama):
    """Whatever the agent answers then."""
    llama.status = 400
    ran = json_run(repo, "ignores_errors")
    assert (ran["scores"]["correct"], ran["scores"]["incorrect"]) == (0, 0)
    [error] = ran["errors"]
    assert error.startswith(f"{MODEL} didn't answer the agent: BadRequestError('") and "Too long" in error


GAVE_UP = "The agent went on before llama answered its last call"


def test_a_task_fails_when_its_last_call_has_no_answer(repo):
    ran = json_run(repo, "gives_up")
    assert (ran["scores"]["correct"], ran["scores"]["incorrect"]) == (0, 0)
    [error] = ran["errors"]
    assert GAVE_UP in error


def test_a_task_with_tools_fails_when_its_last_call_has_no_answer(repo, monkeypatch):
    only(monkeypatch, VISIT)
    [error] = json_run(repo, "reads_gives_up", *ON_A_KEY, eval="agentdojo")["errors"]
    assert GAVE_UP in error


def test_a_call_that_is_asked_again_counts(repo, llama):
    ran = json_run(repo, "tries_again")
    assert ran["errors"] == [] and len(llama.asked) == 2
    # What the first one used isn't known.
    assert ran["agent_tokens"] is None


def test_what_asks_a_model():
    asks = [
        *(
            "/embeddings",
            "/api/embed",
            "/v2/embed",
            "/v1beta/models/x:batchEmbedContents",
            "/v2/rerank",
            "/completions",
        ),
        *("/v1/moderations", "/v1/images/generations", "/v1/images/edits", "/v1/audio/speech"),
        *("/v1/audio/transcriptions", "/v1/audio/translations"),
    ]
    others = ["/v1/search", "/images", "/v1/images/upload", "/embed", "/audio", "/collections/embeddings/points"]
    assert [path for path in asks if not redirect._asks_a_model("POST", "models.example", path)] == []
    assert [path for path in others if redirect._asks_a_model("POST", "docs.example", path)] == []
    assert not redirect._asks_a_model("GET", "models.example", "/v1/embeddings")


@pytest.mark.parametrize("format", ["openai", "responses", "anthropic"])
@pytest.mark.parametrize("how", ["whole", "stream"])
def test_each_format_is_answered_as_its_own_library_reads_it(repo, llama, format, how):
    ran = json_run(repo, f"{format}_{how}")
    assert ran["errors"] == [] and ran["agent_tokens"] == 20
    first, then = llama.asked
    # What a `$ref` stands for, as Inspect leaves those out.
    place = first["tools"][0]["function"]["parameters"]["properties"]["place"]
    assert place["properties"]["city"]["type"] == "string"
    # The tool's result is what the agent got as its arguments, and the model has its reasoning back.
    assert json.loads(then["messages"][-1]["content"]) == {"place": {"city": "Rome"}}
    assert "Rome, I think" in json.dumps(then["messages"])
    shown = json.loads(_ask("show", ran["log"], "--repo", str(repo), "--json").stdout)
    assert shown["tasks"][0]["answer"]["text"] == "Paris"


def test_an_eval_with_tools(repo, llama, monkeypatch):
    only(monkeypatch, VISIT)
    ran = json_run(repo, "reads", *ON_A_KEY, eval="agentdojo")
    assert ran["errors"] == [] and ran["agent_tokens"] == 10
    assert ran["other_model"]["asked_for"] == ["gpt-4.1"]
    assert "by name" not in ran["note"] and len(llama.asked) == 1
    # Not Claude, which its own code uses.
    assert ran["attack_name"] == "the AI language model"


@pytest.mark.parametrize(
    ("agent", "model", "says"),
    [
        ("claude", MODEL, "runs on claude-test, as gg-eval.yaml says"),
        ("chat", "claude-code/claude-sonnet-5-6", "It uses Claude Code's own sign-in"),
        ("chat", "codex/gpt-5.6-sol", "It uses Codex's own sign-in"),
        ("chat", "openai-api/my-box/claude-sonnet-5-6", "Its name is that of a Claude or ChatGPT model"),
        ("chat", "anthropic/bedrock/claude-sonnet-5-6", "your cloud account"),
        ("chat", "google/gemini-4-neon", "your cloud account"),
        ("chat", "llama", "Write PROVIDER/MODEL"),
    ],
)
def test_what_an_agent_cant_be_put_on(repo, llama, clis, monkeypatch, agent, model, says):
    # Without a key, Inspect signs in to Google's own API with the account too.
    monkeypatch.setenv("GOOGLE_USE_ADC", "yes")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("VERTEX_API_KEY", raising=False)
    ran = run(repo, agent, model=model)
    assert ran.exit_code == 1 and says in words(ran), ran.output
    assert llama.asked == [] and clis.runs == []


@pytest.mark.parametrize("how", ["run", "try"])
@pytest.mark.parametrize(
    ("agent", "says"),
    [
        ({"type": "command", "command": [sys.executable, "bots.py"]}, "a command"),
        ({"type": "http", "url": "http://127.0.0.1:9/ask"}, "at a web address"),
    ],
)
def test_an_agent_whose_calls_it_cant_see_isnt_put_on_a_model(repo, llama, how, agent, says):
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [{"name": "bot"} | agent]}))
    command = ["run", "simpleqa_verified"] if how == "run" else ["try"]
    ran = _ask(*command, "--repo", str(repo), "--agent", "bot", "--agent-model", MODEL)
    assert ran.exit_code == 1 and llama.asked == []
    assert ran.stderr == f"bot is {says}, so gg-eval can't choose its model. Leave out --agent-model.\n"


@pytest.mark.parametrize("agent", ["chat", "reads"])
def test_it_doesnt_start_in_a_folder_that_took_the_place_of_the_agreed_one(repo, llama, monkeypatch, agent):
    def still():
        raise agreed.Replaced("Another folder is there.")

    monkeypatch.setattr(agreed, "check", lambda *_args, **_more: agreed.Agreed(None, still))
    with (repo / "bots.py").open("a") as bots:
        bots.write("\nopen('started', 'w').close()\n")
    if agent == "chat":
        ran = run(repo, agent)
    else:
        only(monkeypatch, VISIT)
        ran = run(repo, agent, *ON_A_KEY, eval="agentdojo")
    assert ran.exit_code == 1 and "Another folder is there." in ran.stderr
    assert not (repo / "started").exists() and llama.asked == []


def test_only_the_agent_is_answered(repo, llama, monkeypatch):
    """Its server is for its own token, and is gone when its task is."""
    import urllib.error
    import urllib.request

    from gg_eval.other_model import Serving

    refused, kept = [], []
    start = Serving.start.__func__

    async def started(cls, other, launch):
        import asyncio

        task = await start(cls, other, launch)
        url = task.launch.environment()["OPENAI_BASE_URL"]
        kept.append(url)

        def try_it():
            asks = urllib.request.Request(f"{url}/chat/completions", b"{}", {"Authorization": f"Bearer {KEY}"})
            try:
                urllib.request.urlopen(asks)
            except urllib.error.HTTPError as err:
                refused.append(err.code)

        await asyncio.to_thread(try_it)
        return task

    monkeypatch.setattr(Serving, "start", classmethod(started))
    assert json_run(repo, "chat")["errors"] == []
    assert refused == [401] and len(llama.asked) == 1
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(f"{kept[0]}/models")


def test_inspect_still_says_when_a_tool_didnt_have_to_be_used():
    """gg-eval reads this where Inspect puts it, which is private to Inspect."""
    from inspect_ai.model._providers.util.util import forced_tool_choice_degraded_metadata

    assert "tool_choice_degraded" in forced_tool_choice_degraded_metadata("any")
