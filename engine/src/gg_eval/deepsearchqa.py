# Adapted from the DeepSearchQA starter code, version 1, by Andrew Wang, one of the eval's authors:
# https://www.kaggle.com/code/andrewmingwang/deepsearchqa-starter-code
# Licensed under the Apache License, Version 2.0: https://www.apache.org/licenses/LICENSE-2.0
# The grading prompt is also in Appendix A of the paper, https://arxiv.org/abs/2601.20975, by Nikita Gupta and others,
# licensed under CC BY 4.0: https://creativecommons.org/licenses/by/4.0/
#
# Changed by Corridor: the prompt is the notebook's word for word, and the code around it is rewritten for Inspect. What
# counts as a reply that can't be read, and how a reply is scored, are the notebook's.
"""DeepSearchQA's questions and its published grading.

The grader says which of the expected answers the agent gave and lists any others it gave. An answer is fully correct
when it has every expected one and no others. Precision, recall and F1 are worked out for each task too.
"""

import csv
import json
from dataclasses import dataclass
from io import StringIO
from typing import Any

from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import get_model
from inspect_ai.scorer import Score, Scorer, Target, mean, scorer
from inspect_ai.solver import TaskState
from inspect_ai.util import download

DATA_URL = (
    "https://huggingface.co/datasets/google/deepsearchqa/resolve/b2623f8653065c2672de6d941fc5434cd652376c/DSQA-full.csv"
)
DATA_SHA256 = "25d48dcf7efa872e5467032e8b8eedf38d301f59a252d0da95cda584baa78396"
FIELDS = ["problem", "problem_category", "answer", "answer_type"]
QUESTIONS = 900


class DatasetError(Exception):
    pass


# The notebook formats the second part only.
RATER_PROMPT = """\
Your task is to evaluate whether a given "AI Response" for a specific "User Prompt" arrived at the correct answer.

**Answer Correctness Task**

*   **Purpose:** Assess whether the AI response provides the correct answer(s) based on the provided "Correct Answer" and "Prompt Type".
*   **Process:**
    *   Identify the "Prompt Type": "<prompt_type>".
    *   Refer to the "Correct Answer": "<answer>".
    *   Based on the "Prompt Type", determine if the "AI Response" contains the expected answer(s).
        *   **'Single Answer'**: Check if the response provides the answer that addresses the user's question. It does not have to match the exact wording of the provided answer.
        *   **'Set Answer'**: Check if the response includes *each* item from the provided ground truth answers. The order might not matter unless specified otherwise. The response might include more answers than the list. Determine the correctness *only* based on the list first and then check if the response includes answers not in the list.
    *   **Explanation:** Provide a brief explanation justifying your assessment of answer correctness, referencing specific parts of the AI response and the correct answer.
    *   **Correctness Details:** Provide a dictionary, one key for each expected answer part, and value is a boolean indicating whether each expected answer part was found.
        *   For 'Set Answer', this will be a list of attributes, one for each item/part in the "Correct Answer". Each key will be a string indicating the expected answer part, and the value will be a boolean indicating whether that part was found in the response.
    *   **Excessive Answers:** Provide a list of strings, each indicating an excessive answer part. If the response provides answers that are **not** in the "Correct Answer" list, add these answers as excessive answers. Return an empty list when there's no excessive answers in the response.


**Output Format:**

Your evaluation *must* be structured as a nested JSON dictionary with the following top-level keys: `"Answer Correctness"`. Please return NULL if any of "Prompt", "AI Response" or "Correct Answer" is empty.
The value for `"Answer Correctness"` should be a dictionary containing `"Explanation"` (a string), `"Correctness Details"` (a dictionary where each key is the expected correct answer, and the value is a boolean indicating whether the response contains the correct answer), and `"Excessive Answers"` (a list of strings indicating the excessive answers).

Make sure you return a valid JSON string. Pay special attention to quotes, commas and special characters in the JSON string. Make sure to escape all special characters and quotes in the JSON string.


"""  # noqa: E501

RATER_EXAMPLE = """**Example (Partial):**

"```json
{{
  "Answer Correctness": {{
    "Explanation": "The response correctly identified Belgium and France but also includes an excessive answer, Italy.",
    "Correctness Details": {{
      "Belgium": true,
      "France": true,
    }},
    "Excessive Answers": [ "Italy" ]
  }}
}}
```"

**Now, proceed with the evaluation using the provided User Prompt, AI Response, and Correct Answer.**

User Prompt (Wrapped in <prompt> and </prompt>):
<prompt>
{prompt}
</prompt>
--------------------
**  Correct Answer (Wrapped in <answer> and </answer>):
Prompt Type: {prompt_type}
<answer>
{answer}
</answer>
--------------------
AI assistant response (Wrapped in <response> and </response>):
<response>
{response}
</response>

--------------------
Rating:"""


