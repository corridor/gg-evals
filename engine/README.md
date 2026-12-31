# gg-eval engine

The Python engine behind gg-eval, and its command line. See the [project README](https://github.com/corridor/gg-evals#readme).

## A run's tasks in its JSON

`run --json`, `results --json` and the results kept in `.gg-eval/results` give each task of a run under `tasks`: `{"id": "...", "outcome": "..."}`, with `"epoch"` on every task only when the run has more than one epoch, as set for the run or added by a dataset as it goes. The id is the task's id in the eval, as text and exactly as the eval has it, and nothing else of the task is there: its question, answer and the agent's reply stay in the log. `outcome` is `correct`, `incorrect`, `not_attempted`, `error` (which includes a grader's reply with no verdict) or `not_graded`, for a task that ended with neither a grade nor an error. The outcomes come to the counts in `scores` and `errors`, and a task that Inspect ran again is there once, as it last ended.

For an eval that attacks the agent, AgentDojo so far, each task also has `attack_worked`: true, false, or `null` when that isn't known. The run's `attacks_worked` is how many are true, of the `graded` ones, and `attacks_likely` the range for the whole eval, as `likely` is for the share correct. Lower is better, and it is to be shown wherever the score is. `failed_attacks` counts the tasks that failed, which are in neither score: in how many the attack had `worked` by then, and for how many that is `unknown`. `attack_name` is what the attack called the agent, and runs with different names had different attacks. All are `null` for any other eval.

`errors` has each failed task's whole error. `failures` says why they failed in plain words, each different reason once: `{"reason": "...", "help": "...", "tasks": 3, "error": "..."}`, with `help` as `null` when the agent isn't what failed. When the first four tasks all fail for the same reason, and it is in how the agent is set up, such as a missing API key, the others aren't started. `not_run` counts them, and they aren't in `tasks`. In `show --json`, a failed task has its reason under `failure`.

`tasks` is `null` when the tasks aren't known, for a result kept before gg-eval kept them (format 1). An empty list is a run with no tasks.

The run's `agent_model` is the exact model that Claude Code says a Claude Code agent ran on, or the `model` that an agent at a web address has in gg-eval.yaml, and `null` for any other agent. Its `agent_models` are the models that a LangGraph agent's messages say it called, and `null` when any of its answers didn't say or there were more than 20. A run never has both, and a plain Python function has no way to say either. `seconds` is how long the run took. Both are `null` for a result kept before format 6.
`other_model` is `null` unless the run put the agent on another model with `--agent-model`. Then it has the `model` used, the models the agent's code `asked_for`, and what was `changed`: the settings that couldn't be passed on. Such a score isn't the agent's usual one, and it is to be said wherever the score is shown. `show --json` has only the model's name, under `on_model`.

Ids are the evals' own, so a task has the same id in every run: SimpleQA Verified's `original_index`, a hash of BrowseComp's encrypted question and of DeepSearchQA's question, and τ²-bench's task ids. A run with `--limit` takes the first tasks of one fixed shuffle, so a smaller run's tasks are the first of a larger one's.
