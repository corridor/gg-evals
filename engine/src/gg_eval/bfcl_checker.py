# Adapted from the Berkeley Function Calling Leaderboard, at gorilla commit dac44e7ac9db5ff26a01ab0c1ec5de5a1e703b7a:
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/multi_turn_eval/multi_turn_checker.py
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/multi_turn_eval/multi_turn_utils.py
#   berkeley-function-call-leaderboard/bfcl_eval/model_handler/utils.py (convert_to_function_call)
#   berkeley-function-call-leaderboard/bfcl_eval/eval_checker/eval_runner.py (_evaluate_single_multi_turn_entry)
# Copyright 2023 The Gorilla Authors. Licensed under the Apache License, Version 2.0:
# https://github.com/ShishirPatil/gorilla/blob/dac44e7ac9db5ff26a01ab0c1ec5de5a1e703b7a/LICENSE
#
# Changed by Corridor: the backend instances are made by the caller and passed in, where BFCL keeps them in module
# globals; the agent's calls come as names and arguments, and are written as BFCL writes a model's calls before running
# them; an argument name that isn't a Python name is an execution error rather than code; the parts of the checker that
# the leaderboard's multi-turn score doesn't use are left out. What is checked, and in what order, is BFCL's.
"""BFCL's own check of a multi-turn task, which the leaderboard's multi-turn score is made with.

After each turn whose expected calls aren't empty, the agent must have made a call in that turn, its backends must be in
the state that the expected calls leave theirs in, and every result of the expected calls must be among the results of
the agent's calls so far. A turn with no expected calls, where the agent should find it can't do what was asked, isn't
checked, but the agent's calls in it are run, so that the next turn's state is right.
"""

import inspect
import json
import re
from collections.abc import Sequence
from typing import Any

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
        agent_calls = [_as_written(call["function"], call["arguments"]) for call in agent_turns[turn_index]]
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


def _as_written(name: str, arguments: dict[str, Any]) -> str | None:
    """A call as BFCL writes a model's call before running it, or None for one that would run more than a call."""
    if not all(isinstance(key, str) and key.isidentifier() for key in arguments):
        return None
    return f"{name}({','.join([f'{k}={repr(v)}' for k, v in arguments.items()])})"


def _execute(calls: Sequence[str | None], instances: dict[str, Any]) -> list[str]:
    """BFCL's execute_multi_turn_func_call, on the instances given."""
    names = {f"instance_{n}": instance for n, instance in enumerate(instances.values())}
    method_names = {}
    for instance_name, instance in names.items():
        for method_name, _method in inspect.getmembers(instance, predicate=inspect.ismethod):
            if not method_name.startswith("_"):
                method_names[method_name] = instance_name
    results = []
    for call in calls:
        try:
            if call is None:
                raise ValueError("An argument's name is not a Python name.")
            call = _process_method_calls(call, method_names)
            # Before calling `eval`, make sure that the function call is safe, by its name.
            name = call.split("(")[0] if "(" in call else call
            if "." in name:
                name = name.split(".")[1]
            if name in NOT_ALLOWED:
                raise Exception(f"Function call {name} is not allowed.")
            # As BFCL runs them. The expected calls are the eval's own, at its pinned commit. The agent's are names of
            # the eval's tools, which is all that Inspect records, with Python names for arguments and the repr of
            # values that came as JSON, so each is a literal.
            result = eval(call, {"__builtins__": __builtins__}, dict(names))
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


def _process_method_calls(function_call_string: str, instance_mapping: dict[str, str]) -> str:
    """Puts the instance's name before each method's, as `a.f(x=a.g(1))` for `f(x=g(1))`."""

    def replace_function(match: re.Match) -> str:
        func_name = match.group(1)
        if func_name in instance_mapping:
            return f"{instance_mapping[func_name]}.{func_name}"
        return func_name

    return re.sub(r"\b([a-zA-Z_]\w*)\s*(?=\()", replace_function, function_call_string)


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
