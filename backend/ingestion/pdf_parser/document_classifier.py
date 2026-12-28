
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader


class DocumentClassificationError(Exception):
    """Raised when a PDF cannot be classified."""


@dataclass
class ClassificationResult:
    classification: str
    page_count: int
    pages_with_text: int
    pages_without_text: int
    page_char_counts: list[int] = field(default_factory=list)


class DocumentClassifier:

    def __init__(self, min_text_chars: int = 20):
        if min_text_chars < 1:
            raise ValueError("min_text_chars must be positive.")

        self.min_text_chars = min_text_chars

    def classify(
        self,
        pdf_path: str | Path,
    ) -> ClassificationResult:
        path = Path(pdf_path).expanduser().resolve()
        if not path.exists() or not path.is_file():
            raise DocumentClassificationError(
                f"PDF file does not exist: {path}"
            )

        if path.suffix.lower() != ".pdf":
            raise DocumentClassificationError(
                "Input file must have a .pdf extension."
            )
        try:
            reader = PdfReader(str(path), strict=False)

            if reader.is_encrypted:
                raise DocumentClassificationError(
                    "Encrypted PDFs cannot be classified."
                )

            page_char_counts = []

            for page in reader.pages:
                text = page.extract_text() or ""
                char_count = len(" ".join(text.split()))
                page_char_counts.append(char_count)

        except DocumentClassificationError:
            raise
        except Exception as exc:
            raise DocumentClassificationError(
                f"Could not classify PDF: {exc}"
            ) from exc

        page_count = len(page_char_counts)

        if page_count == 0:
            raise DocumentClassificationError(
                "PDF contains no pages."
            )

        pages_with_text = sum(
            count >= self.min_text_chars
            for count in page_char_counts
        )

        pages_without_text = page_count - pages_with_text

        if pages_with_text == 0:
            classification = "scanned"
        elif pages_without_text == 0:
            classification = "digital"
        else:
            classification = "mixed"

        return ClassificationResult(
            classification=classification,
            page_count=page_count,
            pages_with_text=pages_with_text,
            pages_without_text=pages_without_text,
            page_char_counts=page_char_counts,
        )
