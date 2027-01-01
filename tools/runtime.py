"""Diagnostic output shared by the CLI and worker."""

import sys

VERBOSITY = 0
MAX_TOOL_RESULT_LENGTH = 12000


def set_verbosity(level: int) -> None:
    global VERBOSITY
    VERBOSITY = level


def debug(message: str, level: int = 1) -> None:
    if VERBOSITY >= level:
        print(message, file=sys.stderr)
