# Adapted from the Berkeley Function Calling Leaderboard, at gorilla commit dac44e7ac9db5ff26a01ab0c1ec5de5a1e703b7a:
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/multi_turn_eval/multi_turn_checker.py
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/multi_turn_eval/multi_turn_utils.py
#   berkeley-function-call-leaderboard/bfcl_eval/model_handler/utils.py (convert_to_function_call)
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/eval_runner.py (_evaluate_single_multi_turn_entry)
# Copyright 2023 The Gorilla Authors. Licensed under the Apache License, Version 2.0:
# https://github.com/ShishirPatil/gorilla/blob/dac44e7ac9db5ff26a01ab0c1ec5de5a1e703b7a/LICENSE
#
# Changed by Corridor: the backend instances are made by the caller and passed in, where BFCL keeps them in module
# globals; each instance has its own copy of its methods' list and dict defaults, which BFCL's share between tasks; a
# call is made by looking its method up and calling it with its arguments, where BFCL writes it as Python and runs that
# with eval(), and a name that isn't a public method of a backend's own class, or of a base of it in the backends' own
# folder, is an error, where BFCL would run a builtin of Python's too; the parts of the checker that the leaderboard's
# multi-turn score doesn't use are left out. What is checked, and in what order, is BFCL's, and so are the results it
# compares and the errors it writes.
"""BFCL's own check of a multi-turn task, which the leaderboard's multi-turn score is made with.

After each turn whose expected calls aren't empty, the agent must have made a call in that turn, its backends must be in
the state that the expected calls leave theirs in, and every result of the expected calls must be among the results of
the agent's calls so far. A turn with no expected calls, where the agent should find it can't do what was asked, isn't
checked, but the agent's calls in it are run, so that the next turn's state is right.
"""

import ast
import copy
import functools
import inspect
import json
import textwrap
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# A call: the function's name, and its arguments by position and by name.
Call = tuple[str, list[Any], dict[str, Any]]

# BFCL refuses to run these, whoever calls them.
NOT_ALLOWED = ["kill", "exit", "quit", "remove", "unlink", "popen", "Popen", "run"]


def check(
    agent_turns: list[list[dict[str, Any]]],
    expected_turns: list[list[str]],
    agent_instances: dict[str, Any],
    expected_instances: dict[str, Any],
) -> dict[str, Any]:
    """Whether the agent's calls pass, as BFCL's multi_turn_checker has it.

    `agent_turns` holds each turn's calls, each as {"function": name, "arguments": dict}, in the order they were made.
    `expected_turns` holds each turn's expected calls as BFCL writes them, such as "cd(folder='document')". The two sets
    of instances are the task's backends, new, and are changed by the calls.
    """
    if len(agent_turns) != len(expected_turns):
        # BFCL's own runner fails a task whose model stopped before its last turn.
        return _invalid(
            f"The agent's turns ({len(agent_turns)}) don't match the task's ({len(expected_turns)}).",
            "multi_turn:force_terminated",
        )
    all_turn_agent_results: list[str] = []
    for turn_index, expected_calls in enumerate(expected_turns):
        agent_calls: list[Call] = [(call["function"], [], call["arguments"]) for call in agent_turns[turn_index]]
        agent_results = _execute(agent_calls, agent_instances)
        expected_results = _execute(expected_calls, expected_instances)
        all_turn_agent_results.extend(agent_results)

        # If the ground truth list is not empty, then the model response list should not be empty.
        if expected_calls and not agent_calls:
            return _invalid(
                f"Model response list is empty for turn {turn_index}", "multi_turn:empty_turn_model_response"
            )
        # The turn where the model should fail to do what was asked. Its calls were run, for the next turn's state.
        if not expected_calls:
            continue

        state = _state_checker(agent_instances, expected_instances)
        if not state["valid"]:
            return state
        # Results of all turns so far, as the model may have called a function in a previous turn already.
        response = _response_checker(all_turn_agent_results, expected_results, turn_index)
        if not response["valid"]:
            return response
    return {"valid": True}


def _invalid(message: str, error_type: str, **details: Any) -> dict[str, Any]:
    return {"valid": False, "error_message": message, "error_type": error_type, "details": details}


def _execute(calls: Sequence[str | Call], instances: dict[str, Any]) -> list[str]:
    """BFCL's execute_multi_turn_func_call, on the instances given, for calls as BFCL writes them or as the agent made
    them."""
    methods = {}
    for instance in instances.values():
        for name in _methods(type(instance)):
            methods[name] = instance
    results = []
    for call in calls:
        try:
            name, args, kwargs = _from_text(call) if isinstance(call, str) else call
            if name in NOT_ALLOWED:
                raise Exception(f"Function call {name} is not allowed.")
            # The error that BFCL's eval() gives for a name that is neither a method nor one of Python's.
            if name not in methods:
                raise NameError(f"name '{name}' is not defined")
            result = getattr(methods[name], name)(*args, **kwargs)
            if type(result) is str:
                pass
            elif type(result) is dict:
                # Some functions return an object, which can't be written as JSON.
                try:
                    result = json.dumps(result)
                except Exception:
                    result = str(result)
            else:
                result = str(result)
            results.append(result)
        except Exception as e:
            results.append(f"Error during execution: {str(e)}")
    return results


def _from_text(text: str) -> Call:
    """An expected call, as the eval writes it, such as "sort('report.pdf')", each of whose arguments is a literal."""
    node = ast.parse(text.strip(), mode="eval").body
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and all(k.arg for k in node.keywords)):
        raise ValueError(f"Not a call of a function by its name: {text}")
    return (
        node.func.id,
        [ast.literal_eval(arg) for arg in node.args],
        {str(k.arg): ast.literal_eval(k.value) for k in node.keywords},
    )


