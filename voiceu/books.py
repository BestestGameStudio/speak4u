"""Extract ordered, selectable text sections for local narration."""

from io import BytesIO
import posixpath
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

from bs4 import BeautifulSoup, NavigableString
from pypdf import PdfReader

MAX_BOOK = 100 * 1024 * 1024


def _epub(stream):
    with ZipFile(stream) as archive:
        remaining = MAX_BOOK

        def read(name):
            nonlocal remaining
            remaining -= archive.getinfo(name).file_size
            if remaining < 0:
                raise ValueError("EPUB text files exceed 100 MB.")
            return archive.read(name)

        container = ElementTree.fromstring(read("META-INF/container.xml"))
        package = container.find(".//{*}rootfile").attrib["full-path"]
        root = ElementTree.fromstring(read(package))
        items = {item.get("id"): item for item in root.findall("./{*}manifest/{*}item")}
        for ref in root.findall("./{*}spine/{*}itemref"):
            item = items[ref.get("idref")]
            if ref.get("linear") == "no" or "nav" in item.get("properties", "").split():
                continue
            href = unquote(urlsplit(item.attrib["href"]).path)
            name = posixpath.normpath(posixpath.join(posixpath.dirname(package), href))
            doc = BeautifulSoup(read(name), "html.parser", from_encoding="utf-8")
            body = doc.body or doc
            for tag in body.select("script, style, nav, head, [hidden], [aria-hidden=true]"):
                tag.decompose()
            headings = body.find_all("h1") or body.find_all("h2") or body.find_all("h3")
            for tag in body.select("p, div, li, br, h1, h2, h3, h4, blockquote"):
                tag.insert_after("\n" if tag.name in ("br", "div") else "\n\n")
            title = doc.title.get_text(" ", strip=True) if doc.title else ""
            boundaries = {id(tag): tag.get_text(" ", strip=True) for tag in headings}
            lines = []
            for node in body.descendants:
                if id(node) in boundaries:
                    text = "".join(lines).strip()
                    if text:
                        yield title[:120], text
                    title = boundaries[id(node)]
                    lines = []
                elif type(node) is NavigableString:
                    lines.append(str(node))
            text = "".join(lines).strip()
            if text:
                yield title[:120], text


def extract(data):
    stream = BytesIO(data)
    if data.startswith(b"%PDF-"):
        pdf = PdfReader(stream)
        if pdf.is_encrypted and not pdf.decrypt(""):
            raise ValueError("Choose a PDF without a password.")
        sections = ((f"Page {i}", page.extract_text() or "") for i, page in enumerate(pdf.pages, 1))
    elif data.startswith(b"PK"):
        sections = ((f"{i} · {title or 'Section'}", text)
                    for i, (title, text) in enumerate(_epub(stream), 1))
    else:
        raise ValueError("Choose a PDF or EPUB file.")
    result = []
    remaining = 3_000_000
    for title, text in sections:
        remaining -= len(text)
        if remaining < 0 or len(result) >= 10000:
            raise ValueError("Choose a smaller book (up to 3 million characters and 10,000 sections).")
        result.append({"title": title, "text": text.strip()})
    if not any(part["text"] for part in result):
        raise ValueError("No readable text found. Scanned pages need OCR first.")
    return result


_ABBREVIATION = re.compile(r"(?:Mr|Mrs|Ms|Dr|Prof|Rev|St|Jr|Sr|vs|e\.g|i\.e|(?:[A-Za-z]\.)*[A-Za-z])\.", re.I)
_SENTENCE = re.compile(r"""[.!?…]+["'”’»)\]]*$""")
_CLAUSE = re.compile(r"""[,;:—–]["'”’»)\]]*$""")


def _sentence_end(word):
    return bool(_SENTENCE.search(word) and not _ABBREVIATION.fullmatch(word.lstrip('"“(‘')))


def _phrases(paragraph):
    words = paragraph.split()
    start = 0
    while len(words) - start > 36:
        window = range(start + 1, start + 37)
        ends = [i for i in window if _sentence_end(words[i - 1])]
        if ends:
            cut = ends[-1]
        else:
            # Prefer a balanced clause over a hard break in a long sentence.
            target = start + min(30, (len(words) - start + 1) // 2)
            choices = range(start + 6, min(start + 36, len(words) - 5) + 1)
            boundaries = [i for i in choices if _CLAUSE.search(words[i - 1])]
            if not boundaries:
                boundaries = [i for i in choices if words[i].lower() in
                              {"and", "but", "or", "because", "although", "when", "while", "which"}]
            cut = min(boundaries, key=lambda i: abs(i - target), default=target)
        yield " ".join(words[start:cut])
        start = cut
    if start < len(words):
        yield " ".join(words[start:])


def passages(sections):
    for index, text in enumerate(sections):
        paragraphs = re.split(r"\n\s*\n", text.strip())
        if len(paragraphs) > 1 and len(paragraphs[0].split()) <= 6 and not _SENTENCE.search(paragraphs[0]):
            paragraphs[:2] = [paragraphs[0].rstrip(":") + ": " + paragraphs[1]]
        for paragraph in paragraphs:
            for phrase in _phrases(paragraph):
                yield index, phrase
