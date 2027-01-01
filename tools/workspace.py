"""Per-turn, CLI-only working directory and human-approved UTF-8 edits."""

import difflib
import fcntl
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import termios
from contextlib import ExitStack
from pathlib import Path

from settings import MEMORY, ROOT

from . import tool

PATH = {
    "type": "string",
    "description": "Relative path under the CLI working directory.",
}
SCHEMAS = [
    tool(
        "workspace_list",
        "List actual files and folders here or below.",
        {"path": PATH, "offset": {"type": "integer"}},
        [],
    ),
    tool(
        "workspace_read",
        "Read numbered UTF-8 lines. Use start for later lines.",
        {"path": PATH, "start": {"type": "integer"}},
        ["path"],
    ),
    tool(
        "workspace_replace",
        "Replace ONE existing file after workspace_read and terminal approval. "
        "Omit new_text to reuse the only fenced block from the last reply.",
        {
            "path": PATH,
            "new_text": {
                "type": "string",
                "description": "Complete file, without Markdown fences.",
            },
        },
        ["path"],
    ),
    tool(
        "workspace_edit",
        "Propose one precise text change or create a new file. Terminal approval required.",
        {
            "path": PATH,
            "old_text": {
                "type": "string",
                "description": "Unique exact text to replace.",
            },
            "new_text": {
                "type": "string",
                "description": "Replacement or new file content.",
            },
            "create": {"type": "boolean"},
        },
        ["path", "new_text"],
    ),
]

BLOCKED = {
    ".git",
    ".ssh",
    ".gnupg",
    ".aws",
    ".env",
    "home_assistant_api_key.txt",
    "secrets.yaml",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
}
MAX_BYTES = 1024 * 1024


def visible(text):
    """Keep terminal escape sequences out of the approval display."""
    return "".join(
        c if c.isprintable() or c in "\n\t" else ascii(c)[1:-1] for c in text
    )


def preview(path, before, after, create):
    lines = difflib.unified_diff(
        before.splitlines(True),
        after.splitlines(True),
        "/dev/null" if create else "a/" + path,
        "b/" + path,
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in lines
    )


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_ctime_ns)


def last_block(messages):
    """Only a single complete, top-level fence from the preceding reply."""
    if not messages or messages[-1].get("role") != "assistant":
        return None
    text = messages[-1].get("content", "").replace("\r\n", "\n")
    fences = list(re.finditer(r"(?m)^(`{3,}|~{3,})([^\n]*)$", text))
    if len(fences) != 2:
        return None
    start, end = fences
    if end[1] != start[1] or end[2].strip() or start[1][0] in start[2]:
        return None
    if start[2].strip().lower() in {"diff", "patch"}:
        return None
    return text[start.end() + 1 : end.start()]


def replacement_hint(question, messages):
    """Suggest the shortcut only when the last reply looks like a whole file."""
    block = last_block(messages)
    if not block or not block.strip():
        return None
    reply = messages[-1]["content"]
    intro, _, outro = re.split(r"(?m)^(?:`{3,}|~{3,})", reply, maxsplit=2)
    if "/replace " in intro or "/replace " in outro:
        return None
    label = re.search(r"(?im)^replacement file: *`([^`\r\n]+)` *\r?$", intro)
    if not label and re.search(
        r"(?i)\b(snippet|example|fragment|excerpt|only the changed lines)\b", intro
    ):
        return None
    if not label and not re.search(
        r"(?i)\b(?:replacement|rewrite|rewritten|(?:full|whole|complete|entire) "
        r"(?:updated |revised |new )?(?:file|version|script|source|code|contents))\b",
        question + "\n" + intro,
    ):
        return None
    if label:
        path = label[1].strip()
        try:
            target = Workspace().resolve(path)
            if target.is_file() and not target.is_relative_to(MEMORY.resolve()):
                return path
        except (OSError, ValueError):
            pass
    return "<relative/path>"


