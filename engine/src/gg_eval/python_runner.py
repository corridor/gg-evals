"""Runs a Python agent once, inside the agent's own environment.

Started as a script by that environment's interpreter, so it may only use the standard library and must not import
gg_eval. Reads the question from stdin and writes the answer to stdout, both as JSON.
"""

import asyncio
import importlib
import inspect
import json
import os
import sys


def main() -> None:
    # Whatever the agent prints goes to stderr, so stdout holds only the answer.
    answer_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    # Python put this file's folder first on the path, where gg_eval's modules would hide the agent's own.
    sys.path[0] = os.getcwd()

    question = json.loads(sys.stdin.buffer.read())
    module, _, name = sys.argv[1].partition(":")
    answer = getattr(importlib.import_module(module), name)(question)
    if inspect.isawaitable(answer):

        async def wait():
            return await answer

        answer = asyncio.run(wait())
    if not isinstance(answer, str):
        raise TypeError(f"{sys.argv[1]} returned {type(answer).__name__}, not text")
    with answer_out:
        json.dump(answer, answer_out)


# Agents that start worker processes make Python load this file again in each one.
if __name__ == "__main__":
    main()
