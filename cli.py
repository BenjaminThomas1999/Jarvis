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
    initial_prompt: str = "", output_mode: str = "text", smart=False, attachments=None
) -> int:
    from tools.workspace import Workspace, replacement_hint

    notes = []
    messages = []

    def send_message(user_input: str) -> None:
        try:
            with nullcontext() if runtime.VERBOSITY else console.status(
                "[cyan]Thinking...[/cyan]",
                spinner="dots",
                spinner_style="cyan",
            ) as status:
                response = chat(
                    user_input,
                    workspace=Workspace(status),
                    output_mode=output_mode,
                    messages=messages,
                    notes=notes,
                    smart=smart,
                    attachments=attachments,
                )
            if not response.strip():
                console.print("[red]Jarvis returned an empty response.[/red]")
                return
            console.print()
            console.print(Markdown(response))
            console.print()
            if target := replacement_hint(user_input, messages):
                console.print(
                    f"Review in Neovim before applying: /replace {target}",
                    style="cyan", markup=False, emoji=False,
                )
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
            if command == "/replace" or command.startswith("/replace "):
                from tools.workspace import last_block

                path = user_input[len("/replace"):].strip()
                work = Workspace()
                work.previous = last_block(messages)
                if not path or not work.previous:
                    console.print("Use /replace relative/path after a single complete fenced code block.")
                    continue
                try:
                    work.read(path)
                    result = work.replace(path)
                    if isinstance(result, dict):
                        result = "Saved and verified." if result["verified"] else "Verification failed."
                    console.print(result, markup=False)
                except (OSError, ValueError) as exc:
                    console.print(str(exc), markup=False)
                continue
            if command == "/clear":
                messages.clear()
                attachments = None
                console.print("[dim]Conversation history cleared.[/dim]")
                continue
            send_message(user_input)
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Leaving chat.[/dim]")
    recall.finish(notes)
    return 0


def main() -> int:

    parser = argparse.ArgumentParser(
        prog="jarvis", description="Jarvis personal AI assistant. Pipe text, an image or an archive into a prompt."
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
    parser.add_argument(
        "-f", "--file", action="append", default=[], metavar="PATH",
        help="Attach text, image, ZIP/TAR listing or archive::member. Repeat for multiple files.",
    )
    parser.add_argument("--smart", action="store_true", help="Start with Qwen")
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--whatsapp", action="store_true", help="Private read-only local WhatsApp session")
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
    if args.whatsapp and (args.file or args.output != "text"):
        parser.error("WhatsApp mode accepts text questions only.")
    if args.file and (args.coros_login or args.coros_sync or args.import_fit):
        parser.error("Use attachments with a prompt or --chat.")

    try:
        if args.whatsapp:
            from tools.whatsapp import run

            return run(console, " ".join(args.prompt), args.chat, args.smart)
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
                {"entries": [{"through": 1, "story": recall.sync_story(answer, rows)}]},
            )
            return 0 if rows else 1
        from tools.workspace import Workspace

        data = b""
        if not sys.stdin.isatty():
            data = sys.stdin.buffer.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                parser.error("Piped input exceeds 16 MiB.")
        attachments = None
        if args.file or data:
            from attachments import load_files
            attachments = load_files(args.file, data)
        question = " ".join(args.prompt)
        if data and not question and not args.chat:
            question = "Describe the attached material and summarise the key points."
        if args.chat:
            if data:
                # The pipe is an attachment, never an answer to an approval prompt.
                try:
                    terminal = open("/dev/tty", encoding="utf-8")
                except OSError:
                    parser.error("Piped chat needs a terminal. Omit -c for a single answer.")
                previous = sys.stdin
                with terminal:
                    try:
                        sys.stdin = terminal
                        return interactive_chat(question, args.output, args.smart, attachments)
                    finally:
                        sys.stdin = previous
            return interactive_chat(question, args.output, args.smart, attachments)
        if not question:
            parser.error("A prompt is required unless --chat is specified.")

        notes = []
        response = chat(
            question,
            output_mode=args.output,
            notes=notes,
            smart=args.smart,
            workspace=Workspace(),
            attachments=attachments,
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
