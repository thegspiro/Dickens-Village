"""Tags: the codes on QR labels and NFC tags, their links, and label sizes.

Pure functions (no Flask, no database) so the rules can be tested on their own.

A tag's code is 8 characters from an alphabet without look-alikes (no 0/O,
1/I/L), so it can be read off a label and typed. The QR code and the NFC tag
both hold the same link, <base>/t/<code>, so either opens the same page on any
phone: the website decides what the tag is on.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8
_CODE_RE = re.compile(f"^[{ALPHABET}]{{{CODE_LENGTH}}}$")

MAX_BLANK_TAGS = 100  # blank tags made at once
MAX_LABELS = 200  # labels on one print page
MAX_NOTE = 60


def new_code() -> str:
    """A random tag code (31^8, about 850 billion possibilities)."""
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(raw: str | None) -> str | None:
    """A code as typed or scanned ("k7q2-xm9p ") -> "K7Q2XM9P", or None if it can't be one."""
    if raw is None:
        return None
    code = re.sub(r"[\s\-]", "", raw).upper()
    return code if _CODE_RE.match(code) else None


def parse_codes(raw: str | None, limit: int = MAX_LABELS) -> list[str] | None:
    """A comma-separated list of distinct codes, in order, or None if any is malformed."""
    if not raw or not raw.strip():
        return None
    codes = [normalize_code(part) for part in raw.split(",")]
    if any(c is None for c in codes) or len(codes) > limit:
        return None
    out: list[str] = []
    for code in codes:
        if code not in out:
            out.append(code)  # type: ignore[arg-type]
    return out


def parse_note(raw: str | None) -> tuple[str | None, str | None]:
    """Where a tag is stuck: one line, at most 60 characters. Returns (note, error)."""
    value = " ".join("".join(ch for ch in (raw or "") if ch.isprintable() or ch.isspace()).split())
    if not value:
        return None, None
    if len(value) > MAX_NOTE:
        return None, f"Keep the note to {MAX_NOTE} characters or fewer."
    return value, None


def clean_base_url(raw: str | None) -> str | None:
    """PUBLIC_BASE_URL: "https://village.example.com" (no trailing slash). Raises ValueError if invalid."""
    if raw is None or not raw.strip():
        return None
    value = raw.strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("must start with http:// or https:// and name a host")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("must not contain a query, fragment or login")
    return value


def tag_url(base: str, code: str) -> str:
    return f"{base.rstrip('/')}/t/{code}"


def qr_svg(data: str) -> str:
    """The QR code as an inline <svg> (scaled by CSS). Medium error correction
    survives a scuffed label; the 2-module border is the quiet zone scanners need."""
    import segno

    return segno.make(data, error="m", micro=False).svg_inline(border=2, omitsize=True, dark="#000")


# -- label sizes ----------------------------------------------------------------

@dataclass(frozen=True)
class LabelSize:
    width: Decimal  # inches
    height: Decimal

    @property
    def key(self) -> str:
        return f"{_fmt(self.width)}x{_fmt(self.height)}"

    @property
    def text(self) -> str:
        return f"{_fmt(self.width)} × {_fmt(self.height)} in"

    @property
    def layout(self) -> str:
        """wide: code beside the text; tall: code above it; square: code only, with the tag code."""
        if self.width >= self.height * Decimal("1.3"):
            return "wide"
        if self.height >= self.width * Decimal("1.3"):
            return "tall"
        return "square"


def _fmt(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


# Common Rollo / thermal label sizes, width × height as the label comes out of the printer.
LABEL_PRESETS: tuple[tuple[str, str], ...] = (
    ("2.25x1.25", "2.25 × 1.25 in (small address label)"),
    ("2x1", "2 × 1 in"),
    ("1.5x1", "1.5 × 1 in"),
    ("1x1", "1 × 1 in (square)"),
    ("4x2", "4 × 2 in"),
    ("4x6", "4 × 6 in (shipping label)"),
)
DEFAULT_LABEL_SIZE = "2.25x1.25"
MIN_INCHES = Decimal("0.75")
MAX_INCHES = Decimal("8")


def parse_label_size(raw: str | None) -> LabelSize | None:
    """ "2.25x1.25" (or "2.25 × 1.25") -> LabelSize; None unless both sides are 0.75–8 inches,
    to a hundredth of an inch."""
    if not raw:
        return None
    match = re.fullmatch(r"\s*(\d{1,2}(?:\.\d{1,2})?)\s*[x×X]\s*(\d{1,2}(?:\.\d{1,2})?)\s*", raw)
    if not match:
        return None
    try:
        width, height = Decimal(match.group(1)), Decimal(match.group(2))
    except InvalidOperation:
        return None
    if not (MIN_INCHES <= width <= MAX_INCHES and MIN_INCHES <= height <= MAX_INCHES):
        return None
    return LabelSize(width, height)
