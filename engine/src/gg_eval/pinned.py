"""An eval's questions, from a published file that is always the same one, byte for byte."""

import csv
from collections.abc import Callable
from io import StringIO
from typing import Any

from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.util import download


class DatasetError(Exception):
    pass


def pinned_dataset(
    name: str,
    url: str,
    sha256: str,
    kept_as: str,
    fields: list[str],
    questions: int,
    sample: Callable[[dict[str, Any]], Sample],
) -> MemoryDataset:
    """The dataset called `name`, from the CSV file at `url`, which is kept in Inspect Evals' cache.

    The datasets package would take a folder of the dataset's name in the current one, or a copy it had kept, for it.
    """
    from inspect_evals.constants import INSPECT_EVALS_CACHE_PATH

    kept = INSPECT_EVALS_CACHE_PATH / kept_as
    try:
        # Only downloads it when the file kept from before isn't there or isn't the same.
        data = download(url, sha256, kept).read_bytes()
    except Exception as err:
        # A download that was tried again and again says why in its cause.
        why = err.__cause__ or err
        raise DatasetError(f"Couldn't get the questions of {name}: {type(why).__name__}: {why}") from None
    rows = csv.DictReader(StringIO(data.decode("utf-8"), newline=""))
    try:
        samples = [sample(row) for row in rows] if rows.fieldnames == fields else []
    except (KeyError, TypeError, ValueError):
        # A value that isn't of the kind its field has.
        samples = []
    if len(samples) != questions or len({s.id for s in samples}) != questions:
        raise DatasetError(f"The file of {name}, {kept}, doesn't hold its {questions} questions.")
    return MemoryDataset(samples, name=name, location=name)
