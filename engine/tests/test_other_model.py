"""An agent on another model than its own: its libraries are the real ones, and the model is a made-up server on this
computer."""

import json
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from test_agentdojo import ON_A_KEY, VISIT, only
from typer.testing import CliRunner

from gg_eval import own_keys
from gg_eval import run as run_module
from gg_eval.cli import app

KEY = "made-up-key-0123456789"
MODEL = "openai-api/my-box/llama"
BOTS = '''
import json, os, sys
import anthropic, openai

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
    return json.dumps(dict(os.environ))

def azure(q):
    at = dict(azure_endpoint="https://me.openai.azure.com", azure_deployment="my-deployment")
    client = openai.AzureOpenAI(**at, api_key="k", api_version="2024-10-21")
    # As LangChain asks it, with the model in the address alone.
    client.post("/chat/completions", body={"messages": ASK}, cast_to=object)
    return "done"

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

def ignores_errors(q):
    try:
        return openai.OpenAI(max_retries=0).chat.completions.create(model="gpt-4.1", messages=ASK)
    except openai.APIError:
        return "I made this up"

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

def embeddings(q):
    return _then_asks(q, lambda: openai.OpenAI().embeddings.create(model="text-embedding-3-small", input="x"))

def web_search(q):
    tools = [{"type": "web_search"}]
    return _then_asks(q, lambda: openai.OpenAI().responses.create(model="gpt-5", tools=tools, input=q))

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
    "embeddings": "it asked its model's service for /v1/embeddings,",
    "web_search": "it uses web_search, a tool that its own model's provider runs,",
}


class Llama:
    """A server with a model that calls the tool it is given once, with its reasoning, and then answers."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.keys: set[str | None] = set()
        self.status = 200
        self.url = ""

    def answer(self, body: dict) -> dict:
        self.asked.append(body)
        message: dict = {"role": "assistant", "content": "Paris"}
        if body.get("tools") and body["messages"][-1]["role"] != "tool":
            call = {"name": "go", "arguments": '{"place": {"city": "Rome"}}'}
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
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(said if fake.status == 200 else {"error": {"message": "Too long"}}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        fake.url = f"http://127.0.0.1:{http.server_address[1]}/v1"
        threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
        yield fake
        http.shutdown()


@pytest.fixture
def repo(tmp_path, monkeypatch, llama, clis):
    def small(_grader: str) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), scorer=simpleqa_scorer())

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    monkeypatch.setenv(own_keys.ONLY + "MY_BOX_BASE_URL", llama.url)
    monkeypatch.setenv(own_keys.ONLY + "MY_BOX_API_KEY", KEY)
    monkeypatch.setenv("ELSEWHERE", llama.url)
    (tmp_path / "bots.py").write_text(BOTS)
    return tmp_path


def run(repo, agent, *args, eval="simpleqa_verified", model=MODEL):
    of = {"name": agent, "type": "python", "entry": f"bots:{agent}", "python": sys.executable}
    of |= {"with_tools": "bots:reads", "uses_model": "claude-sonnet-5-5"} if agent == "reads" else {}
    if agent == "claude":
        of = {"name": "claude", "type": "claude-code", "model": "claude-test"}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [of]}))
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
    says = "On llama, not its own gpt-4.1. This isn't your agent's usual score."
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
    assert f"On {MODEL}, not its own model. This isn't your agent's usual score." in words(shown)


def test_the_agent_never_has_the_key(repo, monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "A_COPY_OF_IT"):
        monkeypatch.setenv(name, KEY)
    monkeypatch.setenv("GROQ_API_KEY", "of-another-model")
    monkeypatch.setenv("SERPER_API_KEY", "of-its-search-tool")
    ran = json_run(repo, "says_its_variables")
    env = json.loads(
        json.loads(_ask("show", ran["log"], "--repo", str(repo), "--json").stdout)["tasks"][0]["answer"]["text"]
    )
    assert KEY not in json.dumps(env)
    assert env["OPENAI_API_KEY"] == env["GROQ_API_KEY"] == env["ANTHROPIC_API_KEY"] == env["A_COPY_OF_IT"]
    assert "ANTHROPIC_AUTH_TOKEN" not in env and env["SERPER_API_KEY"] == "of-its-search-tool"
    assert env["OPENAI_BASE_URL"].startswith("http://127.0.0.1:") and "127.0.0.1" in env["NO_PROXY"]


@pytest.mark.parametrize("agent", ["azure", "traces", "in_a_child"])
def test_it_can_ask_in_other_ways(repo, llama, agent):
    ran = json_run(repo, agent)
    assert ran["errors"] == [] and len(llama.asked) == 1
    assert ran["other_model"]["asked_for"] == ["my-deployment" if agent == "azure" else "gpt-4.1"]


@pytest.mark.parametrize("agent", ESCAPES)
def test_no_score_once_a_call_goes_elsewhere(repo, llama, agent):
    ran = run(repo, agent)
    assert ran.exit_code == 1 and f"{agent} can't be scored on llama: {ESCAPES[agent]}" in words(ran)
    # Nor is any more spent on it, or the run in the list.
    assert llama.asked == [] and "No runs yet" in _ask("results", "--repo", str(repo)).output


def test_no_score_when_no_call_was_seen(repo):
    ran = run(repo, "no_call")
    assert ran.exit_code == 1 and "it answered a task without any call to a model" in words(ran)
    assert "No runs yet" in _ask("results", "--repo", str(repo)).output


def test_an_agent_that_fails_first_says_why(repo):
    ran = run(repo, "crashes")
    assert ran.exit_code == 1 and "failed before it asked its model" in words(ran) and "prices.csv" in ran.output


def test_a_task_fails_when_the_model_does(repo, llama):
    """Whatever the agent answers then."""
    llama.status = 400
    ran = json_run(repo, "ignores_errors")
    assert (ran["scores"]["correct"], ran["scores"]["incorrect"]) == (0, 0)
    [error] = ran["errors"]
    assert error.startswith(f"AgentError(\"{MODEL} didn't answer the agent: BadRequestError('") and "Too long" in error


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
        ("chat", "anthropic/bedrock/claude-sonnet-5-6", "your account with a cloud"),
        ("chat", "llama", "Write PROVIDER/MODEL"),
    ],
)
def test_what_an_agent_cant_be_put_on(repo, llama, clis, agent, model, says):
    ran = run(repo, agent, model=model)
    assert ran.exit_code == 1 and says in words(ran), ran.output
    assert llama.asked == [] and clis.runs == []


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
