"""Explicit CLI-only inbox. This module is never added to the shared tool registry."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

import httpx

from settings import ROOT

from . import tool
from .runtime import debug

INBOX = Path("/var/lib/jarvis-whatsapp/inbox/messages.db")
SEARCH = tool(
    "whatsapp_search",
    "Read recent incoming messages. Optional literal text, sender or chat name filters. "
    "Use hours for a rolling time window and offset for the next page. "
    "To continue a long text use its row and next_char as start with the same hours.",
    {
        "query": {"type": "string"},
        "sender": {"type": "string"},
        "chat": {"type": "string"},
        "hours": {"type": "integer", "minimum": 1, "maximum": 720},
        "offset": {"type": "integer", "minimum": 0},
        "row": {"type": "integer", "minimum": 1},
        "start": {"type": "integer", "minimum": 0},
    },
    [],
)


def timestamp(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def open_inbox():
    db = sqlite3.connect(INBOX.as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.create_function("fold", 1, str.casefold)
    return db


def search(query="", sender="", chat="", hours=24, offset=0, row=None, start=0):
    if not all(isinstance(s, str) and len(s) <= 200 for s in (query, sender, chat)):
        raise ValueError("Filters must be short strings")
    if (
        type(hours) is not int
        or not 1 <= hours <= 720
        or type(offset) is not int
        or not 0 <= offset <= 100000
        or (row is not None and (type(row) is not int or not 0 < row < 2**63))
        or type(start) is not int
        or not 0 <= start < 2**31
        or (start and row is None)
    ):
        raise ValueError("Invalid time range or offset")
    now = int(time.time())
    with closing(open_inbox()) as db:
        online, heartbeat, started = db.execute(
            "SELECT online, heartbeat, started FROM status WHERE id=1"
        ).fetchone()
        rows = db.execute(
            """
        SELECT sent, coalesce(nullif(m.name,''),sender), coalesce(nullif(r.title,''),
          CASE WHEN m.chat LIKE '%@g.us' THEN m.chat ELSE coalesce(nullif(m.name,''),sender) END),
          kind, substr(body,?,1800), length(body)>?, m.rowid
        FROM messages m LEFT JOIN rooms r ON r.chat=m.chat
        WHERE sent BETWEEN ? AND ? AND (? IS NULL OR m.rowid=?)
          AND instr(fold(body),?)
          AND instr(fold(m.name || ' ' || sender),?)
          AND instr(fold(coalesce(r.title,'') || ' ' || m.chat ||
              CASE WHEN m.chat LIKE '%@g.us' THEN '' ELSE ' ' || m.name END),?)
        ORDER BY sent DESC,m.rowid DESC LIMIT 41 OFFSET ?
        """,
            (
                start + 1,
                start + 1800,
                now - hours * 3600,
                now,
                row,
                row,
                query.casefold(),
                sender.casefold(),
                chat.casefold(),
                offset,
            ),
        )
        items = []
        size = 0
        more = False
        for sent, name, room, kind, body, truncated, number in rows:
            item = {
                "time": timestamp(sent),
                "sender": name[:100],
                "chat": room[:120],
                "kind": kind,
                "text": body,
                "row": number,
                "next_char": start + 1800 if truncated else None,
            }
            size += len(json.dumps(item, ensure_ascii=False))
            if items and (size > 8500 or len(items) >= 40):
                more = True
                break
            items.append(item)
    return {
        "connected": bool(online and now - 90 <= heartbeat <= now),
        "last_heartbeat": timestamp(heartbeat) if heartbeat else None,
        "collection_started": timestamp(started),
        "hours": hours,
        "messages": items,
        "next_offset": offset + len(items) if more else None,
    }


def answer(client, question, history, smart):
    prompt = (
        (ROOT / "prompts/whatsapp.md").read_text()
        + "\nLocal time "
        + timestamp(time.time())
    )
    request = {"role": "user", "content": question}
    messages = [{"role": "system", "content": prompt}, *history[-6:], request]
    # A separate dispatcher. Never pass the normal tool registry, credentials or memory.
    model = "Jarvis-Smart" if smart else "Jarvis-Fast"
    calls = 0
    results = 0
    stale = False
    for _ in range(7):
        data = {"model": model, "messages": messages, "stream": False, "think": False}
        if calls < 6:
            data["tools"] = [SEARCH]
        reply = client.post("/api/chat", json=data)
        reply.raise_for_status()
        msg = reply.json()["message"]
        actions = msg.get("tool_calls") or []
        if not actions:
            result = msg.get("content", "").strip()
            if not result:
                raise ValueError("Empty model reply")
            if not results:
                result = "No inbox search was performed this turn. " + result
            elif stale:
                result = (
                    "Receiver offline or heartbeat stale. Results may be incomplete.\n"
                    + result
                )
            history.extend([request, {"role": "assistant", "content": result}])
            del history[:-6]
            return result
        if len(actions) > 6 - calls:
            break
        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content", ""),
                "tool_calls": actions,
            }
        )
        for action in actions:
            fn = action["function"]
            if fn.get("name") != "whatsapp_search":
                return "Blocked. Only local WhatsApp inbox search is available in this session."
            calls += 1
            debug("[WhatsApp] Reading local inbox")
            try:
                output = search(**fn.get("arguments", {}))
                results += 1
                stale |= not output["connected"]
            except (ValueError, TypeError):
                output = {
                    "error": "Use short literal filters, hours 1–720 and a non-negative offset."
                }
            messages.append(
                {
                    "role": "tool",
                    "tool_name": "whatsapp_search",
                    "content": json.dumps(output, ensure_ascii=False),
                }
            )
            # Bound context while retaining the most recent results.
            for old in messages[:-3]:
                if (
                    old["role"] == "tool"
                    and sum(len(m["content"]) for m in messages) > 27000
                ):
                    old["content"] = "[older page omitted]"
    return "Search limit reached. Narrow the sender, chat or time window."


def run(console, question, interactive, smart):
    history = []
    if not interactive and not question:
        question = "Summarise incoming WhatsApp messages from the past 24 hours, highlighting requests and deadlines."
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:11434",
            trust_env=False,
            follow_redirects=False,
            timeout=180,
        ) as client:
            while True:
                if question:
                    with console.status("Reading WhatsApp inbox…"):
                        result = answer(client, question, history, smart)
                    # No terminal escapes, active hyperlinks or Rich markup from message content.
                    text = "".join(c for c in result if c.isprintable() or c in "\n\t")
                    console.print(text, markup=False, emoji=False, highlight=False)
                if not interactive:
                    return 0
                question = console.input("[green]WhatsApp[/green] > ").strip()
                if question.casefold() in {"/quit", "/exit", "exit", "quit"}:
                    return 0
                if question.casefold() == "/clear":
                    history.clear()
                    question = ""
    except (EOFError, KeyboardInterrupt):
        return 0
    except sqlite3.Error:
        console.print(
            "Inbox unavailable. Check jarvis-whatsapp.service and read permissions."
        )
        return 1
