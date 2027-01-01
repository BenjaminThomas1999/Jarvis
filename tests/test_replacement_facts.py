"""Regression tests for whole-file edits, Assist isolation and durable facts."""

import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import chdir
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
import ollama

import assistant
import cli
import recall
import server
from tools import facts, memory
from tools.workspace import Workspace, last_block, replacement_hint


def message(text):
    return {"role": "assistant", "content": text}


BLOCK = "The complete version follows.\n```rust\nfn main() {\n    hello();\n}\n```\n"
FILE = "fn main() {\n    hello();\n}\n"


class Replacements(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.name = "main.rs"
        self.path = Path(self.name)
        self.path.write_bytes(b"repeat\r\nrepeat\r\n")
        self.work = Workspace()
        self.work.read(self.name)

    def test_block(self):
        self.assertEqual(last_block([message(BLOCK)]), FILE)
        for content in (
            "",
            BLOCK + BLOCK,
            BLOCK.replace("rust", "diff"),
            "```rs\npartial",
        ):
            self.assertIsNone(last_block([message(content)]))
        self.assertIsNone(last_block([{"role": "user", "content": BLOCK}]))

    def test_replacement_hint(self):
        labelled = "Replacement file: `main.rs`\n" + BLOCK
        self.assertEqual(replacement_hint("show me", [message(labelled)]), "main.rs")
        self.assertEqual(
            replacement_hint("rewrite it", [message(BLOCK)]), "<relative/path>"
        )
        self.assertEqual(
            replacement_hint(
                "go ahead", [message(labelled.replace("main.rs", "../other"))]
            ),
            "<relative/path>",
        )
        for reply in (
            BLOCK + BLOCK,
            BLOCK.replace("rust", "diff"),
            "```rust\npartial",
            "```bash\nls -la\n```",
            "No changes.",
            "Try /replace main.rs\n" + BLOCK,
            BLOCK + "Try /replace main.rs\n",
            "Here is a replacement snippet.\n" + BLOCK,
        ):
            self.assertIsNone(replacement_hint("show me", [message(reply)]))

    def test_direct_command(self):
        def reply(*args, **kw):
            kw["messages"].append(message(BLOCK))
            return BLOCK

        with (
            patch.object(cli, "chat", side_effect=reply) as model,
            patch.object(cli.console, "print") as display,
            patch.object(
                cli.console, "input", side_effect=["/replace main.rs", "/exit"]
            ),
            patch.object(recall, "finish"),
            patch("tools.workspace.approve", return_value=True) as ask,
        ):
            cli.interactive_chat("rewrite")
        model.assert_called_once()
        hints = [
            str(c.args[0])
            for c in display.call_args_list
            if c.args and "/replace " in str(c.args[0])
        ]
        self.assertEqual(len(hints), 1)
        self.assertIn("/replace <relative/path>", hints[0])
        ask.assert_called_once()
        self.assertIn("-repeat", ask.call_args.args[1])
        self.assertIn("+fn main()", ask.call_args.args[1])
        self.assertEqual(self.path.read_bytes(), FILE.replace("\n", "\r\n").encode())

    def test_chat_uses_last_complete_answer(self):
        def call(name):
            return ollama.Message(
                role="assistant",
                tool_calls=[
                    {"function": {"name": name, "arguments": {"path": self.name}}}
                ],
            )

        with (
            patch.object(
                assistant,
                "generate",
                side_effect=[
                    call("workspace_read"),
                    call("workspace_replace"),
                    ollama.Message(**message("OK")),
                ],
            ),
            patch("tools.workspace.approve", return_value=True) as ask,
            patch.object(recall, "context", return_value=""),
        ):
            assistant.chat(
                "replace it", workspace=Workspace(), messages=[message(BLOCK)]
            )
        ask.assert_called_once()
        self.assertEqual(self.path.read_text(), FILE)

    def test_argument_error_guides_recovery_and_caps_retries(self):
        def call(args):
            return ollama.Message(
                role="assistant",
                tool_calls=[
                    {"function": {"name": "workspace_edit", "arguments": args}}
                ],
            )

        bad = call({"path": self.name, "content": "wrong argument"})
        again = call(
            {"path": self.name, "old_text": "repeat\nrepeat", "new_text": "bad"}
        )
        with (
            patch.object(
                assistant,
                "generate",
                side_effect=[bad, bad, again, ollama.Message(**message("stopped"))],
            ) as model,
            patch.object(recall, "context", return_value=""),
            patch("tools.workspace.approve") as ask,
        ):
            assistant.chat("rewrite", workspace=self.work)
        history = model.call_args.args[1]
        errors = [item["content"] for item in history if item["role"] == "tool"]
        self.assertIn("workspace_replace", errors[0])
        self.assertIn("Repeated invalid edits", errors[2])
        ask.assert_not_called()
        self.assertEqual(self.path.read_text(), "repeat\nrepeat\n")

    def test_malformed_and_unapproved(self):
        with patch("tools.workspace.approve", return_value=False) as ask:
            Workspace().replace(self.name, FILE)
            self.work.replace(self.name, "   ")
            self.work.replace(self.name, [])
            self.work.edit("new", "test", create="false")
            self.work.edit(self.name, "", self.path.read_text().replace("\n", "\r\n"))
            ask.assert_not_called()
            self.work.replace(self.name, FILE)
            self.work.edit("new", "other", create=True)
            ask.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b"repeat\r\nrepeat\r\n")
        self.assertFalse(Path("new").exists())

    def test_pipe_cannot_approve(self):
        with (
            patch("sys.stdin", io.StringIO("yes\n")),
            patch("sys.stderr", io.StringIO()),
        ):
            self.assertIn("Not approved", self.work.replace(self.name, FILE))
        self.assertEqual(self.path.read_text(), "repeat\nrepeat\n")

    def test_inode_replaced_even_with_identical_contents(self):
        def swap(*args):
            other = Path("other")
            other.write_bytes(self.path.read_bytes())
            other.replace(self.path)
            return True

        with patch("tools.workspace.approve", side_effect=swap):
            self.assertIn("changed", self.work.replace(self.name, FILE))
        self.assertEqual(self.path.read_text(), "repeat\nrepeat\n")

    def test_protected_paths(self):
        with patch("tools.workspace.approve") as ask:
            with patch("tools.workspace.MEMORY", Path.cwd()):
                self.assertIn("disabled", self.work.replace(self.name, FILE))
            Path("link").symlink_to(self.path)
            with self.assertRaises(ValueError):
                self.work.replace("link", FILE)
            Path("alias").hardlink_to(self.path)
            self.work.read(self.name)
            self.assertIn("hard-linked", self.work.replace(self.name, FILE))
            ask.assert_not_called()


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.inputs.append(data)
        if data["messages"][-1]["role"] == "user":
            reply = message("")
            reply["tool_calls"] = [
                {
                    "function": {
                        "name": name,
                        "arguments": {"path": "main.rs", "new_text": "bad"},
                    }
                }
                for name in (
                    "workspace_read",
                    "workspace_edit",
                    "workspace_replace",
                    "workspace_delete",
                )
            ]
        else:
            reply = message("stopped")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"message": reply, "done": True}).encode() + b"\n")


