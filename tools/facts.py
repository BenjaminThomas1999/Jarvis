"""Curated Markdown facts. Keep existing free-form notes outside managed sections."""

import re
from datetime import datetime

MARKER = "<!-- jarvis:topic -->"
# Only lines in this format inside a marked topic belong to the reviewer.
ROW = re.compile(
    r"^- \*\*(.+?)\*\* — (.+) _\((confirmed|historical|tentative pattern) · (.+?)\)_$"
)
UNCERTAIN = re.compile(
    r"(?i)\b(may|might|maybe|could|possibly|perhaps|probably|suspect|guess|"
    r"plan(?:s|ning)? to|intend to|considering|if|hypothetical|unconfirmed|unsure|i think|likely)\b"
)
TRANSIENT = re.compile(
    r"(?i)\b(just now|currently at home|today|at the moment|user asked|"
    r"last seen|is (?:on|off|away|home)|this session|this turn|tool (?:call|error)|"
    r"request failed|returned (?:zero|0) records|turned (?:on|off)|toggled|asked me to|sent a notification)\b"
)
SECRET = re.compile(
    r"(?i)\b(?:password|passphrase|token|secret|api[ _-]?key|bearer)\b|://[^/ ]+@|[\w-]{70,}"
)
STOP = {
    "what",
    "when",
    "where",
    "which",
    "that",
    "this",
    "from",
    "have",
    "does",
    "about",
    "with",
    "there",
    "know",
    "tell",
    "your",
    "will",
    "were",
    "into",
    "some",
    "user",
    "please",
}


def norm(text):
    return " ".join(text.casefold().split())


def terms(text):
    return {s for s in re.findall(r"\w+", text.casefold()) if len(s) >= 3} - STOP


def records(text):
    topic = None
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("#"):
            topic = (
                line[3:]
                if index and lines[index - 1] == MARKER and line.startswith("## ")
                else None
            )
        elif topic and (row := ROW.fullmatch(line)):
            yield index, topic, *row.groups()


def related(text, query, limit=4):
    """Match by subject first. Old unstructured notes remain available via memory_search."""
    words = terms(query)
    ranked = []
    for _, topic, key, statement, kind, date in records(text):
        score = (
            4 * len(words & terms(key))
            + 2 * len(words & terms(topic))
            + len(words & terms(statement))
        )
        if score:
            dated = date if kind == "tentative pattern" else date[:10]
            ranked.append(
                (score, date, f"{topic} / {key} — {statement} ({kind} · {dated})")
            )
    return [line for _, _, line in sorted(ranked, reverse=True)[:limit]]


def safe(value, size):
    return (
        isinstance(value, str)
        and 0 < len(value) <= size
        and value.strip() == value
        and value.isprintable()
        and not SECRET.search(value)
        and "<!--" not in value
    )


def grounded(item, turns, journal):
    """Evidence must come from a user, or from three separate observation days."""
    quotes = item.get("evidence")
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 3:
        return None
    statement = item["statement"]
    if any(
        not safe(q, 320) or len(q) < 10 or not terms(q) & terms(statement)
        for q in quotes
    ):
        return None
    if item["kind"] == "tentative pattern":
        if len(set(map(norm, quotes))) < 3:
            return None
        days = set()
        for q in quotes:
            for line in journal.splitlines():
                if (
                    re.match(r"^- \d{4}-\d\d-\d\d ", line)
                    and line[2:12] not in days
                    and norm(q) in norm(line.partition(" · ")[2])
                ):
                    days.add(line[2:12])
                    break
        return ", ".join(sorted(days)) if len(days) == 3 else None
    if len(quotes) != 1 or item["kind"] not in {"confirmed", "historical"}:
        return None
    quote = quotes[0]
    for turn in reversed(turns):
        for sentence in re.split(r"(?<=[.!?])\s+", turn.get("question", "")):
            if norm(quote) not in norm(sentence):
                continue
            if (
                "?" in sentence
                or UNCERTAIN.search(sentence)
                or TRANSIENT.search(sentence)
                or SECRET.search(sentence)
            ):
                continue
            if item["kind"] == "confirmed" and re.search(
                r"(?i)\b(?:historically|previously|formerly|used to|older archive|in the past)\b",
                sentence,
            ):
                continue
            # Don't allow the reviewer to drop a negation or invent capacities/counts.
            negative = r"\b(?:never|no|not|without)\b|n['’]t\b"
            if bool(re.search(negative, norm(sentence))) != bool(
                re.search(negative, norm(statement))
            ):
                continue
            if not set(re.findall(r"\d+", statement.replace(",", ""))) <= set(
                re.findall(r"\d+", sentence.replace(",", ""))
            ):
                continue
            return turn["time"]
    return None


def merge(text, candidates, turns, journal):
    """Apply only keyed upserts. Preserve unrelated Markdown, including legacy bullets."""
    for item in candidates[:6]:
        if not isinstance(item, dict) or not all(
            safe(item.get(k), size)
            for k, size in (
                ("topic", 72),
                ("key", 80),
                ("statement", 320),
                ("kind", 20),
            )
        ):
            continue
        topic, key, statement, kind = (
            item[k] for k in ("topic", "key", "statement", "kind")
        )
        if (
            any(c in topic + key for c in "*#[]<>")
            or "?" in statement
            or UNCERTAIN.search(statement)
            or TRANSIENT.search(statement)
        ):
            continue
        date = grounded(item, turns, journal)
        if not date:
            continue
        current = list(records(text))
        if any(norm(row[3]) == norm(statement) and row[4] == kind for row in current):
            continue
        existing = next(
            (
                row
                for row in current
                if norm(row[1]) == norm(topic) and norm(row[2]) == norm(key)
            ),
            None,
        )
        lines = text.splitlines(keepends=True)
        if existing:
            pos, topic, key, _, source, stamp = existing
            if source == "confirmed" and kind != "confirmed":
                continue
            if source != "tentative pattern":
                try:
                    if kind == "tentative pattern" or datetime.fromisoformat(
                        date
                    ) < datetime.fromisoformat(stamp):
                        continue
                except (ValueError, TypeError):
                    continue
            lines[pos] = f"- **{key}** — {statement} _({kind} · {date})_\n"
        else:
            row = f"- **{key}** — {statement} _({kind} · {date})_\n"
            end = max((i for i, t, *_ in current if norm(t) == norm(topic)), default=-1)
            if end == -1:
                if not text.strip():
                    lines.append("# Household knowledge\n")
                lines.append(f"\n{MARKER}\n## {topic}\n\n{row}")
            else:
                if not lines[end].endswith("\n"):
                    lines[end] += "\n"
                lines.insert(end + 1, row)
        text = "".join(lines)
    return text
