from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader


class TextExtractionError(Exception):
    """Raised when a PDF cannot be converted into fallback TEI XML."""


class PypdfExtractor:
    """Lightweight PDF-to-TEI fallback used when Docling and GROBID are unavailable."""

    def extract(self, pdf_path: str | Path) -> str:
        path = Path(pdf_path)
        if not path.exists() or not path.is_file():
            raise TextExtractionError(f"PDF not found: {path}")
        if path.suffix.lower() != ".pdf":
            raise TextExtractionError("Pypdf input must be a PDF.")

        try:
            reader = PdfReader(str(path), strict=False)
            sections: list[str] = []
            for page_number, page in enumerate(reader.pages, start=1):
                text = (page.extract_text() or "").strip()
                if not text:
                    continue
                paragraphs = [
                    re.sub(r"\s+", " ", part).strip()
                    for part in re.split(r"\n\s*\n|\n", text)
                    if part.strip()
                ]
                if not paragraphs:
                    continue
                body = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
                sections.append(
                    f'<div page="{page_number}"><head>Page {page_number}</head>{body}</div>'
                )

            if not sections:
                raise TextExtractionError(
                    "PDF has no extractable text layer. Use a digital PDF or enable OCR."
                )

            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
                "<text><body>"
                + "".join(sections)
                + "</body></text></TEI>"
            )
        except TextExtractionError:
            raise
        except Exception as exc:
            raise TextExtractionError(f"Pypdf extraction failed: {exc}") from exc
