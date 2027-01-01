import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ollama
from PIL import Image

import assistant
import cli
import recall
import server
from tools import frigate, home_assistant, runtime
from tools.coros import parse, records, report, saved, training_log
from tools.source import source_read


def turn(**changes):
    return {
        "time": "2027-01-01T12:00:00+00:00",
        "hits": [],
        "answer": "Done",
        "question": "Lights",
        **changes,
    }


class Notebook(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        change = patch.object(recall, "HOME", Path(temp.name) / "Jarvis")
        change.start()
        self.addCleanup(change.stop)

    def test_size_and_usage(self):
        recall.update(
            [turn()] * 70,
            {"shortcuts": [{"key": "downstairs lights", "value": "light.hall"}]},
        )
        hits = []
        text = recall.context("downstairs lights", hits)
        self.assertIn("light.hall", text)
        self.assertEqual(recall.cache()["downstairs lights"]["uses"], 0)
        statement = "Our hallway has a Zigbee light."
        recall.update(
            [turn(hits=hits, question=statement)],
            {
                "facts": [
                    dict(
                        topic="Lighting",
                        key="Hall",
                        kind="confirmed",
                        statement=statement,
                        evidence=[statement],
                    )
                ]
            },
        )
        self.assertEqual(recall.cache()["downstairs lights"]["uses"], 1)
        self.assertIn(statement, recall.read("facts.md"))
        self.assertLessEqual(len(recall.read("journal.md")), 3600)
        data = recall.pack(
            {str(i): dict(value="£" * 400, uses=i, last=1) for i in range(100)}
        )
        self.assertLessEqual(len(data.encode()), 32768)
        self.assertIn("99", json.loads(data))
        recall.update([turn()], {"forget": ["downstairs lights"]})
        self.assertFalse(recall.cache())

    def test_readonly(self):
        with self.assertRaises(ValueError):
            recall.write("../Ella/test.md", "x")
        other = recall.HOME.parent / "Ben"
        other.mkdir()
        recall.HOME.symlink_to(other)
        with self.assertRaises(ValueError):
            recall.update([turn()], {})
        self.assertFalse(list(other.iterdir()))

    def test_after_answer(self):
        order = []
        with (
            patch.object(
                cli.console, "print", side_effect=lambda *args: order.append("print")
            ),
            patch.object(cli, "chat", return_value="answer"),
            patch.object(
                recall, "finish", side_effect=lambda _: order.append("review")
            ),
            patch.object(cli, "close_clients"),
            patch("sys.argv", ["jarvis", "test"]),
        ):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(order, ["print", "review"])

    def test_chat_exit(self):
        order = []
        with (
            patch.object(
                cli.console, "input", side_effect=["first", "second", "/exit"]
            ),
            patch.object(cli.console, "print"),
            patch.object(
                cli,
                "chat",
                side_effect=lambda *args, **kw: order.append("answer") or "ok",
            ),
            patch.object(
                recall, "finish", side_effect=lambda _: order.append("review")
            ),
        ):
            cli.interactive_chat()
        self.assertEqual(order, ["answer", "answer", "review"])

    def test_idle(self):
        with server.Server(0) as api, patch.object(server, "maintain") as review:
            api.last["a"] = 1
            api.pending["a"] = [turn()]
            with patch.object(server, "monotonic", return_value=900):
                api.service_actions()
            review.assert_not_called()
            with patch.object(server, "monotonic", return_value=901):
                api.service_actions()
            api.reviewer.join()
            review.assert_called_once_with([turn()])

    def test_escalation(self):
        first = ollama.Message(
            role="assistant",
            tool_calls=[{"function": {"name": "escalate", "arguments": {}}}],
        )
        last = ollama.Message(role="assistant", content="OK")
        notes = []
        with patch.object(assistant, "generate", side_effect=[first, last]) as gen:
            self.assertEqual(assistant.chat("test", notes=notes), "OK")
            self.assertEqual(
                [a.args[0] for a in gen.call_args_list],
                [assistant.FAST, assistant.SMART],
            )
        self.assertFalse(recall.HOME.exists())
        self.assertEqual(len(notes), 1)

    def test_verbose(self):
        packet = SimpleNamespace(
            message=ollama.Message(
                role="assistant", thinking="local trace", content="ok"
            )
        )
        with (
            patch.object(ollama, "chat", return_value=[packet]),
            patch.object(runtime, "VERBOSITY", 1),
            redirect_stderr(io.StringIO()) as buf,
        ):
            result = assistant.generate("test", [], [])
            self.assertEqual(result.content, "ok")
            self.assertIn("local trace", buf.getvalue())
            self.assertFalse(result.thinking)


class Features(unittest.TestCase):
    def test_source(self):
        self.assertIn(
            "tools/home_assistant.py:",
            source_read(query="HA_ALLOWED_SERVICES", path="tools/home_assistant.py"),
        )
        self.assertIn("Unknown", source_read("../.env"))
        self.assertIn("Unknown", source_read("home_assistant_api_key.txt"))

    def test_event(self):
        event = {
            "id": "123",
            "camera": "kitchen_1",
            "label": "dog",
            "sub_label": ["Polly", 0.87],
            "entered_zones": ["hallway_zone"],
        }
        with patch.object(frigate, "sample", return_value=[event]):
            data = frigate.frigate_search(
                name="Polly", live_seconds=3, zone="hallway_zone"
            )
            self.assertEqual(data["events"][0]["confidence"], 0.87)

    def test_snapshot(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(frigate, "CLIPS", Path(tmp)),
            patch.object(ollama, "chat") as vision,
        ):
            Image.new("RGB", (100, 100)).save(Path(tmp) / "living_room-1.jpg")
            frigate.frigate_snapshot("living_room", "1")
            self.assertTrue(
                vision.call_args.kwargs["messages"][1]["images"][0].startswith(
                    b"\xff\xd8"
                )
            )
            frigate.frigate_snapshot("../foo", "1")
            vision.assert_called_once()

    def test_running(self):
        today = date.today().isoformat()
        activity = f"1. Running — {today}\nDuration: 0:25:00 | Distance: 5.00 km\nAverage Heart Rate: 142 bpm\nTraining Load: 66"
        rows = [parse(*x) for x in records(activity)]
        log = training_log(training_log("", rows), rows)
        self.assertEqual(len(saved(log)), 1)
        self.assertEqual(
            report(saved(log), 365)["periods"][0]["median_pace_by_5bpm_band"][140],
            ["5:00", 1],
        )
        self.assertIn("66", log)

    def test_mismatch(self):
        before = [{"entity_id": "light.room", "state": "off"}]
        with patch.object(
            home_assistant, "ha_request", side_effect=[before, [], before]
        ):
            response = json.loads(
                home_assistant.ha_call_service("light", "turn_on", "light.room")
            )
            self.assertTrue(response["accepted"])
            self.assertFalse(response["verification"][0]["matched"])