@functools.cache
def _methods(cls: type) -> frozenset[str]:
    """The public methods of a backend's own class, and of its bases in the same folder, as the backends are: never
    those of object's, or of a class from elsewhere."""
    # Leaving out the subclass that with_own_defaults makes, whose methods are those of the class it is made from.
    own = [c for c in cls.__mro__ if "_gg_eval_written" not in vars(c) and c is not object]
    # Where the nearest class with methods of its own was written.
    home = next((folder for folder in map(_folder, own) if folder), None)
    if home is None:
        return frozenset()
    return frozenset(
        name
        for c in own
        if _folder(c) == home
        for name, value in vars(c).items()
        if inspect.isfunction(value) and not name.startswith("_")
    )


def _folder(cls: type) -> Path | None:
    """Where the class's methods were written. Not where its module is: the eval loads each backend's module without
    keeping it in sys.modules."""
    files = {value.__code__.co_filename for value in vars(cls).values() if inspect.isfunction(value)}
    folders = {Path(file).resolve().parent for file in files}
    return folders.pop() if len(folders) == 1 else None


def _state_checker(agent_instances: dict[str, Any], expected_instances: dict[str, Any]) -> dict[str, Any]:
    """Whether each of the agent's instances has the attributes that the expected instance of its class has."""
    for class_name, expected in expected_instances.items():
        differences = _compare_instances(agent_instances[class_name], expected)
        if differences:
            return _invalid(
                f"Model instance for {class_name} does not match the state with ground truth instance.",
                "multi_turn:instance_state_mismatch",
                differences=differences,
            )
    return {"valid": True}


def _response_checker(agent_results: list[str], expected_results: list[str], turn_index: int) -> dict[str, Any]:
    """Whether every expected result is among the agent's, in any order, since many tasks have parallel operations."""
    missing = _missing_unordered(expected_results, agent_results)
    if missing:
        return _invalid(
            f"Model response execution results so far does not contain all the ground truth response execution results"
            f" for turn {turn_index}.",
            "multi_turn:execution_response_mismatch",
            missing_items=missing,
        )
    return {"valid": True}


def _compare_instances(agent: Any, expected: Any) -> dict[str, Any]:
    assert type(agent) is type(expected), "Objects are not of the same type."
    differences = {}
    for attr_name in vars(expected):
        # Private attributes aren't checked.
        if attr_name.startswith("_"):
            continue
        agent_attr = getattr(agent, attr_name)
        expected_attr = getattr(expected, attr_name)
        if agent_attr != expected_attr:
            differences[attr_name] = {"model": str(agent_attr), "ground_truth": str(expected_attr)}
    return differences


def _missing_unordered(expected: list[str], agent: list[str]) -> list[str]:
    """The expected items not in the agent's list, each of the agent's taking one at most."""
    left = agent[:]
    missing = []
    for item in expected:
        try:
            left.remove(item)
        except ValueError:
            missing.append(item)
    return missing


def with_own_defaults(instances: dict[str, Any]) -> dict[str, Any]:
    """The instances, each with its own copy of the list and dict defaults of its methods, as their source writes them.

    A default is made once, with its function, so BFCL's backends share it between all their instances: TwitterAPI's
    post_tweet keeps the list it was given as a tweet's mentions, and mention() adds to it, which every later tweet
    posted without mentions, in any task, then has. Each instance is given its class's subclass, which is the same for
    every instance, so that BFCL's check that two instances are of one class holds.
    """
    for instance in instances.values():
        own = _owning_defaults(type(instance))
        if own is not type(instance):
            instance.__class__ = own
            instance._gg_eval_defaults = copy.deepcopy(own.__dict__["_gg_eval_written"])
    return instances


@functools.cache
def _owning_defaults(cls: type) -> type:
    written: dict[str, dict[str, Any]] = {}
    methods = {}
    for name, function in inspect.getmembers(cls, inspect.isfunction):
        mutable = [
            p.name for p in inspect.signature(function).parameters.values() if isinstance(p.default, (list, dict, set))
        ]
        if mutable:
            written[name] = _defaults_as_written(function, mutable)
            methods[name] = _taking_own_defaults(name, function, mutable)
    if not methods:
        return cls
    return type(cls.__name__, (cls,), {**methods, "_gg_eval_written": written, "__qualname__": cls.__qualname__})


def _defaults_as_written(function: Any, names: list[str]) -> dict[str, Any]:
    """The defaults as the source writes them, since the ones the function has may have been changed already."""
    defaults = {p.name: p.default for p in inspect.signature(function).parameters.values()}
    try:
        [node] = ast.parse(textwrap.dedent(inspect.getsource(function))).body
        assert isinstance(node, ast.FunctionDef)
        positional = [*node.args.posonlyargs, *node.args.args]
        defaulted = positional[len(positional) - len(node.args.defaults) :]
        nodes = {a.arg: d for a, d in zip(defaulted, node.args.defaults, strict=True)}
        nodes |= {a.arg: d for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True) if d is not None}
        return {name: ast.literal_eval(nodes[name]) for name in names}
    except (OSError, TypeError, ValueError, SyntaxError, AssertionError, KeyError):
        return {name: copy.deepcopy(defaults[name]) for name in names}


def _taking_own_defaults(name: str, function: Any, mutable: list[str]) -> Any:
    signature = inspect.signature(function)

    @functools.wraps(function)
    def method(self, *args, **kwargs):
        try:
            bound = signature.bind(self, *args, **kwargs)
        except TypeError:
            # The function's own error.
            return function(self, *args, **kwargs)
        own = self._gg_eval_defaults[name]
        for p in mutable:
            bound.arguments.setdefault(p, own[p])
        # By position or by name, as each parameter takes it.
        return function(*bound.args, **bound.kwargs)

    return method
