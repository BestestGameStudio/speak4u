"""Render local book pages and extract narration from the same layout."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

from .books import MAX_BOOK, extract


def page_layout(page):
    import pymupdf

    # Use one word order for speech and the overlay, including rotated PDFs.
    words, boxes = [], []
    previous = None
    rotation = page.rotation_matrix
    for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
        if not word.strip():
            continue
        if previous is not None:
            words.append("\n\n" if block != previous[0] else "\n" if line != previous[1] else " ")
        words.append(word)
        previous = block, line
        rect = pymupdf.Rect(x0, y0, x1, y1) * rotation
        boxes.append([round(v, 2) for v in rect])
    return {"text": "".join(words), "boxes": boxes, "width": page.rect.width, "height": page.rect.height}


class BookPreview:
    def __init__(self):
        # MuPDF documents must stay on a single thread across HTTP requests.
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.documents = OrderedDict()

    def open(self, data):
        return self.worker.submit(self._open, data).result()

    def _open(self, data):
        import pymupdf

        if data.startswith(b"%PDF-"):
            kind = "pdf"
        elif data.startswith(b"PK"):
            kind = "epub"
            with ZipFile(BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_BOOK * 4:
                    raise ValueError("Choose an EPUB under 400 MB when unpacked.")
                if "META-INF/container.xml" not in archive.namelist():
                    raise ValueError("Choose a valid EPUB.")
        else:
            raise ValueError("Choose a PDF or EPUB file.")

        try:
            doc = pymupdf.open(stream=data, filetype=kind)
        except pymupdf.FileDataError:
            # Some older EPUBs have a readable spine but incomplete layout metadata.
            return {"pages": extract(data), "id": None}
        try:
            if doc.needs_pass:
                raise ValueError("Choose a book without a password.")
            if doc.is_reflowable:
                doc.layout(width=480, height=660, fontsize=15)
            if not 0 < len(doc) <= 10000:
                raise ValueError("Choose a book with 1 to 10,000 pages.")
            pages = []
            remaining = 3_000_000
            for number, page in enumerate(doc, 1):
                layout = page_layout(page)
                remaining -= len(layout["text"])
                if remaining < 0:
                    raise ValueError("Choose a book under 3 million characters.")
                title = f"Page {number}" if kind == "pdf" else f"EPUB page {number}"
                pages.append({"title": title, **layout})
        except Exception:
            doc.close()
            raise
        key = uuid4().hex
        self.documents[key] = doc
        if len(self.documents) > 3:
            self.documents.popitem(last=False)[1].close()
        return {"id": key, "pages": pages, "title": (doc.metadata or {}).get("title", "").strip()}

    def render(self, key, index):
        return self.worker.submit(self._render, key, index).result()

    def _render(self, key, index):
        import pymupdf

        doc = self.documents.get(key)
        if doc is None or not 0 <= index < len(doc):
            raise ValueError("Unknown book or page.")
        self.documents.move_to_end(key)
        page = doc[index]
        scale = 1800 / max(page.rect.width, page.rect.height, 1)
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
