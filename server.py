"""Local Assist bridge. No assistant modules are imported in this process."""

import argparse
import json
import subprocess
import sys
import tempfile
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
MAX_SESSIONS = 64
MAX_TURNS = 12
IDLE_SECONDS = 900


def run_turn(message, history, verbosity):
    # An isolated bytecode path avoids stale imports even for same-size edits
    # made in the same second. The model remains resident in Ollama.
    with tempfile.TemporaryDirectory() as cache:
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                f"pycache_prefix={cache}",
                str(ROOT / "worker.py"),
            ],
            cwd=ROOT,
            input=json.dumps(
                dict(message=message, history=history, verbosity=verbosity)
            ),
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=270,
        )
    turn = json.loads(result.stdout)
    messages = turn["history"]
    starts = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if len(starts) > MAX_TURNS:
        messages = messages[:1] + messages[starts[-MAX_TURNS] :]
    return turn["response"], messages, turn["notes"]


class Server(ThreadingHTTPServer):
    def __init__(self, port=8765, verbosity=0):
        self.sessions = OrderedDict()
        self.lock = Lock()
        self.pending = {}
        self.last = {}
        self.reviewer = None
        self.verbosity = verbosity
        super().__init__(("127.0.0.1", port), Handler)

    def service_actions(self):
        # Called by serve_forever. No polling a model or sensors while idle.
        if not self.pending or (self.reviewer and self.reviewer.is_alive()):
            return
        if not self.lock.acquire(False):
            return
        try:
            due = [
                key for key, at in self.last.items() if monotonic() - at >= IDLE_SECONDS
            ]
            if not due:
                return
            key = min(due, key=self.last.get)
            notes = self.pending.pop(key)
            self.sessions.pop(key, None)
            self.last.pop(key)
            self.reviewer = Thread(target=maintain, args=(notes,))
            self.reviewer.start()
        finally:
            self.lock.release()


def maintain(notes):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "recall.py")],
        input=json.dumps(notes),
        text=True,
        cwd=ROOT,
    )
    if proc.returncode:
        print("Memory review failed", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, fmt, *args):
        if self.server.verbosity >= 2:
            super().log_message(fmt, *args)

    def reply(self, status, **data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/api/chat":
            return self.reply(404, error="Unknown path")
        if self.headers.get_content_type() != "application/json" or self.headers.get(
            "Origin"
        ):
            return self.reply(403, error="Local JSON clients only")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            message = data.get("message")
            key = data.get("conversation_id")
            if key is None or key == "":
                key = str(uuid4())
            if not isinstance(key, str) or len(key) > 256:
                raise ValueError
            if not isinstance(message, str) or not message.strip():
                raise ValueError
        except (ValueError, RecursionError, TimeoutError):
            return self.reply(400, error="Invalid chat request")

        # Serialise tool use and avoid queuing device actions beyond client timeouts.
        if not self.server.lock.acquire(timeout=10):
            return self.reply(503, error="Jarvis is busy")
        try:
            sessions = self.server.sessions
            if key not in sessions and len(sessions) >= MAX_SESSIONS:
                return self.reply(503, error="All session slots busy")
            answer, history, notes = run_turn(
                message, sessions.get(key, []), self.server.verbosity
            )
            sessions[key] = history
            sessions.move_to_end(key)
            self.server.pending.setdefault(key, []).extend(notes)
            self.server.last[key] = monotonic()
        except subprocess.TimeoutExpired:
            return self.reply(
                504, error="Worker timed out. Check device state before retrying."
            )
        except Exception as exc:
            print(f"Worker failure ({type(exc).__name__})", file=sys.stderr)
            return self.reply(
                500, error="Jarvis failed. Check device state before retrying."
            )
        finally:
            self.server.lock.release()
        self.reply(200, response=answer, conversation_id=key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-v", "--verbose", action="count", default=0)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with Server(args.port, args.verbose) as server:
        print(f"Jarvis listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
