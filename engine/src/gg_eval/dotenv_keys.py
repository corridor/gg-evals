"""What gg-eval takes from the .env of the folder it is started in."""

import os
from contextlib import suppress

from dotenv import dotenv_values, find_dotenv


def take_api_keys() -> None:
    """Sets the API keys in the nearest .env, from the current folder up, that aren't set already.

    Only those, as the file can come with a repository of anyone's: an address in it would have the user's own keys sent
    there, and other settings would change what gg-eval starts. claude_codex.py stops Inspect from loading it whole.
    """
    # One that can't be read has nothing to give.
    with suppress(OSError, ValueError):
        for name, value in dotenv_values(find_dotenv(usecwd=True), interpolate=False).items():
            if name.endswith("_API_KEY") and value:
                os.environ.setdefault(name, value)
