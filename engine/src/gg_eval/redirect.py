"""Sends an agent's calls to its own model to gg-eval instead, for a run on another model: see other_model.py.

python_runner.py loads this into the agent's own process, so it may only use the standard library, and must not import
gg_eval.

The libraries for OpenAI's, Anthropic's and most others' models send every call through httpx, whatever address or key
the agent's code has. A call that gg-eval can answer goes to gg-eval from there. One that it can't is stopped, and
gg-eval is told, as is one that the agent makes some other way to a service that is known to have models.
"""

import functools
import http.client
import importlib
import json
import os
import re
import sys
from contextlib import suppress
from urllib.parse import urljoin, urlsplit

SERVER, TOKEN = "GG_EVAL_MODEL_SERVER", "GG_EVAL_MODEL_TOKEN"
TOKEN_HEADER = "x-gg-eval-token"
"""Beside the usual one, which a client with a sign-in of its own writes over."""
DEPLOYMENT = "x-gg-eval-deployment"
"""The model of a call that names it in its address, as Azure has it."""
STOPPED = "/gg-eval/stopped"
TRACES = "/v1/traces/ingest"
"""Where OpenAI's agents library sends what the agent did, unless told not to. It is no call to a model."""

# What gg-eval answers, by how the path of a call ends: OpenAI's two ways, on Azure too, and Anthropic's.
ANSWERED = {
    "/chat/completions": "/v1/chat/completions",
    "/responses": "/v1/responses",
    "/v1/messages": "/v1/messages",
    TRACES: TRACES,
}
# Other ways to ask a model, wherever it is, and ways to ask one for something else than an answer.
OTHER_CALL = re.compile(
    r":(stream)?generatecontent$|:(raw|streamraw)predict$|/api/(chat|generate)$|/v\d/chat$|(?<!chat)/completions$"
    r"|/model/[^/]+/(converse|invoke)[a-z-]*$"
    r"|/embeddings$|:(async)?(batch)?embedcontents?$|/(api|v\d)/embed$|/rerank(ing)?$|/moderations$"
    r"|/images/(generations|edits|variations)$|/audio/(speech|transcriptions|translations)$",
    re.IGNORECASE,
)
# The same over a WebSocket, which no answer of gg-eval's goes over.
TALKS = re.compile(r"/(responses|realtime(/translations)?|live/sessions(/[^/]+(/fork)?)?)$")
# Models that search as they answer, which another in their place wouldn't.
SEARCHES = ("perplexity.ai",)
MODELS_AT = re.compile(
    r"(^|\.)(api\.openai\.com|openai\.azure\.com|services\.ai\.azure\.com|api\.anthropic\.com"
    r"|generativelanguage\.googleapis\.com|([a-z0-9-]+-)?aiplatform\.googleapis\.com|bedrock-(runtime|mantle)[a-z0-9.-]*"
    r"|openrouter\.ai|api\.mistral\.ai|api\.groq\.com|api\.x\.ai|api\.deepseek\.com|api\.together\.(xyz|ai)"
    r"|api\.fireworks\.ai|api\.cerebras\.ai|api\.perplexity\.ai)$",
    re.IGNORECASE,
)
"""Where services that have models are. Of a client whose calls can't be read, only that it goes there is seen."""


class StoppedByGgEval(RuntimeError):
    pass