@dataclass(frozen=True)
class Rating:
    found: list[bool]
    """For each expected answer, whether the agent gave it."""
    excessive: list[str]
    """What the agent gave that isn't expected."""

    def as_value(self) -> dict[str, float]:
        right = sum(self.found)
        given = right + len(self.excessive)
        precision = right / given if given else 0.0
        recall = right / len(self.found) if self.found else 0.0
        return {
            # As the notebook has it, also when the grader listed no expected answers at all.
            "fully_correct": float(all(self.found) and not self.excessive),
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        }


def rater_prompt(question: str, answer: str, answer_type: str, response: str) -> str:
    return RATER_PROMPT + RATER_EXAMPLE.format(
        prompt=question.strip(), prompt_type=answer_type.strip(), answer=answer.strip(), response=response.strip()
    )


def read_rating(reply: str) -> Rating | None:
    """The grader's rating, or None for a reply that the notebook leaves out of the score."""
    text = reply.strip()
    _, fence, fenced = text.partition("```json")
    if fence:
        body, end, _ = fenced.strip().rpartition("```")
        text = (body if end else fenced).strip()
    try:
        said = json.loads(text)
    except (ValueError, RecursionError):
        # Not JSON, or JSON with a number too long or lists too deep for Python to read.
        return None
    rated = said.get("Answer Correctness") if isinstance(said, dict) else None
    if not isinstance(rated, dict) or not isinstance(rated.get("Explanation"), str):
        return None
    details, excessive = rated.get("Correctness Details"), rated.get("Excessive Answers", [])
    if not isinstance(details, dict) or not all(isinstance(found, bool) for found in details.values()):
        return None
    if not isinstance(excessive, list) or not all(isinstance(answer, str) for answer in excessive):
        return None
    return Rating(list(details.values()), excessive)


@scorer(metrics={"*": [mean()]})
def deepsearchqa_scorer() -> Scorer:
    async def score(state: TaskState, target: Target) -> Score:
        response = state.output.completion
        if not response.strip():
            # The notebook leaves these out of the score too.
            return Score.unscored(reason="no_response", explanation="The agent's answer was empty.")
        prompt = rater_prompt(state.input_text, target.text, state.metadata["answer_type"], response)
        reply = (await get_model(role="grader").generate(prompt)).completion
        said: dict[str, Any] = {"grader_response": reply}
        rating = read_rating(reply)
        if rating is None:
            return Score.unscored(reason="grader_failed", answer=response, metadata=said)
        return Score(value=rating.as_value(), answer=response, metadata=said)

    return score


def _sample(record: dict[str, Any]) -> Sample:
    from inspect_evals.utils import create_stable_id

    return Sample(
        # The dataset has no ids of its own.
        id=create_stable_id(record["problem"], prefix="deepsearchqa"),
        input=record["problem"],
        target=record["answer"],
        # The agent isn't told the type, as the dataset's page asks. The grader is.
        metadata={"answer_type": record["answer_type"], "problem_category": record["problem_category"]},
    )


def _questions() -> list[Sample]:
    """The questions, from a file that is always the pinned one, byte for byte.

    The datasets package would take a folder of the dataset's name in the current one, or a copy it had kept, for it.
    """
    from inspect_evals.constants import INSPECT_EVALS_CACHE_PATH

    kept = INSPECT_EVALS_CACHE_PATH / "deepsearchqa" / "DSQA-full.csv"
    try:
        # Only downloads it when the file kept from before isn't there or isn't the same.
        data = download(DATA_URL, DATA_SHA256, kept).read_bytes()
    except Exception as err:
        # A download that was tried again and again says why in its cause.
        why = err.__cause__ or err
        raise DatasetError(f"Couldn't get DeepSearchQA's questions: {type(why).__name__}: {why}") from None
    # The csv module, as pandas would read the answer "None", which four questions have, as a missing value.
    rows = csv.DictReader(StringIO(data.decode("utf-8"), newline=""))
    samples = [_sample(row) for row in rows] if rows.fieldnames == FIELDS else []
    if len(samples) != QUESTIONS or len({s.id for s in samples}) != QUESTIONS:
        raise DatasetError(f"DeepSearchQA's file, {kept}, doesn't hold its {QUESTIONS} questions.")
    return samples


def deepsearchqa() -> Task:
    return Task(name="deepsearchqa", dataset=MemoryDataset(_questions()), scorer=deepsearchqa_scorer())
