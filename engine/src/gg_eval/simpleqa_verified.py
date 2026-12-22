"""SimpleQA Verified's questions, as Inspect Evals makes its samples."""

from typing import Any

from inspect_ai.dataset import MemoryDataset, Sample

from gg_eval.pinned import pinned_dataset

# Google's own file. Inspect Evals' task uses someone else's copy, made before Google corrected a question.
DATA_URL = (
    "https://huggingface.co/datasets/google/simpleqa-verified"
    "/resolve/0dc97e0d28d8233463e005cdc4475cc2a13ba2dc/simpleqa_verified.csv"
)
DATA_SHA256 = "b5db21155444763543fe31b67e7cf28ce2bb225742a5b889421c5f182e2f92f5"
FIELDS = [
    "original_index",
    "problem",
    "answer",
    "topic",
    "answer_type",
    "multi_step",
    "requires_reasoning",
    "urls",
]
QUESTIONS = 1000
FLAGS = {"True": True, "False": False}


def _sample(row: dict[str, Any]) -> Sample:
    index = int(row["original_index"])
    return Sample(
        input=row["problem"],
        target=row["answer"],
        id=index,
        metadata={
            "original_index": index,
            "topic": row["topic"],
            "answer_type": row["answer_type"],
            "multi_step": FLAGS[row["multi_step"]],
            "requires_reasoning": FLAGS[row["requires_reasoning"]],
            "urls": row["urls"],
        },
    )


def simpleqa_verified_dataset() -> MemoryDataset:
    return pinned_dataset(
        "google/simpleqa-verified",
        DATA_URL,
        DATA_SHA256,
        "simpleqa_verified/simpleqa_verified.csv",
        FIELDS,
        QUESTIONS,
        _sample,
    )
