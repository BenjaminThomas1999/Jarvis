"""Terminal interface and optional local voice playback."""

import argparse
import asyncio
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown

from contextlib import nullcontext
from tools import runtime

import recall
from assistant import PROJECT_DIR, chat
from tools import close_clients
from tools.runtime import debug, set_verbosity

console = Console(highlight=False, soft_wrap=False)
VOICE_FILE = PROJECT_DIR / "jarvis_voice.wav"
TTS_OUTPUT_FILE = Path("/tmp/jarvis-response.wav")
TTS_MODEL = "ggml-org/Qwen3-TTS-12Hz-1.7B-Base-GGUF"


def speak(text: str) -> None:
    if not text.strip():
        return
    if not VOICE_FILE.exists():
        print(
            f"[TTS error] Voice reference file not found: {VOICE_FILE}", file=sys.stderr
        )
        return

    command = [
        "llama-tts",
        "-hf",
        TTS_MODEL,
        "-p",
        text,
        "--tts-lang",
        "english",
        "--tts-speaker-file",
        str(VOICE_FILE),
        "-ngl",
        "99",
        "--output",
        str(TTS_OUTPUT_FILE),
    ]
    debug("[TTS] Generating speech...")
    try:
        subprocess.run(command, check=True)
        subprocess.run(["pw-play", str(TTS_OUTPUT_FILE)], check=True)
    except FileNotFoundError as exc:
        print(f"[TTS error] Command not found: {exc}", file=sys.stderr)
    except subprocess.CalledProcessError as exc:
        print(f"[TTS error] Process failed: {exc}", file=sys.stderr)


# =============================================================================
# Interactive chat
# =============================================================================


def interactive_chat(
    initial_prompt: str = "", output_mode: str = "text", smart=False
) -> int:
    notes = []
    messages = []

    def send_message(user_input: str) -> None:
        try:
            with nullcontext() if runtime.VERBOSITY else console.status(
                "[cyan]Thinking...[/cyan]",
                spinner="dots",
                spinner_style="cyan",
            ):
                response = chat(
                    user_input,
                    output_mode=output_mode,
                    messages=messages,
                    notes=notes,
                    smart=smart,
                )
            if not response.strip():
                console.print("[red]Jarvis returned an empty response.[/red]")
                return
            console.print()
            console.print(Markdown(response))
            console.print()
            if output_mode == "audio":
                speak(response)
        except Exception as exc:
            console.print(f"[red]Error: {type(exc).__name__}: {exc}[/red]")

    try:
        if initial_prompt:
            send_message(initial_prompt)
        while True:
            user_input = console.input("[bold green]You[/bold green] > ").strip()
            if not user_input:
                continue
            command = user_input.lower()
            if command in {"/exit", "/quit", "exit", "quit"}:
                break
            if command == "/clear":
                messages.clear()
                console.print("[dim]Conversation history cleared.[/dim]")
                continue
            send_message(user_input)
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Leaving chat.[/dim]")
    recall.finish(notes)
    return 0


def main() -> int:

    parser = argparse.ArgumentParser(
        prog="jarvis", description="Jarvis personal AI assistant"
    )
    parser.add_argument("prompt", nargs="*", help="Message to send to Jarvis.")
    parser.add_argument(
        "-o",
        "--output",
        choices=["text", "audio"],
        default="text",
        help="Output mode (default: text).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase output verbosity (-v, -vv).",
    )
    parser.add_argument(
        "-c",
        "--chat",
        action="store_true",
        help="Start an interactive conversation.",
    )
    parser.add_argument("--smart", action="store_true", help="Start with Qwen")
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument(
        "--coros-login", action="store_true", help="Authorise COROS in your browser"
    )
    commands.add_argument(
        "--coros-sync", action="store_true", help="Read and save running history"
    )
    commands.add_argument(
        "--import-fit",
        metavar="DIRECTORY",
        help="Import extracted running FIT sessions",
    )
    args = parser.parse_args()
    set_verbosity(args.verbose)

    try:
        if args.coros_login:
            from tools.coros_auth import authorise

            asyncio.run(authorise())
            return 0
        if args.coros_sync or args.import_fit:
            from tools.coros import coros, fit_runs

            if args.import_fit:
                rows = fit_runs(args.import_fit)
                answer = f"Read {len(rows)} running sessions from FIT."
            else:
                report = coros()
                rows = report["_save"]
                answer = report["status"]
            print(answer, flush=True)
            recall.update(
                [
                    dict(
                        time=datetime.now().astimezone().isoformat(timespec="seconds"),
                        question="Training sync",
                        answer=answer,
                        hits=[],
                        training=rows,
                    )
                ],
                {"summaries": [answer]},
            )
            return 0 if rows else 1
        if args.chat:
            return interactive_chat(" ".join(args.prompt), args.output, args.smart)
        if not args.prompt:
            parser.error("A prompt is required unless --chat is specified.")

        notes = []
        response = chat(
            " ".join(args.prompt),
            output_mode=args.output,
            notes=notes,
            smart=args.smart,
        )
        if not response.strip():
            print("[Error] Jarvis returned an empty response.", file=sys.stderr)
            return 1
        console.print(Markdown(response))
        if args.output == "audio":
            speak(response)
        sys.stdout.flush()
        recall.finish(notes)
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"[Error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        close_clients()


if __name__ == "__main__":
    sys.exit(main())
