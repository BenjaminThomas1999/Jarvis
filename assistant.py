"""Shared tools and model routing. Memory updates belong to the caller."""

import json
import sys
from datetime import datetime

import ollama

import recall
from settings import FAST, SMART
from settings import ROOT as PROJECT_DIR
from tools import TOOL_FUNCTIONS, TOOLS, runtime, tool

MAX_TOOL_CALLS = 20
ESCALATE = tool(
    "escalate", "Hand this turn to Smart for difficult reasoning or synthesis.", {}, []
)


def build_system_prompt(mode, query, hits):
    folder = PROJECT_DIR / "prompts"
    parts = [
        "system_prompt",
        "home_assistant_prompt",
        "memory_search_prompt",
        "web_search_prompt",
        "source",
        "frigate",
        "coros",
    ]
    if mode == "audio":
        parts.append("speaking_prompt")
    prompts = [(folder / (name + ".md")).read_text().strip() for name in parts]
    return "\n\n".join(
        prompts
        + [
            datetime.now().astimezone().isoformat(timespec="seconds"),
            recall.context(query, hits),
        ]
    )


def generate(model, history, tools):
    runtime.debug(f"[Model] {model}")
    # Only display the local model's own optional Ollama thinking stream.
    thinking = bool(runtime.VERBOSITY) or model == SMART
    # Keep the system prompt and immediate evidence intact, compress older tool outputs first.
    history = [dict(m) for m in history]
    budget = 24000
    for m in reversed(history[1:]):
        text = m.get("content", "")
        cap = max(200, budget)
        if len(text) > cap:
            m["content"] = text[:cap] + " [older detail omitted]"
        budget -= len(m.get("content", ""))
    chunks = ollama.chat(
        model=model, messages=history, tools=tools, think=thinking, stream=True
    )
    content = []
    calls = []
    started = False
    for chunk in chunks:
        msg = chunk.message
        if runtime.VERBOSITY and msg.thinking:
            if not started:
                print("[Thinking]", file=sys.stderr)
            print(msg.thinking, end="", file=sys.stderr, flush=True)
            started = True
        if msg.content:
            content.append(msg.content)
        calls.extend(msg.tool_calls or [])
    if started:
        print(file=sys.stderr)
    return ollama.Message(
        role="assistant", content="".join(content), tool_calls=calls or None
    )


def chat(user_input, output_mode="text", messages=None, notes=None, smart=False):
    if messages is None:
        messages = []
    model = SMART if smart else FAST
    hits = []
    evidence = []
    training = []
    seen = set()
    start = datetime.now().astimezone().isoformat(timespec="seconds")
    prompt = build_system_prompt(output_mode, user_input, hits)
    system = dict(role="system", content=prompt)
    history = [system, *messages[-24:], dict(role="user", content=user_input)]
    used = 0
    refreshed = None
    while True:
        schemas = TOOLS + ([ESCALATE] if model == FAST else [])
        msg = generate(model, history, schemas if used < MAX_TOOL_CALLS else [])
        if not msg.content and not msg.tool_calls and model == FAST:
            model = SMART
            continue
        history.append(msg.model_dump(mode="json", exclude_none=True))
        if not msg.tool_calls or used >= MAX_TOOL_CALLS:
            answer = (
                msg.content
                or "No final answer was returned. Check any device actions before retrying."
            )
            break
        for call in msg.tool_calls:
            name = call.function.name
            args = call.function.arguments or {}
            used += 1
            runtime.debug(f"[Tool] {name}")
            try:
                if used > MAX_TOOL_CALLS:
                    result = "Tool budget reached. Summarise evidence."
                elif name == "escalate":
                    model = SMART
                    result = "Smart now handles this turn. Use existing evidence. Never replay actions."
                elif (
                    name == "ha_call_service"
                    and json.dumps(args, sort_keys=True) in seen
                ):
                    result = "Duplicate action suppressed. Check current state."
                else:
                    if name == "ha_call_service":
                        seen.add(json.dumps(args, sort_keys=True))
                    if name == "coros" and refreshed is not None:
                        result = refreshed.copy()
                    else:
                        result = TOOL_FUNCTIONS[name](**args)
                    if name == "coros" and isinstance(result, dict):
                        training.extend(result.pop("_save", []))
                        refreshed = result
                if not isinstance(result, str):
                    result = json.dumps(result, ensure_ascii=False)
            except Exception as exc:
                result = f"{name} failed ({type(exc).__name__}). Do not assume success."
            if len(result) > runtime.MAX_TOOL_RESULT_LENGTH:
                result = (
                    result[: runtime.MAX_TOOL_RESULT_LENGTH]
                    + "\n[Truncated. Narrow the query.]"
                )
            runtime.debug(f"[Result] {len(result)} characters", 2)
            history.append(dict(role="tool", tool_name=name, content=result))
            if name.startswith(("ha_", "frigate")):
                evidence.append([name, recall.clean(result, 550)])
    messages.extend(
        [dict(role="user", content=user_input), dict(role="assistant", content=answer)]
    )
    del messages[:-24]
    if notes is not None:
        notes.append(
            dict(
                time=start,
                question=recall.clean(user_input, 600),
                answer=recall.clean(answer, 900),
                evidence=evidence[-4:],
                hits=hits,
                training=training,
            )
        )
    return answer
