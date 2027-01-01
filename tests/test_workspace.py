import io
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import ollama
from PIL import Image

import assistant
from attachments import load_files
from tools.workspace import Workspace


class Terminal(io.StringIO):
    def fileno(self):
        return 0

    def isatty(self):
        return True


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.enterContext(patch("tools.workspace.termios.tcflush"))
        self.reviewer = self.enterContext(
            patch("tools.workspace.review_in_nvim", return_value=True)
        )
        self.enterContext(
            patch(
                "tools.workspace.os.read",
                side_effect=lambda *_: sys.stdin.readline().encode(),
            )
        )
        self.w = Workspace()
        self.path = Path("example file.md")
        self.path.write_bytes(b"One\r\nTwo\r\n")
        self.path.chmod(0o750)
        self.w.read(str(self.path))

    def change(self):
        return self.w.edit(str(self.path), "Three", "Two")

    def test_list_and_read(self):
        self.assertEqual(self.w.list()["directory"], os.getcwd())
        self.assertEqual(self.w.list()["entries"], [str(self.path)])
        self.assertEqual(self.w.read(str(self.path))["lines"], ["1: One", "2: Two"])

    def test_approval_per_change(self):
        with (
            patch("sys.stdin", Terminal("yes\n\n")),
            patch("sys.stderr", Terminal()) as terminal,
        ):
            self.assertTrue(self.change()["verified"])
            self.w.read(str(self.path))
            self.w.edit("other.md", "new", create=True)
            self.assertFalse(Path("other.md").exists())
            output = terminal.getvalue()
            self.assertEqual(self.reviewer.call_count, 2)
            _, diff, before, after = self.reviewer.call_args_list[0].args
            self.assertIn("-Two", diff)
            self.assertIn("+Three", diff)
            self.assertEqual(before, "One\r\nTwo\r\n")
            self.assertEqual(after, "One\r\nThree\r\n")
            self.assertNotIn("+Three", output)
            self.assertIn("/dev/null", self.reviewer.call_args.args[1])
            self.assertIn("git restore -p", output)
            self.assertEqual(output.count("git diff"), 2)
            self.assertEqual(self.path.read_bytes(), b"One\r\nThree\r\n")
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o750)

    def test_no_pipe_or_default_consent(self):
        for source in (
            io.StringIO("yes\n"),
            Terminal(""),
            Terminal("no\n"),
            Terminal("\n"),
        ):
            with patch("sys.stdin", source), patch("sys.stderr", Terminal()):
                w = Workspace()
                w.read(str(self.path))
                w.edit(str(self.path), "Three", "Two")
                self.assertTrue(w.declined)
                self.assertEqual(self.path.read_bytes(), b"One\r\nTwo\r\n")

    def test_no_review_no_approval(self):
        for failure in (FileNotFoundError("nvim"), None):
            self.reviewer.side_effect = failure
            self.reviewer.return_value = False
            with (
                patch("sys.stdin", Terminal("yes\n")) as source,
                patch("sys.stderr", Terminal()) as output,
            ):
                w = Workspace()
                w.read(str(self.path))
                w.replace(str(self.path), "new")
                self.assertTrue(w.declined)
                self.assertNotIn("Type yes", output.getvalue())
                self.assertEqual(source.tell(), 0)
                self.assertEqual(self.path.read_bytes(), b"One\r\nTwo\r\n")

    def test_external_edit(self):
        def save_elsewhere(*args):
            self.path.write_text("Other change")
            return True

        with patch("tools.workspace.approve", side_effect=save_elsewhere):
            self.assertIn("changed", self.change())
            self.assertEqual(self.path.read_text(), "Other change")

    def test_create_and_containment(self):
        with patch("tools.workspace.approve", return_value=True) as ask:
            w = Workspace()
            w.edit(str(self.path), "overwrite", create=True)
            w.edit(str(self.path), "three", "Two")
            Path("alias").symlink_to(self.path)
            for name in (
                "alias",
                "../other",
                "/etc/hosts",
                ".git/config",
                ".env",
                "home_assistant_api_key.txt",
            ):
                with self.assertRaises(ValueError):
                    w.edit(name, "x", create=True)
            ask.assert_not_called()
            self.assertTrue(w.edit("new.md", "hello", create=True)["verified"])
            self.assertEqual(Path("new.md").read_text(), "hello")

    def test_no_workspace_via_api(self):
        call = ollama.Message(
            role="assistant",
            tool_calls=[
                {
                    "function": {
                        "name": "workspace_edit",
                        "arguments": {
                            "path": "hidden",
                            "new_text": "test",
                            "create": True,
                        },
                    }
                }
            ],
        )
        answer = ollama.Message(role="assistant", content="done")
        with (
            patch.object(assistant, "generate", side_effect=[call, answer]) as model,
            patch("tools.workspace.approve") as ask,
            patch("assistant.recall.context", return_value=""),
        ):
            assistant.chat("test")
            ask.assert_not_called()
            self.assertFalse(Path("hidden").exists())
            self.assertFalse(
                any(
                    s["function"]["name"].startswith("workspace_")
                    for s in model.call_args.args[2]
                )
            )

    def test_attachments(self):
        Image.new("RGB", (4, 4)).save("sample.png")
        with zipfile.ZipFile("example.zip", "w") as z:
            z.write("sample.png")
            z.write(self.path)
        self.assertIn("sample.png", load_files(["example.zip"])[0])
        text, images = load_files([str(self.path), "example.zip::sample.png"])
        self.assertIn("One", text)
        self.assertTrue(images[0].startswith(b"\x89PNG"))
