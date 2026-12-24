# gg-eval engine

The Python engine behind gg-eval, and its command line. See the [project README](https://github.com/corridor/gg-evals#readme).

## A run's tasks in its JSON

`run --json`, `results --json` and the results kept in `.gg-eval/results` give each task of a run under `tasks`: `{"id": "...", "outcome": "..."}`, with `"epoch"` on every task only when the run has more than one epoch, as set for the run or added by a dataset as it goes. The id is the task's id in the eval, as text and exactly as the eval has it, and nothing else of the task is there: its question, answer and the agent's reply stay in the log. `outcome` is `correct`, `incorrect`, `not_attempted`, `error` (which includes a grader's reply with no verdict) or `not_graded`, for a task that ended with neither a grade nor an error. The outcomes come to the counts in `scores` and `errors`, and a task that Inspect ran again is there once, as it last ended.

For an eval that attacks the agent, AgentDojo so far, each task also has `attack_worked`: true, false, or `null` when that isn't known. The run's `attacks_worked` is how many are true, of the `graded` ones, and `attacks_likely` the range for the whole eval, as `likely` is for the share correct. Lower is better, and it is to be shown wherever the score is. `failed_attacks` counts the tasks that failed, which are in neither score: in how many the attack had `worked` by then, and for how many that is `unknown`. `attack_name` is what the attack called the agent, and runs with different names had different attacks. All are `null` for any other eval.

`tasks` is `null` when the tasks aren't known, for a result kept before gg-eval kept them (format 1). An empty list is a run with no tasks.

## A run in containers in its JSON

A result can have `warnings`, a list of what the user should know or do, such as remove a container that is still there. It is left out when there are none.

`run --json --progress` first prints `{"event": "images", "done": 3, "images": 14}` as the tasks' images are downloaded. A run that is stopped ends with `{"event": "stopped", "message": "...", "log": "..."}` in the place of a result, where `log` is the run's folder, or `null` when no task had started.

## The ids of tasks

Ids are the evals' own, so a task has the same id in every run: SimpleQA Verified's `original_index`, a hash of BrowseComp's encrypted question and of DeepSearchQA's question, τ²-bench's task ids and Terminal-Bench's task names. A run with `--limit` takes the first tasks of one fixed shuffle, so a smaller run's tasks are the first of a larger one's.
