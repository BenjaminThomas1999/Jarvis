"""Local fixtures exercising real MQTT wire parsing and FIT decoding."""

import json
import os
import socket
import struct
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fitdecode.utils import compute_crc

from tools.coros import fit_runs
from tools.frigate import sample


class Inputs(unittest.TestCase):
    def test_mqtt(self):
        def broker(sock):
            conn, _ = sock.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(3)
                stream.read(stream.read(2)[1])
                conn.sendall(bytes([32, 2, 0, 0]))
                sub = stream.read(stream.read(2)[1])
                topic = b"frigate/events"
                self.assertIn(topic, sub)
                conn.sendall(bytes([144, 3]) + sub[:2] + bytes([0]))
                for phase in ("new", "end"):
                    event = dict(
                        type=phase,
                        after=dict(
                            id="123", camera="living_room", label="cat", phase=phase
                        ),
                    )
                    body = (
                        struct.pack(">H", len(topic))
                        + topic
                        + json.dumps(event).encode()
                    )
                    conn.sendall(bytes([48, len(body)]) + body)
                stream.read(2)

        with socket.socket() as sock, ThreadPoolExecutor() as pool:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(4)
            sock.listen()
            future = pool.submit(broker, sock)
            with patch.dict(
                os.environ, {"MQTT_PORT": str(sock.getsockname()[1]), "MQTT_USER": ""}
            ):
                events = sample(1)
            future.result()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["phase"], "end")

    def test_fit(self):
        fields = bytes([5, 1, 0, 2, 4, 134, 9, 4, 134, 8, 4, 134, 16, 1, 2])
        definition = struct.pack("<BBBHB", 64, 0, 0, 18, 5) + fields
        body = definition + struct.pack(
            "<BBIIIB", 0, 1, 1150000000, 500000, 1500000, 144
        )
        header = struct.pack("<BBHI4s", 12, 16, 2100, len(body), b".FIT")
        data = header + body
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "run.fit").write_bytes(
                data + struct.pack("<H", compute_crc(data))
            )
            rows = fit_runs(tmp)
            self.assertEqual(rows[0]["pace"], "5:00")
            self.assertEqual(rows[0]["bpm"], 144)
