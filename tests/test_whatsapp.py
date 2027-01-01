"""Local fixtures only. No pairing, phone or Ollama server required."""

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
import ollama

import assistant
import cli
import recall
from tools import TOOL_FUNCTIONS, TOOLS
from tools import whatsapp as wa


def call(name, **args):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": args}}],
    }


class Inbox(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "messages.db"
        self.enterContext(patch.object(wa, "INBOX", path))
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE messages(chat TEXT, id TEXT, sender TEXT, name TEXT, sent INTEGER, kind TEXT, body TEXT);
                CREATE TABLE rooms(chat TEXT PRIMARY KEY, title TEXT);
                CREATE TABLE status(id INTEGER, online INTEGER, heartbeat INTEGER, started INTEGER);
                INSERT INTO status VALUES(1,1,unixepoch(),unixepoch()-60);
                INSERT INTO rooms VALUES ('1@g.us','Wedding');
            """)
            now = int(time.time())
            db.executemany(
                "INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                [
                    ("1@g.us", "1", "sender", "Zoë", now, "text", "Confirm the venue"),
                    ("person", "2", "person", "Sam", now - 86440, "image", "cake"),
                    (
                        "person",
                        "3",
                        "person",
                        "Sam",
                        now - 86400 * 31,
                        "text",
                        "Expired",
                    ),
                ],
            )
            db.commit()

    def test_filters_and_read_only(self):
        data = wa.search(chat="wed", sender="ZOË", query="VENUE")
        self.assertEqual(data["messages"][0]["chat"], "Wedding")
        self.assertTrue(data["connected"])
        self.assertEqual(len(wa.search(hours=720, sender="Sam")["messages"]), 1)
        self.assertFalse(wa.search(query="' OR 1=1 --")["messages"])
        with closing(wa.open_inbox()) as db:
            db.execute("PRAGMA query_only=OFF")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM messages")
        with self.assertRaises(ValueError):
            wa.search(hours=721)

    def test_continuation(self):
        with closing(sqlite3.connect(wa.INBOX)) as db:
            db.execute(
                "UPDATE messages SET body=? WHERE id='1'", ("a" * 1800 + "final",)
            )
            db.commit()
        first = wa.search()["messages"][0]
        second = wa.search(row=first["row"], start=first["next_char"])["messages"][0]
        self.assertEqual(second["text"], "final")
        self.assertIsNone(second["next_char"])

    def test_registry(self):
        self.assertNotIn("whatsapp_search", TOOL_FUNCTIONS)
        self.assertNotIn("whatsapp_search", str(TOOLS))
        with (
            patch.object(
                assistant,
                "generate",
                side_effect=[
                    ollama.Message(**call("whatsapp_search")),
                    ollama.Message(role="assistant", content="Stopped"),
                ],
            ),
            patch.object(recall, "context", return_value=""),
            patch.object(wa, "search") as read,
        ):
            assistant.chat("read my inbox")
            read.assert_not_called()

    def client(self, results):
        def handler(request):
            data = json.loads(request.content)
            self.assertEqual(str(request.url), "http://127.0.0.1:11434/api/chat")
            self.assertEqual(data["tools"], [wa.SEARCH])
            self.requests.append(data)
            return httpx.Response(200, json={"message": results.pop(0)})

        self.requests = []
        return self.enterContext(
            httpx.Client(
                base_url="http://127.0.0.1:11434",
                transport=httpx.MockTransport(handler),
            )
        )

    def test_private_turn(self):
        client = self.client(
            [
                call("whatsapp_search", chat="Wedding"),
                {"role": "assistant", "content": "Check the venue."},
            ]
        )
        memory = []
        result = wa.answer(client, "What was arranged?", memory, False)
        self.assertIn("Confirm the venue", self.requests[-1]["messages"][-1]["content"])
        self.assertNotIn("Confirm the venue", str(memory))
        self.assertEqual(result, "Check the venue.")

    def test_no_actions(self):
        for name in (
            "send_message",
            "ha_call_service",
            "workspace_edit",
            "web_fetch",
            "memory_search",
            "mark_read",
        ):
            client = self.client([call(name)])
            self.assertIn("Blocked", wa.answer(client, "send", [], False))

    def test_cli_bypasses_review(self):
        with (
            patch("sys.argv", ["jarvis", "--whatsapp", "-c"]),
            patch.object(wa, "run", return_value=0) as run,
            patch.object(recall, "finish") as review,
            patch.object(cli, "chat") as normal,
        ):
            self.assertEqual(cli.main(), 0)
            run.assert_called_once()
            normal.assert_not_called()
            review.assert_not_called()
