"""Prepare complete thoughts and pause cues for Spark book narration."""

import re

from .books import _CLAUSE, _sentence_end

_LIGATURES = str.maketrans(dict(zip("ﬀﬁﬂﬃﬄﬅﬆ", ("ff", "fi", "fl", "ffi", "ffl", "st", "st"))))


def _clean(text):
    text = text.translate(_LIGATURES).replace("\r\n", "\n").replace("\r", "\n")
    # A soft hyphen is discretionary. Keep real hyphens in compound words.
    text = re.sub(r"\u00ad[ \t]*\n?[ \t]*", "", text)
    text = re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=[a-z])", "-", text)
    return text.strip()


def _continue_pages(pages):
    # Move only the unfinished sentence's continuation, never the whole next page.
    owner = None
    for index, page in enumerate(pages):
        if not page:
            owner = None
            continue
        if owner is not None:
            previous = pages[owner]
            last = previous.split()[-1]
            if (not _sentence_end(last) and not last.endswith((':', '?', '!'))
                    and (page[0].islower() or page[0].isdigit())):
                first = re.split(r"\n\s*\n", page, maxsplit=1)[0]
                end = next((m.end() for m in re.finditer(r"\S+", first)
                            if _sentence_end(m.group())), len(first))
                join = "" if previous.endswith("-") else " "
                pages[owner] = previous + join + first[:end]
                pages[index] = page[end:].strip()
                if not pages[index]:
                    continue
        owner = index


def _paragraphs(text):
    paragraphs = re.split(r"\n\s*\n", text.strip())
    if len(paragraphs) > 1 and len(paragraphs[0].split()) <= 6 and not _sentence_end(paragraphs[0].split()[-1]):
        paragraphs[:2] = [paragraphs[0].rstrip(":") + ": " + paragraphs[1]]
    return paragraphs


def _planned_phrases(paragraph):
    """Score complete plans so an early cut cannot strand a tiny final phrase."""
    words = paragraph.split()
    count = len(words)
    if count <= 36:
        if words:
            yield " ".join(words)
        return

    # Prefer a sentence over a clause, then a conjunction over a bare word.
    penalties = [0] * count
    for i in range(1, count):
        if _sentence_end(words[i - 1]):
            continue
        if _CLAUSE.search(words[i - 1]):
            penalties[i] = 35
        elif words[i].lower() in {"and", "but", "or", "because", "although", "when", "while", "which"}:
            penalties[i] = 50
        else:
            penalties[i] = 75
    costs = [0] * (count + 1)
    cuts = [0] * count
    for start in range(count - 1, -1, -1):
        best = float("inf")
        for end in range(start + 1, min(start + 36, count) + 1):
            size = end - start
            cost = costs[end] + 10 + max(0, 7 - size) ** 2 + (size - 24) ** 2 / 100
            if end != count:
                cost += penalties[end]
            if cost <= best:
                best = cost
                cuts[start] = end
        costs[start] = best
    start = 0
    while start < count:
        yield " ".join(words[start:cuts[start]])
        start = cuts[start]


def spark_passages(sections, *, pdf, split):
    pages = [_clean(text) for text in sections]
    if pdf and not split:
        _continue_pages(pages)
    for index, page in enumerate(pages):
        if not page:
            continue
        paragraphs = _paragraphs(page)
        for number, paragraph in enumerate(paragraphs):
            phrases = list(_planned_phrases(paragraph))
            for i, phrase in enumerate(phrases):
                last = phrase.split()[-1]
                if i == len(phrases) - 1 and (number < len(paragraphs) - 1 or not pdf):
                    boundary = "paragraph"
                elif _sentence_end(last):
                    boundary = "sentence"
                elif _CLAUSE.search(last):
                    boundary = "clause"
                else:
                    boundary = "continuation"
                yield index, phrase, boundary
