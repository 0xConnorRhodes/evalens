"""Server-side datasheet page rendering and evidence highlighting."""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float


def _png(bitmap: Any) -> bytes:
    width, height, stride = bitmap.width, bitmap.height, bitmap.stride
    raw = bytes(bitmap.buffer)
    rows = []
    for y in range(height):
        row = raw[y * stride : y * stride + width * 3]
        rgb = bytearray(len(row))
        rgb[0::3] = row[2::3]
        rgb[1::3] = row[1::3]
        rgb[2::3] = row[0::3]
        rows.append(b"\x00" + bytes(rgb))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
        + chunk(b"IEND", b"")
    )


def _open(path: Path) -> Any:
    import pypdfium2 as pdfium

    return pdfium.PdfDocument(str(path))


def page_count(path: Path) -> int:
    pdf = _open(path)
    try:
        return len(pdf)
    finally:
        pdf.close()


def render_page_png(path: Path, page_number: int, scale: float = 2.0) -> bytes:
    pdf = _open(path)
    try:
        if not 1 <= page_number <= len(pdf):
            raise IndexError(page_number)
        page = pdf[page_number - 1]
        try:
            bitmap = page.render(scale=scale)
            return _png(bitmap)
        finally:
            page.close()
    finally:
        pdf.close()


def _chars(page: Any) -> list[tuple[str, tuple[float, float, float, float]]]:
    text_page = page.get_textpage()
    try:
        result = []
        for i in range(text_page.count_chars()):
            ch = text_page.get_text_range(i, 1)
            result.append((ch, text_page.get_charbox(i)))
        return result
    finally:
        text_page.close()


def _rects_for(chars: Any, indexes: Any, width: float, height: float) -> list[Rect]:
    # Group consecutive indexes on the same line into one rectangle.
    rects: list[Rect] = []
    group: list[int] = []

    def flush() -> None:
        if not group:
            return
        boxes = [chars[i][1] for i in group if chars[i][0].strip()]
        if not boxes:
            return
        left = min(b[0] for b in boxes)
        bottom = min(b[1] for b in boxes)
        right = max(b[2] for b in boxes)
        top = max(b[3] for b in boxes)
        rects.append(
            Rect(
                x=left / width,
                y=1.0 - top / height,
                w=(right - left) / width,
                h=(top - bottom) / height,
            )
        )

    prev_box = None
    for i in indexes:
        box = chars[i][1]
        if prev_box is not None and chars[i][0].strip():
            overlap = min(box[3], prev_box[3]) - max(box[1], prev_box[1])
            if overlap <= 0:
                flush()
                group = []
        group.append(i)
        if chars[i][0].strip():
            prev_box = box
    flush()
    return rects


def _normalized(chars: Any) -> tuple[str, list[int]]:
    text: list[str] = []
    mapping: list[int] = []
    pending_space: int | None = None
    for i, (ch, _box) in enumerate(chars):
        if ch.isspace():
            if text and pending_space is None:
                pending_space = i
            continue
        if pending_space is not None:
            text.append(" ")
            mapping.append(pending_space)
            pending_space = None
        text.append(ch)
        mapping.append(i)
    return "".join(text), mapping


def _tokens(text: str) -> list[tuple[str, int, int]]:
    return [
        (m.group(0).casefold(), m.start(), m.end()) for m in re.finditer(r"[A-Za-z]+|[0-9]+", text)
    ]


def find_quote_rects(path: Path, page_number: int, quote: str) -> list[Rect]:
    pdf = _open(path)
    try:
        if not 1 <= page_number <= len(pdf):
            return []
        page = pdf[page_number - 1]
        try:
            width, height = page.get_size()
            chars = _chars(page)
        finally:
            page.close()
    finally:
        pdf.close()
    if not quote.strip() or not chars:
        return []
    text, mapping = _normalized(chars)
    needle = " ".join(quote.split())
    pos = text.casefold().find(needle.casefold())
    if pos >= 0:
        indexes = mapping[pos : pos + len(needle)]
        return _rects_for(chars, indexes, width, height)
    page_tokens = _tokens(text)
    quote_tokens = [t for t, _s, _e in _tokens(needle)]
    if not quote_tokens:
        return []
    names = [t for t, _s, _e in page_tokens]
    for start in range(len(names) - len(quote_tokens) + 1):
        if names[start : start + len(quote_tokens)] == quote_tokens:
            first = page_tokens[start][1]
            last = page_tokens[start + len(quote_tokens) - 1][2]
            return _rects_for(chars, mapping[first:last], width, height)
    return []