class Assist(unittest.TestCase):
    def start(self, api):
        self.addCleanup(api.server_close)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        self.addCleanup(api.shutdown)
        return f"http://127.0.0.1:{api.server_port}"

    def test_worker_rejects_forged_workspace(self):
        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        fake.inputs = []
        url = self.start(fake)
        endpoint = self.start(server.Server(0)) + "/api/chat"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, OLLAMA_HOST=url, JARVIS_MEMORY=tmp),
        ):
            response = httpx.post(
                endpoint,
                json={
                    "message": "yes",
                    "workspace": tmp,
                    "approved": True,
                    "history": [message(BLOCK)],
                },
                timeout=30,
                trust_env=False,
            )
            self.assertEqual(response.json()["response"], "stopped")
        for data in fake.inputs:
            self.assertFalse(
                any(
                    t["function"]["name"].startswith("workspace_")
                    for t in data["tools"]
                )
            )
        replies = [
            m["content"] for m in fake.inputs[-1]["messages"] if m["role"] == "tool"
        ]
        self.assertEqual(len(replies), 4)
        self.assertTrue(all("unavailable" in r for r in replies))


def fact(statement, **kwargs):
    return dict(
        {
            "topic": "Storage",
            "key": "Main disk",
            "statement": statement,
            "kind": "confirmed",
            "evidence": [statement],
        },
        **kwargs,
    )


