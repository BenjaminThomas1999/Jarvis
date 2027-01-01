"""BM25 retrieval over local Markdown files."""

import math
import re
from collections import Counter
from pathlib import Path

from settings import MEMORY as MEMORY_DIR

from .runtime import debug


def tokenize(text: str) -> list[str]:
    return re.findall(r"\b[a-zA-Z0-9_'-]+\b", text.lower())


def split_markdown_sections(path: Path, content: str) -> list[dict]:
    sections = []
    heading = path.stem
    lines: list[str] = []

    for line in content.splitlines():
        match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if match:
            if lines:
                sections.append(
                    {
                        "file": str(path.relative_to(MEMORY_DIR)),
                        "heading": heading,
                        "content": "\n".join(lines).strip(),
                    }
                )
            heading = match.group(2).strip()
            lines = []
        else:
            lines.append(line)

    if lines:
        sections.append(
            {
                "file": str(path.relative_to(MEMORY_DIR)),
                "heading": heading,
                "content": "\n".join(lines).strip(),
            }
        )
    return [
        {**section, "content": section["content"][start : start + 1800]}
        for section in sections
        for start in range(0, len(section["content"]), 1700)
    ]


def bm25_search(query: str, sections: list[dict], limit: int = 5) -> list[dict]:
    terms = tokenize(query)
    if not terms or not sections:
        return []

    documents = [
        tokenize(section["heading"] + " " + section["content"]) for section in sections
    ]
    lengths = [len(document) for document in documents]
    average_length = sum(lengths) / max(len(lengths), 1)
    df = Counter()
    for document in documents:
        df.update(set(document))

    total = len(documents)
    k1, b = 1.5, 0.75
    scored = []

    for index, document in enumerate(documents):
        frequencies = Counter(document)
        score = 0.0
        for term in terms:
            frequency = frequencies.get(term, 0)
            if not frequency:
                continue
            inverse = math.log(1 + (total - df[term] + 0.5) / (df[term] + 0.5))
            denominator = frequency + k1 * (
                1 - b + b * lengths[index] / max(average_length, 1)
            )
            score += inverse * frequency * (k1 + 1) / denominator

        filename = sections[index]["file"].lower()
        heading = sections[index]["heading"].lower()
        score += sum(2.0 for term in terms if term in filename)
        score += sum(2.0 for term in terms if term in heading)
        if score > 0:
            scored.append((score, sections[index]))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [{**section, "score": round(score, 3)} for score, section in scored[:limit]]


def memory_search(query: str) -> str:
    if not MEMORY_DIR.exists():
        return f"Memory directory does not exist: {MEMORY_DIR}"

    sections = []
    for path in MEMORY_DIR.rglob("*.md"):
        if (
            path.is_symlink()
            or path.relative_to(MEMORY_DIR).parts[0] not in {"Ben", "Ella", "Jarvis"}
            or path.name in {"journal.md", "cache.md"}
        ):
            continue
        try:
            sections.extend(
                split_markdown_sections(path, path.read_text(encoding="utf-8"))
            )
        except (OSError, UnicodeDecodeError) as exc:
            debug(f"[Memory] Could not read {path}: {exc}")

    results = bm25_search(query, sections)
    if not results:
        return "No relevant memory sections found."

    return "\n\n---\n\n".join(
        f"FILE: {item['file']}\n"
        f"SECTION: {item['heading']}\n"
        f"RELEVANCE: {item['score']}\n"
        f"{item['content'][:2200]}"
        for item in results
    )
