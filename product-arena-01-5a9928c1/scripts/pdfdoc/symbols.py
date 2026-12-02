"""Text fidelity helpers: ligatures, control glyphs, sub/superscript markup.

The functions here only normalise presentation artifacts that PDF producers
insert on purpose (ligature glyphs, soft hyphens, no-break spaces).  Every
change is counted and reported so the caller can disclose it instead of
silently 'fixing' the text.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u0132": "IJ",
    "\u0133": "ij",
}

# Adobe Symbol encoding for the printable ASCII range, used only when a
# producer wrote Symbol-font bytes without a ToUnicode map.  Values follow the
# published Adobe Symbol encoding table.
SYMBOL_ASCII = {
    0x22: "\u2200", 0x24: "\u2203", 0x27: "\u220b", 0x2A: "\u2217",
    0x2D: "\u2212", 0x40: "\u2245", 0x41: "\u0391", 0x42: "\u0392",
    0x43: "\u03a7", 0x44: "\u0394", 0x45: "\u0395", 0x46: "\u03a6",
    0x47: "\u0393", 0x48: "\u0397", 0x49: "\u0399", 0x4A: "\u03d1",
    0x4B: "\u039a", 0x4C: "\u039b", 0x4D: "\u039c", 0x4E: "\u039d",
    0x4F: "\u039f", 0x50: "\u03a0", 0x51: "\u0398", 0x52: "\u03a1",
    0x53: "\u03a3", 0x54: "\u03a4", 0x55: "\u03a5", 0x56: "\u03c2",
    0x57: "\u03a9", 0x58: "\u039e", 0x59: "\u03a8", 0x5A: "\u0396",
    0x5C: "\u2234", 0x5E: "\u22a5", 0x60: "\u203e", 0x61: "\u03b1",
    0x62: "\u03b2", 0x63: "\u03c7", 0x64: "\u03b4", 0x65: "\u03b5",
    0x66: "\u03c6", 0x67: "\u03b3", 0x68: "\u03b7", 0x69: "\u03b9",
    0x6A: "\u03d5", 0x6B: "\u03ba", 0x6C: "\u03bb", 0x6D: "\u03bc",
    0x6E: "\u03bd", 0x6F: "\u03bf", 0x70: "\u03c0", 0x71: "\u03b8",
    0x72: "\u03c1", 0x73: "\u03c3", 0x74: "\u03c4", 0x75: "\u03c5",
    0x76: "\u03d6", 0x77: "\u03c9", 0x78: "\u03be", 0x79: "\u03c8",
    0x7A: "\u03b6", 0x7E: "\u223c",
}

BROKEN_CHARS = {"\ufffd", "\x00"}


@dataclass
class FidelityReport:
    ligatures: dict[str, int] = field(default_factory=dict)
    soft_hyphens: int = 0
    nbsp: int = 0
    replacement_chars: int = 0
    control_chars: int = 0
    symbol_remaps: int = 0
    unknown_glyphs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "ligatures_expanded": self.ligatures,
            "soft_hyphens_removed": self.soft_hyphens,
            "nbsp_normalised": self.nbsp,
            "replacement_chars": self.replacement_chars,
            "control_chars": self.control_chars,
            "symbol_remaps": self.symbol_remaps,
            "unknown_glyphs": self.unknown_glyphs[:20],
        }

    @property
    def lossless(self) -> bool:
        return not (self.replacement_chars or self.control_chars or self.unknown_glyphs)


def clean_text(text: str, report: FidelityReport | None = None) -> str:
    """Normalise presentation artifacts and record every substitution."""
    if not text:
        return text
    rep = report if report is not None else FidelityReport()
    out = []
    for ch in text:
        if ch in LIGATURES:
            rep.ligatures[ch] = rep.ligatures.get(ch, 0) + 1
            out.append(LIGATURES[ch])
        elif ch == "\u00ad":
            rep.soft_hyphens += 1  # keep a marker, join_lines decides the break
            out.append("-")
        elif ch == "\u00a0":
            rep.nbsp += 1
            out.append(" ")
        elif ch == "\ufffd" or ch == "\x00":
            rep.replacement_chars += 1
            out.append(ch)
        elif unicodedata.category(ch) == "Cc" and ch not in "\n\t":
            rep.control_chars += 1
            out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def remap_symbol_font(text: str, fontname: str, report: FidelityReport | None = None) -> str:
    """Map raw Symbol-font byte codes to Unicode when the producer skipped ToUnicode."""
    if "symbol" not in (fontname or "").lower():
        return text
    rep = report if report is not None else FidelityReport()
    if not any(ord(c) < 0x20 or 0x80 <= ord(c) <= 0x9F for c in text):
        return text
    out = []
    for ch in text:
        code = ord(ch)
        mapped = SYMBOL_ASCII.get(code)
        if mapped is None and 0x20 <= code < 0x7F:
            mapped = ch
        if mapped is None:
            out.append(ch)
        else:
            if mapped != ch:
                rep.symbol_remaps += 1
            out.append(mapped)
    return "".join(out)


def join_lines(lines: list[str]) -> tuple[str, list[str]]:
    """Join PDF text lines into a paragraph and report the joins applied.

    A line-final hyphen is kept and joined without a space: dropping it turns
    real compounds ('adult-directed') into non-words, and keeping it never
    loses a character.  Blocks that end this way are flagged so a caller can
    decide whether to dehyphenate with a dictionary.
    """
    notes: list[str] = []
    if not lines:
        return "", notes
    out = lines[0].rstrip()
    for nxt in lines[1:]:
        nxt_s = nxt.strip()
        if not nxt_s:
            continue
        if out.endswith("-") and (nxt_s[:1].islower() or nxt_s[:1].isdigit()):
            out = out + nxt_s
            notes.append("hyphen_join")
        else:
            out = out + " " + nxt_s
    return re.sub(r"[ \t]{2,}", " ", out).strip(), notes


GREEK = "\u0370-\u03ff\u1f00-\u1fff"
MATH_CHARS = (
    "\u2200-\u22ff\u27c0-\u27ef\u2980-\u29ff\u2a00-\u2aff"
    "\u2190-\u21ff\u00b1\u00d7\u00f7\u2212\u221e\u2211\u220f\u222b"
)
MATH_RE = re.compile(f"[{GREEK}{MATH_CHARS}]")
EQ_NUMBER_RE = re.compile(r"\(\s*(\d{1,3}[a-z]?)\s*\)\s*$")


def has_math(text: str) -> bool:
    return bool(MATH_RE.search(text))


def strip_equation_number(text: str) -> tuple[str, str | None]:
    m = EQ_NUMBER_RE.search(text.strip())
    if not m:
        return text.strip(), None
    return text[: m.start()].strip(), m.group(1)