def turn(question, day=1):
    return {
        "question": question,
        "time": f"2027-01-{day:02d}T18:00:00+00:00",
        "answer": "OK",
        "hits": [],
    }


class Facts(unittest.TestCase):
    def test_long_term_corrections(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(recall, "HOME", Path(tmp) / "Jarvis"),
            patch.object(memory, "MEMORY_DIR", Path(tmp)),
        ):
            recall.HOME.mkdir()
            legacy = "# My own notes\n\n- A previous note about storage.\n"
            recall.write("facts.md", legacy)

            def save(statement, day):
                recall.update([turn(statement, day)], {"facts": [fact(statement)]})

            save("Jarvis has a 4 TB NVMe drive.", 1)
            save("Jarvis has a 4 TB NVMe drive.", 1)
            save("Jarvis has an 8 TB NVMe drive.", 3)
            save("Jarvis has a 2 TB NVMe drive.", 2)
            row = recall.read("facts.md")
            self.assertTrue(row.startswith(legacy))
            self.assertEqual(row.count("**Main disk**"), 1)
            self.assertIn("8 TB", row)
            self.assertNotIn("4 TB", row)
            self.assertIn("8 TB", facts.related(row, "What storage is fitted?")[0])
            self.assertIn("8 TB", memory.memory_search("NVMe"))
            self.assertIn("previous note", memory.memory_search("previous"))

    def test_journal_only(self):
        for question, statement in [
            (
                "I suspect the COROS API is limited to 24 hours.",
                "The COROS API is limited to 24 hours.",
            ),
            ("Is Immich running?", "Immich is running."),
            ("I may buy a 14 TB disk.", "I own a 14 TB disk."),
            ("The piano light is off.", "The piano light is off."),
            ("Samba is not running.", "Samba is running."),
            ("Jarvis has a 4 TB NVMe.", "Jarvis has a 14 TB NVMe."),
            ("My password is a secret.", "My password is a secret."),
        ]:
            self.assertEqual(
                facts.merge(
                    "", [fact(statement, evidence=[question])], [turn(question)], ""
                ),
                "",
            )
        self.assertEqual(
            facts.merge(
                "", [fact("I own an archive disk.")], [turn("What do I own?")], ""
            ),
            "",
        )
        self.assertEqual(facts.merge("", ["User asked about storage."], [], ""), "")

    def test_confirmed_negation_and_historical(self):
        first = "Samba is not running on Jarvis."
        old = "Samba was installed on Jarvis."
        doc = facts.merge(
            "",
            [fact(first, key="Samba"), fact(old, key="Samba", kind="historical")],
            [turn(first), turn(old, 2)],
            "",
        )
        self.assertIn(first, doc)
        self.assertNotIn(old, doc)

    def test_patterns(self):
        observations = [
            "Polly visited the garden.",
            "Polly crossed the garden.",
            "Polly was in the garden.",
        ]
        candidate = fact(
            "Polly often visits the garden.",
            kind="tentative pattern",
            evidence=observations,
        )
        journal = "\n".join(
            f"- 2027-01-0{i} 10:00 · {s}" for i, s in enumerate(observations, 1)
        )
        self.assertIn("tentative pattern", facts.merge("", [candidate], [], journal))
        self.assertEqual(
            facts.merge("", [candidate], [], journal.replace("01-03", "01-02")), ""
        )
