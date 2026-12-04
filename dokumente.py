"""Dokumente lesen und in Abschnitte (Chunks) zerlegen.

Jeder Abschnitt bekommt einen Titel aus Dateiname, Seite und Überschrift. Der Titel wird mit eingebettet:
"Handbuch.pdf › Reisekosten" hilft der Suche, wenn der Abschnitt selbst das Thema nicht nennt.
"""

import csv
import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from pypdf import PdfReader

ENDUNGEN = {".md", ".markdown", ".txt", ".pdf", ".docx", ".html", ".htm", ".csv"}
HEADERS = [("#", "h1"), ("##", "h2"), ("###", "h3")]


# ---------- Lesen: jede Datei wird zu Markdown-Text (ggf. pro Seite) ----------


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_pdf(path: Path) -> list[tuple[int, str]]:
    reader = PdfReader(str(path))
    return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]


def _read_docx(path: Path) -> str:
    """Absätze aus word/document.xml; Überschrift-Formatvorlagen werden zu Markdown-Überschriften."""
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    lines = []
    for p in root.iter(f"{{{ns['w']}}}p"):
        text = "".join(t.text or "" for t in p.iter(f"{{{ns['w']}}}t")).strip()
        if not text:
            continue
        style = p.find("w:pPr/w:pStyle", ns)
        name = (style.get(f"{{{ns['w']}}}val") if style is not None else "") or ""
        level = re.search(r"(?:heading|berschrift|titel|title)\s*(\d)?", name, re.IGNORECASE)
        if level:
            lines.append("#" * min(int(level.group(1) or 1), 3) + " " + text)
        else:
            lines.append(text)
    return "\n\n".join(lines)


class _HTMLToMarkdown(HTMLParser):
    BLOCK = {"p", "div", "li", "tr", "br", "section", "article", "table"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "footer"}:
            self.skip += 1
        elif tag in {"h1", "h2", "h3"}:
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "footer"}:
            self.skip = max(0, self.skip - 1)
        elif tag in {"h1", "h2", "h3"}:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _read_html(path: Path) -> str:
    parser = _HTMLToMarkdown()
    parser.feed(_read_text(path))
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def _read_csv(path: Path) -> str:
    text = _read_text(path)
    dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t") if text.strip() else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    return "\n".join("; ".join(f"{h}: {v}" for h, v in zip(header, row) if v.strip()) for row in body)


def pages(path: Path) -> list[tuple[int, str]]:
    """Inhalt als (Seite, Markdown-Text). Seite 0 = Datei hat keine Seiten."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".docx":
        return [(0, _read_docx(path))]
    if suffix in {".html", ".htm"}:
        return [(0, _read_html(path))]
    if suffix == ".csv":
        return [(0, _read_csv(path))]
    return [(0, _read_text(path))]


# ---------- Zerlegen ----------


def chunk(path: Path, label: str, size: int, overlap: int) -> list[dict]:
    """Abschnitte einer Datei: {"text", "titel", "seite", "ueberschrift"}.

    Erst entlang der Überschriften trennen, dann zu lange Teile mit Überlappung an Absätzen/Sätzen teilen –
    so wie es die meisten RAG-Systeme machen (Markdown-Header- + Recursive-Character-Splitter).
    """
    headers = MarkdownHeaderTextSplitter(HEADERS, strip_headers=True)
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=size, chunk_overlap=overlap, separators=["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""]
    )
    out = []
    for page, text in pages(path):
        if not text.strip():
            continue
        for section in headers.split_text(text):
            heading = " › ".join(section.metadata[h] for _, h in HEADERS if h in section.metadata)
            for piece in splitter.split_text(section.page_content):
                piece = re.sub(r"[ \t]+", " ", piece).strip()
                if len(piece) < 20:  # Seitenzahlen, leere Tabellenzellen …
                    continue
                title = " · ".join(x for x in [label, f"S. {page}" if page else "", heading] if x)
                out.append({"text": piece, "titel": title, "seite": page, "ueberschrift": heading})
    return out


# ---------- Fragen & Antworten ----------


def load_faq(path: Path) -> list[dict]:
    """Einträge {"question", "answer"} aus einer Markdown-Datei ("## Frage" + Antwort) oder CSV (Frage;Antwort)."""
    if path.suffix.lower() == ".csv":
        text = _read_text(path)
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t") if text.strip() else csv.excel
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if len(r) >= 2 and r[0].strip() and r[1].strip()]
        if rows and rows[0][0].strip().lower() in {"frage", "question", "f"}:
            rows = rows[1:]
        return [{"question": r[0].strip(), "answer": r[1].strip()} for r in rows]
    entries = []
    for block in re.split(r"^## ", _read_text(path), flags=re.MULTILINE)[1:]:
        question, _, answer = block.partition("\n")
        question, answer = question.strip(), answer.strip()
        if question and answer:
            entries.append({"question": question, "answer": answer})
    return entries