def review_in_nvim(path, diff, before, after):
    """Show snapshots in this terminal. Never give Neovim the real file as a buffer."""
    with ExitStack() as stack:
        fds = []
        for label, text in (
            ("before", before),
            ("after", after),
            ("diff", visible(diff)),
        ):
            stream = stack.enter_context(os.fdopen(os.memfd_create(label), "w+b"))
            stream.write(text.encode("utf-8"))
            stream.seek(0)
            fds.append(stream.fileno())

        # q records a successful review. A normal editor exit alone cannot approve.
        done = stack.enter_context(os.fdopen(os.memfd_create("review"), "w+b"))
        plugin = (
            Path(
                os.getenv(
                    "JARVIS_CODEDIFF", "~/.local/share/jarvis-plugins/codediff.nvim"
                )
            )
            .expanduser()
            .resolve()
        )
        if not (plugin / "plugin/codediff.lua").is_file():
            raise FileNotFoundError(
                f"Install CodeDiff with scripts/install-codediff.sh ({plugin})"
            )
        args = [
            "nvim",
            "--clean",
            "-n",
            "-i",
            "NONE",
            "-M",
            "-R",
            "--cmd",
            "set nomodeline noexrc",
            "-c",
            "lua dofile(vim.env.JARVIS_REVIEW_LUA)",
        ]
        env = {
            **os.environ,
            "JARVIS_CODEDIFF": str(plugin),
            "VSCODE_DIFF_NO_AUTO_INSTALL": "1",
            "JARVIS_REVIEW_LUA": str(ROOT / "review/codediff.lua"),
            "JARVIS_REVIEW_PATH": visible(str(path)),
            "JARVIS_REVIEW_INPUTS": " ".join(f"/proc/self/fd/{fd}" for fd in fds),
            "JARVIS_REVIEW_DONE": f"/proc/self/fd/{done.fileno()}",
        }
        result = subprocess.run(
            args,
            pass_fds=(*fds, done.fileno()),
            check=False,
            stdin=sys.stdin,
            stdout=sys.stderr,
            stderr=sys.stderr,
            env=env,
        )
        return result.returncode == 0 and done.read() == b"reviewed\n"


