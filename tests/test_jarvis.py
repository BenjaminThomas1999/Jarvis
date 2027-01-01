"""Offline checks. No real model or Home Assistant required."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from tools import TOOL_FUNCTIONS, TOOLS, memory, web
from tools import home_assistant as ha


class Tools(unittest.TestCase):
    def test_registry(self):
        self.assertEqual({t["function"]["name"] for t in TOOLS}, set(TOOL_FUNCTIONS))
        self.assertEqual(len(TOOLS), 10)

    def test_web(self):
        with (
            httpx.Client(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(200, json={"results": [{"title": "News"}]})
                )
            ) as client,
            patch.object(web, "HTTP", client),
        ):
            self.assertEqual(json.loads(web.web_search("test"))[0]["title"], "News")
        parser = web.TextExtractor()
        parser.feed("<script>hidden</script><p>visible</p>")
        self.assertEqual(parser.get_text(), "visible")

    def test_memory(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(memory, "MEMORY_DIR", Path(tmp)),
        ):
            Path(tmp, "Ben").mkdir()
            Path(tmp, "Ben", "test.md").write_text("# Notes\nZigbee lighting")
            self.assertIn("Zigbee lighting", memory.memory_search("zigbee"))

    @patch.object(ha, "ha_request")
    def test_permissions(self, request):
        for args in [
            ("lock", "unlock", "lock.front"),
            ("light", "turn_on", "switch.test"),
        ]:
            self.assertIn("Rejected", ha.ha_call_service(*args))
        request.assert_not_called()

    @patch.object(ha, "ha_request")
    def test_notify(self, request):
        request.return_value = []
        ha.ha_call_service(
            "notify", "mobile_app_test", service_data={"message": "test"}
        )
        request.assert_called_once_with(
            "POST", "/api/services/notify/mobile_app_test", json={"message": "test"}
        )

    @patch.object(ha, "ha_request")
    def test_todo(self, request):
        request.side_effect = [[{"entity_id": "todo.test"}], {"service_response": {}}]
        answer = ha.ha_call_service("todo", "get_items", "todo.test")
        self.assertTrue(json.loads(answer)["accepted"])
        self.assertEqual(
            request.call_args.kwargs["params"], {"return_response": "true"}
        )


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
            "messages"
        ]
        count = sum(m["role"] == "user" for m in messages)
        answer = dict(role="assistant", content="")
        if messages[-1]["role"] == "user":
            answer["tool_calls"] = [
                {"function": {"name": "memory_search", "arguments": {"query": "x"}}}
            ]
        else:
            answer["content"] = (
                f"{count} {messages[-1]['content']} {messages[0]['content'].splitlines()[0]}"
            )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"done": True, "message": answer}).encode() + b"\n")


class Integration(unittest.TestCase):
    def start(self, instance):
        self.addCleanup(instance.server_close)
        threading.Thread(target=instance.serve_forever, daemon=True).start()
        self.addCleanup(instance.shutdown)
        return f"http://127.0.0.1:{instance.server_port}"

    def test_live_changes(self):
        model = self.start(ThreadingHTTPServer(("127.0.0.1", 0), FakeModel))
        url = self.start(server.Server(0)) + "/api/chat"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"OLLAMA_HOST": model}),
            patch.object(server, "ROOT", Path(tmp)),
            httpx.Client(trust_env=False, timeout=30) as client,
        ):
            root = Path(tmp)
            src = Path(__file__).resolve().parents[1]
            for name in (
                "assistant.py",
                "worker.py",
                "cli.py",
                "settings.py",
                "recall.py",
            ):
                shutil.copy(src / name, root)
            shutil.copytree(
                src / "tools",
                root / "tools",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            shutil.copytree(src / "prompts", root / "prompts")
            os.environ["JARVIS_MEMORY"] = str(root / "notes")

            def edit(value):
                (root / "tools/memory.py").write_text(
                    f'def memory_search(query): return "{value}"\n'
                )
                (root / "prompts/system_prompt.md").write_text("prompt-" + value)

            def ask(key=None):
                r = client.post(url, json={"message": "test", "conversation_id": key})
                r.raise_for_status()
                return r.json()

            edit("one")
            first = ask()
            self.assertEqual(first["response"], "1 one prompt-one")
            edit("two")
            second = ask(first["conversation_id"])
            self.assertEqual(second["response"], "2 two prompt-two")
            self.assertEqual(ask()["response"], "1 two prompt-two")
            self.assertEqual(client.post(url, json={}).status_code, 400)
            cli = subprocess.run(
                [sys.executable, str(root / "cli.py"), "test"],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertIn("1 two prompt-two", cli.stdout)