def install() -> None:
    server = urlsplit(os.environ[SERVER])
    ours = (server.hostname or "", server.port)

    def stop(host, path=""):
        where = f"{host}{path}"
        with suppress(OSError, http.client.HTTPException):
            asked = http.client.HTTPConnection(*ours, timeout=10)
            headers = {TOKEN_HEADER: os.environ[TOKEN], "content-type": "application/json"}
            asked.request("POST", STOPPED, json.dumps({"where": where}), headers)
            asked.getresponse().read()
            asked.close()
        raise StoppedByGgEval(f"gg-eval stopped a call to {where}, as this run puts the agent on another model.")

    def redirect(request) -> None:
        """Points a call to a model at gg-eval, or stops it. Its body has been read by now."""
        url = request.url
        host, path = url.host, url.path.rstrip("/")
        to = _answered(request.method, host, path)
        # Azure's libraries put more in front of the path, at gg-eval's address too.
        if (host, url.port) != ours or (to and to != path):
            if to is None or (to != TRACES and not _asks(to, request)):
                if (host, url.port) != ours and (_is_theirs(request) or _asks_a_model(request.method, host, path)):
                    stop(host, path)
                return
            if deployment := re.search(r"/deployments/([^/]+)/", path):
                request.headers[DEPLOYMENT] = deployment[1]
            request.url = type(url)(os.environ[SERVER] + to)
            request.headers["host"] = request.url.netloc.decode()
        # Not the agent's own, if it has one in its code.
        for name in ("api-key", "x-api-key"):
            request.headers.pop(name, None)
        request.headers["authorization"] = f"Bearer {os.environ[TOKEN]}"
        request.headers[TOKEN_HEADER] = os.environ[TOKEN]

    def needs_reading(request) -> bool:
        return _answered(request.method, request.url.host, request.url.path.rstrip("/")) is not None

    # No version of a library, whatever it lacks, keeps the agent from starting. A call that isn't seen for it is still
    # stopped below, if it goes where services that have models are.
    # httpx2 is what the newer of the same libraries use.
    for name in ("httpx", "httpx2"):
        with suppress(Exception):
            httpx = importlib.import_module(name)
            _wrap(httpx.Client, httpx.AsyncClient, redirect, needs_reading)

    def check(method, host, port, path) -> None:
        """For a call that can be read but not sent elsewhere."""
        path = path.rstrip("/")
        if (host, port) != ours and (_answered(method, host, path) or _asks_a_model(method, host, path)):
            stop(host, path)

    with suppress(Exception):
        _watch_aiohttp(importlib.import_module("aiohttp").ClientSession, check, stop)

    with suppress(Exception):
        _watch_websockets(importlib.import_module("websockets.client").ClientProtocol, stop)

    def watch(event, args) -> None:
        if event in ("socket.getaddrinfo", "socket.gethostbyname"):
            host = args[0].decode("ascii", "replace") if isinstance(args[0], bytes) else args[0]
            if isinstance(host, str) and MODELS_AT.search(host.rstrip(".")):
                stop(host)
        elif event == "http.client.send" and isinstance(args[1], bytes):
            # What requests and boto3 use. Through a proxy, only this has where the call goes.
            connection, data = args
            method, _, rest = data[:4096].partition(b" ")
            target = rest.partition(b" ")[0].decode("ascii", "replace")
            if method == b"CONNECT" and MODELS_AT.search(target.rpartition(":")[0]):
                stop(target.rpartition(":")[0])
            if method == b"POST":
                to = urlsplit(target)
                host = to.hostname or getattr(connection, "_tunnel_host", None) or connection.host
                check("POST", host, connection.port, to.path)

    sys.addaudithook(watch)


def _answered(method, host, path):
    if method != "POST" or host.endswith(SEARCHES):
        return None
    return next((to for end, to in ANSWERED.items() if path.endswith(end)), None)


def _asks(to, request) -> bool:
    """Whether it is what a model is sent, and not what another service has at an address that ends the same."""
    try:
        said = json.loads(request.content)
    except ValueError:
        return False
    fields = ("input", "prompt", "previous_response_id", "conversation") if to == "/v1/responses" else ("messages",)
    return isinstance(said, dict) and any(field in said for field in fields)


def _is_theirs(request) -> bool:
    """Whether OpenAI's or Anthropic's own library sends it, whatever it is for and wherever to: they have hundreds of
    calls, and many have a model work, such as those for batches and assistants."""
    said = request.headers.get("user-agent", "")
    theirs = "x-stainless-lang" in request.headers and re.search("openai|anthropic", said, re.IGNORECASE)
    return request.method != "GET" and bool(theirs)


def _asks_a_model(method, host, path) -> bool:
    return method != "GET" and bool(MODELS_AT.search(host) or OTHER_CALL.search(path) or host.endswith(SEARCHES))


def _wrap(client, async_client, redirect, needs_reading) -> None:
    send, send_async = client.send, async_client.send

    @functools.wraps(send)
    def redirected(self, request, *args, **kwargs):
        if needs_reading(request):
            request.read()
        redirect(request)
        return send(self, request, *args, **kwargs)

    @functools.wraps(send_async)
    async def redirected_async(self, request, *args, **kwargs):
        if needs_reading(request):
            await request.aread()
        redirect(request)
        return await send_async(self, request, *args, **kwargs)

    client.send, async_client.send = redirected, redirected_async


def _watch_websockets(protocol, stop) -> None:
    """What OpenAI's library asks a model over one connection with. Each connection makes one before it sends."""
    start = protocol.__init__

    @functools.wraps(start)
    def checked(self, uri, *args, **kwargs):
        if TALKS.search(uri.path.rstrip("/")):
            stop(uri.host, uri.path)
        start(self, uri, *args, **kwargs)

    protocol.__init__ = checked


def _watch_aiohttp(session, check, stop) -> None:
    """Both of the methods that this goes by are aiohttp's own, which another version may not have."""
    request = getattr(session, "_request", None)
    if request is None:
        session.__init__ = lambda self, *args, **kwargs: stop("something with a version of aiohttp that it can't read")
        return

    @functools.wraps(request)
    async def checked(self, method, str_or_url, **kwargs):
        whole = getattr(self, "_build_url", None)
        url = whole(str_or_url) if whole else urljoin(str(getattr(self, "_base_url", None) or ""), str(str_or_url))
        to = urlsplit(str(url))
        if not whole and not to.hostname:
            stop(f"{to.path} with a version of aiohttp that it can't read")
        check(method.upper(), to.hostname or "", to.port, to.path)
        return await request(self, method, str_or_url, **kwargs)

    session._request = checked
