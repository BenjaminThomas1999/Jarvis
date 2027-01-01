"""Explicit CLI attachments. Read archives in memory, never extract them."""

import io
import tarfile
import zipfile
from itertools import islice
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 16 * 1024 * 1024
MAX_TEXT = 12000
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def bounded(stream):
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Attachment exceeds 16 MiB. Select a smaller file.")
    return data


def listing(names):
    rows = list(islice(names, 201))
    if len(rows) > 200:
        rows[200] = "[More entries omitted]"
    return (
        "Archive listing only. Select a file with -f 'archive::member'.\n"
        + "\n".join(rows)
    ).encode()


def read_file(spec):
    filename, _, member = spec.partition("::")
    path = Path(filename).expanduser()
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            if not member:
                return "<archive listing>", listing(
                    i.filename for i in archive.infolist() if not i.is_dir()
                )
            with archive.open(member) as stream:
                return member, bounded(stream)
    if path.name.lower().endswith(
        (".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2")
    ):
        with tarfile.open(path, "r:*") as archive:
            if not member:
                return "<archive listing>", listing(
                    i.name for i in archive if i.isfile()
                )
            for item in archive:
                if item.name == member and item.isfile():
                    with archive.extractfile(item) as stream:
                        return member, bounded(stream)
            raise ValueError(f"No regular member named {member}")
    if member:
        raise ValueError("Member selection requires a ZIP or TAR archive.")
    with path.open("rb") as stream:
        return path.name, bounded(stream)


def piped(data):
    """Identify a nameless attachment by content, including binary clipboard data."""
    source = io.BytesIO(data)
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            return "<archive listing>", listing(
                i.filename for i in archive.infolist() if not i.is_dir()
            )
    if data[257:262] == b"ustar" or data.startswith(
        (b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")
    ):
        source.seek(0)
        try:
            with tarfile.open(fileobj=source, mode="r:*") as archive:
                return "<archive listing>", listing(
                    i.name for i in archive if i.isfile()
                )
        except tarfile.ReadError:
            raise ValueError("Expected a TAR archive or UTF-8 text.") from None
    try:
        with Image.open(source, formats=("PNG", "JPEG", "WEBP", "GIF", "BMP")) as image:
            return "stdin." + image.format.lower(), data
    except UnidentifiedImageError:
        return "stdin.txt", data


def inputs(specs, stdin):
    if stdin:
        name, data = piped(stdin)
        yield "stdin", name, data
    for spec in specs:
        name, data = read_file(spec)
        yield Path(spec).name if "::" not in spec else name, name, data


def load_files(specs, stdin=b""):
    parts, images = [], []
    remaining = MAX_TEXT
    for label, name, data in inputs(specs, stdin):
        if Path(name).suffix.lower() in IMAGE_TYPES:
            if len(images) >= 4:
                raise ValueError("Attach at most four images.")
            with Image.open(io.BytesIO(data)) as image:
                image.thumbnail((1600, 1600))
                buffer = io.BytesIO()
                ImageOps.exif_transpose(image).convert("RGB").save(buffer, "PNG")
                images.append(buffer.getvalue())
            parts.append(f"Image {len(images)}: {label}")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValueError(
                    f"{label}: unsupported binary file or non-UTF-8 text"
                ) from None
            if "\x00" in text:
                raise ValueError(f"{label}: unsupported binary file")
            if len(text) > remaining:
                if name != "<archive listing>" or not remaining:
                    raise ValueError(
                        "Text exceeds 12,000 characters combined. Select a smaller section."
                    )
                text = text[:remaining] + "\n[Listing truncated]"
            remaining = max(0, remaining - len(text))
            parts.append(f"File {label}:\n{text}")
    return "\n\n".join(parts), images
