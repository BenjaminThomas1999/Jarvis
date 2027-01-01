"""Binary stdin, session behaviour and journal regression checks."""

import io
import json
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import cli
import recall
from attachments import load_files


def entry(minute):
    return dict(
        time=f"2027-01-01T18:{minute}:05+00:00",
        hits=[],
        question="Test",
        answer="The light is on.",
    )


class Journal(unittest.TestCase):
    def test_narrative(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(recall, "HOME", folder))
        previous = "- 2027-01-01T18:06:33+00:00 · Earlier entry."
        (folder / "journal.md").write_text(previous + "\n")
        result = dict(
            entries=[
                {
                    "through": 2,
                    "story": "I could reach the cameras. The lights still needed a working token.",
                },
                {
                    "through": 3,
                    "story": "With access restored, I switched on the light.",
                },
            ],
            shortcuts=[{"key": "light", "value": "light.dining_room"}],
            facts=[
                dict(
                    topic="Lights",
                    key="Hall",
                    kind="confirmed",
                    statement="The hall uses Zigbee.",
                    evidence=["The hall uses Zigbee."],
                )
            ],
            forget=[],
        )
        with patch.object(recall.ollama, "Client") as factory:
            model = factory.return_value.chat
            model.return_value = SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(result))
            )
            recall.finish(
                [
                    dict(entry(10), question="The hall uses Zigbee."),
                    entry(11),
                    entry(12),
                ]
            )
            args = model.call_args.kwargs
            self.assertIn("entries", args["format"]["properties"])
            self.assertIn(previous, args["messages"][1]["content"])
        lines = recall.read("journal.md").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], previous)
        self.assertIn("18:10–18:11", lines[1])
        self.assertIn("With access restored", lines[2])
        self.assertIn("light", recall.cache())
        self.assertIn("The hall uses Zigbee.", recall.read("facts.md"))

    def test_partial_result(self):
        summaries = recall.journal_lines(
            [entry(10), entry(11)], [{"through": 1, "story": "The test began."}]
        )
        self.assertIn("The light is on.", summaries[1])
        self.assertNotIn("Asked", summaries[1])
        self.assertNotIn(
            "windows", recall.sync_story("Parsed 0 records. Check windows: []", [])
        )
        self.assertFalse(recall.sentence("password=secret"))

    def test_full_sentences(self):
        self.assertEqual(
            recall.sentence("A complete thought. " + "word " * 200),
            "A complete thought.",
        )


class Pipes(unittest.TestCase):
    def test_clipboard(self):
        for kind in ("PNG", "JPEG", "WEBP"):
            blob = io.BytesIO()
            Image.new("RGB", (25, 12)).save(blob, kind)
            _, images = load_files([], blob.getvalue() + b"\n")
            self.assertEqual(Image.open(io.BytesIO(images[0])).size, (25, 12))

    def test_combined(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "one.md")
            f.write_text("One")
            text, images = load_files([str(f)], "Two £".encode())
            self.assertIn("One", text)
            self.assertIn("Two £", text)
            self.assertFalse(images)

    def test_cli(self):
        stream = io.TextIOWrapper(io.BytesIO(b"diagnostic message"))
        with (
            patch.object(sys, "stdin", stream),
            patch.object(sys, "argv", ["jarvis", "Explain this"]),
            patch.object(cli, "chat", return_value="ok") as chat,
            patch.object(cli.console, "print"),
            patch.object(cli, "close_clients"),
            patch.object(recall, "finish"),
        ):
            self.assertEqual(cli.main(), 0)
            self.assertIn("diagnostic message", chat.call_args.kwargs["attachments"][0])
            self.assertEqual(chat.call_args.args[0], "Explain this")

    def test_archive(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as out:
            out.writestr("test.txt", "never auto-load")
        t = io.BytesIO()
        with tarfile.open(fileobj=t, mode="w:gz") as out:
            out.addfile(tarfile.TarInfo("test.txt"))
        for content in [t, z]:
            text, _ = load_files([], content.getvalue())
            self.assertIn("test.txt", text)
            self.assertNotIn("never auto-load", text)

    def test_bad_input(self):
        for data in (bytes([0]), b"x" * 12001):
            with self.assertRaises(ValueError):
                load_files([], data)
