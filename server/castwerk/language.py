"""The texts of the server in other languages.

The code holds the English text, and `languages/<code>.json` the translation of each: "a poll takes at most {} answers here".
Stored texts stay English in the database and are only translated on their way out, so changing the language changes them all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from contextvars import ContextVar
from functools import cache
from pathlib import Path

FOLDER = Path(__file__).parent / "languages"
CODES = ("en", *sorted(file.stem for file in FOLDER.glob("*.json")))
HEADER = "x-castwerk-language"
current: ContextVar[str] = ContextVar("language", default="en")
HOLE = re.compile(r"\{(\d*)\}")
LONGEST = 5000  # what is longer is no text of ours, but something that a foreign server has said


def _parts(pieces: list[str], text: str) -> list[tuple[int, int]] | None:
    """Where the holes between these pieces begin and end in the text, or None when it is another text. This is what a pattern
    with “(.*?)” finds, but in one pass: a text can be made so that a pattern with five holes needs minutes for it."""
    at, end, found = len(pieces[0]), len(text) - len(pieces[-1]), []
    if end < at or not text.startswith(pieces[0]) or not text.endswith(pieces[-1]):
        return None
    for piece in pieces[1:-1]:
        if (here := text.find(piece, at, end)) < 0:
            return None
        found.append((at, here))
        at = here + len(piece)
    return [*found, (at, end)]


@cache
def _tables(code: str) -> tuple[dict[str, str], list[tuple[list[str], str]]]:
    """The fixed texts, and those with holes in them as the pieces between the holes, the most exact ones first."""
    texts = json.loads((FOLDER / f"{code}.json").read_text()) if code in CODES[1:] else {}
    fixed = {english: other for english, other in texts.items() if not HOLE.search(english)}
    open_ones = sorted((english for english in texts if english not in fixed), key=lambda english: -len(HOLE.sub("", english)))
    return fixed, [(HOLE.sub("\0", english).split("\0"), texts[english]) for english in open_ones]


def tr(text: str, code: str = "") -> str:
    """The text in this language, or as it is where no translation is known. What users wrote stays as they wrote it."""
    code = code or current.get()
    if not text or code == "en" or code not in CODES or len(text) > LONGEST:
        return text
    return _translate(text, code, 0)


def _translate(text: str, code: str, depth: int) -> str:
    fixed, patterns = _tables(code)
    if text in fixed:
        return fixed[text]
    for pieces, other in patterns:
        if found := _parts(pieces, text):
            return _fill(other, [_inner(text, start, end, code, depth) for start, end in found])
    if depth > 3:
        return text
    if "\n" in text:
        return "\n".join(_translate(line, code, depth + 1) for line in text.split("\n"))
    name, colon, rest = text.partition(": ")  # “My account: the text is too long”
    if colon and (other := _translate(rest, code, depth + 1)) != rest:
        return f"{_translate(name, code, depth + 1)}: {other}"
    return _each(text, lambda sentence: _translate(sentence, code, 4))


def _inner(text: str, start: int, end: int, code: str, depth: int) -> str:
    """What stands in a hole may be a text of its own, such as the name of a field. Between quotation marks it belongs to the user."""
    part = text[start:end]
    return part if text[max(0, start - 1) : start] == "“" or depth > 2 else _translate(part, code, depth + 1)


def _each(text: str, change: Callable[[str], str]) -> str:
    """Several sentences in a row, each with a translation of its own."""
    parts = re.split(r"(?<=[.!?”])(\s+)(?=[A-Z“])", text)
    return "".join(change(part) if number % 2 == 0 else part for number, part in enumerate(parts)) if len(parts) > 1 else text


def _fill(other: str, values: list[str]) -> str:
    numbers = iter(range(len(values)))
    return HOLE.sub(lambda hole: values[int(hole[1]) if hole[1] else next(numbers)], other)
