"""Read the working tree, including line numbers, without executing it."""

from settings import ROOT


def source_read(path="", query="", start=1, limit=60):
    files = {}
    for pattern in (
        "*.py",
        "jarvis",
        "jarvis-server",
        "tools/*.py",
        "review/*.lua",
        "whatsapp/*.go",
        "scripts/*.sh",
        "prompts/*.md",
        "models/*.Modelfile",
        "systemd/*.service",
        "README.md",
        "requirements.txt",
    ):
        for f in ROOT.glob(pattern):
            if f.resolve() == f and f.is_file():
                files[str(f.relative_to(ROOT))] = f
    if path and path not in files:
        return "Unknown source file. List files first."
    if not path and not query:
        return sorted(files)
    matches = []
    for name in [path] if path else sorted(files):
        for n, line in enumerate(files[name].read_text().splitlines(), 1):
            if n >= start and query.casefold() in line.casefold():
                matches.append(f"{name}:{n} {line[:350]}")
                if len(matches) >= min(limit, 100):
                    return "\n".join(matches)
    return "\n".join(matches) or "No matching lines"