def approve(path, diff, status, before, after):
    if status:
        status.stop()
    try:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            return False
        # Never let a buffered "yes" from a paste approve the next diff.
        fd = sys.stdin.fileno()
        termios.tcflush(fd, termios.TCIFLUSH)
        try:
            if not review_in_nvim(path, diff, before, after):
                print(
                    "Neovim review cancelled or failed. Nothing written.",
                    file=sys.stderr,
                )
                return False
        except OSError as exc:
            print(
                f"Cannot open Neovim for review ({exc}). Nothing written.",
                file=sys.stderr,
            )
            return False
        quoted = shlex.quote("./" + path.name)
        print(
            visible(
                f"\nProposed file: {path}\n"
                "Git recommended: commit a checkpoint first for rollback. Back up untracked files.\n"
                f"From the file's directory, compare tracked changes: git diff -- {quoted}\n"
                f"Undo selected unstaged changes: git restore -p -- {quoted}\n"
            ),
            end="",
            file=sys.stderr,
            flush=True,
        )
        termios.tcflush(fd, termios.TCIFLUSH)
        print(
            "Type yes to apply only this change [default no] > ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        return os.read(fd, 256) == b"yes\n"
    finally:
        if status:
            status.start()


class Workspace:
    def __init__(self, status=None):
        self.root = Path.cwd()
        self.status = status
        self.reads = {}
        self.previous = None
        self.declined = False
        self.functions = {
            "workspace_list": self.list,
            "workspace_read": self.read,
            "workspace_edit": self.edit,
            "workspace_replace": self.replace,
        }

    def resolve(self, name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("path must be a non-empty string")
        rel = Path(name)
        path = self.root / rel
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or any(not c.isprintable() for c in name)
        ):
            raise ValueError("Use a relative path without '..' or control characters.")
        if path.is_relative_to("/var/lib/jarvis-whatsapp"):
            raise ValueError("WhatsApp data is excluded.")
        if path.is_relative_to(Path.home() / ".config/jarvis/coros"):
            raise ValueError("COROS credentials are excluded.")
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Symlinks are excluded.")
        if any(
            p in BLOCKED or p.startswith(".env.") for p in path.parts
        ) or path.suffix in {".pem", ".key"}:
            raise ValueError("Protected path.")
        return path

    def list(self, path=".", offset=0):
        folder = self.resolve(path)
        entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        start = max(0, offset)
        names = []
        size = 0
        for p in entries[start : start + 80]:
            suffix = "@" if p.is_symlink() else "/" if p.is_dir() else ""
            if size + len(p.name) > 7000:
                break
            names.append(p.name + suffix)
            size += len(p.name)
        end = start + len(names)
        return {
            "directory": str(folder),
            "entries": names,
            "next_offset": end if end < len(entries) else None,
        }

    @staticmethod
    def text(path):
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise ValueError("Expected a regular text file of at most 1 MiB.")
        text = path.read_bytes().decode("utf-8")
        if "\x00" in text:
            raise ValueError("Binary file.")
        return text

    def read(self, path, start=1):
        target = self.resolve(path)
        text = self.text(target)
        self.reads[target] = (target.stat(), text)
        lines = text.splitlines()
        start = max(start, 1)
        result = []
        size = 0
        for n, line in enumerate(lines[start - 1 : start + 119], start):
            item = f"{n}: " + (
                line if len(line) <= 4000 else line[:4000] + " [line clipped]"
            )
            if size + len(item) > 10000:
                break
            result.append(item)
            size += len(item) + 1
        end = start + len(result)
        return {
            "path": path,
            "lines": result,
            "next_start": end if end <= len(lines) else None,
        }

    def replace(self, path, new_text=None):
        if new_text is None:
            new_text = self.previous
            if new_text is None:
                return "No single complete code block in the last reply. Supply the full new_text."
        return self._propose(path, new_text, whole=True)

    def edit(self, path, new_text, old_text="", create=False):
        return self._propose(path, new_text, old_text, create)

    def _propose(self, path, new_text, old_text="", create=False, *, whole=False):
        if self.declined:
            return "No further edits permitted this turn."
        if (
            not isinstance(new_text, str)
            or not isinstance(old_text, str)
            or type(create) is not bool
        ):
            return "Use strings for new_text and old_text, and a boolean for create."
        target = self.resolve(path)
        if target.is_relative_to(MEMORY.resolve()):
            return "Workspace edits in memory are disabled."
        if create:
            if old_text or target.exists() or not target.parent.is_dir():
                return "New files require an unused name and existing parent folder."
            before, after = "", new_text
        else:
            before = self.text(target)
            if (
                target not in self.reads
                or identity(self.reads[target][0]) != identity(target.stat())
                or self.reads[target][1] != before
            ):
                return "Read the current file with workspace_read before editing."
            if target.stat().st_nlink != 1:
                return "Cannot replace a hard-linked file."
            if "\r\n" in before and "\n" not in before.replace("\r\n", ""):
                old_text = old_text.replace("\r\n", "\n").replace("\n", "\r\n")
                new_text = new_text.replace("\r\n", "\n").replace("\n", "\r\n")
            if whole:
                after = new_text
            elif (
                not old_text
                or before.find(old_text) < 0
                or before.find(old_text) != before.rfind(old_text)
            ):
                return "Use one unique literal old_text for a small edit, or workspace_replace for a complete file."
            else:
                after = before.replace(old_text, new_text, 1)
        if (
            not after.strip()
            or after == before
            or "\x00" in after
            or len(after.encode()) > MAX_BYTES
        ):
            return "No change, empty file, invalid text or size limit exceeded."
        diff = preview(str(target.relative_to(self.root)), before, after, create)
        # Pin the reviewed directory and use only single-component names inside it.
        directory = os.open(target.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not approve(target, diff, self.status, before, after):
                self.declined = True
                return "Not approved or no interactive terminal. Nothing written. Stop editing."
            fcntl.flock(directory, fcntl.LOCK_EX)
            if self.resolve(path) != target or not os.path.samestat(
                os.fstat(directory), target.parent.stat()
            ):
                return "Directory changed during approval. Nothing written."
            result = self._save(directory, target, after, create)
        finally:
            os.close(directory)
        self.reads.pop(target, None)
        return result

    def _save(self, directory, target, after, create):
        # No temporary file is created until the user approves the exact proposal.
        temp = ".jarvis-" + secrets.token_hex(12)
        fd = os.open(
            temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(after.encode())
                stream.flush()
                if not create:
                    original, _ = self.reads[target]
                    os.fchmod(stream.fileno(), stat.S_IMODE(original.st_mode) & 0o777)
            if create:
                os.link(temp, target.name, src_dir_fd=directory, dst_dir_fd=directory)
            else:
                # Revalidate after the human wait, including inode, mode and contents.
                current = os.stat(target.name, dir_fd=directory, follow_symlinks=False)
                if (
                    identity(current) != identity(original)
                    or current.st_nlink != 1
                    or self.text(target) != self.reads[target][1]
                ):
                    return "File changed during approval. Nothing written."
                os.replace(
                    temp, target.name, src_dir_fd=directory, dst_dir_fd=directory
                )
                temp = None
        finally:
            if temp is not None:
                os.unlink(temp, dir_fd=directory)
        return {
            "saved": str(target.relative_to(self.root)),
            "verified": self.text(target) == after,
        }
