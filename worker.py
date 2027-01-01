"""Serve one turn. Only the server supplies history on stdin."""

import json
import sys

from assistant import chat
from tools import close_clients
from tools.runtime import set_verbosity


def main():
    request = json.load(sys.stdin)
    set_verbosity(request["verbosity"])
    history = request["history"]
    notes = []
    try:
        response = chat(request["message"], messages=history, notes=notes)
        if not response.strip():
            raise ValueError("Empty model response")
        json.dump(
            {"response": response, "history": history, "notes": notes}, sys.stdout
        )
    finally:
        close_clients()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Jarvis worker failed ({type(exc).__name__})", file=sys.stderr)
        sys.exit(1)
